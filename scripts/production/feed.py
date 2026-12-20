"""Bounded A/B arbitration before existing native ITCH reconstruction.

A missing sequence gates strategies immediately. A packet is fully validated
before any payload is released. Snapshot installation requires an application
callback that independently validates the snapshot before resume.
"""
from collections import OrderedDict
from .protocols import ProtocolError,mold_decode,mold_request


class FeedRecovery:
    def __init__(self,session,next_sequence=1,capacity=1024,max_message=2048,stale_ns=1_000_000_000,required_feeds=2):
        if len(session)!=10 or next_sequence<1 or capacity<1 or max_message<1 or required_feeds not in (1,2):raise ValueError('feed configuration')
        self.session=session;self.next=next_sequence;self.capacity=capacity;self.max_message=max_message;self.stale_ns=stale_ns;self.required_feeds=required_feeds
        self.pending={};self.recent=OrderedDict();self.state='INITIALIZING';self.last=[None,None]
        self.end_sequence=None;self.highest=next_sequence;self.duplicates=self.gaps=self.recovered=0;self.detected_at=None;self.recovery_ns=[]

    def receive(self,feed,data,now,apply):
        if feed not in ('A','B') or now<0:raise ProtocolError('feed identity/time')
        try:packet=mold_decode(data)
        except ProtocolError:
            self.state='HALTED';raise
        if packet.session!=self.session or self.state=='HALTED':
            self.state='HALTED';raise ProtocolError('unexpected session or halted feed')
        if any(len(m)>self.max_message for m in packet.messages):
            self.state='HALTED';raise ProtocolError('feed payload ceiling')
        if packet.end:self.end_sequence=packet.sequence
        if self.end_sequence is not None and packet.sequence+len(packet.messages)>self.end_sequence:
            self.state='HALTED';raise ProtocolError('data past end of session')
        idx=0 if feed=='A' else 1
        if self.last[idx] is not None and now<self.last[idx]:self.state='HALTED';raise ProtocolError('feed clock regression')
        # Preflight all duplicates/conflicts and capacity before changing delivery.
        additions={}
        for offset,message in enumerate(packet.messages):
            seq=packet.sequence+offset
            prior=self.pending.get(seq,self.recent.get(seq))
            if prior is not None and prior!=message:self.state='HALTED';raise ProtocolError('conflicting feed copies')
            if seq>=self.next and seq not in self.pending:additions[seq]=message
        remaining=set(self.pending)|set(additions);contiguous=self.next
        while contiguous in remaining:remaining.remove(contiguous);contiguous+=1
        if len(remaining)>self.capacity:
            self.state='HALTED';raise ProtocolError('reorder capacity exceeded')
        self.last[idx]=now
        self.highest=max(self.highest,packet.sequence+len(packet.messages))
        if packet.sequence>self.next:
            self.gaps+=1
            if self.detected_at is None:self.detected_at=now
            self.state='RECOVERING'
        self.duplicates+=sum(packet.sequence+i<self.next or packet.sequence+i in self.pending for i in range(len(packet.messages)))
        try:
            while self.next in self.pending or self.next in additions:
                message=self.pending.get(self.next,additions.get(self.next))
                apply(self.next,message)
                self.pending.pop(self.next,None);additions.pop(self.next,None)
                self.recent[self.next]=message;self.next+=1
                if len(self.recent)>self.capacity:self.recent.popitem(last=False)
            self.pending.update(additions)
        except Exception:
            self.state='HALTED';raise
        if self.next>=self.highest and not self.pending:
            if self.detected_at is not None:
                self.recovery_ns.append(now-self.detected_at);self.recovered+=1;self.detected_at=None
                if len(self.recovery_ns)>1024:self.recovery_ns.pop(0)
            self.state='HALTED' if self.end_sequence is not None and self.next>=self.end_sequence else ('LIVE' if sum(t is not None and 0<=now-t<=self.stale_ns for t in self.last)>=self.required_feeds else 'DEGRADED')
        return self.state

    def request(self):
        if self.state!='RECOVERING':return None
        return mold_request(self.session,self.next,min(65534,max(1,self.highest-self.next)))

    def tick(self,now):
        fresh=[t is not None and 0<=now-t<=self.stale_ns for t in self.last]
        if self.state=='HALTED':return self.state
        if not any(fresh):self.state='STALE'
        elif self.detected_at is not None or self.pending:self.state='RECOVERING'
        elif sum(fresh)>=self.required_feeds:self.state='LIVE'
        else:self.state='DEGRADED'
        return self.state

    def install_snapshot(self,sequence,validate_and_install):
        if sequence<self.next or self.state=='LIVE':raise ProtocolError('unsafe snapshot replacement')
        self.state='SYNCHRONIZING'
        try:validate_and_install()
        except Exception:self.state='HALTED';raise
        self.next=sequence;self.pending.clear();self.recent.clear();self.highest=sequence;self.detected_at=None
        # An actual sequenced heartbeat/data packet is required before LIVE.

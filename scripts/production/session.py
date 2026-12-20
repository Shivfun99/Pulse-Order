"""Redundant ITCH transport -> native book/strategy -> durable local gateway."""
import time
import hashlib
import threading
from .runtime import SafetyError
from .feed import FeedRecovery


class TradingSession:
    def __init__(self,gateway,market_session=b'LOCAL00001'):
        self.gateway=gateway;self.native=gateway.native;self.engine=gateway.engine
        self.feed=FeedRecovery(market_session);self.symbols={};self.views={};self.session_open=False;self.lock=threading.RLock()
    def _apply(self,sequence,raw):
        result=self.native.request('B '+raw.hex())
        kind=chr(raw[0]);locate=int.from_bytes(raw[1:3],'big')
        if kind=='R':
            if locate not in self.symbols and len(self.symbols)>=self.engine.limits.max_instruments:raise SafetyError('session instrument capacity')
            self.symbols[locate]=raw[11:19].rstrip().decode('ascii')
        if kind=='S':self.session_open=raw[11:12]==b'Q'
        if locate in self.symbols and result['bid'] and result['ask']:
            self.views[self.symbols[locate]]=result
    def receive(self,side,packet,now=None,trade=True):
        with self.lock:return self._receive(side,packet,now,trade)

    def _receive(self,side,packet,now=None,trade=True):
        now=time.monotonic_ns() if now is None else now
        try:state=self.feed.receive(side,packet,now,self._apply)
        except Exception:
            self.engine.stop_submission.set();self.engine.command(dict(op='kill',reason='market data fault',now=now));raise
        self.engine.command(dict(op='market_batch',session='LIVE' if self.session_open else 'HALTED',now=now,
                                 markets=[dict(symbol=symbol,state=state,mark=(view['bid']+view['ask'])//2) for symbol,view in self.views.items()]))
        if trade and state=='LIVE' and self.engine.ready():
            for symbol,view in self.views.items():
                if view['signal']:
                    self.gateway.submit(self.engine.state['highest_id']+1,symbol,'B' if view['signal']>0 else 'S',view['quantity'],view['price'])
        self.engine.external_metrics.update(feed_sequence_gaps=self.feed.gaps,feed_duplicates=self.feed.duplicates,reorder_occupancy=len(self.feed.pending),recovery_events=self.feed.recovered)
        return state
    def tick(self,now=None):
        with self.lock:return self._tick(now)

    def _tick(self,now=None):
        now=time.monotonic_ns() if now is None else now;state=self.feed.tick(now)
        for symbol,view in self.views.items():self.engine.command(dict(op='market',symbol=symbol,state=state,mark=(view['bid']+view['ask'])//2,now=now))
        self.engine.external_metrics.update(feed_sequence_gaps=self.feed.gaps,feed_duplicates=self.feed.duplicates,reorder_occupancy=len(self.feed.pending),recovery_events=self.feed.recovered)
        return state

    def checkpoint(self):
        with self.lock:return self._checkpoint()

    def _checkpoint(self):
        if self.native.state_directory is None:raise SafetyError('native snapshot directory required')
        with self.gateway.lock,self.engine.paused_submission():
            result=self.native.request('S '+str(self.feed.next)+' '+self.feed.session.hex())
            file=self.native.state_directory/'book.snapshot'
            metadata=dict(next_sequence=self.feed.next,transport_session=self.feed.session.hex(),file_sha256=hashlib.sha256(file.read_bytes()).hexdigest(),symbols={str(k):v for k,v in self.symbols.items()},views=self.views,session_open=self.session_open)
            self.engine.command(dict(op='book_checkpoint',**metadata))
            return result

    def restore_checkpoint(self):
        with self.lock:return self._restore_checkpoint()

    def _restore_checkpoint(self):
        metadata=self.engine.state.get('book_checkpoint')
        if not metadata or self.native.state_directory is None:raise SafetyError('no native book checkpoint')
        self.engine.stop_submission.set()
        file=self.native.state_directory/'book.snapshot'
        if hashlib.sha256(file.read_bytes()).hexdigest()!=metadata['file_sha256']:raise SafetyError('native/client checkpoint association differs')
        result=self.native.request('L')
        if result['next_sequence']!=metadata['next_sequence']:raise SafetyError('native checkpoint sequence mismatch')
        self.symbols={int(k):v for k,v in metadata['symbols'].items()};self.views=metadata['views'];self.session_open=metadata['session_open']
        self.feed=FeedRecovery(bytes.fromhex(metadata['transport_session']),metadata['next_sequence'])
        self.feed.state='SYNCHRONIZING'
        return result

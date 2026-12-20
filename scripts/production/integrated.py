"""Measured local ITCH -> durable OMS -> OUCH/Soup -> C++ venue -> fill path.

No network socket or live exchange is used. Each tick buys ten shares and an
explicit hedge then sells ten; independent cash/position checks include both.
The bounded venue transcript deliberately limits a run to 7,500 ticks.
"""
import argparse
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import resource
import struct
import time
from .protocols import mold_encode
from .gateway import Gateway
from .local_exchange import Native
from .runtime import Engine,Limits,SafetyError,canonical
from .session import TradingSession
from .validation import distribution


def itch(kind,payload,locate=13):
    return kind.encode()+struct.pack('!HH',locate,0)+(1000).to_bytes(6,'big')+payload


def process_tree_resources(native_pid):
    """Current parent + owned native child RSS; Linux pages are KiB here."""
    result=dict(processes=[],rss_kib=0,threads=0,file_descriptors=0)
    for pid in (os.getpid(),native_pid):
        try:
            fields={line.split(':',1)[0]:line.split(':',1)[1].strip() for line in Path(f'/proc/{pid}/status').read_text().splitlines() if ':' in line}
            rss=int(fields['VmRSS'].split()[0]);threads=int(fields['Threads']);fds=len(list(Path(f'/proc/{pid}/fd').iterdir()))
            result['processes'].append(dict(pid=pid,rss_kib=rss,threads=threads,file_descriptors=fds))
            result['rss_kib']+=rss;result['threads']+=threads;result['file_descriptors']+=fds
        except (OSError,KeyError,ValueError) as error:result.setdefault('errors',[]).append(str(error))
    return result


def run(output,binary,count=1000,rate=0):
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    if not 1<=count<=7500 or rate<0:raise SafetyError('integrated run bounds')
    source_root=Path(__file__).resolve().parents[2]
    manifest={str(p.relative_to(source_root)):hashlib.sha256(p.read_bytes()).hexdigest() for base in ('scripts/production','include','apps') for p in (source_root/base).rglob('*') if p.is_file() and p.suffix in ('.py','.cpp','.hpp')}
    manifest['native_binary_sha256']=hashlib.sha256(Path(binary).read_bytes()).hexdigest()
    (output/'source_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    engine=Engine(output/'state',replace(Limits(),submissions_per_second=10000))
    native=Native(binary,output/'state/native');gateway=Gateway(engine,native);session=TradingSession(gateway)
    ack=[];fill=[];queue=[];hedges=[];timeline=[];faults=[];observed={};started_ns=0
    lateness=[];feed_refresh=[];service=[];waiting=[]
    original=engine.command
    def measured(event):
        result=original(event)
        if started_ns and event['op'] in ('ack','fill'):observed[event['op']]=time.monotonic_ns()-started_ns
        return result
    engine.command=measured
    began=time.monotonic();cpu=time.process_time();completed=0
    result=dict(status='INCOMPLETE')
    try:
        gateway.exchange.seed('AAPL','S',101,count*10)
        gateway.exchange.seed('AAPL','B',99,count*10)
        messages=[itch('R',b'AAPL    '+bytes(20)),itch('H',b'AAPL    T'+bytes(5)),itch('S',b'Q',0)]
        for i in range(10):messages.append(itch('A',struct.pack('!QcI8sI',i+1,b'B' if i%2 else b'S',1000 if i%2 else 10,b'AAPL    ',100-i//2 if i%2 else 101+i//2)))
        session.receive('A',mold_encode(session.feed.session,1,tuple(messages)),trade=False)
        session.receive('B',mold_encode(session.feed.session,14),trade=False)
        gateway.reconcile();engine.command(dict(op='rearm',authorization='local-operator'))
        epoch=time.monotonic_ns()
        for i in range(count):
            due=epoch+int(i*1e9/rate) if rate else time.monotonic_ns()
            if due>time.monotonic_ns():time.sleep((due-time.monotonic_ns())/1e9)
            arrival=time.monotonic_ns()
            session.receive('B',mold_encode(session.feed.session,session.feed.next),trade=False)
            raw=itch('A',struct.pack('!QcI8sI',1000+i,b'B',1000,b'AAPL    ',100))
            observed.clear();tick_begin=started_ns=time.monotonic_ns()
            session.receive('A',mold_encode(session.feed.session,session.feed.next,(raw,)))
            finished=time.monotonic_ns();started_ns=0
            if not {'ack','fill'}<=observed.keys():raise SafetyError('tick did not produce committed ACK and fill')
            ack.append(observed['ack']);fill.append(observed['fill']);queue.append(finished-due)
            lateness.append(arrival-due);waiting.append(tick_begin-due)
            # Keep actual interval boundaries, independent of the last report.
            service.append(finished-tick_begin);feed_refresh.append(tick_begin-arrival)
            before=time.monotonic_ns();gateway.submit(engine.state['highest_id']+1,'AAPL','S',10,99);hedges.append(time.monotonic_ns()-before)
            completed+=1
            account=engine.state['accounts']['0:AAPL']
            if account['position']!=0 or account['cash']!=-20*completed or account['realized']!=-20*completed:
                raise SafetyError('independent integrated accounting mismatch')
            if completed%max(1,int(rate*10) if rate else 100)==0:
                engine.invariants();engine.metrics()
                if not native.request('V')['reference']:raise SafetyError('independent native book mismatch')
                timeline.append(dict(elapsed_seconds=time.monotonic()-began,ticks=completed,orders=2*completed,peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                                     process_tree=process_tree_resources(native.process.pid),
                                     queue_backlog=max(0,int((time.monotonic_ns()-epoch)*rate/1e9)-completed) if rate else 0))
                (output/'progress.json').write_text(json.dumps(timeline[-1],indent=2)+'\n')
            if rate and completed%max(1,int(rate*60))==0:
                before=time.monotonic_ns();gateway.disconnect();gateway.connect()
                gateway.reconcile();gateway.kill('integrated soak injection')
                checkpoint_start=time.monotonic_ns();session.checkpoint();checkpoint_end=time.monotonic_ns()
                engine.journal.snapshot(output/'state/client.snapshot');client_snapshot_end=time.monotonic_ns()
                gateway.exchange.store.snapshot(output/'state/venue/venue.snapshot');venue_snapshot_end=time.monotonic_ns()
                engine.command(dict(op='rearm',authorization='local-operator'))
                faults.append(dict(scenario='disconnect_reconcile_kill_snapshot_rearm',status='PASS',elapsed_ns=time.monotonic_ns()-before,at_tick=completed,
                                   book_checkpoint_ns=checkpoint_end-checkpoint_start,client_snapshot_ns=client_snapshot_end-checkpoint_end,venue_snapshot_ns=venue_snapshot_end-client_snapshot_end))
        engine.invariants();engine.journal.verify();gateway.exchange.store.verify()
        if not native.request('V')['reference']:raise SafetyError('final reference mismatch')
        elapsed=time.monotonic()-began
        result=dict(status='PASS',scope='Synthetic ITCH A/B -> native book/strategy -> FULL durable client journal -> OUCH/Soup -> FULL durable local native venue -> committed ACK/fill. Local pipes; no physical network.',
                    requested_ticks=count,processed_ticks=completed,orders=2*completed,offered_tick_rate=rate,scheduled_span_seconds=(count-1)/rate if rate else 0,elapsed_seconds=elapsed,cpu_seconds=time.process_time()-cpu,
                    achieved_ticks_per_second=completed/elapsed,peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                    tick_to_committed_ack=distribution(ack),tick_to_committed_fill=distribution(fill),queue_inclusive_tick_completion=distribution(queue),hedge_submit_to_fill=distribution(hedges),
                    timeline=timeline,faults=faults,final_position=0,final_cash=-20*completed,duplicate_financial_executions=0,correctness_violations=0,reference_match=True,
                    final_state_sha256=hashlib.sha256(canonical(engine.state)).hexdigest())
    except BaseException as error:
        result.update(error=type(error).__name__+': '+str(error),processed_ticks=completed,elapsed_seconds=time.monotonic()-began,timeline=timeline)
        # Preserve the partially completed tick and revoke submission. A stale
        # hedge is not retried against stale prices or falsely reported flat.
        engine.stop_submission.set()
        try:
            if not engine.failed:gateway.kill('integrated benchmark failure')
        except Exception as cleanup_error:result['halt_error']=str(cleanup_error)
        raise
    finally:
        result.update(tick_to_committed_ack=distribution(ack),tick_to_committed_fill=distribution(fill),
                      queue_inclusive_tick_completion=distribution(queue),hedge_submit_to_fill=distribution(hedges),
                      offered_tick_rate=rate,requested_ticks=count,completed_hedged_ticks=completed,strategy_ticks_filled=len(fill),
                      arrival_lateness=distribution(lateness),feed_refresh=distribution(feed_refresh),engine_service=distribution(service),
                      intended_arrival_to_engine_start=distribution(waiting),
                      accounts=engine.state['accounts'],orders_submitted=engine.state['counters'].get('submit',0),
                      financial_executions=engine.state['counters'].get('executions',0),admission_revoked=engine.stop_submission.is_set(),
                      process_tree=process_tree_resources(native.process.pid),faults=faults,
                      final_state_sha256=hashlib.sha256(canonical(engine.state)).hexdigest())
        (output/'integrated_results.json').write_text(json.dumps(result,indent=2)+'\n')
        gateway.close();native.close();engine.close()
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--binary',type=Path,required=True)
    parser.add_argument('--count',type=int,default=1000);parser.add_argument('--rate',type=float,default=0)
    args=parser.parse_args();result=run(args.output,args.binary.resolve(),args.count,args.rate)
    print(json.dumps({k:v for k,v in result.items() if k not in ('timeline','faults')},indent=2))


if __name__=='__main__':main()

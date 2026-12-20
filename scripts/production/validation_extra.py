"""Small measured recovery and observability experiments in private test storage."""
import argparse
import cProfile
import hashlib
import json
from pathlib import Path
import pstats
import subprocess
import sys
import time
from .feed import FeedRecovery
from .ha import Standby
from .protocols import mold_encode
from .runtime import Engine,SafetyError,canonical
from .validation import benchmark,distribution,initialize


def measure(output):
    output=Path(output);output.mkdir(parents=True,exist_ok=False);rows=[]
    for repeat in range(3):
        source=output/f'failover_{repeat}/state'
        child=subprocess.Popen([sys.executable,'-B','-m','production.worker','--directory',str(source.resolve()),'--boundary','hold'],cwd=Path(__file__).resolve().parents[1],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        standby=None;promoted=None
        try:
            if child.stdout.readline()!=b'READY\n':raise SafetyError('primary startup')
            standby=Standby(source,output/f'failover_{repeat}/mirror',timeout_ns=30_000_000)
            while not standby.poll()['caught_up']:pass
            time.sleep(.04)
            denied=False
            try:standby.promote()
            except SafetyError:denied=True
            if not denied:raise SafetyError('live-primary fencing failed')
            killed=time.monotonic_ns();child.kill();child.wait(timeout=5)
            detected=time.monotonic_ns();state=standby.poll()
            before=time.monotonic_ns();promoted=standby.promote();finished=time.monotonic_ns()
            if promoted.ready() or promoted.state['orders']['1']['state']!='UNKNOWN':raise SafetyError('unsafe promotion')
            rows.append(dict(scenario='primary_SIGKILL_shared_storage_gated_takeover',repeat=repeat,status='PASS',failure_timeout_ns=30_000_000,
                             detection_ns=detected-killed,promotion_ns=finished-before,total_ns=finished-killed,unresolved_orders=1,
                             delayed_live_primary_promotion_denied=denied,automatic_resubmissions=0,role=standby.state,
                             final_state_sha256=hashlib.sha256(canonical(promoted.state)).hexdigest(),scope='A prior timeout already suspected failure; detection is process termination wait, not network failure detection. Shared-disk local fencing only.'))
        finally:
            if promoted:promoted.close()
            if standby:standby.close()
            if child.poll() is None:child.kill();child.wait()
            child.stdin.close();child.stdout.close();child.stderr.close()
    (output/'failover_results.json').write_text(json.dumps(rows,indent=2)+'\n')
    feed=FeedRecovery(b'LOCAL00001');applied=[]
    begin=time.monotonic_ns();feed.receive('A',mold_encode(feed.session,2,(b'b',)),begin,lambda n,v:applied.append((n,v.hex())))
    detected=time.monotonic_ns()
    if feed.state!='RECOVERING':raise SafetyError('gap not detected')
    before=time.monotonic_ns();feed.receive('B',mold_encode(feed.session,1,(b'a',)),before,lambda n,v:applied.append((n,v.hex())))
    finished=time.monotonic_ns()
    if applied!=[(1,'61'),(2,'62')] or feed.next!=3 or feed.state!='LIVE':raise SafetyError('feed recovery mismatch')
    recovery=dict(status='PASS',gap_detection_ns=detected-begin,recovery_apply_ns=finished-before,next_sequence=3,applied=applied,scope='Single synthetic local Mold gap and A/B repair; not network retransmission latency')
    (output/'feed_recovery_results.json').write_text(json.dumps(recovery,indent=2)+'\n')
    engine=Engine(output/'metrics_state');initialize(engine,time.monotonic_ns());samples=[]
    try:
        before=time.monotonic_ns();engine.stop_submission.set();barrier=time.monotonic_ns()-before
        for _ in range(1000):
            before=time.monotonic_ns();text=engine.metrics();samples.append(time.monotonic_ns()-before)
            if 'pulse_kill_switch 1' not in text:raise SafetyError('kill metric differs')
    finally:engine.close()
    metrics=dict(status='PASS',metrics_formatting=distribution(samples),kill_barrier_set_ns=barrier,scope='Isolated metrics serialization and Event.set; no HTTP transport; barrier timing excludes durable kill/cancellation')
    (output/'observability_results.json').write_text(json.dumps(metrics,indent=2)+'\n')
    profiler=cProfile.Profile();profiler.runcall(benchmark,output/'profiled_control',200)
    profiler.dump_stats(output/'control_profile.pstats')
    stats=pstats.Stats(profiler);calls=[]
    for (file,line,name),(primitive,total,self_time,cumulative,callers) in stats.stats.items():
        calls.append(dict(file=file,line=line,function=name,calls=total,self_seconds=self_time,cumulative_seconds=cumulative))
    (output/'control_profile.json').write_text(json.dumps(sorted(calls,key=lambda x:x['cumulative_seconds'],reverse=True)[:40],indent=2)+'\n')
    return rows


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    measure(parser.parse_args().output)

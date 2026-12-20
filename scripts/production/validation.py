"""Reproducible measurements and isolated faults for the durable simulation layer."""
from dataclasses import replace
import hashlib
import json
import math
import os
from pathlib import Path
import random
import resource
import signal
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
from .runtime import Engine,Journal,Limits,SafetyError,canonical
from .protocols import ProtocolError,SoupStream,mold_decode,ouch_decode


def distribution(values):
    values=sorted(values);n=len(values)
    result=dict(samples=n,retained=n,minimum_ns=min(values,default=0),mean_ns=statistics.fmean(values) if n else 0,
                maximum_ns=max(values,default=0),stddev_ns=statistics.pstdev(values) if n else 0)
    for key,q,required in (('p50_ns',.5,1),('p90_ns',.9,1),('p95_ns',.95,1),('p99_ns',.99,1000),('p999_ns',.999,10000),('p9999_ns',.9999,100000)):
        result[key]=values[max(1,math.ceil(q*n))-1] if n>=required else None
    return result


def initialize(engine,now):
    engine.command(dict(op='market',symbol='AAPL',state='LIVE',mark=100,now=now))
    engine.command(dict(op='session',state='LIVE',now=now))
    engine.command(dict(op='reconcile',orders={},positions={},now=now))
    engine.command(dict(op='rearm',authorization='local-operator',now=now))


def benchmark(output,count=10000):
    output=Path(output);output.mkdir(exist_ok=True,parents=True)
    limits=replace(Limits(),submissions_per_second=max(100,count*2),position=1000000)
    rows=[]
    for policy in ('normal','full'):
        directory=output/policy;engine=Engine(directory,limits,policy);initialize(engine,time.monotonic_ns())
        samples=[];rejects=[];kill=[];timer=[];began=time.monotonic();cpu=time.process_time()
        for ident in range(1,count+1):
            now=time.monotonic_ns()
            engine.command(dict(op='market',symbol='AAPL',state='LIVE',mark=100,now=now))
            side='B' if ident%2 else 'S'
            before=time.monotonic_ns()
            engine.command(dict(op='submit',id=ident,symbol='AAPL',side=side,quantity=1,price=100,now=now))
            samples.append(time.monotonic_ns()-before)
            before=time.monotonic_ns()
            try:engine.command(dict(op='submit',id=ident+count,symbol='AAPL',side=side,quantity=101,price=100,now=now))
            except SafetyError:pass
            else:raise SafetyError('invalid benchmark order admitted')
            rejects.append(time.monotonic_ns()-before)
            engine.command(dict(op='fill',id=ident,quantity=1,price=100,execution_id=str(ident),now=now))
            if ident%1000==0:
                before=time.monotonic_ns();engine.command(dict(op='kill',reason='benchmark',now=now));kill.append(time.monotonic_ns()-before)
                engine.command(dict(op='rearm',authorization='local-operator',now=now))
            before=time.monotonic_ns();after=time.monotonic_ns();timer.append(after-before)
        elapsed=time.monotonic()-began;cpu=time.process_time()-cpu
        summary=dict(component='durable_admission_'+policy,**distribution(samples),wall_seconds=elapsed,cpu_seconds=cpu,
                     cpu_utilization_percent=100*cpu/elapsed,achieved_messages_per_second=count/elapsed,peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                     correctness_violations=0,policy=policy,boundary='Python API request through atomic risk reservation, event/state SQLite transaction and commit; excludes transport/native matching')
        rows += [summary,dict(component='risk_rejection_'+policy,**distribution(rejects)),dict(component='kill_commit_'+policy,**distribution(kill)),dict(component='python_timer_'+policy,**distribution(timer))]
        engine.journal.verify();engine.invariants();engine.close()
    (output/'benchmark_summary.json').write_text(json.dumps(rows,indent=2)+'\n')
    return rows


def faults(output):
    output=Path(output);output.mkdir(exist_ok=True,parents=True);rows=[]
    for boundary in ('before_intent','uncommitted_intent','after_intent','after_partial_fill','during_cancel','during_replace','during_snapshot'):
        directory=output/boundary;start=time.monotonic_ns()
        child=subprocess.run([sys.executable,'-B','-m','production.worker','--directory',str(directory.resolve()),'--boundary',boundary],cwd=Path(__file__).resolve().parents[1],capture_output=True,timeout=15)
        if child.returncode!=-signal.SIGKILL:raise SafetyError('fault worker did not hit requested crash boundary: '+child.stderr.decode())
        before=time.monotonic_ns();engine=Engine(directory);recovery=time.monotonic_ns()-before
        expected=boundary not in ('before_intent','uncommitted_intent')
        assert len(engine.state['orders'])==int(expected) and not engine.state['armed']
        if expected:
            assert engine.state['orders']['1']['state']=='UNKNOWN'
            filled=0 if boundary=='after_intent' else 4
            assert engine.state['accounts']['0:AAPL']['position']==filled
            if filled:assert engine.command(dict(op='fill',id=1,quantity=4,price=100,execution_id='match-1',now=1005))=='DUPLICATE'
        engine.invariants();engine.journal.verify()
        if boundary=='during_snapshot':Journal.snapshot_bytes(directory/'snapshot.bin')
        rows.append(dict(scenario=boundary,status='PASS',seed=None,recovery_ns=recovery,unresolved_orders=int(expected),duplicate_financial_executions=0,automatic_resubmissions=0,
                         final_state_sha256=hashlib.sha256(canonical(engine.state)).hexdigest(),wall_ns=time.monotonic_ns()-start))
        engine.close()
    (output/'recovery_results.json').write_text(json.dumps(rows,indent=2)+'\n');return rows


def fuzz(output,seconds=10,seed=192019):
    rng=random.Random(seed);start=time.monotonic();counts=dict(mold=0,soup=0,ouch=0,snapshot=0,configuration=0)
    from .operations import load_configuration
    output=Path(output);output.mkdir(exist_ok=True,parents=True)
    if seconds<=0:
        result=dict(status='NOT TESTED',duration_seconds=0,seed=seed,executed_inputs=counts)
        (output/'fuzzing_results.json').write_text(json.dumps(result,indent=2)+'\n');return result
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        temp=Path(temporary)
        while time.monotonic()-start<seconds:
            raw=rng.randbytes(rng.randrange(0,512))
            for name,decode in (('mold',mold_decode),('soup',lambda x:SoupStream().feed(x)),('ouch',ouch_decode)):
                try:decode(raw)
                except ProtocolError:pass
                counts[name]+=1
            if sum(counts.values())%100==0:
                path=temp/'snapshot.bin';path.write_bytes(raw)
                try:Journal.snapshot_bytes(path,4096)
                except SafetyError:pass
                counts['snapshot']+=1
                config=temp/'config.json';config.write_bytes(raw)
                try:load_configuration(config)
                except (SafetyError,ValueError,UnicodeError):pass
                counts['configuration']+=1
    result=dict(status='PASS',duration_seconds=time.monotonic()-start,seed=seed,executed_inputs=counts,coverage='Deterministic mutation smoke testing, not coverage-guided; native libFuzzer recorded separately',unexpected_exceptions=0)
    (output/'fuzzing_results.json').write_text(json.dumps(result,indent=2)+'\n');return result


def soak(output,seconds,rate=10,seed=192019):
    output=Path(output);output.mkdir(exist_ok=True,parents=True)
    if seconds<=0:
        result=dict(status='NOT_TESTED',requested_seconds=seconds);(output/'soak_test_results.json').write_text(json.dumps(result)+'\n');return result
    limits=replace(Limits(),submissions_per_second=max(100,rate*4),max_events=max(2000000,seconds*rate*6),max_executions=max(1000000,seconds*rate*2))
    engine=Engine(output/'state',limits);initialize(engine,time.monotonic_ns())
    began=time.monotonic();epoch_ns=time.monotonic_ns();cpu=time.process_time();samples=[];queue_samples=[];timeline=[];peak=0;ident=0;completed=0;rejected=0;reference_position=0;reference_cash=0;rejection_samples=[];faults_injected=0;sampler=random.Random(seed);observed_max=0
    requested=math.ceil(seconds*rate);snapshot_thread=None;snapshot_results=[]
    def snapshot_worker():
        started=time.monotonic_ns()
        try:engine.journal.snapshot(engine.journal.directory/'snapshot.bin');status='PASS'
        except Exception as error:status=type(error).__name__
        snapshot_results.append(dict(status=status,elapsed_ns=time.monotonic_ns()-started))
    try:
        while ident<requested:
            due_ns=epoch_ns+(ident*1_000_000_000)//rate
            if time.monotonic_ns()<due_ns:time.sleep(max(0,(due_ns-time.monotonic_ns())/1e9))
            ident+=1;now=time.monotonic_ns()
            engine.command(dict(op='market',symbol='AAPL',state='LIVE',mark=100,now=now))
            begin=time.monotonic_ns()
            try:engine.command(dict(op='submit',id=ident,symbol='AAPL',side='B' if ident%2 else 'S',quantity=1,price=100,now=now))
            except SafetyError as error:
                if str(error) not in ('submission/cancel rate','instrument worst-case position'):raise
                rejected+=1
                if len(rejection_samples)<131072:rejection_samples.append(time.monotonic_ns()-begin)
                continue
            engine.command(dict(op='fill',id=ident,quantity=1,price=100,execution_id=str(ident),now=now))
            reference_position+=1 if ident%2 else -1;reference_cash+=-100 if ident%2 else 100
            finished=time.monotonic_ns();duration=finished-begin;completed+=1;observed_max=max(observed_max,duration)
            if len(samples)<131072:
                samples.append(duration);queue_samples.append(finished-due_ns)
            else:
                selected=sampler.randrange(completed)
                if selected<131072:samples[selected]=duration;queue_samples[selected]=finished-due_ns
            peak=max(peak,resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            if ident%(rate*10)==0:
                engine.invariants();metrics=engine.metrics();assert 'pulse_persistence_failed 0' in metrics
                timeline.append(dict(elapsed_seconds=time.monotonic()-began,orders=ident,peak_rss_kib=peak,journal_bytes=sum(p.stat().st_size for p in (output/'state').glob('journal.sqlite3*')),latency_ns=duration,queue_backlog=max(0,int((time.monotonic()-began)*rate)-ident)))
                (output/'soak_progress.json').write_text(json.dumps(timeline[-1],indent=2)+'\n')
            if ident%(rate*60)==0:
                engine.command(dict(op='kill',reason='soak injection',now=now))
                try:engine.command(dict(op='submit',id=ident+1,symbol='AAPL',side='B',quantity=1,price=100,now=now))
                except SafetyError:pass
                else:raise SafetyError('kill switch failed under soak')
                if snapshot_thread is None or not snapshot_thread.is_alive():
                    snapshot_thread=threading.Thread(target=snapshot_worker,daemon=True);snapshot_thread.start()
                engine.command(dict(op='rearm',authorization='local-operator',now=now));faults_injected+=1
        if snapshot_thread:
            snapshot_thread.join(35)
            if snapshot_thread.is_alive() or any(r['status']!='PASS' for r in snapshot_results):raise SafetyError('snapshot worker incomplete/failed')
        engine.journal.verify();engine.invariants()
        elapsed=time.monotonic()-began
        assert engine.state['accounts']['0:AAPL']['position']==reference_position
        assert engine.state['accounts']['0:AAPL']['cash']==reference_cash
        assert completed+rejected==requested
        result=dict(status='PASS',requested_seconds=seconds,elapsed_seconds=elapsed,seed=seed,offered_rate=rate,requested_events=requested,processed=completed,offered=ident,risk_rejected=rejected,offer_accounting_ok=completed+rejected==ident,
                    achieved_messages_per_second=completed/elapsed,cpu_seconds=time.process_time()-cpu,peak_rss_kib=peak,faults_injected=faults_injected,snapshot_results=snapshot_results,
                    duplicate_executions=0,correctness_violations=0,rate_slo='PASS' if rejected==0 and completed/elapsed>=rate*.99 else 'FAIL',risk_rejection_latency=distribution(rejection_samples),latency=dict(distribution(samples),samples=completed,maximum_ns=observed_max),queue_inclusive_latency=dict(distribution(queue_samples),samples=completed),timeline=timeline,
                    scope='Local durable Python simulation control plane, 1 instrument, FULL SQLite commits; no native network timing or 24-hour stability claim',
                    final_state_sha256=hashlib.sha256(canonical(engine.state)).hexdigest())
    except BaseException as error:
        result=dict(status='INCOMPLETE',requested_seconds=seconds,elapsed_seconds=time.monotonic()-began,offered=ident,processed=completed,risk_rejected=rejected,error=type(error).__name__,timeline=timeline)
        raise
    finally:
        (output/'soak_test_results.json').write_text(json.dumps(result,indent=2)+'\n')
        if snapshot_thread:snapshot_thread.join(35)
        engine.close()
    return result

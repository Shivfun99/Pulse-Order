"""Orchestrate the native execution process; never execute individual orders."""
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import shutil

ROOT=Path(__file__).resolve().parents[2]

def run(output,binary,count=1000,rate=0,mode='strict',batch=1,cpu=None,producer_cpu=None,snapshot=False,replica=True,trace=False,
        journal_batch=64,group_window_us=100):
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    if output.exists():raise ValueError('native evidence directory must be new')
    if not 1<=count<=500000 or rate<0:raise ValueError('native run bounds')
    output.mkdir(mode=0o700)
    frozen=output/'native_binary'
    shutil.copyfile(binary,frozen);frozen.chmod(0o700)
    identity=dict(status='RUNNING',binary_sha256=hashlib.sha256(frozen.read_bytes()).hexdigest(),
        source_binary=str(binary),sources={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
                 for base in ('apps','include','scripts/production') for p in (ROOT/base).rglob('*')
                 if p.is_file() and p.suffix in ('.hpp','.cpp','.py')})
    command=[str(frozen.resolve()),'--pipeline','--output',str(output),'--count',str(count),
             '--mode',mode,'--rate',str(rate),'--batch',str(batch),
             '--max-records',str(min(10000000,max(1000000,count*12+1024))),
             '--loss-limit',str(max(1000000,count*40))]
    if journal_batch!=64:command+=['--journal-batch',str(journal_batch)]
    if group_window_us!=100:command+=['--group-window-us',str(group_window_us)]
    if cpu is not None:command+=['--cpu',str(cpu)]
    if producer_cpu is not None:command+=['--producer-cpu',str(producer_cpu)]
    if snapshot:command+=['--snapshot']
    if replica and mode!='memory':command+=['--replica']
    if trace:command+=['--trace']
    identity['command']=command
    (output/'identity.json').write_text(json.dumps(identity,indent=2)+'\n')
    began=time.monotonic()
    timeout=(count/rate if rate else 0)+max(300,count*.1)
    resources=[]
    with (output/'process.log').open('w') as log:
        process=subprocess.Popen(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        try:
            while process.poll() is None:
                rss=threads=fds=observed=0
                for pid in (os.getpid(),process.pid):
                    try:
                        status=dict(line.split(':',1) for line in Path(f'/proc/{pid}/status').read_text().splitlines() if ':' in line)
                        rss+=int(status['VmRSS'].split()[0]);threads+=int(status['Threads']);fds+=len(list(Path(f'/proc/{pid}/fd').iterdir()));observed+=1
                    except (FileNotFoundError,KeyError,ProcessLookupError):pass
                resources.append(dict(elapsed_seconds=time.monotonic()-began,rss_kib=rss,threads=threads,file_descriptors=fds,observed_processes=observed))
                if time.monotonic()-began>timeout:raise subprocess.TimeoutExpired(command,timeout)
                time.sleep(.1 if rate==0 else 1)
        except BaseException:
            process.terminate()
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.kill();process.wait()
            identity.update(status='INCOMPLETE',exit_code=process.returncode,resources=resources)
            (output/'identity.json').write_text(json.dumps(identity,indent=2)+'\n');raise
    identity.update(status='PASS' if process.returncode==0 else 'FAIL',exit_code=process.returncode,wall_seconds=time.monotonic()-began,
                    process_tree=dict(scope='Python orchestrator and native child, summed RSS (shared pages may be counted twice)',
                        peak_rss_kib=max((x['rss_kib'] for x in resources),default=0),
                        peak_threads=max((x['threads'] for x in resources),default=0),
                        peak_file_descriptors=max((x['file_descriptors'] for x in resources),default=0),samples=len(resources)))
    (output/'resources.json').write_text(json.dumps(resources,indent=2)+'\n')
    (output/'identity.json').write_text(json.dumps(identity,indent=2)+'\n')
    report=output/'native_execution.json'
    data=json.loads(report.read_text()) if report.exists() else dict(status='FAIL',error=(output/'process.log').read_text())
    data['exit_code']=process.returncode
    if report.exists():data['latency']={r['component']:r for r in csv.DictReader((output/'latency.csv').open())}
    if process.returncode or data['status']!='PASS':raise RuntimeError('native run failed: '+str(output))
    return data

def load_sweep(output,binary,cpu,producer_cpu,seconds=10):
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    results=[]
    for mode,batch in (('strict',1),('group',64)):
        calibration=run(output/(mode+'_calibration'),binary,2000,mode=mode,batch=batch,cpu=cpu,producer_cpu=producer_cpu)
        candidate=calibration['achieved_ticks_per_second']
        # A finite saturation run estimates capacity; acceptance additionally
        # requires each controlled offered-rate trial to drain without loss.
        for fraction in (.25,.5,.75,.9,1,1.1,1.5):
            offered=candidate*fraction;count=max(1000,int(offered*seconds))
            path=output/(mode+'_'+str(int(fraction*100)))
            try:
                trial=run(path,binary,count,offered,mode,batch,cpu,producer_cpu)
            except RuntimeError:
                trial=json.loads((path/'native_execution.json').read_text())
                if (path/'latency.csv').exists():
                    with (path/'latency.csv').open() as stream:
                        trial['latency']={r['component']:r for r in csv.DictReader(stream)}
            q=trial.get('latency',{}).get('scheduled_arrival_to_fill',{})
            trial.update(fraction=fraction,calibration_candidate=candidate,
                         scheduled_span_seconds=(count-1)/offered,
                         sustained_rate_95pct=trial['achieved_ticks_per_second']>=offered*.95,
                         queue_p99_below_10ms=bool(q.get('p99_ns')) and float(q['p99_ns'])<10000000,
                         evidence=str(path))
            trial['sustained_finite_trial']=(trial['status']=='PASS' and trial['achieved_ticks_per_second']>=offered*.98
                and trial.get('backlog_at_offer_end',8192)<=batch*2 and trial.get('drain_ns_after_offer_end',10**12)<100000000)
            results.append(trial)
            (output/'load_results.json').write_text(json.dumps(dict(status='RUNNING',trials=results),indent=2)+'\n')
    summary=dict(status='PASS' if all(t['status']=='PASS' for t in results) else 'FAIL',
                 scope='finite controlled open-loop trials, two native durable modes; no claim of infinite-duration maximum capacity',
                 trials=results)
    summary['highest_tested_sustained_rate']={mode:max((t['rate'] for t in results if t['mode']==mode and t['sustained_finite_trial']),default=None) for mode in ('strict','group')}
    (output/'load_results.json').write_text(json.dumps(summary,indent=2)+'\n')
    return summary

def integrated_report(output,binary,count=1000,rate=0,cpu=None,producer_cpu=None):
    """Adapt native results to the legacy validation report's field names.

    The underlying measurements and native scope are retained. ACK-only timing
    is intentionally absent because the native measurement ends at publication
    of both staged responses, rather than timing ACK separately.
    """
    result=run(output,binary,count,rate,'strict',1,cpu,producer_cpu,rate>0)
    def distribution(component):
        row=result['latency'].get(component,{})
        return {key:(None if value=='' else float(value) if key in ('mean_ns','stddev_ns') else int(value))
                for key,value in row.items() if key not in ('run','component')}
    result.update(backend='native',processed_ticks=result['completed'],scheduled_span_seconds=(count-1)/rate if rate else 0,
                  tick_to_committed_fill=distribution('tick_to_fill_publication'),
                  queue_inclusive_tick_completion=distribution('scheduled_arrival_to_fill'),
                  hedge_submit_to_fill=distribution('hedge_batch'),tick_to_committed_ack={},
                  reference_match=result['status']=='PASS' and result['reference_checks']>0,
                  final_position=sum(a['position'] for a in result['accounts']),
                  final_cash=sum(a['cash'] for a in result['accounts']),
                  peak_rss_kib=result['rss_kib'],timeline=[],faults=[])
    (Path(output)/'integrated_results.json').write_text(json.dumps(result,indent=2)+'\n')
    return result

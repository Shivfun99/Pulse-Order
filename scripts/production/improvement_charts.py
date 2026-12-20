"""Standalone gnuplot artifacts with explicit scope and missing-data statuses."""
import csv
import json
from pathlib import Path
import pstats
import subprocess


def generate(output,run,root):
    output=Path(output);run=Path(run);root=Path(root)
    charts=output/'charts';charts.mkdir(exist_ok=True);status={}
    def load(file):return json.loads(Path(file).read_text())
    def plot(name,title,values,kind='bars',ylabel='Nanoseconds (timer overhead included)',log=False):
        if not values:
            status[name]=dict(status='NOT MEASURED',reason='No supported samples');return
        data=charts/(name+'.tsv')
        with data.open('w',newline='') as stream:csv.writer(stream,delimiter='\t').writerows(values)
        svg=charts/(name+'.svg');script=charts/(name+'.gnuplot')
        commands=['set terminal svg size 1100,550 noenhanced',f'set output {json.dumps(str(svg))}',
                  "set datafile separator '\\t'",f'set title {json.dumps(title)}',f'set ylabel {json.dumps(ylabel)}','set grid ytics','set key off']
        if log:commands+=['set logscale y 10']
        if kind=='bars':
            commands+=['set style fill solid 0.75','set boxwidth 0.65','set xtics rotate by -30','set bmargin 10',f'plot {json.dumps(str(data))} using 0:2:xticlabels(1) with boxes']
        else:commands += ['set xlabel "'+('Elapsed seconds' if name=='memory_over_time' else 'Offered native events per second')+'"',f'plot {json.dumps(str(data))} using 1:2 with linespoints']
        script.write_text('\n'.join(commands)+'\n')
        try:
            result=subprocess.run(['gnuplot',str(script)],capture_output=True,text=True,timeout=20)
            status[name]=dict(status='PASS' if result.returncode==0 else 'FAIL',diagnostics=result.stderr)
        except OSError as error:status[name]=dict(status='BLOCKED',error=str(error))
    comparison=load(output/'baseline_comparison.json')
    plot('before_after_latency','FULL durable tick-to-fill: repeated shared-laptop trials',[(d['mode']+'_'+str(d['repetition']),d['tick_to_committed_fill']['p50_ns']) for d in comparison['trials']])
    components=list(csv.DictReader((output/'native_latency.csv').open()))
    oms=next(r for r in components if r['component']=='native_oms_submit')
    accounting=next(r for r in components if r['component']=='candidate_financial_partial_close')
    plot('native_versus_durable','Different scopes: isolated native kernels vs complete Python FULL durable simulation',
         [('Native OMS submission',float(oms['p50_ns'])),('Candidate accounting',float(accounting['p50_ns'])),('Durable tick-to-fill',comparison['summary']['after']['tick_to_fill_p50_median_ns'])],log=True)
    profile=run/'profile_wall_samples/profile.pstats'
    if profile.exists():
        stats=pstats.Stats(str(profile));totals={}
        for (file,line,name),value in stats.stats.items():
            label='SQLite API' if 'MeasuredConnection.execute' in name else 'State copying' if file.endswith('/copy.py') else 'JSON' if '/json/' in file else 'Pipe/select' if 'selectors.py' in file or name in ("<method 'read' of '_io.FileIO' objects>","<method 'poll' of 'select.epoll' objects>") else 'Other Python / calls'
            totals[label]=totals.get(label,0)+value[2]
        plot('latency_contribution','cProfile exclusive-time categories over the entire instrumented run (includes waits)',list(totals.items()),ylabel='Instrumented exclusive seconds')
    journal=load(output/'journal_benchmark.json')
    plot('durability_throughput','Standalone journal: flush-paced windows; not integrated orders/s',[(t['profile']+'_window_'+str(t['window']),t['records_per_second']) for t in journal.get('trials',[])],ylabel='Journal records per second',log=True)
    memory=list(csv.DictReader((output/'memory_profile.csv').open()))
    plot('memory_over_time','Controlled synthetic soak: parent + native child RSS (not leak certification)',[(float(r['elapsed_seconds']),float(r['rss_kib'])/1024) for r in memory if r.get('rss_kib')],kind='line',ylabel='Process tree RSS MiB')
    failover=load(output/'failover_results.json')
    plot('recovery_failover','Local shared-storage gated takeover after prior failure timeout (no multihost claim)',[(str(t['repeat']),t['total_ns']/1e6) for t in failover],ylabel='Takeover milliseconds')
    tails=[];occupancy=[];retained=[]
    for path in sorted((root/'results/local/production_final_guarded_20261219').glob('load_*_0')):
        if not (path/'counts.json').exists():continue
        counts=load(path/'counts.json')
        for row in csv.DictReader((path/'latency.csv').open()):
            if row['component']=='load_intended_arrival_to_order_ready':
                tails.append((counts['offered_rate'],float(row['p99_ns'])/1e6));occupancy.append((counts['offered_rate'],counts['peak_queue_occupancy']))
                retained.append(dict(source=str(path.relative_to(root)),counts=counts,latency=row))
    plot('tail_latency_versus_load','Preserved native SPSC benchmark: NOT the complete durable pipeline',sorted(tails),kind='line',ylabel='Native intended-arrival p99 milliseconds')
    plot('queue_occupancy_versus_load','Preserved native SPSC benchmark: NOT a new durable-load sweep',sorted(occupancy),kind='line',ylabel='Peak queue events')
    (output/'retained_native_load_sources.json').write_text(json.dumps(retained,indent=2)+'\n')
    status['soak_latency_drift']=dict(status='NOT MEASURED',reason='Current soak retains aggregate latency and periodic resource/backlog samples; no per-window latency distribution. Do not infer latency drift from RSS/counts.')
    (output/'chart_status.json').write_text(json.dumps(status,indent=2)+'\n')

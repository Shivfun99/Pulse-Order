#!/usr/bin/env python3
"""Render the release charts from preserved measured evidence using GNUplot."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {}


def source(path):
    path = ROOT / path
    SOURCES[str(path.relative_to(ROOT))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return path


def read(path):
    return json.loads(source(path).read_text())


def rows(path):
    with source(path).open() as stream:
        return list(csv.DictReader(stream))


def latency(path, component='tick_to_fill_publication'):
    return next(r for r in rows(path + '/latency.csv') if r['component'] == component)


def main(output):
    output.mkdir(parents=True, exist_ok=True)
    pub = 'results/production/2026-12-20/optimization'
    hist = 'results/production/2026-12-19/final/evidence/historical'
    charts = []

    def chart(name, title, subtitle, data, columns, plot, settings=''):
        tsv = output / (name + '.tsv')
        with tsv.open('w') as stream:
            stream.write('# ' + '\t'.join(columns) + '\n')
            for values in data:
                stream.write('\t'.join(str(v) for v in values) + '\n')
        gp = output / (name + '.gnuplot')
        script = f'''set terminal svg size 1040,590 dynamic enhanced font 'sans-serif,13'
set output '{name}.svg'
set encoding utf8
set title "{title}\\n{{/=11 {{/:Italic {subtitle}}}}}" font ',17'
set border 3 lc rgb '#8896a7'
set tics nomirror
set grid ytics lc rgb '#e2e8f0'
set key outside top center horizontal
set lmargin 12
set rmargin 5
set bmargin 8
set style line 1 lc rgb '#2563eb' lw 2.5 pt 7 ps 0.8
set style line 2 lc rgb '#d97706' lw 2.5 pt 5 ps 0.8
set style line 3 lc rgb '#0f766e' lw 2.5 pt 9 ps 0.8
set style line 4 lc rgb '#7c3aed' lw 2.5 pt 11 ps 0.8
set style fill solid 0.85 border -1
set boxwidth 0.32
set datafile separator '\\t'
{settings}
plot {plot.replace('DATA', repr(name + '.tsv'))}
'''
        gp.write_text(script)
        subprocess.run(['gnuplot', gp.name], cwd=output, check=True)
        charts.append(dict(name=name, title=title, subtitle=subtitle, columns=columns, rows=len(data)))

    selected = pub + '/selected_async_run'
    components = ['order_encoding', 'matching', 'oms_intent_transition', 'execution_accounting',
                  'risk_reservation', 'intent_journal_enqueue', 'tick_to_order_ready']
    data = []
    for index, component in enumerate(components):
        r = latency(selected, component)
        label = ['Encoding', 'Matching', 'OMS intent', 'Accounting', 'Risk', 'WAL enqueue', 'Order ready'][index]
        data.append([index, label, r['p50_ns'], r['p99_ns']])
    chart('native_components', 'Native component timing', 'Selected async burst · 1,000 samples/stage · overlapping scopes are not additive',
          data, ['index','component','p50_ns','p99_ns'],
          "DATA using ($1-0.17):3:xticlabels(2) with boxes ls 1 title 'p50', '' using ($1+0.17):4 with boxes ls 2 title 'p99'",
          "set logscale y\nset ylabel 'Nanoseconds (log scale)'\nset xtics norotate offset 0,-0.5")
    data = []
    for i, mode in enumerate(['aapl','market']):
        r = latency(hist + '/' + mode + '_instrumented','book_combined')
        data.append([i, 'AAPL' if i == 0 else 'Full market', r['p50_ns'], r['p99_ns'], r['p999_ns'], r['p9999_ns']])
    chart('order_book', 'Isolated historical book mutation', 'First 131,072 retained timings/run · historical workload, separate from financial owner',
          data, ['index','workload','p50_ns','p99_ns','p999_ns','p9999_ns'],
          "DATA using 1:3:xticlabels(2) with linespoints ls 1 title 'p50', '' using 1:4 with linespoints ls 2 title 'p99', '' using 1:5 with linespoints ls 3 title 'p99.9', '' using 1:6 with linespoints lc rgb '#7c3aed' title 'p99.99'",
          "set logscale y\nset ylabel 'Nanoseconds (log scale)'\nset xrange [-0.2:1.2]")
    payload = source(pub + '/after/memory/tick_to_fill_ns.bin').read_bytes()
    samples = sorted(x[0] for x in struct.iter_unpack('<Q', payload))
    chart('native_fill_cdf', 'Native simulated fill distribution', f'Memory mode · {len(samples):,} retained ticks · service only; excludes input queue',
          [[value/1000, (i+1)/len(samples)] for i,value in enumerate(samples)], ['service_us','fraction'],
          "DATA using 1:2 with lines ls 1 title 'Empirical CDF'",
          "set logscale x\nset xlabel 'Tick to first-leg fill publication (µs, log scale)'\nset ylabel 'Cumulative fraction'\nset yrange [0:1]")
    selected_modes = [('strict',pub+'/after/strict'),('group (repeat 1)',pub+'/bounded_groups/b4_0'),
                      ('group (repeat 2)',pub+'/bounded_groups/b4_1'),('async, paced 64/s',pub+'/loads/async_confirm_0_1')]
    data = []
    for i,(name,path) in enumerate(selected_modes):
        r=latency(path);data.append([i,name,float(r['p50_ns'])/1e6,float(r['p99_ns'])/1e6])
    chart('durable_execution', 'Execution publication with persistence', 'Separate configurations · 1,000 ticks/run · async publication may precede execution sync',
          data,['index','mode','p50_ms','p99_ms'],
          "DATA using ($1-0.17):3:xticlabels(2) with boxes ls 1 title 'p50', '' using ($1+0.17):4 with boxes ls 2 title 'p99'",
          "set ylabel 'Service latency (ms)'\nset yrange [0:*]\nset xtics rotate by -15 right")
    for mode in ('strict','group'):
        data=[]
        for i,stage in enumerate(('before','after')):
            r=latency(pub+'/'+stage+'/'+mode)
            data.append([i,stage,float(r['p50_ns'])/1e6,float(r['p99_ns'])/1e6])
        chart('before_after_'+mode, 'Before / after '+mode+' persistence',
              'Same mode/batch/window/follower · 1,000 ticks each · sequential runs, storage variation remains',
              data,['index','version','p50_ms','p99_ms'],
              "DATA using ($1-0.17):3:xticlabels(2) with boxes ls 1 title 'p50', '' using ($1+0.17):4 with boxes ls 2 title 'p99'",
              "set ylabel 'Service latency (ms)'\nset yrange [0:*]")
    rates=read(pub+'/operating_rates.json');data=[];queue=[]
    for i,(mode,result) in enumerate(rates['modes'].items()):
        for rep,path in enumerate(result['confirmations']):
            folder=pub+'/loads/'+Path(path).name
            d=read(folder+'/native_execution.json');q=latency(folder,'scheduled_arrival_to_fill')
            data.append([d['achieved_ticks_per_second'],float(q['p99_ns'])/1e6,mode,rep])
            queue.append([i,f"{mode} {result['rate']:g}/s",float(q['p99_ns'])/1e6,rep])
    chart('throughput_latency','Paced achieved rate versus queue-inclusive p99',
          'Two confirmations/mode · finite operating points, not maximum capacities · ≥1,000 samples each',
          data,['achieved_ticks_s','arrival_p99_ms','mode','repeat'],
          ", ".join(f"DATA using 1:(strcol(3) eq '{mode}' ? $2 : 1/0) with points ls {i+1} title '{mode}'"
                    for i, mode in enumerate(('memory', 'strict', 'group', 'async'))),
          "set logscale xy\nset xrange [10:2000]\nset yrange [0.07:50]\nset xlabel 'Achieved hedged ticks/s (log scale)'\nset ylabel 'Scheduled arrival to fill p99 (ms, log scale)'")
    chart('queue_inclusive','Queue-inclusive latency at confirmed operating points',
          'Two independent repeats/mode · ≥1,000 samples/run · strict/group exceed 10 ms stretch target',
          queue,['index','mode_rate','p99_ms','repeat'],
          "DATA using ($1-0.17):($4==0?$3:1/0):xticlabels(2) with boxes ls 1 title 'Repeat 1', '' using ($1+0.17):($4==1?$3:1/0) with boxes ls 2 title 'Repeat 2'",
          "set logscale y\nset ylabel 'Milliseconds (log scale)'\nset xtics norotate")
    data=[]
    for i in range(3):
        d=read(hist+f'/market_throughput_{i}/counts.json')
        seconds=d['wall_seconds'];data.append([i,'Run '+str(i+1),d['records_scanned']/seconds/1e6,seconds])
    chart('historical_throughput','Full-market historical replay throughput',
          '268,744,780 records/run · uninstrumented · file/book/strategy path, not durable trading throughput',
          data,['index','run','million_records_s','wall_s'],
          "DATA using 1:3:xticlabels(2) with boxes ls 1 title 'Records per second'",
          "set ylabel 'Million records/s'\nset yrange [0:1.7]")
    resources=read(pub+'/final_soak/resources.json')
    chart('memory','Final soak process-tree memory',
          '900 resource samples · Python orchestrator + native child summed RSS; shared pages may count twice',
          [[r['elapsed_seconds'],r['rss_kib']/1024] for r in resources],['elapsed_s','rss_mib'],
          "DATA using 1:2 with lines ls 1 title 'Summed RSS'",
          "set xlabel 'Elapsed seconds'\nset ylabel 'MiB'\nset yrange [0:*]")
    fail=read('results/production/2026-12-19/final/failover_results.json')['measurements']
    chart('local_failover','Historical local fenced takeover',
          'Python reference · three SIGKILL trials · prior timeout already suspected failure; not multi-host HA',
          [[r['repeat'],'Run '+str(r['repeat']+1),r['total_ns']/1e6] for r in fail],['index','run','total_ms'],
          "DATA using 1:3:xticlabels(2) with boxes ls 1 title 'Local takeover total'",
          "set ylabel 'Milliseconds'\nset yrange [0:25]")
    windows=rows(pub+'/final_soak/queue_windows.csv')
    chart('soak_stability','Final strict soak delivery and sampled backlog',
          '900.230 s · 4 ticks/s · 3,601 completed, 0 rejected, peak queue 1 · 786 queue windows',
          [[int(r['elapsed_ns'])/1e9,r['offered'],r['completed'],r['occupancy']] for r in windows],
          ['elapsed_s','offered','completed','occupancy'],
          "DATA using 1:2 with lines ls 2 title 'Offered', '' using 1:3 with lines ls 1 title 'Completed', '' using 1:4 axes x1y2 with lines ls 3 title 'Sampled queue'",
          "set xlabel 'Elapsed seconds'\nset ylabel 'Cumulative hedged ticks'\nset y2label 'Queued ticks'\nset y2range [0:2]\nset y2tics 1\nset yrange [0:*]")
    (output/'manifest.json').write_text(json.dumps(dict(charts=charts,inputs=SOURCES,
        generator_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        generator='scripts/release_charts.py; GNUplot SVG; no invented samples'),indent=2)+'\n')
    print(f'{len(charts)} charts generated')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'docs/assets/performance')
    main(parser.parse_args().output.resolve())

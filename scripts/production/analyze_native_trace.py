"""Join native tick boundaries to journal syscall-wall intervals, off path."""
import argparse
from bisect import bisect_right
import csv
import json
import math
from pathlib import Path

def analyze(path):
    path=Path(path)
    rows=list(csv.DictReader((path/'journal_trace.csv').open()))
    pending={};intervals=[]
    for row in rows:
        seq=int(row['sequence']);stage=int(row['stage']);now=int(row['time_ns'])
        if stage in (1,3):pending[stage]=(seq,now)
        elif stage in (2,4):
            began=pending.pop(stage-1,None)
            if not began or began[0]!=seq or now<began[1]:raise ValueError('unpaired journal trace')
            intervals.append((began[1],now,seq,'write' if stage==2 else 'sync'))
    trace=json.loads((path/'native_execution.json').read_text())['trace']
    if trace['journal_overflow'] or trace['tick_overflow']:raise ValueError('trace truncated; attribution refused')
    result=[];ends=[item[1] for item in intervals]
    for tick in csv.DictReader((path/'tick_trace.csv').open()):
        tick={k:int(v) for k,v in tick.items()};start=tick['began_ns'];end=tick['published_ns']
        overlap=dict(write=0,sync=0)
        first=bisect_right(ends,start)
        for a,b,sequence,kind in intervals[first:]:
            if a>=end:break
            if sequence>=tick['first_record'] and sequence<=tick['last_record']:
                overlap[kind]+=max(0,min(end,b)-max(start,a))
        elapsed=end-start
        result.append(dict(index=tick['index'],tick_to_fill_ns=elapsed,scheduled_to_fill_ns=end-tick['due_ns'],
                           pre_service_ns=start-tick['due_ns'],write_overlap_ns=overlap['write'],
                           sync_overlap_ns=overlap['sync'],other_wall_ns=elapsed-overlap['write']-overlap['sync'],
                           sync_fraction=overlap['sync']/elapsed if elapsed else 0))
    def quantiles(values):
        values=sorted(values)
        return {label:values[max(0,math.ceil(q*len(values))-1)] if values and len(values)>=n else None
                for label,q,n in [('p50',.5,1),('p95',.95,1),('p99',.99,1000),('p999',.999,10000)]}
    slow=sorted(result,key=lambda x:x['tick_to_fill_ns'],reverse=True)
    summary=dict(status='PASS',ticks=len(result),trace_truncated=False,
                 interpretation='Observed overlap of native owner tick intervals with writer write/fdatasync wall intervals. Sync wall time includes descheduling and kernel/device waits; this does not isolate NAND/controller latency or explain an untraced historical run.',
                 tick_to_fill_ns=quantiles([r['tick_to_fill_ns'] for r in result]),
                 sync_fraction=quantiles([r['sync_fraction'] for r in result]),
                 slowest_ticks=slow[:20])
    (path/'trace_analysis.json').write_text(json.dumps(summary,indent=2)+'\n')
    with (path/'tick_attribution.csv').open('w') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(result[0]) if result else ['index']);writer.writeheader();writer.writerows(result)
    return summary

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('path',type=Path);args=parser.parse_args()
    print(json.dumps(analyze(args.path),indent=2))

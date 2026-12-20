"""Paired measurements of existing heap/pool modes; never changes defaults."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import time


def run(output,binary,dataset,cpu=2,count=25000000,repetitions=3):
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    if not 1<=count<=268744780 or not 1<=repetitions<=10:raise ValueError('candidate bounds')
    summary=dict(status='RUNNING',records_requested=count,repetitions=repetitions,trials=[],
                 binary_sha256=hashlib.sha256(Path(binary).read_bytes()).hexdigest(),
                 decision='Existing pooled mode remains opt-in; no default or data structure changes')
    def save():(output/'candidate_results.json').write_text(json.dumps(summary,indent=2)+'\n')
    def trial(name,pooled,verify=False):
        target=output/name
        command=['taskset','-c',str(cpu),str(binary),'--dataset',str(dataset),'--full-market','--no-instrumentation','--max-records',str(count),'--output',str(target)]
        if pooled:command+=['--pooled']
        if verify:command+=['--verify']
        start=time.monotonic()
        with (output/(name+'.log')).open('w') as log:result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=3600)
        if result.returncode:raise RuntimeError(name+' failed')
        data=json.loads((target/'counts.json').read_text())
        if data.get('records_scanned')!=count or data.get('error') or data.get('malformed'):raise RuntimeError('candidate input/completeness failure')
        summary['trials'].append(dict(name=name,pooled=pooled,verify=verify,command=command,elapsed_seconds=time.monotonic()-start,counts=data));save()
    try:
        for repetition in range(repetitions):
            for pooled in ((False,True) if repetition%2==0 else (True,False)):
                trial(('pool' if pooled else 'heap')+'_'+str(repetition),pooled)
        trial('pool_reference',True,True)
        compare=('records_scanned','bytes_consumed','book_events','orders','instruments','active_orders','event_digest')
        reference=summary['trials'][0]['counts']
        if any(any(t['counts'][key]!=reference[key] for key in compare) for t in summary['trials']):raise RuntimeError('candidate differential/reference mismatch')
        summary['median_records_per_second']={name:statistics.median(t['counts']['records_per_second'] for t in summary['trials'] if t['pooled']==pooled and not t['verify']) for name,pooled in (('heap',False),('pool',True))}
        summary['status']='PASS';summary['scope']='Prefix-only allocator candidate comparison; not full-day peak-throughput acceptance'
    except (Exception,KeyboardInterrupt) as error:summary.update(status='FAIL',error=str(error));raise
    finally:save()
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--binary',type=Path,required=True);parser.add_argument('--dataset',type=Path,required=True)
    parser.add_argument('--cpu',type=int,default=2);parser.add_argument('--count',type=int,default=25000000);parser.add_argument('--repetitions',type=int,default=3)
    args=parser.parse_args();result=run(args.output,args.binary.resolve(),args.dataset.resolve(),args.cpu,args.count,args.repetitions)
    print(json.dumps(dict(status=result['status'],median_records_per_second=result['median_records_per_second']),indent=2))


if __name__=='__main__':main()

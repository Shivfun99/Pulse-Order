"""Publish compact evidence and refresh the repository's native migration report.

Reads completed result files only. Running/failed soaks never become PASS by
inference from progress. Does not publish binaries, WALs or the market dataset.
"""
import argparse
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[2]
BEGIN='<!-- native-migration:begin -->'
END='<!-- native-migration:end -->'

def read(path):
    return json.loads(path.read_text()) if path.exists() else None

def latency(path):
    if not path.exists():return {}
    with path.open() as stream:return {r['component']:r for r in csv.DictReader(stream)}

def number(value,scale=1):
    return '—' if value in (None,'') else f'{float(value)/scale:,.3f}'

def publish(raw,acceptance,output):
    raw=Path(raw).resolve();acceptance=Path(acceptance).resolve();output=Path(output).resolve()
    output.mkdir(parents=True,exist_ok=True)
    stage=read(acceptance/'stage_results.json') or dict(status='NOT TESTED',commands=[])
    modes={name:read(acceptance/name/'native_execution.json') for name in ('memory','strict','group','async')}
    mode_latency={name:latency(acceptance/name/'latency.csv') for name in modes}
    soaks={seconds:read(acceptance/('soak_'+str(seconds)+'s')/'native_execution.json') for seconds in (900,3600)}
    historical=read(raw/'full_reference/counts.json')
    load=read(acceptance/'load/load_results.json')
    trace_folder='trace_current' if (raw/'trace_current/trace_analysis.json').exists() else 'trace_strict'
    trace=read(raw/trace_folder/'trace_analysis.json')
    baseline=read(ROOT/'results/local/native_migration_before_20261219/stage_results.json')
    commands={r['name']:r for r in stage.get('commands',[])}
    tests_ok=commands.get('all_tests',{}).get('exit_code')==0
    native_ok=bool(modes['strict'] and modes['strict']['status']=='PASS')
    financial_ok=native_ok and modes['strict'].get('published_fills')==modes['strict'].get('executions')
    def gate(n,title,passed,evidence,partial=False):
        return dict(gate=n,title=title,status='PASS' if passed else 'PARTIAL' if partial else 'NOT TESTED',evidence=evidence)
    gates=[
        gate(1,'Native journal in actual execution',native_ok,'strict/native_execution.json'),
        gate(2,'Native accounting in actual execution',financial_ok,'strict/native_execution.json; native differential CTest'),
        gate(3,'Native coordinated snapshot/recovery',tests_ok,'all_tests.log: native_execution, native_feed, native_recovery'),
        gate(4,'Native OMS and portfolio risk together',tests_ok and financial_ok,'native_execution CTest; strict native pipeline'),
        gate(5,'Complete native tick-to-fill measured',bool(modes['memory']),'memory/latency.csv'),
        gate(6,'Strict durable tick-to-fill measured',bool(modes['strict']),'strict/latency.csv'),
        gate(7,'Group durable tick-to-fill measured',bool(modes['group']),'group/latency.csv'),
        gate(8,'Queue-inclusive controlled sustained load',bool(load and len(load.get('trials',[]))==14),
             'load/load_results.json; per-trial queue_windows.csv (measurement gate, not an SLO pass)'),
        gate(9,'Existing correctness guarantees verified',tests_ok,'37 CTest checks, including 44 reference production tests; native differential and lifecycle cases'),
        gate(10,'Integrated native crash recovery',tests_ok,'native_recovery CTest: 24 SIGKILL boundaries + takeover/corruption/quota; native_standby'),
        gate(11,'Full historical independent reference',bool(historical and historical.get('complete_to_eof') and
             historical.get('records_scanned')==268744780 and historical.get('event_digest')==3365594997603508311),
             str(raw/'full_reference/counts.json')+'; book/reference path, not all-market durable OMS'),
        gate(12,'15-minute and one-hour native soaks',all(r and r['status']=='PASS' for r in soaks.values()),
             'soak_900s/native_execution.json; soak_3600s/native_execution.json',partial=any(soaks.values()))]
    for seconds,result in soaks.items():
        if result and result['status']=='FAIL':gates[-1]['status']='FAIL'
    original=read(ROOT/'results/production/2026-12-19/final/production_readiness.json')
    score=sum(c['awarded_points'] for c in original['criteria'])
    assert score==79 and sum(c['weight'] for c in original['criteria'])==100
    rubric=dict(score=score,denominator=100,production_ready=False,
                interpretation='Original repository-wide criteria and weights retained; no extra points for native migration. Includes retained Python reference capabilities, not certification of the native owner alone.',
                categories=original['categories'],criteria=original['criteria'])
    (output/'readiness.json').write_text(json.dumps(rubric,indent=2)+'\n')
    summary=dict(updated=datetime.now(ZoneInfo('Asia/Kolkata')).isoformat(),
        migration_scope='Integrated native local financial simulator; not a certified/live deployment or replacement of the Python operator service',
        status='PASS' if all(g['status']=='PASS' for g in gates) else 'PARTIAL',
        gates=gates,stage_status=stage['status'],readiness=79,soaks=soaks,historical=historical,
        native_modes=modes,trace=trace,load_status=load.get('status') if load else 'NOT TESTED')
    (output/'completion_gates.json').write_text(json.dumps(summary,indent=2)+'\n')
    sources=[]
    def copy(source,name):
        if source.exists():
            target=output/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
            sources.append(dict(source=str(source),published=name,sha256=hashlib.sha256(target.read_bytes()).hexdigest()))
    for name in modes:
        for filename in ('native_execution.json','latency.csv','identity.json','queue_windows.csv'):
            copy(acceptance/name/filename,name+'/'+filename)
    for seconds in soaks:
        folder='soak_'+str(seconds)+'s'
        for filename in ('native_execution.json','latency.csv','identity.json','progress.json','queue_windows.csv'):
            copy(acceptance/folder/filename,folder+'/'+filename)
    for name in ('all_tests','asan_tests','tsan_tests'):copy(acceptance/(name+'.log'),name+'.log')
    for source,name in ((acceptance/'stage_results.json','stage_results.json'),
                        (raw/'full_reference/counts.json','historical_reference.json'),
                        (raw/trace_folder/'trace_analysis.json','trace_analysis.json'),
                        (raw/trace_folder/'identity.json','trace_identity.json'),
                        (raw/'trace_strict/trace_analysis.json','earlier_contended_trace_analysis.json'),
                        (raw/'failed_1h_recovered/recovery.json','failed_soak_recovery.json'),
                        (raw/'soak_final_1h/native_execution.json','failed_soak.json'),
                        (raw/'preservation.json','preservation.json'),
                        (acceptance/'load/load_results.json','load_results.json')):copy(source,name)
    if load:
        for trial in load['trials']:
            path=Path(trial['evidence']);name='load/'+path.name
            for filename in ('native_execution.json','latency.csv','queue_windows.csv','identity.json','process.log'):
                copy(path/filename,name+'/'+filename)
    (output/'evidence_sources.json').write_text(json.dumps(sources,indent=2)+'\n')
    report=[BEGIN,'# Native execution migration — 20 December 2026','',
        '**Current gate status: '+summary['status']+'. Repository checklist: 79/100.**',
        'The financial simulation now runs inside the existing native executable. Python is outside steady per-order execution. '
        'This does not establish production readiness, a live gateway, zero-copy networking or stable tail latency.','',
        '[Architecture, contracts and exact commands](NATIVE_EXECUTION.md) · '
        '[Machine-readable gates](../'+str(output.relative_to(ROOT))+'/completion_gates.json)','',
        '## What was integrated','',
        'The previously separate journal/accounting/snapshot kernels lacked a native portfolio owner, durable OMS transitions, '
        'execution identity retention and coordinated venue/book replay. `ExecutionEngine` now supplies that owner. Native MoldUDP64 A/B arbitration feeds '
        'ITCH/book/strategy; risk and OMS reserve exposure, encode the order and wait for durable intent before matching. '
        'Execution accounting and identities enter the same WAL before strict/group publication into bounded response queues. '
        'Native prefix snapshots recover book/feed cursor, portfolio and simulator together. A native local follower verifies '
        'records and can promote only by acquiring the original WAL fence.','',
        'Removed from this mode: per-order Python risk/accounting, recursive state copies, JSON/hex RPC, pipe reads/writes, '
        'native subprocess round trips and SQLite client/venue commits. The Python implementation is retained as an independent '
        'reference; its operator service and OUCH/Soup subset have not been silently converted to a deployed native gateway.','',
        '## Latency and persistence diagnosis','']
    if baseline:
        before=baseline['results']['integrated']['tick_to_committed_fill']
        report+=['Reproducing the old durable profile on CPU 4 processed 1,000 hedged ticks. Python committed-fill p50/p99 were '
                 f"**{number(before['p50_ns'],1e6)}/{number(before['p99_ns'],1e6)} ms**. The earlier repeated median-of-medians was 4.644 ms. "
                 'Storage, scheduling and overlapping work vary, so separate runs are not a controlled causal speedup estimate.','']
    report+=['Prior profiling found repeated SQLite commits, state copying and native pipe RPC. The new path removes those interpreter/IPC boundaries, '
             'but required write/sync latency remains. The workspace is USB ZEB-SD13/ext4, not the internal NVMe.','']
    if trace:
        slow=trace['slowest_ticks'][0]
        report +=[f"A paired 2,000-tick native trace measured sync overlap median **{number(trace['sync_fraction']['p50']*100)}%** of tick-to-fill wall time. "
                 f"Its slowest tick took **{number(slow['tick_to_fill_ns'],1e6)} ms**: "
                 f"{number(slow['write_overlap_ns'],1e6)} ms overlapped write, {number(slow['sync_overlap_ns'],1e6)} ms overlapped fdatasync, "
                 f"and {number(slow['other_wall_ns'],1e6)} ms remained outside those intervals. "
                 'Syscall wall time includes kernel/device waits and descheduling; it is not a measurement of physical flash latency.','']
    report+=['The historical **94.139 ms fill p99 / 3.222 s queue-inclusive p99** run has no paired stage/syscall trace, '
             'so its exact individual causes cannot be recovered from aggregate percentiles. Current traces demonstrate I/O-dominated '
             'native slow intervals, and saturation tests explicitly account for offered work and backlog. An unpaced burst that '
             'offers work faster than durable service accumulates seconds of queueing; that does not establish capacity at that offered rate.','',
             '| Native mode | Tick→fill p50 | Tick→fill p99 | Hedged ticks/s | Contract |',
             '|---|---:|---:|---:|---|']
    for name,result in modes.items():
        row=mode_latency[name].get('tick_to_fill_publication',{})
        report.append(f"| {name} | {number(row.get('p50_ns'),1e3)} µs | {number(row.get('p99_ns'),1e3)} µs | "
                      f"{number(result.get('achieved_ticks_per_second')) if result else '—'} | "+
                      ('Durable intent and execution publication' if name in ('strict','group') else 'No execution-publication durability claim')+' |')
    report+=['','Each hedged tick submits two orders. Tick→fill ends at publication of the first leg; hedge time, whole-run throughput '
             'and scheduled-arrival latency are reported separately. Group/async batching differs from strict batch 1. '
             'No timer overhead is subtracted and no slow samples are filtered.','',
             'The four mode runs retain 1,000 tick samples each: p99 is published; p99.9 and p99.99 are not supported '
             'by those sample counts. Individual stage medians overlap and must not be added to reconstruct end-to-end latency.','',
             '| Component and mode | Samples | p50 | p99 |',
             '|---|---:|---:|---:|']
    components=(('memory','tick_to_order_ready','Tick→order ready'),
                ('memory','risk_reservation','Risk reservation'),
                ('memory','oms_intent_transition','OMS intent transition'),
                ('memory','order_encoding','Order encoding'),
                ('memory','matching','Simulated matching'),
                ('memory','execution_accounting','Execution accounting'),
                ('strict','intent_journal_enqueue','Journal enqueue'),
                ('strict','journal_write_batch','Journal batch write'),
                ('strict','fdatasync_batch','Journal batch fdatasync'),
                ('strict','journal_queue_wait','Journal queue wait'),
                ('strict','publication_durable_wait_batch','Durability wait before publication'))
    for mode,key,label in components:
        row=mode_latency[mode].get(key,{})
        report.append(f"| {label} ({mode}) | {row.get('samples','—')} | "
                      f"{number(row.get('p50_ns'),1e3)} µs | {number(row.get('p99_ns'),1e3)} µs |")
    report+=['','The following unpaced 1,000-tick bursts include waiting for earlier ticks in the bounded input queue. '
             'They are saturation diagnostics, not latency at a sustained offered market rate. Paced tests follow below.','',
             '| Mode | Scheduled arrival→fill p50 | Scheduled arrival→fill p99 |',
             '|---|---:|---:|']
    for name in modes:
        row=mode_latency[name].get('scheduled_arrival_to_fill',{})
        report.append(f"| {name} | {number(row.get('p50_ns'),1e6)} ms | {number(row.get('p99_ns'),1e6)} ms |")
    report+=['',
             '## Loads, tails and resource bounds','']
    if load:
        report+=['The complete durable path was offered 25%, 50%, 75%, 90%, 100%, 110% and 150% of its finite saturation calibration, '
                 'for strict and group modes. The per-trial CSVs retain p50/p95/p99/p99.9/p99.99 only when sample counts support them. '
                 'The queue has 8,192 slots, explicit offer/reject/completion counters, arrival/dequeue ages, high water and one-second windows. '
                 'Stale overload halts admission; failed and partial trials remain included.','',
                 '| Mode | Fraction | Offered ticks/s | Achieved ticks/s | Result | Queue-inclusive p99 |',
                 '|---|---:|---:|---:|---|---:|']
        for trial in load['trials']:
            q=latency(Path(trial['evidence'])/'latency.csv').get('scheduled_arrival_to_fill',{})
            report.append(f"| {trial['mode']} | {trial['fraction']*100:g}% | {number(trial['rate'])} | "
                          f"{number(trial['achieved_ticks_per_second'])} | {trial['status']} | {number(q.get('p99_ns'),1e6)} ms |")
        report+=['','Highest tested finite sustained rates: `'+str(load.get('highest_tested_sustained_rate',{}))+'`. '
                 'These short trials and their actual background workload do not prove an infinite-duration maximum. '
                 'The nonmonotonic successes and failures show storage/scheduling variability; a stable capacity ceiling '
                 'has not been established. A delivery PASS does not mean the 10 ms queue p99 objective passed.','']
    else:report+=['The current controlled load sweep has not finished. No sustainable-rate claim is made.','']
    report+=['## Correctness, recovery and soaks','',
             'The reference differential suite compares 3,105 transitions across 600 randomized orders, including early/partial fills, '
             'replacement outcomes, cancellation races and duplicates after terminal recycling. The existing 100,000-fill Fraction '
             'accounting comparison is retained. Integrated tests exercise 24 real SIGKILL cases across strict/group/async, '
             'plus shared-storage takeover, corruption, quota failure and full book/feed/financial snapshot restore. '
             'Strict/group output consumers verify each published response has crossed its required durability watermark.','',
             'The first contended one-hour attempt **failed after 72.001 s** at the one-second freshness guard. It completed '
             '283 hedged ticks plus one filled buy: position +10, cash −6,670, cost 1,010 and realized PnL −5,660. '
             'The unsubmitted hedge remained reserved. Reconciliation on a copy rejected that unsent intention without a resend; '
             'position and 567 executions remained unchanged. The original failed WAL is preserved.','',
             '| Final soak | Status | Actual elapsed | Complete hedged ticks | Published fills | Native peak RSS |',
             '|---|---|---:|---:|---:|---:|']
    for seconds,result in soaks.items():
        report.append(f"| {seconds}s | {result['status'] if result else 'NOT FINISHED'} | "
                      f"{number(result.get('elapsed_seconds')) if result else '—'} s | {result.get('completed','—') if result else '—'} | "
                      f"{result.get('published_fills','—') if result else '—'} | {number(result.get('rss_kib'),1024) if result else '—'} MiB |")
    report+=['','| Completed soak | Tick→fill p50 / p99 | Queue-inclusive p50 / p99 | Process-tree peak RSS |',
             '|---|---:|---:|---:|']
    for seconds,result in soaks.items():
        if not result:continue
        folder=acceptance/('soak_'+str(seconds)+'s')
        q=latency(folder/'latency.csv')
        fill=q.get('tick_to_fill_publication',{});queue=q.get('scheduled_arrival_to_fill',{})
        identity=read(folder/'identity.json') or {}
        rss=identity.get('process_tree',{}).get('peak_rss_kib')
        report.append(f"| {seconds}s ({result['status']}) | {number(fill.get('p50_ns'),1e6)} / "
                      f"{number(fill.get('p99_ns'),1e6)} ms | {number(queue.get('p50_ns'),1e6)} / "
                      f"{number(queue.get('p99_ns'),1e6)} ms | {number(rss,1024)} MiB |")
    report+=['','Per-run identity files include summed Python-orchestrator/native-child RSS, thread/descriptor peaks and resource samples. '
             'The 24-hour soak is **NOT TESTED**; its exact continuation command is in the native execution guide.','']
    if historical:
        report +=[f"Full independent-reference replay reached **{historical['records_scanned']:,} records**, "
                  f"{historical['book_events']:,} book events and {historical['instruments']:,} symbols, with "
                  f"{historical['reference_checks']} comparisons and digest **{historical['event_digest']}**. "
                  f"It took {historical['wall_seconds']:.3f} s in reference mode, with overlapping work and CPU migration. "
                  'This is not a fresh maximum-throughput or all-market durable OMS claim. The earlier maximum-throughput median '
                  'was 1.429M records/s; the book implementation was preserved.','']
    report+=['## Mandatory completion gates','', '| Gate | Status | Evidence |','|---|---|---|']
    for g in gates:report.append(f"| {g['gate']}. {g['title']} | {g['status']} | {g['evidence']} |")
    report+=['','## Readiness and remaining limits','',
             'Recalculating the original unchanged weighted criteria retains **79/100**. No points were added for migration. '
             'This is a repository-wide checklist that includes retained reference capabilities, not native deployment certification. '
             'External OUCH conformance, operator-service migration, all-market durable financial replay, multi-host HA, journal '
             'rotation/compaction, independent review and physical wire/zero-copy measurements remain outside the verified scope. '
             'The 2 µs native median, 1 ms strict median, 5 ms durable p99 and 10 ms queue p99 are stretch objectives, not claims. '
             'Full-pipeline zero allocation is not established.','',
             'All previous evidence and uncommitted work remain on main. No commit, push, branch, real trade, NIC/driver change, '
             'IOMMU change or security weakening was performed.','',END,'',
             'The December 19 assessment below is retained as historical evidence; its candidate-only status predates the native owner.','']
    target=ROOT/'docs/IMPROVEMENT_REPORT.md';old=target.read_text()
    if BEGIN in old:old=old.split(END,1)[1].lstrip()
    archive_note='The December 19 assessment below is retained as historical evidence; its candidate-only status predates the native owner.'
    if old.startswith(archive_note):old=old[len(archive_note):].lstrip()
    target.write_text('\n'.join(report)+old)
    (output/'README.md').write_text('# Native migration evidence\n\n'+
        'Compact completed evidence; binaries, WALs and data remain private under `results/local`.\n\n'+
        '[Current report](../../../../docs/IMPROVEMENT_REPORT.md) · [Gates](completion_gates.json) · [Readiness](readiness.json)\n')
    return summary

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--raw',type=Path,required=True);parser.add_argument('--acceptance',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    print(json.dumps({k:v for k,v in publish(args.raw,args.acceptance,args.output).items() if k in ('status','stage_status','readiness')}))

"""Curate this hardening pass without changing earlier evidence or its rubric."""
import argparse
import copy
import csv
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import pstats
import re
import shutil
import statistics
import subprocess

ROOT=Path(__file__).resolve().parents[2]


def generate(run,output,refresh=False):
    run=Path(run).resolve();output=Path(output).resolve()
    baseline=ROOT/'results/production/2026-12-19/final'
    if output==baseline or baseline in output.parents:raise ValueError('prior evidence is immutable')
    output.mkdir(parents=True,exist_ok=refresh)
    def load(path,default=None):
        path=Path(path)
        return json.loads(path.read_text()) if path.is_file() else default
    def dump(name,value):(output/name).write_text(json.dumps(value,indent=2)+'\n')
    def rows(name,data,fields=None):
        fields=fields or list(dict.fromkeys(key for row in data for key in row)) or ['status']
        with (output/name).open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(data)
    def readcsv(path):return list(csv.DictReader(Path(path).open())) if Path(path).is_file() else []
    def keep(relative,destination=None):
        source=run/relative
        if source.is_file():
            target=output/(destination or relative);target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)

    trials=[]
    for mode in ('before','after'):
        for repetition in range(3):
            data=load(run/f'uninstrumented_{mode}_{repetition}/integrated_results.json')
            if data:trials.append(dict(mode=mode,repetition=repetition,**data))
    summary={mode:dict(tick_to_fill_p50_median_ns=statistics.median(d['tick_to_committed_fill']['p50_ns'] for d in trials if d['mode']==mode),
                       tick_to_fill_p99_median_ns=statistics.median(d['tick_to_committed_fill']['p99_ns'] for d in trials if d['mode']==mode)) for mode in ('before','after')}
    comparison=dict(trials=trials,summary=summary,observed_p50_change_fraction=summary['after']['tick_to_fill_p50_median_ns']/summary['before']['tick_to_fill_p50_median_ns']-1,
                    contract='Same native binary, 1000 synthetic ticks + 1000 hedges, FULL client and venue SQLite commits, CPU 4; AB/BA/AB order.',
                    limitations='Single laptop, no fixed clocks or isolated storage; initial tests overlapped some trials. Observed change is not an institutional SLO or clean attribution of every tail.')
    dump('baseline_comparison.json',comparison)
    profiles={name:load(run/name/'profile_summary.json') for name in ('profile_before','profile_after','profile_batched','profile_wall_samples')}
    dump('profiling_results.json',profiles)
    keep('profile_wall_samples/latency_breakdown.csv','latency_breakdown.csv')
    for name in ('wall_flamegraph.svg','wall_stacks.folded','profile.txt','exclusive_time.svg'):
        keep('profile_wall_samples/'+name,'profile/'+name)
    dump('profiling_limits.json',dict(native_cpu_flamegraph='BLOCKED: perf_event_paranoid=4; no security settings changed',
         wall_flamegraph='Python wall samples; GIL/scheduler biased, includes waits; no native C call stacks',
         breakdown='Inclusive wrappers overlap. SQL COMMIT includes synchronization and scheduling; no percentile subtraction.',
         unavailable_stages=['Kernel delivery','NIC DMA','physical wire','external exchange','GIL contention attribution','separate C++ decode/book timings inside RPC','individual SQLite fsync distribution']))
    component_directory=run/('components_final' if (run/'components_final/counts.json').exists() else 'components')
    components=readcsv(component_directory/'component_latency.csv');matching=readcsv(component_directory/'exchange_execution_latency.csv')
    rows('native_latency.csv',components+matching)
    dump('oms_benchmark.json',dict(scope='Existing bounded native OMS operations; candidate financial kernel isolated. Not the complete durable native OMS.',results=[r for r in components if r['component'].startswith(('native_oms','native_reservation','candidate_financial'))]))
    dump('risk_benchmark.json',dict(scope='Existing aggregate native RiskGuard only; does not replace full Python risk hierarchy',results=[r for r in components if r['component'].startswith('risk_')]))
    dump('matching_benchmark.json',dict(scope='Local fixed-capacity matching, isolated from persistence and networking',results=matching))
    durable=[]
    for trial in trials:
        for component in ('tick_to_committed_ack','tick_to_committed_fill','hedge_submit_to_fill'):
            durable.append(dict(mode=trial['mode'],repetition=trial['repetition'],component=component,**trial[component]))
    rows('durable_latency.csv',durable)
    journal_directory=run/('journal_final' if (run/'journal_final_metadata.json').exists() and load(run/'journal_final_metadata.json').get('exit_code')==0 else 'journal')
    journal=load(journal_directory/'journal_benchmark.json',dict(status='NOT TESTED'))
    snapshot=load(run/'snapshot/snapshot_benchmark.json',dict(status='NOT TESTED'))
    dump('journal_benchmark.json',journal);dump('snapshot_benchmark.json',snapshot)
    keep(str(journal_directory.relative_to(run)/'journal_latency.csv'),'journal/journal_latency.csv');keep('snapshot/snapshot_latency.csv')
    keep('journal_final_metadata.json');keep('journal/journal_benchmark.json','earlier_journal_benchmark.json')
    dump('durability_profiles.json',dict(
        established=dict(scope='Python durable simulation',policy='SQLite WAL FULL client and venue, before routing/report publication; retained'),
        candidate=dict(scope='Standalone native binary journal, not integrated replacement',record_bytes=96,queue_capacity=1024,max_records_default=1000000,
                       strict='One record per write/sync; durability-required publication waits for durable watermark.',
                       group='Up to 64 records/100us collection window by default; publication waits for group sync watermark.',
                       asynchronous='Enqueue acknowledgement is weaker: records since last successful fdatasync may be lost. 10ms target interval is not a worst-case storage-stall bound.',
                       restart='Validate complete prefix, sequence, version, CRC and padding. Complete unacknowledged records may survive. Torn or corrupt tails halt; no silent truncation.',
                       snapshot='Pinned successful-sync prefix; separate copying/sync, unique atomic publication. No financial/book snapshot association or segment rotation/compaction yet.'),
        power_loss_tested=False,async_sustainable_capacity='NOT ESTABLISHED: benchmark deliberately waits on each window flush'))
    historical=load(run/'market_reference/counts.json',{})
    candidates=load(run/'book_candidates/candidate_results.json',dict(status='NOT TESTED'))
    dump('book_candidates.json',candidates)
    keep('preservation_results.json')
    keep('post_run_system_snapshot.json');keep('fuzz_source_verification.json')
    keep('storage_mounts.json')
    keep('full_cli_smoke/validation_summary.json','cli_smoke_summary.json')
    keep('final_fuzz/source_manifest.json','fuzz_source_manifest.json')
    keep('market_reference/counts.json','historical_reference_counts.json')
    throughput=[dict(component='native_full_day_independent_reference',scope='All market data with independent reference; not durable trading',records=historical.get('records_scanned'),wall_seconds=historical.get('wall_seconds'),units_per_second=historical.get('records_per_second'))]
    throughput += [dict(component='durable_'+d['mode'],scope='Synthetic ticks, each with explicit hedge; FULL client/venue',repetition=d['repetition'],records=d['processed_ticks'],wall_seconds=d['elapsed_seconds'],units_per_second=d['achieved_ticks_per_second']) for d in trials]
    throughput += [dict(component='journal_'+d['profile'],scope='Journal records only, flush-paced observation',window=d['window'],records=d['records'],wall_seconds=d['wall_ns']/1e9,units_per_second=d['records_per_second']) for d in journal.get('trials',[])]
    throughput += [dict(component='book_candidate_'+d['name'],scope='25M-record prefix, not full-day acceptance',records=d['counts']['records_scanned'],wall_seconds=d['counts']['wall_seconds'],units_per_second=d['counts']['records_per_second']) for d in candidates.get('trials',[])]
    rows('throughput.csv',throughput)
    soak=load(run/'soak_15m_controlled/integrated_results.json',dict(status='RUNNING'))
    failed=load(run/'soak_15m/integrated_results.json',{})
    failure_state=load(run/'soak_15m/failure_state.json',{})
    dump('soak_results.json',dict(controlled=soak,contended_failure=failed,contended_failure_accounting=failure_state,
         conditions='Controlled rerun: CPU4, no concurrent full replay or journal throughput benchmark. Short tests/compilation and CPU3 fuzz campaign overlapped portions; no system isolation.',
         longer_runs='1h/6h/24h/72h NOT TESTED; complete native production data plane not implemented'))
    queue_rows=[]
    for component in ('arrival_lateness','feed_refresh','engine_service','intended_arrival_to_engine_start','queue_inclusive_tick_completion'):
        if component in soak:queue_rows.append(dict(component=component,offered_rate=soak.get('offered_tick_rate'),**soak[component]))
    rows('queue_latency.csv',queue_rows)
    memory=[]
    for sample in soak.get('timeline',[]):
        tree=sample.get('process_tree',{})
        memory.append(dict(elapsed_seconds=sample['elapsed_seconds'],ticks=sample['ticks'],rss_kib=tree.get('rss_kib'),threads=tree.get('threads'),file_descriptors=tree.get('file_descriptors'),queue_backlog=sample.get('queue_backlog')))
    rows('memory_profile.csv',memory)
    recovery=load(run/'cli_recovery/faults/recovery_results.json',{})
    failover=load(run/'cli_recovery/takeover/failover_results.json',{})
    dump('recovery_results.json',recovery);dump('failover_results.json',failover)
    dump('fault_injection_results.json',dict(existing_durable_pipeline=recovery,
         candidate_journal='Final CTest covers four SIGKILL boundaries, injected write/sync failures, bounded saturation, corruption, capacity and fencing.',
         failed_soak='716.838330535 seconds; stale hedge rejected after 2858 complete hedged ticks and one additional buy; +10 position retained, no invented flattening.',
         not_tested=['Actual power loss','multi-host partitions','complete native financial/OMS failover']))
    for relative in ('final_core_tests.log','final_python_tests.json','final_python_tests.log','sanitizer_results.json','sanitizers_final.log','tsan_journal_final.log','tsan_snapshot_final.log','network_capabilities.json'):
        keep(relative)
    dump('sanitizer_results.json',load(run/'sanitizer_results.json',[]))
    fuzz=[]
    for folder,name in (('', 'fuzz_itch_decoder'),('', 'fuzz_journal_accounting'),('final_fuzz','fuzz_itch_decoder'),('final_fuzz','fuzz_journal_accounting')):
        path=run/folder/(name+'.log')
        if not path.exists():continue
        text=path.read_text();done=re.findall(r'Done (\d+) runs in (\d+) second',text);coverage=re.findall(r'cov: (\d+) ft: (\d+)',text)
        fuzz.append(dict(target=name,folder=folder or 'initial_campaign',status='PASS' if done else 'RUNNING',executions=int(done[-1][0]) if done else None,seconds=int(done[-1][1]) if done else None,
                         coverage_counters=int(coverage[-1][0]) if coverage else None,features=int(coverage[-1][1]) if coverage else None))
        keep(str(Path(folder)/(name+'.log')),'fuzz/'+(folder+'_' if folder else '')+name+'.log')
    dump('fuzzing_results.json',dict(campaigns=fuzz,limits='30-minute critical-target campaigns and native full OMS/protocol/config/replication coverage NOT TESTED; counters are instrumentation counters, not line-coverage percentages'))
    baseline_readiness=load(baseline/'production_readiness.json')
    readiness=copy.deepcopy(baseline_readiness)
    readiness.update(timestamp_utc=datetime.now(timezone.utc).isoformat(),baseline_local_score=79,production_ready=False,
                     full_request_complete=False,current_pass='Measured incremental improvements; complete native durable OMS/risk migration remains incomplete',
                     hardware_assessment='r8169 advertises XDP feature mask zero; no hardware timestamps; generic/copy evidence retained',
                     multi_host_assessment='NOT VERIFIED: existing local shared-storage fencing only',certification_assessment='BLOCKED: not Nasdaq certified',live_assessment='BLOCKED: no live routing or deployment approval')
    for criterion in readiness['criteria']:
        criterion['evidence']=['../final/'+path for path in criterion.get('evidence',[])]
        if criterion['requirement']=='At least 15 minutes of integrated durable ITCH-to-fill soak':
            criterion['evidence']=['soak_results.json']
            if soak.get('status')!='PASS' or soak.get('elapsed_seconds',0)<900:
                criterion.update(awarded_points=0,status='NOT VERIFIED ON CURRENT SOURCE',remaining_gap='Current controlled soak has not passed 900 seconds')
    for name,category in readiness['categories'].items():category['verified']=sum(c['awarded_points'] for c in readiness['criteria'] if c['category']==name)
    readiness['final_local_score']=sum(c['verified'] for c in readiness['categories'].values())
    dump('production_readiness.json',readiness)
    protocol_rows=[dict(direction='in',type=kind,lengths=lengths,framing=True,local_route=kind in ('O','X'),semantics='displayed B/S limit subset and full cancel only' if kind in ('O','X') else 'NOT IMPLEMENTED end to end') for kind,lengths in [('O',[48,49]),('U',[47]),('X',[19]),('M',[20])]]
    protocol_rows += [dict(direction='out',type=kind,lengths=[length],framing=True,local_processing=kind in 'AECJI',semantics='subset validation only; not full field conformance') for kind,length in [('S',10),('A',66),('U',80),('C',28),('D',38),('E',40),('B',32),('J',24),('P',23),('I',23),('T',36),('M',28)]]
    dump('protocol_conformance.json',dict(version='OUCH 4.2 October 2025',source='https://www.nasdaqtrader.com/content/technicalsupport/specifications/TradingProducts/OUCH4.2.pdf',rows=protocol_rows,certified=False,
         deviations=['Wire U/M lifecycle absent','Replacement chain cumulative-share semantics not equivalent to internal replacement','Short/auction/attribute handling incomplete','Corrections/broken trades incomplete','49-byte enter customer-type attribute not fully enforced'],
         tests='44 production tests; specification-derived local fixtures, not exchange certification vectors'))
    dump('request_coverage.json',dict(
      verified=['Baseline archive and rubric verification','Repeated instrumented/uninstrumented comparison','Bounded chunked RPC and total deadline','Atomic durable market packet update','Native financial kernel differential checks','Candidate binary journal strict/group/async tests','Candidate prefix snapshots with concurrent appends','Full 268744780-record independent-reference replay','Expanded ASan/UBSan/LeakSan/TSan','5-minute coverage-guided campaigns','Read-only NIC capability discovery'],
      partial=['Stage-by-stage instrumentation: some native/kernel stages remain opaque','Tail latency: retained regression/failure, not resolved SLO','Native production migration: candidate kernels only','Full protocol conformance','Load/capacity sweep for complete durable pipeline','Observability and HA tuning'],
      incomplete=['Complete single-process native durable OMS/risk/execution replacement','Native integrated all-market durability-profile replay','All 10%-200% durable loads','Segment rotation and safe compaction','Independent native execution deduplication/session reconciliation','1h/6h/24h soaks','Multi-host HA','Full OUCH semantics','Dependency vulnerability scan and external review']))
    environment='\n'.join((run/name).read_text() for name in ('git_revision.txt','compiler.txt','hardware.txt','kernel.txt','storage.txt','disk.txt'))
    (output/'environment.txt').write_text(environment+'\nBenchmarks on an untuned shared laptop; individual trial metadata retained in baseline_comparison.json. No NIC/BIOS/IOMMU/security changes.\n')
    sources={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for base in ('apps','include','scripts','tests','docs') for p in (ROOT/base).rglob('*') if p.is_file() and p.suffix in ('.py','.cpp','.hpp','.md','.sh')}
    for name in ('README.md','CMakeLists.txt','CMakePresets.json'):sources[name]=hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
    dump('source_manifest.json',sources)
    before=load(run/'source_manifest_before.json',{})
    current={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for base in ('apps','include','scripts','tests','docs','config','.github') for p in (ROOT/base).rglob('*') if p.is_file() and '__pycache__' not in p.parts}
    for name in ('README.md','CMakeLists.txt','CMakePresets.json','.gitignore'):current[name]=hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
    dump('change_inventory.json',dict(added=sorted(set(current)-set(before)),modified=sorted(name for name in current.keys()&before.keys() if current[name]!=before[name]),removed=sorted(set(before)-set(current))))
    dump('dataset_identity.json',dict(bytes=8251407909,records=268744780,sha256='5d81c2e14a0f748b29c674b6a342796932702034b4dd341e39e9a9ec5bac610f',verification='sha256sum re-run this pass; full EOF record count and digest match prior reference'))
    keep('baseline_verification.json');keep('source_manifest_before.json')
    text=f'''# Measured hardening pass — 19 December 2026

Full institutional-grade request: **INCOMPLETE**. Fixed local checklist:
**{readiness['final_local_score']}/100** (prior 79); not production certification.

Repeated FULL-durable synthetic tick-to-fill median of trial medians:
**{summary['before']['tick_to_fill_p50_median_ns']/1e6:.3f} → {summary['after']['tick_to_fill_p50_median_ns']/1e6:.3f} ms**.
These shared-laptop trials do not establish a tail SLO. The established Python
OMS/risk path remains authoritative; candidate native journal/accounting/snapshot
components are separate and do not establish native production equivalence.

Full-day reference replay: {historical.get('records_scanned')} records,
{historical.get('instruments')} symbols, {historical.get('reference_checks')} comparisons,
EOF {historical.get('complete_to_eof')}, digest {historical.get('event_digest')}.

Controlled 15-minute soak: **{soak.get('status')}**.
The earlier contended soak failed at 716.838 s with a stale hedge and a retained
+10 position. Its evidence is preserved. 1h/6h/24h runs remain NOT TESTED.

See `request_coverage.json` for incomplete phases, `production_readiness.json`
for the unchanged rubric, `baseline_comparison.json` for all six trials,
`profiling_results.json` and `profile/` for instrumentation boundaries,
`durability_profiles.json` for contracts, `soak_results.json` for all outcomes,
and `network_capabilities.json` for driver-advertised limitations.

Raw databases, executable fuzzers, Nasdaq bytes and large corpora remain in
`{run.relative_to(ROOT)}` and are not copied into this publication directory.
'''
    (output/'README.md').write_text(text)
    from .improvement_charts import generate as charts
    charts(output,run,ROOT)
    return output


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--refresh',action='store_true')
    args=parser.parse_args();print(generate(args.run,args.output,args.refresh))


if __name__=='__main__':main()

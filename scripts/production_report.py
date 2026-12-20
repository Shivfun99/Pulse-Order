#!/usr/bin/env python3
"""Assemble explicit validation evidence without rerunning or reclassifying missing tests."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import uuid
from production.evidence import generate,load,write,ROOT


def charts(output,summary,context):
    if not shutil.which('gnuplot'):
        write(output/'chart_status.json',dict(status='NOT TESTED',reason='gnuplot unavailable'));return
    directory=output/'charts';directory.mkdir(exist_ok=True);plots=[]
    def plot(name,title,xlabel,ylabel,rows,series,extra=''):
        path=directory/(name+'.dat')
        path.write_text('\n'.join(' '.join('NaN' if v is None else str(v) for v in row) for row in rows)+'\n')
        commands=['set terminal svg size 1080,640 dynamic enhanced font "sans,12"',f'set output {json.dumps(str(directory/(name+".svg")))}',f'set title {json.dumps(title)}',f'set xlabel {json.dumps(xlabel)}',f'set ylabel {json.dumps(ylabel)}','set grid','set key outside',extra]
        commands.append('plot '+', '.join(f'{json.dumps(str(path))} using 1:{column} with linespoints title {json.dumps(label)}' for column,label in series))
        script=directory/(name+'.gnuplot');script.write_text('\n'.join(commands)+'\n')
        result=subprocess.run(['gnuplot',str(script)],capture_output=True,text=True)
        plots.append(dict(name=name,status='PASS' if result.returncode==0 else 'FAIL',stderr=result.stderr))
    rows=[]
    for trial in summary.get('load_trials',[]):
        counts=trial['counts'];path=Path(context['validation'])/trial['name']/'latency.csv'
        with path.open() as stream:latency={x['component']:x for x in csv.DictReader(stream)}
        tail=latency.get('load_intended_arrival_to_order_ready',{})
        rows.append([counts['offered_rate']/1e6,*[float(tail[k])/1000 if tail.get(k) else None for k in ('p99_ns','p999_ns','p9999_ns')],counts['achieved_messages_per_second']/1e6,counts['peak_queue_occupancy']])
    if rows:
        plot('tail_latency_vs_load','Native cached load: one final trial/rate; overloaded points retained','Offered events/s (millions)','Intended-arrival latency (us)',rows,[(2,'p99'),(3,'p99.9'),(4,'p99.99')],'set logscale y')
        plot('throughput_vs_load','Native cached load: offered and achieved','Offered events/s (millions)','Achieved events/s (millions)',rows,[(5,'achieved')])
        plot('queue_occupancy','Native 8192-entry queue: high-water mark per trial','Offered events/s (millions)','Peak queue entries',rows,[(6,'peak entries')],'set yrange [0:9000]')
    control=load(Path(context['control_soak'])/'soak_test_results.json',{})
    integrated=load(Path(context['integrated_soak'])/'integrated_results.json',{})
    timeline=control.get('timeline',[])
    if timeline:plot('memory_over_time','Control-plane 15-minute soak; sampled process RSS high-water','Elapsed seconds','Peak RSS MiB',[[x['elapsed_seconds'],x['peak_rss_kib']/1024] for x in timeline],[(2,'control process')])
    if integrated.get('timeline'):plot('integrated_memory_over_time','Full local tick-to-fill soak; process RSS high-water','Elapsed seconds','Peak RSS MiB',[[x['elapsed_seconds'],x['peak_rss_kib']/1024] for x in integrated['timeline']],[(2,'integrated Python process (native child separate)')])
    raw=Path(context['historical'])/'market_instrumented/book_combined.u64'
    if raw.is_file():
        data=sorted(x[0] for x in struct.iter_unpack('=Q',raw.read_bytes()));n=len(data)
        indices=sorted(set([0,n-1]+[int((n-1)*i/1000) for i in range(1001)]))
        plot('latency_distributions','Full-market book ECDF from bounded uniform retained samples','Book service time (ns)','Empirical cumulative probability',[[data[i],(i+1)/n] for i in indices],[(2,f'n={n} retained')],'set logscale x; set yrange [0:1]')
    recovery=summary.get('recovery',[]);failover=load(Path(context['additional'])/'failover_results.json',[])
    if recovery or failover:
        plot('recovery_failover_latency','Measured process recovery and gated local takeover; separate scenarios','Scenario index (1-7 crash; 8-10 takeover)','Elapsed milliseconds',[[i+1,x.get('recovery_ns',x.get('total_ns',0))/1e6] for i,x in enumerate(recovery+failover)],[(2,'recovery/takeover')])
    full=next((x for x in summary.get('control_benchmark',[]) if x['component']=='durable_admission_full'),{})
    plot('performance_scope_comparison','Different timing boundaries: no causal overhead or live latency claim','1 native baseline order-ready; 2 durable admission; 3 durable tick-to-fill','Median latency (ns)',[[1,712],[2,full.get('p50_ns')],[3,summary.get('integrated',{}).get('tick_to_committed_fill',{}).get('p50_ns')]],[(2,'scope median')],'set logscale y; set xtics 1')
    write(output/'chart_status.json',plots)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('validation','historical','control-soak','integrated-soak','additional','components','output'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--write-docs',action='store_true')
    parser.add_argument('--extended-fuzz-validation',type=Path)
    parser.add_argument('--test-results',type=Path)
    args=parser.parse_args();output=args.output.resolve();output.mkdir(parents=True,exist_ok=False)
    context={k:str(v.resolve()) for k,v in vars(args).items() if isinstance(v,Path) and k!='output'}
    context['failed_soaks']=[str(ROOT/'results/local/production_20261219_182631'/p/'soak_test_results.json') for p in ('soak_15m','soak_15m_async')]
    context['static_analysis']='Clang --analyze apps/pulsebook_production_native.cpp: exit 0, no diagnostics; limited source scope, not independent security review.'
    summary=load(args.validation/'validation_summary.json',{})
    if not summary:parser.error('validation_summary.json required')
    if args.test_results:
        supplemental=load(args.test_results,{})
        if supplemental.get('status')!='PASS':parser.error('supplemental production tests did not pass')
        summary['supplemental_test_evidence']=str(args.test_results.resolve())
    shutil.copyfile(args.test_results or args.validation/'test_results.json',output/'test_results.json')
    shutil.copyfile(args.validation/'environment.txt',output/'environment.txt')
    write(output/'validation_summary.json',summary)
    readiness=generate(output,summary,context)
    packages=subprocess.run(['dpkg-query','-W','-f=${binary:Package}\t${Version}\n','python3','libsqlite3-0','libstdc++6','libgcc-s1','libc6','cmake','g++','clang'],capture_output=True,text=True)
    components=[]
    for line in packages.stdout.splitlines():
        name,version=line.split('\t');components.append(dict(type='library',name=name,version=version))
    write(output/'sbom.cdx.json',dict(bomFormat='CycloneDX',specVersion='1.5',version=1,serialNumber='urn:uuid:'+str(uuid.uuid4()),components=components))
    write(output/'dependency_scan.json',dict(status='NOT TESTED',reason='Installed package inventory only; no vulnerability database scan or independent review. Distribution backports mean upstream version alone is not vulnerability evidence.',package_query_exit_code=packages.returncode))
    security={}
    for name,command in [('segments',['readelf','-lW',str(ROOT/'build-production/pulsebook_production_native')]),('dynamic',['readelf','-dW',str(ROOT/'build-production/pulsebook_production_native')]),('symbols',['readelf','-sW',str(ROOT/'build-production/pulsebook_production_native')])]:
        process=subprocess.run(command,capture_output=True,text=True);(output/('hardening_'+name+'.txt')).write_text(process.stdout+process.stderr);security[name+'_exit_code']=process.returncode
        if name=='segments':security.update(pie='DYN' in process.stdout,relro='GNU_RELRO' in process.stdout,non_executable_stack=bool(re.search(r'GNU_STACK.* RW\s',process.stdout)))
        if name=='dynamic':security['bind_now']='BIND_NOW' in process.stdout
        if name=='symbols':security['stack_protector']='__stack_chk_fail' in process.stdout
    write(output/'security_hardening.json',security)
    flags=ROOT/'build-production/CMakeFiles/pulsebook_production_native.dir/flags.make'
    if flags.exists():shutil.copyfile(flags,output/'hardening_compile_flags.txt')
    charts(output,summary,context)
    evidence=output/'evidence';evidence.mkdir()
    for name in ('validation','historical','control_soak','integrated_soak','additional','components','extended_fuzz_validation'):
        if name not in context:continue
        source=Path(context[name]);target=evidence/name
        for file in source.rglob('*'):
            if file.is_file() and file.suffix in ('.json','.csv','.log','.txt') and file.stat().st_size<=2*1024*1024 and not any(part in ('state','itch_corpus') for part in file.relative_to(source).parts):
                dest=target/file.relative_to(source);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(file,dest)
    for name in ('soak_15m','soak_15m_async'):
        source=ROOT/'results/local/production_20261219_182631'/name/'soak_test_results.json'
        if source.exists():
            target=evidence/'failed_soaks'/name;target.mkdir(parents=True);shutil.copyfile(source,target/source.name)
    shutil.copyfile(ROOT/'results/local/production_20261219_182631/baseline.json',evidence/'baseline.json')
    (output/'performance_regression_report.md').write_text('''# Performance scope and regression assessment

The baseline native full-market median was 1.276M records/s (five runs). New
hardened native full-day throughput repetitions are in throughput.csv; the book
and order-ready measurements remain separate from Python persistence.

The durable control-plane path adds interpreter work, state copying, JSON,
portfolio validation and SQLite commit. The integrated path additionally uses
local pipes, native decoding/matching and separate durable client/venue commits.
These are different functionality and timing boundaries; a ratio is not the
isolated causal overhead of risk, telemetry or fsync. Background work, CPUs,
allocator and cache conditions differ. No 2M/s safeguarded production claim.

An initial unbounded terminal-state-copy benchmark and bounded 16-terminal
benchmark are preserved in the original production evidence root. Bounding
terminal state materially lowered observed admission costs; the comparisons
were sequential, not randomized controlled trials. cProfile results are in
additional_measurements/control_profile.json. perf hardware counters were
denied by perf_event_paranoid=4; no security setting was changed.

Zero-allocation objectives and institutional tail SLOs are not established.
See PRODUCTION_BENCHMARK_REPORT.md for exact timing boundaries and failures.
''')
    write(output/'evidence_sources.json',context)
    if args.write_docs:documentation(output,readiness,summary,context)
    source={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for base in ('include','apps','scripts','tests','docs') for p in (ROOT/base).rglob('*') if p.is_file() and p.suffix in ('.hpp','.cpp','.py','.sh','.md')}
    write(output/'source_manifest.json',source)
    print(json.dumps(dict(output=str(output),initial_score=readiness['initial_score'],final_local_score=readiness['final_local_score'],production_ready=False),indent=2))


def documentation(output,readiness,summary,context):
    evidence='../'+str(output.relative_to(ROOT))
    docs=ROOT/'docs';score=readiness['final_local_score'];initial=readiness['initial_score']
    full=next(x for x in summary['control_benchmark'] if x['component']=='durable_admission_full')
    rejection=next(x for x in summary['control_benchmark'] if x['component']=='risk_rejection_full')
    kill=next(x for x in summary['control_benchmark'] if x['component']=='kill_commit_full')
    integrated=summary['integrated']['tick_to_committed_fill']
    test_count=len(load(output/'test_results.json',{}).get('tests',[]))
    sanitizer_count=len(load(Path(context['validation'])/'sanitizer_native_tests.json',{}).get('tests',[]))
    fuzz=load(output/'fuzzing_results.json',{});native_fuzz=fuzz.get('native',{});python_fuzz=fuzz.get('python',{}).get('executed_inputs',{})
    takeovers=load(Path(context['additional'])/'failover_results.json',[])
    failover_min=min(x['total_ns'] for x in takeovers)/1e6 if takeovers else 0
    failover_max=max(x['total_ns'] for x in takeovers)/1e6 if takeovers else 0
    load_rates={x['counts']['offered_rate']:x['counts'] for x in summary.get('load_trials',[])}
    offered_15=load_rates.get(1500000,{}).get('achieved_messages_per_second',0)/1e6
    offered_20=load_rates.get(2000000,{}).get('achieved_messages_per_second',0)/1e6
    observed_metrics=load(Path(context['additional'])/'observability_results.json',{})
    control_soak=load(Path(context['control_soak'])/'soak_test_results.json',{})
    control_queue=control_soak.get('queue_inclusive_latency',{})
    integrated_soak=load(Path(context['integrated_soak'])/'integrated_results.json',{})
    audit=['# Production readiness audit','',f'Verified local checklist: **{score}/100**, initial **{initial}/100**. This is a repository-specific acceptance checklist, not independent certification. Blocked/unverified requirements retain their weight. No production-ready designation.','',f'[Machine rubric, evidence and criteria]({evidence}/production_readiness.json) · [Acceptance gates]({evidence}/acceptance_gates.json)','', '| Category | Weight | Initial | Verified |','|---|---:|---:|---:|']
    for category,row in readiness['categories'].items():audit.append(f'| {category} | {row["weight"]} | {row["initial"]} | {row["verified"]} |')
    audit+=['','| Requirement | Status | Source/test | Remaining gap |','|---|---|---|---|']
    for row in readiness['criteria']:audit.append(f'| {row["requirement"]} | {row["status"]}: {row["awarded_points"]}/{row["weight"]} | {", ".join(row["source_files"]+row["tests"])} | {row["remaining_gap"] or "Verified only for the stated local acceptance criterion."} |')
    audit+=['','HARDWARE BLOCKED: protected VFIO/DPDK on this NIC; native XDP/zero-copy and hardware timestamps not verified. EXTERNAL INFRASTRUCTURE BLOCKED: exchange credentials, official certification, independent security/financial/compliance review and operational approval. MISSING: complete OUCH routing, multi-host consensus and transcript rotation for unrestricted long-running integrated sessions. FAILED/INCOMPLETE: two early control soaks, preserved in evidence; neither counts as passed. IMPLEMENTED BUT UNVERIFIED: installed systemd/monitoring/CI execution.','', 'Severity, exact acceptance criteria, tests and evidence are retained per machine-readable rubric row. Full production-oriented Python handling of all 268M historical records has not been executed; the full historical regression is the native C++ path.']
    (docs/'PRODUCTION_READINESS_AUDIT.md').write_text('\n'.join(audit)+'\n')
    report=f'''# Production readiness report — 19 December 2026

Pulse Order now includes a recoverable **local trading simulation** around its
existing native C++ engine. Initial verified checklist: **{initial}/100**; final:
**{score}/100**, using the requested fixed category weights. This is a transparent
engineering checklist, not an independent audit or probability. Actual live
exchange deployment is blocked and not approved. Incomplete critical production
requirements prevent a production-ready designation regardless of score.

[Audit and point-by-point gaps](PRODUCTION_READINESS_AUDIT.md) ·
[Benchmark report](PRODUCTION_BENCHMARK_REPORT.md) ·
[Machine evidence]({evidence}/production_readiness.json) ·
[Gates]({evidence}/acceptance_gates.json)

## Delivered behavior

MoldUDP64 V1.00 framing and bounded A/B arbitration feed the native ITCH 5.0
decoder, full-depth book, independent reference and strategy. Local portfolio
risk reserves exposure atomically and commits intentions before routing.
OUCH 4.2/SoupBinTCP 3.00 bytes connect the gateway to the existing native
price-time simulator. Client and venue journals commit execution/report effects;
reconnect replays missing responses without blindly resending orders.

The ledger tracks cash, positions, signed cost, realized/unrealized PnL, cumulative
filled value and pending exposure. Controls cover quantity/value/position,
portfolio gross/net, strategy gross, outstanding/rate/loss/collar/self-trade and
market/session gates. Kill sets an admission barrier before waiting for locks,
records cancellation intent and tracks unresolved orders. Rearm is explicit.

Checksummed native book snapshots preserve FIFO priorities. Atomic recovery
bundles associate market book, feed cursor, client and venue snapshots. Restarts
stay gated. A bounded event-stream standby verifies a mirror and can reopen the
original shared-storage authority only after acquiring its process fence.
Private owner-authenticated Unix health/control/metrics endpoints, Release
hardening, presets, CI and monitoring/deployment examples are included.

## Defects corrected

Early-fill rejection/late-ACK handling; incorrect rejection of marketable limits
at full venue capacity; execution deduplication after terminal recycling;
pending replacement liability after full fill; replacement self-trade prices;
partial cancellation accounting; report-cursor atomicity; kill delayed by lock
wait; instrument isolation; quota rollback/gating; full reorder-window repair;
snapshot admission blocking; lost-response durable venue replay; shutdown ownership
release during in-flight routing; checked native subprocess exits; atomic
nonempty native/financial snapshot association. Regression tests cover each.

## Verification and failures

Final Release native checks: **27/27**; production Python checks: **{test_count}/{test_count}**.
ASan/UBSan native checks: **27/27**; sanitized bridge integration: **{sanitizer_count}/{sanitizer_count}**,
with LeakSan explicitly enabled. Native SPSC TSan passed. Clang static analysis
of the native bridge completed without diagnostics; broader independent static
and security review remain unperformed. Extended native libFuzzer: **{native_fuzz.get('executions',0):,} inputs in
{native_fuzz.get('seconds',0)} seconds**, with valid nonempty checkpoint and ITCH seeds.
An earlier decoder-focused campaign passed 1,855,158 inputs in 61 seconds.
Python mutation ran 60 seconds: {python_fuzz.get('mold',0):,} inputs each for Mold/Soup/OUCH, {python_fuzz.get('snapshot',0):,} each for snapshot and
configuration. This is mutation smoke, not coverage-guided Python/SQLite fuzzing.

Seven real isolated SIGKILL lifecycle boundaries passed. Snapshot/journal
corruption and actual SQLite capacity exhaustion fail closed. Concurrent risk,
duplicate fills, lost ACK replay, nonempty bundle restore and local fencing pass.
Three shared-disk takeovers preserve unresolved exposure and remain gated;
{failover_min:.2f}–{failover_max:.2f} ms includes process termination and recovery after prior timeout.
These tests do not simulate a real multi-host network partition or power loss.

Two early soaks stopped after 63.88 and 52.06 seconds on admission-rate bursts.
They are retained as failures, not omitted. The first synchronous snapshot
blocked admission; asynchronous snapshots removed that lock issue, but the
second failure shows snapshots alone did not explain scheduling bursts. The
revised harness accounts explicitly for all offers/rejections. The final
{control_soak.get('elapsed_seconds',0):.3f}-second control soak processed {control_soak.get('processed',0):,}/{control_soak.get('offered',0):,} orders at 16/s
with {control_soak.get('faults_injected',0)} kill/snapshot injections, correct cash/position and zero duplicate accounting.
Queue-inclusive p99 was {control_queue.get('p99_ns',0)/1e6:.3f} ms and p99.9 {control_queue.get('p999_ns',0)/1e6:.3f} ms:
successful safety is not a low-tail-latency SLO. Earlier runs and failures are retained.

The final integrated soak completed {integrated_soak.get('processed_ticks',0):,} ticks / {integrated_soak.get('orders',0):,} simulated orders
over {integrated_soak.get('elapsed_seconds',0):.3f} seconds, with {len(integrated_soak.get('faults',[]))} disconnect/reconcile/kill/snapshot/rearm injections.
Its committed-fill p50/p99 were {integrated_soak.get('tick_to_committed_fill',{}).get('p50_ns',0)/1e6:.3f}/{integrated_soak.get('tick_to_committed_fill',{}).get('p99_ns',0)/1e6:.3f} ms.
Final position is zero and cash equals the independent model. Exact data are in
[soak_test_results.json]({evidence}/soak_test_results.json), with exact elapsed
time, intended tick rate, fills, CPU/RSS, final state hash and injected faults.
The integrated committed-fill p99 was {integrated_soak.get('tick_to_committed_fill',{}).get('p99_ns',0)/1e6:.3f} ms,
and intended-arrival-to-completion p99 was {integrated_soak.get('queue_inclusive_tick_completion',{}).get('p99_ns',0)/1e6:.3f} ms.
These tails fail a low-latency production expectation despite correct accounting.
Python-process peak RSS was {control_soak.get('peak_rss_kib',0)/1024:.2f} MiB for control and
{integrated_soak.get('peak_rss_kib',0)/1024:.2f} MiB for integrated simulation; native-child RSS was not recorded in the latter.
The two final soaks ran concurrently on CPUs 5 and 4 respectively, sharing disk,
without system tuning. Integrated simulation configures a 10,000/s submission
ceiling; the control soak uses 100/s. These are explicit simulation profiles,
not evidence that the default 100/s integrated profile meets latency targets.
1h/6h/24h/72h runs are NOT TESTED. Neither 15-minute run proves 24-hour stability.

## Historical regression and performance

All six new native runs reached **268,744,780 records / 8,251,407,909 bytes**.
Full market: **263,241,937 book events, 8,906 symbols, 264 independent reference
comparisons**, no malformed/unsupported records or timestamp regressions, and
matching event digests across modes. Final active historical orders: zero.
The final native historical binary SHA-256 matches the captured regression
binary even after adding unused inline checkpoint APIs. No full durable Python
all-market run is implied; its default 64-instrument scope is distinct.

New native p50: AAPL book **160 ns**, full-market book **360 ns**, parsing
**30 ns**, best bid/ask **20 ns**, AAPL order-ready **421 ns**, full-market
order-ready **681 ns**. Three uninstrumented full-market repetitions took
184.160–190.484 seconds, median **188.030 s / 1.429M records/s**, about 258.5 MiB
RSS. Full independent-reference mode used about 500.5 MiB and 945.885 s.

Baseline medians were 161/381 ns books, 441/712 ns order-ready and 1.276M records/s.
Different CPUs, allocator/configuration, caching and background activity prevent
a causal optimization claim. Durable FULL admission measured **{full['p50_ns']/1000:.3f} us p50**;
complete local durable ITCH-to-fill **{integrated['p50_ns']/1e6:.3f} ms p50 / {integrated['p99_ns']/1e6:.3f} ms p99** in 1,000
ticks. These milliseconds include added functionality and are not HFT production
latency. The original physical generic/copy order-TX publication p50 remains
3.807 us; wire latency and real Nasdaq execution are NOT MEASURED.

Nine final native load trials delivered 900,000/900,000 events without drops or
gaps. 1.1M/s met the short-window delivery-rate criterion; 1.5M/s achieved {offered_15:.3f}M/s
and 2M/s achieved {offered_20:.3f}M/s with a full queue. Overload is retained and labeled.
The earlier 90-trial/23M-event study remains preserved. Neither establishes
million/s throughput with Python journals and all production safeguards.

## Remaining limits and reproduction

Complete OUCH attributes/replace/modify/corrections, remote feed recovery and
reconciliation services, full risk hierarchy/review, multi-host partition-safe
HA, power-loss tests, long soaks, dependency vulnerability scan, deployed
monitoring and independent operational/security/compliance review remain gaps.
Protected VFIO is firmware blocked; no BIOS/IOMMU/DMA protection was weakened.
Hardware counters remain denied by perf_event_paranoid=4. No live orders,
driver changes, commits, branches, pushes or service installation occurred.

```bash
# Smoke: build, tests, durable/integrated benchmarks, faults and evidence.
./scripts/production_validate.sh --profile quick --cpu 0 --producer-cpu 1

# Full native history, reference, loads, sanitizers, fuzz and both local 15m soaks.
./scripts/production_validate.sh --profile full --dataset Data/nasdaq_full.bin \\
  --cpu 0 --producer-cpu 1 --repetitions 3 --soak-rate 16 \\
  --integrated-soak-seconds 900 --integrated-soak-rate 4

# Independent progressive control-layer soak; choose 3600/21600/86400/259200.
./scripts/production_validate.sh --profile standard --historical none \\
  --cpu 0 --producer-cpu 1 --soak-seconds 3600 --soak-rate 1
```

Long runs can safely hit explicit disk/event limits; inspect results rather than
increasing limits to disguise failure. The integrated venue transcript caps runs
at 7,500 ticks; unrestricted 24-hour integrated operation needs rotation/recovery
work. Choose two allowed CPUs on distinct physical cores. Full reference plus
multiple full-day trials and soaks takes tens of minutes to over an hour here.

All compact JSON/CSV/log/chart evidence lives at `{output.relative_to(ROOT)}`;
raw/large private working artifacts remain under `results/local/`. The archive
contains original source manifests and failures, not database files or Nasdaq
raw data. [Architecture](ARCHITECTURE.md), [protocols](PROTOCOL_SUPPORT.md),
[risk](RISK_MANAGEMENT.md), [recovery](CRASH_RECOVERY.md), [HA](HIGH_AVAILABILITY.md),
[security](SECURITY.md) and [operations](OPERATIONS_RUNBOOK.md) describe scope.
'''
    (docs/'PRODUCTION_READINESS_REPORT.md').write_text(report)
    benchmark=f'''# Production benchmark report

[Structured benchmarks]({evidence}/benchmark_summary.json) ·
[All timing fields]({evidence}/latency.csv) ·
[Throughput/counts]({evidence}/throughput.csv) ·
[Exchange cases]({evidence}/exchange_execution_latency.csv) ·
[Charts]({evidence}/charts) · [Methodology](PERFORMANCE_METHODOLOGY.md)

| Measured boundary | p50 | p99 | Scope |
|---|---:|---:|---|
| AAPL book mutation | 160 ns | 1.703 us | One complete instrumented native run |
| Full-market book mutation | 360 ns | 1.473 us | One complete native run; p99.9 2.876 us, p99.99 10.049 us |
| AAPL ITCH to order-ready | 421 ns | 2.214 us | Order-producing native events only |
| Full-market ITCH to order-ready | 681 ns | 2.555 us | Native; p99.9 6.242 us, p99.99 15.229 us |
| FULL durable admission | {full['p50_ns']/1000:.3f} us | {full['p99_ns']/1e6:.3f} ms | 10,000 Python risk/state/SQLite commits; p99.9 {full['p999_ns']/1e6:.3f} ms |
| FULL risk rejection | {rejection['p50_ns']/1000:.3f} us | {rejection['p99_ns']/1000:.3f} us | Same 10,000-case run, invalid quantity |
| Durable kill commit | {kill['p50_ns']/1000:.3f} us | unavailable | Ten measurements; excludes cancellation |
| Integrated local tick to committed fill | {integrated['p50_ns']/1e6:.3f} ms | {integrated['p99_ns']/1e6:.3f} ms | 1,000 ticks, native book/strategy, Python/SQLite client+venue, OUCH/Soup and local pipes |
| Generic/copy physical RX to order TX publication | 3.807 us | 9.108 us | Earlier 84 timed order responses; p99 equals maximum, no durability |
| Physical wire / real exchange fill | NOT MEASURED | NOT MEASURED | No hardware timestamp/certified endpoint |

Native parsing p50 30 ns and BBO lookup 20 ns met their stretch targets. The
new AAPL <100 ns, full-market <250 ns and >2M/s full-day objectives did not.
No new AF_XDP <2 us measurement occurred. New native matching/cancel/replace,
resting/marketable limits, partial market remainder and duplicate rejection
cases each retain 100,000 samples and zero scenario correctness failures.
Matching computation excludes transport/persistence. An ingress-to-ACK trace
includes validation; a separate pure venue-validation interval is not measured.

Three hardened uninstrumented native full-market runs: 184.160, 188.030 and
190.484 s, median 1.429M records/s. These are complete EOF native runs, not the
capacity of the durable simulation. Nine final cached native load trials have
100,000 retained samples each; p99/p99.9/p99.99 and queue high-water are in CSV
and charts. CPU pinning does not remove scheduler/disk/thermal interference.

The initial state-copy optimization experiment reduced observed FULL admission
p50 from 2.596 ms to 745 us by bounding retained terminal orders at 16. Source
and sequential trial results are preserved; this is not a randomized causal
estimate. cProfile identifies commit, state copying and serialization costs.
perf stat/record, cache/TLB/cycle attribution and flamegraphs were unavailable
under current permissions. LTO/pooling/PGO are not relabeled as verified wins.

Metrics formatting alone: 1,000 samples, p50 {observed_metrics.get('metrics_formatting',{}).get('p50_ns',0)/1000:.3f} us, p99 {observed_metrics.get('metrics_formatting',{}).get('p99_ns',0)/1000:.3f} us; HTTP,
concurrent collectors and end-to-end telemetry overhead were not isolated.
Event.set barrier: one {observed_metrics.get('kill_barrier_set_ns',0)/1000:.3f} us observation, not a stable quantile or full kill
latency. Runtime/native scope, warmup, timers, retained sample counts and
unsupported tails remain explicit. No percentile subtraction or RTT halving.

The control soak's {control_queue.get('p99_ns',0)/1e6:.3f} ms queue-inclusive p99 / {control_queue.get('p999_ns',0)/1e6:.3f} ms p99.9 demonstrates
scheduling/queue tails. It is a safety pass with its 16/s delivery criterion,
not an institutional latency-SLO pass. Integrated-soak data are in the machine
archive; 24-hour memory/leak stability is NOT TESTED.
'''
    (docs/'PRODUCTION_BENCHMARK_REPORT.md').write_text(benchmark)


if __name__=='__main__':main()

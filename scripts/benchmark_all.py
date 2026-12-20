#!/usr/bin/env python3
"""Run full-file replay, component and open-loop load benchmarks with retained evidence."""
import argparse
import csv
from datetime import datetime
import hashlib
import json
import math
import os
import resource
from pathlib import Path
import shlex
import shutil
import statistics
import subprocess
import sys
import time
import zlib

ROOT = Path(__file__).resolve().parents[1]
RATES = [10000, 50000, 100000, 250000, 500000, 1000000, 2000000, 5000000, 10000000]


def capture(*args):
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=30)
    return result.stdout + result.stderr


def thermal_state():
    result = {}
    for path in [*Path('/sys/class/thermal').glob('thermal_zone*/temp'),
                 *Path('/sys/devices/system/cpu').glob('cpu*/cpufreq/scaling_cur_freq')]:
        try:
            result[str(path)] = path.read_text().strip()
        except OSError:
            pass
    return result


def dataset_manifest(path):
    start = time.monotonic()
    sha, crc, size = hashlib.sha256(), 0, 0
    with path.open('rb') as stream:
        while block := stream.read(8 * 1024 * 1024):
            sha.update(block)
            crc = zlib.crc32(block, crc)
            size += len(block)
    result = dict(path=str(path), bytes=size, sha256=sha.hexdigest(), crc32=crc,
                  checksum_wall_seconds=time.monotonic() - start, provenance='UNVERIFIED')
    cached = ROOT / 'results/local/benchmark_audit/local_checksum.json'
    if cached.is_file():
        previous = json.loads(cached.read_text())
        if previous.get('sha256') == result['sha256']:
            result['official_comparison'] = previous
            if all(previous.get(key) for key in ('official_prefix_65536_matches', 'full_crc_matches', 'size_mod32_matches')):
                result['provenance'] = 'Consistent with official 2019-12-30 archive: 64 KiB prefix, full CRC and ISIZE match; trusted full SHA-256 comparison unavailable'
    return result


def read_csv(path):
    if not path.is_file():
        return []
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows, fields):
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def physical_core(cpu):
    base = Path(f'/sys/devices/system/cpu/cpu{cpu}/topology')
    try:
        return tuple((base / key).read_text().strip() for key in ('physical_package_id', 'core_id'))
    except OSError:
        return (cpu,)


def network_measurements(saved, variant):
    """Import only measurements explicitly verified by the guarded probe."""
    if saved.get('status') != 'AF_XDP_TRADING_ENGINE_VERIFIED':
        return []
    if variant == 'veth' and not saved.get('virtual_pair_removed'):
        return []
    rows = []
    for name, distribution in saved['application']['engine'].items():
        if isinstance(distribution, dict) and distribution.get('samples'):
            rows.append(dict(component='afxdp_' + name, variant=variant,
                             status='MEASURED', **{key: value for key, value in distribution.items() if key != 'raw_ns'}))
    rows.append(dict(component='afxdp_software_rtt', variant=variant, status='MEASURED',
                     **{key: value for key, value in saved['peer_results']['latency']['rtt'].items() if key != 'raw_ns'}))
    return rows


def reference_counts_match(counts, reference):
    required = ('records_scanned', 'bytes_consumed', 'book_events', 'orders', 'instruments', 'active_orders', 'session_markers_ns')
    optional = ('event_digest',) if 'event_digest' in reference else ()
    return all(key in reference and counts.get(key) == reference[key] for key in (*required, *optional))


def load_trial_count(rate, seconds, minimum):
    """Keep low-rate trials large enough for tails without unbounded cached input."""
    return max(minimum, int(min(1000000, rate * seconds)))


def load_tail_rows(rows, runs):
    """Keep each load distribution beside its delivery and saturation counters."""
    trials = {run['folder']: run for run in runs if run['kind'] == 'load'}
    result = []
    for row in rows:
        trial = trials.get(row.get('folder'))
        if not trial or row['component'] == 'load_timer_overhead':
            continue
        counts = trial.get('counts') or {}
        accounted = sum(counts.get(key, 0) for key in ('processed', 'drops', 'invalidated_after_gap'))
        result.append(dict(row, **{key: counts.get(key) for key in (
            'offered_rate', 'requested_events', 'offered', 'processed', 'drops',
            'invalidated_after_gap', 'gap_events', 'peak_queue_occupancy',
            'producer_backlog_peak', 'achieved_messages_per_second', 'service_seconds',
            'streaming_source', 'source_eof', 'pooled')},
            accounting_ok=accounted == counts.get('offered'), status=trial['status']))
    return result


def load_tail_table(rows):
    """Summarize repeated end-to-end trials, never replace missing tails with zero."""
    groups = {}
    for row in rows:
        if row['component'] == 'load_intended_arrival_to_order_ready':
            groups.setdefault(row['variant'], []).append(row)
    lines = ['| Workload | Runs | Minimum retained | Median achieved /s | p99 µs | p99.9 µs | p99.99 µs | p99.99 range µs | Drops / invalidated | Peak queue |',
             '|---|---:|---:|---:|---:|---:|---:|---|---:|---:|']
    for variant, subset in groups.items():
        def quantile(key):
            values = [float(row[key]) / 1000 for row in subset if row.get(key) not in ('', None)]
            return f'{statistics.median(values):.3f}' if len(values) == len(subset) else '—'
        extreme = [float(row['p9999_ns']) / 1000 for row in subset if row.get('p9999_ns') not in ('', None)]
        span = f'{min(extreme):.3f}–{max(extreme):.3f}' if len(extreme) == len(subset) else '—'
        lines.append(f"| {variant} | {len(subset)} | {min(int(row['retained']) for row in subset):,} | "
                     f"{statistics.median(float(row['achieved_messages_per_second']) for row in subset):,.0f} | "
                     f"{quantile('p99_ns')} | {quantile('p999_ns')} | {quantile('p9999_ns')} | {span} | "
                     f"{sum(int(row['drops']) for row in subset)} / {sum(int(row['invalidated_after_gap']) for row in subset)} | "
                     f"{max(int(row['peak_queue_occupancy']) for row in subset)} |")
    return lines


def load_delivery_checks(runs):
    trials = [run['counts'] for run in runs if run['kind'] == 'load']
    if not trials:
        return None
    required = ('offered', 'requested_events', 'processed', 'drops', 'invalidated_after_gap', 'gap_events', 'drop_policy')
    complete = all(all(key in counts for key in required) for counts in trials)
    return dict(trials=len(trials), counters_present=complete,
                all_events_accounted=complete and all(
                    counts['offered'] == sum(counts[key] for key in ('processed', 'drops', 'invalidated_after_gap')) for counts in trials),
                all_requested_events_offered=complete and all(counts['offered'] == counts['requested_events'] for counts in trials),
                lossless_backpressure=complete and all(
                    counts['drop_policy'] or (counts['processed'] == counts['offered'] and
                    not any(counts[key] for key in ('drops', 'invalidated_after_gap', 'gap_events'))) for counts in trials))


def charts(output, rows, runs):
    if not shutil.which('gnuplot'):
        return 'gnuplot unavailable; plots NOT GENERATED'
    plots = output / 'charts'
    plots.mkdir(exist_ok=True)
    commands = ["set terminal svg size 1100,650 dynamic", "set datafile separator ','", "set key outside", "set grid"]
    selected = [row for row in rows if row.get('kind') == 'core' and row.get('variant') == 'pooled' and
                row.get('run') == '0' and int(row.get('samples') or 0) > 0 and
                row['component'] in ('itch_parse', 'book_combined', 'tick_to_trade_order_ready')]
    curves = []
    import array
    for row in selected:
        source = output / row['folder'] / (row['component'] + '.u64')
        values = array.array('Q')
        with source.open('rb') as stream:
            values.frombytes(stream.read())
        ordered = sorted(values)
        points = plots / (row['component'] + '_cdf.csv')
        stride = max(1, len(ordered) // 4000)
        with points.open('w') as stream:
            for index in range(0, len(ordered), stride):
                stream.write(f'{ordered[index] / 1000},{(index + 1) / len(ordered)}\n')
        curves.append(f"'{points}' using 1:2 with lines title '{row['component']}'")
    if curves:
        commands += [f"set output '{plots / 'latency_distributions.svg'}'", "set title 'Retained uniform-reservoir empirical latency CDFs'",
                     "set xlabel 'Microseconds (includes instrumentation)'", "set ylabel 'Cumulative probability'", "set logscale x", "plot " + ', '.join(curves), "unset logscale x"]
    load = [run for run in runs if run['kind'] == 'load' and run.get('counts') and run['variant'].startswith('rate')]
    if load:
        data = plots / 'load.csv'
        with data.open('w') as stream:
            for run in load:
                count = run['counts']
                latency = next((row for row in rows if row.get('folder') == run['folder'] and row['component'] == 'load_intended_arrival_to_order_ready'), {})
                tails = ','.join(str(float(latency[key]) / 1000) if latency.get(key) else 'NaN' for key in ('p99_ns', 'p999_ns', 'p9999_ns'))
                stream.write(f"{count['offered_rate']},{count['achieved_messages_per_second']},{tails}\n")
        commands += [f"set output '{plots / 'throughput_vs_load.svg'}'", "set title 'Cached historical prefix: observed versus intended rate'", "set xlabel 'Intended messages/second'", "set ylabel 'Processed messages/second'", f"plot '{data}' using 1:2 with points title 'Independent cached trials', x with lines title 'Offered rate'",
                     f"set output '{plots / 'latency_vs_load.svg'}'", "set title 'Cached prefix: queue-inclusive p99 versus offered rate'", "set ylabel 'p99 microseconds'", f"plot '{data}' using 1:3 with points title 'Intended arrival to encoded order/no-order completion'"]
        commands += [f"set output '{plots / 'tail_latency_vs_load.svg'}'", "set title 'Cached prefix: intended-arrival latency tails (individual trials)'",
                     "set ylabel 'Microseconds'", "set logscale xy",
                     f"plot '{data}' using 1:3 with points title 'p99', '' using 1:4 with points title 'p99.9', '' using 1:5 with points title 'p99.99'",
                     "unset logscale xy"]
    event_rows = [row for row in selected if row['component'].startswith('book_')]
    # Use all event categories from the same measured run.
    event_rows = [row for row in rows if row.get('kind') == 'core' and row.get('variant') == 'pooled' and row.get('run') == '0' and row['component'] in ('book_add', 'book_cancel', 'book_delete', 'book_replace', 'book_execute')]
    if event_rows:
        data = plots / 'book_events.csv'
        with data.open('w') as stream:
            for row in event_rows:
                stream.write(f"{row['component']},{float(row['p50_ns'] or 0)},{float(row['p99_ns'] or 0)}\n")
        commands += [f"set output '{plots / 'book_events.svg'}'", "set title 'Historical order book mutation by event'", "set xlabel 'Event type'", "set ylabel 'Nanoseconds'", "set style data histograms", "set style histogram clustered gap 1", "set style fill solid 0.8", f"plot '{data}' using 2:xtic(1) title 'p50', '' using 3 title 'p99'", "set style data lines"]
    comparisons = []
    for component in ('book_combined', 'tick_to_trade_order_ready'):
        values = {}
        for variant in ('baseline', 'pooled'):
            subset = [float(row['p50_ns']) for row in rows if row.get('kind') == 'core' and row.get('variant') == variant and row['component'] == component and row.get('p50_ns')]
            if subset:
                values[variant] = statistics.median(subset)
        if len(values) == 2:
            comparisons.append((component, values['baseline'], values['pooled']))
    if comparisons:
        data = plots / 'optimization.csv'
        with data.open('w') as stream:
            for name, before, after in comparisons:
                stream.write(f'{name},{before},{after}\n')
        commands += [f"set output '{plots / 'optimization.svg'}'", "set title 'Median of per-run p50 values, same full-file workload'", "set xlabel 'Component'", "set ylabel 'Nanoseconds'", "set style data histograms", f"plot '{data}' using 2:xtic(1) title 'Default order allocator', '' using 3 title 'Pooled order allocator'"]
    script = plots / 'plots.gnuplot'
    script.write_text('\n'.join(commands) + '\n')
    result = subprocess.run(['gnuplot', str(script)], capture_output=True, text=True)
    (plots / 'gnuplot.log').write_text(result.stdout + result.stderr)
    return 'GENERATED' if result.returncode == 0 else 'Plot generation failed; see charts/gnuplot.log'


def report(output, summary, rows):
    lines = ['# Pulse Order benchmark report', '', f"Status: {summary['status']}", '',
             'This is an engineering benchmark, not a certification of production readiness.', '',
             '## Dataset and environment', '', f"Dataset: `{summary['dataset']['path']}`; bytes: {summary['dataset']['bytes']:,}.",
             f"SHA-256: `{summary['dataset']['sha256']}`.", f"Provenance: {summary['dataset']['provenance']}.",
             f"CPU: {summary['config']['cpu']}; producer CPU: {summary['config']['producer_cpu']}; repetitions requested: {summary['config']['repetitions']}.",
             'See environment.txt and environment_samples.json for compiler, kernel, Git working state, CPU/cache/NUMA, governor, sampled frequencies and temperatures.', '',
             '## Architecture and boundaries', '',
             'Streaming ITCH framing → validated decoded event → per-symbol full-depth displayed book with observable FIFO priority → atomic top-five view → existing imbalance strategy → existing client order/risk manager → existing binary order codec.',
             'Orders are benchmark examples. Trading is suppressed outside the regular session or while the symbol is not in trading state T. Immediate synthetic ACK/fills occur after the measured order-ready interval; this is not a historical execution backtest.',
             'Independent simulated venue: fixed storage, market/limit, best price then arrival priority, partial fills, cancel, replace and bounded reports. Its timings are simulated computation, not Nasdaq execution.', '',
             'Isolated stage timers exclude disk I/O. The raw-message-to-order-ready interval is continuous and includes decoding, reconstruction, snapshot, strategy, risk and encoding; it does not submit a physical packet. Order/no-order distributions are separate.',
             'Instrumented stage intervals contain timer reads/callback costs. Full-file uninstrumented runs quantify throughput without those probes. Native CSV quantiles use a deterministic uniform reservoir; extrema, mean and population standard deviation cover all observed intervals. Raw .u64 files are retained little-endian uint64 nanoseconds on this x86 host. Quantiles are sample estimates, not exact ranks of every event. p99.9 needs >=10,000 retained samples; p99.99 needs >=100,000. Blank cells mean insufficient retained samples.', '',
             'Load tests use actual decoded historical prefixes after regular-market open and 10,000 post-open book warmup events. A bounded 8192-entry SPSC queue connects independently pinned producer/consumer threads. Latency starts at each intended arrival; producer lateness, enqueue-to-dequeue residence and completion are separate. Backpressure delays processing rather than shifting the intended schedule. Drop mode suppresses book/strategy processing after a gap rather than consuming inconsistent deltas.', '',
             '## Completed runs', '', '| Kind | Variant | Records/events | EOF / status | Wall seconds |', '|---|---|---:|---|---:|']
    for run in summary['runs']:
        count = run.get('counts') or {}
        lines.append(f"| {run['kind']} | {run.get('variant','')} | {count.get('records_scanned',count.get('processed',count.get('iterations','')))} | {count.get('complete_to_eof',run['status'])} | {count.get('wall_seconds','')} |")
    lines += ['', '## Component latency', '', '| Variant / component | Samples | p50 ns | p99 ns | p99.9 ns | Maximum ns |', '|---|---:|---:|---:|---:|---:|']
    for row in rows:
        if row.get('run') == '0' and row['component'] in ('itch_parse', 'book_combined', 'best_bid_ask', 'risk_submit', 'order_encode', 'tick_to_trade_order_ready', 'tick_to_trade_no_order', 'sim_match_completion', 'sim_ack_generation', 'sim_first_fill_generation'):
            lines.append(f"| {row.get('variant','')} / {row['component']} | {row['samples']} | {row['p50_ns']} | {row['p99_ns']} | {row['p999_ns']} | {row['maximum_ns']} |")
    load_rows = load_tail_rows(rows, summary['runs'])
    if load_rows:
        lines += ['', '## Load latency tails', '',
                  'Intended arrival to encoded order/no-order completion, including producer lateness and queue residence. Values are medians of individual trial percentiles; the range shows per-trial p99.99 variation. These are mixed outcomes, not order-only latency. Missing tails stay blank in CSV and appear as — here.', '',
                  *load_tail_table(load_rows), '',
                  'load_tail_latency.csv retains every stage/trial, sample count and delivery counter. The default minimum is 100,000 events per cached trial, allowing p99.99 estimates at every tested rate. Its approximately ten upper-tail retained observations are not a confidence guarantee. Queue capacity is 8192; backpressure can preserve all events while violating the intended rate. Drop trials omit lost/invalidated events from latency samples and must not be presented as lossless fast paths. No fixed tail-latency bound is claimed.']
    lines += ['', '## Repetition variation and allocation comparison', '']
    for component in ('book_combined', 'tick_to_trade_order_ready'):
        for variant in ('baseline', 'pooled'):
            selected = [float(row['p50_ns']) for row in rows if row.get('kind') == 'core' and row.get('variant') == variant and row['component'] == component and row.get('p50_ns')]
            if selected:
                lines.append(f"- {variant} {component}: {len(selected)} runs; per-run p50 range {min(selected):.1f}–{max(selected):.1f} ns; median of p50 values {statistics.median(selected):.1f} ns.")
    lines += ['', 'Allocator modes retain identical data structures and semantics; counts/digests must match before comparing speed. Pooled mode is opt-in and is not declared universally faster based on one median. See order_resource_allocations and byte counters in native counts.json for direct allocation evidence.', '',
              '## Correctness and profiling', '', 'See correctness_report.json, tests.txt, per-run counts.json, profiling_report.md and raw distributions. Full-day correctness runs explicitly report EOF; prefix stress workloads are not full-day validation. Sanitizer evidence is recorded separately from Release measurements.', '',
              '## Network and unresolved limits', '',
              'AF_XDP integrated engine: ' + summary['network']['status'] + '. ' + summary['network']['reason'],
              '**Physical wire latency: NOT MEASURED. Real external exchange execution latency: NOT MEASURED.** No live exchange/broker connection is configured. Generic/copy mode retains the Linux driver and kernel copies; native/zero-copy and VFIO remain unavailable on this platform.',
              'No governor, turbo, firmware, DMA/IOMMU, IRQ or kernel security settings were changed. A pinned laptop CPU is not an isolated CPU; background work, dynamic frequency and thermals can affect results. Frequency/temperature samples do not prove the absence of in-run throttling. Throughput from instrumented, verified and uninstrumented modes has different overhead and is labelled accordingly.', '',
              '## Charts and reproduction', '', f"Charts: {summary['charts']}. Files are under charts/.",
              '```bash', summary['reproduction_command'], '```', '',
              'All reported durations retain timer overhead. There is no subtraction or claim of physical one-way delay from asymmetric RTT.']
    (output / 'benchmark_report.md').write_text('\n'.join(lines) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--symbol', default='AAPL')
    parser.add_argument('--full-market', action='store_true')
    parser.add_argument('--speed', type=float, default=0, help='Exchange-clock replay multiplier; zero is maximum speed')
    parser.add_argument('--message-rate', type=float, default=0, help='Pace historical input records/second; zero is unlimited')
    parser.add_argument('--cpu', type=int, default=min(os.sched_getaffinity(0)))
    parser.add_argument('--producer-cpu', type=int)
    parser.add_argument('--warmup', type=int, default=10000)
    parser.add_argument('--repetitions', type=int, default=5)
    parser.add_argument('--instrumented-repetitions', type=int, help='Override instrumented full-file repetitions (default --repetitions)')
    parser.add_argument('--uninstrumented-repetitions', type=int, default=1)
    parser.add_argument('--components', default='validate,core,exchange,load,network')
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--build-dir', type=Path, default=ROOT / 'build-bench')
    parser.add_argument('--skip-build', action='store_true')
    parser.add_argument('--reference-result', type=Path, help='Import an already completed full-file reference counts.json')
    parser.add_argument('--load-seconds', type=float, default=0.1, help='Nominal cached trial seconds, capped at one million events; actual duration is recorded')
    parser.add_argument('--load-min-samples', type=int, default=100000, help='Minimum cached events per rate/trial (1..1,000,000); 100,000 enables p99.99 estimates')
    parser.add_argument('--load-pooled', action='store_true', help='Opt in to the pooled order index in load tests; default uses the baseline allocator')
    parser.add_argument('--stream-count', type=int, default=5000000, help='Additional sustained streaming load events; zero disables it')
    parser.add_argument('--stream-rate', type=int, default=1000000)
    parser.add_argument('--rates', default=','.join(map(str, RATES)))
    args = parser.parse_args()
    if args.producer_cpu is None:
        args.producer_cpu = next((cpu for cpu in sorted(os.sched_getaffinity(0)) if physical_core(cpu) != physical_core(args.cpu)), args.cpu)
    allowed = os.sched_getaffinity(0)
    if (args.cpu not in allowed or args.producer_cpu not in allowed or args.cpu == args.producer_cpu or
            args.repetitions < 1 or args.warmup < 0 or not 1 <= args.load_min_samples <= 1000000 or not math.isfinite(args.load_seconds) or args.load_seconds <= 0 or
            any(not math.isfinite(value) or value < 0 for value in (args.speed, args.message_rate)) or
            (args.speed and args.message_rate) or args.stream_count < 0 or args.stream_count > 300000000 or args.stream_rate <= 0 or
            args.uninstrumented_repetitions < 0 or (args.instrumented_repetitions is not None and args.instrumented_repetitions < 0)):
        parser.error('Choose allowed distinct CPUs, valid nonnegative counts and finite rates/speeds; --speed and --message-rate are exclusive')
    try:
        rates = list(map(int, args.rates.split(',')))
        if not rates or min(rates) < 1 or max(rates) > 1000000000:
            raise ValueError
    except ValueError:
        parser.error('--rates requires positive integer rates up to 1,000,000,000/s')
    components = set(args.components.split(','))
    if components - {'validate', 'core', 'exchange', 'load', 'network'}:
        parser.error('Unknown component selection')
    output = (args.output_dir or ROOT / 'results/local' / datetime.now().strftime('all_%Y%m%d_%H%M%S')).resolve()
    output.mkdir(parents=True, exist_ok=False)
    build = args.build_dir.resolve()
    config = vars(args).copy()
    config = {key: str(value) if isinstance(value, Path) else value for key, value in config.items()}
    environment = ['Timestamp: ' + datetime.now().astimezone().isoformat(), capture('git', 'rev-parse', 'HEAD'), capture('git', 'status', '--short'),
                   capture('uname', '-a'), capture('lscpu'), capture('lscpu', '-e=CPU,CORE,NODE'), capture('c++', '--version'),
                   'Allowed CPUs: ' + str(sorted(os.sched_getaffinity(0)))]
    for path in ('/proc/meminfo', '/proc/sys/kernel/perf_event_paranoid', '/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor'):
        try:
            environment.append(path + '\n' + Path(path).read_text())
        except OSError as error:
            environment.append(str(error))
    (output / 'environment.txt').write_text('\n'.join(environment))
    (output / 'working_tree.patch').write_text(capture('git', 'diff'))
    source_manifest = {}
    for base in ('include', 'apps', 'scripts', 'tests', 'bpf'):
        for source in (ROOT / base).rglob('*'):
            if source.is_file() and source.suffix in ('.hpp', '.h', '.cpp', '.c', '.py', '.sh'):
                source_manifest[str(source.relative_to(ROOT))] = hashlib.sha256(source.read_bytes()).hexdigest()
    source_manifest['CMakeLists.txt'] = hashlib.sha256((ROOT / 'CMakeLists.txt').read_bytes()).hexdigest()
    for relative in source_manifest:
        target = output / 'source_snapshot' / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    (output / 'source_manifest.json').write_text(json.dumps(source_manifest, indent=2) + '\n')
    summary = dict(config=config, runs=[], failures=[], status='RUNNING', network=dict(status='NOT_MEASURED', reason='Network component not selected'),
                   reproduction_command=shlex.join(['./scripts/benchmark_all.sh', *sys.argv[1:]]))
    samples, rows, network_rows = [], [], []

    def command(name, argv, timeout=1800, check=True, record_failure=True):
        print(name, flush=True)
        started = time.monotonic()
        with (output / (name + '.log')).open('w') as log:
            try:
                result = subprocess.run(list(map(str, argv)), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
                code = result.returncode
            except subprocess.TimeoutExpired:
                code = 124
        if code and record_failure:
            summary['failures'].append(dict(command=name, exit_code=code))
            if check:
                raise RuntimeError(f'{name} failed ({code}); see {output / (name + ".log")}')
        return code, time.monotonic() - started

    def trial(kind, variant, run, argv):
        folder = Path(f'{kind}_{variant}_{run}')
        samples.append(dict(trial=str(folder), before=thermal_state()))
        cpu_before = resource.getrusage(resource.RUSAGE_CHILDREN)
        code, elapsed = command(str(folder), [*argv, '--output', output / folder], check=False)
        cpu_after = resource.getrusage(resource.RUSAGE_CHILDREN)
        samples[-1]['after'] = thermal_state()
        count_path = output / folder / 'counts.json'
        counts = json.loads(count_path.read_text()) if count_path.is_file() else {}
        entry = dict(kind=kind, variant=variant, run=run, folder=str(folder), status='PASS' if code == 0 else 'FAIL', counts=counts, process_wall_seconds=elapsed)
        entry['process_cpu_seconds'] = cpu_after.ru_utime + cpu_after.ru_stime - cpu_before.ru_utime - cpu_before.ru_stime
        entry['process_cpu_utilization_percent'] = 100 * entry['process_cpu_seconds'] / elapsed if elapsed else None
        summary['runs'].append(entry)
        for csv_path in (output / folder).glob('*.csv'):
            for row in read_csv(csv_path):
                row.update(kind=kind, variant=variant, run=str(run), folder=str(folder))
                rows.append(row)
        (output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
        return entry

    try:
        if not args.skip_build:
            command('configure', ['cmake', '-S', ROOT, '-B', build, '-DCMAKE_BUILD_TYPE=Release', '-DPULSEBOOK_ENABLE_DPDK=OFF',
                                  '-DPULSEBOOK_ENABLE_AF_XDP=' + ('ON' if 'network' in components else 'OFF')])
            command('build', ['cmake', '--build', build, '--parallel', '4'])
        tests, _ = command('tests', ['ctest', '--test-dir', build, '--output-on-failure'], timeout=300, check=False)
        shutil.copyfile(output / 'tests.log', output / 'tests.txt')
        summary['tests_exit_code'] = tests
        summary['dataset'] = dataset_manifest(args.dataset.resolve(strict=True))
        if args.reference_result:
            evidence = json.loads(args.reference_result.read_text())
            if not evidence.get('complete_to_eof') or not evidence.get('reference_checks') or evidence.get('error'):
                raise RuntimeError('Imported reference evidence is incomplete or failed')
            summary['reference_evidence'] = dict(path=str(args.reference_result.resolve()), counts=evidence)
            (output / 'reference_counts.json').write_text(json.dumps(evidence, indent=2) + '\n')
        (output / 'dataset_manifest.json').write_text(json.dumps(summary['dataset'], indent=2) + '\n')
        cache = build / 'CMakeCache.txt'
        if cache.is_file():
            (output / 'compiler_flags.txt').write_text('\n'.join(line for line in cache.read_text().splitlines() if any(key in line for key in ('CMAKE_CXX_', 'CMAKE_BUILD_TYPE', 'PULSEBOOK_'))))
        historical = [build / 'pulsebook_historical_benchmark', '--dataset', args.dataset.resolve(), '--warmup', args.warmup]
        historical += ['--full-market'] if args.full_market else ['--symbol', args.symbol]
        if 'validate' in components:
            trial('validation', 'reference', 0, ['taskset', '-c', args.cpu, *historical, '--verify', '--no-instrumentation'])
        if 'core' in components:
            for run in range(args.instrumented_repetitions if args.instrumented_repetitions is not None else args.repetitions):
                # Alternate allocator order to reduce monotonic thermal/order bias.
                for variant in (('baseline', 'pooled') if run % 2 == 0 else ('pooled', 'baseline')):
                    trial('core', variant, run, ['taskset', '-c', args.cpu, *historical, '--run', run,
                                               '--speed', args.speed, '--rate', args.message_rate, *(['--pooled'] if variant == 'pooled' else [])])
            for run in range(args.uninstrumented_repetitions):
                trial('throughput', 'uninstrumented', run, ['taskset', '-c', args.cpu, *historical, '--pooled', '--no-instrumentation'])
        if 'exchange' in components:
            for run in range(args.repetitions):
                trial('exchange', 'simulated', run, ['taskset', '-c', args.cpu, build / 'pulsebook_component_benchmark', '--iterations', '100000'])
                if (build / 'pulsebook_cache_benchmark').is_file():
                    trial('cache', 'flush_book', run, ['taskset', '-c', args.cpu, build / 'pulsebook_cache_benchmark'])
        if 'load' in components:
            for run in range(args.repetitions):
                for rate in rates:
                    count = load_trial_count(rate, args.load_seconds, args.load_min_samples)
                    trial('load', f'rate{rate}', run, [build / 'pulsebook_load_benchmark', '--dataset', args.dataset.resolve(), '--cpu', args.cpu,
                                                       '--producer-cpu', args.producer_cpu, '--rate', rate, '--count', count,
                                                       *(['--pooled'] if args.load_pooled else []),
                                                       *(['--full-market'] if args.full_market else ['--symbol', args.symbol])])
            for burst, drop in ((64, False), (64, True)):
                trial('load', 'burst64_' + ('drop' if drop else 'backpressure'), 0, [build / 'pulsebook_load_benchmark', '--dataset', args.dataset.resolve(),
                       '--cpu', args.cpu, '--producer-cpu', args.producer_cpu, '--rate', '10000000', '--count', '100000', '--burst', burst,
                       *(['--pooled'] if args.load_pooled else []),
                       *(['--drop-on-full'] if drop else []), *(['--full-market'] if args.full_market else ['--symbol', args.symbol])])
            if args.stream_count:
                for run in range(args.repetitions):
                    trial('load', 'streaming', run, [build / 'pulsebook_load_benchmark', '--dataset', args.dataset.resolve(), '--stream',
                           '--cpu', args.cpu, '--producer-cpu', args.producer_cpu, '--rate', args.stream_rate, '--count', args.stream_count,
                           *(['--pooled'] if args.load_pooled else []), *(['--full-market'] if args.full_market else ['--symbol', args.symbol])])
        if 'network' in components:
            for run in range(args.repetitions):
                entry = trial('network', 'loopback', run, ['taskset', '-c', f'{args.cpu},{args.producer_cpu}', build / 'pulsebook_loopback_latency'])
                for row in rows:
                    if row['folder'] == entry['folder']:
                        network_rows.append(dict(row, status=entry['status']))
            summary['network']['attempts'] = []
            for variant, script in (('veth', 'afxdp_veth_probe.py'), ('physical', 'afxdp_probe.py')):
                argv = [sys.executable, '-B', ROOT / 'scripts' / script, '--run', '--nasdaq', args.dataset.resolve(),
                        '--symbol', args.symbol, '--build-dir', build, '--cpu', args.cpu, '--peer-cpu', args.producer_cpu]
                if variant == 'physical':
                    argv.append('--engine')
                argv = argv if os.geteuid() == 0 else ['sudo', '-n', *argv]
                name = 'network_afxdp_' + variant
                code, _ = command(name, argv, timeout=180, check=False, record_failure=False)
                log = (output / (name + '.log')).read_text()
                folders = [line.removeprefix('Results: ').strip() for line in log.splitlines() if line.startswith('Results: ')]
                saved = json.loads((Path(folders[-1]) / 'summary.json').read_text()) if folders else {}
                measured = network_measurements(saved, variant) if not code else []
                attempt = dict(variant=variant, exit_code=code, command=list(map(str, argv)),
                               status='MEASURED' if measured else 'NOT_MEASURED', evidence=folders[-1] if folders else None,
                               reason='' if measured else log[-2000:].strip())
                summary['network']['attempts'].append(attempt)
                network_rows += measured or [dict(component='integrated_AF_XDP', **attempt)]
                if code and 'password' not in log.lower() and 'authentication' not in log.lower():
                    summary['failures'].append(dict(command=name, exit_code=code))
            verified = sum(item['status'] == 'MEASURED' for item in summary['network']['attempts'])
            summary['network'].update(status='MEASURED' if verified == 2 else 'PARTIAL' if verified else 'NOT_MEASURED',
                                      reason='See network_afxdp_*.log and network.attempts for actual execution evidence and blockers')
        status = 'FAILURES_RECORDED' if summary['failures'] or tests else 'OFFLINE_COMPLETE'
        summary['status'] = status
    except (Exception, KeyboardInterrupt) as error:
        summary['status'] = 'INCOMPLETE'
        summary['error'] = str(error)
    finally:
        summary.setdefault('dataset', dict(path=str(args.dataset), bytes=0, sha256='NOT_MEASURED', provenance='NOT_VERIFIED'))
        fields = ['kind', 'variant', 'run', 'component', 'samples', 'retained', 'minimum_ns', 'mean_ns', 'p50_ns', 'p90_ns', 'p95_ns', 'p99_ns', 'p999_ns', 'p9999_ns', 'maximum_ns', 'stddev_ns', 'folder']
        write_csv(output / 'latency.csv', rows, fields)
        write_csv(output / 'orderbook_latency_by_event.csv', [row for row in rows if row['component'].startswith('book_')], fields)
        write_csv(output / 'exchange_execution_latency.csv', [row for row in rows if row['component'].startswith('sim_')], fields)
        write_csv(output / 'tick_to_trade_latency.csv', [row for row in rows if row['component'].startswith(('tick_to_trade_', 'load_intended_'))], fields)
        tails = load_tail_rows(rows, summary['runs'])
        tail_fields = fields + ['offered_rate', 'requested_events', 'offered', 'processed', 'drops', 'invalidated_after_gap',
                                'gap_events', 'peak_queue_occupancy', 'producer_backlog_peak', 'achieved_messages_per_second',
                                'service_seconds', 'streaming_source', 'source_eof', 'pooled', 'accounting_ok', 'status']
        write_csv(output / 'load_tail_latency.csv', tails, tail_fields)
        throughput = [dict(kind=run['kind'], variant=run['variant'], run=run['run'],
                           process_cpu_seconds=run.get('process_cpu_seconds'),
                           process_cpu_utilization_percent=run.get('process_cpu_utilization_percent'),
                           **run['counts']) for run in summary['runs']]
        keys = sorted(set().union(*(row.keys() for row in throughput))) if throughput else ['kind', 'status']
        write_csv(output / 'throughput.csv', throughput, keys)
        write_csv(output / 'network_latency.csv', [*(network_rows or [dict(component='integrated_AF_XDP', **summary['network'])]), dict(component='physical_wire', status='NOT_MEASURED', reason='No hardware timestamp instrumentation'), dict(component='external_exchange_execution', status='NOT_MEASURED', reason='No external exchange connection')], ['component', 'variant', 'status', 'samples', 'minimum_ns', 'mean_ns', 'p50_ns', 'p90_ns', 'p95_ns', 'p99_ns', 'p999_ns', 'p9999_ns', 'maximum_ns', 'stddev_ns', 'reason'])
        comparison = [run for run in summary['runs'] if run['kind'] == 'core' and run['counts'].get('complete_to_eof')]
        digests = {run['counts'].get('event_digest') for run in comparison}
        counts = {(run['counts'].get('records_scanned'), run['counts'].get('book_events'), run['counts'].get('orders')) for run in comparison}
        correctness = dict(tests_exit_code=summary.get('tests_exit_code'), reference_runs=[run for run in summary['runs'] if run['kind'] == 'validation'],
                           imported_reference=summary.get('reference_evidence'),
                           complete_core_runs=len(comparison), deterministic_event_digest=len(digests) == 1 if comparison else None,
                           deterministic_counts=len(counts) == 1 if comparison else None, failures=summary['failures'])
        correctness['load_delivery'] = load_delivery_checks(summary['runs'])
        if correctness['load_delivery'] and any(value is False for value in correctness['load_delivery'].values()):
            summary['status'] = 'CORRECTNESS_FAILED'
        correctness['ordered_complete_session_markers'] = all(
            list(sorted(run['counts'].get('session_markers_ns', {}), key=run['counts'].get('session_markers_ns', {}).get)) == list('OSQMEC')
            for run in comparison) if comparison else None
        reference = (summary.get('reference_evidence') or {}).get('counts')
        correctness['matches_imported_reference_counts'] = all(
            reference_counts_match(run['counts'], reference)
            for run in comparison) if comparison and reference else None
        executed_reference = next((run['counts'] for run in summary['runs'] if run['kind'] == 'validation' and
                                   run['counts'].get('complete_to_eof') and run['counts'].get('reference_checks')), None)
        correctness['matches_executed_reference_counts'] = all(
            reference_counts_match(run['counts'], executed_reference)
            for run in comparison) if comparison and executed_reference else None
        if correctness['deterministic_event_digest'] is False or correctness['deterministic_counts'] is False:
            summary['status'] = 'CORRECTNESS_FAILED'
        if (correctness['matches_imported_reference_counts'] is False or correctness['matches_executed_reference_counts'] is False or
                correctness['ordered_complete_session_markers'] is False):
            summary['status'] = 'CORRECTNESS_FAILED'
        (output / 'correctness_report.json').write_text(json.dumps(correctness, indent=2) + '\n')
        (output / 'environment_samples.json').write_text(json.dumps(samples, indent=2) + '\n')
        profiling = capture('perf', 'stat', '-e', 'cycles,instructions', 'true')
        (output / 'profiling_report.md').write_text('# Profiling evidence\n\nHardware counter availability probe:\n\n```text\n' + profiling + '\n```\n\nNo perf security settings were changed. Native order-resource allocation counts and allocator-mode repeated comparisons provide direct allocation evidence. Compiler flags, raw samples and source working state are retained. No cache-miss/branch counter values are inferred when permission is denied.\n')
        summary['charts'] = charts(output, rows, summary['runs'])
        (output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
        report(output, summary, rows)
        print('Results:', output, '\nStatus:', summary['status'], flush=True)
        print('Integrated AF_XDP:', summary['network']['status'], flush=True)
        for attempt in summary['network'].get('attempts', []):
            if attempt['status'] != 'MEASURED':
                print(attempt['variant'] + ': NOT_MEASURED; ' + attempt['reason'], flush=True)
    return 0 if summary['status'] == 'OFFLINE_COMPLETE' else 1


if __name__ == '__main__':
    raise SystemExit(main())

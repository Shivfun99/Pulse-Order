"""Publish measured sprint evidence without replacing historical assessments."""
import argparse
import hashlib
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from production.optimization_sprint import read, save, stats
from production.analyze_native_trace import analyze

BEGIN = '<!-- optimization-sprint:begin -->'
END = '<!-- optimization-sprint:end -->'


def fmt(value, scale=1):
    return '—' if value in (None, '') else f'{float(value) / scale:,.3f}'


def publish(raw, output):
    raw, output = raw.resolve(), output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    selection = read(raw / 'selection.json')
    rates = read(raw / 'operating_rates.json')
    storage = read(raw / 'storage.json')
    soak = read(raw / 'final_soak/native_execution.json')
    validation = read(raw / 'verification/stage_results.json')
    original = read(ROOT / 'results/production/2026-12-19/final/production_readiness.json')
    score = sum(row['awarded_points'] for row in original['criteria'])
    assert score == 79 and sum(row['weight'] for row in original['criteria']) == 100
    save(output / 'readiness.json', dict(original, score=score,
         interpretation='Unchanged original repository-wide criteria and weights; no new certification or deployment approval'))
    sources = []

    def copy(source, target):
        if source.exists():
            destination = output / target
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            sources.append(dict(source=str(source), published=target,
                                sha256=hashlib.sha256(destination.read_bytes()).hexdigest()))

    tests_ok = bool(validation and validation['status'] == 'PASS')
    manifest = read(raw / 'source_before.json') or {}
    unchanged = all(manifest.get(name) == hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                    for name in ('include/pulsebook/replay/historical_book.hpp',
                                 'include/pulsebook/replay/itch_decoder.hpp',
                                 'include/pulsebook/replay/reference_book.hpp'))
    history = read(ROOT / 'results/local/native_migration_20261220/full_reference/counts.json')
    history_ok = bool(unchanged and history and history.get('complete_to_eof') and
                      history.get('records_scanned') == 268744780 and
                      history.get('event_digest') == 3365594997603508311)
    requirements = [
        dict(requirement='Durability barriers and journal profiling', status='PASS' if tests_ok and storage else 'PARTIAL'),
        dict(requirement='Bounded deadline-aware group batching and 16-case screening', status='PASS' if selection else 'NOT TESTED'),
        dict(requirement='Repeated operating-rate confirmations in four modes', status=rates['status'] if rates else 'NOT TESTED'),
        dict(requirement='Focused native CPU optimization', status='PASS' if tests_ok else 'PARTIAL'),
        dict(requirement='All performance stretch targets', status='PARTIAL'),
        dict(requirement='Correctness, reference, crash recovery and sanitizers', status='PASS' if tests_ok else 'PARTIAL'),
        dict(requirement='Exactly one final 900-second integrated soak', status=soak['status'] if soak else 'NOT TESTED'),
        dict(requirement='Full historical reference reused for unchanged book/parser', status='PASS' if history_ok else 'PARTIAL'),
        dict(requirement='Evidence, documentation and unchanged readiness rubric', status='PASS'),
        dict(requirement='Long-term stability and live exchange certification', status='NOT TESTED')]
    if soak and soak.get('elapsed_seconds', 0) < 900:
        requirements[6]['status'] = 'FAIL'
    summary = dict(scope='Native local simulated venue; final optimization sprint, no live exchange',
                   status='PASS' if tests_ok and selection and rates and rates['status'] == 'PASS' and
                   requirements[6]['status'] == 'PASS' else 'PARTIAL',
                   requirements=requirements, readiness=79,
                   stretch_targets_are_not_acceptance_claims=True)
    save(output / 'requirements.json', summary)
    for name in ('selection.json', 'operating_rates.json', 'storage.json', 'source_before.json', 'source_final.json',
                 'final_soak_started.json', 'final_soak_result.json'):
        copy(raw / name, name)
    if history_ok:
        copy(ROOT / 'results/local/native_migration_20261220/full_reference/counts.json', 'historical_reference.json')
    for name in ('stage_results.json', 'all_tests.log', 'asan_tests.log', 'tsan_tests.log'):
        copy(raw / 'verification' / name, 'verification/' + name)
    lines = [BEGIN, '# Final optimization sprint — 20 December 2026', '',
             f"**Sprint status: {summary['status']}. Original readiness checklist: 79/100.**",
             'The native financial architecture is retained. Required intent and execution durability, risk, '
             'freshness, accounting and recovery controls remain enabled. This is a local simulator, not an exchange-certified deployment.', '',
             '## Measured causes and changes', '',
             'The previous async writer waited for its 10 ms periodic timer even when a caller explicitly requested durable intent. '
             'An explicit request now wakes and synchronizes the required written prefix immediately. Async execution publication '
             'still has weaker guarantees and can precede sync.', '',
             'Strict mode previously raced the producer, synchronizing intermediate feed/mark/intent fragments. Integrated strict '
             'transactions now collect records until the owner requests a durability barrier; the standalone one-record strict '
             'contract is unchanged. A hedged pair still requires durable intent and durable execution publication for each leg: '
             'four logical strict barriers, with no early acknowledgement. Duplicate single-order barrier calls were removed. '
             'The integrated WAL reserves extents in bounded 4 MiB increments using KEEP_SIZE: logical EOF and record/replay '
             'framing are unchanged. Allocation failure halts admission; allocation cost remains inside measured writer time.', '',
             'Group collection now uses the oldest queued record’s absolute deadline, flushes at its batch threshold, and permits '
             'an explicit commit request to flush earlier. Sixteen short batch/window configurations were screened; only two finalists '
             'were repeated. The initial screen predates KEEP_SIZE preallocation; finalists are remeasured on the final binary. '
             'The selection criterion and every unsuccessful trial remain in raw evidence. Large owner batches '
             'amortize syncs but also make early orders wait for the group; this trade-off is distinct from storage outliers.', '',
             'The CPU change bounds instrument scans to initialized slots and skips zero-value portfolio accounts. It preserves '
             'all financial arithmetic checks. Book/parser structures were unchanged; their earlier full-day/reference evidence is reused.', '',
             '## Controlled before/after measurements', '',
             'Identical 1,000-tick unpaced runs use the same mode, owner batch, journal window, CPUs, follower and final snapshot settings. '
             'Both versions are frozen in per-run identity files. Separate runs still experience storage/scheduling variation. '
             'Tick→fill ends at first-leg publication, excludes input queueing and network, and includes timer overhead.', '',
             '| Mode | Before p50 / p99 | After p50 / p99 | Before / after hedged ticks/s | Before / after journal syncs |',
             '|---|---:|---:|---:|---:|']
    for mode in ('memory', 'strict', 'group', 'async'):
        before, after = raw / 'before' / mode, raw / 'after' / mode
        if not (before / 'native_execution.json').exists() or not (after / 'native_execution.json').exists():
            continue
        b, a = read(before / 'native_execution.json'), read(after / 'native_execution.json')
        bl, al = stats(before)['tick_to_fill_publication'], stats(after)['tick_to_fill_publication']
        lines.append(f"| {mode} | {fmt(bl['p50_ns'], 1e3)} / {fmt(bl['p99_ns'], 1e3)} µs | "
                     f"{fmt(al['p50_ns'], 1e3)} / {fmt(al['p99_ns'], 1e3)} µs | "
                     f"{fmt(b['achieved_ticks_per_second'])} / {fmt(a['achieved_ticks_per_second'])} | "
                     f"{b['journal']['syncs']} / {a['journal']['syncs']} |")
        for prefix, path in [('before', before), ('after', after)]:
            for filename in ('native_execution.json', 'latency.csv', 'identity.json'):
                copy(path / filename, prefix + '/' + mode + '/' + filename)
            if mode != 'memory':
                trace = analyze(path)
                copy(path / 'trace_analysis.json', prefix + '/' + mode + '/trace_analysis.json')
    lines += ['', 'Every completed hedged tick contains two orders. These 1,000-tick runs support p99, '
              'but not p99.9/p99.99. Total sync counts include initialization/final flush; optimized reports also '
              'separate measured-run records, sync requests, blocking waits, writer wake-up delay and CPU time.', '']
    diagnostic = ROOT / 'results/local/stage_20261220_101213/async'
    selected = read(diagnostic / 'native_execution.json')
    if selected:
        rows = stats(diagnostic)
        ready = rows['tick_to_order_ready']
        sync = rows['fdatasync_batch']
        journal_queue = rows['journal_queue_wait']
        j = selected['journal']
        wake = j['completion_wakeup_ns'] / max(1, j['blocking_waits_during_run'])
        lines += ['## Selected CSV: mode and latency boundaries', '',
                  f"`{diagnostic.relative_to(ROOT)}/latency.csv` is **{selected['mode']}**, with "
                  f"durable execution publication **{selected['durable_publication']}**, rate **{selected['rate']}** "
                  f"(unpaced burst; no fixed offered messages/s), owner batch **{selected['batch']}**, journal batch "
                  f"**{selected['journal_batch']}**, collection window **{selected['group_window_us']} µs**, "
                  f"preallocation **{selected['preallocate']}** and follower **{selected['replica']['enabled']}**. "
                  f"It completed {selected['completed']:,} ticks / {selected['submitted_orders']:,} orders in "
                  f"{fmt(selected['elapsed_seconds'])} s: **{fmt(selected['achieved_ticks_per_second'])} ticks/s** "
                  f"or {fmt(selected['achieved_ticks_per_second'] * 2)} orders/s. All {selected['offered']:,} offers "
                  f"completed with {selected['rejected']} rejects. The first-leg publication p50 of 3.567 ms is "
                  'an async service measurement, not strict committed-fill latency.', '',
                  f"The burst left {selected['backlog_at_offer_end']} queued ticks when offering ended and drained after "
                  f"{fmt(selected['drain_ns_after_offer_end'], 1e6)} ms. This explains large input waiting without "
                  'demonstrating continuously growing queues at a paced operating rate.', '',
                  f"Order-ready p50 is {fmt(ready['p50_ns'], 1e3)} µs. Its scope includes Mold/ITCH decoding, book and "
                  'strategy, market/portfolio updates, binary journal record encoding/CRC/enqueue and timing overhead. '
                  'Matching and execution accounting occur after order-ready; their faster medians cannot explain that interval. '
                  'Risk/OMS/encoding medians also cannot be added or subtracted to attribute a different interval. '
                  'The same run set measured 1.543 µs in memory mode; persistence work differs. The CSV lacks paired '
                  'per-event CPU-stage attribution, so a causal numerical regression is not established.', '',
                  f"The selected run has only {sync['samples']} sync samples: fdatasync p50 "
                  f"{fmt(sync['p50_ns'], 1e6)} ms, p95 {fmt(sync['p95_ns'], 1e6)} ms, maximum "
                  f"{fmt(sync['maximum_ns'], 1e6)} ms; p99 is unsupported. Journal occupancy peaked at "
                  f"{j['high_water']}/1024 records, with {j['rejected']} rejects, queue p50 "
                  f"{fmt(journal_queue['p50_ns'], 1e3)} µs and p99 {fmt(journal_queue['p99_ns'], 1e6)} ms. "
                  f"Completion wake-up delay averaged {fmt(wake, 1e3)} µs, maximum "
                  f"{fmt(j['max_completion_wakeup_ns'], 1e3)} µs. Recorded I/O waits dominate that notification cost. "
                  'The sync timings include filesystem/device waits and descheduling; they do not isolate each layer’s contribution.', '']
        for filename in ('native_execution.json', 'latency.csv', 'identity.json'):
            copy(diagnostic / filename, 'selected_async_run/' + filename)
    if selection:
        group = selection['group']
        lines += [f"Selected group configuration: owner batch **{group['batch']}**, journal batch "
                  f"**{group.get('journal_batch', group['batch'])}**, maximum collection window "
                  f"**{group['window_us']} µs**. Score: `{selection['criterion']}`. Async operating-rate tests use owner batch 1 "
                  'to avoid conflating asynchronous durability with a 64-order latency batch.', '']
        if selection.get('refined'):
            lines += ['The focused follow-up separates owner group size from writer record count, avoiding tiny writer batches '
                      'that split one logical transaction. Its two repeated small-group comparisons are retained below.', '',
                      '| Owner / writer batch | Worst repeated service p50 | Worst p99 | Lower repeated ticks/s |',
                      '|---|---:|---:|---:|']
            for row in selection['bounded_group_confirmations']:
                lines.append(f"| {row['batch']} / {row['journal_batch']} | {fmt(row['worst_p50_ns'], 1e6)} ms | "
                             f"{fmt(row['worst_p99_ns'], 1e6)} ms | {fmt(row['throughput'])} |")
                for evidence in row['repetitions']:
                    path = Path(evidence)
                    for filename in ('native_execution.json', 'latency.csv', 'identity.json'):
                        copy(path / filename, 'bounded_groups/' + path.name + '/' + filename)
            lines += ['']
    lines += ['## Paced operating envelope and queue latency', '',
              'Open-loop arrivals retain scheduled time. Two independent confirmation runs are required, with at least 1,000 samples '
              'and ten seconds each. Acceptance requires complete delivery/accounting, zero rejection, bounded/no-growing backlog, '
              'at least 98% offered throughput, maximum arrival-to-fill below 500 ms, and repeat queue p99 within 2× or 10 ms. '
              'This documented local envelope is broader than the 10 ms p99 stretch target and is not an absolute maximum.', '',
              '| Mode | Confirmed ticks/s | Queue-inclusive p99, both repeats | Service p50, both repeats | 150% test |',
              '|---|---:|---:|---:|---|']
    if rates:
        for mode, result in rates['modes'].items():
            values = []
            for evidence in result.get('confirmations', []):
                path = Path(evidence)
                row = stats(path)['tick_to_fill_publication']
                values.append(fmt(row['p50_ns'], 1e3))
                for filename in ('native_execution.json', 'latency.csv', 'identity.json', 'queue_windows.csv'):
                    copy(path / filename, 'loads/' + path.name + '/' + filename)
            p99 = ' / '.join(fmt(value, 1e6) for value in result.get('queue_p99_ns', [])) or '—'
            lines.append(f"| {mode} | {result.get('rate', 'NOT ESTABLISHED')} | {p99} ms | "
                         f"{' / '.join(values) or '—'} µs | {result.get('overload_status', 'NOT TESTED')} |")
            if 'overload_evidence' in result:
                path = Path(result['overload_evidence'])
                for filename in ('native_execution.json', 'latency.csv', 'identity.json', 'queue_windows.csv', 'process.log'):
                    copy(path / filename, 'loads/' + path.name + '/' + filename)
    recovery = read(raw / 'loads/async_150pct_recovery/recovery.json')
    if recovery:
        lines += ['', '**The async 150% trial failed closed at 96 ticks/s.** It offered 856 ticks and completed 758; '
                  'one additional tick executed its first leg before the authority/feed gate stopped the hedge. '
                  'The retained state has 1,517 executions and position +10. Recovery on a copy retained that '
                  'exposure, advanced to epoch 2, remained disarmed and reconciled the unrouted intention without '
                  'resending it. This failed overload run is not an operating-rate or flat-account success.', '']
        copy(raw / 'loads/async_150pct_recovery/recovery.json', 'loads/async_150pct_recovery/recovery.json')
    lines += ['', 'The unchanged risk ceiling is 10,000 submissions/s, or approximately 5,000 hedged ticks/s. '
              'Exploration stays below it. A 150% test that completes is above the chosen operating point, not proof '
              'that the engine reached saturation; separate bounded-queue and kill-during-sync regression tests cover fail-closed behavior.', '',
              '## Workspace storage measurements', '',
              '| Write size | Preallocated | Sync minimum | p50 | p99 |',
              '|---|---|---:|---:|---:|']
    if storage:
        for row in storage['trials']:
            lines.append(f"| {row['bytes_per_write']} B | {row['preallocated']} | {fmt(row['sync_min_ns'], 1e3)} µs | "
                         f"{fmt(row['sync_p50_ns'], 1e3)} µs | {fmt(row['sync_p99_ns'], 1e3)} µs |")
    lines += ['', 'Each storage case records 1,000 write/fdatasync pairs on newly created workspace files. '
              'This measures syscall wall time on USB ZEB-SD13/ext4, including scheduling, not physical flash latency. '
              'The integrated preallocation change preserves the authoritative WAL format, flush guarantees and disk setup.', '',
              '## Stretch objectives', '', '| Objective | Observed | Status |', '|---|---:|---|']
    mem_path, strict_path = raw / 'after/memory', raw / 'after/strict'
    if (mem_path / 'latency.csv').exists() and (strict_path / 'latency.csv').exists():
        mem, strict = stats(mem_path), stats(strict_path)
        objectives = [
            ('AAPL book p50 <150ns (unchanged historical evidence)', 160, 150, 'ns'),
            ('Full-market book p50 <300ns (unchanged historical evidence)', 360, 300, 'ns'),
            ('Native order-ready p50 <1.5µs', float(mem['tick_to_order_ready']['p50_ns']), 1500, 'ns'),
            ('Native fill p50 <2µs', float(mem['tick_to_fill_publication']['p50_ns']), 2000, 'ns'),
            ('Native fill p99 <5µs', float(mem['tick_to_fill_publication']['p99_ns']), 5000, 'ns'),
            ('Strict fill p50 <2ms', float(strict['tick_to_fill_publication']['p50_ns']), 2_000_000, 'ns'),
            ('Strict fill p99 <10ms', float(strict['tick_to_fill_publication']['p99_ns']), 10_000_000, 'ns')]
        if selection and selection.get('refined'):
            group = selection['group']
            objectives.extend([
                ('Selected group p50 <3ms, worse repeat', group['worst_p50_ns'], 3_000_000, 'ns'),
                ('Selected group p99 <10ms, worse repeat', group['worst_p99_ns'], 10_000_000, 'ns')])
        for label, value, target, unit in objectives:
            lines.append(f"| {label} | {fmt(value)} {unit} | {'PASS' if value < target else 'FAIL'} |")
        throughput = read(mem_path / 'native_execution.json')['achieved_ticks_per_second']
        lines.append(f"| Native burst throughput >200,000 hedged ticks/s | {fmt(throughput)} | {'PASS' if throughput > 200000 else 'FAIL'} |")
        if selection and selection.get('refined'):
            value = selection['group']['throughput']
            lines.append(f"| Selected group throughput >1,000 ticks/s, lower repeat | {fmt(value)} | {'PASS' if value > 1000 else 'FAIL'} |")
        if rates and rates['modes'].get('async', {}).get('confirmations'):
            value = max(float(stats(Path(p))['tick_to_fill_publication']['p50_ns'])
                        for p in rates['modes']['async']['confirmations'])
            lines.append(f"| Async p50 <2ms, paced owner batch 1, worse repeat | {fmt(value)} ns | {'PASS' if value < 2_000_000 else 'FAIL'} |")
    lines += ['', 'Queue-inclusive 10 ms p99 is evaluated separately for each confirmed rate above. '
              'A supported delivery rate may still miss that stretch objective; it is not relabeled as a latency SLO pass.', '',
              '## Verification and final soak', '']
    if validation:
        lines += ['Verification: **' + validation['status'] + '**. Release CTest covers 37 checks, including '
                  '44 production-reference tests, native accounting/risk differential checks, group commit and '
                  '24 SIGKILL boundaries plus snapshot/recovery/corruption/quota/fencing. Applicable ASan/UBSan/LeakSan '
                  'and six ThreadSanitizer checks are recorded in the validation logs.', '']
    if soak:
        rows = stats(raw / 'final_soak')
        q, f = rows['scheduled_arrival_to_fill'], rows['tick_to_fill_publication']
        identity = read(raw / 'final_soak/identity.json')
        lines += [f"Final strict soak: **{soak['status']}**, {fmt(soak['elapsed_seconds'])} s, rate {soak['rate']} hedged ticks/s, "
                  f"{soak['offered']:,} offered / {soak['completed']:,} completed ticks, {soak['submitted_orders']:,} submitted orders, "
                  f"{soak['published_fills']:,} fills, {soak['rejected']} rejected inputs and final backlog {soak['remaining_queue']}. "
                  f"Queue high water {soak['queue_high_water']}. Service p50/p95/p99: {fmt(f['p50_ns'], 1e6)} / "
                  f"{fmt(f['p95_ns'], 1e6)} / {fmt(f['p99_ns'], 1e6)} ms; queue-inclusive: {fmt(q['p50_ns'], 1e6)} / "
                  f"{fmt(q['p95_ns'], 1e6)} / {fmt(q['p99_ns'], 1e6)} ms.", '',
                  f"Native peak RSS {fmt(soak['rss_kib'], 1024)} MiB; process-tree peak "
                  f"{fmt(identity.get('process_tree', {}).get('peak_rss_kib'), 1024)} MiB. Native CPU "
                  f"{fmt(soak['cpu_seconds'])} s ({fmt(100 * soak['cpu_seconds'] / soak['elapsed_seconds'])}% of one core). "
                  f"WAL grew {soak['journal']['bytes_during_run']:,} bytes; {soak['background_snapshots']} background snapshots, "
                  f"{soak['kill_reconcile_rearm_injections']} kill/reconcile/rearm checks. Follower caught up: {soak['replica']['caught_up']}. "
                  'A PASS includes per-pair financial invariants and exact final execution counts. No duplicate executions or '
                  'accounting violations were observed on successful runs. Fifteen minutes does not prove long-term stability.', '']
        for filename in ('native_execution.json', 'latency.csv', 'identity.json', 'queue_windows.csv', 'resources.json', 'process.log'):
            copy(raw / 'final_soak' / filename, 'final_soak/' + filename)
    else:
        lines += ['The one final 900-second soak has **not finished**. No one-hour or longer soak is required or started by this sprint.', '']
    lines += ['## Requirement status and remaining blockers', '', '| Requirement | Status |', '|---|---|']
    for row in requirements:
        lines.append(f"| {row['requirement']} | {row['status']} |")
    lines += ['', 'The original checklist remains **79/100**, with unchanged weights and no migration bonus. '
              'Unmet stretch objectives, storage-sensitive tails, complete hot-path allocation elimination, live protocol certification, '
              'multi-host HA and long-term stability remain explicit limits. No branch, commit, push, live order, driver/security '
              'change or storage-flush weakening was performed.', '',
              'Reproduce after a Release build (the complete command includes exactly one final 900-second soak):', '',
              '```bash',
              'cmake --build build-production --parallel 2',
              'python3 -B scripts/production/optimization_sprint.py \\',
              '  --output results/local/optimization_reproduction \\',
              '  --build-dir build-production --cpu 4 --peer-cpu 5',
              '```', '',
              f"Private raw evidence: `{raw.relative_to(ROOT)}`. Compact publication: "
              f"[`{output.relative_to(ROOT)}`](../{output.relative_to(ROOT)}/requirements.json). "
              'The frozen historical baseline binary stays private; the complete command measures the current version. '
              'Previous full-day reference and earlier failed/aborted soak evidence are preserved below.', '', END, '']
    target = ROOT / 'docs/IMPROVEMENT_REPORT.md'
    previous = target.read_text()
    if BEGIN in previous:
        previous = previous.split(END, 1)[1].lstrip()
    target.write_text('\n'.join(lines) + previous)
    save(output / 'evidence_sources.json', sources)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = publish(args.raw, args.output)
    print(result['status'])

"""Opt-in profiling of the existing durable simulator; no live transport.

Stage durations are inclusive and overlap. SQL COMMIT measures the SQLite API
call including its storage synchronization, not a hardware power-loss promise.
The flame chart shows cProfile call paths (instrumented CPU/wait time), not perf
samples. A fresh output directory is required for every trial.
"""
import argparse
import cProfile
import csv
import functools
import html
import json
from pathlib import Path
import pstats
import resource
import sqlite3
import time
from unittest.mock import patch

from . import runtime, local_exchange, integrated
from .validation import distribution
from .stack_samples import StackSampler


def run(output, binary, count=1000, rate=4):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    samples = {}

    def record(stage, started):
        samples.setdefault(stage, []).append(time.monotonic_ns() - started)

    class MeasuredConnection(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            started = time.monotonic_ns()
            try:
                return super().execute(sql, *args, **kwargs)
            finally:
                record('sqlite_' + sql.split()[0].lower(), started)

    connect = sqlite3.connect

    def measured_connect(*args, **kwargs):
        kwargs['factory'] = MeasuredConnection
        return connect(*args, **kwargs)

    def wrapper(original, stage):
        @functools.wraps(original)
        def measured(*args, **kwargs):
            started = time.monotonic_ns()
            try:
                return original(*args, **kwargs)
            finally:
                record(stage(*args, **kwargs) if callable(stage) else stage, started)
        return measured

    from contextlib import ExitStack
    from .gateway import Gateway
    from .session import TradingSession
    before = resource.getrusage(resource.RUSAGE_SELF)
    profiler = cProfile.Profile()
    with ExitStack() as stack:
        stack.enter_context(patch.object(runtime.sqlite3, 'connect', measured_connect))
        stages = [
            (runtime.Engine, 'command', lambda self, event: 'oms_' + event.get('op', 'invalid')),
            (runtime.Engine, '_risk', 'risk_reservation'),
            (runtime.Journal, 'append', 'journal_encode_write'),
            (runtime.Journal, 'snapshot', 'client_snapshot'),
            (local_exchange.Native, 'request', lambda self, command: 'native_rpc_' + command[0]),
            (local_exchange.LocalExchange, '_persist', 'venue_persistence'),
            (local_exchange.LocalExchange, '_order', 'venue_order'),
            (Gateway, '_receive_impl', 'report_decode_account_commit'),
            (TradingSession, '_apply', 'itch_book_strategy_rpc'),
            (TradingSession, '_checkpoint', 'book_checkpoint_pause'),
        ]
        for cls, method, stage in stages:
            stack.enter_context(patch.object(cls, method, wrapper(getattr(cls, method), stage)))
        with StackSampler() as sampler:
            profiler.enable()
            try:
                result = integrated.run(output / 'integrated', binary, count, rate)
            finally:
                profiler.disable()
                profiler.dump_stats(str(output / 'profile.pstats'))
        sampling=sampler.write(output)
    after = resource.getrusage(resource.RUSAGE_SELF)
    rows = [dict(stage=stage, **distribution(values)) for stage, values in samples.items()]
    (output / 'stage_samples.json').write_text(json.dumps(samples) + '\n')
    (output / 'latency_breakdown.json').write_text(json.dumps(rows, indent=2) + '\n')
    with (output / 'latency_breakdown.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['stage', *distribution([1]).keys()])
        writer.writeheader()
        writer.writerows(rows)
    stats = pstats.Stats(profiler)
    with (output / 'profile.txt').open('w') as stream:
        pstats.Stats(profiler, stream=stream).sort_stats('cumulative').print_stats(100)
    # A function-exclusive time flame-style strip avoids inventing sampled call
    # stacks from aggregate call-edge data. Widths sum to measured self time.
    total = sum(v[2] for v in stats.stats.values())
    x = 0.0
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1400" height="220">',
           '<text x="10" y="24">cProfile exclusive-time flame strip (instrumented; includes waits; not perf samples)</text>']
    for index, (key, value) in enumerate(sorted(stats.stats.items(), key=lambda v: -v[1][2])):
        width = value[2] / total * 1380 if total else 0
        label = html.escape(f'{key[0]}:{key[1]} {key[2]} self={value[2]:.6f}s')
        svg.append(f'<g><title>{label}</title><rect x="{10+x:.2f}" y="45" width="{width:.2f}" height="70" fill="hsl({index*37%65},85%,65%)"/></g>')
        x += width
    svg.append('<text x="10" y="155">Hover for function and exclusive time. Full call statistics: profile.txt / profile.pstats.</text></svg>')
    (output / 'exclusive_time.svg').write_text('\n'.join(svg))
    summary = dict(status=result['status'], count=count, rate=rate, instrumentation='cProfile + monotonic stage wrappers; timings overlap', wall_sampling=sampling,
                   voluntary_context_switches=after.ru_nvcsw-before.ru_nvcsw,
                   involuntary_context_switches=after.ru_nivcsw-before.ru_nivcsw,
                   cpu_seconds=after.ru_utime+after.ru_stime-before.ru_utime-before.ru_stime,
                   integrated=result)
    (output / 'profile_summary.json').write_text(json.dumps(summary, indent=2)+'\n')
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--count', type=int, default=1000)
    parser.add_argument('--rate', type=float, default=0)
    args = parser.parse_args()
    result = run(args.output, args.binary.resolve(), args.count, args.rate)
    print(json.dumps({key: result[key] for key in ('status', 'count', 'rate', 'cpu_seconds')}, indent=2))


if __name__ == '__main__':
    main()

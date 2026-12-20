"""Exercise actual replay/load binaries with an independently framed fixture."""
import json
import os
from unittest import mock
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import benchmark_all

HISTORICAL, LOAD = map(Path, sys.argv[1:3])
del sys.argv[1:3]


def record(kind, payload, locate=13):
    raw = kind.encode() + struct.pack('!HH', locate, 0) + (123).to_bytes(6, 'big') + payload
    return struct.pack('!H', len(raw)) + raw


def dataset():
    result = record('S', b'O', 0) + record('R', b'AAPL    ' + bytes(20))
    result += record('H', b'AAPL    T' + bytes(5))
    result += record('S', b'S', 0) + record('S', b'Q', 0)
    for i in range(10032):
        result += record('A', struct.pack('!QcI8sI', i+1, b'B' if i % 2 else b'S', 10,
                                         b'AAPL    ', 100 if i % 2 else 101))
    result += b''.join(record('S', marker.encode(), 0) for marker in 'MEC')
    return result


class BenchmarkIntegrationTest(unittest.TestCase):
    def test_charts_allow_a_no_order_workload(self):
        row = dict(kind='core', variant='pooled', run='0', component='tick_to_trade_order_ready',
                   samples='0', folder='trial', p50_ns='', p99_ns='')
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(benchmark_all.shutil, 'which', return_value='/usr/bin/gnuplot'), \
                mock.patch.object(benchmark_all.subprocess, 'run', return_value=mock.Mock(returncode=0, stdout='', stderr='')):
            self.assertEqual(benchmark_all.charts(Path(folder), [row], []), 'GENERATED')

    def test_load_tail_coverage_and_loss_accounting(self):
        self.assertEqual(benchmark_all.load_trial_count(10000, 0.1, 100000), 100000)
        self.assertEqual(benchmark_all.load_trial_count(10000000, 0.1, 100000), 1000000)
        self.assertEqual(benchmark_all.load_trial_count(1000000000, 1e308, 100000), 1000000)
        self.assertEqual(benchmark_all.load_trial_count(10000, 0.1, 1), 1000)
        counts = dict(offered=100000, processed=80000, drops=5000, invalidated_after_gap=15000,
                      achieved_messages_per_second=10000, peak_queue_occupancy=8192)
        runs = [dict(kind='load', folder='trial', status='PASS', counts=counts)]
        row = dict(folder='trial', variant='rate10000', component='load_intended_arrival_to_order_ready',
                   samples='80000', retained='80000', p99_ns='5000', p999_ns='6000', p9999_ns='')
        tails = benchmark_all.load_tail_rows([row], runs)
        self.assertTrue(tails[0]['accounting_ok'])
        table = '\n'.join(benchmark_all.load_tail_table(tails))
        self.assertIn('5.000 | 6.000 | — | — | 5000 / 15000', table)
        self.assertEqual(tails[0]['p9999_ns'], '')
        counts['processed'] -= 1
        self.assertFalse(benchmark_all.load_tail_rows([row], runs)[0]['accounting_ok'])

    def test_load_delivery_requires_complete_reconciled_counts(self):
        counts = dict(offered=100, requested_events=100, processed=100, drops=0,
                      invalidated_after_gap=0, gap_events=0, drop_policy=False)
        runs = [dict(kind='load', counts=counts)]
        self.assertTrue(benchmark_all.load_delivery_checks(runs)['lossless_backpressure'])
        counts['processed'] = 99
        self.assertFalse(benchmark_all.load_delivery_checks(runs)['all_events_accounted'])
        counts['drops'] = 1
        self.assertTrue(benchmark_all.load_delivery_checks(runs)['all_events_accounted'])
        self.assertFalse(benchmark_all.load_delivery_checks(runs)['lossless_backpressure'])
        counts['drop_policy'] = True
        self.assertTrue(benchmark_all.load_delivery_checks(runs)['lossless_backpressure'])
        counts['requested_events'] = 101
        self.assertFalse(benchmark_all.load_delivery_checks(runs)['all_requested_events_offered'])
        del counts['gap_events']
        self.assertFalse(benchmark_all.load_delivery_checks(runs)['counters_present'])

    def test_reference_import_checks_required_and_optional_fields(self):
        counts = dict(records_scanned=10, bytes_consumed=300, book_events=5, orders=1,
                      instruments=1, active_orders=0, session_markers_ns=dict(Q=123))
        self.assertTrue(benchmark_all.reference_counts_match(counts, counts))
        self.assertFalse(benchmark_all.reference_counts_match(dict(counts, orders=2), counts))
        self.assertFalse(benchmark_all.reference_counts_match(counts, {}))
        with_digest = dict(counts, event_digest=1234)
        self.assertTrue(benchmark_all.reference_counts_match(with_digest, with_digest))
        self.assertFalse(benchmark_all.reference_counts_match(dict(with_digest, event_digest=4321), with_digest))

    def run_native(self, binary, *args, success=True):
        output = subprocess.run([str(binary), *map(str, args)], capture_output=True, text=True, timeout=30)
        self.assertEqual(output.returncode == 0, success, output.stdout + output.stderr)
        return output

    def test_complete_deterministic_reference_and_malformed_input(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / 'fixture.bin'
            source.write_bytes(dataset())
            counts = []
            for mode in ('baseline', 'pooled'):
                dest = base / mode
                self.run_native(HISTORICAL, '--dataset', source, '--symbol', 'AAPL', '--verify',
                                '--warmup', 0, '--output', dest, *(['--pooled'] if mode == 'pooled' else []))
                count = json.loads((dest / 'counts.json').read_text())
                self.assertTrue(count['complete_to_eof'])
                self.assertEqual(count['book_events'], 10032)
                self.assertGreater(count['reference_checks'], 0)
                counts.append(count)
            self.assertEqual(counts[0]['event_digest'], counts[1]['event_digest'])
            self.assertEqual(counts[0]['orders'], counts[1]['orders'])
            source.write_bytes(dataset() + b'\x00')
            self.run_native(HISTORICAL, '--dataset', source, '--output', base / 'bad', success=False)
            bad = json.loads((base / 'bad/counts.json').read_text())
            self.assertFalse(bad['complete_to_eof'])
            self.assertTrue(bad['error'])

    def test_streaming_and_cached_workloads_preserve_counts(self):
        cpus = sorted(os.sched_getaffinity(0))
        if len(cpus) < 2:
            self.skipTest('Two allowed CPUs required')
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / 'fixture.bin'
            source.write_bytes(dataset())
            for mode in ('cached', 'stream'):
                dest = base / mode
                self.run_native(LOAD, '--dataset', source, '--output', dest, '--cpu', cpus[0],
                                '--producer-cpu', cpus[1], '--count', 16, '--rate', 10000,
                                *(['--stream'] if mode == 'stream' else []))
                count = json.loads((dest / 'counts.json').read_text())
                self.assertEqual(count['processed'], 16)
                self.assertEqual(count['drops'], 0)
                self.assertEqual(count['gap_events'], 0)
                self.assertEqual(count['streaming_source'], mode == 'stream')

    def test_invalid_numeric_options_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / 'fixture.bin'
            source.write_bytes(dataset())
            for flag, value in (('--warmup', '-1'), ('--max-records', '1junk'),
                                ('--speed', 'nan'), ('--rate', 'inf')):
                with self.subTest(flag=flag):
                    result = self.run_native(HISTORICAL, '--dataset', source, '--output', base / 'invalid',
                                             flag, value, success=False)
                    self.assertIn('option', result.stderr.lower())

    def test_exchange_timestamp_and_record_rate_pacing(self):
        data = bytearray(dataset())
        offset, records = 0, 0
        while offset < len(data):
            size = int.from_bytes(data[offset:offset+2], 'big')
            data[offset+7:offset+13] = (1000000000 + records * 10000).to_bytes(6, 'big')
            records += 1
            offset += size + 2
        digests = set()
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / 'paced.bin'
            source.write_bytes(data)
            for flag, value in (('--speed', 1), ('--speed', 10), ('--speed', 100), ('--rate', 100000)):
                dest = base / f'{flag[2:]}_{value}'
                self.run_native(HISTORICAL, '--dataset', source, '--output', dest, '--warmup', 0, flag, value)
                counts = json.loads((dest / 'counts.json').read_text())
                self.assertTrue(counts['complete_to_eof'])
                self.assertEqual(counts['book_events'], 10032)
                digests.add(counts['event_digest'])
                minimum = ((records-1)*10000 / value / 1e9) if flag == '--speed' else records / value
                self.assertGreaterEqual(counts['wall_seconds'], minimum * 0.99)
            self.assertEqual(len(digests), 1)


if __name__ == '__main__':
    unittest.main()

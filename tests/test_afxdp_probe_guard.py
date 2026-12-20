"""Exercise traffic validation and failure cleanup without root or network access."""
from contextlib import ExitStack, redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import signal
import socket
import struct
import subprocess
import tempfile
import unittest
from collections import deque
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location(
    'afxdp_probe', Path(__file__).resolve().parents[1] / 'scripts/afxdp_probe.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def good_report():
    return dict(mode='XDP_SKB', copy_mode=True, zero_copy=False,
                generic_mode_verified=True, copy_mode_verified=True, cleanup_ok=True,
                error='', kernel_filter_selftests=13, program_id=123,
                rx_frames=100, matched_frames=100, tx_submitted=100, tx_completed=100,
                unexpected_frames=0, tx_ring_full=0, filter_matched=100,
                filter_redirected=100, filter_passed=20)


def good_peer():
    return dict(sent=100, negative_frames_sent=5, validated_echoes=100, wrong_token_echoes=0)


class AfXdpProbeGuardTest(unittest.TestCase):
    def test_engine_tx_and_timer_distributions_are_checked_against_raw(self):
        stages = {key: probe.summarize_ns([100] * 900) for key in
                  ('rx_to_decode', 'rx_to_book', 'rx_to_strategy', 'rx_to_order_ready', 'generic_xdp_to_userspace')}
        engine = dict(processed=1000, orders=88, gaps=0, **stages,
                      rx_to_tx_order=probe.summarize_ns([200] * 80),
                      rx_to_tx_no_order=probe.summarize_ns([150] * 820),
                      timer_overhead=probe.summarize_ns([20] * 1000))
        native = dict(workload='nasdaq_itch_engine', frame_bytes=192, engine=engine,
                      af_xdp_counters=dict(rx_invalid_descs=0, tx_invalid_descs=0))
        peer = dict(engine_replies=1000, orders_received=88)
        probe.verify_engine(native, peer)
        engine['rx_to_tx_order']['p50_ns'] = 1000
        with self.assertRaisesRegex(RuntimeError, 'summary/raw mismatch'):
            probe.verify_engine(native, peer)
        engine['rx_to_tx_order']['p50_ns'] = 200
        engine['timer_overhead']['raw_ns'].pop()
        with self.assertRaisesRegex(RuntimeError, 'raw observations'):
            probe.verify_engine(native, peer)

    def test_same_interface_refused(self):
        with self.assertRaisesRegex(RuntimeError, 'different interfaces'):
            probe.inspect('enp2s0', 'enp2s0')

    def test_existing_filter_refused(self):
        for xdp in ({'mode': 2}, {'prog': {'id': 123}}, {'attached': 'generic'}):
            with self.subTest(xdp=xdp), self.assertRaisesRegex(RuntimeError, 'refusing to replace'):
                probe.reject_existing_xdp({'xdp': xdp})
        probe.reject_existing_xdp({})

    def test_root_required_before_creating_logs(self):
        with patch.object(probe.os, 'geteuid', return_value=1000):
            with self.assertRaisesRegex(RuntimeError, 'sudo'):
                probe.run({})

    def test_observed_mode_required(self):
        probe.verify_result(good_report(), good_peer(), 0)
        for key, value in (('mode', 'XDP_DRV'), ('zero_copy', True), ('copy_mode_verified', False),
                           ('generic_mode_verified', False), ('cleanup_ok', False),
                           ('kernel_filter_selftests', 0), ('program_id', 0), ('error', 'failure')):
            report = good_report()
            report[key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                probe.verify_result(report, good_peer(), 0)
        with self.assertRaises(RuntimeError):
            probe.verify_result(good_report(), good_peer(), 1)

    def test_dropped_or_unexpected_frames_cannot_be_certified(self):
        for key, value in (('rx_frames', 101), ('tx_submitted', 99), ('tx_completed', 99),
                           ('unexpected_frames', 1), ('tx_ring_full', 1),
                           ('filter_redirected', 0), ('filter_passed', 0)):
            report = good_report()
            report[key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                probe.verify_result(report, good_peer(), 0)
        for key, value in (('validated_echoes', 0), ('wrong_token_echoes', 1)):
            peer = good_peer()
            peer[key] = value
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                probe.verify_result(good_report(), peer, 0)

    def test_peer_ignores_outgoing_frames_and_deduplicates_echoes(self):
        state = dict(peer_mac='02:00:00:00:00:01', wired_mac='02:00:00:00:00:02', token='a' * 32)
        own, nic = bytes.fromhex('020000000001'), bytes.fromhex('020000000002')
        payload = b'\x88\xb6PBNICv1:' + b'a' * 32 + struct.pack('!I', 0) + b'\0\0'
        incoming = own + nic + payload
        outgoing = nic + own + payload
        wrong_token = bytearray(incoming)
        wrong_token[22] ^= 1
        frames = iter([outgoing, incoming, incoming, wrong_token])
        peer = MagicMock()

        def receive(_size):
            try:
                return next(frames)
            except StopIteration:
                raise socket.timeout from None

        peer.recv.side_effect = receive
        clock = iter(i / 1000 for i in range(10000))
        with patch.object(probe.time, 'monotonic', side_effect=lambda: next(clock)):
            result = probe.exchange_frames(peer, state, MagicMock(poll=lambda: None))
        self.assertEqual(result['validated_echoes'], 1)
        self.assertEqual(result['wrong_token_echoes'], 1)
        self.assertEqual(peer.send.call_count, 105)

    def test_nearest_rank_latency_summary_and_empty_input(self):
        summary = probe.summarize_ns(list(range(1000, 0, -1)))
        self.assertEqual(summary['samples'], 1000)
        self.assertEqual(summary['mean_ns'], 500.5)
        self.assertEqual(summary['p50_ns'], 500)
        self.assertEqual(summary['p95_ns'], 950)
        self.assertEqual(summary['p99_ns'], 990)
        self.assertEqual(summary['maximum_ns'], 1000)
        self.assertIsNone(probe.summarize_ns([])['p50_ns'])

    def test_rtt_excludes_warmup_loss_duplicates_and_unsent_sequences(self):
        state = dict(peer_mac='02:00:00:00:00:01', wired_mac='02:00:00:00:00:02',
                     token='a' * 32, latency_enabled=True)
        pending = deque()
        tick = 0
        peer = MagicMock()

        def send(frame):
            nonlocal tick
            tick += 1000
            if frame[22:54] != b'a' * 32:
                return
            sequence = struct.unpack('!I', frame[54:58])[0]
            echo = frame[6:12] + frame[:6] + frame[12:]
            if sequence == 0:
                future = bytearray(echo)
                future[54:58] = struct.pack('!I', 999)
                pending.append(bytes(future))
            if sequence != 125:
                pending.append(echo)
                if sequence == 150:
                    pending.append(echo)

        def receive(_size):
            nonlocal tick
            if not pending:
                raise socket.timeout
            tick += 2000
            return pending.popleft()

        peer.send.side_effect = send
        peer.recv.side_effect = receive
        clock = iter(i / 1000 for i in range(100000))
        with (patch.object(probe.time, 'monotonic', side_effect=lambda: next(clock)),
              patch.object(probe.time, 'perf_counter_ns', side_effect=lambda: tick)):
            result = probe.exchange_frames(peer, state, MagicMock(poll=lambda: None))
        timing = result['latency']
        self.assertEqual(result['validated_echoes'], 999)
        self.assertEqual(result['wrong_token_echoes'], 0)
        self.assertEqual(timing['warmup_validated'], 100)
        self.assertEqual(timing['rtt']['samples'], 899)
        self.assertEqual(set(timing['rtt']['raw_ns']), {3000})
        self.assertEqual(len(set(timing['rtt_sequences'])), 899)
        self.assertNotIn(125, timing['rtt_sequences'])
        self.assertEqual(peer.send.call_count, 1005)

    def test_latency_missing_coverage_or_corrupt_summary_is_rejected(self):
        native, peer = good_report(), good_peer()
        native['latency'] = dict(unit='ns', warmup_sequence_limit=100, warmup_received=10,
                                 samples_dropped=0, echo_processing=probe.summarize_ns([100] * 90),
                                 timer_overhead=probe.summarize_ns([10] * 1000))
        peer.update(sent=1000, latency=dict(unit='ns', warmup_sequence_limit=100, warmup_validated=10,
                                          rtt=probe.summarize_ns([3000] * 90), rtt_sequences=list(range(100, 190)),
                                          timer_overhead=probe.summarize_ns([20] * 1000)))
        probe.verify_latency(native, peer)
        native['latency']['echo_processing']['p50_ns'] = 1
        with self.assertRaisesRegex(RuntimeError, 'does not match'):
            probe.verify_latency(native, peer)
        native['latency']['echo_processing']['p50_ns'] = 100
        peer['latency']['warmup_validated'] = 11
        with self.assertRaisesRegex(RuntimeError, 'coverage'):
            probe.verify_latency(native, peer)

    def test_nasdaq_echo_requires_exact_payload_length_content_and_padding(self):
        state = dict(peer_mac='02:00:00:00:00:01', wired_mac='02:00:00:00:00:02',
                     token='a' * 32, latency_enabled=True, _nasdaq_messages=[b'A' * 36] * 1000)
        pending = deque()
        peer = MagicMock()

        def send(frame):
            if frame[22:54] != b'a' * 32:
                return
            self.assertEqual(len(frame), 128)
            self.assertEqual(int.from_bytes(frame[58:60], 'big'), 36)
            self.assertEqual(frame[60:96], b'A' * 36)
            echo = bytearray(frame[6:12] + frame[:6] + frame[12:])
            sequence = struct.unpack('!I', frame[54:58])[0]
            if sequence == 125:
                echo[60] ^= 1
            elif sequence == 126:
                echo[59] ^= 1
            elif sequence == 127:
                echo[127] ^= 1
            pending.append(bytes(echo))

        def receive(_size):
            if not pending:
                raise socket.timeout
            return pending.popleft()

        peer.send.side_effect = send
        peer.recv.side_effect = receive
        clock = iter(i / 1000 for i in range(100000))
        with patch.object(probe.time, 'monotonic', side_effect=lambda: next(clock)):
            result = probe.exchange_frames(peer, state, MagicMock(poll=lambda: None))
        self.assertEqual(result['nasdaq_payload_echoes'], 997)
        self.assertEqual(result['itch_bytes_verified'], 997 * 36)
        self.assertEqual(result['corrupted_payload_echoes'], 3)
        native = dict(frame_bytes=128, workload='nasdaq_itch_echo')
        with self.assertRaisesRegex(RuntimeError, 'not verified'):
            probe.verify_nasdaq(native, result)
        result['corrupted_payload_echoes'] = 0
        probe.verify_nasdaq(native, result)
        native['frame_bytes'] = 60
        with self.assertRaisesRegex(RuntimeError, 'not verified'):
            probe.verify_nasdaq(native, result)

    def test_engine_reply_validates_binary_order_and_stage_boundaries(self):
        reply = bytearray(192)
        reply[54:58] = (0).to_bytes(4, 'big')
        reply[58:60] = (132).to_bytes(2, 'big')
        reply[60:64] = b'PBTE'
        reply[64] = 1
        reply[66:68] = (48).to_bytes(2, 'big')
        reply[68:100] = struct.pack('!QQQQ', 10, 20, 30, 40)
        order = bytearray(48)
        order[:8] = b'PB\x01\x02\x00\x10\x00\x20'
        order[8:12] = (11).to_bytes(4, 'big')
        order[16:24] = (1).to_bytes(8, 'big')
        order[24:28] = (13).to_bytes(4, 'big')
        order[28:36] = (10000).to_bytes(8, 'big', signed=True)
        order[36:40] = (10).to_bytes(4, 'big')
        order[40:43] = b'\x01\x01\x01'
        reply[108:156] = order
        state = dict(nasdaq=dict(first_book_sequence=11, stock_locate=13), _nasdaq_messages=[b'A' * 36])
        self.assertEqual(probe.decode_engine_reply(reply, 0, state), 1)
        for offset in (60, 67, 108, 119, 135, 144, 148):
            damaged = bytearray(reply)
            damaged[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(RuntimeError):
                probe.decode_engine_reply(damaged, 0, state)
        reply[64] = 4
        with self.assertRaisesRegex(RuntimeError, 'sequence gap'):
            probe.decode_engine_reply(reply, 0, state)

    def simulate_run(self, *, ready=True, interrupt=False, postcheck_failure=False):
        state = dict(wired='enp2s0', peer='wlp3s0', peer_mac='02:00:00:00:00:01',
                     binary='/unused/probe', bpf_object='/unused/filter.o', gateway='192.0.2.1')
        process = MagicMock()
        process.poll.return_value = None if ready else 1
        process.wait.return_value = 0
        if interrupt:
            process.wait.side_effect = [subprocess.TimeoutExpired('probe', 5), 0]
        report = good_report()
        if not ready:
            report.update(error='injected load failure', cleanup_ok=True, generic_mode_verified=False)

        def start(_args, stdout, **_kwargs):
            stdout.write('READY\n' if ready else 'injected load failure\n')
            stdout.flush()
            (Path(stdout.name).parent / 'afxdp.json').write_text(json.dumps(report))
            return process

        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(patch.object(probe, 'ROOT', Path(directory)))
            stack.enter_context(patch.object(probe.os, 'geteuid', return_value=0))
            stack.enter_context(patch.object(probe.os, 'chown'))
            signals = stack.enter_context(patch.object(probe.signal, 'signal'))
            stack.enter_context(patch.object(probe.socket, 'socket', return_value=MagicMock()))
            stack.enter_context(patch.object(probe.subprocess, 'Popen', side_effect=start))
            commands = stack.enter_context(patch.object(probe, 'command', return_value=''))
            stack.enter_context(patch.object(probe, 'exchange_frames', return_value=good_peer(),
                                            side_effect=KeyboardInterrupt() if interrupt else None))
            postcheck = stack.enter_context(patch.object(probe, 'verify_unchanged', return_value={'xdp_removed': True},
                                                       side_effect=RuntimeError('injected postcheck failure') if postcheck_failure else None))
            error = None
            try:
                probe.run(state)
            except RuntimeError as caught:
                error = str(caught)
            saved = json.loads(next(Path(directory).rglob('summary.json')).read_text())
            postcheck.assert_called_once_with(state)
            self.assertTrue(all(call.args[0] == 'ping' for call in commands.call_args_list))
            self.assertGreaterEqual(signals.call_count, 4)  # Ignore during cleanup, then restore handlers.
        return saved, process, error

    def test_early_load_failure_keeps_report_and_runs_postcheck(self):
        saved, process, error = self.simulate_run(ready=False)
        self.assertIn('did not become ready', error)
        self.assertEqual(saved['status'], 'INCOMPLETE')
        self.assertEqual(saved['application']['error'], 'injected load failure')
        self.assertTrue(saved['postcheck']['xdp_removed'])
        process.terminate.assert_not_called()

    def test_interrupted_hung_child_is_killed_before_postcheck(self):
        saved, process, error = self.simulate_run(interrupt=True)
        self.assertIn('KeyboardInterrupt', error)
        process.terminate.assert_called_once()
        process.kill.assert_called_once()
        self.assertEqual(saved['status'], 'INCOMPLETE')
        self.assertTrue(saved['postcheck']['xdp_removed'])

    def test_postcheck_failure_overrides_io_success(self):
        saved, _process, error = self.simulate_run(postcheck_failure=True)
        self.assertEqual(saved['status'], 'POSTCHECK_FAILED')
        self.assertIn('injected postcheck failure', error)

    def test_only_verified_io_and_cleanup_produce_success(self):
        saved, process, error = self.simulate_run()
        self.assertIsNone(error)
        self.assertEqual(saved['status'], 'AF_XDP_GENERIC_COPY_VERIFIED')
        process.send_signal.assert_called_once_with(signal.SIGINT)


if __name__ == '__main__':
    unittest.main()

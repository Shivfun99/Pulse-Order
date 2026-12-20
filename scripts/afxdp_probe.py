#!/usr/bin/env python3
"""Bounded AF_XDP generic/copy probe. Keeps the NIC on its Linux driver."""

import argparse
from datetime import datetime
import ipaddress
import json
import math
import os
from pathlib import Path
import secrets
import signal
import socket
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent


def command(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=15)
    if result.returncode:
        raise RuntimeError(f"{' '.join(args)}: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout.strip()


def link_info(iface):
    return json.loads(command('ip', '-j', '-details', 'link', 'show', 'dev', iface))[0]


def reject_existing_xdp(link):
    if link.get('xdp'):
        raise RuntimeError('Existing XDP configuration found; refusing to replace or detach it')


def ipv4_addresses(iface):
    addresses = json.loads(command('ip', '-j', 'address', 'show', 'dev', iface))[0]['addr_info']
    return sorted(f"{entry['local']}/{entry['prefixlen']}" for entry in addresses if entry['family'] == 'inet')


def inspect(wired, peer, build_dir=None):
    if wired == peer:
        raise RuntimeError('Wired and Wi-Fi peer must be different interfaces')
    for iface in (wired, peer):
        if not iface or len(iface) > 15 or any(ch not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-' for ch in iface):
            raise RuntimeError('Invalid interface name')
    paths = Path('/sys/class/net')
    wired_path, peer_path = paths / wired, paths / peer
    if (wired_path / 'wireless').exists() or not (peer_path / 'wireless').exists():
        raise RuntimeError('Choose a wired NIC and a separate connected Wi-Fi peer')
    if (wired_path / 'carrier').read_text().strip() != '1' or (peer_path / 'operstate').read_text().strip() != 'up':
        raise RuntimeError('Keep Ethernet and Wi-Fi connected')
    link = link_info(wired)
    reject_existing_xdp(link)
    if link.get('num_rx_queues') != 1:
        raise RuntimeError('This bounded probe requires exactly one RX queue; it does not reconfigure queues')
    build = Path(build_dir).resolve() if build_dir else ROOT / 'build'
    binary, program = build / 'pulsebook_afxdp_probe', build / 'pulsebook_probe.bpf.o'
    if not binary.is_file() or not program.is_file():
        raise RuntimeError('Build pulsebook_afxdp_probe with PULSEBOOK_ENABLE_AF_XDP=ON first')
    driver = (wired_path / 'device/driver').resolve(strict=True).name
    routes = json.loads(command('ip', '-j', '-4', 'route', 'show', 'default'))
    gateways = [route['gateway'] for route in routes if route.get('dev') == wired and route.get('gateway')]
    if not gateways:
        gateways = [route['gateway'] for route in routes if route.get('dev') == peer and route.get('gateway')]
    addresses = ipv4_addresses(wired)
    if not gateways or not any(ipaddress.ip_address(gateways[0]) in ipaddress.ip_interface(addr).network for addr in addresses):
        raise RuntimeError('A gateway reachable on the wired IPv4 subnet is required for the normal-traffic check')
    command('ping', '-4', '-I', wired, '-c', '2', '-W', '2', gateways[0])
    own, remote = (wired_path / 'address').read_text().strip(), (peer_path / 'address').read_text().strip()
    if own == remote:
        raise RuntimeError('Peer and wired MAC addresses must differ')
    return {'wired': wired, 'peer': peer, 'driver': driver, 'ifindex': link['ifindex'],
            'wired_mac': own, 'peer_mac': remote, 'gateway': gateways[0], 'ipv4_before': addresses,
            'binary': str(binary), 'bpf_object': str(program), 'mode': 'XDP_SKB', 'copy_mode': True,
            'zero_copy': False}


def summarize_ns(samples):
    ordered = sorted(samples)
    if not ordered:
        return {'samples': 0, 'mean_ns': None, 'p50_ns': None, 'p95_ns': None,
                'p99_ns': None, 'maximum_ns': None, 'raw_ns': [], 'minimum_ns': None, 'p90_ns': None,
                'stddev_ns': None, 'p999_ns': None, 'p9999_ns': None}
    mean = sum(samples) / len(samples)
    return {'samples': len(samples), 'mean_ns': mean, 'minimum_ns': ordered[0],
            'stddev_ns': math.sqrt(sum((value - mean) ** 2 for value in samples) / len(samples)),
            'p999_ns': ordered[math.ceil(0.999 * len(ordered)) - 1] if len(ordered) >= 10000 else None,
            'p9999_ns': ordered[math.ceil(0.9999 * len(ordered)) - 1] if len(ordered) >= 100000 else None,
            **{name: ordered[math.ceil(quantile * len(ordered)) - 1]
               for name, quantile in (('p50_ns', 0.50), ('p90_ns', 0.90), ('p95_ns', 0.95), ('p99_ns', 0.99))},
            'maximum_ns': ordered[-1], 'raw_ns': samples}


def prepare_nasdaq(file, symbol, engine=False, build_dir=None):
    source = Path(file).resolve(strict=True)
    binary = (Path(build_dir).resolve() if build_dir else ROOT / 'build') / 'pulsebook_itch_sample'
    result = subprocess.run([str(binary), '--file', str(source), '--symbol', symbol, '--count', '1000', *(['--engine'] if engine else [])],
                            capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or 'ITCH sample extraction failed')
    sample = json.loads(result.stdout)
    messages = [bytes.fromhex(value) for value in sample.pop('messages')]
    sizes = {ord(kind): size for kind, size in dict(S=12, R=39, H=25, Y=20, N=20, L=26,
             V=35, W=12, K=28, J=35, h=21, A=36, F=40, E=31, C=36, X=23, D=19,
             U=35, P=44, Q=40, B=19, I=50).items()}
    if len(messages) != 1000 or not messages[0] or (not engine and messages[0][0] != ord('R')):
        raise RuntimeError('Expected directory plus selected-symbol ITCH book records')
    for message in messages:
        if (not message or len(message) != sizes.get(message[0]) or
                (int.from_bytes(message[1:3], 'big') != sample['stock_locate'] and not (engine and message[0]==ord('S')))):
            raise RuntimeError('Invalid selected ITCH record')
    sample.update(file=str(source), symbol=symbol.upper(), records=len(messages),
                  itch_bytes=sum(map(len, messages)), frame_bytes=192 if engine else 128,
                  receiver='ITCH/book/strategy/risk/order encoding' if engine else 'byte-for-byte echo; no strategy execution')
    sample['sample_book_events'] = sum(chr(message[0]) in 'AFECXDU' for message in messages)
    return sample, messages


def exchange_frames(peer_socket, state, process):
    own = bytes.fromhex(state['peer_mac'].replace(':', ''))
    nic = bytes.fromhex(state['wired_mac'].replace(':', ''))
    payload = b'PBNICv1:' + state['token'].encode('ascii')
    seen, bad_echoes = set(), 0
    timed = state.get('latency_enabled', False)
    count, warmup, interval = (1000, 100, 0.01) if timed else (100, 0, 0.05)
    messages = state.get('_nasdaq_messages')
    frame_bytes = 128 if messages else 60
    bad_payloads, verified_bytes = 0, 0
    starts, rtts, sequences = {}, [], []
    overhead = []
    if timed:
        for _ in range(1000):
            start = time.perf_counter_ns()
            end = time.perf_counter_ns()
            overhead.append(end - start)
    for sequence in range(count):
        if process.poll() is not None:
            raise RuntimeError('AF_XDP process exited before the peer finished; inspect afxdp.log')
        record = messages[sequence] if messages else b''
        body = struct.pack('!H', len(record)) + record
        frame = (nic + own + b'\x88\xb6' + payload + struct.pack('!I', sequence) + body).ljust(frame_bytes, b'\0')
        if timed:
            starts[sequence] = time.perf_counter_ns()
        peer_socket.send(frame)
        if sequence < 100 and sequence % 20 == 0:
            wrong_nonce = bytearray(frame)
            wrong_nonce[22] ^= 1
            peer_socket.send(wrong_nonce)
        until = time.monotonic() + interval
        while time.monotonic() < until:
            peer_socket.settimeout(max(0.001, until - time.monotonic()))
            try:
                reply = peer_socket.recv(2048)
                received_ns = time.perf_counter_ns() if timed else None
            except socket.timeout:
                break
            if len(reply) != frame_bytes or reply[:6] != own or reply[6:12] != nic or reply[12:14] != b'\x88\xb6':
                continue
            if reply[14:54] != payload:
                bad_echoes += 1
                continue
            seq = struct.unpack('!I', reply[54:58])[0]
            if seq <= sequence and seq not in seen:
                if messages:
                    expected = (struct.pack('!H', len(messages[seq])) + messages[seq]).ljust(70, b'\0')
                    if reply[58:] != expected:
                        bad_payloads += 1
                        continue
                    verified_bytes += len(messages[seq])
                seen.add(seq)
                if timed and seq >= warmup:
                    rtts.append(received_ns - starts[seq])
                    sequences.append(seq)
    result = {'sent': count, 'negative_frames_sent': 5, 'validated_echoes': len(seen),
              'wrong_token_echoes': bad_echoes}
    if messages:
        result.update(nasdaq_payload_echoes=len(seen), corrupted_payload_echoes=bad_payloads,
                      itch_bytes_verified=verified_bytes)
    if timed:
        result['latency'] = {'clock': 'time.perf_counter_ns', 'unit': 'ns',
                             'boundary': 'before Wi-Fi send() to after matching recv(); includes Python, scheduling, Wi-Fi, router, Ethernet and AF_XDP echo',
                             'warmup_sequence_limit': warmup,
                             'warmup_validated': sum(seq < warmup for seq in seen),
                             'rtt_sequences': sequences, 'rtt': summarize_ns(rtts),
                             'timer_overhead': summarize_ns(overhead)}
    return result


def verify_unchanged(state):
    if state.get('virtual_pair'):
        current = link_info(state['wired'])
        reject_existing_xdp(current)
        if current['ifindex'] != state['ifindex'] or current.get('linkinfo', {}).get('info_kind') != 'veth':
            raise RuntimeError('Temporary veth identity changed')
        result = verify_unchanged(state['host_state'])
        result['virtual_identity_unchanged'] = True
        return result
    current = link_info(state['wired'])
    reject_existing_xdp(current)
    driver = (Path('/sys/class/net') / state['wired'] / 'device/driver').resolve(strict=True).name
    if driver != state['driver'] or current['ifindex'] != state['ifindex']:
        raise RuntimeError('Interface driver or identity changed during the probe')
    after = ipv4_addresses(state['wired'])
    if not set(state['ipv4_before']).issubset(after):
        raise RuntimeError('An original wired IPv4 address is no longer present')
    command('ping', '-4', '-I', state['wired'], '-c', '2', '-W', '2', state['gateway'])
    return {'driver_unchanged': True, 'xdp_removed': True, 'ipv4_after': after, 'normal_traffic_after': True}


def normal_traffic_check(state):
    host = state.get('host_state') or state
    command('ping', '-4', '-I', host['wired'], '-c', '2', '-W', '2', host['gateway'])


def decode_engine_reply(reply, sequence, state):
    if (len(reply) != 192 or reply[58:60] != b'\x00\x84' or reply[60:64] != b'PBTE' or
            int.from_bytes(reply[54:58], 'big') != sequence):
        raise RuntimeError('Malformed integrated engine response')
    status, order_size = reply[64], int.from_bytes(reply[66:68], 'big')
    if status == 4:
        raise RuntimeError('Engine reported a transport sequence gap; restart with a clean bootstrap')
    if status not in (0, 1, 2, 3) or order_size != (48 if status == 1 else 0):
        raise RuntimeError('Invalid integrated engine status/order length')
    decoded, book, strategy, ready = struct.unpack('!QQQQ', reply[68:100])
    if not 0 < decoded <= book <= strategy <= ready:
        raise RuntimeError('Invalid integrated stage timestamps')
    if status == 1:
        order = reply[108:156]
        if (order[:8] != b'PB\x01\x02\x00\x10\x00\x20' or
                int.from_bytes(order[8:12], 'big') != state['nasdaq']['first_book_sequence'] + sum(chr(message[0]) in 'AFECXDU' for message in state['_nasdaq_messages'][:sequence+1]) - 1 or
                not int.from_bytes(order[16:24], 'big') or
                int.from_bytes(order[24:28], 'big') != state['nasdaq']['stock_locate'] or
                int.from_bytes(order[28:36], 'big', signed=True) <= 0 or
                int.from_bytes(order[36:40], 'big') != 10 or order[40] not in (1, 2) or
                order[41:43] != b'\x01\x01'):
            raise RuntimeError('Invalid encoded trading order')
    return status


def exchange_engine_frames(peer_socket, state, process):
    own = bytes.fromhex(state['peer_mac'].replace(':', ''))
    nic = bytes.fromhex(state['wired_mac'].replace(':', ''))
    marker = b'PBNICv1:' + state['token'].encode('ascii')
    rtts, sequences, overhead = [], [], []
    retries, orders, bad_tokens, transmissions = 0, 0, 0, 0
    order_ids = set()
    for _ in range(1000):
        a = time.perf_counter_ns()
        b = time.perf_counter_ns()
        overhead.append(b - a)
    for sequence, record in enumerate(state['_nasdaq_messages']):
        frame = (nic + own + b'\x88\xb6' + marker + struct.pack('!IH', sequence, len(record)) + record).ljust(192, b'\0')
        original_start = time.perf_counter_ns()
        received = False
        for attempt in range(4):
            if process.poll() is not None:
                raise RuntimeError('Integrated engine exited; inspect afxdp.log')
            peer_socket.send(frame)
            transmissions += 1
            retries += attempt > 0
            if attempt == 0 and sequence < 100 and sequence % 20 == 0:
                invalid = bytearray(frame)
                invalid[22] ^= 1
                peer_socket.send(invalid)
            deadline = time.monotonic() + 0.05
            while time.monotonic() < deadline:
                peer_socket.settimeout(max(0.001, deadline - time.monotonic()))
                try:
                    reply = peer_socket.recv(2048)
                    end = time.perf_counter_ns()
                except socket.timeout:
                    break
                if len(reply) != 192 or reply[:6] != own or reply[6:12] != nic or reply[12:14] != b'\x88\xb6':
                    continue
                if reply[14:54] != marker:
                    bad_tokens += 1
                    continue
                if int.from_bytes(reply[54:58], 'big') != sequence:
                    continue  # Late duplicates cannot create another decision/sample.
                status = decode_engine_reply(reply, sequence, state)
                if status == 1:
                    order_id = int.from_bytes(reply[124:132], 'big')
                    if order_id in order_ids:
                        raise RuntimeError('Engine reused a client order identifier')
                    order_ids.add(order_id)
                orders += status == 1
                if sequence >= 100:
                    rtts.append(end - original_start)
                    sequences.append(sequence)
                received = True
                break
            if received:
                break
        if not received:
            raise RuntimeError(f'No engine response for sequence {sequence}; stopped before sending inconsistent deltas')
    return dict(sent=1000, validated_echoes=1000, negative_frames_sent=5, wrong_token_echoes=bad_tokens,
                path_kind=state.get('path_kind', 'wifi_router_ethernet'),
                engine_replies=1000, orders_received=orders, retransmissions=retries, transport_frames_sent=transmissions,
                latency=dict(clock='time.perf_counter_ns', unit='ns', boundary='First send attempt to validated engine response; includes retries, scheduling and ' + ('local veth software path' if state.get('path_kind') == 'local_veth' else 'full Wi-Fi/router/Ethernet path'),
                             warmup_sequence_limit=100, warmup_validated=100, rtt_sequences=sequences,
                             rtt=summarize_ns(rtts), timer_overhead=summarize_ns(overhead)))


def verify_result(native, peer, exit_code):
    """Only certify the observed mode and reconciled I/O, never requested flags alone."""
    if (exit_code != 0 or native.get('mode') != 'XDP_SKB' or
            native.get('copy_mode') is not True or native.get('zero_copy') is not False or
            native.get('generic_mode_verified') is not True or native.get('copy_mode_verified') is not True or
            native.get('cleanup_ok') is not True or native.get('error') != '' or
            native.get('kernel_filter_selftests') != 13 or not native.get('program_id') or
            peer.get('sent') not in (100, 1000) or
            not 0 < peer.get('validated_echoes', 0) <= peer['sent'] or peer.get('wrong_token_echoes') != 0):
        raise RuntimeError('Generic/copy I/O was not verified; inspect mode, frame counters and router bridging')
    matched = native.get('matched_frames', 0)
    if (matched < peer['validated_echoes'] or
            any(native.get(key) != matched for key in ('rx_frames', 'tx_submitted', 'tx_completed')) or
            native.get('unexpected_frames') != 0 or native.get('tx_ring_full') != 0 or
            native.get('filter_matched', 0) < matched or native.get('filter_redirected', 0) < matched or
            native.get('filter_passed', 0) == 0):
        raise RuntimeError('AF_XDP frame counters did not reconcile')


def verify_latency(native, peer):
    app, remote = native.get('latency') or {}, peer.get('latency') or {}
    echo, rtt = app.get('echo_processing') or {}, remote.get('rtt') or {}
    if (peer.get('sent') != 1000 or app.get('unit') != 'ns' or remote.get('unit') != 'ns' or
            app.get('warmup_sequence_limit') != 100 or remote.get('warmup_sequence_limit') != 100 or
            app.get('samples_dropped') != 0 or
            echo.get('samples', 0) + app.get('warmup_received', 0) + (native.get('engine') or {}).get('duplicates', 0) != native['matched_frames'] or
            rtt.get('samples', 0) + remote.get('warmup_validated', 0) != peer['validated_echoes'] or
            len(remote.get('rtt_sequences', [])) != rtt.get('samples')):
        raise RuntimeError('Latency sample coverage did not reconcile; rebuild the app if its timing fields are missing')
    for distribution in (echo, rtt, app.get('timer_overhead') or {}, remote.get('timer_overhead') or {}):
        raw = distribution.get('raw_ns', [])
        if (not raw or len(raw) != distribution.get('samples') or
                any(type(value) is not int or value < 0 for value in raw)):
            raise RuntimeError('Missing or invalid raw latency samples')
        expected = summarize_ns(raw)
        for key in ('mean_ns', 'p50_ns', 'p95_ns', 'p99_ns', 'maximum_ns'):
            if not math.isclose(distribution.get(key, -1), expected[key], rel_tol=1e-5, abs_tol=1):
                raise RuntimeError('Latency summary does not match raw samples')


def verify_nasdaq(native, peer):
    if (native.get('frame_bytes') != 128 or native.get('workload') != 'nasdaq_itch_echo' or
            peer.get('nasdaq_payload_echoes') != peer['validated_echoes'] or
            peer.get('corrupted_payload_echoes') != 0 or peer.get('itch_bytes_verified', 0) <= 0):
        raise RuntimeError('Nasdaq payload transfer was not verified')


def verify_engine(native, peer):
    engine = native.get('engine') or {}
    if (native.get('workload') != 'nasdaq_itch_engine' or native.get('frame_bytes') != 192 or
            engine.get('processed') != 1000 or engine.get('gaps') != 0 or peer.get('engine_replies') != 1000 or
            engine.get('orders') != peer.get('orders_received') or native['af_xdp_counters'].get('rx_invalid_descs') != 0 or
            native['af_xdp_counters'].get('tx_invalid_descs') != 0):
        raise RuntimeError('Integrated engine counters did not reconcile')
    for key in ('rx_to_decode', 'rx_to_book', 'rx_to_strategy', 'rx_to_order_ready', 'generic_xdp_to_userspace'):
        distribution = engine.get(key, {})
        if distribution.get('samples') != 900:
            raise RuntimeError('Integrated engine stage coverage is incomplete')
        raw = distribution.get('raw_ns', [])
        if len(raw) != 900 or any(type(value) is not int or value < 0 for value in raw):
            raise RuntimeError('Invalid integrated engine raw observations')
        expected = summarize_ns(raw)
        if any(not math.isclose(distribution.get(field, -1), expected[field], rel_tol=1e-5, abs_tol=1)
               for field in ('mean_ns', 'p50_ns', 'p95_ns', 'p99_ns', 'maximum_ns')):
            raise RuntimeError('Integrated engine summary/raw mismatch')
    if engine.get('rx_to_tx_order', {}).get('samples', 0) + engine.get('rx_to_tx_no_order', {}).get('samples', 0) != 900:
        raise RuntimeError('Integrated order/no-order TX coverage is incomplete')
    for key in ('rx_to_tx_order', 'rx_to_tx_no_order', 'timer_overhead'):
        distribution = engine.get(key) or {}
        raw = distribution.get('raw_ns', [])
        if (len(raw) != distribution.get('samples') or
                any(type(value) is not int or value < 0 for value in raw) or
                (key == 'timer_overhead' and len(raw) != 1000)):
            raise RuntimeError('Invalid integrated TX/timer raw observations')
        if raw:
            expected = summarize_ns(raw)
            if any(not math.isclose(distribution.get(field, -1), expected[field], rel_tol=1e-5, abs_tol=1)
                   for field in ('minimum_ns', 'mean_ns', 'p50_ns', 'p90_ns', 'p95_ns', 'p99_ns', 'maximum_ns', 'stddev_ns')):
                raise RuntimeError('Integrated TX/timer summary/raw mismatch')


def print_latency(native, peer):
    for label, distribution in (
            ('AF_XDP engine application processing (mixed outcomes, legacy timer interval)' if native.get('engine') else 'AF_XDP echo RX descriptor -> TX submission', native['latency']['echo_processing']),
            ('Local veth AF_XDP software round trip' if peer.get('path_kind') == 'local_veth' else 'Full Wi-Fi/router/Ethernet software round trip', peer['latency']['rtt'])):
        print(f"{label}: {distribution['samples']} samples; "
              f"p50 {distribution['p50_ns'] / 1000:.3f} us; "
              f"p95 {distribution['p95_ns'] / 1000:.3f} us; "
              f"p99 {distribution['p99_ns'] / 1000:.3f} us; "
              f"max {distribution['maximum_ns'] / 1000:.3f} us")
    print('Includes timer overhead; no overhead subtraction. Warmup sequence numbers 0-99 excluded.')
    print('Descriptor-processing intervals exclude kernel RX and prior polling/queue wait; TX submission excludes TX kick/completion and the wire.')
    if native.get('engine'):
        print('Use rx_to_tx_order/no_order for the immediate TX-publication boundary; generic_xdp_to_userspace measures the preceding software handoff.')
    print('Round trip includes both software processes, kernel processing and scheduling; physical mode also includes Wi-Fi/router/Ethernet. Do not divide RTT by two.')


def run(state):
    if os.geteuid() != 0:
        raise RuntimeError('Run --run with sudo in your terminal; no administrator password is accepted in chat')
    output = ROOT / 'results/local' / (datetime.now().strftime('afxdp_%Y%m%d_%H%M%S_') + str(os.getpid()))
    output.mkdir(parents=True, exist_ok=False)
    state['result_directory'] = str(output)
    state.update(token=secrets.token_hex(16), timestamp=datetime.now().astimezone().isoformat(), status='INCOMPLETE')
    process, log, error = None, None, None
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x88B6)) as peer_socket:
            peer_socket.bind((state['peer'], 0x88B6))
            args = [state['binary'], '--iface', state['wired'], '--peer', state['peer_mac'],
                    '--token', state['token'], '--bpf', state['bpf_object'], '--report', str(output / 'afxdp.json')]
            if state.get('latency_enabled'):
                args.append('--latency')
            if state.get('nasdaq'):
                args.append('--nasdaq')
            if state.get('engine_enabled'):
                args += ['--engine', '--dataset', state['nasdaq']['file'], '--symbol', state['nasdaq']['symbol'],
                         '--bootstrap-records', str(state['nasdaq']['bootstrap_records'])]
            if state.get('engine_cpu') is not None:
                args += ['--cpu', str(state['engine_cpu'])]
            state['command'] = args
            log = (output / 'afxdp.log').open('w')
            process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
            print('Loading and kernel-testing the selective filter; Linux NIC driver stays attached...', flush=True)
            deadline = time.monotonic() + 15
            while 'READY\n' not in (output / 'afxdp.log').read_text():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError('AF_XDP did not become ready; inspect afxdp.log and afxdp.json')
                time.sleep(0.1)
            normal_traffic_check(state)
            state['normal_traffic_during'] = True
            count = 1000 if state.get('latency_enabled') else 100
            print(f'Generic/copy mode ready; normal ping traffic passes. Sending {count} tagged probes...', flush=True)
            state['peer_results'] = (exchange_engine_frames if state.get('engine_enabled') else exchange_frames)(peer_socket, state, process)
            process.send_signal(signal.SIGINT)
            state['exit_code'] = process.wait(timeout=5)
            native = json.loads((output / 'afxdp.json').read_text())
            state['application'] = native
            verify_result(native, state['peer_results'], state['exit_code'])
            if state.get('engine_enabled'):
                verify_engine(native, state['peer_results'])
            elif state.get('nasdaq'):
                verify_nasdaq(native, state['peer_results'])
            if state.get('latency_enabled'):
                verify_latency(native, state['peer_results'])
            state['status'] = 'AF_XDP_TRADING_ENGINE_VERIFIED' if state.get('engine_enabled') else 'AF_XDP_GENERIC_COPY_VERIFIED'
    except (Exception, KeyboardInterrupt) as caught:
        error = str(caught) or type(caught).__name__
        state['error'] = error
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()  # Unpinned BPF link detaches on last-FD close too.
                process.wait()
        if log is not None:
            log.close()
        report = output / 'afxdp.json'
        if report.is_file() and 'application' not in state:
            try:
                state['application'] = json.loads(report.read_text())
            except (ValueError, OSError) as caught:
                state['application_report_error'] = str(caught)
        try:
            state['postcheck'] = verify_unchanged(state)
        except Exception as caught:
            state['postcheck_error'] = str(caught)
            state['status'] = 'POSTCHECK_FAILED'
            error = (error + '; postcheck: ' + str(caught)) if error else str(caught)
        (output / 'summary.json').write_text(json.dumps({key: value for key, value in state.items()
                                                       if not key.startswith('_')}, indent=2) + '\n')
        uid, gid = int(os.environ.get('SUDO_UID', 0)), int(os.environ.get('SUDO_GID', 0))
        for path in [*output.iterdir(), output]:
            os.chown(path, uid, gid)
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
        print('Results:', output)
        print('Status:', state['status'])
        print('Mode: generic XDP with packet copies; no direct NIC DMA or physical wire latency measurement.')
        if state['status'] in ('AF_XDP_GENERIC_COPY_VERIFIED', 'AF_XDP_TRADING_ENGINE_VERIFIED') and state.get('latency_enabled'):
            if state.get('engine_enabled'):
                print('Historical ITCH events processed by actual book/strategy/risk/encoding pipeline:', state['application']['engine']['processed'])
                print('Encoded order responses validated:', state['peer_results']['orders_received'])
                for key in ('rx_to_decode', 'rx_to_book', 'rx_to_strategy', 'rx_to_order_ready', 'rx_to_tx_order', 'rx_to_tx_no_order', 'generic_xdp_to_userspace'):
                    distribution = state['application']['engine'][key]
                    print(key, f"samples={distribution['samples']}, p50={distribution['p50_ns']} ns, p99={distribution['p99_ns']} ns" if distribution['samples'] else 'NOT_MEASURED: no eligible events')
            elif state.get('nasdaq'):
                peer = state['peer_results']
                print(f"Nasdaq {state['nasdaq']['symbol']}: {peer['nasdaq_payload_echoes']}/1000 record payloads verified; "
                      f"{peer['itch_bytes_verified']} ITCH bytes. Receiver is an echo app, not the trading engine.")
            print_latency(state['application'], state['peer_results'])
    if error:
        raise RuntimeError(error)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wired', default='enp2s0')
    parser.add_argument('--peer', default='wlp3s0')
    parser.add_argument('--run', action='store_true', help='Run the bounded selective AF_XDP test with sudo')
    parser.add_argument('--latency', action='store_true', help='Time 1000 probes; exclude sequence numbers 0-99 as warmup')
    parser.add_argument('--nasdaq', metavar='ITCH_FILE', help='Transfer 1000 real ITCH records in 128-byte frames; enables timing')
    parser.add_argument('--symbol', default='AAPL', help='Historical symbol selected by --nasdaq (default AAPL)')
    parser.add_argument('--engine', action='store_true', help='Use the actual trading pipeline with reliable, ordered historical ITCH requests')
    parser.add_argument('--build-dir', type=Path, default=ROOT / 'build')
    parser.add_argument('--cpu', type=int, help='Pin native engine process to this allowed CPU')
    parser.add_argument('--peer-cpu', type=int, help='Pin this Wi-Fi peer process to this allowed CPU')
    args = parser.parse_args()
    if args.engine and not args.nasdaq:
        parser.error('--engine requires --nasdaq FILE')
    allowed = os.sched_getaffinity(0)
    if any(cpu is not None and cpu not in allowed for cpu in (args.cpu, args.peer_cpu)):
        parser.error('Select CPUs from the allowed affinity set')
    state = inspect(args.wired, args.peer, args.build_dir)
    state.update(engine_enabled=args.engine, engine_cpu=args.cpu)
    state['latency_enabled'] = args.latency or bool(args.nasdaq)
    if args.nasdaq:
        state['nasdaq'], state['_nasdaq_messages'] = prepare_nasdaq(args.nasdaq, args.symbol, args.engine, args.build_dir)
    elif args.symbol != 'AAPL':
        parser.error('--symbol requires --nasdaq')
    print(json.dumps({key: value for key, value in state.items() if not key.startswith('_')}, indent=2), flush=True)
    if args.run:
        if args.peer_cpu is not None:
            os.sched_setaffinity(0, {args.peer_cpu})
        run(state)
    else:
        print('Readiness checks passed. No program attached or network settings changed.')


if __name__ == '__main__':
    def terminate(_signal, _frame):
        raise KeyboardInterrupt('Termination requested')
    signal.signal(signal.SIGTERM, terminate)
    try:
        main()
    except (Exception, KeyboardInterrupt) as caught:
        print('AF_XDP probe:', caught, file=sys.stderr)
        sys.exit(1)

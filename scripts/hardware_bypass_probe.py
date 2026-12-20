#!/usr/bin/env python3
"""Bounded Realtek VFIO echo probe; restore Linux networking on exit."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import resource
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent


def command(*args, check=True):
    result = subprocess.run(args, capture_output=True, text=True, timeout=20)
    if check and result.returncode:
        raise RuntimeError(f"{' '.join(args)}: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout.strip()


def device_driver(device):
    driver = device / "driver"
    return driver.resolve().name if driver.exists() else "unbound"


def check_reserved_regions(group):
    """Linux refuses VFIO DMA ownership for mandatory direct mappings."""
    regions = (group / 'reserved_regions').read_text().splitlines()
    mandatory = [line for line in regions if line.split()[-1:] == ['direct']]
    if mandatory:
        raise RuntimeError(
            "Firmware requires a non-relaxable 1:1 IOMMU mapping for this NIC: "
            + '; '.join(mandatory)
            + ". Linux blocks VFIO attachment. No driver or network settings were changed.")
    return regions


def restore_connection(state):
    # The PCI netdev and its generated NM profile can reappear asynchronously.
    # A single immediate `connection up uuid ...` can report 'unknown connection'.
    deadline = time.monotonic() + 30
    last_error = 'The original profile/device has not reappeared'
    while time.monotonic() < deadline:
        uuid = command('nmcli', '--wait', '2', '-g', 'connection.uuid', 'connection',
                       'show', 'uuid', state['connection_uuid'], check=False)
        if uuid == state['connection_uuid']:
            current = command('nmcli', '--wait', '2', '-g', 'GENERAL.CON-UUID,GENERAL.STATE',
                              'device', 'show', state['wired'], check=False).splitlines()
            if (len(current) == 2 and current[0] == state['connection_uuid'] and
                    current[1].split()[:1] == ['100']):
                return
            try:
                command('nmcli', '--wait', '5', 'connection', 'up', 'uuid',
                        state['connection_uuid'], 'ifname', state['wired'])
                return
            except RuntimeError as caught:
                last_error = str(caught)
        time.sleep(0.5)
    raise RuntimeError('Timed out restoring the original NetworkManager profile: ' + last_error)


def inspect(wired, peer):
    if wired == peer:
        raise RuntimeError("The wired NIC and Wi-Fi peer must be different interfaces")
    wired_path, peer_path = Path('/sys/class/net') / wired, Path('/sys/class/net') / peer
    device = (wired_path / "device").resolve(strict=True)
    if (device / 'vendor').read_text().strip() != '0x10ec' or (device / 'device').read_text().strip() != '0x8168':
        raise RuntimeError("This probe targets the RTL8168 Ethernet adapter only")
    if device_driver(device) != 'r8169':
        raise RuntimeError("Start with the NIC bound to its original Linux r8169 driver")
    if (wired_path / 'carrier').read_text().strip() != '1':
        raise RuntimeError("Ethernet cable has no carrier")
    group = (device / 'iommu_group').resolve(strict=True)
    if [entry.name for entry in (group / 'devices').iterdir()] != [device.name]:
        raise RuntimeError("The NIC must be alone in its IOMMU group")
    regions = check_reserved_regions(group)
    if not (peer_path / 'wireless').exists() or (peer_path / 'operstate').read_text().strip() != 'up':
        raise RuntimeError("Keep the nominated Wi-Fi peer connected")
    routes = json.loads(command('ip', '-j', '-4', 'route', 'show', 'default'))
    wifi_routes = [route for route in routes if route.get('dev') == peer and route.get('gateway')]
    if not wifi_routes:
        raise RuntimeError("Wi-Fi needs its own IPv4 default route before wired networking is detached")
    command('ping', '-4', '-I', peer, '-c', '2', '-W', '2', wifi_routes[0]['gateway'])
    uuid = command('nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', wired)
    if not uuid or uuid == '--':
        raise RuntimeError("An active NetworkManager wired connection is required for automatic restoration")
    binary = ROOT / 'build/pulsebook_dpdk_nic_probe'
    if not binary.is_file():
        raise RuntimeError("Build pulsebook_dpdk_nic_probe in build/ first")
    for tool in ('dpdk-devbind.py', 'modprobe', 'nmcli'):
        if not shutil.which(tool):
            raise RuntimeError(f"Missing tool: {tool}")
    libdir = Path(command('pkg-config', '--variable=libdir', 'libdpdk'))
    drivers = list(libdir.glob('dpdk/pmds-*/librte_net_r8169.so'))
    if not drivers:
        raise RuntimeError("Native DPDK net_r8169 PMD is missing")
    return {
        'device': str(device), 'pci': device.name, 'original_driver': 'r8169',
        'iommu_group': group.name, 'wired': wired, 'peer': peer, 'connection_uuid': uuid,
        'reserved_regions': regions,
        'wired_mac': (wired_path / 'address').read_text().strip(),
        'peer_mac': (peer_path / 'address').read_text().strip(),
        'binary': str(binary), 'pmd': str(drivers[0]),
    }


def probe_frames(peer_socket, state, process):
    own = bytes.fromhex(state['peer_mac'].replace(':', ''))
    nic = bytes.fromhex(state['wired_mac'].replace(':', ''))
    payload = b'PBNICv1:' + state['token'].encode('ascii')
    seen = set()
    for sequence in range(100):
        if process.poll() is not None:
            raise RuntimeError("DPDK exited before the peer finished; inspect dpdk.log")
        frame = nic + own + b'\x88\xb6' + payload + struct.pack('!I', sequence) + b'\0\0'
        peer_socket.send(frame)
        until = time.monotonic() + 0.05
        while time.monotonic() < until:
            peer_socket.settimeout(max(0.001, until - time.monotonic()))
            try:
                reply = peer_socket.recv(2048)
            except socket.timeout:
                break
            if (len(reply) == 60 and reply[:6] == own and reply[6:12] == nic and
                    reply[12:14] == b'\x88\xb6' and reply[14:54] == payload):
                received_sequence = struct.unpack('!I', reply[54:58])[0]
                if received_sequence < 100:
                    seen.add(received_sequence)
    return len(seen)


def run(state):
    if os.geteuid() != 0:
        raise RuntimeError("Run --run from your terminal with sudo; do not send a password in chat")
    output = ROOT / 'results/local' / (datetime.now().strftime('hardware_%Y%m%d_%H%M%S_') + str(os.getpid()))
    output.mkdir(parents=True, exist_ok=False)
    state['token'] = secrets.token_hex(16)
    state['timestamp'] = datetime.now().astimezone().isoformat()
    state['status'] = 'INCOMPLETE'
    process = None
    restore_needed = False
    error = None
    log = None
    device = Path(state['device'])
    try:
        resource.setrlimit(resource.RLIMIT_MEMLOCK, (resource.RLIM_INFINITY, resource.RLIM_INFINITY))
        with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x88B6)) as peer_socket:
            peer_socket.bind((state['peer'], 0x88B6))
            command('modprobe', 'vfio-pci')
            restore_needed = True
            command('nmcli', 'device', 'disconnect', state['wired'])
            command('ip', 'link', 'set', 'dev', state['wired'], 'down')
            command('dpdk-devbind.py', '--bind=vfio-pci', state['pci'])
            if device_driver(device) != 'vfio-pci':
                raise RuntimeError("NIC did not bind to vfio-pci")
            state['bound_driver_during_probe'] = device_driver(device)
            cpu = min(os.sched_getaffinity(0))
            args = [state['binary'], '-l', str(cpu), '-a', state['pci'], '-d', state['pmd'],
                    '--no-huge', '--in-memory', '--iova-mode=va', '-m', '64', '--no-telemetry',
                    '--file-prefix=pb_hw_' + str(os.getpid()), '--', '--token', state['token'],
                    '--peer', state['peer_mac']]
            state['command'] = args
            print('NIC bound to vfio-pci. Starting the native Realtek PMD...', flush=True)
            log = (output / 'dpdk.log').open('w')
            process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 20
            while 'READY\n' not in (output / 'dpdk.log').read_text():
                if process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("Native PMD did not become ready; inspect dpdk.log")
                time.sleep(0.1)
            print('Sending 100 nonce-tagged frames: Wi-Fi -> router -> wired NIC -> DPDK -> Wi-Fi.', flush=True)
            state['peer_frames_sent'] = 100
            state['peer_echoes_validated'] = probe_frames(peer_socket, state, process)
            process.send_signal(signal.SIGINT)
            state['dpdk_exit_code'] = process.wait(timeout=15)
            if state['dpdk_exit_code'] != 0 or state['peer_echoes_validated'] == 0:
                raise RuntimeError("No complete hardware echo proof; driver logs and router bridging need inspection")
            state['status'] = 'HARDWARE_RX_TX_VERIFIED'
    except (Exception, KeyboardInterrupt) as caught:
        error = str(caught) or type(caught).__name__
        state['error'] = error
        try:
            kernel = command('journalctl', '-k', '-b', '--no-pager',
                             '--grep=' + state['pci'], '-n', '30', check=False)
            (output / 'kernel.log').write_text(kernel + '\n')
        except Exception as diagnostic_error:
            state['diagnostic_error'] = str(diagnostic_error)
    finally:
        # Complete restoration even if Ctrl-C or SIGTERM is sent again.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if log is not None:
            log.close()
        if restore_needed:
            print('Restoring Linux r8169 and the original wired connection...', flush=True)
            try:
                if device_driver(device) != state['original_driver']:
                    command('dpdk-devbind.py', '--bind=' + state['original_driver'], state['pci'])
                if device_driver(device) != state['original_driver']:
                    raise RuntimeError('Original driver was not restored')
                state['driver_restored'] = True
                restore_connection(state)
                state['network_restored'] = True
                state['restored'] = True
            except Exception as caught:
                state['restore_error'] = str(caught)
                state['status'] = 'RESTORATION_FAILED'
                error = (error + '; additionally, restoration failed: ' + str(caught)) if error else str(caught)
        (output / 'summary.json').write_text(json.dumps(state, indent=2) + '\n')
        uid, gid = int(os.environ.get('SUDO_UID', 0)), int(os.environ.get('SUDO_GID', 0))
        for path in [*output.iterdir(), output]:
            os.chown(path, uid, gid)
        print('Results:', output)
        print('Status:', state['status'])
        print('This is a hardware I/O check, not Pulse Order trading-path or physical wire latency.')
    if error:
        raise RuntimeError(error)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wired', default='enp2s0')
    parser.add_argument('--peer', default='wlp3s0')
    parser.add_argument('--run', action='store_true', help='Temporarily bind the NIC, test and restore (requires sudo)')
    args = parser.parse_args()
    state = inspect(args.wired, args.peer)
    print(json.dumps(state, indent=2), flush=True)
    if args.run:
        run(state)
    else:
        print('Readiness checks passed. No network or driver settings changed.')


if __name__ == '__main__':
    def terminate(_signal, _frame):
        raise KeyboardInterrupt('Termination requested')
    signal.signal(signal.SIGTERM, terminate)
    try:
        main()
    except (Exception, KeyboardInterrupt) as caught:
        print('Hardware probe:', caught, file=sys.stderr)
        sys.exit(1)

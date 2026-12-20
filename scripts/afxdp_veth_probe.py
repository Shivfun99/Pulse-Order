#!/usr/bin/env python3
"""Actual AF_XDP engine over an owned temporary veth pair; no physical NIC traffic."""
import argparse
from contextlib import AbstractContextManager
import json
import os
from pathlib import Path
import signal
import sys

import afxdp_probe as probe


class TemporaryVeth(AbstractContextManager):
    def __init__(self, suffix):
        self.nic, self.peer = f'pb_ax{suffix}a', f'pb_ax{suffix}b'
        self.created, self.ifindex, self.cleaned = False, None, False

    def __enter__(self):
        existing = json.loads(probe.command('ip', '-j', 'link', 'show'))
        if any(link['ifname'] in (self.nic, self.peer) for link in existing):
            raise RuntimeError('Temporary interface name already exists; refusing replacement')
        try:
            probe.command('ip', 'link', 'add', self.nic, 'type', 'veth', 'peer', 'name', self.peer)
            self.created = True
            self.ifindex = probe.link_info(self.nic)['ifindex']
            probe.command('ip', 'link', 'set', self.nic, 'up')
            probe.command('ip', 'link', 'set', self.peer, 'up')
            return self
        except BaseException:
            self.cleanup()
            raise

    def cleanup(self):
        if not self.created:
            return
        handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            for sig in handlers:
                signal.signal(sig, signal.SIG_IGN)
            links = json.loads(probe.command('ip', '-j', 'link', 'show'))
            present = next((link for link in links if link['ifname'] == self.nic), None)
            if present:
                if self.ifindex is None:
                    raise RuntimeError('Owned interface index was not recorded; refusing an unverified deletion')
                if present['ifindex'] != self.ifindex:
                    raise RuntimeError('Refusing to delete a replaced interface with a different index')
                probe.command('ip', 'link', 'delete', self.nic)  # Kernel removes the peer too.
            self.cleaned = True
            self.created = False
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)

    def __exit__(self, *_args):
        self.cleanup()
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true', required=True)
    parser.add_argument('--nasdaq', required=True)
    parser.add_argument('--symbol', default='AAPL')
    parser.add_argument('--build-dir', type=Path, default=probe.ROOT / 'build-bench')
    parser.add_argument('--cpu', type=int, default=0)
    parser.add_argument('--peer-cpu', type=int, default=1)
    parser.add_argument('--host-wired', default='enp2s0')
    parser.add_argument('--host-wifi', default='wlp3s0')
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise RuntimeError('Temporary veth/AF_XDP setup requires sudo in your terminal')
    allowed = os.sched_getaffinity(0)
    if args.cpu not in allowed or args.peer_cpu not in allowed or args.cpu == args.peer_cpu:
        parser.error('Choose distinct allowed engine/peer CPUs')
    # All data/host readiness checks finish before creating any interface.
    host = probe.inspect(args.host_wired, args.host_wifi, args.build_dir)
    metadata, messages = probe.prepare_nasdaq(args.nasdaq, args.symbol, True, args.build_dir)
    state = {}
    pair = TemporaryVeth(format(os.getpid(), 'x'))
    try:
        with pair:
            link = probe.link_info(pair.nic)
            state = dict(host, host_state=host, virtual_pair=True, path_kind='local_veth', driver='veth',
                         wired=pair.nic, peer=pair.peer, ifindex=link['ifindex'],
                         wired_mac=(Path('/sys/class/net') / pair.nic / 'address').read_text().strip(),
                         peer_mac=(Path('/sys/class/net') / pair.peer / 'address').read_text().strip(),
                         nasdaq=metadata, _nasdaq_messages=messages, latency_enabled=True,
                         engine_enabled=True, engine_cpu=args.cpu)
            os.sched_setaffinity(0, {args.peer_cpu})
            probe.run(state)
    finally:
        folder = state.get('result_directory')
        if folder:
            summary = Path(folder) / 'summary.json'
            if summary.is_file():
                saved = json.loads(summary.read_text())
                saved['virtual_pair_removed'] = pair.cleaned
                if not pair.cleaned:
                    saved['status'] = 'POSTCHECK_FAILED'
                summary.write_text(json.dumps(saved, indent=2) + '\n')
    print('Temporary veth pair removed:', pair.cleaned)


if __name__ == '__main__':
    def stop(_signum, _frame):
        raise KeyboardInterrupt('Termination requested')
    signal.signal(signal.SIGTERM, stop)
    try:
        main()
    except (Exception, KeyboardInterrupt) as error:
        print('AF_XDP veth:', error, file=sys.stderr)
        raise SystemExit(1)

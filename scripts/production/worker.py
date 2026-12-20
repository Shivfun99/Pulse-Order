"""Isolated fault worker, never used to route orders."""
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import time
from .runtime import Engine


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--directory',type=Path,required=True)
    parser.add_argument('--boundary',choices=('hold','before_intent','uncommitted_intent','after_intent','after_partial_fill','during_cancel','during_replace','during_snapshot'),required=True)
    args=parser.parse_args();engine=Engine(args.directory)
    engine.command(dict(op='market',symbol='AAPL',state='LIVE',mark=100,now=1000))
    engine.command(dict(op='session',state='LIVE',now=1000))
    engine.command(dict(op='reconcile',orders={},positions={},now=1000))
    engine.command(dict(op='rearm',authorization='local-operator',now=1000))
    def crash():os.kill(os.getpid(),signal.SIGKILL)
    if args.boundary=='before_intent':crash()
    if args.boundary=='uncommitted_intent':
        append=engine.journal.append
        def interrupted(*items):append(*items);crash()
        engine.journal.append=interrupted
    engine.command(dict(op='submit',id=1,symbol='AAPL',side='B',quantity=10,price=100,now=1001))
    if args.boundary=='after_intent':crash()
    if args.boundary=='hold':
        print('READY',flush=True);sys.stdin.buffer.read(1);engine.close();return
    engine.command(dict(op='fill',id=1,quantity=4,price=100,execution_id='match-1',now=1002))
    if args.boundary=='after_partial_fill':crash()
    if args.boundary=='during_cancel':engine.command(dict(op='cancel',id=1,now=1003));crash()
    if args.boundary=='during_replace':engine.command(dict(op='replace',id=1,quantity=8,price=101,now=1003));crash()
    if args.boundary=='during_snapshot':
        # Crash before the atomic publication: a valid old snapshot remains.
        engine.journal.snapshot(args.directory/'snapshot.bin')
        original=os.replace
        def interrupted(*_):crash()
        os.replace=interrupted;engine.journal.snapshot(args.directory/'snapshot.bin');os.replace=original
    engine.close()


if __name__=='__main__':main()

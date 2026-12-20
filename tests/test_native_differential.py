#!/usr/bin/env python3
"""Compare native OMS/risk/accounting transitions with the existing SQLite Engine.

One native process executes the complete binary command file. Python builds the
independent expected trace outside the native execution path and its timing.
"""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import random
import struct
import subprocess
import sys
import tempfile
import zlib

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from production.runtime import Engine,Limits,SafetyError

def record(sequence,kind,payload):
    out=bytearray(96);out[:8]=b'PULSWAL1'
    struct.pack_into('!IIQII',out,8,1,96,sequence,kind,56)
    out[32:88]=payload;struct.pack_into('!I',out,88,zlib.crc32(out[:88]))
    return out

def run(binary,output,count=600):
    output=Path(output);output.mkdir(mode=0o700,parents=True,exist_ok=False)
    engine=Engine(output/'reference',replace(Limits(),submissions_per_second=10000))
    commands=[];expected=[];randomizer=random.Random(189143);execution=0
    report_kinds={'ack':1,'fill':2,'cancel_ack':3,'reject':4,'replace_ack':5,
                  'replace_reject':6,'cancel_reject':7,'cancel_reduce':8,'expire':9}
    def command(kind,op=None,ident=0,quantity=0,price=0,side='B',report=None,match=0,**extra):
        payload=bytearray(56)
        struct.pack_into('!QqIHHB',payload,0,ident,price,quantity,1,0,side=='B')
        struct.pack_into('!Q',payload,32,1000)
        payload[40]=report_kinds.get(report,0);struct.pack_into('!Q',payload,48,match)
        event=dict(op=op or report,now=1000,**extra)
        if kind in (3,4,5,6):event['id']=ident
        if kind in (3,5) or report in ('fill','cancel_reduce'):event.update(quantity=quantity,price=price)
        if kind==3:event.update(symbol='AAPL',side=side,strategy=0)
        if report=='fill':event.update(execution_id=str(match))
        ok=True
        try:engine.command(event)
        except SafetyError:ok=False
        account=engine.state['accounts'].get('0:AAPL',dict(position=0,cash=0,cost=0,realized=0))
        order=engine.state['orders'].get(str(ident))
        expected.append(dict(ok=ok,account=tuple(account[k] for k in ('position','cash','cost','realized')),
                             order=dict(order) if order else None,executions=engine.state['counters'].get('executions',0)))
        commands.append(record(len(commands)+1,kind,payload))
    try:
        command(1,'market',price=100,symbol='AAPL',state='LIVE',mark=100)
        engine.command(dict(op='session',state='LIVE',now=1000))
        engine.command(dict(op='reconcile',orders={},positions={},now=1000))
        command(2,'rearm',authorization='local-operator')
        first_fill=None
        for ident in range(1,count+1):
            side=randomizer.choice('BS');qty=randomizer.randint(1,30);price=102 if side=='B' else 98
            command(3,'submit',ident,qty,price,side)
            early=randomizer.randrange(2)==0
            if not early:command(4,ident=ident,report='ack')
            q=randomizer.randint(1,qty);execution+=1
            fill_price=randomizer.randint(99,102) if side=='B' else randomizer.randint(98,101)
            command(4,ident=ident,quantity=q,price=fill_price,report='fill',match=execution)
            if first_fill is None:first_fill=(ident,q,fill_price,execution)
            if early:command(4,ident=ident,report='ack')
            if randomizer.randrange(4)==0:
                command(4,ident=ident,quantity=q,price=fill_price,report='fill',match=execution)
            leaves=qty-q
            if leaves and randomizer.randrange(3)==0:
                replacement=randomizer.randint(1,30)
                command(5,'replace',ident,replacement,price,side)
                if randomizer.randrange(2):
                    command(4,ident=ident,report='replace_ack');leaves=replacement
                else:command(4,ident=ident,report='replace_reject')
            if leaves:
                if randomizer.randrange(4)==0:
                    command(6,'cancel',ident)
                    if leaves>1:
                        execution+=1;command(4,ident=ident,quantity=1,price=fill_price,report='fill',match=execution)
                    command(4,ident=ident,report='cancel_ack')
                else:
                    execution+=1;command(4,ident=ident,quantity=leaves,price=fill_price,report='fill',match=execution)
        # Deduplication must survive terminal recycling in BOTH implementations.
        ident,q,price,match=first_fill
        command(4,ident=ident,quantity=q,price=price,report='fill',match=match)
        path=output/'commands.bin';path.write_bytes(b''.join(commands))
        (output/'expected.json').write_text(json.dumps(expected)+'\n')
        proc=subprocess.run([str(binary),'--pipeline','--mode','memory','--output',str(output/'native'),
                             '--commands',str(path)],capture_output=True,text=True)
        (output/'native.log').write_text(proc.stdout+proc.stderr)
        if proc.returncode:raise AssertionError('native command execution failed')
        data=(output/'native/commands.bin').read_bytes()
        if len(data)!=96*len(expected):raise AssertionError('native result count')
        for i,want in enumerate(expected):
            raw=data[i*96:(i+1)*96];status=struct.unpack_from('!I',raw,24)[0]
            if struct.unpack_from('!I',raw,88)[0]!=zlib.crc32(raw[:88]):raise AssertionError('result CRC')
            actual=struct.unpack_from('!qqqqIIIqI',raw,32)
            if (status==1)!=want['ok'] or actual[:4]!=want['account'] or actual[-1]!=want['executions']:
                raise AssertionError(f'transition {i+1}: {actual}, expected {want}')
            order=want['order']
            if order and actual[4:7]!=(order['leaves'],order['filled'],order.get('reserved_quantity',0)):
                raise AssertionError(f'OMS transition {i+1}: {actual}, expected {order}')
        result=dict(status='PASS',orders=count,transitions=len(expected),seed=189143,
                    reference='existing Python Engine with SQLite FULL; every intermediate account/OMS state compared',
                    scope='partial fills, fill-before-ACK, late ACK, replace ACK/reject, cancel races, persistent duplicates')
        (output/'differential.json').write_text(json.dumps(result,indent=2)+'\n');return result
    finally:engine.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('binary',type=Path)
    parser.add_argument('--output',type=Path);parser.add_argument('--count',type=int,default=600)
    args=parser.parse_args()
    if not 1<=args.count<=3000:parser.error('count 1..3000')
    if args.output:print(json.dumps(run(args.binary.resolve(),args.output,args.count)))
    else:
        with tempfile.TemporaryDirectory(prefix='pulse-differential-') as temp:
            print(json.dumps(run(args.binary.resolve(),Path(temp)/'run',args.count)))

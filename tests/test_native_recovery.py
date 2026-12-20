#!/usr/bin/env python3
"""Real SIGKILL boundaries and prefix-model recovery for the native pipeline.

Local process crashes only. No claim of storage power-loss or multi-host HA.
"""
import argparse
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import tempfile
import time
import zlib

def run(binary,output):
    output=Path(output);output.mkdir(mode=0o700,parents=True,exist_ok=False)
    results=[]
    def command(destination,*args):
        destination.mkdir(mode=0o700,parents=True,exist_ok=False)
        result=subprocess.run([str(binary),'--pipeline','--output',str(destination),*map(str,args)],capture_output=True,text=True,timeout=60)
        (destination/'process.log').write_text(result.stdout+result.stderr)
        return result
    def recover(name,state,mode='strict',reconcile=False):
        args=['--mode',mode,'--state-dir',state,'--recover']
        if reconcile:args+=['--reconcile']
        result=command(output/name,*args)
        if result.returncode:raise AssertionError(f'{name}: {result.stderr}')
        data=json.loads((output/name/'recovery.json').read_text())
        if data['armed']:raise AssertionError('recovered admission armed automatically')
        return data
    def prefix_account(state):
        data=(state/'execution.wal').read_bytes()
        if len(data)%96:raise AssertionError('unexpected torn local-process prefix')
        orders={};position=cash=executions=0
        for offset in range(0,len(data),96):
            record=data[offset:offset+96]
            if struct.unpack_from('!I',record,88)[0]!=zlib.crc32(record[:88]):raise AssertionError('WAL CRC')
            kind=struct.unpack_from('!I',record,24)[0];p=record[32:88]
            if kind==1006:orders[struct.unpack_from('!Q',p)[0]]=bool(p[24])
            if kind==1008 and p[32]==2:
                ident=struct.unpack_from('!Q',p)[0];qty=struct.unpack_from('!I',p,16)[0];price=struct.unpack_from('!q',p,24)[0]
                signed=qty if orders[ident] else -qty;position+=signed;cash-=signed*price;executions+=1
        return position,cash,executions
    boundaries=('before_intent','after_intent','after_route','before_execution',
                'after_execution','before_sync','before_snapshot_publish','after_snapshot_publish')
    for mode in ('strict','group','async'):
        for boundary in boundaries:
            name=mode+'_'+boundary;destination=output/name
            proc=command(destination,'--mode',mode,'--count',1,'--snapshot','--fault',boundary)
            if proc.returncode!=-signal.SIGKILL:raise AssertionError(f'{name} did not SIGKILL: {proc.returncode}: {proc.stderr}')
            state=destination/'state'
            gated=recover(name+'_gated',state,mode)
            expected=prefix_account(state)
            account=gated['accounts'][0]
            if (account['position'],account['cash'],gated['executions'])!=expected:raise AssertionError('prefix accounting mismatch')
            final=recover(name+'_reconciled',state,mode,True)
            independent=prefix_account(state)
            account=final['accounts'][0]
            if (account['position'],account['cash'],final['executions'])!=independent:raise AssertionError('reconciliation accounting mismatch')
            # Reopening once more must never double-account a recovered fill.
            again=recover(name+'_again',state,mode,True)
            if again['accounts']!=final['accounts'] or again['executions']!=final['executions']:
                raise AssertionError('recovered fill applied twice')
            if boundary=='after_snapshot_publish':
                restored=output/(name+'_restored')
                proc=command(restored,'--mode',mode,'--recover','--restore',state/'execution.snapshot')
                if proc.returncode:raise AssertionError('native coordinated snapshot restore failed: '+proc.stderr)
                snapshot=json.loads((restored/'recovery.json').read_text())
                if (snapshot['accounts']!=final['accounts'] or snapshot['executions']!=final['executions'] or
                    snapshot['book_active_orders']!=11 or snapshot['next_feed_sequence']!=15 or snapshot['armed']):
                    raise AssertionError('native book/feed/financial snapshot association mismatch')
            results.append(dict(scenario=name,status='PASS',signal='SIGKILL',
                                gated_executions=gated['executions'],reconciled_executions=final['executions'],
                                final_accounts=final['accounts'],unresolved=final['orders']))
    # Shared-storage fencing during a running leader, then actual crash takeover.
    leader=output/'leader';leader.mkdir(mode=0o700)
    with (leader/'process.log').open('w') as log:
        process=subprocess.Popen([str(binary),'--pipeline','--mode','strict','--output',str(leader),'--count','100','--rate','4'],stdout=log,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+20
            while not (leader/'progress.json').exists():
                if process.poll() is not None:raise AssertionError('leader failed before fence check')
                if time.monotonic()>deadline:raise AssertionError('leader readiness timeout')
                time.sleep(.02)
            competing=command(output/'competing','--mode','strict','--state-dir',leader/'state','--recover')
            if competing.returncode==0:raise AssertionError('second active native writer acquired fence')
            process.kill();process.wait(timeout=10)
        finally:
            if process.poll() is None:process.kill();process.wait(timeout=10)
    promoted=recover('promoted',leader/'state',reconcile=True)
    if promoted['epoch']<=1:raise AssertionError('takeover epoch not advanced')
    results.append(dict(scenario='shared_storage_process_takeover',status='PASS',epoch=promoted['epoch'],armed=promoted['armed']))
    # Corruption and quota are exercised against the integrated path, not a
    # standalone WAL. Existing tests also cover failed writes/syncs and torn tails.
    corrupt=output/'corrupt';corrupt.mkdir(mode=0o700)
    wal=bytearray((leader/'state/execution.wal').read_bytes());wal[48]^=1
    (corrupt/'execution.wal').write_bytes(wal);os.chmod(corrupt/'execution.wal',0o600)
    bad=command(output/'corrupt_recovery','--mode','strict','--state-dir',corrupt,'--recover')
    if bad.returncode==0:raise AssertionError('integrated corruption accepted')
    results.append(dict(scenario='integrated_crc_corruption',status='PASS',exit_code=bad.returncode))
    quota=command(output/'quota','--mode','strict','--count',100,'--max-records',40)
    if quota.returncode==0:raise AssertionError('integrated quota did not halt')
    results.append(dict(scenario='integrated_quota',status='PASS',exit_code=quota.returncode))
    result=dict(status='PASS',scope='native local deterministic venue, WAL replay, SIGKILL and shared-storage process fence; not power loss or multihost quorum',scenarios=results)
    (output/'recovery_results.json').write_text(json.dumps(result,indent=2)+'\n');return result

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('binary',type=Path);parser.add_argument('--output',type=Path);args=parser.parse_args()
    if args.output:print(json.dumps(run(args.binary.resolve(),args.output)))
    else:
        with tempfile.TemporaryDirectory(prefix='pulse-native-crash-') as temp:print(json.dumps(run(args.binary.resolve(),Path(temp)/'run')))

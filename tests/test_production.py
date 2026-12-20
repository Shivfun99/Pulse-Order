"""Production controls: differential accounting, real process faults and conformance."""
import concurrent.futures
from dataclasses import replace
from fractions import Fraction
import json
import os
from pathlib import Path
import random
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from production.protocols import (ProtocolError,SoupStream,SoupClient,mold_encode,mold_decode,mold_request,
                                  soup_encode,ouch_enter,ouch_decode,ascii_field)
from production.feed import FeedRecovery
from production.runtime import Engine,Journal,Limits,SafetyError,canonical,checked
from production.local_exchange import Native,LocalExchange,apply_ouch_report
ROOT=Path(__file__).resolve().parents[1]
NATIVE=Path(os.environ.get('PULSE_PRODUCTION_NATIVE',str(ROOT/'build-production/pulsebook_production_native')))


def arm(engine,now=1000):
    engine.command(dict(op='market',symbol='AAPL',state='LIVE',mark=100,now=now))
    engine.command(dict(op='session',state='LIVE',now=now))
    engine.command(dict(op='reconcile',orders={},positions={},now=now))
    engine.command(dict(op='rearm',authorization='local-operator',now=now))


def submit(engine,ident=1,side='B',qty=10,price=100,now=1000,strategy=0):
    return engine.command(dict(op='submit',id=ident,symbol='AAPL',side=side,price=price,quantity=qty,strategy=strategy,now=now))


class TransportBoundaryTests(unittest.TestCase):
    def test_chunked_native_response_and_fragmentation(self):
        with tempfile.TemporaryDirectory() as temp:
            script=Path(temp)/'peer'
            script.write_text('#!'+sys.executable+'\nimport sys,time\nfor line in sys.stdin:\n sys.stdout.write(\'{"value":\');sys.stdout.flush();time.sleep(.001);sys.stdout.write(\'42}\\n\');sys.stdout.flush()\n')
            script.chmod(0o700)
            native=Native(script)
            try:
                for _ in range(10):self.assertEqual(native.request('V'),{'value':42})
            finally:native.close()

    def test_native_bound_malformed_extra_and_deadline_fail_closed(self):
        replies=["sys.stdout.write('x'*65536);sys.stdout.flush()",
                 "sys.stdout.write('[]\\n');sys.stdout.flush()",
                 "sys.stdout.write('{}\\n{}\\n');sys.stdout.flush()",
                 "sys.stdout.write('invalid\\n');sys.stdout.flush()",
                 "time.sleep(.1)"]
        for reply in replies:
            with self.subTest(reply=reply),tempfile.TemporaryDirectory() as temp:
                script=Path(temp)/'peer'
                script.write_text('#!'+sys.executable+'\nimport sys,time\nsys.stdin.readline()\n'+reply+'\n')
                script.chmod(0o700);native=Native(script,timeout=.03)
                try:
                    with self.assertRaises((SafetyError,ValueError)):native.request('V')
                    with self.assertRaisesRegex(SafetyError,'halted'):native.request('V')
                finally:native.close()


class MarketBatchTests(unittest.TestCase):
    def test_atomic_market_batch_matches_separate_updates_and_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            engine=Engine(Path(temp)/'state')
            try:
                arm(engine)
                before=engine.journal.last_id
                engine.command(dict(op='market_batch',session='LIVE',now=2000,markets=[dict(symbol='AAPL',state='LIVE',mark=101),dict(symbol='MSFT',state='LIVE',mark=200)]))
                self.assertEqual(engine.journal.last_id,before+1)
                self.assertEqual(engine.state['marks'],{'AAPL':101,'MSFT':200})
                original=canonical(engine.state)
                # The first update is valid; a later invalid one rolls back all.
                with self.assertRaises(SafetyError):engine.command(dict(op='market_batch',session='HALTED',now=3000,markets=[dict(symbol='AAPL',state='LIVE',mark=110),dict(symbol='MSFT',state='LIVE',mark=-1)]))
                self.assertEqual(canonical(engine.state),original)
                self.assertEqual(engine.journal.last_id,before+1)
                engine.command(dict(op='kill',reason='reference replay'))
                replayed=engine.journal.replay(Path(temp)/'replay')
                try:self.assertEqual(canonical(replayed.state),canonical(engine.state))
                finally:replayed.close()
            finally:engine.close()


class ProtocolTests(unittest.TestCase):
    def test_spec_golden_mold(self):
        raw=bytes.fromhex('4c4f43414c30303030310000000000000001000200014100024243')
        packet=mold_decode(raw)
        self.assertEqual(packet.messages,(b'A',b'BC'));self.assertEqual(packet.sequence,1)
        self.assertEqual(mold_encode(b'LOCAL00001',1,(b'A',b'BC')),raw)
        self.assertEqual(mold_request(b'LOCAL00001',2,1).hex(),'4c4f43414c303030303100000000000000020001')
        for damaged in (raw[:-1],raw+b'x',bytes(19),mold_encode(b'LOCAL00001',1)+b'x'):
            with self.assertRaises(ProtocolError):mold_decode(damaged)

    def test_soup_fragmentation_concatenation_and_bounds(self):
        raw=soup_encode(ord('H'))+soup_encode(ord('S'),b'a\x00\nb')
        decoder=SoupStream();packets=[]
        for byte in raw:packets+=decoder.feed(bytes([byte]))
        self.assertEqual(packets,[(ord('H'),b''),(ord('S'),b'a\x00\nb')]);decoder.eof()
        self.assertEqual(SoupStream().feed(raw),packets)
        for malformed in (b'\x00\x00',b'\x00\x02Hx',b'\x00\x01?'):
            with self.assertRaises(ProtocolError):SoupStream().feed(malformed)
        decoder.feed(b'\x00')
        with self.assertRaises(ProtocolError):decoder.eof()

    def test_soup_session_heartbeat_reconnect(self):
        client=SoupClient();request=client.login('local','simulation',0)
        self.assertEqual(len(request),49)
        client.receive(ord('A'),b'LOCAL00001'+ascii_field(1,20,True),10)
        self.assertEqual(client.receive(ord('S'),b'hello',20),(1,b'hello'))
        self.assertEqual(client.tick(1_000_000_001),b'\x00\x01R')
        self.assertIsNone(client.tick(20_000_000_000));self.assertEqual(client.state,'RECOVERING')
        client.login('local','simulation',20_000_000_001)
        with self.assertRaises(ProtocolError):client.receive(ord('A'),b'LOCAL00001'+ascii_field(1,20,True),20_000_000_002)
        client.receive(ord('A'),b'LOCAL00001'+ascii_field(2,20,True),20_000_000_003)
        client.receive(ord('Z'),b'',20_000_000_004)
        with self.assertRaises(ProtocolError):client.receive(ord('S'),b'late',20_000_000_005)

    def test_ouch_golden_fields_and_version(self):
        raw=ouch_enter('1',b'B',10,'AAPL',100)
        self.assertEqual(len(raw),48);self.assertEqual(raw[:16],b'O1             B')
        self.assertEqual(raw[16:20],b'\x00\x00\x00\x0a');self.assertEqual(raw[28:32],b'\x00\x00\x00\x64')
        self.assertEqual(ouch_decode(raw)['quantity'],10)
        for bad in (raw[:-1],raw+b'xx',bytes([255])+raw[1:]):
            with self.assertRaises(ProtocolError):ouch_decode(bad)
        with self.assertRaises(ProtocolError):ouch_decode(raw,version='5.0')


class FeedTests(unittest.TestCase):
    def test_ab_loss_reorder_and_native_callback_order(self):
        feed=FeedRecovery(b'LOCAL00001');seen=[]
        apply=lambda seq,message:seen.append((seq,message))
        feed.receive('A',mold_encode(feed.session,2,(b'b',)),100,apply)
        self.assertEqual(feed.state,'RECOVERING');self.assertIsNotNone(feed.request())
        feed.receive('B',mold_encode(feed.session,1,(b'a',b'b')),150,apply)
        self.assertEqual(seen,[(1,b'a'),(2,b'b')]);self.assertEqual(feed.state,'LIVE');self.assertEqual(feed.recovery_ns,[50])
        feed.receive('A',mold_encode(feed.session,1,(b'a',b'b')),160,apply)
        self.assertEqual(len(seen),2);self.assertGreater(feed.duplicates,0)
        with self.assertRaises(ProtocolError):feed.receive('B',mold_encode(feed.session,2,(b'changed',)),170,apply)
        self.assertEqual(feed.state,'HALTED')

    def test_full_reorder_window_accepts_the_gap_repair(self):
        feed=FeedRecovery(b'LOCAL00001',capacity=2);seen=[]
        feed.receive('A',mold_encode(feed.session,2,(b'b',b'c')),1,lambda n,m:seen.append((n,m)))
        self.assertEqual(len(feed.pending),2)
        feed.receive('B',mold_encode(feed.session,1,(b'a',)),2,lambda n,m:seen.append((n,m)))
        self.assertEqual(seen,[(1,b'a'),(2,b'b'),(3,b'c')]);self.assertEqual(feed.state,'LIVE')

    def test_bounded_reorder_stale_reset_and_end(self):
        feed=FeedRecovery(b'LOCAL00001',capacity=2,stale_ns=10)
        with self.assertRaises(ProtocolError):feed.receive('A',mold_encode(feed.session,3,(b'a',b'b',b'c')),0,lambda *_:None)
        self.assertEqual(feed.state,'HALTED')
        feed=FeedRecovery(b'LOCAL00001',stale_ns=10)
        feed.receive('A',mold_encode(feed.session,1),0,lambda *_:None)
        self.assertEqual(feed.tick(20),'STALE')
        feed.install_snapshot(2,lambda:None);self.assertEqual(feed.state,'SYNCHRONIZING')
        feed.receive('B',mold_encode(feed.session,2,end=True),30,lambda *_:None)
        self.assertEqual(feed.state,'HALTED')
        with self.assertRaises(ProtocolError):feed.receive('A',mold_encode(b'OTHER00001',1),31,lambda *_:None)

    def test_seeded_fault_arbitration(self):
        rng=random.Random(192019);feed=FeedRecovery(b'LOCAL00001',capacity=128);seen=[]
        packets=[(i,bytes([i%251])) for i in range(1,2001)];arrival=0
        for start in range(0,len(packets),32):
            batch=packets[start:start+32];rng.shuffle(batch)
            for seq,message in batch:
                wire=mold_encode(feed.session,seq,(message,))
                arrival+=1
                feed.receive(rng.choice(('A','B')),wire,arrival,lambda n,m:seen.append((n,m)))
        # Arrival clocks must increase independently of exchange sequence.
        self.assertEqual(seen,packets)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.engine=Engine(Path(self.temp.name)/'state');arm(self.engine)
    def tearDown(self):self.engine.close();self.temp.cleanup()

    def test_fill_before_ack_cancel_race_duplicate(self):
        submit(self.engine);self.engine.command(dict(op='fill',id=1,quantity=4,price=99,execution_id='m1',now=1001))
        self.engine.command(dict(op='ack',id=1,now=1002))
        self.assertEqual(self.engine.state['orders']['1']['state'],'PARTIALLY_FILLED')
        self.engine.command(dict(op='cancel',id=1,now=1003))
        self.engine.command(dict(op='fill',id=1,quantity=3,price=100,execution_id='m2',now=1004))
        self.engine.command(dict(op='cancel_ack',id=1,now=1005))
        self.assertEqual(self.engine.state['accounts']['0:AAPL']['position'],7)
        self.assertEqual(self.engine.state['orders']['1']['filled_value'],696)
        self.assertEqual(self.engine.command(dict(op='fill',id=1,quantity=3,price=100,execution_id='m2',now=1006)),'DUPLICATE')
        self.assertEqual(self.engine.state['accounts']['0:AAPL']['position'],7)
        with self.assertRaises(SafetyError):self.engine.command(dict(op='fill',id=1,quantity=2,price=100,execution_id='m2',now=1007))
        self.assertFalse(self.engine.ready(1007))

    def test_replacement_reserves_worst_case_and_fill_race(self):
        submit(self.engine,qty=10);self.engine.command(dict(op='ack',id=1,now=1001))
        self.engine.command(dict(op='replace',id=1,quantity=20,price=102,now=1002))
        self.engine.command(dict(op='fill',id=1,quantity=4,price=100,execution_id='m',now=1003))
        self.engine.command(dict(op='replace_ack',id=1,now=1004))
        o=self.engine.state['orders']['1'];self.assertEqual((o['filled'],o['leaves'],o['price']),(4,16,102))
        self.engine.command(dict(op='cancel',id=1,now=1005))
        with self.assertRaises(SafetyError):self.engine.command(dict(op='replace',id=1,quantity=5,price=100,now=1006))
        self.engine.command(dict(op='cancel_ack',id=1,now=1007));self.assertEqual(o['price'],102)

    def test_full_fill_does_not_release_pending_replacement_liability(self):
        self.engine.close();self.engine=Engine(Path(self.temp.name)/'replace-risk',replace(Limits(),position=20));arm(self.engine)
        submit(self.engine,qty=10)
        self.engine.command(dict(op='replace',id=1,quantity=20,price=100,now=1001))
        self.engine.command(dict(op='fill',id=1,quantity=10,price=100,execution_id='all-old',now=1002))
        self.assertIn('1',self.engine.state['orders'])
        with self.assertRaises(SafetyError):submit(self.engine,ident=2,qty=1,now=1003)
        self.engine.command(dict(op='replace_ack',id=1,now=1004))
        self.assertEqual(self.engine.state['orders']['1']['leaves'],10)

    def test_pending_replacement_self_trade_price(self):
        submit(self.engine,price=98)
        self.engine.command(dict(op='replace',id=1,quantity=10,price=102,now=1001))
        with self.assertRaises(SafetyError):submit(self.engine,ident=2,side='S',price=101,now=1002)
        self.engine.command(dict(op='replace_reject',id=1,now=1003))
        submit(self.engine,ident=2,side='S',price=101,now=1004)
        with self.assertRaises(SafetyError):self.engine.command(dict(op='replace',id=2,quantity=10,price=97,now=1005))

    def test_stale_market_state_kill_and_explicit_rearm(self):
        with self.assertRaises(SafetyError):submit(self.engine,now=2_000_000_000)
        submit(self.engine)
        unresolved=self.engine.command(dict(op='kill',reason='test',now=1001));self.assertEqual(unresolved,['1'])
        with self.assertRaises(SafetyError):submit(self.engine,ident=2,now=1002)
        self.engine.command(dict(op='reconcile',orders={'1':dict(leaves=10,filled=0)},positions={'0:AAPL':0},now=1003))
        with self.assertRaises(SafetyError):self.engine.command(dict(op='rearm',authorization='local-operator',now=1004))
        self.engine.command(dict(op='cancel_ack',id=1,now=1005))
        self.engine.command(dict(op='rearm',authorization='local-operator',now=1006));self.assertTrue(self.engine.ready(1006))

    def test_concurrent_global_position_reservation(self):
        self.engine.close();self.engine=Engine(Path(self.temp.name)/'concurrent',replace(Limits(),position=10))
        arm(self.engine)
        def attempt(ident):
            try:submit(self.engine,ident=ident,qty=6);return True
            except SafetyError:return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:results=list(pool.map(attempt,range(1,33)))
        self.assertEqual(sum(results),1)
        self.assertEqual(sum(o['leaves'] for o in self.engine.state['orders'].values()),6)

    def test_collars_overflow_strategy_and_self_trade(self):
        for price,qty in ((200,10),(100,101),(1<<62,100)):
            with self.assertRaises(SafetyError):submit(self.engine,price=price,qty=qty)
        submit(self.engine)
        with self.assertRaises(SafetyError):submit(self.engine,ident=2,side='S')
        with self.assertRaises(SafetyError):checked(1<<63)
        with self.assertRaises(SafetyError):Limits(position=-1)

    def test_independent_cash_position_reference_randomized(self):
        rng=random.Random(5901);position=cash=0
        for ident in range(1,301):
            side=rng.choice(('B','S'));qty=rng.randrange(1,10);price=100
            submit(self.engine,ident,side,qty,price,now=ident*1_000_000_000)
            fill=rng.randrange(1,qty+1)
            self.engine.command(dict(op='fill',id=ident,quantity=fill,price=price,execution_id=str(ident),now=ident*1_000_000_000))
            signed=fill if side=='B' else -fill;position+=signed;cash-=signed*price
            if fill<qty:self.engine.command(dict(op='cancel_ack',id=ident,now=ident*1_000_000_000))
            account=self.engine.state['accounts']['0:AAPL'];self.assertEqual((account['position'],account['cash']),(position,cash));self.engine.invariants()
            self.engine.command(dict(op='market',symbol='AAPL',state='LIVE',mark=100,now=(ident+1)*1_000_000_000))
        self.assertLessEqual(len(self.engine.state['orders']),self.engine.limits.terminal_history)
        first=random.Random(5901);first.choice(('B','S'));first_qty=first.randrange(1,10);first_fill=first.randrange(1,first_qty+1)
        self.assertEqual(self.engine.command(dict(op='fill',id=1,quantity=first_fill,price=100,execution_id='1',now=301_000_000_000)),'DUPLICATE')

    def test_randomized_average_cost_and_cancel_accounting_reference(self):
        rng=random.Random(391205);position=cash=basis=realized=0
        # Independent average-cost model uses rational cost per unit and an
        # explicit close-then-open decomposition, including short/long flips.
        def reference(side,quantity,price):
            nonlocal position,cash,basis,realized
            direction=1 if side=='B' else -1;remaining=quantity
            if position and (position>0)!=(direction>0):
                closed=min(abs(position),remaining);old_sign=1 if position>0 else -1
                released=int(Fraction(abs(basis),abs(position))*closed)
                realized+=old_sign*(closed*price-released)
                basis-=old_sign*released;position+=direction*closed;remaining-=closed
            if remaining:
                position+=direction*remaining;basis+=direction*remaining*price
            cash-=direction*quantity*price
        for ident in range(1,3001):
            now=ident*1_000_000_000
            self.engine.command(dict(op='market',symbol='AAPL',state='LIVE',mark=100,now=now))
            side=rng.choice(('B','S')) if abs(position)<800 else ('S' if position>0 else 'B')
            quantity=rng.randrange(1,16);limit=105 if side=='B' else 95
            submit(self.engine,ident,side,quantity,limit,now=now)
            ack_first=bool(rng.randrange(2))
            if ack_first:self.engine.command(dict(op='ack',id=ident,now=now))
            first=rng.randrange(1,quantity+1);price=rng.randrange(95,106)
            event=dict(op='fill',id=ident,quantity=first,price=price,execution_id=f'{ident}-a',now=now)
            self.engine.command(event);reference(side,first,price)
            if not ack_first:self.engine.command(dict(op='ack',id=ident,now=now))
            leaves=quantity-first
            if leaves:
                self.engine.command(dict(op='cancel',id=ident,now=now))
                during_cancel=rng.randrange(leaves+1)
                if during_cancel:
                    price=rng.randrange(95,106)
                    self.engine.command(dict(op='fill',id=ident,quantity=during_cancel,price=price,execution_id=f'{ident}-b',now=now))
                    reference(side,during_cancel,price);leaves-=during_cancel
                if leaves:self.engine.command(dict(op='cancel_ack',id=ident,now=now))
                else:self.engine.command(dict(op='cancel_reject',id=ident,now=now))
            if ident%7==0:self.assertEqual(self.engine.command(event),'DUPLICATE')
            account=self.engine.state['accounts']['0:AAPL']
            self.assertEqual((account['position'],account['cash'],account['cost'],account['realized']),(position,cash,basis,realized))
            self.assertEqual(cash+basis,realized)
            self.assertEqual(account['cash']+account['position']*100,realized+(position*100-basis))
            self.assertEqual(self.engine.state['orders'][str(ident)]['leaves'],0)
            self.engine.invariants()

    def test_persisted_wire_cursor_and_partial_cancel(self):
        submit(self.engine)
        wire=dict(wire_session='local',wire_sequence=1,wire_digest='ack')
        self.engine.command(dict(op='ack',id=1,now=1001,**wire))
        self.assertEqual(self.engine.command(dict(op='ack',id=1,now=1002,**wire)),'DUPLICATE_REPORT')
        self.engine.command(dict(op='cancel_reduce',id=1,quantity=3,now=1003,wire_session='local',wire_sequence=2,wire_digest='cancel'))
        self.assertEqual(self.engine.state['orders']['1']['leaves'],7)
        self.engine.command(dict(op='fill',id=1,quantity=2,price=100,execution_id='match',now=1004,wire_session='local',wire_sequence=3,wire_digest='fill'))
        self.assertEqual(self.engine.command(dict(op='fill',id=1,quantity=2,price=100,execution_id='match',now=1005,wire_session='local',wire_sequence=4,wire_digest='duplicate-fill')),'DUPLICATE')
        self.assertEqual(self.engine.state['wire_next'],5)
        self.assertEqual(self.engine.state['accounts']['0:AAPL']['position'],2)
        self.engine.close();self.engine=Engine(Path(self.temp.name)/'state')
        self.assertEqual(self.engine.state['wire_next'],5)
        with self.assertRaises(SafetyError):self.engine.command(dict(op='ack',id=1,now=1006,wire_session='local',wire_sequence=6,wire_digest='gap'))
        self.assertFalse(self.engine.ready(1006))

    def test_kill_barrier_precedes_journal_lock_wait(self):
        import threading
        submit(self.engine);started=threading.Event()
        def kill():started.set();self.engine.command(dict(op='kill',reason='concurrent',now=1001))
        with self.engine.journal.lock:
            thread=threading.Thread(target=kill);thread.start();started.wait(1)
            deadline=time.monotonic()+1
            while not self.engine.stop_submission.is_set() and time.monotonic()<deadline:time.sleep(.001)
            self.assertTrue(self.engine.stop_submission.is_set());self.assertFalse(self.engine.ready(1001))
        thread.join(2);self.assertFalse(thread.is_alive())
        self.assertEqual(self.engine.state['orders']['1']['state'],'PENDING_CANCEL')

    def test_price_cost_pnl_crossing_and_rounding(self):
        submit(self.engine,1,'B',10,100)
        self.engine.command(dict(op='fill',id=1,quantity=10,price=99,execution_id='buy',now=1001))
        submit(self.engine,2,'S',15,100,now=1002)
        self.engine.command(dict(op='fill',id=2,quantity=15,price=101,execution_id='sell',now=1003))
        a=self.engine.state['accounts']['0:AAPL'];self.assertEqual((a['position'],a['cash'],a['cost'],a['realized']),(-5,525,-505,20))

    def test_restart_reconcile_no_blind_resend(self):
        submit(self.engine);self.engine.close();self.engine=Engine(Path(self.temp.name)/'state')
        self.assertEqual(self.engine.state['orders']['1']['state'],'UNKNOWN')
        with self.assertRaises(SafetyError):submit(self.engine,2)
        self.assertFalse(self.engine.state['armed']);self.assertIn('pulse_unresolved_orders 1',self.engine.metrics())
        self.engine.command(dict(op='reconcile',orders={'1':dict(leaves=10,filled=0)},positions={'0:AAPL':0},now=1001))
        self.assertFalse(self.engine.state['armed'])

    def test_snapshot_fsync_does_not_hold_admission_lock(self):
        import threading
        blocked=threading.Event();release=threading.Event();written=threading.Event();errors=[]
        def fsync(_):blocked.set();release.wait(5)
        def snapshot():
            try:self.engine.journal.snapshot(Path(self.temp.name)/'state/concurrent.bin')
            except Exception as error:errors.append(error)
        def write():
            try:submit(self.engine)
            except Exception as error:errors.append(error)
            finally:written.set()
        with mock.patch('production.runtime.os.fsync',side_effect=fsync):
            reader=threading.Thread(target=snapshot);reader.start();self.assertTrue(blocked.wait(5))
            writer=threading.Thread(target=write);writer.start()
            try:self.assertTrue(written.wait(5),'snapshot held the trading lock while fsync was blocked')
            finally:release.set();reader.join(5);writer.join(5)
        self.assertFalse(errors)
        self.assertEqual(self.engine.state['orders']['1']['leaves'],10)

    def test_snapshot_restore_deterministic_replay_and_corruption(self):
        submit(self.engine);snap=Path(self.temp.name)/'state/snapshot.bin';self.engine.journal.snapshot(snap)
        self.assertEqual(Journal.snapshot_bytes(snap)[0],self.engine.state['event_id'])
        target=Path(self.temp.name)/'restored';Journal.restore(snap,target)
        recovered=Engine(target)
        try:self.assertEqual(recovered.state['orders']['1']['leaves'],10);self.assertFalse(recovered.state['armed'])
        finally:recovered.close()
        replayed=self.engine.journal.replay(Path(self.temp.name)/'replay')
        try:self.assertEqual(canonical(replayed.state),canonical(self.engine.state))
        finally:replayed.close()
        damaged=bytearray(snap.read_bytes());damaged[-1]^=1;snap.write_bytes(damaged)
        with self.assertRaises(SafetyError):Journal.snapshot_bytes(snap)
        snap.write_bytes(b'short')
        with self.assertRaises(SafetyError):Journal.snapshot_bytes(snap)

    def test_journal_corruption_and_resource_fail_closed(self):
        for invalid in (None,[], 'kill'):
            with self.assertRaises(SafetyError):self.engine.command(invalid)
        self.assertFalse(self.engine.failed)
        self.engine.journal.db.execute('UPDATE events SET crc=crc+1 WHERE id=1')
        with self.assertRaises(SafetyError):self.engine.journal.verify()
        with mock.patch.object(self.engine.journal,'append',side_effect=OSError('isolated simulated ENOSPC')):
            with self.assertRaises(OSError):submit(self.engine)
        self.assertTrue(self.engine.failed);self.assertNotIn('1',self.engine.state['orders'])
        with self.assertRaises(SafetyError):submit(self.engine,2)

    def test_actual_sqlite_capacity_error_rolls_back_and_halts(self):
        pages=self.engine.journal.db.execute('PRAGMA page_count').fetchone()[0]
        self.engine.journal.db.execute('PRAGMA max_page_count='+str(pages+1))
        previous=self.engine.state['event_id']
        with self.assertRaises(sqlite3.Error):self.engine.command(dict(op='market',symbol='AAPL',state='LIVE',mark=100,now=1001,padding='x'*60000))
        self.assertTrue(self.engine.failed);self.assertEqual(self.engine.state['event_id'],previous)
        self.engine.journal.verify()

    def test_daily_loss_and_rate_limits_fail_closed(self):
        self.engine.close();self.engine=Engine(Path(self.temp.name)/'loss',replace(Limits(),daily_loss=100,submissions_per_second=1));arm(self.engine)
        submit(self.engine)
        with self.assertRaises(SafetyError):submit(self.engine,ident=2,price=99)
        self.engine.command(dict(op='fill',id=1,quantity=10,price=100,execution_id='loss',now=1001))
        self.engine.command(dict(op='market',symbol='AAPL',state='LIVE',mark=80,now=1002))
        self.assertTrue(self.engine.state['killed']);self.assertEqual(self.engine.state['kill_reason'],'daily loss')
        with self.assertRaises(SafetyError):submit(self.engine,ident=2,price=80,now=1_000_000_001)

    def test_fencing_and_configuration_integrity(self):
        with self.assertRaises(SafetyError):Engine(Path(self.temp.name)/'state')
        with self.assertRaises(SafetyError):Engine(Path(self.temp.name)/'state',replace(Limits(),position=500))
        self.engine.journal.snapshot(Path(self.temp.name)/'state/snapshot.bin')
        self.engine.journal.db.execute('UPDATE state SET crc=crc+1')
        with self.assertRaises(SafetyError):self.engine.journal.load()


class NativeIntegration(unittest.TestCase):
    def test_failed_integrated_hedge_retains_partial_position_and_revokes_admission(self):
        from production.integrated import run
        from production.gateway import Gateway
        original=Gateway.submit
        def inject(gateway,ident,symbol,side,*args,**kwargs):
            if side=='S':raise SafetyError('injected stale hedge')
            return original(gateway,ident,symbol,side,*args,**kwargs)
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)/'run'
            with mock.patch.object(Gateway,'submit',inject),self.assertRaisesRegex(SafetyError,'injected stale'):
                run(output,NATIVE,2,0)
            evidence=json.loads((output/'integrated_results.json').read_text())
            self.assertEqual(evidence['status'],'INCOMPLETE')
            self.assertEqual(evidence['completed_hedged_ticks'],0)
            self.assertEqual(evidence['strategy_ticks_filled'],1)
            self.assertEqual(evidence['orders_submitted'],1)
            self.assertEqual(evidence['accounts']['0:AAPL']['position'],10)
            self.assertEqual(evidence['tick_to_committed_fill']['samples'],1)
            self.assertTrue(evidence['admission_revoked'])

    @unittest.skipUnless(NATIVE.is_file(),'native bridge build required')
    def test_close_keeps_fence_until_inflight_route_finishes(self):
        from production.gateway import Gateway
        failed=Native('/bin/false')
        with self.assertRaises(SafetyError):failed.close()
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory)/'state';engine=Engine(state);arm(engine,time.monotonic_ns())
            native=Native(NATIVE);gateway=Gateway(engine,native)
            entered=threading.Event();release=threading.Event();errors=[]
            receive=gateway.exchange.receive
            def blocked(*args):
                entered.set();release.wait(3);return receive(*args)
            gateway.exchange.receive=blocked
            def route():
                try:gateway._exchange(soup_encode(ord('R')))
                except BaseException as error:errors.append(error)
            routing=threading.Thread(target=route);closing=threading.Thread(target=engine.close)
            try:
                routing.start();self.assertTrue(entered.wait(2));closing.start()
                self.assertTrue(engine.stop_submission.wait(2));self.assertFalse(engine.ready())
                with self.assertRaises(SafetyError):Engine(state)
                self.assertFalse(engine.closed)
                release.set();routing.join(3);closing.join(3)
                self.assertFalse(errors);self.assertFalse(routing.is_alive());self.assertFalse(closing.is_alive())
                self.assertFalse(gateway._authority(engine.state['epoch'],b'X'))
                with self.assertRaises(SafetyError):gateway._exchange(soup_encode(ord('R')))
                replacement=Engine(state);self.assertFalse(replacement.ready());replacement.close()
            finally:
                release.set();routing.join(3);closing.join(3);gateway.close();native.close();engine.close()

    @unittest.skipUnless(NATIVE.is_file(),'native bridge build required')
    def test_real_ouch_soup_native_matching_and_durable_fills(self):
        native=Native(NATIVE)
        try:
            exchange=LocalExchange(native);client=SoupClient()
            response=exchange.receive(client.login('local','simulation',0))
            for kind,payload in SoupStream().feed(response):client.receive(kind,payload,1)
            # External resting seller, then our marketable limit; native price-time venue.
            exchange.receive(soup_encode(ord('U'),ouch_enter('99',b'S',5,'AAPL',100)),epoch=1)
            with tempfile.TemporaryDirectory() as directory:
                engine=Engine(Path(directory)/'state');arm(engine);submit(engine,1,qty=10)
                response=exchange.receive(soup_encode(ord('U'),ouch_enter('1',b'B',10,'AAPL',100)),epoch=engine.state['epoch'])
                reports=[payload for kind,payload in SoupStream().feed(response) if kind==ord('S') and payload[9:23].strip()==b'1']
                for report in reports:apply_ouch_report(engine,report,1001)
                self.assertEqual(engine.state['accounts']['0:AAPL']['position'],5)
                self.assertEqual(engine.state['orders']['1']['leaves'],5)
                for report in reports:
                    if report[0]==ord('E'):self.assertEqual(apply_ouch_report(engine,report,1002),'DUPLICATE')
                with self.assertRaises(SafetyError):exchange.receive(soup_encode(ord('U'),ouch_enter('2',b'B',1,'AAPL',99)),epoch=0)
                engine.close()
        finally:native.close()

    @unittest.skipUnless(NATIVE.is_file(),'native bridge build required')
    def test_gateway_native_fills_cancels_kill_and_symbol_isolation(self):
        from production.gateway import Gateway
        native=Native(NATIVE)
        try:
            with tempfile.TemporaryDirectory() as directory:
                engine=Engine(Path(directory)/'state');now=time.monotonic_ns();arm(engine,now)
                gateway=Gateway(engine,native)
                gateway.exchange.seed('MSFT','S',100,10)
                gateway.exchange.seed('AAPL','S',100,4)
                gateway.submit(1,'AAPL','B',10,100)
                self.assertEqual(engine.state['accounts']['0:AAPL']['position'],4)
                self.assertEqual(engine.state['orders']['1']['leaves'],6)
                self.assertEqual(engine.state['wire_next'],3)
                gateway.cancel(1);self.assertEqual(engine.state['orders']['1']['leaves'],0)
                gateway.submit(2,'AAPL','B',5,99)
                self.assertEqual(gateway.kill(),[])
                self.assertFalse(engine.ready())
                with self.assertRaises(SafetyError):gateway.submit(3,'AAPL','B',1,99)
                gateway.close()
                engine.close()
        finally:native.close()

    @unittest.skipUnless(NATIVE.is_file(),'native bridge build required')
    def test_durable_local_venue_and_complete_bundle_recovery(self):
        from production.gateway import Gateway
        from production.session import TradingSession
        from production.recovery import export_bundle,restore_bundle
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);state=root/'state'
            engine=Engine(state);arm(engine,time.monotonic_ns())
            native=Native(NATIVE,state/'native');gateway=Gateway(engine,native);session=TradingSession(gateway)
            gateway.exchange.seed('AAPL','S',100,5);gateway.submit(1,'AAPL','B',10,100)
            self.assertEqual(engine.state['accounts']['0:AAPL']['position'],5)
            def itch(kind,payload,locate=13):return kind.encode()+struct.pack('!HH',locate,0)+(1000).to_bytes(6,'big')+payload
            records=(itch('R',b'AAPL    '+bytes(20)),itch('H',b'AAPL    T'+bytes(5)),itch('S',b'Q',0),
                     itch('A',struct.pack('!QcI8sI',500,b'B',20,b'AAPL    ',99)),
                     itch('A',struct.pack('!QcI8sI',501,b'S',30,b'AAPL    ',101)))
            session.receive('A',mold_encode(session.feed.session,1,records),trade=False)
            session.receive('B',mold_encode(session.feed.session,6),trade=False)
            bundle=state/'recovery.bundle';export_bundle(session,bundle)
            gateway.close();native.close();engine.close()
            restore_bundle(bundle,root/'recovered')
            with self.assertRaises(SafetyError):restore_bundle(bundle,root/'recovered')
            engine=Engine(root/'recovered');native=Native(NATIVE,root/'recovered/native')
            gateway=Gateway(engine,native);session=TradingSession(gateway)
            try:
                restored=session.restore_checkpoint();gateway.reconcile()
                self.assertEqual(restored['events'],2);self.assertEqual(restored['next_sequence'],6)
                self.assertTrue(native.request('V')['reference'])
                self.assertEqual(session.feed.state,'SYNCHRONIZING')
                self.assertEqual(engine.state['accounts']['0:AAPL']['position'],5)
                self.assertEqual(engine.state['orders']['1']['leaves'],5)
                self.assertFalse(engine.ready());self.assertEqual(gateway.client.sequence,engine.state['wire_next'])
                self.assertEqual(gateway.kill(),[])
            finally:gateway.close();native.close();engine.close()

    @unittest.skipUnless(NATIVE.is_file(),'native bridge build required')
    def test_lost_ack_fill_replayed_from_durable_venue_without_resend(self):
        from production.gateway import Gateway
        with tempfile.TemporaryDirectory() as directory:
            state=Path(directory)/'state';engine=Engine(state);arm(engine,time.monotonic_ns())
            native=Native(NATIVE);gateway=Gateway(engine,native)
            gateway.exchange.seed('AAPL','S',100,4)
            gateway._receive=lambda response:None  # Complete server commit; lose every reply.
            gateway.submit(1,'AAPL','B',10,100)
            self.assertFalse(engine.state['orders']['1']['ack'])
            gateway.close();native.close();engine.close()
            engine=Engine(state);native=Native(NATIVE);gateway=Gateway(engine,native)
            try:
                self.assertEqual(engine.state['orders']['1']['filled'],4)
                self.assertEqual(engine.state['orders']['1']['leaves'],6)
                self.assertEqual(engine.state['accounts']['0:AAPL']['position'],4)
                self.assertEqual(len(gateway.exchange.tokens),2)
                self.assertEqual(engine.state['counters']['submit'],1)
                gateway.reconcile();self.assertFalse(engine.ready())
                gateway.connect()
                self.assertEqual(engine.state['accounts']['0:AAPL']['position'],4)
                self.assertEqual(gateway.kill(),[])
            finally:gateway.close();native.close();engine.close()

    @unittest.skipUnless(NATIVE.is_file(),'native bridge build required')
    def test_complete_itch_to_simulated_fill(self):
        from production.gateway import Gateway
        from production.session import TradingSession
        native=Native(NATIVE)
        try:
            with tempfile.TemporaryDirectory() as directory:
                engine=Engine(Path(directory)/'state');gateway=Gateway(engine,native);gateway.exchange.seed('AAPL','S',101,100)
                session=TradingSession(gateway);messages=[]
                def itch(kind,payload,locate=13):return kind.encode()+struct.pack('!HH',locate,0)+(1000).to_bytes(6,'big')+payload
                messages += [itch('R',b'AAPL    '+bytes(20)),itch('H',b'AAPL    T'+bytes(5)),itch('S',b'Q',0)]
                for i in range(10):messages.append(itch('A',struct.pack('!QcI8sI',i+1,b'B' if i%2 else b'S',1000 if i%2 else 10,b'AAPL    ',100-i//2 if i%2 else 101+i//2)))
                session.receive('A',mold_encode(session.feed.session,1,tuple(messages)),trade=False)
                engine.command(dict(op='reconcile',orders={},positions={}))
                engine.command(dict(op='rearm',authorization='local-operator'))
                session.receive('B',mold_encode(session.feed.session,14))
                self.assertEqual(engine.state['accounts']['0:AAPL']['position'],10)
                self.assertTrue(native.request('V')['reference'])
                session.tick(time.monotonic_ns()+2_000_000_000)
                self.assertFalse(engine.ready())
                gateway.close()
                engine.close()
        finally:native.close()

    @unittest.skipUnless(NATIVE.is_file(),'native bridge build required')
    def test_itch_ab_feed_native_reference_and_strategy(self):
        native=Native(NATIVE);feed=FeedRecovery(b'LOCAL00001');messages=[]
        def itch(kind,payload,locate=13):return kind.encode()+struct.pack('!HH',locate,0)+(1000).to_bytes(6,'big')+payload
        messages += [itch('R',b'AAPL    '+bytes(20)),itch('H',b'AAPL    T'+bytes(5)),itch('S',b'Q',0)]
        for i in range(10):messages.append(itch('A',struct.pack('!QcI8sI',i+1,b'B' if i%2 else b'S',1000 if i%2 else 10,b'AAPL    ',100-i//2 if i%2 else 101+i//2)))
        decisions=[]
        def apply(_,raw):decisions.append(native.request('B '+raw.hex()))
        try:
            feed.receive('A',mold_encode(feed.session,2,tuple(messages[1:])),1000,apply)
            self.assertEqual(feed.state,'RECOVERING')
            feed.receive('B',mold_encode(feed.session,1,(messages[0],)),2000,apply)
            self.assertEqual(decisions[-1]['signal'],1)
            self.assertTrue(native.request('V')['reference']);self.assertEqual(decisions[-1]['events'],10)
        finally:native.close()


class ProcessRecoveryTests(unittest.TestCase):
    def test_crashes_at_lifecycle_boundaries(self):
        from production.runtime import canonical
        for boundary in ('before_intent','uncommitted_intent','after_intent','after_partial_fill','during_cancel','during_replace','during_snapshot'):
            with self.subTest(boundary=boundary),tempfile.TemporaryDirectory() as temp:
                directory=Path(temp)/'state'
                result=subprocess.run([sys.executable,'-B','-m','production.worker','--directory',str(directory),'--boundary',boundary],cwd=ROOT/'scripts',capture_output=True,timeout=10)
                self.assertEqual(result.returncode,-signal.SIGKILL,result.stderr.decode())
                engine=Engine(directory)
                try:
                    engine.invariants();self.assertFalse(engine.state['armed'])
                    expected=0 if boundary in ('before_intent','uncommitted_intent') else 1
                    self.assertEqual(len(engine.state['orders']),expected)
                    if expected:
                        order=engine.state['orders']['1'];self.assertEqual(order['state'],'UNKNOWN')
                        fills=0 if boundary=='after_intent' else 4
                        self.assertEqual(order['filled'],fills)
                        self.assertEqual(engine.state['accounts']['0:AAPL']['position'],fills)
                        if fills:self.assertEqual(engine.command(dict(op='fill',id=1,quantity=4,price=100,execution_id='match-1',now=1005)),'DUPLICATE')
                    if boundary=='during_snapshot':Journal.snapshot_bytes(directory/'snapshot.bin')
                finally:engine.close()

    def test_real_process_fencing_crash_and_controlled_takeover(self):
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp)/'state'
            process=subprocess.Popen([sys.executable,'-B','-m','production.worker','--directory',str(directory),'--boundary','hold'],cwd=ROOT/'scripts',stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            try:
                self.assertEqual(process.stdout.readline(),b'READY\n')
                with self.assertRaises(SafetyError):Engine(directory)
                killed=time.monotonic_ns();process.kill();process.wait(timeout=5)
                standby=Engine(directory)
                try:
                    self.assertGreater(standby.state['epoch'],1);self.assertFalse(standby.state['armed'])
                    self.assertEqual(standby.state['orders']['1']['leaves'],10)
                    with self.assertRaises(SafetyError):submit(standby,2)
                    self.assertLess(time.monotonic_ns()-killed,5_000_000_000)
                finally:standby.close()
            finally:
                if process.poll() is None:process.kill();process.wait()
                process.stdin.close();process.stdout.close();process.stderr.close()


class StandbyTests(unittest.TestCase):
    def test_replication_delayed_heartbeat_and_fenced_takeover(self):
        from production.ha import Standby
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);engine=Engine(root/'primary');arm(engine)
            submit(engine);standby=Standby(root/'primary',root/'replica',timeout_ns=10)
            first=standby.poll(100);self.assertTrue(first['caught_up'])
            self.assertEqual(standby.poll(120)['state'],'FAILURE_SUSPECTED')
            with self.assertRaises(SafetyError):standby.promote(130)
            engine.close();promoted=standby.promote(140)
            try:
                self.assertFalse(promoted.state['armed']);self.assertEqual(promoted.state['orders']['1']['state'],'UNKNOWN')
                with self.assertRaises(SafetyError):submit(promoted,2)
            finally:promoted.close();standby.close()

    def test_replication_corruption_and_directory_replacement_halt(self):
        from production.ha import Standby
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);engine=Engine(root/'primary');standby=Standby(root/'primary',root/'replica')
            engine.journal.db.execute('UPDATE events SET crc=crc+1 WHERE id=1')
            with self.assertRaises(SafetyError):standby.poll()
            self.assertEqual(standby.state,'HALTED');standby.close();engine.close()


class OperationsTests(unittest.TestCase):
    def test_owner_authenticated_unix_health_and_controls(self):
        import http.client
        import socket
        import threading
        from production.operations import ControlServer
        with tempfile.TemporaryDirectory() as temp:
            engine=Engine(Path(temp)/'state');path=Path(temp)/'state/control.sock'
            server=ControlServer(path,engine);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            class Connection(http.client.HTTPConnection):
                def connect(self):
                    self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.connect(str(path))
            try:
                connection=Connection('local',timeout=2);connection.request('GET','/readyz');response=connection.getresponse();self.assertEqual(response.status,503);response.read();connection.close()
                connection=Connection('local',timeout=2);connection.request('GET','/metrics');response=connection.getresponse();self.assertIn(b'pulse_kill_switch 1',response.read());connection.close()
                connection=Connection('local',timeout=2);connection.request('POST','/control',body=b'{"op":"submit"}',headers={'Content-Type':'application/json'});response=connection.getresponse();self.assertEqual(response.status,409);response.read();connection.close()
                self.assertEqual(path.stat().st_mode & 0o777,0o600)
            finally:server.shutdown();thread.join();server.server_close();engine.close()

    def test_configuration_rejects_live_and_unknown_limits(self):
        from production.operations import load_configuration
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'config.json';config=dict(schema_version=1,mode='live',state_directory=temp,control_socket=temp+'/control.sock')
            path.write_bytes(canonical(config))
            with self.assertRaises(SafetyError):load_configuration(path)
            config['mode']='simulation';config['limits']={'invented':1};path.write_bytes(canonical(config))
            with self.assertRaises(SafetyError):load_configuration(path)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(add_help=False);parser.add_argument('--evidence-json',type=Path)
    options,remaining=parser.parse_known_args()
    rows=[]
    class EvidenceResult(unittest.TextTestResult):
        def startTest(self,test):
            self.started=time.monotonic_ns();super().startTest(test)
        def addSuccess(self,test):
            rows.append(dict(test=test.id(),status='PASS',elapsed_ns=time.monotonic_ns()-self.started));super().addSuccess(test)
        def addFailure(self,test,error):
            rows.append(dict(test=test.id(),status='FAIL'));super().addFailure(test,error)
        def addError(self,test,error):
            rows.append(dict(test=test.id(),status='ERROR'));super().addError(test,error)
        def addSkip(self,test,reason):
            rows.append(dict(test=test.id(),status='NOT_TESTED',reason=reason));super().addSkip(test,reason)
    runner=unittest.TextTestRunner(verbosity=2,resultclass=EvidenceResult)
    result=unittest.main(argv=[sys.argv[0],*remaining],testRunner=runner,exit=False).result
    if options.evidence_json:
        options.evidence_json.parent.mkdir(parents=True,exist_ok=True)
        options.evidence_json.write_text(json.dumps(dict(status='PASS' if result.wasSuccessful() else 'FAIL',tests=rows),indent=2)+'\n')
    raise SystemExit(0 if result.wasSuccessful() else 1)


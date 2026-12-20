"""Durable, bounded local simulation control plane; not a nanosecond C++ hot path.

SQLite transactions serialize portfolio reservations and write intentions before
transport. FULL commits are durable under the filesystem/device fsync contract.
No live transport implementation is present.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import copy
import fcntl
import hashlib
import json
import os
import resource
from pathlib import Path
import sqlite3
import struct
import tempfile
import threading
import time
import zlib
from urllib.parse import quote

I64 = (1 << 63)-1
TERMINAL = {'FILLED','CANCELLED','REJECTED','EXPIRED'}
FEED_STATES = {'INITIALIZING','SYNCHRONIZING','LIVE','DEGRADED','RECOVERING','STALE','HALTED'}


class SafetyError(RuntimeError):
    pass


def checked(value):
    if type(value) is not int or not -I64-1 <= value <= I64:
        raise SafetyError('fixed-point integer overflow/type')
    return value


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


@dataclass(frozen=True)
class Limits:
    max_quantity: int = 100
    max_order_value: int = 1_000_000
    position: int = 1000
    gross: int = 10_000_000
    net: int = 10_000_000
    strategy_gross: int = 5_000_000
    outstanding: int = 128
    submissions_per_second: int = 100
    cancels_per_second: int = 100
    daily_loss: int = 1_000_000
    collar_bps: int = 500
    stale_ns: int = 1_000_000_000
    max_orders: int = 256
    terminal_history: int = 16
    max_instruments: int = 64
    max_strategies: int = 16
    max_executions: int = 1_000_000
    max_events: int = 2_000_000
    max_storage_bytes: int = 1_073_741_824

    def __post_init__(self):
        if any(type(v) is not int or not 0 < v <= I64 for v in asdict(self).values()):
            raise SafetyError('invalid risk/resource configuration')
        if self.outstanding > self.max_orders or self.collar_bps > 10000:
            raise SafetyError('inconsistent limits')


class Journal:
    VERSION = 1
    def __init__(self, directory, limits=Limits(), durability='full'):
        self.directory=Path(directory);self.directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        if self.directory.is_symlink() or self.directory.stat().st_uid != os.getuid() or self.directory.stat().st_mode & 0o077:
            raise SafetyError('state directory must be owned and private (0700)')
        if durability not in ('full','normal'):
            raise SafetyError('unknown durability policy')
        self.limits=limits;self.durability=durability
        path=self.directory/'journal.sqlite3'
        if path.is_symlink(): raise SafetyError('journal symlink refused')
        self.db=sqlite3.connect(path,timeout=5,isolation_level=None,check_same_thread=False)
        os.chmod(path,0o600)
        self.db.execute('PRAGMA trusted_schema=OFF')
        if hasattr(self.db,'setconfig'):
            self.db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE,True)
            self.db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_LOAD_EXTENSION,False)
        for category,limit in ((sqlite3.SQLITE_LIMIT_LENGTH,16*1024*1024),(sqlite3.SQLITE_LIMIT_SQL_LENGTH,65536),(sqlite3.SQLITE_LIMIT_ATTACHED,0),(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER,32),(sqlite3.SQLITE_LIMIT_COLUMN,128)):
            self.db.setlimit(category,limit)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous='+('FULL' if durability=='full' else 'NORMAL'))
        self.db.executescript('''CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,version INTEGER NOT NULL,payload BLOB NOT NULL,crc INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY CHECK(id=1),payload BLOB NOT NULL,crc INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS executions(key TEXT PRIMARY KEY,payload BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS config(id INTEGER PRIMARY KEY CHECK(id=1),payload BLOB NOT NULL);''')
        objects=self.db.execute("SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
        if set(objects)!={('table','events'),('table','state'),('table','executions'),('table','config')}:
            raise SafetyError('unsupported persistence schema objects')
        config=canonical(dict(version=1,limits=asdict(limits),durability=durability))
        prior=self.db.execute('SELECT payload FROM config').fetchone()
        if prior and prior[0]!=config: raise SafetyError('persisted configuration mismatch')
        self.db.execute('INSERT OR IGNORE INTO config VALUES(1,?)',(config,))
        self.lock=threading.RLock();self.snapshot_lock=threading.Lock();self.path=path
        self.verify()
        self.db.execute('PRAGMA max_page_count='+str(max(16,limits.max_storage_bytes//4096)))

    @contextmanager
    def transaction(self):
        with self.lock:
            self.db.execute('BEGIN IMMEDIATE')
            try:
                yield
                self.db.execute('COMMIT')
            except BaseException:
                if self.db.in_transaction:self.db.execute('ROLLBACK')
                raise

    def verify(self):
        if self.db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
            raise SafetyError('journal database integrity failure')
        expected=1
        for seq,version,payload,crc in self.db.execute('SELECT * FROM events ORDER BY id'):
            if seq!=expected or version!=self.VERSION or zlib.crc32(payload)!=crc:
                raise SafetyError('journal sequence/version/checksum corruption')
            try: json.loads(payload)
            except (ValueError,UnicodeError) as error:raise SafetyError('journal payload corruption') from error
            expected+=1
        row=self.db.execute('SELECT payload,crc FROM state').fetchone()
        if row and zlib.crc32(row[0])!=row[1]:raise SafetyError('state checksum corruption')
        if row and json.loads(row[0])['event_id']!=expected-1:raise SafetyError('state/journal tip mismatch')
        self.last_id=expected-1

    def load(self):
        row=self.db.execute('SELECT payload,crc FROM state').fetchone()
        if not row:return None
        if zlib.crc32(row[0])!=row[1]:raise SafetyError('state checksum')
        return json.loads(row[0])

    def append(self, event, state):
        size=sum(p.stat().st_size for p in self.directory.glob('journal.sqlite3*') if p.is_file())
        if size>=self.limits.max_storage_bytes or self.last_id>=self.limits.max_events:
            raise SafetyError('journal resource ceiling; halt required')
        seq=self.last_id+1;state['event_id']=seq
        payload=canonical(event);blob=canonical(state)
        if len(payload)>65536 or len(blob)>8*1024*1024:raise SafetyError('record/state size limit')
        self.db.execute('INSERT INTO events VALUES(?,?,?,?)',(seq,1,payload,zlib.crc32(payload)))
        self.db.execute('INSERT OR REPLACE INTO state VALUES(1,?,?)',(blob,zlib.crc32(blob)))
        return seq

    def snapshot(self, target):
        target=Path(target)
        if target.parent.resolve()!=self.directory.resolve():raise SafetyError('snapshot must stay in owned state directory')
        # A separate read transaction pins one WAL snapshot without holding the
        # portfolio admission lock. Only snapshot workers serialize together.
        with self.snapshot_lock:
            fd,temp=tempfile.mkstemp(dir=self.directory,prefix='.snapshot-db-');os.close(fd)
            publication=None;reader=None;backup=None
            try:
                reader=sqlite3.connect('file:'+quote(str(self.path.resolve()))+'?mode=ro',uri=True)
                reader.execute('BEGIN')
                row=reader.execute('SELECT payload,crc FROM state').fetchone()
                if row and zlib.crc32(row[0])!=row[1]:raise SafetyError('snapshot source state checksum')
                seq=json.loads(row[0])['event_id'] if row else 0
                deadline=time.monotonic()+30
                def progress(*_):
                    if time.monotonic()>deadline:raise SafetyError('snapshot copy deadline')
                backup=sqlite3.connect(temp)
                reader.backup(backup,pages=128,progress=progress,sleep=.01)
                backup.close();backup=None;reader.close();reader=None
                blob=Path(temp).read_bytes()
                if len(blob)>self.limits.max_storage_bytes:raise SafetyError('snapshot capacity')
                header=struct.pack('!8sIQQI',b'PULSSNP1',1,seq,len(blob),zlib.crc32(blob))
                fd,publication=tempfile.mkstemp(dir=self.directory,prefix='.snapshot-')
                with os.fdopen(fd,'wb') as stream:
                    stream.write(header);stream.write(blob);stream.flush();os.fsync(stream.fileno())
                os.replace(publication,target);publication=None
                directory=os.open(self.directory,os.O_RDONLY|os.O_DIRECTORY)
                try:os.fsync(directory)
                finally:os.close(directory)
            finally:
                if backup:backup.close()
                if reader:reader.close()
                Path(temp).unlink(missing_ok=True)
                if publication:Path(publication).unlink(missing_ok=True)

    @staticmethod
    def snapshot_bytes(path, max_bytes=1_073_741_824):
        p=Path(path)
        if p.stat().st_size>max_bytes+32:raise SafetyError('snapshot size ceiling')
        data=p.read_bytes()
        if len(data)<32:raise SafetyError('snapshot header truncated')
        magic,version,seq,length,crc=struct.unpack('!8sIQQI',data[:32])
        blob=data[32:]
        if magic!=b'PULSSNP1' or version!=1 or length!=len(blob) or zlib.crc32(blob)!=crc:
            raise SafetyError('snapshot integrity failure')
        return seq,blob

    def close(self):self.db.close()

    @staticmethod
    def restore(snapshot,directory,limits=Limits(),durability='full'):
        seq,blob=Journal.snapshot_bytes(snapshot,limits.max_storage_bytes)
        directory=Path(directory);directory.mkdir(mode=0o700,parents=True,exist_ok=False)
        target=directory/'journal.sqlite3'
        fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        with os.fdopen(fd,'wb') as stream:
            stream.write(blob);stream.flush();os.fsync(stream.fileno())
        journal=Journal(directory,limits,durability)
        if journal.last_id!=seq:journal.close();raise SafetyError('snapshot tip mismatch')
        journal.close()

    def replay(self,directory):
        replayed=Engine(directory,self.limits,self.durability)
        for seq,_,payload,_ in self.db.execute('SELECT * FROM events ORDER BY id'):
            if seq==1:continue
            replayed.command(json.loads(payload))
        return replayed


class Engine:
    """Portfolio-wide atomic admission; one authorized local writer per directory."""
    def __init__(self,directory,limits=Limits(),durability='full'):
        directory=Path(directory);directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        if directory.is_symlink() or directory.stat().st_uid!=os.getuid() or directory.stat().st_mode & 0o077:
            raise SafetyError('private owned state directory required')
        path=directory/'leader.lock'
        fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as error:
            os.close(fd);raise SafetyError('another active engine owns the fence') from error
        try:self.journal=Journal(directory,limits,durability)
        except BaseException:
            os.close(fd);raise
        self.limits=limits;self.fence_fd=fd;self.failed=False;self.closed=False;self.stop_submission=threading.Event();self.stop_submission.set();self.external_metrics={};self.pause_submission=threading.Event();self.pause_depth=0
        self.state=self.journal.load() or dict(version=1,event_id=0,epoch=0,armed=False,reconciled=False,
            killed=True,kill_reason='startup',orders={},accounts={},marks={},market={},highest_id=0,
            counters={},rate={'window':0,'submit':0,'cancel':0},session='INITIALIZING')
        # A restarted process cannot submit until explicit reconciliation and rearm.
        if self.state.get('role','client')!='client' or 'orders' not in self.state:
            self.close();raise SafetyError('wrong journal state role')
        try:self.command(dict(op='restart',now=time.monotonic_ns()))
        except BaseException:self.close();raise

    def _count(self,s,name):s['counters'][name]=s['counters'].get(name,0)+1

    def _account(self,s,symbol,strategy):
        key=str(strategy)+':'+symbol
        if key not in s['accounts']:
            if len({k.split(':',1)[1] for k in s['accounts']})>=self.limits.max_instruments and symbol not in {k.split(':',1)[1] for k in s['accounts']}:
                raise SafetyError('instrument capacity')
            if len({k.split(':',1)[0] for k in s['accounts']})>=self.limits.max_strategies and str(strategy) not in {k.split(':',1)[0] for k in s['accounts']}:
                raise SafetyError('strategy capacity')
            s['accounts'][key]=dict(position=0,cost=0,cash=0,realized=0)
        return s['accounts'][key]

    def _risk(self,s,order,now,excluding=None):
        limits=self.limits;symbol=order['symbol'];price=checked(order['price']);quantity=checked(order['quantity'])
        if self.stop_submission.is_set() or self.pause_submission.is_set() or not s['armed'] or s['killed'] or not s['reconciled'] or s['session']!='LIVE':raise SafetyError('engine not armed/live/reconciled')
        market=s['market'].get(symbol)
        if not market or market['state']!='LIVE' or not 0<=now-market['time']<=limits.stale_ns:raise SafetyError('stale/invalid market data')
        if order['side'] not in ('B','S') or not 0<quantity<=limits.max_quantity or price<=0 or checked(price*quantity)>limits.max_order_value:
            raise SafetyError('order quantity/value/side')
        if abs(price-market['mark'])*10000>market['mark']*limits.collar_bps:raise SafetyError('price collar')
        active=[o for key,o in s['orders'].items() if max(o['leaves'],o.get('reserved_quantity',0)) and key!=excluding]
        if len(active)>=limits.outstanding:raise SafetyError('outstanding limit')
        cross_price=checked(order.get('cross_price',price))
        for other in active:
            pending=other.get('replace',{})
            other_price=(max(other['price'],pending.get('price',other['price'])) if other['side']=='B' else min(other['price'],pending.get('price',other['price'])))
            if other['symbol']==symbol and other['side']!=order['side'] and ((order['side']=='B' and cross_price>=other_price) or (order['side']=='S' and cross_price<=other_price)):
                raise SafetyError('self-trade prevention')
        positions=checked(sum(a['position'] for key,a in s['accounts'].items() if key.split(':',1)[1]==symbol))
        buy=sum(max(o['leaves'],o.get('reserved_quantity',0)) for o in active if o['symbol']==symbol and o['side']=='B')
        sell=sum(max(o['leaves'],o.get('reserved_quantity',0)) for o in active if o['symbol']==symbol and o['side']=='S')
        if positions+buy+(quantity if order['side']=='B' else 0)>limits.position or positions-sell-(quantity if order['side']=='S' else 0)<-limits.position:
            raise SafetyError('instrument worst-case position')
        gross=net=strategy_gross=pnl=0
        for key,a in s['accounts'].items():
            mark=s['marks'].get(key.split(':',1)[1])
            if mark is None:raise SafetyError('missing valuation')
            value=checked(a['position']*mark);gross=checked(gross+abs(value));net=checked(net+value)
            pnl=checked(pnl+a['cash']+value)
            if key.split(':',1)[0]==str(order['strategy']):strategy_gross=checked(strategy_gross+abs(value))
        reserved=checked(sum(checked(max(o['leaves'],o.get('reserved_quantity',0))*o.get('reserved_price',o['price'])) for o in active))
        added=checked(quantity*price)
        own=checked(sum(checked(max(o['leaves'],o.get('reserved_quantity',0))*o.get('reserved_price',o['price'])) for o in active if o['strategy']==order['strategy']))
        if gross+reserved+added>limits.gross or abs(net)+reserved+added>limits.net or strategy_gross+own+added>limits.strategy_gross or pnl<=-limits.daily_loss:
            raise SafetyError('portfolio/strategy exposure or daily loss')
        self._account(s,symbol,order['strategy'])

    def command(self,event):
        if isinstance(event,dict) and event.get('op')=='kill':self.stop_submission.set()
        with self.journal.lock:
            try:
                result=self._command(event)
                if self.state['killed']:self.stop_submission.set()
                elif event.get('op')=='rearm':self.stop_submission.clear()
                return result
            except (sqlite3.Error,OSError,MemoryError):
                self.failed=True
                raise
            except SafetyError:
                if isinstance(event,dict) and event.get('op') in ('ack','fill','cancel_ack','cancel_reduce','replace_ack','reconcile'):
                    self.failed=True
                raise

    def _command(self,event):
        if self.failed:raise SafetyError('engine halted after persistence failure')
        if not isinstance(event,dict) or len(canonical(event))>65536:raise SafetyError('event bound')
        now=checked(event.get('now',time.monotonic_ns()))
        if event.get('op')=='submit':
            quantity=checked(event['quantity']);price=checked(event['price'])
            if not 0<quantity<=self.limits.max_quantity or price<=0 or checked(price*quantity)>self.limits.max_order_value:
                raise SafetyError('order quantity/value')
        with self.journal.transaction():
            s=copy.deepcopy(self.state);op=event.get('op');result=None
            if 'wire_sequence' in event:
                sequence=checked(event['wire_sequence']);expected=s.get('wire_next',1)
                wire_session=event['wire_session'];digest=event['wire_digest']
                if s.get('wire_session',wire_session)!=wire_session:raise SafetyError('wire session changed without reconciliation')
                if sequence<expected:
                    old=s.get('wire_recent',{}).get(str(sequence))
                    if old is not None and old!=digest:raise SafetyError('changed duplicate wire report')
                    return 'DUPLICATE_REPORT'
                if sequence!=expected:raise SafetyError('wire sequence gap')
                s['wire_session']=wire_session;s['wire_next']=sequence+1
                recent=s.setdefault('wire_recent',{});recent[str(sequence)]=digest
                if len(recent)>128:del recent[min(recent,key=int)]

            if op=='restart':
                s.update(armed=False,reconciled=False,killed=True,kill_reason='restart',session='INITIALIZING',epoch=checked(s['epoch']+1))
                for o in s['orders'].values():
                    if max(o['leaves'],o.get('reserved_quantity',0)):o['state']='UNKNOWN'
            elif op=='market_batch':
                # Session and marks arrive together from one serialized feed
                # packet. Publish their durable state atomically in one FULL
                # transaction before any strategy order can be admitted.
                if event['session'] not in FEED_STATES:raise SafetyError('session state')
                updates=event['markets']
                if not isinstance(updates,list) or len(updates)>self.limits.max_instruments:raise SafetyError('market batch bound')
                seen=set()
                for update in updates:
                    symbol=update['symbol'];state=update['state'];mark=checked(update['mark'])
                    if not isinstance(symbol,str) or not symbol.isascii() or not 1<=len(symbol)<=8 or symbol in seen or state not in FEED_STATES or mark<=0:raise SafetyError('market state')
                    seen.add(symbol)
                    if symbol not in s['market'] and len(s['market'])>=self.limits.max_instruments:raise SafetyError('market capacity')
                    old=s['market'].get(symbol)
                    if old and now<old['time']:raise SafetyError('market clock regression')
                    s['market'][symbol]=dict(state=state,mark=mark,time=now);s['marks'][symbol]=mark
                s['session']=event['session']
            elif op=='market':
                symbol=event['symbol'];state=event['state'];mark=checked(event['mark'])
                if not isinstance(symbol,str) or not symbol.isascii() or not 1<=len(symbol)<=8 or state not in FEED_STATES or mark<=0:raise SafetyError('market state')
                if symbol not in s['market'] and len(s['market'])>=self.limits.max_instruments:raise SafetyError('market capacity')
                old=s['market'].get(symbol)
                if old and now<old['time']:raise SafetyError('market clock regression')
                s['market'][symbol]=dict(state=state,mark=mark,time=now);s['marks'][symbol]=mark
            elif op=='book_checkpoint':
                if not 0<checked(event['next_sequence']) or len(event['file_sha256'])!=64:raise SafetyError('book checkpoint metadata')
                s['book_checkpoint']={k:v for k,v in event.items() if k not in ('op','now')}
            elif op=='session':
                if event['state'] not in FEED_STATES:raise SafetyError('session state')
                s['session']=event['state']
            elif op=='reconcile':
                if any(o.get('replace') for o in s['orders'].values()):raise SafetyError('replacement outcome must be reconciled by venue report')
                local={key:dict(leaves=o['leaves'],filled=o['filled']) for key,o in s['orders'].items() if o['leaves']}
                if event['orders']!=local or event.get('positions')!={key:a['position'] for key,a in s['accounts'].items()}:raise SafetyError('reconciliation mismatch; execution replay required')
                for o in s['orders'].values():
                    if o['leaves']:o['state']='LIVE' if not o.get('cancel_pending') else 'PENDING_CANCEL'
                s['reconciled']=True
            elif op=='rearm':
                if event.get('authorization')!='local-operator' or not s['reconciled'] or s['session']!='LIVE' or any(o['state']=='UNKNOWN' or o.get('cancel_pending') or o.get('replace') for o in s['orders'].values()):raise SafetyError('explicit authorized reconciliation required')
                s.update(armed=True,killed=False,kill_reason='')
            elif op=='kill':
                s.update(killed=True,armed=False,kill_reason=str(event.get('reason','operator'))[:128])
                result=[]
                for key,o in s['orders'].items():
                    if max(o['leaves'],o.get('reserved_quantity',0)):
                        o['state']='PENDING_CANCEL';o['cancel_pending']=True;result.append(key)
                self._count(s,'kill_activations')
            elif op in ('submit','replace','cancel'):
                window=now//1_000_000_000
                if window<s['rate']['window']:raise SafetyError('rate clock regression')
                if window>s['rate']['window']:s['rate']=dict(window=window,submit=0,cancel=0)
                bucket='cancel' if op=='cancel' else 'submit'
                limit=self.limits.cancels_per_second if bucket=='cancel' else self.limits.submissions_per_second
                if s['rate'][bucket]>=limit:raise SafetyError('submission/cancel rate')
                key=str(event['id'])
                if op=='submit':
                    ident=checked(event['id'])
                    if ident<=s['highest_id']:raise SafetyError('duplicate/reused order identifier')
                    order=dict(id=ident,symbol=event['symbol'],strategy=checked(event.get('strategy',0)),side=event['side'],price=event['price'],quantity=event['quantity'],leaves=event['quantity'],filled=0,filled_value=0,state='PENDING_SUBMISSION',ack=False,cancel_pending=False)
                    self._risk(s,order,now)
                    if len(s['orders'])>=self.limits.max_orders:
                        terminal=next((k for k,o in s['orders'].items() if not o['leaves'] and not o['cancel_pending'] and not o.get('replace')),None)
                        if terminal is None:raise SafetyError('order capacity')
                        del s['orders'][terminal]
                    s['orders'][key]=order;s['highest_id']=ident;result=dict(order=order,epoch=s['epoch'])
                else:
                    o=s['orders'].get(key)
                    if not o or not o['leaves'] or o['state']=='UNKNOWN' or o.get('replace'):raise SafetyError('order not cancellable/replaceable')
                    if op=='cancel':
                        if o['cancel_pending']:raise SafetyError('duplicate cancellation')
                        o['cancel_pending']=True;o['state']='PENDING_CANCEL'
                    else:
                        replacement=dict(o,price=event['price'],quantity=event['quantity'],leaves=event['quantity'])
                        # Old and new exposures cannot be counted as independent orders,
                        # but reserve the worst price/quantity until the replace ACK.
                        if o['cancel_pending']:raise SafetyError('cancel/replace race')
                        candidate=dict(replacement,cross_price=min(o['price'],event['price']) if o['side']=='S' else max(o['price'],event['price']),quantity=max(o['leaves'],event['quantity']),leaves=max(o['leaves'],event['quantity']),price=max(o['price'],event['price']))
                        self._risk(s,candidate,now,key)
                        o['replace']=dict(price=event['price'],quantity=event['quantity'],filled_at_request=o['filled'])
                        o['reserved_price']=max(o['price'],event['price']);o['reserved_quantity']=max(o['leaves'],event['quantity']);o['state']='PENDING_REPLACEMENT'
                    result=dict(order=o,epoch=s['epoch'])
                s['rate'][bucket]+=1;self._count(s,op)
            elif op in ('ack','fill','cancel_ack','cancel_reduce','reject','expire','replace_ack','replace_reject','cancel_reject'):
                key=str(event['id']);o=s['orders'].get(key);duplicate=False
                # Execution identities outlive bounded in-memory terminal records.
                # Deduplicate before looking up a possibly recycled order slot.
                if op=='fill':
                    match=event['execution_id']
                    if not isinstance(match,str) or not 1<=len(match)<=64:raise SafetyError('execution identity required')
                    exec_key=canonical([event.get('session','local'),key,match]).decode()
                    payload=canonical(dict(id=key,quantity=checked(event['quantity']),price=checked(event['price'])))
                    prior=self.journal.db.execute('SELECT payload FROM executions WHERE key=?',(exec_key,)).fetchone()
                    if prior:
                        if prior[0]!=payload:raise SafetyError('changed duplicate execution')
                        if 'wire_sequence' not in event:return 'DUPLICATE'
                        duplicate=True;result='DUPLICATE'
                if o and o.get('replace') and op in ('cancel_ack','cancel_reduce','expire'):raise SafetyError('ambiguous cancel/replace outcome; reconciliation required')
                if duplicate:pass
                elif not o:
                    s.update(killed=True,armed=False,kill_reason='unknown exchange order');self._count(s,'unknown_reports')
                    result='UNKNOWN_ORDER'
                elif op=='fill':
                    quantity=checked(event['quantity']);price=checked(event['price']);match=event['execution_id']
                    if not isinstance(match,str) or not 1<=len(match)<=64:raise SafetyError('execution identity required')
                    exec_key=canonical([event.get('session','local'),key,match]).decode();payload=canonical(dict(id=key,quantity=quantity,price=price))
                    prior=self.journal.db.execute('SELECT payload FROM executions WHERE key=?',(exec_key,)).fetchone()
                    if prior:
                        if prior[0]!=payload:raise SafetyError('changed duplicate execution')
                        return 'DUPLICATE'
                    if not 0<quantity<=o['leaves'] or price<=0 or (o['side']=='B' and price>o['price']) or (o['side']=='S' and price<o['price']):raise SafetyError('invalid execution')
                    if s['counters'].get('executions',0)>=self.limits.max_executions:raise SafetyError('execution ledger capacity')
                    a=self._account(s,o['symbol'],o['strategy']);signed=quantity if o['side']=='B' else -quantity
                    position=a['position'];cost=a['cost'];closed=min(abs(position),quantity) if position*signed<0 else 0
                    allocated=abs(cost)*closed//abs(position) if closed else 0
                    realized=(price*closed-allocated)*(1 if position>0 else -1) if closed else 0
                    newpos=checked(position+signed)
                    if not closed:newcost=checked(cost+signed*price)
                    elif quantity<abs(position):newcost=checked(cost-(1 if position>0 else -1)*allocated)
                    elif quantity==abs(position):newcost=0
                    else:newcost=checked(newpos*price)
                    a.update(position=newpos,cost=newcost,cash=checked(a['cash']-signed*price),realized=checked(a['realized']+realized))
                    o['filled']=checked(o['filled']+quantity);o['filled_value']=checked(o.get('filled_value',0)+checked(quantity*price));o['leaves']-=quantity
                    if 'reserved_quantity' in o:o['reserved_quantity']=max(0,o['reserved_quantity']-quantity)
                    o['state']='FILLED' if not o['leaves'] else ('PENDING_CANCEL' if o['cancel_pending'] else 'PENDING_REPLACEMENT' if o.get('replace') else 'PARTIALLY_FILLED')
                    self.journal.db.execute('INSERT INTO executions VALUES(?,?)',(exec_key,payload));self._count(s,'executions')
                elif op=='cancel_reduce':
                    quantity=checked(event['quantity'])
                    if not 0<quantity<=o['leaves']:raise SafetyError('invalid cancellation decrement')
                    o['leaves']-=quantity;o['quantity']-=quantity
                    if not o['leaves']:o.update(state='CANCELLED',cancel_pending=False)
                    elif not o['cancel_pending']:o['state']='PARTIALLY_FILLED' if o['filled'] else 'LIVE'
                elif op=='ack':
                    o['ack']=True
                    if o['state'] in ('PENDING_SUBMISSION','UNKNOWN'):o['state']='LIVE'
                    self._count(s,'acknowledgements')
                elif op=='replace_ack':
                    pending=o.get('replace')
                    if not pending:raise SafetyError('unsolicited replacement')
                    leaves=pending['quantity']-(o['filled']-pending['filled_at_request'])
                    if leaves<0:raise SafetyError('replace fill race requires reconciliation')
                    o.update(price=pending['price'],leaves=leaves,quantity=o['filled']+leaves,state='LIVE' if leaves else 'FILLED')
                    for name in ('replace','reserved_quantity','reserved_price'):o.pop(name,None)
                elif op=='replace_reject':
                    if not o.get('replace'):raise SafetyError('unsolicited replace rejection')
                    for name in ('replace','reserved_quantity','reserved_price'):o.pop(name,None)
                    o['state']='PARTIALLY_FILLED' if o['filled'] else 'LIVE'
                elif op=='cancel_reject':
                    if not o['cancel_pending']:raise SafetyError('unsolicited cancel rejection')
                    o['cancel_pending']=False
                    o['state']='FILLED' if not o['leaves'] else 'PARTIALLY_FILLED' if o['filled'] else 'LIVE'
                else:
                    if op=='reject' and (o['filled'] or o['ack']):raise SafetyError('rejection after acceptance/fill')
                    o.update(leaves=0,cancel_pending=False,state={'cancel_ack':'CANCELLED','reject':'REJECTED','expire':'EXPIRED'}[op])
                    for name in ('replace','reserved_quantity','reserved_price'):o.pop(name,None)
            else:raise SafetyError('unsupported command')
            terminal=sorted((key for key,o in s['orders'].items() if not o['leaves'] and not o['cancel_pending'] and not o.get('replace')),key=int)
            for key in terminal[:-self.limits.terminal_history]:del s['orders'][key]
            pnl=checked(sum(checked(a['cash']+checked(a['position']*s['marks'][key.split(':',1)[1]])) for key,a in s['accounts'].items()))
            if pnl<=-self.limits.daily_loss:
                s.update(killed=True,armed=False,kill_reason='daily loss')
                for o in s['orders'].values():
                    if o['leaves']:o['cancel_pending']=True;o['state']='PENDING_CANCEL'
            self.invariants(s)
            try:
                seq=self.journal.append(event,s)
            except (OSError,sqlite3.Error,SafetyError):
                self.failed=True;raise
        self.journal.last_id=seq;self.state=s
        return result

    def invariants(self,s=None):
        s=s or self.state
        if len(s['orders'])>self.limits.max_orders or len(s['accounts'])>self.limits.max_instruments*self.limits.max_strategies:raise SafetyError('state capacity invariant')
        for key,o in s['orders'].items():
            if not 0<=o['filled']<=o['quantity'] or not 0<=o['leaves']<=max(o['quantity'],o.get('reserved_quantity',0)) or (o['state'] in TERMINAL and o['leaves']):raise SafetyError('order accounting invariant')
            if key!=str(o['id']):raise SafetyError('order identity invariant')
        for a in s['accounts'].values():
            for name in ('position','cost','cash','realized'):checked(a[name])
        return True

    @contextmanager
    def paused_submission(self):
        with self.journal.lock:self.pause_depth+=1;self.pause_submission.set()
        try:yield
        finally:
            with self.journal.lock:
                self.pause_depth-=1
                if not self.pause_depth:self.pause_submission.clear()

    def ready(self,now=None):
        now=time.monotonic_ns() if now is None else now;s=self.state
        return not self.failed and not self.stop_submission.is_set() and not self.pause_submission.is_set() and s['armed'] and not s['killed'] and s['reconciled'] and s['session']=='LIVE' and bool(s['market']) and all(m['state']=='LIVE' and 0<=now-m['time']<=self.limits.stale_ns for m in s['market'].values())

    def metrics(self):
        s=self.state;lines=[]
        for key,value in s['counters'].items():lines.append(f'pulse_{key}_total {value}')
        lines += [f'pulse_ready {int(self.ready())}',f'pulse_kill_switch {int(s["killed"] or self.stop_submission.is_set())}',f'pulse_unresolved_orders {sum(bool(o["leaves"]) for o in s["orders"].values())}',f'pulse_journal_events {s["event_id"]}',f'pulse_leader_epoch {s["epoch"]}']
        lines += [f'pulse_persistence_failed {int(self.failed)}',f'pulse_durability_full {int(self.journal.durability=="full")}',
                  'pulse_journal_backlog 0',f'pulse_order_records {len(s["orders"])}']
        for key,a in s['accounts'].items():
            strategy,symbol=key.split(':',1);label='symbol='+json.dumps(symbol)+',strategy='+json.dumps(strategy)
            mark=s['marks'][symbol]
            for metric,value in dict(position=a['position'],realized_pnl_ticks=a['realized'],unrealized_pnl_ticks=a['position']*mark-a['cost'],cash_ticks=a['cash']).items():
                lines.append('pulse_'+metric+'{'+label+'} '+str(value))
        lines.append('pulse_reserved_value_ticks '+str(sum(max(o['leaves'],o.get('reserved_quantity',0))*o.get('reserved_price',o['price']) for o in s['orders'].values())))
        for symbol,market in s['market'].items():
            lines.append('pulse_feed_state{symbol='+json.dumps(symbol)+',state='+json.dumps(market['state'])+'} 1')
        lines.append('pulse_session_state{state='+json.dumps(s['session'])+'} 1')
        lines += [f'pulse_cpu_seconds_total {time.process_time()}',f'pulse_peak_rss_bytes {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024}']
        for key,value in self.external_metrics.items():
            if key.replace('_','').isalnum() and type(value) in (int,float):lines.append('pulse_'+key+' '+str(value))
        return '\n'.join(lines)+'\n'

    def close(self):
        # A route holds this same lock through venue execution/commit. Revoke
        # admission immediately, then wait for it before releasing ownership.
        self.stop_submission.set()
        with self.journal.lock:
            if self.closed:return
            self.closed=True;self.failed=True
            try:self.journal.close()
            finally:fcntl.flock(self.fence_fd,fcntl.LOCK_UN);os.close(self.fence_fd)

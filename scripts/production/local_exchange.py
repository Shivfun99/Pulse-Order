"""Local conformance adapter over the existing native C++ matching/book engine.

No socket can connect to an external exchange. Pipes carry native simulation
commands; Soup/OUCH wire frames are exercised byte for byte above those pipes.
"""
import json
import os
from pathlib import Path
import hashlib
import selectors
import struct
import subprocess
import threading
import time
from .protocols import ProtocolError, SoupStream, ascii_field, ouch_decode, soup_encode
from .runtime import SafetyError,Journal


class Native:
    def __init__(self,binary,state_directory=None,timeout=5):
        if not 0 < timeout <= 60:raise SafetyError('native timeout bound')
        self.timeout=timeout;self.failed=False
        command=[str(binary)];self.state_directory=Path(state_directory).resolve() if state_directory is not None else None
        if state_directory is not None:
            directory=Path(state_directory);directory.mkdir(mode=0o700,parents=True,exist_ok=True);command+=['--state-dir',str(directory.resolve())]
        self.process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
        self.lock=threading.Lock()
    def request(self,command):
        with self.lock:
            if self.failed:raise SafetyError('native transport halted')
            if len(command)>4000 or '\n' in command:raise SafetyError('native command bound')
            result=bytearray()
            selector=selectors.DefaultSelector()
            try:
                selector.register(self.process.stdout,selectors.EVENT_READ)
                self.process.stdin.write(command.encode()+b'\n');self.process.stdin.flush()
                deadline=time.monotonic()+self.timeout
                while len(result)<65536:
                    remaining=deadline-time.monotonic()
                    if remaining<=0 or not selector.select(remaining):raise SafetyError('native simulation timeout')
                    chunk=os.read(self.process.stdout.fileno(),65536-len(result))
                    if not chunk:raise SafetyError('native process disconnected')
                    result+=chunk
                    newline=result.find(b'\n')
                    if newline>=0:
                        # The RPC has one serialized outstanding request. Extra
                        # bytes are a protocol violation, never another reply.
                        if newline!=len(result)-1:raise SafetyError('unsolicited native response bytes')
                        decoded=json.loads(result[:-1])
                        if not isinstance(decoded,dict):raise SafetyError('native response object required')
                        return decoded
                raise SafetyError('native response ceiling')
            except Exception:
                self.failed=True
                raise
            finally:selector.close()
    def close(self):
        if self.process.stdin.closed:return
        self.process.stdin.close()
        try:self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:self.process.kill();self.process.wait()
        diagnostics=self.process.stderr.read(4096).decode(errors='replace')
        self.process.stdout.close();self.process.stderr.close()
        if self.process.returncode:raise SafetyError('native subprocess failed ('+str(self.process.returncode)+'): '+diagnostics)


class LocalExchange:
    def __init__(self,native,session=b'LOCAL00001',user='local',password='simulation',capacity=32768,authority=None,journal_directory=None):
        self.native=native;self.session=session;self.user=user;self.password=password
        self.capacity=capacity;self.stream=SoupStream();self.live=False;self.tokens={};self.history=[];self.highest_epoch=0
        self.sequence=1;self.order_number=0;self.match=0;self.stocks={};self.authority=authority;self.failed=False
        self.store=Journal(journal_directory) if journal_directory is not None else None
        if self.store:
            state=self.store.load()
            if state and (state.get('role')!='venue' or state.get('session')!=session.hex() or state.get('capacity')!=capacity):raise SafetyError('venue recovery configuration mismatch')
            for _,_,payload,_ in self.store.db.execute('SELECT * FROM events ORDER BY id'):
                event=json.loads(payload)
                if event['op']=='seed':self.seed(event['symbol'],event['side'],event['price'],event['quantity'],persist=False)
                elif event['op']=='wire':
                    messages=self._order(bytes.fromhex(event['payload']))
                    if [m.hex() for m in messages]!=event['responses']:raise SafetyError('venue deterministic replay differs')
                    self.history+=messages;self.highest_epoch=max(self.highest_epoch,event['epoch'])
                else:raise SafetyError('unsupported venue journal event')


    def disconnect(self):self.live=False;self.stream=SoupStream()

    def seed(self,symbol,side,price,quantity,persist=True):
        if any(r.get('owned',True) for r in self.tokens.values()):raise SafetyError('seed only before client routing')
        stock=ascii_field(symbol,8)
        if stock not in self.stocks:
            if len(self.stocks)>=64:raise SafetyError('exchange symbol capacity')
            self.stocks[stock]=77+len(self.stocks)
        self.order_number+=1;token=ascii_field('S'+str(self.order_number),14)
        self.tokens[token]=dict(token=token,native_id=self.order_number,stock=stock,owned=False,side=side.encode(),quantity=quantity,filled=0,leaves=quantity)
        result=self.native.request(f'N {self.order_number} {side} L {price} {quantity} {self.stocks[stock]}')
        if persist:self._persist(dict(op='seed',symbol=symbol,side=side,price=price,quantity=quantity))
        return result

    def _persist(self,event):
        if self.store is None:return
        try:
            with self.store.transaction():
                seq=self.store.append(event,dict(role='venue',session=self.session.hex(),capacity=self.capacity))
            self.store.last_id=seq
        except BaseException:
            self.failed=True;self.live=False;self.native.close();raise

    def reconciliation(self):
        orders={};positions={}
        for token,record in self.tokens.items():
            if not record.get('owned',True):continue
            key=str(int(token.strip()));symbol=record['stock'].rstrip().decode('ascii')
            if record['leaves']:orders[key]=dict(leaves=record['leaves'],filled=record['filled'])
            positions[symbol]=positions.get(symbol,0)+record['filled']*(1 if record['side']==b'B' else -1)
        return orders,positions

    def close(self):
        if self.store:self.store.close()

    def receive(self,wire,epoch=0):
        if self.failed:raise SafetyError('venue halted after persistence failure')
        output=[]
        for kind,payload in self.stream.feed(wire):
            if kind==ord('L'):
                if self.live:raise ProtocolError('duplicate login')
                if payload[:6].rstrip().lower()!=self.user.encode().lower() or payload[6:16].rstrip().lower()!=self.password.encode().lower():
                    output.append(soup_encode(ord('J'),b'A'));continue
                try:requested=int(payload[26:46].strip())
                except ValueError as error:raise ProtocolError('requested sequence') from error
                if payload[16:26].strip() and payload[16:26]!=self.session or not 1<=requested<=len(self.history)+1:
                    output.append(soup_encode(ord('J'),b'S'));continue
                self.live=True
                output.append(soup_encode(ord('A'),self.session+ascii_field(requested,20,True)))
                output += [soup_encode(ord('S'),m) for m in self.history[requested-1:]]
            elif kind==ord('O'):
                if not self.live:raise ProtocolError('logout outside session')
                self.live=False;output.append(soup_encode(ord('Z')))
            elif kind==ord('R'):
                if not self.live:raise ProtocolError('heartbeat outside session')
                output.append(soup_encode(ord('H')))
            elif kind==ord('U'):
                if not self.live:raise ProtocolError('order outside session')
                if self.authority is not None and not self.authority(epoch,payload):raise SafetyError('order routing authority denied')
                if epoch<self.highest_epoch:raise SafetyError('stale leader transport fence')
                self.highest_epoch=epoch
                reserve=1 if payload[:1]==b'X' else 772
                if len(self.history)+reserve>self.capacity or (payload[:1]==b'O' and len(self.tokens)>=self.capacity):raise SafetyError('exchange capacity before mutation')
                messages=self._order(payload)
                if len(self.history)+len(messages)>self.capacity:raise SafetyError('exchange replay history capacity')
                self._persist(dict(op='wire',payload=payload.hex(),responses=[m.hex() for m in messages],epoch=epoch))
                self.history+=messages
                output += [soup_encode(ord('S'),m) for m in messages]
            else:raise ProtocolError('unexpected client packet')
        return b''.join(output)

    def _order(self,payload):
        message=ouch_decode(payload);token=message['token'];kind=message['type']
        if kind=='O':
            if token in self.tokens:return []  # Benign day-unique token retry.
            if message['side'] not in (b'B',b'S') or payload[40:43]!=b'YPN' or payload[43:47]!=bytes(4) or payload[47:48]!=b'N' or message['tif']!=99998:
                return [b'J'+bytes(8)+token+b'X']
            if message['price']>=2_000_000_000 or not message['price']:
                return [b'J'+bytes(8)+token+b'X']
            self.order_number+=1
            stock=message['stock']
            if stock not in self.stocks:
                if len(self.stocks)>=64:raise SafetyError('exchange instrument capacity')
                self.stocks[stock]=77+len(self.stocks)
            record=dict(message,native_id=self.order_number,owned=True,filled=0,leaves=message['quantity'])
            self.tokens[token]=record
            reports=self.native.request(f'N {self.order_number} {message["side"].decode()} L {message["price"]} {message["quantity"]} {self.stocks[stock]}')['reports']
            output=[]
            for report in reports:
                record=next((r for r in self.tokens.values() if r['native_id']==report['id']),None)
                if record is None:raise SafetyError('unknown native venue identity')
                tok=record['token'];rtype=report['kind']
                if rtype==1:record['filled']+=report['quantity'];record['leaves']-=report['quantity']
                elif rtype in (2,4):record['leaves']=0
                if not record.get('owned',True):continue
                if rtype==0:
                    raw=b'A'+bytes(8)+tok+record['side']+struct.pack('!I8sII',record['quantity'],record['stock'],record['price'],record['tif'])+b'    Y'+struct.pack('!Q',record['native_id'])+b'PN'+bytes(4)+b'NL0'
                elif rtype==1:
                    # Both sides of a match share a match ID; dedup identity includes token.
                    if report['id']==self.order_number:self.match+=1
                    raw=b'E'+bytes(8)+tok+struct.pack('!IIcQ',report['quantity'],report['price'],b'R',self.match)
                elif rtype==4:raw=b'J'+bytes(8)+tok+b'Z'
                else:raw=b'C'+bytes(8)+tok+struct.pack('!I',report['quantity'])+b'Z'
                ouch_decode(raw,'out');output.append(raw)
            return output
        if kind=='X':
            if token not in self.tokens:return []
            if message['remaining']!=0:raise ProtocolError('local adapter supports full cancel only')
            record=self.tokens[token];reports=self.native.request(f'C {record["native_id"]}')['reports']
            for report in reports:
                if report['kind']==2:record['leaves']-=report['quantity']
            return [b'C'+bytes(8)+token+struct.pack('!I',r['quantity'])+b'U' for r in reports if r['kind']==2]
        raise ProtocolError('OUCH operation not routed by this local subset')


def apply_ouch_report(engine,data,now,sequence=None,session='local'):
    try:
        report=ouch_decode(data,'out');kind=report['type']
        if kind not in ('A','E','C','J','I'):raise ProtocolError('unsupported order lifecycle message')
        try:ident=int(data[9:23].strip())
        except ValueError as error:raise ProtocolError('local numeric client token') from error
        event=dict(id=ident,now=now)
        if sequence is not None:event.update(wire_sequence=sequence,wire_session=session,wire_digest=hashlib.sha256(data).hexdigest())
        if kind=='E':
            quantity,price=struct.unpack_from('!II',data,23)
            event.update(op='fill',quantity=quantity,price=price,execution_id=str(int.from_bytes(data[32:40],'big')),session=session)
        elif kind=='C':event.update(op='cancel_reduce',quantity=int.from_bytes(data[23:27],'big'))
        elif kind=='A':
            order=engine.state['orders'].get(str(ident))
            if not order:raise ProtocolError('ACK for unknown local order')
            side=b'B' if order['side']=='B' else b'S';quantity=int.from_bytes(data[24:28],'big');price=int.from_bytes(data[36:40],'big')
            if data[23:24]!=side or quantity!=order['quantity'] or data[28:36].rstrip().decode('ascii')!=order['symbol'] or (side==b'B' and price>order['price']) or (side==b'S' and price<order['price']) or data[64] not in b'LD':
                raise ProtocolError('ACK fields exceed local order profile')
            # Dead-on-arrival is a single atomic cancellation effect, not live.
            if data[64]==ord('D'):event.update(op='cancel_reduce',quantity=order['leaves'])
            else:event['op']='ack'
        else:event['op']={'J':'reject','I':'cancel_reject'}[kind]
        return engine.command(event)
    except (ProtocolError,SafetyError,ValueError,KeyError,UnicodeError):
        if not engine.failed:engine.command(dict(op='kill',reason='invalid exchange report',now=now))
        raise

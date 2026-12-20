"""Local-only durable order admission -> OUCH/Soup -> native venue -> ledger.

The route lock serializes transport, while the kill barrier is set before waiting
for that lock. Requests authorized before a kill may finish; their leaves remain
reserved and are canceled. No exchange socket or credentials are supported.
"""
import threading
import time
from .protocols import SoupClient,SoupStream,ascii_field,ouch_enter,soup_encode
from .local_exchange import LocalExchange,apply_ouch_report
from .runtime import SafetyError


class Gateway:
    def __init__(self,engine,native):
        self.engine=engine;self.native=native;self.lock=threading.RLock()
        self.exchange=LocalExchange(native,authority=self._authority,journal_directory=engine.journal.directory/'venue')
        self.client=SoupClient(sequence=engine.state.get('wire_next',1))
        self.unsent=set();self.connected=False
        self.connect()

    def _exchange(self,*args):
        try:
            # Keep original authority fenced until an authorized native request
            # and its venue commit finish, including concurrent Engine.close().
            with self.engine.journal.lock:
                if self.engine.closed:raise SafetyError('routing authority closed')
                return self.exchange.receive(*args)
        except Exception:
            self.engine.stop_submission.set();self.connected=False
            if not self.engine.failed:self.engine.command(dict(op='kill',reason='exchange transport/protocol failure'))
            raise

    def _authority(self,epoch,payload):
        return epoch==self.engine.state['epoch'] and not self.engine.closed and not self.engine.failed and (payload[:1]==b'X' or self.engine.ready())

    def connect(self):
        with self.lock:
            if self.connected:self.exchange.disconnect();self.client.state='RECOVERING'
            response=self._exchange(self.client.login('local','simulation',time.monotonic_ns()))
            self._receive(response);self.connected=True

    def _receive(self,response):
        try:self._receive_impl(response)
        except Exception:
            self.engine.stop_submission.set()
            if not self.engine.failed:self.engine.command(dict(op='kill',reason='invalid Soup/OUCH response'))
            raise

    def _receive_impl(self,response):
        for kind,payload in SoupStream().feed(response):
            decoded=self.client.receive(kind,payload,time.monotonic_ns())
            if decoded:
                sequence,report=decoded
                apply_ouch_report(self.engine,report,time.monotonic_ns(),sequence,self.client.session.hex())

    def submit(self,ident,symbol,side,quantity,price,strategy=0):
        payload=ouch_enter(str(ident),side.encode(),quantity,symbol,price)
        with self.lock:
            self.engine.command(dict(op='submit',id=ident,symbol=symbol,side=side,quantity=quantity,price=price,strategy=strategy))
            token=ascii_field(ident,14);self.unsent.add(str(ident))
            if not self.engine.ready():raise SafetyError('kill/staleness before routing; unsent intent remains reserved')
            response=self._exchange(soup_encode(ord('U'),payload),self.engine.state['epoch'])
            self.unsent.discard(str(ident));self._receive(response)

    def cancel(self,ident):
        with self.lock:
            self.engine.command(dict(op='cancel',id=ident))
            self._cancel_existing(str(ident))

    def _cancel_existing(self,key):
        if key in self.unsent:
            self.engine.command(dict(op='cancel_ack',id=int(key)))
            self.unsent.remove(key);return
        payload=b'X'+ascii_field(key,14)+bytes(4)
        self._receive(self._exchange(soup_encode(ord('U'),payload),self.engine.state['epoch']))

    def kill(self,reason='operator'):
        self.engine.stop_submission.set()
        with self.lock:
            unresolved=self.engine.command(dict(op='kill',reason=reason))
            for key in unresolved:self._cancel_existing(key)
            return [key for key,o in self.engine.state['orders'].items() if o['leaves'] or o.get('replace')]

    def reconcile(self):
        with self.lock:
            orders,positions=self.exchange.reconciliation()
            # Only a durably restored local venue can prove an unacknowledged,
            # unexecuted intention absent; no resend is attempted.
            for key,order in self.engine.state['orders'].copy().items():
                if order['leaves'] and key not in orders and not order['ack'] and not order['filled']:
                    self.engine.command(dict(op='reject',id=int(key),reason='authoritative_local_venue_not_found'))
            expected={}
            for key,account in self.engine.state['accounts'].items():
                symbol=key.split(':',1)[1];expected[symbol]=expected.get(symbol,0)+account['position']
            if {k:v for k,v in positions.items() if v}!={k:v for k,v in expected.items() if v}:
                raise SafetyError('venue/client position discrepancy')
            self.engine.command(dict(op='reconcile',orders=orders,positions={k:a['position'] for k,a in self.engine.state['accounts'].items()}))

    def close(self):self.exchange.close()

    def disconnect(self):
        self.engine.stop_submission.set();self.connected=False;self.exchange.disconnect();self.client.state='RECOVERING'

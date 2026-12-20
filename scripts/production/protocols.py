"""Bounded local protocol codecs. Versions are configuration, never guessed on wire.

Sources: Nasdaq MoldUDP64 V1.00, SoupBinTCP 3.00, OUCH 4.2 (October 2025).
Only the documented continuous displayed-limit OUCH subset is routed locally.
"""
from dataclasses import dataclass
import struct


class ProtocolError(ValueError):
    pass


def uint(value, bits=64):
    if type(value) is not int or not 0 <= value < 1 << bits:
        raise ProtocolError('integer outside wire range')
    return value


def ascii_field(value, size, numeric=False):
    raw = str(value).encode('ascii')
    if len(raw) > size or any(c < 32 or c > 126 for c in raw):
        raise ProtocolError('invalid fixed ASCII field')
    return raw.rjust(size, b' ') if numeric else raw.ljust(size, b' ')


@dataclass(frozen=True)
class MoldPacket:
    session: bytes
    sequence: int
    messages: tuple
    end: bool = False


def mold_decode(data):
    if not 20 <= len(data) <= 65507:
        raise ProtocolError('Mold datagram length')
    session, seq, count = struct.unpack_from('!10sQH', data)
    if not seq or any(c < 32 or c > 126 for c in session):
        raise ProtocolError('Mold session/sequence')
    if count in (0, 65535):
        if len(data) != 20:
            raise ProtocolError('heartbeat/end payload')
        return MoldPacket(session, seq, (), count == 65535)
    if seq + count >= 1 << 64:
        raise ProtocolError('Mold sequence overflow')
    offset, messages = 20, []
    for _ in range(count):
        if offset + 2 > len(data):
            raise ProtocolError('truncated message length')
        size = struct.unpack_from('!H', data, offset)[0]
        offset += 2
        if offset + size > len(data):
            raise ProtocolError('truncated message')
        messages.append(data[offset:offset+size]); offset += size
    if offset != len(data):
        raise ProtocolError('trailing datagram bytes')
    return MoldPacket(session, seq, tuple(messages))


def mold_encode(session, sequence, messages=(), end=False):
    if len(session) != 10 or len(messages) > 65534 or (end and messages):
        raise ProtocolError('Mold encoding bounds')
    uint(sequence)
    result = struct.pack('!10sQH', session, sequence, 65535 if end else len(messages))
    for message in messages:
        uint(len(message), 16)
        result += struct.pack('!H', len(message)) + message
    mold_decode(result)
    return result


def mold_request(session, sequence, count):
    if len(session) != 10 or not 1 <= count <= 65534 or not sequence:
        raise ProtocolError('invalid retransmission request')
    return struct.pack('!10sQH', session, uint(sequence), count)


def soup_encode(kind, payload=b''):
    if kind not in b'+AJSHZLURO' or not 1 <= len(payload)+1 <= 65535:
        raise ProtocolError('Soup packet type/length')
    return struct.pack('!HB', len(payload)+1, kind) + payload


class SoupStream:
    def __init__(self, capacity=65537):
        self.buffer = bytearray(); self.capacity = capacity

    def feed(self, data):
        # Consume incrementally, bounding residual storage even for concatenated input.
        if len(data)>1048576:raise ProtocolError('Soup read batch ceiling')
        packets = []
        for byte in data:
            if len(self.buffer) >= self.capacity:
                raise ProtocolError('Soup buffer capacity')
            self.buffer.append(byte)
            if len(self.buffer) < 2:
                continue
            length = int.from_bytes(self.buffer[:2], 'big')
            if not length or length+2 > self.capacity:
                raise ProtocolError('Soup invalid frame length')
            if len(self.buffer) == length+2:
                kind, payload = self.buffer[2], bytes(self.buffer[3:])
                self.buffer.clear()
                expected = {ord('A'):30, ord('J'):1, ord('H'):0, ord('Z'):0,
                            ord('L'):46, ord('R'):0, ord('O'):0}
                if kind not in b'+AJSHZLURO' or (kind in expected and len(payload) != expected[kind]):
                    raise ProtocolError('Soup packet shape')
                if len(packets)>=4096:raise ProtocolError('Soup packet batch capacity')
                packets.append((kind, payload))
        return packets

    def eof(self):
        if self.buffer:
            raise ProtocolError('truncated Soup stream')


class SoupClient:
    def __init__(self, session=b' '*10, sequence=1):
        self.session, self.sequence = session, uint(sequence)
        self.state = 'DISCONNECTED'; self.last_rx = self.last_tx = 0

    def login(self, user, password, now):
        if self.state not in ('DISCONNECTED','RECOVERING'):
            raise ProtocolError('unexpected login')
        self.state = 'LOGIN_PENDING'; self.last_tx = now
        return soup_encode(ord('L'), ascii_field(user,6)+ascii_field(password,10)+self.session+ascii_field(self.sequence,20,True))

    def receive(self, kind, payload, now):
        if kind == ord('+'):
            return None
        if kind == ord('A'):
            if self.state != 'LOGIN_PENDING' or len(payload) != 30:
                raise ProtocolError('unexpected login acceptance')
            session = payload[:10]
            try: seq = int(payload[10:].decode('ascii').strip())
            except (ValueError,UnicodeError) as error: raise ProtocolError('bad Soup sequence') from error
            if seq != self.sequence or (self.session.strip() and session != self.session):
                raise ProtocolError('Soup recovery sequence/session mismatch')
            self.session = session; self.state = 'LIVE'
        elif kind == ord('J'):
            if self.state != 'LOGIN_PENDING' or payload not in (b'A',b'S'):
                raise ProtocolError('unexpected rejection')
            self.state = 'DISCONNECTED'
        elif kind in (ord('H'),ord('S'),ord('Z')):
            if self.state != 'LIVE' or (kind != ord('S') and payload):
                raise ProtocolError('data/heartbeat outside live session')
            if kind == ord('Z'): self.state = 'ENDED'
            if kind == ord('S'):
                sequence = self.sequence
                self.sequence = uint(sequence+1)
                self.last_rx = now
                return sequence, payload
        else:
            raise ProtocolError('unexpected server packet')
        self.last_rx = now
        return None

    def tick(self, now, timeout=15_000_000_000):
        if self.state == 'LIVE' and now-self.last_rx >= timeout:
            self.state = 'RECOVERING'; return None
        if self.state == 'LIVE' and now-self.last_tx >= 1_000_000_000:
            self.last_tx = now; return soup_encode(ord('R'))
        return None


# Exact base sizes. Optional customer type is accepted on Enter; unsupported
# routing attributes are rejected by the local exchange adapter, not ignored.
OUCH_IN = {ord('O'):(48,49), ord('U'):(47,), ord('X'):(19,), ord('M'):(20,)}
OUCH_OUT = {ord('S'):(10,),ord('A'):(66,),ord('U'):(80,),ord('C'):(28,),
            ord('D'):(38,),ord('E'):(40,),ord('B'):(32,),ord('J'):(24,),
            ord('P'):(23,),ord('I'):(23,),ord('T'):(36,),ord('M'):(28,)}


def ouch_decode(data, direction='in', version='4.2'):
    if version != '4.2' or direction not in ('in','out') or not data:
        raise ProtocolError('unsupported OUCH configuration')
    table = OUCH_IN if direction == 'in' else OUCH_OUT
    if data[0] not in table or len(data) not in table[data[0]]:
        raise ProtocolError('unsupported/malformed OUCH message')
    result = dict(type=chr(data[0]), raw=data)
    if direction == 'out':
        result['timestamp'] = int.from_bytes(data[1:9],'big')
        if result['timestamp'] >= 86400000000000:
            raise ProtocolError('OUCH timestamp outside day')
        return result
    token = data[1:15]
    if not token.strip() or any(c not in b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 ' for c in token):
        raise ProtocolError('OUCH token')
    result['token'] = token
    if data[0] == ord('O'):
        side,qty,stock,price,tif = struct.unpack_from('!cI8sII',data,15)
        if side not in (b'B',b'S',b'T',b'E') or not 0 < qty < 1000000 or any(c<32 or c>126 for c in stock):
            raise ProtocolError('OUCH order fields')
        result.update(side=side,quantity=qty,stock=stock,price=price,tif=tif)
    elif data[0] == ord('X'):
        result['remaining'] = int.from_bytes(data[15:19],'big')
    elif data[0] == ord('U'):
        replacement = data[15:29]
        if not replacement.strip() or replacement == token or any(c not in b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 ' for c in replacement):
            raise ProtocolError('OUCH replacement token')
        result.update(replacement=replacement,quantity=int.from_bytes(data[29:33],'big'),price=int.from_bytes(data[33:37],'big'),tif=int.from_bytes(data[37:41],'big'))
        if not 0 < result['quantity'] < 1000000:
            raise ProtocolError('OUCH replacement quantity')
    elif data[15] not in b'BSTE' or not 0 < int.from_bytes(data[16:20],'big') < 1000000:
        raise ProtocolError('OUCH modify fields')
    return result


def ouch_enter(token, side, quantity, stock, price, tif=99998):
    raw=b'O'+ascii_field(token,14)+side+struct.pack('!I8sII',uint(quantity,32),ascii_field(stock,8),uint(price,32),uint(tif,32))
    raw+=b'    YPN'+struct.pack('!I',0)+b'N'
    ouch_decode(raw)
    return raw

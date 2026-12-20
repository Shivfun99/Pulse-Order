"""Owner-authenticated Unix HTTP control endpoint; no Internet listener."""
import argparse
import json
import os
from pathlib import Path
import socket
import socketserver
import struct
import time
from http.server import BaseHTTPRequestHandler
from .runtime import Engine,Limits,SafetyError,canonical


def load_configuration(path):
    value=json.loads(Path(path).read_bytes())
    allowed={'schema_version','mode','state_directory','control_socket','durability','limits'}
    if not isinstance(value,dict) or set(value)-allowed or value.get('schema_version')!=1 or value.get('mode')!='simulation':
        raise SafetyError('only schema 1 simulation configuration is supported')
    if not isinstance(value.get('limits',{}),dict):raise SafetyError('limits must be an object')
    try:limits=Limits(**value.get('limits',{}))
    except TypeError as error:raise SafetyError('unknown risk limit') from error
    for key in ('state_directory','control_socket'):
        if not isinstance(value.get(key),str) or not Path(value[key]).is_absolute():raise SafetyError('absolute state/socket paths required')
    if Path(value['control_socket']).parent.resolve()!=Path(value['state_directory']).resolve():raise SafetyError('socket must be inside private state directory')
    if value.get('durability','full') not in ('full','normal'):raise SafetyError('durability policy')
    return value,limits


class ControlServer(socketserver.UnixStreamServer):
    allow_reuse_address=False
    request_queue_size=8
    def __init__(self,path,engine):
        path=Path(path)
        if path.parent.resolve()!=engine.journal.directory.resolve() or path.exists():raise SafetyError('control socket ownership/path conflict')
        self.engine=engine;self.socket_path=path
        super().__init__(str(path),ControlHandler)
        os.chmod(path,0o600)
        self.identity=path.stat().st_ino
    def server_close(self):
        super().server_close()
        if self.socket_path.exists() and self.socket_path.stat().st_ino==self.identity:self.socket_path.unlink()


class ControlHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(2)
        super().setup()
    def log_message(self,*_):pass  # No credentials, positions or request bodies in access logs.
    def address_string(self):return 'local-owner'
    def _owner(self):
        _,uid,_=struct.unpack('3i',self.request.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        return uid==os.getuid()
    def _reply(self,status,body,kind='application/json'):
        if not isinstance(body,bytes):body=canonical(body)
        self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    def do_GET(self):
        if not self._owner():return self._reply(403,dict(error='owner required'))
        engine=self.server.engine
        if self.path=='/metrics':return self._reply(200,engine.metrics().encode(),'text/plain; version=0.0.4')
        with engine.journal.lock:
            if self.path=='/livez':return self._reply(200,dict(alive=True,failed=engine.failed))
            if self.path=='/readyz':return self._reply(200 if engine.ready() else 503,dict(ready=engine.ready()))
            if self.path=='/state':return self._reply(200,dict(event_id=engine.state['event_id'],epoch=engine.state['epoch'],killed=engine.state['killed'],unresolved=[key for key,o in engine.state['orders'].items() if o['leaves']]))
        return self._reply(404,dict(error='unknown endpoint'))
    def do_POST(self):
        if not self._owner():return self._reply(403,dict(error='owner required'))
        if self.path!='/control':return self._reply(404,dict(error='unknown endpoint'))
        try:
            if self.headers.get('Transfer-Encoding'):raise SafetyError('chunked controls unsupported')
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=65536:raise SafetyError('control size')
            body=self.rfile.read(length)
            if len(body)!=length:raise SafetyError('truncated control')
            event=json.loads(body)
            if not isinstance(event,dict) or event.get('op') not in ('kill','reconcile','rearm'):raise SafetyError('control operation not permitted')
            if event['op']=='rearm':event['authorization']='local-operator'
            result=self.server.engine.command(event)
            self._reply(200,dict(result=result))
        except (ValueError,KeyError,TypeError,SafetyError,OSError) as error:self._reply(409,dict(error=type(error).__name__))


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--config',type=Path,required=True);args=parser.parse_args()
    config,limits=load_configuration(args.config)
    engine=Engine(config['state_directory'],limits,config.get('durability','full'))
    try:
        with ControlServer(config['control_socket'],engine) as server:
            print(json.dumps(dict(event='started',mode='simulation',state='HALTED_UNTIL_RECONCILED')),flush=True)
            try:server.serve_forever(poll_interval=.1)
            except KeyboardInterrupt:pass
            engine.command(dict(op='kill',reason='shutdown'))
            print(json.dumps(dict(event='shutdown',unresolved=[k for k,o in engine.state['orders'].items() if o['leaves']])),flush=True)
    finally:engine.close()


if __name__=='__main__':main()

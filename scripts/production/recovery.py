"""Coordinated, bounded local recovery bundle; publication never replaces a target."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import zipfile
from .runtime import Journal,Limits,SafetyError,canonical


def publish_new(source,target):
    # Linux atomic no-replace publication protects an existing state directory.
    libc=ctypes.CDLL(None,use_errno=True)
    if not hasattr(libc,'renameat2'):raise SafetyError('atomic no-replace restore unavailable')
    call=libc.renameat2;call.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint];call.restype=ctypes.c_int
    if call(-100,os.fsencode(source),-100,os.fsencode(target),1):raise OSError(ctypes.get_errno(),'restore target publication refused')


def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block:=stream.read(1024*1024):digest.update(block)
    return digest.hexdigest()


def export_bundle(session,target):
    target=Path(target)
    if target.parent.resolve()!=session.engine.journal.directory.resolve():raise SafetyError('bundle must remain in private client state directory')
    with session.lock,session.gateway.lock,session.engine.paused_submission():
        temporary=None
        try:
            session.checkpoint()
            # The gateway lock holds order/report transport stable across all
            # three component images. Engine startup always gates a restored copy.
            client=session.engine.journal.directory/'client.snapshot'
            venue=session.gateway.exchange.store.directory/'venue.snapshot'
            session.gateway.exchange.store.snapshot(venue);session.engine.journal.snapshot(client)
            native=session.native.state_directory/'book.snapshot'
            files={'client.snapshot':client,'venue.snapshot':venue,'book.snapshot':native}
            manifest=dict(version=1,files={name:dict(bytes=path.stat().st_size,sha256=sha(path)) for name,path in files.items()})
            fd,temporary=tempfile.mkstemp(dir=target.parent,prefix='.recovery-');os.close(fd)
            with zipfile.ZipFile(temporary,'w',compression=zipfile.ZIP_STORED) as archive:
                archive.writestr('manifest.json',canonical(manifest))
                for name,path in files.items():archive.write(path,name)
            with open(temporary,'rb') as stream:os.fsync(stream.fileno())
            os.replace(temporary,target);temporary=None
            fd=os.open(target.parent,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(fd)
            finally:os.close(fd)
            return manifest
        finally:
            if temporary:Path(temporary).unlink(missing_ok=True)


def restore_bundle(bundle,target,max_bytes=3*1024*1024*1024):
    target=Path(target)
    if target.exists() or target.is_symlink():raise SafetyError('restore target already exists')
    if Path(bundle).stat().st_size>max_bytes:raise SafetyError('bundle size limit')
    expected={'manifest.json','client.snapshot','venue.snapshot','book.snapshot'}
    with tempfile.TemporaryDirectory(dir=target.parent,prefix='.pulse-restore-') as temporary:
        scratch=Path(temporary)
        with zipfile.ZipFile(bundle) as archive:
            names=archive.namelist()
            if set(names)!=expected or len(names)!=4:raise SafetyError('bundle members')
            for info in archive.infolist():
                limit=4096 if info.filename=='manifest.json' else 128*1024*1024 if info.filename=='book.snapshot' else 1024*1024*1024+32
                if info.compress_type!=zipfile.ZIP_STORED or info.file_size>limit:raise SafetyError('bundle compression/member limit')
            manifest=json.loads(archive.read('manifest.json'))
            if manifest.get('version')!=1 or set(manifest.get('files',{}))!=expected-{'manifest.json'}:raise SafetyError('bundle version/manifest')
            for name in expected-{'manifest.json'}:
                path=scratch/name
                with archive.open(name) as source,path.open('wb') as output:shutil.copyfileobj(source,output,1024*1024)
                entry=manifest['files'][name]
                if path.stat().st_size!=entry['bytes'] or sha(path)!=entry['sha256']:raise SafetyError('bundle component checksum/length')
        restored=scratch/'restored'
        for name,directory in (('client.snapshot',restored),('venue.snapshot',restored/'venue')):
            _,blob=Journal.snapshot_bytes(scratch/name)
            raw=scratch/(name+'.sqlite3');raw.write_bytes(blob)
            connection=sqlite3.connect(raw)
            try:
                connection.execute('PRAGMA trusted_schema=OFF')
                config=json.loads(connection.execute('SELECT payload FROM config').fetchone()[0])
            finally:connection.close()
            Journal.restore(scratch/name,directory,Limits(**config['limits']),config['durability'])
        native=restored/'native';native.mkdir(mode=0o700)
        shutil.copyfile(scratch/'book.snapshot',native/'book.snapshot');os.chmod(native/'book.snapshot',0o600)
        connection=sqlite3.connect(restored/'journal.sqlite3')
        try:state=json.loads(connection.execute('SELECT payload FROM state').fetchone()[0])
        finally:connection.close()
        if state['book_checkpoint']['file_sha256']!=sha(native/'book.snapshot'):raise SafetyError('client/native checkpoint mismatch')
        publish_new(restored,target)
        fd=os.open(target.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
        return manifest

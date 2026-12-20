"""Local shared-storage standby with a bounded, CRC-verified event-stream mirror.

Promotion always reopens the authoritative journal under its original OS fence.
The mirror is diagnostic, not a quorum or an independent disk-loss authority.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import time
from urllib.parse import quote
import zlib
from .runtime import Engine,Limits,SafetyError,canonical


class Standby:
    def __init__(self,source,replica,timeout_ns=15_000_000_000):
        self.source=Path(source).resolve();self.replica=Path(replica).resolve()
        if self.source==self.replica or not self.source.is_dir():raise SafetyError('standby source/path')
        info=self.source.stat()
        if info.st_uid!=os.getuid() or info.st_mode&0o077 or not 0<timeout_ns<=3600000000000:raise SafetyError('standby ownership/timeout')
        self.identity=(info.st_dev,info.st_ino)
        self.replica.mkdir(mode=0o700,parents=True,exist_ok=True)
        if self.replica.stat().st_uid!=os.getuid() or self.replica.stat().st_mode&0o077:raise SafetyError('private standby directory required')
        path=self.replica/'mirror.sqlite3'
        if path.is_symlink():raise SafetyError('replica symlink')
        self.db=sqlite3.connect(path,isolation_level=None)
        self.db.executescript('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,version INTEGER,payload BLOB,crc INTEGER);CREATE TABLE IF NOT EXISTS meta(id INTEGER PRIMARY KEY CHECK(id=1),payload BLOB);')
        os.chmod(path,0o600);self.db.execute('PRAGMA max_page_count=262144')
        self.cursor=self.db.execute('SELECT COALESCE(MAX(id),0) FROM events').fetchone()[0]
        expected=1
        for seq,version,payload,crc in self.db.execute('SELECT * FROM events ORDER BY id'):
            if seq!=expected or version!=1 or zlib.crc32(payload)!=crc:raise SafetyError('replica corruption')
            expected+=1
        self.timeout_ns=timeout_ns;self.last_progress=time.monotonic_ns();self.last_tip=None;self.state='STANDBY';self.latest=None

    def poll(self,now=None):
        now=time.monotonic_ns() if now is None else now
        if self.state=='HALTED':raise SafetyError('standby is halted; operator recovery required')
        try:
            info=self.source.stat()
            if (info.st_dev,info.st_ino)!=self.identity:raise SafetyError('authoritative directory identity changed')
            connection=sqlite3.connect('file:'+quote(str(self.source/'journal.sqlite3'))+'?mode=ro',uri=True,timeout=1)
            try:
                connection.execute('PRAGMA trusted_schema=OFF');connection.execute('BEGIN')
                row=connection.execute('SELECT payload,crc FROM state').fetchone()
                if not row or zlib.crc32(row[0])!=row[1]:raise SafetyError('authoritative state checksum')
                state=json.loads(row[0]);tip=state['event_id']
                configuration=json.loads(connection.execute('SELECT payload FROM config').fetchone()[0]);self.limits=Limits(**configuration['limits']);self.durability=configuration['durability']
                if 'orders' not in state or tip<self.cursor:raise SafetyError('authority tip regression/type')
                records=connection.execute('SELECT * FROM events WHERE id>? ORDER BY id LIMIT 64',(self.cursor,)).fetchall()
                previous_cursor=self.cursor
                self.db.execute('BEGIN IMMEDIATE')
                try:
                    for seq,version,payload,crc in records:
                        if seq!=self.cursor+1 or version!=1 or len(payload)>65536 or zlib.crc32(payload)!=crc:raise SafetyError('replication gap/corruption')
                        self.db.execute('INSERT INTO events VALUES(?,?,?,?)',(seq,version,payload,crc));self.cursor=seq
                    if self.cursor==tip:self.db.execute('INSERT OR REPLACE INTO meta VALUES(1,?)',(row[0],))
                    self.db.execute('COMMIT')
                except BaseException:
                    self.db.execute('ROLLBACK');self.cursor=previous_cursor;raise
                if tip!=self.last_tip:self.last_progress=now
                self.last_tip=tip;self.latest=state
                self.state='STANDBY' if now-self.last_progress<self.timeout_ns else 'FAILURE_SUSPECTED'
                return dict(state=self.state,replicated_event_id=self.cursor,authoritative_event_id=tip,caught_up=self.cursor==tip)
            finally:connection.close()
        except (OSError,sqlite3.Error,ValueError,SafetyError):
            self.state='HALTED';raise

    def promote(self,now=None):
        result=self.poll(now)
        if result['state']!='FAILURE_SUSPECTED' or not result['caught_up']:raise SafetyError('promotion requires caught-up suspected-failure state')
        # A delayed heartbeat alone is insufficient: a live owner still holds
        # this exact directory's flock and will deny promotion.
        engine=Engine(self.source,self.limits,self.durability)
        self.state='ACTIVE_GATED'
        if engine.state['armed']:engine.close();raise SafetyError('unsafe automatic rearm')
        return engine

    def close(self):self.db.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--source',type=Path,required=True);parser.add_argument('--replica',type=Path,required=True);parser.add_argument('--timeout-seconds',type=float,default=15)
    args=parser.parse_args()
    if not 0<args.timeout_seconds<=3600:parser.error('timeout must be 0..3600 seconds')
    standby=Standby(args.source,args.replica,int(args.timeout_seconds*1e9))
    try:
        while True:
            result=standby.poll();print(json.dumps(result),flush=True);time.sleep(1 if result['caught_up'] else .01)
    except KeyboardInterrupt:pass
    finally:standby.close()


if __name__=='__main__':main()

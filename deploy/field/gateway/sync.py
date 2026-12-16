#!/usr/bin/env python3
"""Ship complete local lines over restricted SSH, with durable per-file offsets."""
import argparse
import glob
import json
import os
import sqlite3
import subprocess
import time

def once(source, state, key, known_hosts, host):
    db=sqlite3.connect(state,timeout=10)
    db.execute('CREATE TABLE IF NOT EXISTS progress(name TEXT PRIMARY KEY, dev INTEGER, ino INTEGER, offset INTEGER NOT NULL)')
    try:
        for name in sorted(glob.glob(os.path.join(source,'observations-*.jsonl'))):
            stat=os.stat(name);row=db.execute('SELECT dev,ino,offset FROM progress WHERE name=?',(name,)).fetchone()
            if row and (row[0]!=stat.st_dev or row[1]!=stat.st_ino or stat.st_size<row[2]): raise ValueError('record file changed')
            offset=row[2] if row else 0
            with open(name,'rb') as f:
                f.seek(offset);lines=[];size=0
                while len(lines)<200:
                    line=f.readline(1048578)
                    if not line or not line.endswith(b'\n'): break
                    if size+len(line)>2*1024*1024:break
                    lines.append(line);size+=len(line)
                if not lines: continue
            cmd=['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10','-o','UserKnownHostsFile='+known_hosts,'-i',key,'root@'+host]
            p=subprocess.run(cmd,input=b''.join(lines),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45)
            if p.returncode: raise OSError('archive connection failed')
            ack=json.loads(p.stdout)
            if ack.get('accepted')!=len(lines): raise ValueError('archive acknowledgement mismatch')
            with db:
                db.execute('INSERT INTO progress(name,dev,ino,offset) VALUES(?,?,?,?) ON CONFLICT(name) DO UPDATE SET dev=excluded.dev,ino=excluded.ino,offset=excluded.offset',(name,stat.st_dev,stat.st_ino,offset+size))
            return len(lines)
        return 0
    finally: db.close()

def main():
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);p.add_argument('--state',required=True);p.add_argument('--key',required=True);p.add_argument('--known-hosts',required=True);p.add_argument('--host',required=True);a=p.parse_args()
    while True:
        try:
            n=once(a.source,a.state,a.key,a.known_hosts,a.host)
            if n: print('uploaded_records',n,flush=True)
            else: time.sleep(15)
        except (OSError,ValueError,sqlite3.Error,subprocess.SubprocessError):
            print('archive unavailable; will retry',flush=True);time.sleep(15)
if __name__=='__main__':main()

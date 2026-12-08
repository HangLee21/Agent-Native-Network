"""Verify an audited cloud resolution without changing the original result."""
import hashlib
import json
import re
import sqlite3
from urllib.parse import quote

FIELDS = {'request_id','site_id','gateway_id','transport','src','dst','payload_hex'}

class SingleResolution:
    def __init__(self, db, identity, cloud):
        self.db, self.identity, self.cloud = db, identity, cloud
        db.execute('CREATE TABLE IF NOT EXISTS single_resolution_audit (request_id TEXT PRIMARY KEY, binding TEXT NOT NULL, evidence_ref TEXT NOT NULL, resolved_at_ms INTEGER NOT NULL)')

    def binding(self, rid, claim, raw, report):
        command = json.loads(raw); result = json.loads(report)
        if (not isinstance(command, dict) or set(command) != FIELDS or command['request_id'] != rid
            or command['site_id'] != self.identity['site_id'] or command['gateway_id'] != self.identity['gateway_id']
            or not isinstance(claim,str) or not re.fullmatch(r'[0-9a-f]{64}',claim)
            or not isinstance(result,dict) or result.get('state') != 'unknown' or result.get('claim_id') != claim
            or result.get('site_id') != command['site_id'] or result.get('gateway_id') != command['gateway_id']):
            raise ValueError('original identity mismatch')
        encoded=json.dumps([claim,command,result],sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf8')
        return command,hashlib.sha256(encoded).hexdigest()

    def outstanding(self):
        for rid,claim,raw,report in self.db.execute("SELECT request_id,claim_id,command,report FROM work WHERE stage='done'").fetchall():
            try:
                result=json.loads(report)
                if not isinstance(result,dict) or result.get('state') not in ('unknown','received','board_received','failed'): return True
                if result.get('state') != 'unknown': continue
                _,binding=self.binding(rid,claim,raw,report)
                row=self.db.execute('SELECT binding FROM single_resolution_audit WHERE request_id=?',(rid,)).fetchone()
                if not row or row[0]!=binding:return True
            except (ValueError,TypeError,KeyError):return True
        return False

    def reconcile(self):
        for rid,claim,raw,report in self.db.execute("SELECT request_id,claim_id,command,report FROM work WHERE stage='done'").fetchall():
            try:
                result=json.loads(report)
                if not isinstance(result,dict) or result.get('state') not in ('unknown','received','board_received','failed'): return False
                if result.get('state')!='unknown':continue
                command,binding=self.binding(rid,claim,raw,report)
                row=self.db.execute('SELECT binding FROM single_resolution_audit WHERE request_id=?',(rid,)).fetchone()
                if row:
                    if row[0]!=binding:return False
                    continue
                if self.cloud is None:return False
                reply=self.cloud.post('/gateways/'+quote(command['gateway_id'],safe='')+'/commands/'+quote(rid,safe='')+'/resolution',
                                      {'site_id':command['site_id'],'claim_id':claim,'command':command})
                if (reply.get('request_id')!=rid or reply.get('resolved') is not True or reply.get('state')!='resolved_unknown'
                    or not isinstance(reply.get('evidence_ref'),str) or not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,256}',reply['evidence_ref'])
                    or type(reply.get('resolved_at_ms')) is not int or reply['resolved_at_ms']<=0): return False
                self.db.execute('INSERT INTO single_resolution_audit VALUES (?,?,?,?)',(rid,binding,reply['evidence_ref'],reply['resolved_at_ms']))
            except (Exception):return False
        return not self.outstanding()

def preview(path):
    from pathlib import Path
    db=sqlite3.connect(Path(path).resolve(strict=True).as_uri()+'?mode=ro',uri=True)
    try:
        rows=db.execute("SELECT report FROM work WHERE stage='done'").fetchall()
        unknown=malformed=0
        for (raw,) in rows:
            try:
                report=json.loads(raw)
                if not isinstance(report,dict) or 'state' not in report:malformed+=1
                elif report['state']=='unknown':unknown+=1
            except (TypeError,ValueError):malformed+=1
        table=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='single_resolution_audit'").fetchone()
        return {'done_unknown':unknown,'malformed':malformed,'audited':db.execute('SELECT count(*) FROM single_resolution_audit').fetchone()[0] if table else 0}
    finally:db.close()

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--preview',required=True)
    print(json.dumps(preview(p.parse_args().preview),sort_keys=True))

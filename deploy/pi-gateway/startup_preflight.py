"""Read existing cloud journals before a local control listener can open."""
import json,hashlib
import sqlite3
import re
from pathlib import Path
from remote_execution import validate

TERMINAL_REPORTS={'unknown','received','board_received','failed'}
NAMES=('remote-claims.sqlite','remote-executions.sqlite','remote-scenarios.sqlite','remote-workbench-stage.sqlite')

def initialize_new(state, *, allowed_files=()):
    """Only the installer may initialize its just-created empty state directory."""
    from remote_worker import Worker
    state=Path(state)
    if any(p.name not in allowed_files for p in state.iterdir()):raise ValueError('new state directory is not empty')
    worker=Worker(state,{'site_id':'installer','gateway_id':'installer'},[],None,None,None)
    worker.close()
    db=sqlite3.connect(str(state/NAMES[3]),isolation_level=None)
    try:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('CREATE TABLE stage (id TEXT PRIMARY KEY, plan TEXT NOT NULL, claim TEXT NOT NULL, local_id TEXT, state TEXT NOT NULL)')
        db.execute('CREATE TABLE stage_events (id TEXT NOT NULL, seq INTEGER NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL, ack INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(id,seq))')
        db.execute('CREATE TABLE stage_packets (id TEXT NOT NULL, packet TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(id,packet))')
    finally:db.close()

def initialize_stage(path):
    db=sqlite3.connect(str(path),isolation_level=None)
    try:
        db.execute('PRAGMA synchronous=FULL')
        db.execute('CREATE TABLE stage (id TEXT PRIMARY KEY, plan TEXT NOT NULL, claim TEXT NOT NULL, local_id TEXT, state TEXT NOT NULL)')
        db.execute('CREATE TABLE stage_events (id TEXT NOT NULL, seq INTEGER NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL, ack INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(id,seq))')
        db.execute('CREATE TABLE stage_packets (id TEXT NOT NULL, packet TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(id,packet))')
    finally:db.close()

def _open(path):
    if path.is_symlink() or not path.is_file():raise ValueError('control journal missing or unsafe')
    db=sqlite3.connect(path.resolve(strict=True).as_uri()+'?mode=ro',uri=True,timeout=1)
    try:
        if db.execute('PRAGMA quick_check').fetchone()!=('ok',):raise ValueError('control journal corrupt')
    except BaseException:
        db.close();raise
    return db

def check(state):
    state=Path(state)
    marker=state/'new-installation.json'
    if marker.exists() or marker.is_symlink():
        if marker.is_symlink():raise ValueError('new installation marker unsafe')
        value=json.loads(marker.read_text(encoding='utf8'));info=state.stat()
        if value.get('state')!='complete' or value.get('identity')!=[info.st_dev,info.st_ino]:raise ValueError('new installation incomplete')
    paths=[state/name for name in NAMES]
    present=[p.exists() or p.is_symlink() for p in paths]
    if not any(present):
        raise ValueError('control journals absent')
    if not all(present):raise ValueError('incomplete control journals')
    dbs=[]
    try:
        for path in paths:dbs.append(_open(path))
        claims,executions,scenarios,stages=dbs
        from migration_guard import startup_check
        startup_check(state,dbs,NAMES)
        if claims.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_dual_claim'").fetchone():
            if claims.execute('SELECT 1 FROM pending_dual_claim LIMIT 1').fetchone():
                raise ValueError('unresolved dual claim needs recovery')
        if marker.exists():
            from migration_guard import sync_state
            sync_state(state,NAMES)
        rows=claims.execute('SELECT request_id,claim_id,command,stage,report FROM work').fetchall()
        done={};commands={};hold=False
        for rid,claim,raw,stage,report in rows:
            if stage!='done':raise ValueError('unfinished cloud work')
            result=json.loads(report);command=json.loads(raw)
            if (not isinstance(command,dict) or command.get('request_id')!=rid or
                any(not isinstance(command.get(k),str) or not command[k] for k in ('site_id','gateway_id')) or
                not isinstance(claim,str) or not re.fullmatch(r'[0-9a-f]{64}',claim)):
                raise ValueError('invalid cloud work identity')
            validate(command,command.get('site_id'),command.get('gateway_id'))
            if (not isinstance(result,dict) or set(result)!={'site_id','gateway_id','claim_id','state','detail','source','receipt'}
                or result.get('state') not in TERMINAL_REPORTS or result.get('site_id')!=command['site_id']
                or result.get('gateway_id')!=command['gateway_id'] or result.get('claim_id')!=claim
                or not isinstance(result.get('detail'),str)):
                raise ValueError('invalid terminal cloud report')
            done[rid]=result['state'];hold |= result['state']=='unknown'
            commands[rid]=hashlib.sha256(json.dumps(command,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()
        runs=scenarios.execute('SELECT request_id,state,restoration FROM runs').fetchall()
        for rid,status,restoration in runs:
            if status not in ('completed','stopped','failed_safe','resolved_unknown') or restoration not in ('restored','not_required'):
                raise ValueError('scenario needs recovery')
        if scenarios.execute('SELECT 1 FROM runs r LEFT JOIN delivery d ON d.request_id=r.request_id '
                             'WHERE EXISTS (SELECT 1 FROM events e WHERE e.request_id=r.request_id AND e.seq>COALESCE(d.ack_seq,0)) LIMIT 1').fetchone():
            hold=True
        scenario_ids={r[0] for r in runs}
        columns={row[1] for row in executions.execute('PRAGMA table_info(remote_execution)')}
        batch_expr='batch_owner' if 'batch_owner' in columns else 'NULL'
        for rid,digest,status,raw_result,batch_owner in executions.execute('SELECT request_id,digest,status,result,'+batch_expr+' FROM remote_execution').fetchall():
            if status not in ('submitted','source_accepted','rejected','unknown'):
                raise ValueError('execution needs recovery')
            result=json.loads(raw_result)
            if not isinstance(result,dict) or result.get('status')!=status:raise ValueError('invalid execution result')
            if rid in done:
                if digest!=commands[rid] or batch_owner is not None:raise ValueError('execution identity mismatch')
            elif batch_owner not in scenario_ids or not scenarios.execute('SELECT 1 FROM dispatches WHERE packet_id=? AND request_id=?',(rid,batch_owner)).fetchone():
                # Batch packet IDs can be tied to a scenario by its dispatch table.
                raise ValueError('orphan execution')
            if status=='unknown' and rid in done and done[rid] not in ('unknown','failed'):
                raise ValueError('unverified execution outcome')
        for (status,) in stages.execute('SELECT state FROM stage').fetchall():
            if status not in ('completed','stopped'):
                raise ValueError('cloud stage needs recovery')
        if stages.execute('SELECT 1 FROM stage_events WHERE ack IS NULL OR ack!=1 LIMIT 1').fetchone():
            raise ValueError('cloud stage event unconfirmed')
        if stages.execute("SELECT 1 FROM stage_packets p LEFT JOIN stage s ON s.id=p.id WHERE s.id IS NULL OR p.state IS NULL OR (p.state!='received' AND s.state!='resolved_unknown') LIMIT 1").fetchone():
            raise ValueError('cloud stage packet unconfirmed')
        return {'new_empty':False,'hold':hold}
    finally:
        for db in dbs:db.close()

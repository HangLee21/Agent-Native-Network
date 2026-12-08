"""Review and initialize optional legacy journals; never alter existing ledgers."""
import argparse,hashlib,json,os,re
from pathlib import Path
from startup_preflight import NAMES,_open,initialize_stage

def inventory(state):
    state=Path(state)
    if not state.is_absolute() or state.is_symlink() or not state.is_dir():raise ValueError('existing absolute state required')
    info=state.stat()
    if hasattr(os,'getuid') and (info.st_uid!=os.getuid() or info.st_mode&0o077):raise ValueError('private state directory owned by service user required')
    items={}
    for name in NAMES:
        for suffix in ('','-wal'):
            p=state/(name+suffix)
            if p.is_symlink():raise ValueError('journal symlink forbidden')
            if p.exists():
                if not p.is_file():raise ValueError('invalid journal')
                items[name+suffix]=hashlib.sha256(p.read_bytes()).hexdigest()
    if any(name not in items for name in NAMES[:2]):raise ValueError('original claims and execution journals required')
    if any(name+'-wal' in items and name not in items for name in NAMES):raise ValueError('orphan WAL')
    body={'files_sha256':items,'missing_optional':[n for n in NAMES[2:] if n not in items]}
    body['inventory_sha256']=hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return body

def apply(state, expected, evidence, *, fault_hook=None):
    import fcntl,tempfile,uuid,sqlite3
    from scenario_journal import ScenarioJournal
    from migration_guard import TABLE,guard_row,logical_digest,identity,sync_state
    state=Path(state)
    def fault(point):
        if fault_hook is not None:fault_hook(point)
    if not isinstance(evidence,str) or not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,256}',evidence):raise ValueError('review reference required')
    lock=state/'remote-control.lock'
    if not lock.is_file() or lock.is_symlink():raise ValueError('original control lock required')
    fd=os.open(str(lock),os.O_RDWR)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if (state/'legacy-journal-migration.json').exists():raise ValueError('old migration marker requires independent review')
        # Existing originals are never recreated or replaced.
        current=inventory(state)
        claims=sqlite3.connect(str(state/NAMES[0]),isolation_level=None,timeout=5)
        claims.execute('PRAGMA synchronous=FULL')
        try:
            execution=_open(state/NAMES[1])
            try:
                claims.execute('SELECT request_id,claim_id,command,stage,report FROM work LIMIT 1').fetchall()
                execution.execute('SELECT request_id,digest,status,result FROM remote_execution LIMIT 1').fetchall()
                row=guard_row(claims)
                if row is None:
                    if current['inventory_sha256']!=expected or not current['missing_optional']:raise ValueError('inventory changed or nothing to migrate')
                    originals={}
                    for name in NAMES:
                        if name not in current['missing_optional']:
                            db=claims if name==NAMES[0] else execution if name==NAMES[1] else _open(state/name)
                            try:
                                if name in NAMES[2:] and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_identity'").fetchone():
                                    raise ValueError('unbound prior migration journal')
                                originals[name]={'identity':identity(state/name),'logical_sha256':logical_digest(db)}
                            finally:
                                if db is not claims and db is not execution:db.close()
                    plan={'version':1,'state_identity':identity(state),'originals':originals,'missing':current['missing_optional'],
                          'inventory_sha256':expected,'evidence_ref':evidence,'token':uuid.uuid4().hex}
                    claims.execute('BEGIN IMMEDIATE')
                    try:
                        claims.execute('CREATE TABLE legacy_migration_guard (status TEXT NOT NULL,plan TEXT NOT NULL,completion TEXT)')
                        claims.execute('INSERT INTO legacy_migration_guard VALUES (?,?,NULL)',('prepared',json.dumps(plan,sort_keys=True)))
                        claims.execute('COMMIT')
                    except BaseException:
                        if claims.in_transaction:claims.execute('ROLLBACK')
                        raise
                    fault('prepared')
                else:
                    status,raw,_=row;plan=json.loads(raw)
                    if plan.get('inventory_sha256')!=expected or plan.get('evidence_ref')!=evidence:raise ValueError('migration identity mismatch')
                    if status=='complete':
                        from migration_guard import startup_check
                        databases=[]
                        try:
                            for name in NAMES:databases.append(_open(state/name))
                            startup_check(state,databases,NAMES)
                        finally:
                            for database in databases:database.close()
                        return {'created_optional':plan['missing'],'audit_recorded':True,'already_completed':True}
                    if status!='prepared':raise ValueError('invalid migration status')
                if identity(state)!=plan['state_identity']:raise ValueError('state replaced')
                for name,original in plan['originals'].items():
                    db=claims if name==NAMES[0] else execution if name==NAMES[1] else _open(state/name)
                    try:
                        if identity(state/name)!=original['identity'] or logical_digest(db)!=original['logical_sha256']:raise ValueError('original journal changed')
                    finally:
                        if db is not claims and db is not execution:db.close()
                for name in plan['missing']:
                    target=state/name
                    fault('before_'+name)
                    if not target.exists():
                        temporary_fd,temporary_name=tempfile.mkstemp(prefix='.legacy-migration-',dir=str(state));os.close(temporary_fd)
                        temporary=Path(temporary_name)
                        try:
                            if name==NAMES[2]:
                                journal=ScenarioJournal(temporary);journal.close()
                            else:initialize_stage(temporary)
                            db=sqlite3.connect(str(temporary),isolation_level=None)
                            try:
                                db.execute('PRAGMA synchronous=FULL')
                                db.execute('CREATE TABLE migration_identity(token TEXT NOT NULL)')
                                db.execute('INSERT INTO migration_identity VALUES(?)',(plan['token'],))
                            finally:db.close()
                            tfd=os.open(str(temporary),os.O_RDWR)
                            try:os.fsync(tfd)
                            finally:os.close(tfd)
                            os.link(str(temporary),str(target))
                            sync_state(state,[name])
                        finally:temporary.unlink(missing_ok=True)
                    fault('after_'+name)
                    db=_open(target)
                    try:
                        if db.execute('SELECT token FROM migration_identity').fetchall()!=[(plan['token'],)]:raise ValueError('created journal identity mismatch')
                        for table in (('runs','events','dispatches','delivery','claims','resolutions') if name==NAMES[2] else ('stage','stage_events','stage_packets')):
                            if db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]!=0:raise ValueError('created journal not empty')
                    finally:db.close()
                fault('before_final_sync')
                sync_state(state,NAMES)
                completion={'files':{name:identity(state/name) for name in NAMES}}
                fault('before_complete')
                claims.execute('BEGIN IMMEDIATE')
                try:
                    claims.execute("UPDATE legacy_migration_guard SET status='complete',completion=? WHERE status='prepared'",(json.dumps(completion,sort_keys=True),))
                    claims.execute('COMMIT')
                except BaseException:
                    if claims.in_transaction:claims.execute('ROLLBACK')
                    raise
                return {'created_optional':plan['missing'],'audit_recorded':True,'already_completed':False}
            finally:execution.close()
        finally:claims.close()
    finally:os.close(fd)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--state',required=True,type=Path);p.add_argument('--apply',action='store_true');p.add_argument('--expected-inventory-sha256');p.add_argument('--evidence-ref')
    args=p.parse_args()
    print(json.dumps(apply(args.state,args.expected_inventory_sha256,args.evidence_ref) if args.apply else inventory(args.state),sort_keys=True))

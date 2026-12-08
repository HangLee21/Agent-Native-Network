"""Durable legacy migration identity and startup barrier."""
import hashlib,json,os,sqlite3
from pathlib import Path
TABLE='legacy_migration_guard'

def identity(path):
    p=Path(path)
    if p.is_symlink():raise ValueError('migration identity symlink')
    s=p.stat();return [s.st_dev,s.st_ino]

def logical_digest(db):
    h=hashlib.sha256()
    rows=db.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name!=? ORDER BY name",(TABLE,)).fetchall()
    for name,sql in rows:
        h.update(repr((name,sql)).encode())
        safe='"'+name.replace('"','""')+'"'
        values=sorted(repr(row) for row in db.execute('SELECT * FROM '+safe).fetchall())
        for value in values:h.update(value.encode())
    return h.hexdigest()

def guard_row(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(TABLE,)).fetchone():return None
    rows=db.execute('SELECT status,plan,completion FROM legacy_migration_guard').fetchall()
    if len(rows)!=1:raise ValueError('invalid migration guard')
    return rows[0]

def sync_state(state,names):
    if os.name!='posix':return
    for name in names:
        fd=os.open(str(Path(state)/name),os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)
    fd=os.open(str(state),os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)

def startup_check(state,dbs,names):
    state=Path(state)
    if (state/'legacy-journal-migration.json').exists() or (state/'legacy-journal-migration.json').is_symlink():
        raise ValueError('legacy migration marker requires independent review')
    row=guard_row(dbs[0])
    tagged=[]
    for db in dbs[2:]:
        tagged.append(bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_identity'").fetchone()))
    if row is None:
        if any(tagged):raise ValueError('migration guard missing')
        return
    status,raw,final=row
    if status!='complete' or not isinstance(final,str):raise ValueError('migration incomplete')
    plan=json.loads(raw);completion=json.loads(final)
    if identity(state)!=plan['state_identity']:raise ValueError('migration state replaced')
    if completion.get('files')!={name:identity(state/name) for name in names}:raise ValueError('migration journal replaced')
    for name,db in zip(names[2:],dbs[2:]):
        if name in plan['missing']:
            tag=db.execute('SELECT token FROM migration_identity').fetchall()
            if tag!=[(plan['token'],)]:raise ValueError('migration journal identity mismatch')
    sync_state(state,names)

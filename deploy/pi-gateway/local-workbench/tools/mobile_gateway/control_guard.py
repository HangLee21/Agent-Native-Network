"""Persistent cross-process reservation for cooperating local control entry points."""
import json
import hashlib
import os
import re
import sqlite3
from contextlib import closing
import uuid
from pathlib import Path

class ControlBusy(RuntimeError):
    pass

def recovery_in_progress(directory):
    """A release gate is usable only with its bound completed audit and original markers."""
    state=Path(directory);gate=state/'recovery-in-progress'
    try:
        gate.lstat()
        exists=True
    except FileNotFoundError:exists=False
    except OSError:return True
    if not exists:
        # Bound workbench children must fail closed even if both on-disk recovery
        # records disappear after startup. A fresh, unbound installation remains usable.
        latch=state/'evidence'/'.demo-unresolved'
        try:return gate.is_symlink() or os.environ.get('WORKBENCH_RECOVERY_REQUIRED')=='1' or latch.exists() or latch.is_symlink()
        except OSError:return True
    try:
        if gate.is_symlink(): return True
        value=json.loads(gate.read_text(encoding='utf-8'))
        if set(value)!={'state','plan_sha256','review','completion_sha256','decision_sha256','refresh','refresh_sha256','refresh_accept_sha256'} or value['state']!='released' or not re.fullmatch(r'review-[0-9a-f]{32}',value['review']):return True
        review=state/'recovery'/value['review']
        if review.is_symlink() or review.resolve().parent!=(state/'recovery').resolve():return True
        def read(name):
            p=review/name
            if p.is_symlink():raise ValueError('symlink')
            return p.read_bytes()
        digest=lambda data:hashlib.sha256(data).hexdigest()
        plan_data=read('plan.json');completed_data=read('completed.json')
        if digest(plan_data)!=value['plan_sha256'] or digest(completed_data)!=value['completion_sha256']:return True
        decision_data=read('decision.json')
        if digest(decision_data)!=value['decision_sha256']:return True
        plan=json.loads(plan_data);completed=json.loads(completed_data);decision=json.loads(decision_data)
        run=plan.get('run')
        if (not isinstance(run,str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,64}',run) or Path(plan.get('state','')).resolve()!=state.resolve() or
            completed.get('plan_sha256')!=value['plan_sha256'] or completed.get('historical_run_unchanged') is not True or
            decision.get('plan_sha256')!=value['plan_sha256'] or decision.get('accepted')!='I accept unverified external and UART in-flight risk' or
            decision.get('result')!='approved_marker_archive_only'):return True
        markers=plan['marker_sha256']
        if digest(read('demo-unresolved.original'))!=markers['latch'] or digest(read('control-guard.pending.original'))!=markers['guard']:return True
        inputs=plan.get('input_sha256')
        if not isinstance(inputs,dict) or set(inputs)!={'status.json','snapshot.json','source.json','journal.sqlite'}:return True
        if any(digest(read(name))!=expected for name,expected in inputs.items()):return True
        live=state/'evidence'/(run+'.phase.sqlite');saved=review/'journal.sqlite'
        if live.is_symlink() or not live.is_file():return True
        with closing(sqlite3.connect(live.resolve().as_uri()+'?mode=ro',uri=True)) as a, closing(sqlite3.connect(saved.resolve().as_uri()+'?mode=ro',uri=True)) as b:
            if list(a.iterdump())!=list(b.iterdump()):return True
        if value['refresh'] is not None:
            if not re.fullmatch(r'refresh-[0-9a-f]{32}',value['refresh']):return True
            rr=review/value['refresh']
            if rr.is_symlink() or rr.resolve().parent!=review.resolve():return True
            def rread(name):
                p=rr/name
                if p.is_symlink():raise ValueError('symlink')
                return p.read_bytes()
            rb=rread('refresh.json');ab=rread('accepted.json');sb=rread('snapshot.json')
            if digest(rb)!=value['refresh_sha256'] or digest(ab)!=value['refresh_accept_sha256']:return True
            rv=json.loads(rb);av=json.loads(ab)
            if (rv.get('schema')!='network.legacy-recovery-refresh.v1' or rv.get('plan_sha256')!=value['plan_sha256'] or rv.get('snapshot_sha256')!=digest(sb) or
                av.get('plan_sha256')!=value['plan_sha256'] or av.get('refresh_sha256')!=value['refresh_sha256'] or av.get('accepted')!='I accept unverified external and UART in-flight risk'):return True
        elif value['refresh_sha256'] is not None or value['refresh_accept_sha256'] is not None:return True
        return False
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):return True

class ControlGuard:
    def __init__(self,directory):
        self.path=Path(directory)/'control-guard.pending'
        self.nonce=None
    def acquire(self):
        if recovery_in_progress(self.path.parent):
            raise ControlBusy('recovery in progress or incomplete')
        nonce=uuid.uuid4().hex
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with self.path.open('x',encoding='utf-8') as stream:
                stream.write(json.dumps({'nonce':nonce}));stream.flush();os.fsync(stream.fileno())
        except OSError:
            # If creation partly succeeded, retain the marker and fail closed.
            raise ControlBusy('control busy or recovery required') from None
        self.nonce=nonce
    def release(self):
        if not self.nonce: raise ControlBusy('control release unconfirmed')
        try:
            value=json.loads(self.path.read_text(encoding='utf-8'))
            if value!={'nonce':self.nonce}: raise ValueError('control marker changed')
            self.path.unlink()
        except (OSError,ValueError,TypeError):
            raise ControlBusy('control release unconfirmed') from None
        self.nonce=None
    def busy(self):
        return self.path.exists() or recovery_in_progress(self.path.parent)

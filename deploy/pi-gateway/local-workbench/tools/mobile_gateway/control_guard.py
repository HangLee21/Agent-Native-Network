"""Persistent cross-process reservation for cooperating local control entry points."""
import json
import os
import uuid
from pathlib import Path

class ControlBusy(RuntimeError):
    pass

def recovery_in_progress(directory):
    """Any recovery marker requires manual review in a fresh installation."""
    state = Path(directory)
    markers = (state / 'recovery-in-progress', state / 'evidence' / '.demo-unresolved')
    for marker in markers:
        try:
            marker.lstat()
            return True
        except FileNotFoundError:
            continue
        except OSError:
            return True
    return False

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

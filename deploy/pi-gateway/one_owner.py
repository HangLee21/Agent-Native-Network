"""Coordinate cloud and workbench through the existing persistent injector guard.

Legacy clients that ignore the guard must still be drained separately. No
network endpoint or recovery decision is created by this component.
"""
import threading
import json
from local_workbench_bridge import LocalWorkbenchBridge

class OneOwner:
    def __init__(self, runner):
        self.runner = runner
        self.injector = runner.injector
        self.bridge = LocalWorkbenchBridge(runner, shared_owner=self.injector)
        self._lock = threading.Lock()
        self._cloud_owner = None

    def begin_cloud(self, request_id):
        if not isinstance(request_id, str) or not request_id: raise ValueError('missing cloud identity')
        with self._lock:
            if self._cloud_owner is not None: raise ValueError('cloud control busy or recovery required')
            self.injector.reserve_mobility('cloud_' + request_id)
            self._cloud_owner = request_id

    def finish_cloud(self, request_id, *, outcome, evidence_complete):
        with self._lock:
            if self._cloud_owner != request_id: raise ValueError('cloud owner mismatch')
            if outcome not in ('completed', 'failed_safe') or evidence_complete is not True: return False
            self.injector.release_mobility('cloud_' + request_id)
            self._cloud_owner = None
            return True

    def start_stage(self, task):
        with self._lock:
            if self._cloud_owner is not None: raise ValueError('cloud control busy or recovery required')
            return self.bridge.start(task)

    def stop_stage(self, run_id): return self.bridge.stop(run_id)
    def stage_status(self, run_id): return self.bridge.status(run_id)


class OwnedWorker:
    """Drive the existing worker only while the same workbench guard is held.

    Caller provides the real Worker and its same-process OneOwner.  A transport
    exception, unknown result or restart leaves the original marker in place.
    This adapter is opt-in; no independent background service is started.
    """
    def __init__(self, worker, owner):
        self.worker, self.owner = worker, owner
        self.identity = 'dispatcher'
        self.held = False

    def step(self):
        if not self.held:
            self.owner.begin_cloud(self.identity)
            self.held = True
        self.worker.step()
        pending = self.worker.db.execute("SELECT 1 FROM work WHERE stage!='done' LIMIT 1").fetchone()
        reports = self.worker.db.execute("SELECT report FROM work WHERE stage='done'").fetchall()
        try:
            unknown = any(not isinstance(r[0], str) or json.loads(r[0]).get('state') == 'unknown' for r in reports)
        except (ValueError, TypeError, AttributeError):
            unknown = True
        if not pending and not unknown and not self.worker.scenarios.blocked() and not self.worker.scenarios.next_delivery():
            self.owner.finish_cloud(self.identity, outcome='completed', evidence_complete=True)
            self.held = False

    def close(self):
        # Never silently release after exceptions or while an outcome is unknown.
        self.worker.close()

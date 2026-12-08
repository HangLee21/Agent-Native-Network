"""Adapter for embedding the existing local MobilityRunner in one control owner.

No HTTP endpoint or hardware client is created here.  The hosting process must
pass the *same* runner/injector used by its local workbench, and a capability
that proves the cloud dispatcher shares that control owner.  A separate Studio
or a second cloud worker cannot be made safe by this adapter.
"""
import copy
import re

ID = re.compile(r'^[A-Za-z0-9_-]{8,64}$')

class LocalWorkbenchBridge:
    def __init__(self, runner, *, shared_owner):
        if shared_owner is not runner.injector:
            raise ValueError('cloud and workbench must share the actual injector owner')
        self.runner = runner

    def start(self, task):
        if not isinstance(task,dict) or not isinstance(task.get('request_id'),str) or not ID.fullmatch(task['request_id']):
            raise ValueError('stable task request_id required')
        # The workbench's own validator and persistent request ledger are the
        # authority. Preserve the ID across an RPC retry; never generate a new
        # task or packet here, and never infer success from a route plan.
        result=self.runner.start_request(copy.deepcopy(task))
        if not isinstance(result,dict) or not isinstance(result.get('run_id'),str):
            raise ValueError('workbench start outcome unconfirmed')
        return result

    def status(self, run_id):
        result=self.runner.status()
        if not isinstance(result,dict) or result.get('run_id') != run_id:
            raise ValueError('workbench run identity unavailable')
        return result

    def stop(self, run_id):
        # A stale stop must never stop a newer run. Underlying stop uses the
        # runner lock and begins normal lease restoration, it does not claim
        # the filters are already restored.
        with self.runner.lock:
            if self.runner.data.get('run_id') != run_id:
                raise ValueError('workbench run identity mismatch')
            return self.runner.stop()

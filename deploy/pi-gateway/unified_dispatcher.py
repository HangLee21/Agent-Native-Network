"""Single process scheduler for cloud commands and embedded workbench stages.

The caller must construct both channels with the same workbench injector/guard,
bind their real state directory, and first drain any legacy external clients.
"""
class UnifiedDispatcher:
    def __init__(self, owned_worker, stage):
        if owned_worker.owner is not stage.owner:
            raise ValueError('cloud worker and stage must use the same owner')
        self.worker, self.stage = owned_worker, stage

    def step(self):
        if self.worker.resolution.outstanding():
            self.worker.step();return
        if self.stage.active is not None:
            row=self.stage.db.execute('SELECT state FROM stage WHERE id=?',(self.stage.active,)).fetchone()
            if row and row[0]=='unknown' and self.stage.reconcile_unknown():return
            self.stage.step()
            return
        if self.stage.blocked():
            self.stage.reconcile_unknown();return
        if self.worker.held:
            self.worker.step();return
        if self.stage.runner.status().get('state') in ('running','stopping'):
            return
        status=self.stage.owner.injector.status()
        if not isinstance(status,dict) or status.get('configured') is not True or status.get('busy') is not False:
            return
        self.stage.step()
        if self.stage.active is None and not self.stage.blocked():
            self.worker.step()

    def close(self):
        self.stage.close();self.worker.close()

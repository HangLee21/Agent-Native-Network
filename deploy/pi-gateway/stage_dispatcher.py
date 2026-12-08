"""Durable cloud-stage dispatcher for an embedded local MobilityRunner.

Only instantiate with a reviewed single owner and original shared state. This
candidate does not stop old, non-cooperating clients or install a service.
"""
import json, sqlite3, threading, time

class StageDispatcher:
    def __init__(self, path, identity, channel, owner, reserving_injector):
        self.identity,self.channel,self.owner,self.injector=identity,channel,owner,reserving_injector
        self.db=sqlite3.connect(str(path),isolation_level=None,check_same_thread=False,timeout=5)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS stage (id TEXT PRIMARY KEY, plan TEXT NOT NULL, claim TEXT NOT NULL, local_id TEXT, state TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS stage_events (id TEXT NOT NULL, seq INTEGER NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL, ack INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(id,seq))')
        self.db.execute('CREATE TABLE IF NOT EXISTS stage_packets (id TEXT NOT NULL, packet TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(id,packet))')
        self.lock=threading.RLock();self.active=None;self.plan=None;self.claim=None;self.runner=owner.runner
        self.finished_at=None
        # Across process restart the local runner cannot establish which remote
        # operations completed. Never call start again or synthesize recovery.
        self.db.execute("UPDATE stage SET state='unknown' WHERE state IN ('reserved','running','finishing')")
        self.original_event=self.runner.event
        def capture(kind,**fields):
            try:self.capture(kind,fields)
            except Exception:
                self.runner.stop_event.set()
                with self.lock:
                    if self.active:self.db.execute("UPDATE stage SET state='unknown' WHERE id=?",(self.active,))
                # A skipped phase must unwind the runner before it can write
                # the later phase.  Normal runner cleanup restores filters.
                if kind=='phase_skipped':raise
            return self.original_event(kind,**fields)
        self.runner.event=capture

    def close(self):
        self.runner.event=self.original_event;self.db.close()

    def blocked(self):
        with self.lock:
            return self.db.execute("SELECT 1 FROM stage WHERE state NOT IN ('completed','stopped','resolved_unknown') LIMIT 1").fetchone() is not None

    def reconcile_unknown(self):
        """Only accept a matching server audit; never restart the original task."""
        with self.lock:
            row=self.db.execute("SELECT id,plan,claim FROM stage WHERE state='unknown' ORDER BY rowid LIMIT 1").fetchone()
        if row is None:return False
        rid,raw,claim=row;plan=json.loads(raw)
        reply=self.channel.resolution(self.identity,plan,claim)
        if reply.get('resolved') is not True:return False
        if (reply.get('run_id')!=rid or reply.get('state')!='resolved_unknown' or
                not isinstance(reply.get('evidence_ref'),str) or not reply['evidence_ref'] or
                type(reply.get('resolved_at_ms')) is not int):
            raise ValueError('resolution audit mismatch')
        if self.active==rid:
            local=self.db.execute('SELECT local_id FROM stage WHERE id=?',(rid,)).fetchone()[0]
            status=self.owner.stage_status(local) if local else {}
            if status.get('state') in ('running','stopping'):raise ValueError('stage still active')
            if local and status.get('restoration') in ('restored','not_required'):
                if self.injector._deferred_owner is not None:self.injector.release_deferred(rid)
                elif self.injector.mobility_owner is not None:raise ValueError('stage guard owner unconfirmed')
                self.injector.unbind(rid,restoration_confirmed=True)
        with self.lock:self.db.execute("UPDATE stage SET state='resolved_unknown' WHERE id=? AND state='unknown'",(rid,))
        if self.active==rid:self.active=self.plan=self.claim=None
        return True

    def append(self,kind,data):
        with self.lock:
            self.db.execute('BEGIN IMMEDIATE')
            try:
                seq=self.db.execute('SELECT COALESCE(MAX(seq),0)+1 FROM stage_events WHERE id=?',(self.active,)).fetchone()[0]
                self.db.execute('INSERT INTO stage_events(id,seq,kind,data) VALUES(?,?,?,?)',(self.active,seq,kind,json.dumps(data,sort_keys=True)))
                self.db.execute('COMMIT')
            except BaseException:
                if self.db.in_transaction:self.db.execute('ROLLBACK')
                raise

    def capture(self,kind,f):
        if self.active is None:return
        if kind=='phase_skipped':raise ValueError('phase skipped; restoration required')
        task=self.plan['task'];data=None
        if kind=='phase_transitioning':kind='phase_transitioning';data={'phase_index':f['target_phase_index']}
        elif kind=='phase_applied':kind='phase_applied_expected';data={'phase_index':f['phase']}
        elif kind=='packet_submitted':
            data={k:f[k] for k in ('request_id','origin','origin_boot','seq','dst','payload_hex')}
            if task.get('mode')=='four_flow_v1':
                n=task['bindings'];pair=(data['origin'],data['dst'])
                data['flow_id']='flow_1' if pair==(n['A'],n['B']) else 'flow_2' if pair==(n['C'],n['D']) else None
                if data['flow_id'] is None:raise ValueError('four-flow source identity mismatch')
        elif kind in ('relay_received','relay_submitted','destination_received'):
            data={k:f[k] for k in ('request_id','origin','origin_boot','seq','dst','observer','observer_boot')}
            data.update(payload_hex=task['payload_hex'].lower(),kind=kind,source='reader_cache')
        elif kind=='restoration_started':data={}
        else:return
        self.append(kind,data)
        if kind=='packet_submitted':
            with self.lock:self.db.execute("UPDATE stage_packets SET state='submitted' WHERE id=? AND packet=?",(self.active,data['request_id']))
        if kind=='destination_received':
            with self.lock:self.db.execute("UPDATE stage_packets SET state='received' WHERE id=? AND packet=?",(self.active,data['request_id']))

    def reserve_packet(self,packet,origin=None,dst=None):
        with self.lock:
            state=self.db.execute('SELECT state FROM stage WHERE id=?',(self.active,)).fetchone()
            restoring=self.db.execute("SELECT 1 FROM stage_events WHERE id=? AND kind='restoration_started' LIMIT 1",(self.active,)).fetchone()
            if not state or state[0]!='running' or restoring:raise ValueError('stage is not accepting packets')
        # The server permits a reservation only after it has acknowledged the
        # current phase application. Runner events and network delivery execute
        # on different threads; wait here rather than guessing from local state.
        deadline=time.monotonic()+12
        while True:
            with self.lock:
                phase=self.db.execute("SELECT kind,data,ack FROM stage_events WHERE id=? AND kind IN ('phase_transitioning','phase_applied_expected') ORDER BY seq DESC LIMIT 1",(self.active,)).fetchone()
            if phase and phase[0]=='phase_applied_expected' and phase[2]==1:break
            if self.runner.stop_event.is_set() or time.monotonic()>=deadline:
                raise ValueError('phase acknowledgement unconfirmed')
            self.runner.stop_event.wait(.05)
        with self.lock:
            state=self.db.execute('SELECT state FROM stage WHERE id=?',(self.active,)).fetchone()
            restoring=self.db.execute("SELECT 1 FROM stage_events WHERE id=? AND kind='restoration_started' LIMIT 1",(self.active,)).fetchone()
            if not state or state[0]!='running' or restoring:
                raise ValueError('stage is not accepting packets')
            self.db.execute("INSERT INTO stage_packets VALUES (?,?,'intent')",(self.active,packet))
        if self.plan['task'].get('mode')=='four_flow_v1':
            n=self.plan['task']['bindings'];pair=(origin,dst)
            flow='flow_1' if pair==(n['A'],n['B']) else 'flow_2' if pair==(n['C'],n['D']) else None
            if flow is None:raise ValueError('four-flow reservation identity mismatch')
            reply=self.channel.reserve(self.identity,self.plan,self.claim,packet,flow)
        else:reply=self.channel.reserve(self.identity,self.plan,self.claim,packet)
        if reply.get('run_id')==self.active and reply.get('packet_id')==packet and reply.get('reserved') is True and reply.get('fresh') is True:
            with self.lock:self.db.execute("UPDATE stage_packets SET state='reserved' WHERE id=? AND packet=?",(self.active,packet))
        return reply

    def start(self,offer):
        plan,claim=offer['plan'],offer['claim_id'];rid=plan['run_id']
        if (plan.get('kind')!='workbench_stage_v1' or plan.get('site_id')!=self.identity['site_id'] or
            plan.get('gateway_id')!=self.identity['gateway_id'] or plan.get('task',{}).get('request_id')!=rid):raise ValueError('stage identity mismatch')
        with self.lock:
            if self.db.execute("SELECT 1 FROM stage WHERE state NOT IN ('completed','stopped','resolved_unknown')").fetchone():raise ValueError('stage blocked')
            self.db.execute("INSERT INTO stage(id,plan,claim,state) VALUES(?,?,?,'reserved')",(rid,json.dumps(plan,sort_keys=True),claim))
            self.active,self.plan,self.claim=rid,plan,claim
            self.finished_at=None
        task=plan['task']
        if task.get('mode')=='four_flow_v1':
            n=task['bindings'];allowed={(n['A'],n['B'],task['payload_hex'].lower()),(n['C'],n['D'],task['payload_hex'].lower())}
        else:
            if task.get('mode')=='manual':src,dst=task['path'][0],task['path'][-1]
            else:src,dst=task['origin'],task['dst']
            allowed={(src,dst,task['payload_hex'].lower())}
        self.injector.bind(rid,self.reserve_packet,allowed=allowed)
        try:
            with self.lock:self.db.execute("UPDATE stage SET state='running' WHERE id=?",(rid,))
            result=self.owner.start_stage(plan['task'])
            if result.get('replayed'):raise ValueError('stage replay is not a fresh claim')
            with self.lock:self.db.execute("UPDATE stage SET local_id=? WHERE id=?",(result['run_id'],rid))
        except Exception:
            with self.lock:self.db.execute("UPDATE stage SET state='unknown' WHERE id=?",(rid,))
            raise

    def send_one(self):
        with self.lock:
            row=self.db.execute('SELECT seq,kind,data FROM stage_events WHERE id=? AND ack=0 ORDER BY seq LIMIT 1',(self.active,)).fetchone()
        if row is None:return False
        seq,kind,data=row
        self.channel.event(self.identity,self.plan,self.claim,seq,kind,json.loads(data))
        outcome=json.loads(data).get('outcome') if kind=='finished' else None
        if outcome in ('completed','stopped'):
            confirmed=self.channel.control(self.identity,self.plan,self.claim)
            if confirmed.get('state')!=outcome:
                with self.lock:
                    self.db.execute("UPDATE stage_events SET ack=1 WHERE id=? AND seq=?",(self.active,seq))
                    self.db.execute("UPDATE stage SET state='unknown' WHERE id=?",(self.active,))
                raise ValueError('cloud terminal state not confirmed')
            self.injector.release_deferred(self.active)
            self.injector.unbind(self.active,restoration_confirmed=True)
        with self.lock:
            self.db.execute('UPDATE stage_events SET ack=1 WHERE id=? AND seq=?',(self.active,seq))
            if kind=='finished' and json.loads(data)['outcome'] in ('completed','stopped'):
                self.db.execute('UPDATE stage SET state=? WHERE id=?',(json.loads(data)['outcome'],self.active))
                self.active=self.plan=self.claim=None
        return True

    def step(self):
        if self.active is None:
            if self.blocked():return
            offer=self.channel.poll(self.identity)
            if offer:self.start(offer)
            return
        control=self.channel.control(self.identity,self.plan,self.claim)
        with self.lock:row=self.db.execute('SELECT local_id,state FROM stage WHERE id=?',(self.active,)).fetchone()
        if control['stop_requested'] and row[0]:self.owner.stop_stage(row[0])
        if self.send_one():return
        if row[1]!='running' or not row[0]:return
        status=self.owner.stage_status(row[0])
        if status.get('state') not in ('completed','failed'):return
        if self.finished_at is None:self.finished_at=time.monotonic()
        # Allow the independent cache observer a bounded chance to publish its
        # positive records; filters have already been restored by the runner.
        with self.lock: pending=self.db.execute("SELECT 1 FROM stage_packets WHERE id=? AND state!='received' LIMIT 1",(self.active,)).fetchone()
        if pending and time.monotonic()-self.finished_at<5:return
        restoration=status.get('restoration')
        with self.lock:
            started=self.db.execute("SELECT 1 FROM stage_events WHERE id=? AND kind='restoration_started'",(self.active,)).fetchone()
        if not started:self.append('restoration_started',{})
        if restoration=='restored':
            self.append('restoration_restored',{'evidence':'workbench filter readback completed'})
        else:
            self.append('restoration_unknown',{'evidence':'workbench restoration unconfirmed'})
        with self.lock:packets=self.db.execute('SELECT packet,state FROM stage_packets WHERE id=?',(self.active,)).fetchall()
        # Any reserved packet without positive destination evidence is unknown.
        missing=any(state!='received' for _,state in packets)
        outcome='unknown' if missing or restoration!='restored' or status.get('state')=='failed' else ('stopped' if status.get('completion_reason')=='stopped' else 'completed')
        self.append('finished',{'outcome':outcome})
        with self.lock:self.db.execute("UPDATE stage SET state=? WHERE id=?",('finishing' if outcome!='unknown' else 'unknown',self.active))

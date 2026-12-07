"""Demand-driven Tailscale reads of the board's native neighbor table."""
import copy
import threading
import time
import uuid

from .tailnet import MAC, TailnetError

FRESH_MS = 30000
POLL_S = 15
DEMAND_S = 15


def validate_snapshot(mac, reply):
    if (not isinstance(reply, dict) or reply.get('ok') is not True or reply.get('cmd') != 'neighbors' or
            str(reply.get('node_id', '')).lower() != mac or
            type(reply.get('boot_id')) is not int or not 1 <= reply['boot_id'] <= 0xffffffff or
            not isinstance(reply.get('neighbors'), list) or len(reply['neighbors']) > 32):
        raise ValueError('invalid_neighbors_reply')
    seen = set(); neighbors = []
    for row in reply['neighbors']:
        if not isinstance(row, dict): raise ValueError('invalid_neighbor')
        peer, age, boot = row.get('node_id'), row.get('age_ms'), row.get('boot_id')
        if (not isinstance(peer, str) or not MAC.fullmatch(peer.lower()) or peer.lower() == mac or
                peer.lower() in seen or row.get('state') not in ('heard', 'bidirectional', 'lost') or
                type(age) is not int or not 0 <= age <= 9007199254740991 or
                type(boot) is not int or not 0 <= boot <= 0xffffffff or row.get('scope') != 'one_hop'):
            raise ValueError('invalid_neighbor')
        peer = peer.lower(); seen.add(peer)
        neighbors.append({'node_id': peer, 'boot_id': boot, 'state': row['state'],
                          'age_ms': age, 'scope': 'one_hop', 'rssi_dbm': None, 'rssi_source': 'unavailable'})
    fields = ('mode', 'radio', 'stopping', 'channel', 'deployment_mode', 'link_filter_enabled')
    return {'boot_id': reply['boot_id'], 'node': {k: reply[k] for k in fields if k in reply},
            'neighbors': neighbors, 'board_monotonic_ms': reply.get('monotonic_ms') if type(reply.get('monotonic_ms')) is int and reply['monotonic_ms'] >= 0 else None}


class TailnetLive:
    def __init__(self, injector, *, clock=time.monotonic, wall=time.time):
        self.injector, self.clock, self.wall = injector, clock, wall
        self.lock = threading.Lock(); self.stop = threading.Event(); self.wake = threading.Event()
        self.demand_until = 0; self.client = None; self.signature = None; self.nodes = {}; self.threads = []

    def snapshot(self):
        try:
            config = self.injector.config()
            if config['transport'] != 'tailscale': raise ValueError('tailscale_not_configured')
            client = self.injector.tailnet_factory(config['tailnet_config'])
            configured = sorted(client.nodes)
            signature = (str(config['tailnet_config']), tuple(sorted(client.nodes.items())))
            error = None
        except (OSError, ValueError, TailnetError):
            client, configured, signature, error = None, [], None, 'tailscale_not_configured'
        now = self.clock()
        with self.lock:
            if signature != self.signature: self.nodes = {}
            self.signature, self.client = signature, client
            self.nodes = {mac: self.nodes.get(mac, {'next': 0, 'busy': False, 'value': None, 'reason': 'not_sampled'}) for mac in configured}
            self.demand_until = now + DEMAND_S
            if client is not None and not self.threads:
                for index in range(3):
                    thread = threading.Thread(target=self._worker, daemon=True, name='tailnet-live-%d' % index)
                    self.threads.append(thread); thread.start()
            output = []
            for mac, entry in self.nodes.items():
                row = {'mac': mac, 'state': 'unknown', 'reason': entry['reason'], 'boot_id': None,
                       'sampled_at_ms': None, 'sample_age_ms': None, 'board_monotonic_ms': None, 'node': None, 'neighbors': None}
                value = entry['value']
                if value is not None:
                    age = max(0, int((now - entry['started']) * 1000))
                    row.update(boot_id=value['boot_id'], board_monotonic_ms=value['board_monotonic_ms'], sampled_at_ms=entry['wall_ms'], sample_age_ms=age,
                               state='fresh' if age <= FRESH_MS else 'stale', reason=None)
                    if age <= FRESH_MS:
                        row['node'] = copy.deepcopy(value['node']); row['neighbors'] = copy.deepcopy(value['neighbors'])
                        for peer in row['neighbors']:
                            peer['sample_age_ms'] = peer['age_ms'] + age
                            peer['freshness'] = 'fresh' if peer['sample_age_ms'] <= FRESH_MS else 'stale'
                output.append(row)
        self.wake.set()
        return {'schema': 'network.tailnet-live.v1', 'source': 'tailscale_ssh_board_neighbors', 'link_transport': 'unknown',
                'fresh_after_ms': FRESH_MS, 'error': error, 'nodes': output}

    def _worker(self):
        while not self.stop.is_set():
            now = self.clock(); selected = None
            with self.lock:
                if now < self.demand_until and self.client is not None:
                    for mac, entry in self.nodes.items():
                        if not entry['busy'] and now >= entry['next']:
                            entry['busy'] = True; entry['next'] = now + POLL_S
                            selected = (mac, entry, self.client); break
            if selected is None:
                self.wake.wait(.5); self.wake.clear(); continue
            mac, entry, client = selected; started = self.clock(); wall_ms = int(self.wall()*1000)
            try:
                reply = client.call(mac, 'neighbors', {}, uuid.uuid4().hex, timeout=12)
                value = validate_snapshot(mac, reply); reason = None
            except TailnetError as exc:
                value = None
                reason = 'unsupported' if str(exc) == 'remote rejected: invalid_or_unsupported_command' else 'unavailable'
            except (ValueError, TypeError, KeyError):
                value = None; reason = 'invalid_reply'
            except Exception:
                value = None; reason = 'unavailable'
            with self.lock:
                if self.nodes.get(mac) is entry:
                    entry.update(busy=False, value=value, reason=reason, started=started, wall_ms=wall_ms, next=self.clock()+POLL_S)
            self.wake.set()

    def close(self):
        self.stop.set(); self.wake.set()
        for thread in self.threads: thread.join(13)

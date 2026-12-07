"""Loopback-only synthetic network UI demo; no device or external network access."""
import json
import os
import mimetypes
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

DIST = (Path(__file__).resolve().parent / 'dist').resolve()
SITE = 'preview_demo'
GATEWAY = 'preview_gateway'
NODES = [('02:00:00:00:00:02', 2), ('02:00:00:00:00:03', 3), ('02:00:00:00:00:04', 4), ('02:00:00:00:00:05', 5)]
commands = {}
runs = {}
sequence = 0

def topology():
    global sequence
    sequence += 1
    now = int(time.time() * 1000)
    reports = [{'pc_receive_age_ms': 100, 'gps_age_ms': None, 'status_age_ms': None, 'gps': None, 'status': None, 'lora': {}, 'report': {'frame_schema': 'LRN1', 'observer_id': mac, 'report_period_ms': 10000, 'neighbors': ([{'peer_id':NODES[n-3][0], 'state':'bidirectional', 'valid':1, 'seen_age_ms':100, 'ack_age_ms':100}] if n in (3,5) else [])}} for mac, n in NODES]
    raw = {'schema': 'lora.topology.v1', 'source': 'gateway_udp_lrn1', 'source_id': 'preview_demo', 'selection_epoch': 1, 'labels': {mac: f'NODE {n:02d}' for mac, n in NODES}, 'receiver': {'gateway_id': 'preview_gateway', 'gateway_observed': True, 'state': 'receiving', 'recent_threshold_ms': 30000, 'frames': sequence}, 'reports': reports}
    return {'schema': 'network.topology.view.v1', 'site_id': SITE, 'publisher_id': 'preview_demo', 'publisher_epoch': 1, 'snapshot_seq': sequence, 'captured_at_ms': now, 'server_received_at_ms': now, 'server_now_ms': now, 'server_residence_ms': 0, 'freshness': 'recent', 'publisher_session_pending': False, 'source_clock_verified': True, 'transport_delay_known': True, 'topology': raw}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def reply(self, status, value, content='application/json; charset=utf-8'):
        data = json.dumps(value, ensure_ascii=False).encode() if isinstance(value, (dict, list)) else value
        self.send_response(status); self.send_header('Content-Type', content); self.send_header('Content-Length', str(len(data))); self.send_header('Cache-Control', 'no-store'); self.send_header('Content-Security-Policy', "default-src 'self'; connect-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; media-src 'self' blob:; worker-src 'self' blob:; object-src 'none'; frame-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/api/v1/network/topology/default-site': return self.reply(200, {'schema':'network.topology.default-site.v1', 'configured':True, 'site_id':SITE})
        if path == '/api/v1/network/topology/latest': return self.reply(200, topology())
        if path == '/api/v1/network/control/availability': return self.reply(200, {'site_id':SITE, 'gateway_id':GATEWAY, 'online':True, 'busy':False, 'blocked_unknown':False, 'poll_wait_max_ms':0, 'modes':['tailscale','lora'], 'task_capabilities':{'parallel_flows':True}, 'nodes':[{'mac':mac, 'node_number':n, 'age_ms':100, 'identity_fresh':True, 'lora':True, 'tailscale':True} for mac,n in NODES]})
        if path == '/api/v1/network/control/unresolved': return self.reply(200, {'site_id':SITE, 'gateway_id':GATEWAY, 'commands':[]})
        if path.startswith('/api/v1/network/control/commands/'):
            record = commands.get(path.rsplit('/',1)[-1]); return self.reply(200, record) if record else self.reply(404, {'error':'not found'})
        if path.startswith('/api/v1/network/control/runs/'):
            parts=path.split('/'); rid=parts[6] if len(parts)>6 else ''; record=runs.get(rid)
            if not record:return self.reply(404, {'error':'not found'})
            if len(parts)==8 and parts[7]=='events':return self.reply(200, {'run_id':rid,'events':record['events']})
            return self.reply(200, {'site_id':SITE,'gateway_id':GATEWAY,'run_id':rid,'state':'completed','plan':record['plan']})
        target = (DIST / path.lstrip('/')).resolve()
        if not target.is_relative_to(DIST) or not target.is_file(): return self.reply(404, b'not found', 'text/plain')
        data = target.read_bytes()
        return self.reply(200, data, mimetypes.guess_type(target.name)[0] or 'application/octet-stream')
    def do_POST(self):
        path=urlsplit(self.path).path
        if path not in ('/api/v1/network/control/commands','/api/v1/network/control/runs'): return self.reply(404, {'error':'not found'})
        try:
            length = int(self.headers.get('Content-Length','0'))
            if not 0 < length <= 4096: raise ValueError()
            data = json.loads(self.rfile.read(length))
            if path == '/api/v1/network/control/runs':
                if data.get('site_id')!=SITE or data.get('gateway_id')!=GATEWAY or data.get('kind')!='two_source_once_v1' or len(data.get('flows',[]))!=2:raise ValueError()
                events=[]
                for i,f in enumerate(data['flows']):
                    if f['src'] not in dict(NODES) or f['dst'] not in dict(NODES) or f['src']==f['dst']:raise ValueError()
                    source={'origin':f['src'],'origin_boot':1,'seq':i+1,'dst':f['dst'],'payload_hex':f['payload_hex']}
                    events.append({'cursor':i*2+1,'event':{'flow_id':f['flow_id'],'request_id':f['request_id'],'kind':'source_accepted','data':source}})
                    events.append({'cursor':i*2+2,'event':{'flow_id':f['flow_id'],'request_id':f['request_id'],'kind':'destination_received','data':dict(source,observer=f['dst'],observer_boot=1,kind='destination_received',source='reader_cache')}})
                runs[data['run_id']]={'plan':data,'events':events}
                return self.reply(200, {'site_id':SITE,'gateway_id':GATEWAY,'run_id':data['run_id'],'state':'queued','plan':data})
            if data['site_id'] != SITE or data['gateway_id'] != GATEWAY or data['src'] not in dict(NODES) or data['dst'] not in dict(NODES) or data['src'] == data['dst'] or data['transport'] not in ('lora','tailscale'): raise ValueError()
            receipt = {'origin':data['src'], 'origin_boot':1, 'seq':len(commands)+1, 'dst':data['dst'], 'payload_hex':data['payload_hex'], 'observer':data['dst'], 'observer_boot':1, 'kind':'destination_received', 'source':'reader_cache'}
            result = dict(data, state='received', source={k:receipt[k] for k in ('origin','origin_boot','seq','dst','payload_hex')}, receipt=receipt)
            commands[data['request_id']] = result
            return self.reply(200, result)
        except (ValueError, KeyError, TypeError): return self.reply(400, {'error':'invalid demo request'})

if __name__ == '__main__': ThreadingHTTPServer(('127.0.0.1', int(os.environ.get('M082_TEST_PORT', '15189'))), Handler).serve_forever()

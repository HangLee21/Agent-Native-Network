"""Local AD-HOC observation service."""
import argparse
import collections
import copy
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from urllib.parse import urlsplit, parse_qs

from .server import Gateway, Handler, ROOT
from .state import State
from .fleet_registry import merged_fleet, read_nodes
from .remote import RemoteGateway
from .node_serial import SerialTopology
from .replay import Replay, PaginationRequired
from .sources import Sources
from .serial_discovery import SerialDiscovery
from .packets import PacketStore
from .upload import PacketUploader
from .inject import SerialInjector, InjectError, InjectNotConfigured, InjectInvalid, MAC, REQUEST
from .mobility import MobilityRunner
from .tailnet import TailnetError
from .tailnet_live import TailnetLive
from .packet_receipts import PacketReceiptCollector

# Ethernet LoRa gateway source (tools/mid_baseline/gateway_probe/topology_server.py). Used
# only when the serial A reader is idle or empty, so the same page can show our EoRa
# topology whether it arrives over a serial board or over the RHF2S008 gateway.
GATEWAY_TOPOLOGY = 'http://127.0.0.1:8780/api/v1/lora/topology'
from tools.field_gateway.client import Client
from tools.mid_hardware.field_agent.wire_operator import Operator


def get_json(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=2) as response:
        return json.load(response)


class Studio:
    def __init__(self, output, pc_port, packets_db=None, injector=None):
        self.output, self.pc_port = output, pc_port
        self.packets = PacketStore(packets_db or (output / 'packets.sqlite3'))
        # This local-only workbench must not inherit cloud settings or .env.
        self.uploader = PacketUploader(self.packets, env={})
        self.injector = injector or SerialInjector()
        self.mobility = MobilityRunner(self.injector, self.packets)
        self.tailnet_live = TailnetLive(self.injector)
        self.packet_receipts = PacketReceiptCollector(self.injector, self.packets)
        self.lock = threading.RLock()
        self.mode, self.fake_gps = 'live', False
        self.live = State(offline_ms=20000, stale_ms=30000)
        self.agent, self.positions, self.seq, self.boots, self.cursors = {}, {}, {}, {}, {}
        self.label_map = {}
        self.session = 'studio-' + uuid.uuid4().hex
        self.client, self.operator = Client(pc_port), Operator(pc_port)
        self.pc_status, self.error, self.last_ui = None, None, 0
        self.stop = threading.Event()
        self.journal = (output/'observations.jsonl').open('x', encoding='utf-8')
        self.thread = threading.Thread(target=self.observe, daemon=True, name='wireless-read-only-observer')
        self.thread.start()

    def log(self, kind, **values):
        self.journal.write(json.dumps(dict(kind=kind, host_time=time.time(), **values))+'\n')
        self.journal.flush()

    def touch(self):
        self.last_ui = time.monotonic()

    def observe(self):
        index = 0
        while not self.stop.wait(.25):
            # No unattended finite experiment queue; observe while a visible page polls.
            if self.mode != 'live' or time.monotonic()-self.last_ui > 12:
                continue
            try:
                status = self.client.status()
                self.pc_status = status
                entries = [r for r in status['entries'] if r['connected']]
                if not entries:
                    self.error = '当前没有有效无线入口'
                    continue
                entry = entries[index % len(entries)]
                index += 1
                node = entry['node_id']
                response = self.operator.native(node, 'field_status', timeout=2)
                raw = response['reply']
                self.log('field_status', response=response)
                if self.boots.get(node) != raw['entry_boot']:
                    self.boots[node] = raw['entry_boot']
                    self.seq[node] = 0
                    self.cursors[node] = raw['latest_record_cursor']
                latest = raw['latest_record_cursor']
                previous = self.cursors[node]
                cursor = max(previous, latest-4)
                skipped = cursor-previous
                events = []
                for _ in range(4):
                    if cursor >= latest or self.stop.is_set():
                        break
                    item = self.operator.native(node, 'record', {'after': cursor}, timeout=2)
                    record = item['reply']
                    if record['event'] == 'record_idle':
                        break
                    try:
                        self.packets.add(record, node, observed_at=int(time.time() * 1000), source='board_RAM')
                    except (ValueError, TypeError) as exc:
                        self.log('packet_store_rejected', error=str(exc), record=record)
                    cursor = record['record_cursor']
                    self.log('native_record', response=item)
                    names = {'source_admitted':'tx_queued', 'source_submitted':'tx_submit',
                             'relay_received':'rx_relay', 'relay_submitted':'tx_submit',
                             'destination_received':'rx_local'}
                    event = dict(record, event=names.get(record['kind'], record['kind']),
                                 node_id=node, observer_id=node, reporter=node,
                                 evidence_source='actual_board_RAM_over_IP',
                                 native_kind=record['kind'], raw=record)
                    # FG02 PC envelopes are not plain board application payloads.
                    if record.get('payload_hex', '').startswith('46473032'):
                        event['event'] = 'field_pc_envelope'
                    events.append(event)
                self.cursors[node] = max(previous, cursor)
                self.seq[node] += 1
                self.agent[node] = dict(running=raw['agent_running'], source='board_field_agent',
                                       counters={k:raw[k] for k in ('source_admitted','source_submitted','destination_received','relay_received','relay_submitted')},
                                       record_overwritten=raw['record_overwritten'], sampled_records_skipped=skipped,
                                       latest_record_cursor=latest, observed_at_ms=int(time.time()*1000))
                report = dict(schema_version=1, node_id=node, boot_id=raw['entry_boot'],
                              session_id=self.session+'-'+str(raw['entry_boot']), seq=self.seq[node],
                              label=self.label_map.get(node, node[-5:]), position=None,
                              neighbors=[], events=events, agent=self.agent[node],
                              source='actual_board_field_status', neighbor_observation='not_available_in_this_status',
                              counts=self.agent[node]['counters'])
                self.live.accept(report)
                self.error = None
            except Exception as exc:
                self.error = str(exc)
                self.log('observation_error', error=repr(exc))
                self.stop.wait(1)

    def status(self):
        self.touch()
        return dict(mode='live', fake_gps=False, error=self.error,
                    live=dict(source='real_boards_USB_power',host_business_generator=False,serial_opens=0),
                    capabilities=dict(demo_control=False,fake_gps_toggle=False,lora_topology=True))

    def snapshot(self):
        self.touch()
        value=self.live.snapshot()
        value.update(view_mode='live',fake_gps=False,radio_source='actual_board_observation_only',business_source='board_field_agent',studio=self.status())
        return value

    def history(self, after):
        self.touch()
        return self.live.history(after)

    def close(self):
        self.stop.set()
        self.mobility.stop()
        self.tailnet_live.close()
        self.packet_receipts.close()
        self.mobility.close()
        self.thread.join(8)
        self.uploader.close()
        self.packets.close()
        self.journal.close()


class StudioHandler(Handler):
    def do_GET(self):
        path=urlsplit(self.path).path
        if path=='/__local_workbench_ready':
            return self.reply(200,{'nonce':os.environ.get('LOCAL_WORKBENCH_NONCE'), 'pid':os.getpid(), 'role':'studio'})
        if path=='/api/v1/replay/sessions':return self.reply(200,self.server.replay.sessions())
        if path=='/api/v1/replay/session':
            query=parse_qs(urlsplit(self.path).query,keep_blank_values=True)
            try:
                if any(len(v)!=1 for v in query.values()):raise ValueError('参数必须唯一')
                ident=query.get('id',[''])[0]
                offset=int(query['offset'][0]) if 'offset' in query else None
                limit=int(query['limit'][0]) if 'limit' in query else None
                value=self.server.replay.session(ident,offset,limit)
                return self.reply(200,value) if value is not None else self.reply(404,{'error':'记录不存在'})
            except PaginationRequired as exc:return self.reply(413,{'error':str(exc),'total':exc.total,'max_limit':100})
            except ValueError as exc:return self.reply(400,{'error':str(exc)})
        if path=='/api/v1/recovery':
            try:
                value=json.loads(self.server.recovery_path.read_text(encoding='utf-8'))
                if value.get('schema')!='studio.recovery.v1' or value.get('state') not in ('connecting','recovering','online','recovered','unavailable') or time.time()-value['updated_at']>10:raise ValueError('recovery status stale or invalid')
                return self.reply(200,value)
            except (OSError,ValueError,TypeError,KeyError):
                return self.reply(503,{'schema':'studio.recovery.v1','state':'unknown','reason':'启动服务状态不可用'})
        if path=='/api/v1/fleet':
            try:
                return self.reply(200,merged_fleet(self.server.fleet_path,self.server.registry_path))
            except (ValueError,OSError) as exc:
                return self.reply(503,{'error':'节点编号配置不可用，请联系交付人员检查 fleet 和 registry：'+str(exc)})
        if path=='/api/studio/status':
            value=self.server.state.status()
            if self.server.serial:
                value['live']['serial_opens']=len(self.server.serial.sessions)
                value['live']['source']='node_serial_lora'
            return self.reply(200,value)
        if path=='/api/v1/lora/sources':return self.reply(200,self.server.sources.sources())
        if path.startswith('/api/v1/lora/commands/'):
            ident=path[len('/api/v1/lora/commands/'):]
            if len(ident)!=16 or any(c not in '0123456789abcdef' for c in ident):return self.reply(400,{'error':'invalid command id'})
            sources=self.server.sources.sources()
            selected=sources.get('selected_source_id')
            if selected!='legacy:configured' or getattr(self.server,'remote',None):
                return self.reply(409,{'error':'command source is not the selected local gateway'})
            try:
                base=self.server.gateway_topology.rsplit('/',1)[0]
                snapshot=get_json(base+'/commands')
                found=next((c for c in snapshot.get('commands',[]) if isinstance(c,dict) and c.get('cmd_id')==ident),None)
                if found is None:return self.reply(200,{'cmd_id':ident,'source_id':selected,'gateway_tx_status':'unknown'})
                current=get_json(self.server.gateway_topology)
                current_eui=(current.get('receiver') or {}).get('gateway_id') if isinstance(current,dict) else None
                latest=self.server.sources.sources()
                if latest.get('selected_source_id')!=selected or latest.get('selection_epoch')!=sources.get('selection_epoch'):
                    return self.reply(200,{'cmd_id':ident,'source_id':selected,'gateway_tx_status':'unknown','reason':'source changed'})
                if not current_eui or found.get('gateway_eui')!=current_eui:
                    return self.reply(200,{'cmd_id':ident,'source_id':selected,'gateway_tx_status':'unknown','reason':'gateway identity changed or unknown'})
                keys=('cmd_id','target','dst','target_boot','gateway_eui','gateway_tx_status','gateway_tx_error','state','receipt','sent_at_ms')
                return self.reply(200,{'source_id':selected,**{k:found.get(k) for k in keys}})
            except (OSError,ValueError,TypeError):
                return self.reply(200,{'cmd_id':ident,'source_id':selected,'gateway_tx_status':'unknown'})
        if path=='/api/v1/remote/health' and self.server.remote:
            self.server.remote.topology()
            return self.reply(200,self.server.remote.info)
        if path=='/api/v1/lora/topology':
            if self.server.remote:return self.reply(200,self.server.remote.topology())
            # The RHF2S008 gateway is now the only receiver: there is no serial fallback any
            # more, so an unreachable gateway is reported as such instead of silently
            # switching to a board's USB port.
            try:
                return self.reply(200,get_json(self.server.gateway_topology))
            except OSError as exc:
                return self.reply(200,{'schema':'lora.topology.v1','source':'gateway_udp_lrn1',
                                       'labels':{},'reports':[],
                                       'receiver':{'state':'unavailable','gateway_id':None,
                                                   'serial_open':False,'error':str(exc)},
                                       'evidence':'gateway source unreachable'})
        if path in ('/api/pc/status','/api/pc/inbox','/api/pc/events'):
            try:
                return self.reply(200,get_json(f'http://127.0.0.1:{self.server.state.pc_port}'+self.path))
            except OSError as exc:
                return self.reply(503,{'error':str(exc)})
        if path=='/api/v1/capture/status':
            value=self.server.state.packets.status()
            value['upload']=self.server.state.uploader.status()
            return self.reply(200,value)
        if path=='/api/v1/upload/status':
            return self.reply(200,self.server.state.uploader.status())
        if path=='/api/v1/inject/status':
            return self.reply(200,self.server.state.injector.status())
        if path=='/api/v1/mobility/status':
            value=self.server.state.mobility.status()
            value['tailnet_live']=self.server.state.tailnet_live.snapshot()
            return self.reply(200,value)
        if path.startswith('/api/v1/mobility/runs/'):
            try:
                value=self.server.state.mobility.evidence_history(path[len('/api/v1/mobility/runs/'):])
                return self.reply(200,value) if value is not None else self.reply(404,{'error':'run not found'})
            except ValueError as exc:return self.reply(400,{'error':str(exc)})
        if path=='/api/v1/packets':
            try:
                query=parse_qs(urlsplit(self.path).query,keep_blank_values=True)
                if any(len(v)!=1 for v in query.values()):raise ValueError('参数必须唯一')
                after_observed=int(query.get('after_observed',['0'])[0])
                after_id=query.get('after_id',[''])[0]
                limit=int(query.get('limit',['100'])[0])
                value=self.server.state.packets.query(after_observed,after_id,limit,
                    query.get('origin',[None])[0],query.get('dst',[None])[0],query.get('kind',[None])[0])
                return self.reply(200,value)
            except (ValueError,TypeError) as exc:return self.reply(400,{'error':str(exc)})
        if path.startswith('/api/v1/packets/'):
            ident=path[len('/api/v1/packets/'):].strip('/')
            hops=ident.endswith('/hops')
            if hops:ident=ident[:-5].rstrip('/')
            if not ident or '/' in ident:return self.reply(400,{'error':'invalid packet id'})
            value=self.server.state.packets.hops(ident) if hops else self.server.state.packets.detail(ident)
            return self.reply(200,value) if value is not None else self.reply(404,{'error':'包记录不存在'})
        if path.startswith('/api/v1/inject/'):
            ident=path[len('/api/v1/inject/'):].strip('/')
            value=self.server.state.packets.injection(ident)
            if value is not None:
                value['receipt_collection']=self.server.state.packet_receipts.status(ident)
                value['destination_receipt']=self.server.state.packets.injection_receipt(value)
            return self.reply(200,value) if value is not None else self.reply(404,{'error':'注入记录不存在'})
        if path.startswith('/map/'):
            self.path='/' + self.path[len('/map/'):]
        return super().do_GET()

    def do_POST(self):
        if urlsplit(self.path).path in ('/api/v1/mobility/start','/api/v1/mobility/stop'):
            host=self.headers.get('Host');port=self.server.server_port
            if self.headers.get_all('Host')!=[host] or host not in (f'127.0.0.1:{port}',f'localhost:{port}') or self.headers.get_all('Origin')!=['http://'+host]:return self.reply(403,{'error':'loopback same origin required'})
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=65536 or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('bounded JSON required')
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict):raise ValueError('object required')
                if urlsplit(self.path).path.endswith('/start'):
                    value=self.server.state.mobility.start_request(data)
                else:
                    if data:raise ValueError('stop requires empty object')
                    value=self.server.state.mobility.stop()
                return self.reply(200,value)
            except (ValueError,TypeError,UnicodeError,TailnetError,InjectError) as exc:return self.reply(400,{'error':str(exc)})
        if urlsplit(self.path).path in ('/api/v1/replay/start','/api/v1/replay/stop'):
            host=self.headers.get('Host');port=self.server.server_port
            if self.headers.get_all('Host')!=[host] or host not in (f'127.0.0.1:{port}',f'localhost:{port}') or self.headers.get_all('Origin')!=['http://'+host]:return self.reply(403,{'error':'loopback same origin required'})
            try:
                ident=self.server.replay.start() if urlsplit(self.path).path.endswith('/start') else self.server.replay.stop()
                return self.reply(200,{'id':ident})
            except (OSError,ValueError,sqlite3.Error) as exc:return self.reply(503,{'error':str(exc)})
        if urlsplit(self.path).path=='/api/v1/inject/recheck':
            host=self.headers.get('Host');port=self.server.server_port
            if self.headers.get_all('Host')!=[host] or host not in (f'127.0.0.1:{port}',f'localhost:{port}') or self.headers.get_all('Origin')!=['http://'+host]:return self.reply(403,{'error':'loopback same origin required'})
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=4096 or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('bounded JSON required')
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict) or set(data)!={'request_id','payload_hex'}:raise ValueError('request_id and original payload_hex required')
                rid,hexdata=data['request_id'],data['payload_hex']
                if not isinstance(rid,str) or not REQUEST.fullmatch(rid) or not isinstance(hexdata,str) or not hexdata or len(hexdata)>320 or len(hexdata)%2 or any(c not in '0123456789abcdefABCDEF' for c in hexdata):raise ValueError('invalid request or payload')
                entry=self.server.state.packets.injection(rid)
                if entry is None:return self.reply(404,{'error':'injection not found'})
                raw=bytes.fromhex(hexdata); digest=hashlib.sha256(raw).hexdigest()
                if digest!=entry['payload_sha256'] or len(raw)!=entry['payload_bytes']:
                    return self.reply(400,{'error':'payload does not match original injection'})
                claim,prior=self.server.state.packets.claim_injection(rid,entry['origin'],entry['dst'],digest,len(raw))
                result=prior.get('result') if claim=='existing' and prior and prior.get('stage')=='completed' else None
                if (not isinstance(result,dict) or result.get('transport')!='tailscale' or result.get('accepted') is not True or
                        result.get('origin')!=entry['origin'] or result.get('dst')!=entry['dst'] or
                        result.get('origin_boot')!=entry['origin_boot'] or result.get('seq')!=entry['packet_seq'] or
                        result.get('request_id')!=rid or result.get('payload_sha256')!=digest):
                    return self.reply(409,{'error':'original accepted identity unavailable; no recheck'})
                candidate=dict(result,receipt_start=None,receipt_strategy='cache_or_legacy_after_send')
                queued=self.server.state.packet_receipts.enqueue(candidate,hexdata,request_id=rid,origin=entry['origin'],dst=entry['dst'])
                status=self.server.state.packet_receipts.status(rid)
                if not queued and status and status.get('reason')=='queue_full':return self.reply(503,{'ok':False,'receipt_collection':status})
                return self.reply(202 if queued else 200,{'ok':True,'queued':queued,'receipt_collection':status})
            except (ValueError,TypeError,UnicodeError) as exc:return self.reply(400,{'error':str(exc)})
        if urlsplit(self.path).path=='/api/v1/inject':
            host=self.headers.get('Host');port=self.server.server_port
            if self.headers.get_all('Host')!=[host] or host not in (f'127.0.0.1:{port}',f'localhost:{port}') or self.headers.get_all('Origin')!=['http://'+host]:return self.reply(403,{'error':'loopback same origin required'})
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=4096 or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('bounded JSON required')
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict) or set(data)!={'origin','dst','payload_hex','request_id'}:raise ValueError('origin/dst/payload_hex/request_id required')
                origin,dst,hexdata,request_id=(data[k] for k in ('origin','dst','payload_hex','request_id'))
                if not isinstance(origin,str) or not MAC.fullmatch(origin.lower()) or not isinstance(dst,str) or not MAC.fullmatch(dst.lower()) or origin.lower()==dst.lower():raise ValueError('invalid origin/dst')
                if not isinstance(request_id,str) or not REQUEST.fullmatch(request_id) or not isinstance(hexdata,str) or not hexdata or len(hexdata)%2 or any(c not in '0123456789abcdefABCDEF' for c in hexdata):raise ValueError('invalid request or payload')
                raw=bytes.fromhex(hexdata); digest=hashlib.sha256(raw).hexdigest()
                claim, prior=self.server.state.packets.claim_injection(request_id,origin.lower(),dst.lower(),digest,len(raw))
                if claim=='conflict':return self.reply(409,{'ok':False,'error':'request_id already belongs to different content; no send'})
                if claim=='legacy':return self.reply(409,{'ok':False,'error':'old request_id already exists; outcome unknown, no resend'})
                if claim=='existing':
                    if prior['stage']=='completed':return self.reply(200,{'ok':True,'injection':self.server.state.packets.injection(request_id),'result':prior['result']})
                    return self.reply(409,{'ok':False,'error':'request already reserved; outcome pending or unknown, no resend'})
                try:
                    result=self.server.state.injector.send(origin,dst,hexdata,request_id)
                except Exception as exc:
                    self.server.state.packets.finish_injection(request_id,error=str(exc))
                    raise
                for record in result.get('records', []):
                    try:
                        self.server.state.packets.add(record, data['origin'].lower(), source='uart_injection')
                    except (ValueError, TypeError):
                        pass
                # Only actual board records enter packets/outbox; PC submission is recorded separately.
                self.server.state.packets.finish_injection(request_id,result=result)
                self.server.state.packet_receipts.enqueue(result,hexdata,request_id=request_id,
                                                          origin=origin.lower(),dst=dst.lower())
                return self.reply(200,{'ok':True,'injection':self.server.state.packets.injection(data['request_id']),'result':result})
            except InjectNotConfigured as exc:return self.reply(409,{'ok':False,'code':exc.code,'error':str(exc)})
            except InjectInvalid as exc:return self.reply(400,{'ok':False,'code':exc.code,'error':str(exc)})
            except InjectError as exc:return self.reply(503,{'ok':False,'code':exc.code,'error':str(exc)})
            except (ValueError,TypeError,UnicodeError) as exc:return self.reply(400,{'ok':False,'error':str(exc)})
        # A board host (the Pi that owns the serial link) pushes packet records here. This is
        # the out-of-band management channel: it carries what the radio cannot, and must
        # never be presented as data that travelled over 470 MHz.
        if urlsplit(self.path).path=='/api/v1/records':
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=65536:raise ValueError('bounded JSON required')
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict) or not isinstance(data.get('records'),list):raise ValueError('records list required')
                observer=str(data.get('observer','')).lower()
                stored=0
                for record in data['records'][:64]:
                    try:
                        if self.server.state.packets.add(record, observer, source='pi_bridge'):
                            stored+=1
                    except (ValueError, TypeError):
                        continue
                return self.reply(200,{'ok':True,'stored':stored,'capture':self.server.state.packets.status()})
            except (ValueError, TypeError, UnicodeError) as exc:
                return self.reply(400,{'ok':False,'error':str(exc)})
        if urlsplit(self.path).path=='/api/v1/upload/retry':
            self.close_connection=True
            host=self.headers.get('Host');port=self.server.server_port
            if self.headers.get_all('Host')!=[host] or host not in (f'127.0.0.1:{port}',f'localhost:{port}') or self.headers.get_all('Origin')!=['http://'+host]:return self.reply(403,{'error':'loopback same origin required'})
            ok,result=self.server.state.uploader.retry()
            return self.reply(200,{'ok':True,'eligible':result}) if ok else self.reply(501,{'ok':False,'reason':result})
        if urlsplit(self.path).path=='/api/v1/lora/sources/select':
            host=self.headers.get('Host');port=self.server.server_port
            if self.headers.get_all('Host')!=[host] or host not in (f'127.0.0.1:{port}',f'localhost:{port}') or self.headers.get_all('Origin')!=['http://'+host]:return self.reply(403,{'error':'loopback same origin required'})
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=2048 or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('bounded JSON required')
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict) or set(data)!={'source_id'}:raise ValueError('source_id required')
                return self.reply(200,self.server.sources.select(data['source_id']))
            except (ValueError,TypeError,UnicodeError) as exc:return self.reply(400,{'error':str(exc)})
        return self.reply(404, {'error':'控制入口未启用'})


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port',type=int,default=8794)
    p.add_argument('--host',default='127.0.0.1',help='bind address; the board host pushes records over the tailnet')
    p.add_argument('--pc-port',type=int,default=8791)
    p.add_argument('--output',required=True,type=Path)
    p.add_argument('--production-output',action='store_true',help='allow a new explicit production run directory')
    p.add_argument('--fleet',type=Path,help='same validated fleet configuration passed by launcher')
    p.add_argument('--registry',type=Path,help='read-only runtime node registry')
    p.add_argument('--recovery-file',type=Path,help='read-only supervisor health state')
    p.add_argument('--replay-db',type=Path,help='isolated replay database; default is data/studio-replay.sqlite3')
    p.add_argument('--packets-db',type=Path,help='durable packet database; default is data/packets.sqlite3')
    p.add_argument('--inject-config',type=Path,help='explicit UART injection ports; default is data/inject.json')
    p.add_argument('--topology-port',type=int,default=8780)
    p.add_argument('--udp-port',type=int,default=1680)
    p.add_argument('--gateway-mode',choices=['remote','legacy_local','node_serial'],default='legacy_local')
    p.add_argument('--gateway-eui')
    p.add_argument('--node-mac')
    p.add_argument('--serial-location')
    p.add_argument('--serial-port')
    p.add_argument('--serial-lease-dir')
    p.add_argument('--candidate-host',action='append',default=[])
    p.add_argument('--remote-http-port',type=int,default=8780)
    p.add_argument('--discovery-port',type=int,default=8781)
    p.add_argument('--stop-file',type=Path)
    args=p.parse_args()
    out=args.output.resolve()
    # ROOT is app/services inside the delivery package and the repository root in the dev
    # tree, so try both places instead of assuming one layout.
    def _first(*paths):
        for candidate in paths:
            if candidate.is_file():return candidate
        return paths[-1]
    fleet_path=args.fleet or _first(ROOT/'data/fleet.json',ROOT/'config/fleet.default.json',ROOT.parent.parent/'config/fleet.default.json')
    try:
        read_nodes(fleet_path)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        p.error('fleet configuration invalid: '+str(exc))
    out.mkdir(parents=True,exist_ok=False)
    state=Studio(out,args.pc_port,packets_db=args.packets_db or ROOT/'data'/'packets.sqlite3',
                 injector=SerialInjector(args.inject_config or ROOT/'data'/'inject.json'))
    # Assets live under research/ in the development tree and next to the service code in
    # the delivery package; pick whichever exists.
    static_dir=ROOT/'research/agent_native_network/mobile_gateway'
    if not static_dir.is_dir():static_dir=ROOT/'assets/mobile_gateway'
    server=Gateway((args.host,args.port),state,static_dir)
    server.RequestHandlerClass=StudioHandler
    server.fleet_path=fleet_path
    server.registry_path=args.registry or ROOT/'data/registry.json'
    server.recovery_path=args.recovery_file or ROOT/'data/studio-recovery.json'
    server.gateway_topology=f'http://127.0.0.1:{args.topology_port}/api/v1/lora/topology'
    if args.gateway_mode=='remote' and not args.gateway_eui:p.error('remote gateway EUI required')
    class LocalTopology:
        def topology(self):return get_json(server.gateway_topology)
    server.sources=Sources(udp_port=args.udp_port if args.gateway_mode!='legacy_local' else None)
    server.serial=SerialDiscovery(server.sources,args.serial_lease_dir,node_mac=args.node_mac,location=args.serial_location,port=args.serial_port) if args.serial_lease_dir else None
    if args.gateway_eui and args.candidate_host:server.sources.add('http',RemoteGateway(args.gateway_eui,args.candidate_host,args.remote_http_port,args.discovery_port),'HTTP 接收器')
    if args.gateway_mode=='legacy_local':server.sources.add('legacy',LocalTopology(),'本机 UDP 接收器')
    server.remote=server.sources
    server.replay=Replay(args.replay_db or ROOT/'data'/'studio-replay.sqlite3',server.sources.topology)
    def halt(*_):
        threading.Thread(target=server.shutdown,daemon=True).start()
    for sig in (signal.SIGINT,signal.SIGTERM):
        signal.signal(sig,halt)
    done=threading.Event()
    def watch():
        while not done.wait(.25):
            if args.stop_file and args.stop_file.exists():
                halt()
                return
    threading.Thread(target=watch,daemon=True).start()
    meta=dict(pid=__import__('os').getpid(),url=f'http://127.0.0.1:{args.port}/',serial_opens_at_start=0,
              lora_serial_owner='none; gateway UDP service owns reception',
              host_physical_business_generator=False)
    (out/'PROCESS.json').write_text(json.dumps(meta,indent=2),encoding='utf-8')
    print(json.dumps(meta),flush=True)
    try:
        server.serve_forever(poll_interval=.2)
    finally:
        done.set()
        server.server_close()
        server.replay.close()
        if server.serial:server.serial.close()
        server.sources.close()
        state.close()


if __name__=='__main__':
    main()

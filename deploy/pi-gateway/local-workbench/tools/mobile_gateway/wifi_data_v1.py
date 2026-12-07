"""Bounded single-hop Pi Wi-Fi host messages. Never opens the board UART.

Explicit configuration and Linux interface binding are mandatory. Host receipt is
not board application receipt. No automatic replay, transport fallback or routing.
"""
import argparse
import hashlib
import hmac
import ipaddress
import json
import os
import re
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path

MAC=re.compile(r'^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$')
NAME=re.compile(r'^[A-Za-z0-9_-]{1,64}$')
REQUEST=re.compile(r'^[A-Za-z0-9_-]{8,64}$')
IFACE=re.compile(r'^[A-Za-z0-9_.-]{1,15}$')
MAX_FRAME=2048
MAX_PAYLOAD=160
MAX_STORED=10000

class WifiDataError(ValueError): pass

def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')
def address(value):
    if not isinstance(value,str):raise WifiDataError('invalid configured IPv4')
    try: result=ipaddress.IPv4Address(value)
    except (ipaddress.AddressValueError,TypeError): raise WifiDataError('invalid configured IPv4') from None
    if result.is_unspecified or result.is_multicast or result.is_loopback or result.is_link_local or result.is_reserved:
        raise WifiDataError('invalid configured IPv4')
    return str(result)

def load_config(path):
    try: doc=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError,ValueError,UnicodeError): raise WifiDataError('configuration unavailable or invalid') from None
    if not isinstance(doc,dict) or set(doc)!={'schema','self','peers'} or doc['schema']!='network.wifi-host.v1':raise WifiDataError('invalid configuration')
    this=doc['self']; peers=doc['peers']
    if not isinstance(this,dict) or set(this)!={'node','host','interface','wifi_mac','ip','prefix','port'} or not isinstance(peers,list) or not 1<=len(peers)<=32:raise WifiDataError('invalid configuration')
    if not isinstance(this['node'],str) or not MAC.fullmatch(this['node']) or int(this['node'][:2],16)&1 or this['node']=='00:00:00:00:00:00':raise WifiDataError('invalid self identity')
    if not isinstance(this['host'],str) or not NAME.fullmatch(this['host']) or this['interface']!='wlan1' or not isinstance(this['wifi_mac'],str) or not MAC.fullmatch(this['wifi_mac']) or int(this['wifi_mac'][:2],16)&1 or this['wifi_mac']=='00:00:00:00:00:00' or type(this['port']) is not int or not 1<=this['port']<=65535 or type(this['prefix']) is not int or not 1<=this['prefix']<=30:raise WifiDataError('invalid self identity')
    this=dict(this,ip=address(this['ip']));subnet=ipaddress.IPv4Network(this['ip']+'/'+str(this['prefix']),strict=False);result={}; hosts={this['host']};ips={this['ip']};wifi_macs={this['wifi_mac']}
    if ipaddress.IPv4Address(this['ip']) in (subnet.network_address,subnet.broadcast_address):raise WifiDataError('invalid self address')
    for peer in peers:
        if not isinstance(peer,dict) or set(peer)!={'node','host','wifi_mac','ip','port','key_hex'}:raise WifiDataError('invalid peer')
        node,host=peer['node'],peer['host']
        if not isinstance(node,str) or not MAC.fullmatch(node) or int(node[:2],16)&1 or node=='00:00:00:00:00:00' or node==this['node'] or node in result or not isinstance(host,str) or not NAME.fullmatch(host) or host in hosts:raise WifiDataError('duplicate or invalid identity')
        ip=address(peer['ip'])
        wifi_mac=peer['wifi_mac']
        if not isinstance(wifi_mac,str) or not MAC.fullmatch(wifi_mac) or int(wifi_mac[:2],16)&1 or wifi_mac=='00:00:00:00:00:00' or wifi_mac in wifi_macs:raise WifiDataError('duplicate or invalid Wi-Fi identity')
        if ip in ips or ipaddress.IPv4Address(ip) not in subnet or ipaddress.IPv4Address(ip) in (subnet.network_address,subnet.broadcast_address) or type(peer['port']) is not int or not 1<=peer['port']<=65535:raise WifiDataError('duplicate or invalid address')
        key=peer['key_hex']
        if not isinstance(key,str) or not re.fullmatch(r'[0-9a-fA-F]{64,128}',key) or len(key)%2:raise WifiDataError('invalid peer key')
        result[node]=dict(node=node,host=host,wifi_mac=wifi_mac,ip=ip,port=peer['port'],key=bytes.fromhex(key));hosts.add(host);ips.add(ip);wifi_macs.add(wifi_mac)
    return {'self':this,'peers':result}

def signed(body,key):
    wire=canonical({'body':body,'tag':hmac.new(key,canonical(body),hashlib.sha256).hexdigest()})
    if len(wire)>MAX_FRAME:raise WifiDataError('frame too large')
    return wire

def unpack(wire,key):
    if not isinstance(wire,bytes) or len(wire)>MAX_FRAME:raise WifiDataError('invalid frame')
    try: outer=json.loads(wire.decode('ascii'))
    except (UnicodeError,ValueError):raise WifiDataError('invalid frame') from None
    if not isinstance(outer,dict) or set(outer)!={'body','tag'} or not isinstance(outer['body'],dict) or not isinstance(outer['tag'],str):raise WifiDataError('invalid frame')
    tag=hmac.new(key,canonical(outer['body']),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(tag,outer['tag']):raise WifiDataError('frame authentication failed')
    return outer['body']

def bind_interface(sock,local):
    opt=getattr(socket,'SO_BINDTODEVICE',None)
    if not sys.platform.startswith('linux') or opt is None:raise WifiDataError('interface binding unavailable')
    try:
        actual=Path('/sys/class/net',local['interface'],'address').read_text(encoding='ascii').strip().lower()
        if actual!=local['wifi_mac']:raise WifiDataError('local Wi-Fi identity mismatch')
        sock.setsockopt(socket.SOL_SOCKET,opt,local['interface'].encode('ascii')+b'\0')
    except OSError:raise WifiDataError('interface binding failed') from None

def open_db(path):
    db=sqlite3.connect(str(path),timeout=5,isolation_level=None)
    db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA synchronous=FULL')
    db.executescript('''CREATE TABLE IF NOT EXISTS wifi_host_messages (
       origin TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
       destination TEXT NOT NULL, payload BLOB NOT NULL, received_at_ms INTEGER NOT NULL,
       PRIMARY KEY(origin,request_id));
       CREATE TABLE IF NOT EXISTS wifi_host_outbound (
       request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, state TEXT NOT NULL, result_json TEXT);
       CREATE TABLE IF NOT EXISTS wifi_board_reservations (
       request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, state TEXT NOT NULL, identity_json TEXT);
       CREATE TABLE IF NOT EXISTS wifi_board_inbound (
       origin TEXT NOT NULL, request_id TEXT NOT NULL, origin_boot INTEGER NOT NULL, seq INTEGER NOT NULL,
       fingerprint TEXT NOT NULL, body_json TEXT NOT NULL, state TEXT NOT NULL, result_json TEXT,
       PRIMARY KEY(origin,request_id), UNIQUE(origin,origin_boot,seq));
       CREATE TABLE IF NOT EXISTS wifi_medium_intents (
       request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
       selected_medium TEXT, decision_json TEXT NOT NULL, result_json TEXT);
       CREATE TABLE IF NOT EXISTS wifi_selection_cadence (
       peer TEXT PRIMARY KEY, counter INTEGER NOT NULL);''')
    return db

def request_body(config,peer,request_id,payload):
    if not isinstance(request_id,str) or not REQUEST.fullmatch(request_id):raise WifiDataError('invalid request id')
    if not isinstance(payload,bytes) or not 1<=len(payload)<=MAX_PAYLOAD:raise WifiDataError('invalid payload')
    return {'v':1,'kind':'data','request_id':request_id,'origin':config['self']['node'],'origin_host':config['self']['host'],
            'dst':peer['node'],'dst_host':peer['host'],'payload_hex':payload.hex(),'payload_sha256':hashlib.sha256(payload).hexdigest()}

def ordinary_board_payload(payload):
    return not (len(payload)>=4 and payload[:4] in (b'FG02',b'FLW2'))

def host_ack(body):
    keys=('request_id','origin','dst','origin_host','dst_host','payload_sha256')
    result={'v':body['v'],'kind':'host_receipt',**{k:body[k] for k in keys}}
    if body['v']==2:result.update(origin_boot=body['origin_boot'],seq=body['seq'],destination_boot=body['destination_boot'])
    return result

def receive_frame(config,db,wire,remote_ip):
    peers=[p for p in config['peers'].values() if p['ip']==remote_ip]
    if len(peers)!=1:raise WifiDataError('unknown source')
    peer=peers[0];body=unpack(wire,peer['key']);this=config['self']
    keys={'v','kind','request_id','origin','origin_host','dst','dst_host','payload_hex','payload_sha256'}
    if type(body.get('v')) is not int or body['v'] not in (1,2):raise WifiDataError('invalid version')
    if body['v']==2:keys|={'origin_boot','seq','destination_boot'}
    if set(body)!=keys or body['kind']!='data' or body['origin']!=peer['node'] or body['origin_host']!=peer['host'] or body['dst']!=this['node'] or body['dst_host']!=this['host'] or not isinstance(body['request_id'],str) or not REQUEST.fullmatch(body['request_id']):raise WifiDataError('identity or request mismatch')
    if body['v']==2 and any(type(body[k]) is not int or not 1<=body[k]<=0xffffffff for k in ('origin_boot','seq','destination_boot')):raise WifiDataError('invalid board identity')
    hx=body['payload_hex']
    if not isinstance(hx,str) or not re.fullmatch(r'(?:[0-9a-f]{2}){1,160}',hx):raise WifiDataError('invalid payload')
    raw=bytes.fromhex(hx);digest=hashlib.sha256(raw).hexdigest()
    if body['v']==2 and not ordinary_board_payload(raw):raise WifiDataError('unsupported_control_payload')
    if body['payload_sha256']!=digest:raise WifiDataError('payload mismatch')
    fingerprint=hashlib.sha256(canonical(body)).hexdigest()
    try:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT fingerprint FROM wifi_host_messages WHERE origin=? AND request_id=?',(body['origin'],body['request_id'])).fetchone()
        if row is not None and row[0]!=fingerprint:raise WifiDataError('request identity conflict')
        if row is None:
            if db.execute('SELECT count(*) FROM wifi_host_messages').fetchone()[0]>=MAX_STORED:raise WifiDataError('receiver capacity exhausted')
            db.execute('INSERT INTO wifi_host_messages VALUES(?,?,?,?,?,?)',(body['origin'],body['request_id'],fingerprint,body['dst'],raw,int(time.time()*1000)))
            if body['v']==2:
                try:db.execute('INSERT INTO wifi_board_inbound VALUES(?,?,?,?,?,?,?,NULL)',(body['origin'],body['request_id'],body['origin_boot'],body['seq'],fingerprint,canonical(body).decode('ascii'),'pending'))
                except sqlite3.IntegrityError:raise WifiDataError('board identity already reserved') from None
        db.execute('COMMIT')
    except Exception:
        if db.in_transaction:db.execute('ROLLBACK')
        raise
    return signed(host_ack(body),peer['key'])

def send_once(config,db,destination,request_id,payload,*,timeout=3,socket_factory=socket.socket,binder=bind_interface):
    peer=config['peers'].get(destination)
    if peer is None:raise WifiDataError('destination not configured')
    if not isinstance(timeout,(int,float)) or isinstance(timeout,bool) or not 0<timeout<=30:raise WifiDataError('invalid timeout')
    body=request_body(config,peer,request_id,payload)
    return _send_body(config,db,peer,body,timeout=timeout,socket_factory=socket_factory,binder=binder)

def _send_body(config,db,peer,body,*,timeout,socket_factory,binder):
    destination=body['dst'];request_id=body['request_id'];wire=signed(body,peer['key']);fingerprint=hashlib.sha256(canonical(body)).hexdigest()
    db.execute('BEGIN IMMEDIATE')
    try:
        row=db.execute('SELECT fingerprint,state,result_json FROM wifi_host_outbound WHERE request_id=?',(request_id,)).fetchone()
        if row:
            if row[0]!=fingerprint:raise WifiDataError('request identity conflict')
            db.execute('COMMIT')
            return json.loads(row[2]) if row[1] in ('received','not_sent') and row[2] else {'state':'unknown','reason':'prior_attempt_no_retry','request_id':request_id}
        if db.execute('SELECT count(*) FROM wifi_host_outbound').fetchone()[0]>=MAX_STORED:raise WifiDataError('sender capacity exhausted')
        db.execute('INSERT INTO wifi_host_outbound VALUES(?,?,?,NULL)',(request_id,fingerprint,'inflight'));db.execute('COMMIT')
    except Exception:
        if db.in_transaction:db.execute('ROLLBACK')
        raise
    result={'state':'unknown','reason':'no_valid_host_receipt','request_id':request_id,'requested_medium':'wifi_host','observed_medium':None,'destination':destination}
    if body['v']==2:result.update(origin=body['origin'],origin_boot=body['origin_boot'],seq=body['seq'],destination_boot=body['destination_boot'],payload_sha256=body['payload_sha256'])
    attempted=False
    try:
        with socket_factory(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            binder(sock,config['self']);sock.bind((config['self']['ip'],0));sock.setsockopt(socket.IPPROTO_IP,socket.IP_TTL,1);sock.settimeout(timeout)
            attempted=True;sent=sock.sendto(wire,(peer['ip'],peer['port']))
            if sent!=len(wire):raise OSError('partial datagram')
            response,remote=sock.recvfrom(MAX_FRAME+1)
            if remote[0]!=peer['ip'] or remote[1]!=peer['port']:raise WifiDataError('receipt source mismatch')
            ack=unpack(response,peer['key']);expected=host_ack(body)
            if ack!=expected or type(ack.get('v')) is not int:raise WifiDataError('receipt identity mismatch')
            result.update(state='wifi_host_received',reason=None,observed_medium='wifi_host')
    except (OSError,WifiDataError):
        if not attempted:result.update(state='not_sent',reason='local_preflight_failed')
    if result['state'] in ('wifi_host_received','not_sent'):
        db.execute('UPDATE wifi_host_outbound SET state=?,result_json=? WHERE request_id=?',('received' if result['state']=='wifi_host_received' else 'not_sent',json.dumps(result,separators=(',',':')),request_id))
    return result

def reserve_board(config,db,destination,request_id,payload,*,expected_boot,destination_boot,reserve):
    """Reserve once via the sole UART owner; an unknown reply is never retried."""
    peer=config['peers'].get(destination)
    if peer is None:raise WifiDataError('destination not configured')
    base=request_body(config,peer,request_id,payload)
    if not ordinary_board_payload(payload):raise WifiDataError('unsupported_control_payload')
    if any(type(v) is not int or not 1<=v<=0xffffffff for v in (expected_boot,destination_boot)):
        raise WifiDataError('invalid board boot')
    wanted={'body':base,'expected_boot':expected_boot,'destination_boot':destination_boot}
    fingerprint=hashlib.sha256(canonical(wanted)).hexdigest()
    db.execute('BEGIN IMMEDIATE')
    try:
        old=db.execute('SELECT fingerprint,state,identity_json FROM wifi_board_reservations WHERE request_id=?',(request_id,)).fetchone()
        if old:
            if old[0]!=fingerprint:raise WifiDataError('request identity conflict')
            db.execute('COMMIT')
            return json.loads(old[2]) if old[1]=='reserved' and old[2] else {'state':'unknown','reason':'reserve_outcome_unknown_no_retry','request_id':request_id}
        if db.execute('SELECT count(*) FROM wifi_board_reservations').fetchone()[0]>=MAX_STORED:raise WifiDataError('sender capacity exhausted')
        db.execute('INSERT INTO wifi_board_reservations VALUES(?,?,?,NULL)',(request_id,fingerprint,'inflight'));db.execute('COMMIT')
    except Exception:
        if db.in_transaction:db.execute('ROLLBACK')
        raise
    try:
        reply=reserve({'expected_boot':expected_boot,'dst':destination,'payload_hex':payload.hex()})
        if (not isinstance(reply,dict) or reply.get('ok') is not True or reply.get('cmd')!='wifi_reserve' or
            reply.get('node_id')!=base['origin'] or type(reply.get('boot_id')) is not int or reply['boot_id']!=expected_boot or reply.get('origin')!=base['origin'] or
            type(reply.get('origin_boot')) is not int or reply['origin_boot']!=expected_boot or reply.get('dst')!=destination or
            type(reply.get('packet_seq')) is not int or not 1<=reply['packet_seq']<=0xffffffff):
            raise WifiDataError('reserve reply unverified')
        body=dict(base,v=2,origin_boot=expected_boot,seq=reply['packet_seq'],destination_boot=destination_boot)
        result={'state':'reserved','request_id':request_id,'body':body}
        db.execute('UPDATE wifi_board_reservations SET state=?,identity_json=? WHERE request_id=?',('reserved',json.dumps(result,separators=(',',':')),request_id))
        return result
    except Exception:
        return {'state':'unknown','reason':'reserve_outcome_unknown_no_retry','request_id':request_id}

def send_board_once(config,db,request_id,*,timeout=3,socket_factory=socket.socket,binder=bind_interface):
    """Send only a persisted board allocation; never allocate or retry implicitly."""
    if not isinstance(timeout,(int,float)) or isinstance(timeout,bool) or not 0<timeout<=30:raise WifiDataError('invalid timeout')
    row=db.execute('SELECT state,identity_json FROM wifi_board_reservations WHERE request_id=?',(request_id,)).fetchone()
    if not row or row[0]!='reserved' or not row[1]:raise WifiDataError('board reservation unavailable')
    value=json.loads(row[1]);body=value['body'];peer=config['peers'].get(body['dst'])
    if peer is None or body['origin']!=config['self']['node'] or body['origin_host']!=config['self']['host'] or body['dst_host']!=peer['host']:
        raise WifiDataError('board reservation configuration changed')
    return _send_body(config,db,peer,body,timeout=timeout,socket_factory=socket_factory,binder=binder)

def wifi_medium_proof(db,request_id,board_status):
    """Wi-Fi proof requires both host ACK and target board first-ingress evidence."""
    row=db.execute('SELECT r.identity_json,o.result_json FROM wifi_board_reservations r JOIN wifi_host_outbound o ON o.request_id=r.request_id WHERE r.request_id=? AND r.state=? AND o.state=?',(request_id,'reserved','received')).fetchone()
    if not row or not row[0] or not row[1]:return None
    try:body=json.loads(row[0])['body'];result=json.loads(row[1])
    except (ValueError,KeyError,TypeError):return None
    if (not isinstance(body,dict) or not isinstance(result,dict) or not {'origin','origin_boot','seq','dst','destination_boot','payload_sha256'}<=set(body) or
        result.get('state')!='wifi_host_received' or result.get('observed_medium')!='wifi_host' or
        result.get('request_id')!=request_id or result.get('origin')!=body['origin'] or
        result.get('origin_boot')!=body['origin_boot'] or result.get('seq')!=body['seq'] or
        result.get('destination')!=body['dst'] or result.get('destination_boot')!=body['destination_boot'] or
        result.get('payload_sha256')!=body['payload_sha256'] or not isinstance(board_status,dict) or
        board_status.get('state')!='wifi_board_recorded' or board_status.get('wifi_board_receipt')!='recorded' or
        board_status.get('request_id')!=request_id or board_status.get('origin')!=body['origin'] or
        type(board_status.get('origin_boot')) is not int or board_status['origin_boot']!=body['origin_boot'] or
        type(board_status.get('seq')) is not int or board_status['seq']!=body['seq'] or board_status.get('dst')!=body['dst'] or
        type(board_status.get('destination_boot')) is not int or board_status['destination_boot']!=body['destination_boot'] or
        board_status.get('payload_sha256')!=body['payload_sha256']):return None
    return {'medium':'wifi_host','kind':'wifi_board_first_ingress','request_id':request_id,
            'origin':body['origin'],'origin_boot':body['origin_boot'],'seq':body['seq'],
            'dst':body['dst'],'payload_sha256':body['payload_sha256']}

def ingress_board_once(config,db,origin,request_id,*,ingress):
    """One durable board ingress attempt through the existing UART owner."""
    db.execute('BEGIN IMMEDIATE')
    try:
        row=db.execute('SELECT body_json,state,result_json FROM wifi_board_inbound WHERE origin=? AND request_id=?',(origin,request_id)).fetchone()
        if not row:raise WifiDataError('host receipt unavailable')
        if row[1]!='pending':
            db.execute('COMMIT')
            return json.loads(row[2]) if row[1]=='recorded' and row[2] else {'state':'unknown','reason':'ingress_outcome_unknown_no_retry'}
        db.execute('UPDATE wifi_board_inbound SET state=? WHERE origin=? AND request_id=?',('inflight',origin,request_id));db.execute('COMMIT')
    except Exception:
        if db.in_transaction:db.execute('ROLLBACK')
        raise
    body=json.loads(row[0]);args={k:body[k] for k in ('origin','origin_boot','seq','dst','destination_boot','payload_hex')}
    try:
        reply=ingress(args)
        if (not isinstance(reply,dict) or reply.get('ok') is not True or reply.get('cmd')!='wifi_ingress' or
            reply.get('node_id')!=config['self']['node'] or type(reply.get('boot_id')) is not int or reply.get('boot_id')!=body['destination_boot'] or
            any(type(reply.get(k)) is not int for k in ('origin_boot','seq','destination_boot')) or
            reply.get('wifi_board_receipt') not in ('recorded','duplicate_verified') or
            any(reply.get(k)!=v for k,v in args.items())):
            raise WifiDataError('board receipt unverified')
        result={'state':'wifi_board_recorded','request_id':request_id,'origin':origin,'origin_boot':body['origin_boot'],
                'seq':body['seq'],'dst':body['dst'],'destination_boot':body['destination_boot'],'payload_sha256':body['payload_sha256'],
                'wifi_board_receipt':reply['wifi_board_receipt'],'wifi_first_delivery':reply['wifi_board_receipt']=='recorded'}
        db.execute('UPDATE wifi_board_inbound SET state=?,result_json=? WHERE origin=? AND request_id=?',('recorded',json.dumps(result,separators=(',',':')),origin,request_id))
        return result
    except Exception:
        return {'state':'unknown','reason':'ingress_outcome_unknown_no_retry'}

def status_query_body(body):
    keys=('request_id','origin','origin_host','dst','dst_host','origin_boot','seq','destination_boot','payload_sha256')
    return {'v':2,'kind':'board_status',**{k:body[k] for k in keys}}

def receive_board_status(config,db,wire,remote_ip):
    """Authenticated read-only status of one already persisted v2 identity."""
    peers=[p for p in config['peers'].values() if p['ip']==remote_ip]
    if len(peers)!=1:raise WifiDataError('unknown source')
    peer=peers[0];query=unpack(wire,peer['key'])
    keys={'v','kind','request_id','origin','origin_host','dst','dst_host','origin_boot','seq','destination_boot','payload_sha256'}
    if (set(query)!=keys or type(query.get('v')) is not int or query['v']!=2 or query['kind']!='board_status' or
        query['origin']!=peer['node'] or query['origin_host']!=peer['host'] or query['dst']!=config['self']['node'] or
        query['dst_host']!=config['self']['host'] or not isinstance(query['request_id'],str) or not REQUEST.fullmatch(query['request_id']) or
        any(type(query[k]) is not int or not 1<=query[k]<=0xffffffff for k in ('origin_boot','seq','destination_boot'))):
        raise WifiDataError('identity or request mismatch')
    row=db.execute('SELECT body_json,state,result_json FROM wifi_board_inbound WHERE origin=? AND request_id=?',(query['origin'],query['request_id'])).fetchone()
    status='unknown';receipt_kind=None
    if row:
        body=json.loads(row[0])
        if status_query_body(body)!=query:raise WifiDataError('identity or request mismatch')
        if row[1]=='recorded' and row[2]:
            recorded=json.loads(row[2]);receipt_kind=recorded.get('wifi_board_receipt') if isinstance(recorded,dict) else None
            if receipt_kind in ('recorded','duplicate_verified'):status='wifi_board_recorded'
            else:receipt_kind=None
    return signed(dict(query,kind='board_status_result',state=status,wifi_board_receipt=receipt_kind),peer['key'])

def query_board_status(config,db,request_id,*,timeout=3,socket_factory=socket.socket,binder=bind_interface):
    """Read target-host evidence without resending the business message."""
    if not isinstance(timeout,(int,float)) or isinstance(timeout,bool) or not 0<timeout<=30:raise WifiDataError('invalid timeout')
    row=db.execute('SELECT state,identity_json FROM wifi_board_reservations WHERE request_id=?',(request_id,)).fetchone()
    if not row or row[0]!='reserved' or not row[1]:raise WifiDataError('board reservation unavailable')
    body=json.loads(row[1])['body'];peer=config['peers'].get(body['dst'])
    if peer is None or body['origin']!=config['self']['node'] or body['origin_host']!=config['self']['host'] or body['dst_host']!=peer['host']:
        raise WifiDataError('board reservation configuration changed')
    query=status_query_body(body);result={'state':'unknown','request_id':request_id,'coverage':'unknown'}
    try:
        with socket_factory(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            binder(sock,config['self']);sock.bind((config['self']['ip'],0));sock.setsockopt(socket.IPPROTO_IP,socket.IP_TTL,1);sock.settimeout(timeout)
            frame=signed(query,peer['key'])
            if sock.sendto(frame,(peer['ip'],peer['port']))!=len(frame):raise OSError('partial datagram')
            wire,remote=sock.recvfrom(MAX_FRAME+1)
            if remote!=(peer['ip'],peer['port']):raise WifiDataError('status source mismatch')
            value=unpack(wire,peer['key']);state=value.get('state');receipt=value.get('wifi_board_receipt');expected=dict(query,kind='board_status_result',state=state,wifi_board_receipt=receipt)
            if value!=expected or state not in ('unknown','wifi_board_recorded') or (state=='unknown' and receipt is not None) or (state=='wifi_board_recorded' and receipt not in ('recorded','duplicate_verified')) or type(value.get('v')) is not int or any(type(value.get(k)) is not int for k in ('origin_boot','seq','destination_boot')):raise WifiDataError('status identity mismatch')
            if state=='wifi_board_recorded':result.update(state=state,origin=body['origin'],origin_boot=body['origin_boot'],seq=body['seq'],dst=body['dst'],destination_boot=body['destination_boot'],payload_sha256=body['payload_sha256'],wifi_board_receipt=receipt,wifi_first_delivery=receipt=='recorded')
    except (OSError,WifiDataError):pass
    return result

def owner_request(node,cmd,args,request_id,*,socket_path=None,socket_factory=socket.socket,timeout=15):
    """One constrained local request to the existing serial owner, never UART."""
    if cmd not in ('wifi_reserve','wifi_ingress') or not isinstance(node,str) or not MAC.fullmatch(node) or not isinstance(request_id,str) or not REQUEST.fullmatch(request_id) or not isinstance(args,dict):
        raise WifiDataError('invalid owner request')
    path=socket_path or os.path.expanduser('~/eora/tailnet-control.sock')
    request=canonical({'request_id':request_id,'expected_mac':node,'cmd':cmd,'args':args})+b'\n'
    if len(request)>8192:raise WifiDataError('owner request too large')
    try:
        with socket_factory(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout);conn.connect(path);conn.sendall(request);data=b''
            while b'\n' not in data and len(data)<=16384:
                part=conn.recv(4096)
                if not part:break
                data+=part
        if len(data)>16384 or b'\n' not in data:raise WifiDataError('owner response unknown')
        result=json.loads(data.split(b'\n',1)[0]);reply=result.get('reply') if isinstance(result,dict) else None
        if result.get('ok') is not True or not isinstance(reply,dict) or reply.get('ok') is not True or reply.get('node_id')!=node or reply.get('cmd')!=cmd:
            raise WifiDataError('owner rejected or response unknown')
        return reply
    except (OSError,ValueError,UnicodeError,AttributeError):raise WifiDataError('owner response unknown') from None

def owner_id(prefix,origin,request_id):
    return prefix+hashlib.sha256((origin+'\0'+request_id).encode('ascii')).hexdigest()[:40]

def board_ingress_worker(config,db_path,stop,*,owner=owner_request):
    """Process only durable pending host messages; inflight is never retried."""
    db=open_db(db_path)
    try:
        while not stop.is_set():
            try:
                row=db.execute("SELECT origin,request_id FROM wifi_board_inbound WHERE state='pending' ORDER BY rowid LIMIT 1").fetchone()
                if not row:stop.wait(.5);continue
                origin,rid=row
                ingress_board_once(config,db,origin,rid,ingress=lambda args:owner(config['self']['node'],'wifi_ingress',args,owner_id('wfi_',origin,rid)))
            except sqlite3.Error:stop.wait(.5)
    finally:db.close()

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--config',required=True);p.add_argument('--db',required=True)
    sub=p.add_subparsers(dest='op',required=True);r=sub.add_parser('receive');r.add_argument('--board-ingress',action='store_true');s=sub.add_parser('send');s.add_argument('--dst',required=True);s.add_argument('--request-id',required=True);s.add_argument('--payload-hex',required=True)
    b=sub.add_parser('send-board');b.add_argument('--dst',required=True);b.add_argument('--request-id',required=True);b.add_argument('--payload-hex',required=True);b.add_argument('--source-boot',type=int,required=True);b.add_argument('--destination-boot',type=int,required=True)
    q=sub.add_parser('board-status');q.add_argument('--request-id',required=True)
    a=p.parse_args(argv)
    try:
        cfg=load_config(a.config);db=open_db(a.db)
        try:
            if a.op=='board-status':
                value=query_board_status(cfg,db,a.request_id);print(json.dumps(value,ensure_ascii=True));return 0 if value['state']=='wifi_board_recorded' else 2
            if a.op in ('send','send-board'):
                try:payload=bytes.fromhex(a.payload_hex)
                except ValueError:raise WifiDataError('invalid payload') from None
                if a.op=='send':value=send_once(cfg,db,a.dst,a.request_id,payload)
                else:
                    value=reserve_board(cfg,db,a.dst,a.request_id,payload,expected_boot=a.source_boot,destination_boot=a.destination_boot,
                        reserve=lambda args:owner_request(cfg['self']['node'],'wifi_reserve',args,owner_id('wfr_',cfg['self']['node'],a.request_id)))
                    if value['state']=='reserved':value=send_board_once(cfg,db,a.request_id)
                print(json.dumps(value,ensure_ascii=True));return 0 if value['state']=='wifi_host_received' else 2
            stop=threading.Event();worker=None
            try:
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
                    bind_interface(sock,cfg['self']);sock.bind((cfg['self']['ip'],cfg['self']['port']));sock.setsockopt(socket.IPPROTO_IP,socket.IP_TTL,1)
                    if a.board_ingress:
                        worker=threading.Thread(target=board_ingress_worker,args=(cfg,a.db,stop),daemon=True);worker.start()
                    while True:
                        wire,remote=sock.recvfrom(MAX_FRAME+1)
                        try:
                            peer=next((p for p in cfg['peers'].values() if p['ip']==remote[0]),None)
                            if peer is None:continue
                            message=unpack(wire,peer['key'])
                            reply=receive_board_status(cfg,db,wire,remote[0]) if message.get('kind')=='board_status' else receive_frame(cfg,db,wire,remote[0])
                            sock.sendto(reply,remote)
                        except (WifiDataError,sqlite3.Error,OSError):continue
            finally:
                stop.set()
                if worker:worker.join(16)
        finally:db.close()
    except (WifiDataError,sqlite3.Error,OSError) as exc:
        print(json.dumps({'state':'error','reason':str(exc)[:160]}),file=sys.stderr);return 1
def choose_medium(policy, samples, *, now_ms, peer, previous=None, selected_at_ms=None):
    """E1-041 per-peer scoring; only real destination-board evidence qualifies.

    Callers must source each sample from verified events and use local monotonic
    RTT. Unknown outcomes are never counted as loss. This function does not send.
    """
    import math
    media=('wifi_host','espnow')
    if policy not in ('auto',*media) or not isinstance(samples,dict) or type(now_ms) is not int or now_ms<0 or not isinstance(peer,str) or not peer:
        raise WifiDataError('invalid selection input')
    if previous is not None and previous not in media:raise WifiDataError('invalid previous medium')
    if selected_at_ms is not None and (type(selected_at_ms) is not int or selected_at_ms<0 or selected_at_ms>now_ms):raise WifiDataError('invalid selection time')
    def score(items):
        if not isinstance(items,list) or len(items)>64:return None
        accepted=[];identities=set()
        for item in items:
            if not isinstance(item,dict) or set(item)!={'outcome','rtt_ms','observed_ms','confirmation_scope','rtt_scope','peer','packet_id'}:return None
            identity=item['packet_id']
            if not isinstance(identity,str) or not 1<=len(identity)<=96 or identity in identities:return None
            identities.add(identity)
            at=item['observed_ms']
            if type(at) is not int or at<0 or at>now_ms:return None
            if item['peer']!=peer or item['confirmation_scope']!='destination_board' or item['rtt_scope']!='source_to_board_receipt':return None
            if item['outcome'] not in ('success','confirmed_failure','unknown'):return None
            if item['outcome']=='success' and (type(item['rtt_ms']) not in (int,float) or not math.isfinite(item['rtt_ms']) or not 0<=item['rtt_ms']<=60000):return None
            if now_ms-at<=30000 and item['outcome']!='unknown':accepted.append(item)
        good=[x for x in accepted if x['outcome']=='success']
        if len(accepted)<3 or not good:return None
        rtt=sum(x['rtt_ms'] for x in good)/len(good)
        return len(good)/len(accepted)-min(rtt,1000)/10000
    scores={m:score(samples.get(m)) for m in media}
    if policy!='auto':return {'selected':policy,'reason':'forced_policy','scores':scores}
    eligible=[m for m in media if scores[m] is not None]
    if not eligible:return {'selected':None,'reason':'insufficient_fresh_evidence','scores':scores}
    best=max(eligible,key=lambda m:(scores[m],m=='espnow'))
    if previous in eligible and best!=previous:
        if selected_at_ms is None:return {'selected':previous,'reason':'dwell_time_unknown','scores':scores}
        if now_ms-selected_at_ms<5000:return {'selected':previous,'reason':'minimum_dwell','scores':scores}
        if scores[best]-scores[previous]<0.10:return {'selected':previous,'reason':'switch_hysteresis','scores':scores}
    return {'selected':best,'reason':'fresh_evidence','scores':scores}

def board_receipt_sample(reply, *, medium, medium_proof, origin, origin_boot, seq, destination,
                         destination_boot, payload, request_id, sent_ms, observed_ms):
    """Convert one verified cached board record to a comparable local-time sample.

    RTT includes the same destination cache polling path for both media; it is
    an observation latency, not a radio round-trip. Missing evidence is unknown.
    """
    if (medium not in ('wifi_host','espnow') or not isinstance(payload,bytes) or not 1<=len(payload)<=MAX_PAYLOAD or
        not isinstance(origin,str) or not MAC.fullmatch(origin) or not isinstance(destination,str) or not MAC.fullmatch(destination) or origin==destination or
        any(type(v) is not int or not 1<=v<=0xffffffff for v in (origin_boot,seq,destination_boot)) or
        not isinstance(request_id,str) or not REQUEST.fullmatch(request_id) or
        type(sent_ms) is not int or type(observed_ms) is not int or not 0<=sent_ms<=observed_ms or observed_ms-sent_ms>60000 or
        not isinstance(medium_proof,dict) or medium_proof.get('medium')!=medium or
        medium_proof.get('kind')!=('wifi_board_first_ingress' if medium=='wifi_host' else 'espnow_board_tx_submit') or
        medium_proof.get('request_id')!=request_id or medium_proof.get('origin')!=origin or
        type(medium_proof.get('origin_boot')) is not int or medium_proof['origin_boot']!=origin_boot or
        type(medium_proof.get('seq')) is not int or medium_proof['seq']!=seq or medium_proof.get('dst')!=destination or
        medium_proof.get('payload_sha256')!=hashlib.sha256(payload).hexdigest() or
        not isinstance(reply,dict) or reply.get('ok') is not True or reply.get('cmd')!='cached_find' or
        reply.get('node_id')!=destination or reply.get('observer')!=destination or
        type(reply.get('boot_id')) is not int or reply['boot_id']!=destination_boot or
        reply.get('source')!='reader_cache' or type(reply.get('age_ms')) is not int or not 0<=reply['age_ms']<=30000 or
        not isinstance(reply.get('records'),list) or len(reply['records'])>8):return None
    for row in reply['records']:
        if (isinstance(row,dict) and row.get('kind')=='destination_received' and row.get('origin')==origin and
            type(row.get('origin_boot')) is int and row['origin_boot']==origin_boot and
            type(row.get('seq')) is int and row['seq']==seq and row.get('dst')==destination and
            isinstance(row.get('payload_hex'),str) and row['payload_hex'].lower()==payload.hex()):
            return {'outcome':'success','rtt_ms':observed_ms-sent_ms,'observed_ms':observed_ms,
                    'confirmation_scope':'destination_board','rtt_scope':'source_to_board_receipt',
                    'peer':destination,'packet_id':request_id}
    return None

class BoardEvidenceWindow:
    """In-memory, boot-bound samples from the same board cache observation path."""
    def __init__(self,origin,origin_boot,destination,destination_boot):
        if (not isinstance(origin,str) or not MAC.fullmatch(origin) or not isinstance(destination,str) or not MAC.fullmatch(destination) or origin==destination or
            any(type(v) is not int or not 1<=v<=0xffffffff for v in (origin_boot,destination_boot))):
            raise WifiDataError('invalid board identity')
        self.origin=origin;self.origin_boot=origin_boot;self.destination=destination;self.destination_boot=destination_boot
        self.lock=threading.Lock();self.invalidated=False;self.samples={'wifi_host':[],'espnow':[]}

    def add(self,medium,reply,*,medium_proof,seq,payload,request_id,sent_ms,observed_ms):
        sample=board_receipt_sample(reply,medium=medium,medium_proof=medium_proof,origin=self.origin,origin_boot=self.origin_boot,
            seq=seq,destination=self.destination,destination_boot=self.destination_boot,payload=payload,
            request_id=request_id,sent_ms=sent_ms,observed_ms=observed_ms)
        if sample is None:return False
        with self.lock:
            if self.invalidated:return False
            if any(x['packet_id']==request_id for items in self.samples.values() for x in items):return False
            self.samples[medium].append(sample)
            if len(self.samples[medium])>64:self.samples[medium].pop(0)
        return True

    def snapshot(self,*,now_ms,origin_boot,destination_boot):
        if (type(now_ms) is not int or now_ms<0 or type(origin_boot) is not int or type(destination_boot) is not int):
            raise WifiDataError('invalid sample snapshot')
        with self.lock:
            if origin_boot!=self.origin_boot or destination_boot!=self.destination_boot:
                self.invalidated=True
                self.samples={'wifi_host':[],'espnow':[]}
                return {'wifi_host':[],'espnow':[]}
            self.samples={m:[x for x in rows if 0<=now_ms-x['observed_ms']<=30000] for m,rows in self.samples.items()}
            return {m:[dict(x) for x in rows] for m,rows in self.samples.items()}

def _cold_start_choice(db,destination,decision,availability,now_ms,previous,selected_at_ms):
    """Use fresh capability observations, not invented link-quality samples."""
    if not isinstance(availability,dict):return decision
    available=[]
    for medium,source in (('wifi_host','wifi_endpoint_config'),('espnow','espnow_owner_capability')):
        value=availability.get(medium)
        if (isinstance(value,dict) and value.get('state')=='available' and value.get('peer')==destination and
            value.get('source')==source and type(value.get('observed_ms')) is int and
            0<=value['observed_ms']<=now_ms and now_ms-value['observed_ms']<=5000):available.append(medium)
    if not available:return dict(decision,selected=None,reason='no_fresh_capability')
    if decision['selected'] not in available:
        eligible=[m for m in available if decision['scores'][m] is not None]
        decision=dict(decision,selected=max(eligible,key=lambda m:(decision['scores'][m],m=='espnow')) if eligible else None,
                      reason='available_fresh_evidence' if eligible else 'insufficient_fresh_evidence')
    scores=decision['scores'];missing=[m for m in available if scores[m] is None]
    row=db.execute('SELECT counter FROM wifi_selection_cadence WHERE peer=?',(destination,)).fetchone()
    if row is None and db.execute('SELECT count(*) FROM wifi_selection_cadence').fetchone()[0]>=32:
        return decision
    counter=row[0] if row else 0
    db.execute('INSERT INTO wifi_selection_cadence VALUES(?,?) ON CONFLICT(peer) DO UPDATE SET counter=excluded.counter',(destination,counter+1))
    if decision['selected'] is None:
        selected=available[counter%len(available)]
        if previous in available and selected!=previous and (selected_at_ms is None or now_ms-selected_at_ms<5000):
            return dict(decision,selected=previous,reason='cold_start_minimum_dwell')
        return dict(decision,selected=selected,reason='cold_start_capability_policy')
    if missing and counter%4==3:
        if previous in available and missing[0]!=previous and (selected_at_ms is None or now_ms-selected_at_ms<5000):
            return dict(decision,selected=previous,reason='cold_start_minimum_dwell')
        return dict(decision,selected=missing[0],reason='bounded_missing_medium_sampling')
    return decision

def dispatch_once(db, *, request_id, origin, destination, payload, policy, samples, now_ms,
                  send_wifi, send_espnow, previous=None, selected_at_ms=None, availability=None):
    """Persist one decision before invoking exactly one trusted transport adapter.

    Samples and callbacks are internal trusted inputs, never browser-supplied.
    Unknown execution and process death are not replayed or switched to a backup.
    """
    if (not isinstance(request_id,str) or not REQUEST.fullmatch(request_id) or
        not isinstance(origin,str) or not MAC.fullmatch(origin) or
        not isinstance(destination,str) or not MAC.fullmatch(destination) or origin==destination or
        not isinstance(payload,bytes) or not 1<=len(payload)<=MAX_PAYLOAD):
        raise WifiDataError('invalid business request')
    identity={'origin':origin,'destination':destination,'payload_sha256':hashlib.sha256(payload).hexdigest(),'policy':policy}
    fingerprint=hashlib.sha256(canonical(identity)).hexdigest()
    db.execute('BEGIN IMMEDIATE')
    try:
        old=db.execute('SELECT fingerprint,state,selected_medium,decision_json,result_json FROM wifi_medium_intents WHERE request_id=?',(request_id,)).fetchone()
        if old:
            if old[0]!=fingerprint:raise WifiDataError('request identity conflict')
            db.execute('COMMIT')
            if old[1]=='complete' and old[4]:return json.loads(old[4])
            return {'state':'unknown','reason':'prior_attempt_no_retry','request_id':request_id,'selected_medium':old[2]}
        if db.execute('SELECT count(*) FROM wifi_medium_intents').fetchone()[0]>=MAX_STORED:raise WifiDataError('sender capacity exhausted')
        decision=choose_medium(policy,samples,now_ms=now_ms,peer=destination,previous=previous,selected_at_ms=selected_at_ms)
        if policy=='auto':decision=_cold_start_choice(db,destination,decision,availability,now_ms,previous,selected_at_ms)
        selected=decision['selected']
        if selected is None:
            result={'state':'not_sent','reason':decision['reason'],'request_id':request_id,'selected_medium':None,'decision':decision}
            db.execute('INSERT INTO wifi_medium_intents VALUES(?,?,?,?,?,?)',(request_id,fingerprint,'complete',None,json.dumps(decision),json.dumps(result)))
            db.execute('COMMIT');return result
        if selected=='wifi_host' and not ordinary_board_payload(payload):
            result={'state':'not_sent','reason':'unsupported_control_payload','request_id':request_id,'selected_medium':selected,'decision':decision}
            db.execute('INSERT INTO wifi_medium_intents VALUES(?,?,?,?,?,?)',(request_id,fingerprint,'complete',selected,json.dumps(decision),json.dumps(result)))
            db.execute('COMMIT');return result
        db.execute('INSERT INTO wifi_medium_intents VALUES(?,?,?,?,?,NULL)',(request_id,fingerprint,'inflight',selected,json.dumps(decision)));db.execute('COMMIT')
    except Exception:
        if db.in_transaction:db.execute('ROLLBACK')
        raise
    result={'state':'unknown','reason':'transport_outcome_unknown_no_retry','request_id':request_id,'selected_medium':selected,'decision':decision}
    try:
        callback=send_wifi if selected=='wifi_host' else send_espnow
        actual=callback(request_id,origin,destination,payload)
        allowed=('not_sent','wifi_host_received','unknown') if selected=='wifi_host' else ('not_sent','source_accepted','unknown')
        if isinstance(actual,dict) and actual.get('request_id')==request_id and actual.get('state') in allowed:
            result['state']=actual['state'];result['reason']=actual.get('reason');result['transport_result']=actual
    except Exception:pass
    db.execute('UPDATE wifi_medium_intents SET state=?,result_json=? WHERE request_id=?',('complete',json.dumps(result,separators=(',',':')),request_id))
    return result

if __name__=='__main__':raise SystemExit(main())

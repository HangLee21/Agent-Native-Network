"""Fixed-path, bounded target journal lookup candidate; no UART or commands."""
import json
import os
import re
from packet_event_evidence import match_rx_local

MAC=re.compile(r'^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$')
RID=re.compile(r'^[A-Za-z0-9_-]{8,96}$')
SESSION=re.compile(r'^[a-f0-9]{32}$')
FIXED_JOURNAL=os.path.expanduser('~/eora/logs/packet_events.v1.jsonl')
MAX_FILE=1024*1024


def fail(reason):return {'ok':False,'reply':None,'error':reason}


def read_rx_journal(request, *, _path=FIXED_JOURNAL):
    """_path is an internal test seam; no request can supply a filesystem path."""
    if not isinstance(request,dict) or set(request)!={'cmd','request_id','expected_mac','args'} or request.get('cmd')!='rx_journal_find':return fail('invalid_request')
    rid,observer,args=request['request_id'],request['expected_mac'],request['args']
    if not isinstance(rid,str) or not RID.fullmatch(rid) or not isinstance(observer,str) or not MAC.fullmatch(observer) or not isinstance(args,dict):return fail('invalid_request')
    if set(args)!={'boot_id','origin','origin_boot','seq','dst','payload_hex','session'}:return fail('invalid_request')
    boot,session=args['boot_id'],args['session']
    if (type(boot) is not int or not 1<=boot<=0xffffffff or args['dst']!=observer or
            (session is not None and (not isinstance(session,str) or not SESSION.fullmatch(session)))):return fail('invalid_request')
    source={k:args[k] for k in ('origin','origin_boot','seq','dst','payload_hex')}
    # Validate query shape using the same strict matcher, without a real record.
    fake={'type':'event','session':'0'*32,'ordinal':1,'received_unix_ms':1,'event':
          {'schema':'mid.serial.v1','event':'rx_local','node_id':observer,'boot_id':boot,**source}}
    if match_rx_local(fake,source,observer,boot) is None:return fail('invalid_request')
    rows=[];files=[];partial=False
    try:
        for i in (4,3,2,1,0):
            name=_path+('.'+str(i) if i else '')
            try:
                with open(name,'rb') as stream:
                    st=os.fstat(stream.fileno())
                    if st.st_size>MAX_FILE:return fail('journal_size_exceeded')
                    data=stream.read(st.st_size)
                    if len(data)!=st.st_size:return fail('journal_changed')
                now=os.stat(name)
                if (st.st_dev,st.st_ino)!=(now.st_dev,now.st_ino) or now.st_size<st.st_size:return fail('journal_rotated')
            except FileNotFoundError:
                if i==0:return fail('journal_unavailable')
                continue
            files.append((name,st.st_dev,st.st_ino))
            if data and not data.endswith(b'\n'):
                partial=True;data=data[:data.rfind(b'\n')+1] if b'\n' in data else b''
            for line in data.splitlines():
                try:row=json.loads(line)
                except (ValueError,UnicodeDecodeError):partial=True;continue
                if isinstance(row,dict):rows.append(row)
                else:partial=True
        for name,dev,ino in files:
            s=os.stat(name)
            if (s.st_dev,s.st_ino)!=(dev,ino):return fail('journal_rotated')
    except OSError:return fail('journal_unavailable')
    if not rows:return fail('journal_empty')
    current=rows[-1].get('session')
    if not isinstance(current,str) or not SESSION.fullmatch(current):return fail('journal_session_unknown')
    if session is not None and session!=current:return fail('journal_session_changed')
    events=[r for r in rows if r.get('session')==current and r.get('type')=='event' and isinstance(r.get('event'),dict)]
    if not events:return fail('journal_observer_unknown')
    last=events[-1]['event']
    if last.get('node_id')!=observer or type(last.get('boot_id')) is not int or last.get('boot_id')!=boot:return fail('journal_observer_or_boot_mismatch')
    hits=[match_rx_local(r,source,observer,boot) for r in events]
    hits=[x for x in hits if x is not None]
    if len(hits)>1:return fail('journal_ambiguous')
    return {'ok':True,'error':None,'reply':{'cmd':'rx_journal_find','observer':observer,'boot_id':boot,
            'session':current,'evidence':hits[0] if hits else None,'partial_or_invalid':partial,
            'files_scanned':len(files),'coverage':'unknown'}}

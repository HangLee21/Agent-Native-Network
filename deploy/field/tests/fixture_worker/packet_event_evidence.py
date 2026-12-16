"""Match supplied journal records; caller must establish journal provenance.

This does not query a device or update cloud state.  In particular rx_local is
not represented as a reader_cache destination_received record.
"""
import re

MAC=re.compile(r'^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$')
SESSION=re.compile(r'^[a-f0-9]{32}$')


def match_rx_local(record, source, observer, observer_boot):
    if not isinstance(record,dict) or not isinstance(source,dict):return None
    if not isinstance(observer,str) or not MAC.fullmatch(observer):return None
    if type(observer_boot) is not int or not 1 <= observer_boot <= 0xffffffff:return None
    origin,boot,seq,dst,payload=(source.get(k) for k in ('origin','origin_boot','seq','dst','payload_hex'))
    if (not isinstance(origin,str) or not MAC.fullmatch(origin) or dst!=observer or
            type(boot) is not int or not 1<=boot<=0xffffffff or type(seq) is not int or not 1<=seq<=0xffffffff or
            not isinstance(payload,str) or not re.fullmatch(r'(?:[0-9a-f]{2}){0,160}',payload)):
        return None
    session=record.get('session');ordinal=record.get('ordinal');received=record.get('received_unix_ms');event=record.get('event')
    if (record.get('type')!='event' or not isinstance(session,str) or not SESSION.fullmatch(session) or
            type(ordinal) is not int or ordinal<1 or type(received) is not int or received<1 or
            not isinstance(event,dict) or event.get('schema')!='mid.serial.v1' or event.get('event')!='rx_local'):
        return None
    expected={'node_id':observer,'boot_id':observer_boot,'origin':origin,'origin_boot':boot,'seq':seq,'dst':dst,'payload_hex':payload}
    if any(event.get(k)!=v or type(event.get(k)) is not type(v) for k,v in expected.items()):return None
    return {'kind':'rx_local','source':'packet_events_journal','observer':observer,'observer_boot':observer_boot,
            'origin':origin,'origin_boot':boot,'seq':seq,'dst':dst,'payload_hex':payload,
            'session':session,'ordinal':ordinal,'received_unix_ms':received}


def board_receipt(evidence, source, observer):
    if not isinstance(evidence,dict) or evidence.get('kind')!='rx_local' or evidence.get('source')!='packet_events_journal':return None
    boot=evidence.get('observer_boot')
    event={'schema':'mid.serial.v1','event':'rx_local','node_id':evidence.get('observer'),'boot_id':boot,
           **{k:evidence.get(k) for k in ('origin','origin_boot','seq','dst','payload_hex')}}
    raw={'type':'event','session':evidence.get('session'),'ordinal':evidence.get('ordinal'),
         'received_unix_ms':evidence.get('received_unix_ms'),'event':event}
    if match_rx_local(raw,source,observer,boot)!=evidence:return None
    return {'schema':'network.board_rx.v1',**{k:evidence[k] for k in ('origin','origin_boot','seq','dst','payload_hex','observer','observer_boot','kind','source')}}

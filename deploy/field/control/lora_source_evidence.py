"""Correlate one LRC3 with a new source record, never transmitting or retrying."""
import time,uuid

def capture(client,command):
 try:
  src=command['src'];info=client.call(src,'info',{},uuid.uuid4().hex,timeout=5)
  boot,uptime=info.get('boot_id'),info.get('monotonic_ms')
  if type(boot) is not int or not 0<boot<=0xffffffff or type(uptime) is not int or uptime<0:return None
  page=client.call(src,'cached_records',{'boot_id':boot,'after':0,'limit':1},uuid.uuid4().hex,timeout=5)
  cursor,age=page.get('latest_cursor'),page.get('age_ms')
  if cursor is None and page.get('oldest_cursor') is None and page.get('records')==[]:cursor=0
  if (page.get('observer')!=src or page.get('boot_id')!=boot or page.get('source')!='reader_cache' or
      page.get('stale') is True or type(age) is not int or not 0<=age<=30000 or type(cursor) is not int or cursor<0):return None
  return {'boot':boot,'uptime':uptime,'cursor':cursor}
 except Exception:return None

def observe(client,command,entry,baseline,request,port,*,clock=time.monotonic,sleep=time.sleep,timeout=12):
 if baseline is None:return None
 if entry.get('target_boot')!=baseline['boot'] or type(entry.get('report_seq')) is not int:return None
 deadline=clock()+timeout;after=baseline['cursor'];accepted=False
 while clock()<deadline:
  try:
   if not accepted:
    status=request(port,'GET','/api/v1/lora/commands')
    found=next((r for r in status.get('commands',[]) if isinstance(r,dict) and r.get('cmd_id')==entry['cmd_id']),None)
    receipt=found.get('receipt') if isinstance(found,dict) else None
    accepted=(isinstance(receipt,dict) and receipt.get('kind')=='LRA3' and receipt.get('cmd_id')==entry['cmd_id'] and
              receipt.get('target')==command['src'] and receipt.get('target_boot')==baseline['boot'] and
              receipt.get('report_seq')==entry['report_seq'] and receipt.get('status')==2 and receipt.get('duplicate') is False)
    if isinstance(found,dict) and found.get('gateway_tx_status')=='rejected':return None
   if accepted:
    page=client.call(command['src'],'cached_records',{'boot_id':baseline['boot'],'after':after,'limit':8},uuid.uuid4().hex,timeout=min(5,max(.2,deadline-clock())))
    if page.get('observer')!=command['src'] or page.get('boot_id')!=baseline['boot'] or page.get('stale') is True:return None
    rows=page.get('records')
    if not isinstance(rows,list):return None
    matches=[r for r in rows if isinstance(r,dict) and r.get('kind')=='source_admitted' and r.get('origin')==command['src'] and
             r.get('origin_boot')==baseline['boot'] and r.get('dst')==command['dst'] and r.get('payload_hex')==command['payload_hex'] and
             type(r.get('at_ms')) is int and r['at_ms']>=baseline['uptime'] and type(r.get('cursor')) is int and r['cursor']>baseline['cursor'] and
             type(r.get('seq')) is int and 0<r['seq']<=0xffffffff]
    if len(matches)==1:return {'origin_boot':baseline['boot'],'packet_seq':matches[0]['seq']}
    if len(matches)>1:return None
    next_cursor=page.get('after')
    if type(next_cursor) is int and next_cursor>=after:after=next_cursor
  except Exception:return None
  sleep(min(.8,max(0,deadline-clock())))
 return None

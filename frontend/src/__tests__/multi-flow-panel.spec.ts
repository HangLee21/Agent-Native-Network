import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import MultiFlowPanel from '@/components/network/MultiFlowPanel.vue'
import { gatewaySnapshot } from '@/network/gateway'
import { legacyGatewayFixture } from './fixtures/network'
const json=(value:unknown, code=200)=>new Response(JSON.stringify(value),{status:code,headers:{'Content-Type':'application/json'}})
function setup(){
 const snapshot=gatewaySnapshot(legacyGatewayFixture(),100000,'TEST-ONLY'), template=snapshot.nodes.find(n=>n.role!=='gateway')!
 snapshot.nodes=snapshot.nodes.filter(n=>n.role==='gateway')
 const ids=[1,2,3,4].map(n=>`02:00:00:00:00:0${n}`)
 ids.forEach((id,i)=>snapshot.nodes.push({...template,id,label:`NODE 0${i+1}`,directReport:true,reportedAt:100000}))
 return {snapshot,ids}
}
afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals();localStorage.clear()})
describe('isolated two-flow panel',()=>{
 it('publishes both flows independently and only matching destination observations',async()=>{
  const {snapshot,ids}=setup();let body:any,wrong=true,posts=0
  vi.stubGlobal('crypto',{randomUUID:()=> 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',subtle:{digest:async()=>new Uint8Array(32).buffer}})
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{if(url==='/network-config.json')return json({engineeringRelayPath:'/__baseline_engineering'});const res=new URL(url,'http://localhost').searchParams.get('resource')
   if(res==='/api/v1/demo/dual-once'){posts++;body=JSON.parse(init!.body as string);return json({request_id:body.request_id,state:'running'},202)}
   if(res?.startsWith('/api/v1/demo/dual-once/'))return json({request_id:body.request_id,state:'completed',flows:body.flows.map((x:any,i:number)=>({...x,request_id:`packet-${i}000000`,origin_boot:42,seq:i+1,payload_sha256:'0'.repeat(64),state:'source_accepted',destination_boot_preflight:5,destination_status:'observed',destination_evidence:{source:'reader_cache',kind:'destination_received',observer:x.dst,observer_boot:i===1&&wrong?6:5,cursor:3,cache_age_ms:2}}))})
   throw Error('unexpected') }))
  const w=mount(MultiFlowPanel,{props:{snapshot,ports:ids,disabled:false}})
  try{for(const [i,r] of ['A','B','C','D'].entries())await w.find(`[data-test="multi-node-${r}"]`).setValue(ids[i]);await w.find('[data-test="multi-payload"]').setValue('hello');await w.find('[data-test="multi-start"]').trigger('click');await flushPromises();await w.find('[data-test="multi-query"]').trigger('click');await flushPromises()
   const get=()=>w.emitted('track')?.slice(-1)[0]?.[0] as any
   expect(get().streams).toHaveLength(2);expect(get().streams[0].observations).toHaveLength(2);expect(get().streams[1].observations).toHaveLength(1)
   wrong=false;await w.find('[data-test="multi-query"]').trigger('click');await flushPromises();expect(get().streams[1].observations).toHaveLength(2);expect(posts).toBe(1)
  }finally{w.unmount()}
 })
 it('removes old phase animation on transition and stop',async()=>{
  const {snapshot,ids}=setup();let body:any,phaseState='applied_expected_only',phase=0,state='running'
  vi.stubGlobal('crypto',{randomUUID:()=> 'cccccccc-cccc-cccc-cccc-cccccccccccc',subtle:{digest:async()=>new Uint8Array(32).buffer}})
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{if(url==='/network-config.json')return json({engineeringRelayPath:'/__baseline_engineering'});const res=new URL(url,'http://localhost').searchParams.get('resource')
   if(res==='/api/v1/demo/multi-phase'){body=JSON.parse(init!.body as string);return json({request_id:body.request_id,state:'running',mode:'legacy_phase_demo'},202)}
   if(res?.endsWith('/stop'))return json({request_id:body.request_id,state:'stopping'})
   return json({request_id:body.request_id,state,mode:'legacy_phase_demo',phase,phase_state:phaseState,restoration:'armed',remote_phase_barrier:false,events:[0,1].map(i=>({kind:'source_accepted',flow_id:`flow_${i+1}`,request_id:`packet-${phase}-${i}000000`,phase,origin:ids[2*i],dst:ids[2*i+1],origin_boot:42,destination_boot:5,seq:i+1,payload_sha256:'0'.repeat(64)})),receipt_collection:{state:'collecting',pending:2}})
  }))
  const w=mount(MultiFlowPanel,{props:{snapshot,ports:ids,disabled:false}})
  try{const buttons=w.findAll('button');await buttons.find(b=>b.text().includes('两阶段双流'))!.trigger('click');for(const [i,r] of ['A','B','C','D'].entries())await w.find(`[data-test="multi-node-${r}"]`).setValue(ids[i]);await w.find('[data-test="multi-payload"]').setValue('test');await w.find('[data-test="multi-start"]').trigger('click');await flushPromises();await w.find('[data-test="multi-query"]').trigger('click');await flushPromises();const last=()=>w.emitted('track')?.slice(-1)[0]?.[0] as any;expect(last().streams).toHaveLength(2);expect(last().streams[0].packetPhase).toBe(0)
    phaseState='transitioning';await w.find('[data-test="multi-query"]').trigger('click');await flushPromises();expect(last().streams.every((f:any)=>f.motionSuppressed&&!f.expectedPairs)).toBe(true)
    phase=1;phaseState='applied_expected_only';await w.find('[data-test="multi-query"]').trigger('click');await flushPromises();expect(last().streams[0].packetPhase).toBe(1);await w.find('[data-test="multi-stop"]').trigger('click');await flushPromises();expect(last().streams.every((f:any)=>f.motionSuppressed&&!f.expectedPairs)).toBe(true)
  }finally{w.unmount()}
 })
 it('releases a restored historic phase only when its coordinator is idle',async()=>{
  const {snapshot,ids}=setup(), id='phase-'+'d'.repeat(32)
  localStorage.setItem('network-studio.m077.multi-flow.v1',JSON.stringify({request:{id,mode:'phase',base:'http://127.0.0.1:10681',nodes:ids,sha:'0'.repeat(64)},pending:true}))
  let idle=false,posts=0
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{if(init?.method==='POST')posts++;if(url==='/network-config.json')return json({engineeringRelayPath:'/__baseline_engineering'});const res=new URL(url,'http://localhost').searchParams.get('resource');if(res?.endsWith('/service-status'))return json({service:'legacy_phase_demo',state:idle?'idle':'busy',current_service_idle:idle,recovery_required:false,remote_phase_barrier:false});return json({request_id:id,state:'completed',mode:'legacy_phase_demo',restoration:'restored',remote_phase_barrier:false,events:[],receipt_collection:{state:'unavailable',pending:0}})}))
  const w=mount(MultiFlowPanel,{props:{snapshot,ports:ids,disabled:false}})
  try{await flushPromises();await w.find('[data-test="multi-query"]').trigger('click');await flushPromises();expect(w.find('[data-test="multi-start"]').attributes('disabled')).toBeDefined();idle=true;await w.find('[data-test="multi-query"]').trigger('click');await flushPromises();expect(JSON.parse(localStorage.getItem('network-studio.m077.multi-flow.v1')!).pending).toBe(false);expect(posts).toBe(0)}finally{w.unmount()}
 })
 it('does not lock or send when the local bridge is not configured',async()=>{
  const {snapshot,ids}=setup();let posts=0
  vi.stubGlobal('crypto',{randomUUID:()=> 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',subtle:{digest:async()=>new Uint8Array(32).buffer}})
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{if(init?.method==='POST')posts++;return json({})}))
  const w=mount(MultiFlowPanel,{props:{snapshot,ports:ids,disabled:false}})
  try{for(const [i,r] of ['A','B','C','D'].entries())await w.find(`[data-test="multi-node-${r}"]`).setValue(ids[i]);await w.find('[data-test="multi-payload"]').setValue('test');await w.find('[data-test="multi-start"]').trigger('click');await flushPromises();expect(w.text()).toContain('本机工程桥未配置，未发送消息');expect(posts).toBe(0);expect(w.find('[data-test="multi-start"]').attributes('disabled')).toBeUndefined()}finally{w.unmount()}
 })
 it('keeps a timed-out request pending and never repeats the send',async()=>{
  const {snapshot,ids}=setup();let posts=0
  vi.stubGlobal('crypto',{randomUUID:()=> 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',subtle:{digest:async()=>new Uint8Array(32).buffer}})
  vi.stubGlobal('fetch',vi.fn(async(url:string,init?:RequestInit)=>{if(url==='/network-config.json')return json({engineeringRelayPath:'/__baseline_engineering'});if(init?.method==='POST'){posts++;throw Error('timeout')}return json({error:'unavailable'},503)}))
  const w=mount(MultiFlowPanel,{props:{snapshot,ports:ids,disabled:false}})
  try{for(const [i,r] of ['A','B','C','D'].entries())await w.find(`[data-test="multi-node-${r}"]`).setValue(ids[i]);await w.find('[data-test="multi-payload"]').setValue('hello');await w.find('[data-test="multi-start"]').trigger('click');await flushPromises();expect(w.text()).toContain('提交结果未知');await w.find('[data-test="multi-query"]').trigger('click');await flushPromises();expect(posts).toBe(1);expect(w.find('[data-test="multi-start"]').attributes('disabled')).toBeDefined()}finally{w.unmount()}
 })
})

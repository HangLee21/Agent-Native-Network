// Real loopback engineering bridge + Python service with synthetic boards. No device access.
import { afterEach, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { webcrypto } from 'node:crypto'
import { resolve } from 'node:path'
import MultiFlowPanel from '@/components/network/MultiFlowPanel.vue'
import { gatewaySnapshot } from '@/network/gateway'
import { legacyGatewayFixture } from './fixtures/network'
// @ts-expect-error JavaScript bridge is covered by native Node tests.
import { engineeringHandler } from '../../../scripts/network-studio/engineering-relay.mjs'
const realFetch=globalThis.fetch
const json=(value:unknown)=>new Response(JSON.stringify(value),{status:200,headers:{'Content-Type':'application/json'}})
afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks();localStorage.clear()})
it('drives both phase streams via the real local bridge and fake board HTTP service',async()=>{
 const child=spawn('python',['-B','tests/mid_baseline/m077_mock_service.py'],{cwd:resolve(process.cwd(),'..'),stdio:['pipe','pipe','pipe'],windowsHide:true})
 const reader=createInterface({input:child.stdout});let stderr='';child.stderr.on('data',b=>stderr+=b)
 const line=await Promise.race([new Promise<string>((ok,fail)=>{reader.once('line',ok);child.once('error',fail);child.once('exit',c=>fail(Error(`fake exited ${c}: ${stderr}`)))}),new Promise<never>((_,fail)=>setTimeout(()=>fail(Error('fake startup timed out')),10000))]);const port=JSON.parse(line).port
 const bridge=createServer(engineeringHandler);await new Promise<void>((ok,fail)=>{bridge.once('error',fail);bridge.listen(0,'127.0.0.1',ok)});const address=bridge.address();if(!address||typeof address==='string')throw Error('bridge address');const origin=`http://127.0.0.1:${address.port}`
 const calls:string[]=[];vi.stubGlobal('crypto',webcrypto);vi.stubGlobal('fetch',async(url:string,init?:RequestInit)=>{if(url==='/network-config.json')return json({engineeringRelayPath:'/__baseline_engineering'});if(typeof url!=='string'||url.startsWith('http:'))return realFetch(url,init);const r=await realFetch(origin+url,{...init,headers:{...Object.fromEntries(new Headers(init?.headers)),Origin:origin}});calls.push(`${init?.method} ${new URL(url,origin).searchParams.get('resource')} ${r.status} ${await r.clone().text()}`);return r})
 const snapshot=gatewaySnapshot(legacyGatewayFixture(),100000,'SYNTHETIC'),template=snapshot.nodes.find(n=>n.role!=='gateway')!,ids=[1,2,3,4].map(n=>`02:00:00:00:00:0${n}`);snapshot.nodes=snapshot.nodes.filter(n=>n.role==='gateway');ids.forEach((id,i)=>snapshot.nodes.push({...template,id,label:`NODE 0${i+1}`,directReport:true,reportedAt:100000}))
 const w=mount(MultiFlowPanel,{props:{snapshot,ports:ids,disabled:false}})
 try{await w.findAll('button').find(b=>b.text().includes('两阶段双流'))!.trigger('click');await w.find('[data-test="multi-base"]').setValue(`http://127.0.0.1:${port}`);for(const [i,r] of ['A','B','C','D'].entries())await w.find(`[data-test="multi-node-${r}"]`).setValue(ids[i]);await w.find('[data-test="multi-payload"]').setValue('ab');await w.find('[data-test="multi-interval"]').setValue('1');await w.find('[data-test="multi-wait"]').setValue('1');await w.find('[data-test="multi-active"]').setValue('1');await w.find('[data-test="multi-start"]').trigger('click');for(let i=0;i<30&&!w.find('[data-test="multi-query"]').exists();i++){await new Promise(r=>setTimeout(r,100));await flushPromises()}expect(w.find('[data-test="multi-query"]').exists()).toBe(true)
  const deadline=Date.now()+9000;while(Date.now()<deadline){await new Promise(r=>setTimeout(r,200));const q=w.find('[data-test="multi-query"]');if(q.exists()&&!q.attributes('disabled')){await q.trigger('click');await flushPromises()}if(w.find('[data-test="multi-flow-0"]').exists()&&w.find('[data-test="multi-flow-0"]').text().includes('目的端已收到 2')&&w.find('[data-test="multi-flow-1"]').text().includes('目的端已收到 2')&&JSON.parse(localStorage.getItem('network-studio.m077.multi-flow.v1')||'{}').pending===false){await new Promise(r=>setTimeout(r,200));await flushPromises();break}}
  if(!w.find('[data-test="multi-flow-0"]').text().includes('目的端已收到 2')) throw Error(`UI ${w.text()} CALLS ${calls.join(' | ')}`)
  if(w.find('[data-test="multi-start"]').attributes('disabled')!==undefined) throw Error(`LOCK ${w.text()} CALLS ${calls.slice(-4).join(' | ')}`)
  expect(w.find('[data-test="multi-flow-0"]').text()).toContain('目的端已收到 2');expect(w.find('[data-test="multi-flow-1"]').text()).toContain('目的端已收到 2');expect(w.find('[data-test="multi-start"]').attributes('disabled')).toBeUndefined();expect(w.emitted('track')?.some(row=>(row[0] as any)?.streams?.length===2)).toBe(true)
 }finally{w.unmount();bridge.closeAllConnections();await new Promise<void>(ok=>bridge.close(()=>ok()));child.stdin.end('\n');await new Promise<void>(ok=>child.once('exit',()=>ok()));reader.close()}
},20000)


import { before, after, test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { engineeringHandler, allowedEngineeringResource } from './engineering-relay.mjs'
let upstream, bridge, base, front
const listen = server => new Promise((ok, fail) => { server.once('error', fail); server.listen(0, '127.0.0.1', ok) })
const close = server => new Promise(ok => { server.closeAllConnections(); server.close(ok) })
before(async () => {
  upstream = createServer(async (req, res) => {
    for await (const _ of req) { /* consume */ }
    res.setHeader('Content-Type', 'application/json')
    if (req.url.endsWith('/bridge-probe-0001')) { res.statusCode=404; return res.end(JSON.stringify({request_id:'bridge-probe-0001',state:'not_found',mode:'legacy_phase_demo',flows:[]})) }
    return res.end(JSON.stringify({ state:'running', path:req.url }))
  })
  bridge=createServer(engineeringHandler);await listen(upstream);await listen(bridge)
  base=`http://127.0.0.1:${upstream.address().port}`;front=`http://127.0.0.1:${bridge.address().port}`
})
after(async () => { await close(bridge);await close(upstream) })
function call(resource, value) {
  const url=`${front}/__baseline_engineering?base=${encodeURIComponent(base)}&resource=${encodeURIComponent(resource)}`
  return fetch(url,{method:'POST',headers:{'X-Baseline-Engineering':'operator','Content-Type':'application/json',Origin:front},body:JSON.stringify(value)})
}
test('bridge permits bounded two-flow requests and phase stop but not arbitrary controls', async () => {
  const mac=i=>`02:00:00:00:00:0${i}`
  const task={request_id:'phase-test-001',bindings:{A:mac(1),B:mac(2),C:mac(3),D:mac(4)},payload_hex:'6162',interval_ms:1000,phase_wait_ms:1000,active_duration_ms:1000}
  assert.equal((await call('/api/v1/demo/multi-phase',task)).status,200)
  assert.equal((await call('/api/v1/demo/multi-phase/phase-test-001/stop',{})).status,200)
  assert.equal((await call('/api/v1/demo/multi-phase',{...task,bindings:{...task.bindings,D:mac(1)}})).status,400)
  assert.equal(allowedEngineeringResource('/api/v1/demo/multi-phase/service-status','GET'),true)
  assert.equal(allowedEngineeringResource('/api/v1/demo/multi-phase/phase-test-001/anything','POST'),false)
  assert.equal(allowedEngineeringResource('/api/v1/mobility/start','POST'),false)
})

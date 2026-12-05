import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { engineeringHandler } from './engineering-relay.mjs'

test('real loopback bridge to Python fake boards preserves per-flow observations', async () => {
  const child=spawn(process.env.PYTHON || 'python',['-B','tests/mid_baseline/m077_mock_service.py'],{stdio:['pipe','pipe','pipe'],windowsHide:true})
  const reader=createInterface({input:child.stdout})
  const line=await Promise.race([new Promise((ok,fail)=>{reader.once('line',ok);child.once('error',fail);child.once('exit',code=>fail(new Error(`fake service exit ${code}`)))}),new Promise((_,fail)=>setTimeout(()=>fail(new Error('fake service startup timeout')),10000))])
  const port=JSON.parse(line).port
  const bridge=createServer(engineeringHandler)
  await new Promise((ok,fail)=>{bridge.once('error',fail);bridge.listen(0,'127.0.0.1',ok)})
  const front=`http://127.0.0.1:${bridge.address().port}`,base=`http://127.0.0.1:${port}`
  const url=resource=>`${front}/__baseline_engineering?base=${encodeURIComponent(base)}&resource=${encodeURIComponent(resource)}`
  const nodes=Array.from({length:4},(_,i)=>`02:00:00:00:00:0${i+1}`)
  const body={request_id:'phase-e2e-001',bindings:{A:nodes[0],B:nodes[1],C:nodes[2],D:nodes[3]},payload_hex:'6162',interval_ms:1000,phase_wait_ms:1000,active_duration_ms:1000}
  try {
    const started=await fetch(url('/api/v1/demo/multi-phase'),{method:'POST',headers:{'X-Baseline-Engineering':'operator','Content-Type':'application/json',Origin:front},body:JSON.stringify(body)})
    assert.equal(started.status,202)
    let value;const deadline=Date.now()+7000
    do {
      await new Promise(ok=>setTimeout(ok,50))
      const response=await fetch(url('/api/v1/demo/multi-phase/phase-e2e-001'),{headers:{'X-Baseline-Engineering':'operator'}})
      assert.equal(response.status,200);value=await response.json()
    } while(Date.now()<deadline && !(value.state==='completed' && value.receipt_collection?.state==='complete'))
    assert.equal(value.state,'completed');assert.equal(value.restoration,'restored')
    assert.equal(value.events.filter(event=>event.kind==='source_accepted').length,4)
    assert.equal(value.events.filter(event=>event.kind==='destination_received').length,4)
  } finally {
    bridge.closeAllConnections();await new Promise(ok=>bridge.close(ok))
    child.stdin.end('\n');await new Promise(ok=>child.once('exit',ok));reader.close()
  }
})

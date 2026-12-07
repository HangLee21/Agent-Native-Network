/** Local operator API. Separate from the immutable GET-only gateway bridge. No device control. */
import http from 'node:http'
const MAX = 2 * 1024 * 1024
const reads = new Set(['/health', '/api/v1/lora/topology', '/api/v1/lora/sources', '/api/v1/fleet', '/api/v1/recovery', '/api/studio/status', '/api/v1/state', '/api/pc/status', '/api/pc/inbox', '/api/pc/events', '/api/v1/replay/sessions', '/api/v1/capture/status', '/api/v1/upload/status', '/api/v1/inject/status', '/api/v1/mobility/status'])
const writes = new Set(['/api/v1/lora/sources/select', '/api/v1/replay/start', '/api/v1/replay/stop', '/api/v1/inject', '/api/v1/inject/recheck', '/api/v1/mobility/start', '/api/v1/mobility/stop', '/api/v1/demo/dual-once', '/api/v1/demo/multi-phase'])
const MAC = /^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$/
const REQUEST = /^[A-Za-z0-9_-]{8,64}$/
const record = value => !!value && typeof value === 'object' && !Array.isArray(value)
const keysOnly = (value, keys) => record(value) && Object.keys(value).every(key => keys.includes(key))
const id = value => typeof value === 'string' && /^[A-Za-z0-9_-]{1,32}$/.test(value)
function validMobilityScript(script) {
  if (!keysOnly(script, ['name', 'tick_ms', 'nodes', 'timeline']) || typeof script.name !== 'string' || !script.name.length || script.name.length > 256 ||
      !Number.isInteger(script.tick_ms) || script.tick_ms < 1 || script.tick_ms > 60000 || !Array.isArray(script.nodes) || !script.nodes.length || script.nodes.length > 32 || !Array.isArray(script.timeline) || !script.timeline.length || script.timeline.length > 100) return false
  if (!script.nodes.every(node => keysOnly(node, ['id', 'mac', 'number', 'role']) && id(node.id) && typeof node.mac === 'string' && MAC.test(node.mac.toLowerCase()) && (node.number === undefined || Number.isInteger(node.number)) && (node.role === undefined || (typeof node.role === 'string' && node.role.length <= 32)))) return false
  return script.timeline.every(step => keysOnly(step, ['at_s', 'links', 'traffic']) && typeof step.at_s === 'number' && Number.isFinite(step.at_s) && step.at_s >= 0 && step.at_s <= 86400 &&
    (step.links === undefined || (Array.isArray(step.links) && step.links.length <= 256 && step.links.every(link => Array.isArray(link) && link.length >= 3 && link.length <= 5 && id(link[0]) && id(link[1]) && typeof link[2] === 'boolean' && (link.length < 4 || link[3] === null || (typeof link[3] === 'number' && Number.isFinite(link[3]))) && (link.length < 5 || (typeof link[4] === 'string' && /^(?:<>|[A-Za-z0-9_-]{1,32}>[A-Za-z0-9_-]{1,32})$/.test(link[4])))))) &&
    (step.traffic === undefined || (Array.isArray(step.traffic) ? step.traffic : [step.traffic]).every(flow => keysOnly(flow, ['from', 'to']) && id(flow.from) && id(flow.to))))
}
export function allowedEngineeringResource(resource, method) {
  if (typeof resource !== 'string' || !resource.startsWith('/') || /[\\\u0000-\u0020#]|%2f|%5c|%2e|\.\./i.test(resource)) return false
  const url = new URL(resource, 'http://local')
  if (method === 'POST') return writes.has(resource) || /^\/api\/v1\/demo\/multi-phase\/[A-Za-z0-9_-]{8,64}\/stop$/.test(resource)
  if (method !== 'GET') return false
  if (reads.has(resource)) return true
  const q = url.searchParams
  if ([...q.keys()].some(k => q.getAll(k).length !== 1)) return false
  if (url.pathname === '/api/v1/timeline') return [...q.keys()].every(k => k === 'after') && /^\d{1,15}$/.test(q.get('after') || '0')
  if (url.pathname === '/api/v1/replay/session') return [...q.keys()].sort().join(',') === 'id,limit,offset' && /^[a-zA-Z0-9_-]{1,128}$/.test(q.get('id') || '') && /^\d{1,12}$/.test(q.get('offset') || '') && /^(?:[1-9]|1\d|2[0-5])$/.test(q.get('limit') || '')
  if (url.pathname === '/api/v1/packets') {
    if (![...q.keys()].every(k => ['after_observed', 'after_id', 'limit', 'origin', 'dst', 'kind'].includes(k))) return false
    if ([...q.keys()].filter(k => ['after_observed', 'limit'].includes(k)).some(k => !/^\d{1,15}$/.test(q.get(k) || ''))) return false
    if ([...q.keys()].filter(k => ['origin', 'dst'].includes(k)).some(k => !MAC.test(q.get(k) || ''))) return false
    return !q.has('kind') || ['source_admitted', 'source_submitted', 'destination_received', 'relay_received', 'relay_submitted'].includes(q.get('kind'))
  }
  if (/^\/api\/v1\/packets\/[a-f0-9]{64}(?:\/hops)?$/.test(url.pathname)) return [...q.keys()].length === 0
  if (/^\/api\/v1\/lora\/commands\/[a-f0-9]{16}$/.test(url.pathname)) return [...q.keys()].length === 0
  if (/^\/api\/v1\/inject\/[A-Za-z0-9_-]{8,64}$/.test(url.pathname)) return [...q.keys()].length === 0
  if (/^\/api\/v1\/demo\/dual-once\/[A-Za-z0-9_-]{8,64}$/.test(url.pathname)) return [...q.keys()].length === 0
  if (/^\/api\/v1\/demo\/multi-phase\/[A-Za-z0-9_-]{8,64}$/.test(url.pathname)) return [...q.keys()].length === 0
  return false
}
async function jsonBody(response, controller) {
  if (Number(response.headers.get('content-length') || 0) > MAX) { controller.abort(); throw new Error('Response limit') }
  const chunks = []; let total = 0
  if (!response.body) throw new Error('Empty JSON')
  for await (const chunk of response.body) {
    total += chunk.length
    if (total > MAX) { controller.abort(); throw new Error('Response limit') }
    chunks.push(chunk)
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'))
}
// Never reconnect after the identity check: a replacement listener must not receive an action.
function pinnedConnection(base, signal) {
  const agent = new http.Agent({ keepAlive: true, maxSockets: 1 })
  let socket
  return {
    close: () => agent.destroy(),
    request: (path, options = {}) => new Promise((resolve, reject) => {
      const request = http.request(base.origin + path, { method: options.method || 'GET', headers: options.headers, agent, signal }, response => {
        resolve({ status: response.statusCode, ok: response.statusCode >= 200 && response.statusCode < 300,
          headers: { get: key => response.headers[key.toLowerCase()] }, body: response })
      })
      request.once('error', reject)
      request.once('socket', current => {
        if (socket && (current !== socket || current.destroyed)) return request.destroy(new Error('Verified connection lost'))
        if (!socket) socket = current
        request.end(options.body)
      })
    })
  }
}
export function engineeringHandler(req, res) {
  const send = (code, value) => {
    if (res.destroyed || res.writableEnded) return
    res.writeHead(code, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Connection': 'close' })
    res.end(JSON.stringify(value))
  }
  let base, resource, origin
  try {
    const local = new URL('http://' + req.headers.host)
    origin = local.origin
    const count = name => req.rawHeaders.filter((v, i) => i % 2 === 0 && v.toLowerCase() === name).length
    if (count('host') !== 1 || count('origin') > 1 || !['127.0.0.1', 'localhost', '[::1]'].includes(local.hostname) || Number(local.port || 80) !== req.socket.localPort || req.headers['x-baseline-engineering'] !== 'operator' || (req.headers.origin && req.headers.origin !== origin) || req.headers['sec-fetch-site'] === 'cross-site') return send(403, { error: 'Loopback same-origin operator required' })
    if (!['GET', 'POST'].includes(req.method)) return send(405, { error: 'Unsupported method' })
    if (req.method === 'POST' && req.headers.origin !== origin) return send(403, { error: 'Explicit same-origin action required' })
    const query = new URL(req.url, origin).searchParams
    if (query.getAll('base').length !== 1 || query.getAll('resource').length !== 1 || [...query.keys()].some(k => !['base', 'resource'].includes(k))) throw new Error('Parameters')
    base = new URL(query.get('base')); resource = query.get('resource')
    if (base.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname) || !base.port || Number(base.port) < 1024 || base.username || base.password || base.search || base.hash || !['', '/'].includes(base.pathname) || !allowedEngineeringResource(resource, req.method)) throw new Error('Target')
    if (base.hostname === 'localhost') base.hostname = '127.0.0.1'
    if (req.headers['transfer-encoding'] || (req.method === 'GET' && Number(req.headers['content-length'] || 0) !== 0)) throw new Error('Body')
    if (req.method === 'POST' && (req.headers['content-type']?.split(';')[0] !== 'application/json' || !/^\d+$/.test(req.headers['content-length'] || '') || Number(req.headers['content-length']) > 4096)) throw new Error('Bounded JSON required')
  } catch { return send(400, { error: 'Invalid engineering target, resource or body' }) }
  const controller = new AbortController()
  // Injection may take 12 s info + 12 s status + 30 s fallback + 12 s send, plus local overhead.
  const timeoutMs = req.method === 'POST' && resource === '/api/v1/inject' ? 80000 : 6500
  const timer = setTimeout(() => { controller.abort(); send(504, { error: 'Engineering request timed out' }) }, timeoutMs)
  const disconnected = () => { if (!res.writableEnded) controller.abort() }
  res.once('close', disconnected)
  void (async () => {
    const pinned = pinnedConnection(base, controller.signal)
    try {
      const targetPort = Number(base.port)
      const expectedRole = targetPort === Number(process.env.LOCAL_WORKBENCH_STUDIO_PORT) ? 'studio' : targetPort === Number(process.env.LOCAL_WORKBENCH_DEMO_PORT) ? 'demo' : null
      const expectedPid = expectedRole === 'studio' ? Number(process.env.LOCAL_WORKBENCH_STUDIO_PID) : Number(process.env.LOCAL_WORKBENCH_DEMO_PID)
      const nonce = process.env.LOCAL_WORKBENCH_NONCE
      if (!expectedRole || !nonce || !Number.isInteger(expectedPid) || expectedPid <= 0) return send(403, { error: 'Workbench target is not owned by this instance' })
      const readyResponse = await pinned.request('/__local_workbench_ready', { headers: { Accept: 'application/json' } })
      const ready = await jsonBody(readyResponse, controller)
      if (!readyResponse.ok || ready.nonce !== nonce || ready.pid !== expectedPid || ready.role !== expectedRole) return send(403, { error: 'Workbench target identity changed' })
      let body
      if (req.method === 'POST') {
        const chunks = []; let size = 0
        for await (const chunk of req) { size += chunk.length; if (size > 4096) return send(413, { error: 'Action body limit' }); chunks.push(chunk) }
        const value = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}')
        if (!value || Array.isArray(value) || typeof value !== 'object') return send(400, { error: 'JSON object required' })
        if (resource === '/api/v1/inject') {
          const keys = Object.keys(value).sort().join(',')
          if (keys !== 'dst,origin,payload_hex,request_id' || typeof value.origin !== 'string' || !MAC.test(value.origin) ||
            typeof value.dst !== 'string' || !MAC.test(value.dst) || value.origin === value.dst ||
            typeof value.request_id !== 'string' || !REQUEST.test(value.request_id) ||
            typeof value.payload_hex !== 'string' || !value.payload_hex.length || value.payload_hex.length > 308 ||
            value.payload_hex.length % 2 || !/^[0-9a-fA-F]*$/.test(value.payload_hex)) return send(400, { error: 'origin/dst/payload_hex/request_id only; bounded payload' })
        } else if (resource === '/api/v1/inject/recheck') {
          if (Object.keys(value).sort().join(',') !== 'payload_hex,request_id' || typeof value.request_id !== 'string' || !REQUEST.test(value.request_id) ||
            typeof value.payload_hex !== 'string' || !value.payload_hex.length || value.payload_hex.length > 320 || value.payload_hex.length % 2 || !/^[0-9a-fA-F]+$/.test(value.payload_hex)) return send(400, { error: 'Original request_id and bounded payload_hex required' })
        } else if (resource === '/api/v1/demo/dual-once') {
          const flows = value.flows
          const validFlows = Array.isArray(flows) && flows.length === 2 && flows.every(flow => keysOnly(flow, ['src', 'dst', 'payload_hex']) && Object.keys(flow).sort().join(',') === 'dst,payload_hex,src' && typeof flow.src === 'string' && MAC.test(flow.src) && typeof flow.dst === 'string' && MAC.test(flow.dst) && typeof flow.payload_hex === 'string' && /^(?:[0-9a-fA-F]{2}){1,160}$/.test(flow.payload_hex))
          if (Object.keys(value).sort().join(',') !== 'flows,request_id' || typeof value.request_id !== 'string' || !REQUEST.test(value.request_id) || !validFlows || new Set(flows.flatMap(flow => [flow.src, flow.dst])).size !== 4) return send(400, { error: 'Invalid dual-source task' })
        } else if (resource === '/api/v1/demo/multi-phase') {
          const bindings = value.bindings
          if (Object.keys(value).sort().join(',') !== 'active_duration_ms,bindings,interval_ms,payload_hex,phase_wait_ms,request_id' || typeof value.request_id !== 'string' || !REQUEST.test(value.request_id) || !record(bindings) || Object.keys(bindings).sort().join(',') !== 'A,B,C,D' || !Object.values(bindings).every(mac => typeof mac === 'string' && MAC.test(mac)) || new Set(Object.values(bindings)).size !== 4 || typeof value.payload_hex !== 'string' || !/^(?:[0-9a-fA-F]{2}){1,154}$/.test(value.payload_hex) || !['interval_ms', 'phase_wait_ms', 'active_duration_ms'].every(key => Number.isInteger(value[key]) && value[key] >= 1000 && value[key] <= 40000) || value.phase_wait_ms + value.active_duration_ms > 40000) return send(400, { error: 'Invalid multi-phase task' })
        } else if (resource === '/api/v1/mobility/start') {
          const legacy = Object.keys(value).join(',') === 'script' && validMobilityScript(value.script)
          const payload = typeof value.payload_hex === 'string' && value.payload_hex.length > 0 && value.payload_hex.length <= 308 && value.payload_hex.length % 2 === 0 && /^[0-9a-fA-F]+$/.test(value.payload_hex)
          const request = typeof value.request_id === 'string' && REQUEST.test(value.request_id)
          const manual = Object.keys(value).sort().join(',') === 'mode,path,payload_hex,request_id' && value.mode === 'manual' && Array.isArray(value.path) && value.path.length >= 2 && value.path.length <= 5 && value.path.every(mac => typeof mac === 'string' && MAC.test(mac)) && new Set(value.path).size === value.path.length && payload && request
          const script = Object.keys(value).sort().join(',') === 'dst,mode,origin,payload_hex,request_id,script' && value.mode === 'script' && validMobilityScript(value.script) && typeof value.origin === 'string' && MAC.test(value.origin) && typeof value.dst === 'string' && MAC.test(value.dst) && value.origin !== value.dst && value.script.nodes.some(node => node.mac.toLowerCase() === value.origin) && value.script.nodes.some(node => node.mac.toLowerCase() === value.dst) && payload && request
          const shortcut = value.scenario === 'shortcut' || value.scenario === 'relay_arrival'
          const periodicKeys = shortcut ? 'dst,interval_ms,mode,origin,payload_hex,relay,request_id,scenario,script' : 'dst,interval_ms,mode,origin,payload_hex,request_id,scenario,script'
          const timingKeys = ['phase_wait_ms', 'active_duration_ms']
          const baseFields = Object.keys(value).filter(key => !timingKeys.includes(key)).sort().join(',')
          const timingValid = timingKeys.every(key => !(key in value) || (value.scenario === 'relay_arrival' && Number.isInteger(value[key]) && value[key] >= (key === 'phase_wait_ms' ? 1000 : 5000) && value[key] <= (key === 'phase_wait_ms' ? 300000 : 600000)))
          const periodic = baseFields === periodicKeys && timingValid && value.mode === 'script' && validMobilityScript(value.script) &&
            ['shortcut', 'relay_arrival', 'relay_handover', 'multi_flow'].includes(value.scenario) &&
            Number.isInteger(value.interval_ms) && value.interval_ms >= 1000 && value.interval_ms <= 60000 &&
            typeof value.origin === 'string' && MAC.test(value.origin) && typeof value.dst === 'string' && MAC.test(value.dst) && value.origin !== value.dst &&
            (shortcut ? typeof value.relay === 'string' && MAC.test(value.relay) && value.relay !== value.origin && value.relay !== value.dst :
              value.script.nodes.some(node => node.mac.toLowerCase() === value.origin) && value.script.nodes.some(node => node.mac.toLowerCase() === value.dst)) && payload && request
          const bindings = value.bindings
          const multi = Object.keys(value).sort().join(',') === 'active_duration_ms,bindings,interval_ms,mode,payload_hex,phase_wait_ms,request_id' && value.mode === 'multi_flow_v1' &&
            record(bindings) && Object.keys(bindings).sort().join(',') === 'A,B,C,D' &&
            Object.values(bindings).every(mac => typeof mac === 'string' && MAC.test(mac)) && new Set(Object.values(bindings)).size === 4 &&
            Number.isInteger(value.interval_ms) && value.interval_ms >= 1000 && value.interval_ms <= 60000 &&
            Number.isInteger(value.phase_wait_ms) && value.phase_wait_ms >= 1000 && value.phase_wait_ms <= 300000 &&
            Number.isInteger(value.active_duration_ms) && value.active_duration_ms >= 5000 && value.active_duration_ms <= 600000 &&
            value.phase_wait_ms + value.active_duration_ms <= 60000 && payload && request
          if (!legacy && !manual && !script && !periodic && !multi) return send(400, { error: 'Invalid mobility task' })
        } else if (resource.endsWith('/select')) {
          if (Object.keys(value).join(',') !== 'source_id' || !(value.source_id === null || (typeof value.source_id === 'string' && value.source_id.length > 0 && value.source_id.length <= 256))) return send(400, { error: 'Only source_id accepted' })
        } else if (Object.keys(value).length) return send(400, { error: 'Recording action takes no parameters' })
        // Never forge a trusted Origin toward an arbitrary local service. Check Studio identity first.
        const demo = resource === '/api/v1/demo/dual-once' || resource === '/api/v1/demo/multi-phase' || /^\/api\/v1\/demo\/multi-phase\/[A-Za-z0-9_-]{8,64}\/stop$/.test(resource)
        const phaseDemo = resource.startsWith('/api/v1/demo/multi-phase')
        const healthResponse = await pinned.request(demo ? `/api/v1/demo/${phaseDemo ? 'multi-phase' : 'dual-once'}/bridge-probe-0001` : '/health', { headers: { Accept: 'application/json' } })
        const health = await jsonBody(healthResponse, controller)
        if (demo ? healthResponse.status !== 404 || health.request_id !== 'bridge-probe-0001' || health.state !== 'not_found' || (phaseDemo ? health.mode !== 'legacy_phase_demo' : !Array.isArray(health.flows) || health.flows.length !== 0) : !healthResponse.ok || health.status !== 'ok' || health.role !== 'observation_only' || typeof health.gateway_instance !== 'string') return send(403, { error: 'Unrecognized local service' })
        body = JSON.stringify(value)
      }
      const response = await pinned.request(resource, { method: req.method,
        // The original recording handler replies without consuming its JSON body. Close action
        // connections so unread bytes cannot corrupt the next pooled HTTP request.
        headers: { Accept: 'application/json', ...(body === undefined ? {} : { 'Content-Type': 'application/json', ...(resource.startsWith('/api/v1/demo/') ? {} : { Origin: base.origin }), Connection: 'close' }) },
        ...(body === undefined ? {} : { body }) })
      const value = await jsonBody(response, controller)
      send(response.status, value)
    } catch { send(502, { error: 'Engineering API unavailable; no fallback or device action' }) }
    finally { pinned.close(); clearTimeout(timer); res.off('close', disconnected) }
  })()
}

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import CloudTopologyView from '@/views/CloudTopologyView.vue'
import { CloudHttpError, fetchCloudTopology, parseCloudTopology, lastReportedFrame } from '@/network/cloud-topology'
import { cloudFixture } from './fixtures/cloud-topology'

vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))
beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(101000) })
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals() })
const json = (v: unknown, status = 200) => new Response(JSON.stringify(v), { status, headers: { 'content-type': 'application/json' } })

describe('cloud topology read only', () => {
  it('uses the server-adjusted ages once and preserves unknown GPS and source', () => {
    const raw = cloudFixture(); raw.topology.reports[0]!.gps = null as never
    const view = parseCloudTopology(raw, 'test_site', 101000)
    const n = view.snapshot.nodes.find(n => n.id === '02:00:00:01:00:01')!
    expect(n.reportedAt).toBe(100500); expect(n.position).toBeNull()
    expect(view.snapshot.links.find(l => l.kind === 'wifi')?.sampledAt).toBe(100300)
    expect(view.freshness).toBe('recent')
  })
  it('cannot refresh an old identical snapshot by resetting the reported age', () => {
    const raw = cloudFixture(), first = parseCloudTopology(raw, 'test_site', 101000)
    const next = parseCloudTopology(raw, 'test_site', 141000, first.cursor)
    expect(next.cursor.residence).toBe(41000); expect(next.freshness).toBe('stale_or_clock_unknown')
    expect(next.snapshot.receiver.state).toBe('unavailable')
    const near = { ...raw, captured_at_ms: 66000 }
    const nearFirst = parseCloudTopology(near, 'test_site', 101000)
    expect(nearFirst.freshness).toBe('stale_or_clock_unknown')
    expect(next.snapshot.nodes.find(n => n.id === '02:00:00:01:00:01')?.reportedAt).toBe(100500)
  })
  it('rejects malformed, mismatched and regressed identities, and fails closed for bad clocks', () => {
    const raw = cloudFixture(), first = parseCloudTopology(raw, 'test_site', 101000)
    expect(() => parseCloudTopology({ ...raw, site_id: 'other' }, 'test_site', 101000)).toThrow()
    expect(() => parseCloudTopology({ ...raw, snapshot_seq: 0 }, 'test_site', 102000, first.cursor)).toThrow()
    expect(() => parseCloudTopology({ ...raw, publisher_epoch: 0 }, 'test_site', 102000, first.cursor)).toThrow()
    expect(() => parseCloudTopology({ ...raw, publisher_id: 'other' }, 'test_site', 102000, first.cursor)).toThrow()
    expect(parseCloudTopology({ ...raw, captured_at_ms: 200000 }, 'test_site', 101000).freshness).toBe('stale_or_clock_unknown')
    expect(() => parseCloudTopology({ ...raw, topology: { ...raw.topology, reports: [{}] } }, 'test_site', 101000)).toThrow()
  })
  it('keeps the receiver unavailable and cannot promote a wrong schema or timing into online', () => {
    const raw = cloudFixture(); raw.topology.receiver.gateway_observed = false
    expect(parseCloudTopology(raw, 'test_site', 101000).snapshot.receiver.state).toBe('unavailable')
    expect(parseCloudTopology({ ...raw, freshness: 'stale_or_clock_unknown' }, 'test_site', 101000).snapshot.receiver.state).toBe('unavailable')
    expect(parseCloudTopology({ ...raw, source_clock_verified: false, transport_delay_known: false }, 'test_site', 101000).freshness).toBe('stale_or_clock_unknown')
    expect(() => parseCloudTopology({ ...raw, source_clock_verified: 'unknown' }, 'test_site', 101000)).toThrow()
  })
  it('keeps reported relationships visible only as historical when freshness is unknown', async () => {
    const raw = cloudFixture(); raw.freshness = 'stale_or_clock_unknown'; raw.source_clock_verified = false; raw.transport_delay_known = false; raw.topology.receiver.gateway_observed = false
    const first = raw.topology.reports[0]!
    raw.topology.reports.push({ ...first, report: { ...first.report, observer_id: '02:00:00:01:00:02', neighbors: [] } })
    const parsed = parseCloudTopology(raw, 'test_site', 101000)
    const frame = lastReportedFrame(parsed.snapshot)
    expect(frame.edges.some(e => e.kind === 'wifi')).toBe(true)
    expect(frame.edges.every(e => e.state === 'impaired' && !e.forward && !e.reverse)).toBe(true)
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => json(raw)))
    const w = mount(CloudTopologyView)
    try {
      await w.find('[data-test="cloud-site"]').setValue('test_site'); await w.find('form').trigger('submit'); await flushPromises()
      expect(w.find('[data-test="cloud-status"]').text()).toContain('云端近期收到快照')
      expect(w.find('[data-test="cloud-history-note"]').text()).toContain('不表示当前连通')
      expect(w.findAll('[data-test="historical-edge"]').length).toBeGreaterThan(0)
      expect(w.findAll('.edge.fresh')).toHaveLength(0)
      await vi.advanceTimersByTimeAsync(40000); await flushPromises()
      expect(w.find('[data-test="cloud-status"]').text()).toContain('云端快照已旧')
      expect(w.findAll('[data-test="historical-edge"]').length).toBeGreaterThan(0)
      expect(w.findAll('.edge.fresh')).toHaveLength(0)
    } finally { w.unmount() }
  })
  it('keeps reported edges with unknown times but not missing identities or lost reports', () => {
    const view = parseCloudTopology(cloudFixture(), 'test_site', 101000)
    const wifi = view.snapshot.links.find(l => l.kind === 'wifi')!
    expect(lastReportedFrame(view.snapshot).edges.some(e => e.kind === 'wifi')).toBe(true) // a timestamped peer mention is historical, not a direct report
    const peer = { ...view.snapshot.nodes.find(n => n.id === wifi.to)!, id: wifi.from, directReport: true, reportedAt: 100000 }
    view.snapshot.nodes = [...view.snapshot.nodes.filter(n => n.id !== wifi.from), peer]
    wifi.sampledAt = null
    expect(lastReportedFrame(view.snapshot).edges.some(e => e.kind === 'wifi')).toBe(true)
    wifi.sampledAt = 100000; wifi.state = 'lost'
    expect(lastReportedFrame(view.snapshot).edges.some(e => e.kind === 'wifi')).toBe(false)
    wifi.state = 'oneway'; view.snapshot.nodes = view.snapshot.nodes.filter(n => n.id !== wifi.from)
    expect(lastReportedFrame(view.snapshot).edges.some(e => e.kind === 'wifi')).toBe(false)
  })
  it('renders a peer mentioned by one node as unconfirmed without inventing direct reports', async () => {
    const raw = cloudFixture(); raw.freshness = 'stale_or_clock_unknown'; raw.source_clock_verified = false; raw.transport_delay_known = false; raw.topology.receiver.gateway_observed = false
    Object.assign(raw, { captured_receiver: { gateway_observed: true } })
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => json(raw)))
    const w = mount(CloudTopologyView)
    try {
      await w.find('[data-test="cloud-site"]').setValue('test_site'); await w.find('form').trigger('submit'); await flushPromises()
      expect(w.find('[data-test="historical-graph"]').text()).toContain('仅邻居提及')
      expect(w.findAll('[data-test="historical-edge"]').length).toBeGreaterThan(0)
      expect(w.find('[data-test="captured-gateway"]').text()).toContain('有记录（历史）')
      expect(w.text()).toContain('当前连通性可能未知')
      expect(w.findAll('.edge.fresh')).toHaveLength(0)
    } finally { w.unmount() }
  })
  it('keeps the previous snapshot historical while a replacement publisher awaits its first sample', async () => {
    const raw = { ...cloudFixture(), publisher_session_pending: true }
    const prior = parseCloudTopology(raw, 'test_site', 101000)
    expect(prior.sessionState).toBe('pending')
    expect(prior.cursor.epoch).toBe(raw.publisher_epoch)
    expect(prior.snapshot.receiver.state).toBe('unavailable')
    expect(prior.freshness).toBe('stale_or_clock_unknown')
    expect(() => parseCloudTopology({ ...raw, publisher_session_pending: 'true' }, 'test_site', 101000)).toThrow()
    const absent = { ...raw } as Record<string, unknown>; delete absent.publisher_session_pending
    expect(parseCloudTopology(absent, 'test_site', 101000).sessionState).toBe('unknown')
    expect(parseCloudTopology(absent, 'test_site', 101000).snapshot.receiver.state).toBe('unavailable')
    const next = { ...raw, publisher_session_pending: false, publisher_epoch: 2, snapshot_seq: 1, source_clock_verified: false, transport_delay_known: false }
    expect(parseCloudTopology(next, 'test_site', 102000, prior.cursor).sessionState).toBe('ready')
    expect(parseCloudTopology(next, 'test_site', 102000, prior.cursor).freshness).toBe('stale_or_clock_unknown')
    let current = raw as unknown
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => json(current)))
    const w = mount(CloudTopologyView)
    try {
      await w.find('[data-test="cloud-site"]').setValue('test_site'); await w.find('form').trigger('submit'); await flushPromises()
      expect(w.find('[data-test="cloud-status"]').text()).toContain('等待新采集')
      expect(w.find('[data-test="historical-graph"]').exists()).toBe(true)
      expect(w.find('[data-test="cloud-history-note"]').text()).toContain('不表示当前连通')
      current = next; await vi.advanceTimersByTimeAsync(3000); await flushPromises()
      expect(w.find('[data-test="cloud-status"]').text()).not.toContain('等待新采集')
      expect(w.find('[data-test="cloud-status"]').text()).toContain('当前连通性未知')
      expect(w.find('[data-test="historical-graph"]').exists()).toBe(true)
    } finally { w.unmount() }
  })
  it('uses same-origin GET without an upload token and rejects login HTML and HTTP errors', async () => {
    const fetcher = vi.fn().mockResolvedValueOnce(json(cloudFixture())).mockResolvedValueOnce(new Response('<html>login</html>', { status: 200, headers: { 'content-type': 'text/html' } })).mockResolvedValueOnce(json({}, 401))
    vi.stubGlobal('fetch', fetcher)
    await fetchCloudTopology('test_site')
    expect(fetcher.mock.calls[0]![0]).toBe('/api/v1/network/topology/latest?site_id=test_site')
    expect(fetcher.mock.calls[0]![1]).toMatchObject({ method: 'GET', credentials: 'same-origin', cache: 'no-store', redirect: 'error' })
    expect(fetcher.mock.calls[0]![1].headers).toBeUndefined()
    await expect(fetchCloudTopology('test_site')).rejects.toThrow('CLOUD_RESPONSE_INVALID')
    await expect(fetchCloudTopology('test_site')).rejects.toBeInstanceOf(CloudHttpError)
    await expect(fetchCloudTopology('bad\u0000site')).rejects.toThrow('CLOUD_SITE_INVALID')
  })
  it('ignores an old site response after switching sites', async () => {
    let release!: (value: Response) => void
    const pending = new Promise<Response>(resolve => { release = resolve })
    const other = { ...cloudFixture(), site_id: 'other_site' }
    vi.stubGlobal('fetch', vi.fn().mockReturnValueOnce(pending).mockResolvedValueOnce(json(other)))
    const w = mount(CloudTopologyView, { global: { stubs: { NetworkTopology: true, NetworkRelations: true } } })
    try {
      await w.find('[data-test="cloud-site"]').setValue('test_site'); await w.find('form').trigger('submit')
      await w.find('[data-test="cloud-site"]').setValue('other_site'); await w.find('form').trigger('submit'); await flushPromises()
      expect(w.findComponent({ name: 'NetworkTopology' }).props('namespace')).toBe('cloud:other_site')
      release(json(cloudFixture())); await flushPromises()
      expect(w.findComponent({ name: 'NetworkTopology' }).props('namespace')).toBe('cloud:other_site')
    } finally { w.unmount() }
  })
  it('shows unavailable receiver and clears data when authorization is revoked', async () => {
    const raw = cloudFixture(); raw.topology.receiver.gateway_observed = false
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json(raw)).mockResolvedValueOnce(json({}, 403)))
    const w = mount(CloudTopologyView, { global: { stubs: { NetworkTopology: true, NetworkRelations: true } } })
    try {
      await w.find('[data-test="cloud-site"]').setValue('test_site'); await w.find('form').trigger('submit'); await flushPromises()
      expect(w.find('[data-test="cloud-status"]').text()).toContain('现场接收器状态不可用')
      expect(w.find('[data-test="historical-graph"]').exists()).toBe(true)
      await vi.advanceTimersByTimeAsync(3000); await flushPromises()
      expect(w.find('[data-test="cloud-status"]').text()).toContain('无权查看')
      expect(w.findComponent({ name: 'NetworkTopology' }).exists()).toBe(false)
      expect(w.find('[data-test="historical-graph"]').exists()).toBe(false)
    } finally { w.unmount() }
  })
  it('shows empty, authentication and interrupted states without guessing online', async () => {
    const fetcher = vi.fn().mockResolvedValueOnce(json({}, 404)).mockResolvedValueOnce(json({}, 401)).mockResolvedValueOnce(json(cloudFixture())).mockRejectedValueOnce(new Error('offline'))
    vi.stubGlobal('fetch', fetcher)
    const w = mount(CloudTopologyView, { global: { stubs: { NetworkTopology: true, NetworkRelations: true } } })
    try {
      expect(w.text()).toContain('请输入站点编号'); expect(fetcher).not.toHaveBeenCalled()
      await w.find('[data-test="cloud-site"]').setValue('test_site'); await w.find('form').trigger('submit'); await flushPromises()
      expect(w.find('[data-test="cloud-status"]').text()).toContain('尚无快照')
      await w.find('form').trigger('submit'); await flushPromises(); expect(w.find('[data-test="cloud-status"]').text()).toContain('需要登录')
      await w.find('form').trigger('submit'); await flushPromises(); expect(w.find('[data-test="cloud-status"]').text()).toContain('云端近期收到拓扑快照')
      await vi.advanceTimersByTimeAsync(3000); await flushPromises()
      expect(w.find('[data-test="cloud-status"]').text()).toContain('连接中断')
      expect(w.find('[data-test="historical-graph"]').exists()).toBe(true)
    } finally { w.unmount() }
  })
})

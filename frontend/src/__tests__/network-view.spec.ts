import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import NetworkView from '@/views/NetworkView.vue'
import { useNetworkStore } from '@/stores/network'
import { cloudFixture } from './fixtures/cloud-topology'
// @ts-expect-error plain JavaScript fixture
import { makeSnapshot } from './fixtures/mock.mjs'
let wrapper: VueWrapper | undefined
let network: ReturnType<typeof useNetworkStore>
const mountView = () => mount(NetworkView, { props: { workspace: network.workspace } })
beforeEach(() => {
  setActivePinia(createPinia()); localStorage.clear(); network = useNetworkStore()
  vi.spyOn(network, 'start').mockResolvedValue()
  vi.spyOn(network, 'stop').mockImplementation(() => undefined)
  network.workspace = 'mock'; network.snapshot = makeSnapshot(); network.receivedAt = Date.now(); network.status = 'online'
})
afterEach(() => { wrapper?.unmount(); wrapper = undefined; vi.restoreAllMocks(); vi.unstubAllGlobals() })

describe('shared platform and standalone network view', () => {
  it('loads the configured cloud site in the interactive workbench and switches to this device gateway', async () => {
    const sample = cloudFixture(); sample.source_clock_verified = false; sample.transport_delay_known = false
    const fetcher = vi.fn(async (url: string) => new Response(JSON.stringify(url.includes('default-site')
      ? { schema: 'network.topology.default-site.v1', configured: true, site_id: 'test_site' } : sample), { headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetcher); network.workspace = 'real'; wrapper = mountView(); await flushPromises()
    expect(fetcher.mock.calls[0]![0]).toContain('/default-site')
    expect(fetcher.mock.calls[1]![0]).toContain('site_id=test_site')
    expect(wrapper.find('[data-test="network-workspace"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('最近上报，当前状态未知')
    expect(wrapper.find('[data-test="network-topology"]').text()).toContain('历史上报 · 当前状态未知')
    expect(wrapper.find('[data-test="network-topology"]').text()).not.toContain('暂时失效')
    expect(wrapper.find('[data-test="network-relations"]').text()).not.toContain('暂时失效')
    expect(wrapper.findAll('[data-list-node]').length).toBeGreaterThan(0)
    expect(wrapper.find('[data-node]').exists()).toBe(true)
    await wrapper.find('[data-node]').trigger('click')
    expect(wrapper.find('.inspector h3').exists()).toBe(true)
    await wrapper.findAll('.segmented button').find(button => button.text().includes('手动布局'))!.trigger('click')
    expect(wrapper.find('.segmented button.active').text()).toContain('手动布局')
    expect(wrapper.find('[data-test="network-synthetic"]').exists()).toBe(false)
    await wrapper.findAll('.connection-modes button')[1]!.trigger('click')
    expect(wrapper.text()).toContain('127.0.0.1 指当前浏览器所在设备')
    expect(wrapper.findAll('[data-list-node]')).toHaveLength(0)
  })
  it('shows unconfigured default without fetching or inventing a site', async () => {
    const fetcher = vi.fn(async () => new Response(JSON.stringify({ schema: 'network.topology.default-site.v1', configured: false, site_id: null, reason: 'not_configured' }), { headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetcher); network.workspace = 'real'; wrapper = mountView(); await flushPromises()
    expect(wrapper.text()).toContain('服务器尚未配置默认站点')
    expect(fetcher).toHaveBeenCalledTimes(1)
    expect(wrapper.findAll('[data-list-node]')).toHaveLength(0)
  })
  it('ignores a delayed cloud response after switching to the local gateway', async () => {
    let finish!: (response: Response) => void
    const pending = new Promise<Response>(resolve => { finish = resolve })
    const fetcher = vi.fn(async (url: string) => url.includes('default-site')
      ? new Response(JSON.stringify({ schema: 'network.topology.default-site.v1', configured: true, site_id: 'test_site' }), { headers: { 'Content-Type': 'application/json' } }) : pending)
    vi.stubGlobal('fetch', fetcher); network.workspace = 'real'; wrapper = mountView(); await flushPromises()
    await wrapper.findAll('.connection-modes button')[1]!.trigger('click')
    finish(new Response(JSON.stringify(cloudFixture()), { headers: { 'Content-Type': 'application/json' } })); await flushPromises()
    expect(wrapper.findAll('[data-list-node]')).toHaveLength(0)
    expect(wrapper.text()).toContain('127.0.0.1 指当前浏览器所在设备')
  })
  it.each([401, 403, 404])('clears the cloud snapshot and selected details after HTTP %s', async status => {
    let deny = false
    const fetcher = vi.fn(async (url: string) => url.includes('default-site')
      ? new Response(JSON.stringify({ schema: 'network.topology.default-site.v1', configured: true, site_id: 'test_site' }), { headers: { 'Content-Type': 'application/json' } })
      : deny ? new Response('', { status }) : new Response(JSON.stringify(cloudFixture()), { headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', fetcher); network.workspace = 'real'; wrapper = mountView(); await flushPromises()
    expect(wrapper.findAll('[data-list-node]').length).toBeGreaterThan(0)
    await wrapper.find('[data-list-node]').trigger('click')
    await wrapper.find('.observer-button').trigger('click'); deny = true
    await wrapper.find('.observer-button').trigger('click'); await flushPromises()
    expect(wrapper.findAll('[data-list-node]')).toHaveLength(0)
    expect(wrapper.find('.inspector h3').exists()).toBe(false)
    expect(wrapper.find('[role="alert"]').text()).toContain(status === 401 ? '需要登录后查看现场拓扑' : status === 403 ? '无权查看该站点' : '站点尚无快照或读取接口不存在')
  })
  it('retains the last cloud snapshot as historical after a temporary server failure', async () => {
    let fail = false
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('default-site')
      ? new Response(JSON.stringify({ schema: 'network.topology.default-site.v1', configured: true, site_id: 'test_site' }), { headers: { 'Content-Type': 'application/json' } })
      : fail ? new Response('', { status: 503 }) : new Response(JSON.stringify(cloudFixture()), { headers: { 'Content-Type': 'application/json' } })))
    network.workspace = 'real'; wrapper = mountView(); await flushPromises()
    expect(wrapper.findAll('[data-list-node]').length).toBeGreaterThan(0)
    await wrapper.find('.observer-button').trigger('click'); fail = true
    await wrapper.find('.observer-button').trigger('click'); await flushPromises()
    expect(wrapper.findAll('[data-list-node]').length).toBeGreaterThan(0)
    expect(wrapper.find('[data-test="network-topology"]').text()).toContain('历史上报 · 当前状态未知')
    expect(wrapper.find('[role="alert"]').text()).toContain('云端连接中断或响应无效')
  })
  it('clears the last cloud snapshot when the default-site endpoint returns 404', async () => {
    let missing = false
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('default-site')
      ? missing ? new Response('', { status: 404 }) : new Response(JSON.stringify({ schema: 'network.topology.default-site.v1', configured: true, site_id: 'test_site' }), { headers: { 'Content-Type': 'application/json' } })
      : new Response(JSON.stringify(cloudFixture()), { headers: { 'Content-Type': 'application/json' } })))
    network.workspace = 'real'; wrapper = mountView(); await flushPromises()
    expect(wrapper.findAll('[data-list-node]').length).toBeGreaterThan(0)
    await wrapper.find('.observer-button').trigger('click'); missing = true
    await wrapper.find('.observer-button').trigger('click'); await flushPromises()
    expect(wrapper.findAll('[data-list-node]')).toHaveLength(0)
    expect(wrapper.find('[role="alert"]').text()).toContain('站点尚无快照或读取接口不存在')
  })
  it('restores the real store when switching mock to server and then local gateway', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('', { status: 401 })))
    network.workspace = 'mock'; wrapper = mountView()
    await wrapper.setProps({ workspace: 'real' }); await flushPromises()
    await wrapper.findAll('.connection-modes button')[1]!.trigger('click')
    expect(network.workspace).toBe('real')
    const connect = vi.spyOn(network, 'connect').mockResolvedValue()
    await wrapper.find('.connection-form').trigger('submit')
    expect(connect).toHaveBeenCalledWith('gateway', expect.any(Object))
  })
  it('restores a configured local gateway without using a remote server relay', async () => {
    vi.stubGlobal('location', { origin: 'https://remote.example', hostname: 'remote.example', protocol: 'https:' })
    const config = { schema: 'network.config.v2', enabled: true, mode: 'gateway', gatewayRelayPath: '/relay', engineeringRelayPath: '/engineering', profiles: {
      server: { apiBaseUrl: '', protocol: 'network-v1' }, gateway: { apiBaseUrl: 'http://127.0.0.1:8794', protocol: 'lora-v1' },
    } }
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('network-config')
      ? new Response(JSON.stringify(config), { headers: { 'Content-Type': 'application/json' } }) : new Response('', { status: 401 })))
    network.workspace = 'real'; wrapper = mountView(); await flushPromises()
    await wrapper.findAll('.connection-modes button')[1]!.trigger('click'); await flushPromises()
    expect(network.configuration.gatewayRelayPath).toBeUndefined()
    expect(network.configuration.engineeringRelayPath).toBeUndefined()
    expect(network.profile.apiBaseUrl).toBe('http://127.0.0.1:8794')
    expect(wrapper.text()).toContain('127.0.0.1 指当前浏览器所在设备')
  })
  it.each(['404', 'invalid'])('clears preexisting relays on a remote page when config is %s and the operator connects', async failure => {
    vi.stubGlobal('location', { origin: 'http://remote.example', hostname: 'remote.example', protocol: 'http:' })
    const fetcher = vi.fn(async (url: string) => {
      if (url.includes('default-site')) return new Response('', { status: 401 })
      if (url.includes('network-config')) return failure === '404' ? new Response('', { status: 404 }) : new Response('{bad-json', { headers: { 'Content-Type': 'application/json' } })
      return new Response('', { status: 503 })
    })
    vi.stubGlobal('fetch', fetcher); network.workspace = 'real'
    network.configuration = { ...network.configuration, gatewayRelayPath: '/old-relay', engineeringRelayPath: '/old-engineering' }
    wrapper = mount(NetworkView, { props: { workspace: 'real' }, attachTo: document.body }); await flushPromises()
    await wrapper.findAll('.connection-modes button')[1]!.trigger('click'); await flushPromises()
    expect(network.configuration.gatewayRelayPath).toBeUndefined()
    expect(network.configuration.engineeringRelayPath).toBeUndefined()
    // Defend the actual submit even if shared configuration is changed after selection.
    network.configuration = { ...network.configuration, gatewayRelayPath: '/old-relay', engineeringRelayPath: '/old-engineering' }
    await wrapper.find('.connect-button').trigger('click'); await flushPromises()
    const urls = fetcher.mock.calls.map(([url]) => String(url))
    expect(urls.some(url => url.includes('/old-relay') || url.includes('/old-engineering'))).toBe(false)
    expect(urls.some(url => url.includes('127.0.0.1:8794/api/v1/lora/topology'))).toBe(true)
  })
  it('keeps the existing relay after a local config failure and uses it on connection', async () => {
    vi.stubGlobal('location', { origin: 'http://localhost:10518', hostname: 'localhost', protocol: 'http:' })
    const fetcher = vi.fn(async (url: string) => new Response('', { status: url.includes('default-site') ? 401 : url.includes('network-config') ? 404 : 503 }))
    vi.stubGlobal('fetch', fetcher); network.workspace = 'real'
    network.configuration = { ...network.configuration, gatewayRelayPath: '/old-relay', engineeringRelayPath: '/old-engineering' }
    wrapper = mount(NetworkView, { props: { workspace: 'real' }, attachTo: document.body }); await flushPromises()
    await wrapper.findAll('.connection-modes button')[1]!.trigger('click'); await flushPromises()
    expect(network.configuration.gatewayRelayPath).toBe('/old-relay')
    await wrapper.find('.connect-button').trigger('click'); await flushPromises()
    const urls = fetcher.mock.calls.map(([url]) => String(url))
    expect(urls.some(url => url.startsWith('/old-engineering') || url.startsWith('/old-relay'))).toBe(true)
  })
  it('retains local relay capabilities when the workbench itself is on loopback', async () => {
    vi.stubGlobal('location', { origin: 'http://localhost:10518', hostname: 'localhost', protocol: 'http:' })
    const config = { schema: 'network.config.v2', enabled: true, mode: 'gateway', gatewayRelayPath: '/relay', engineeringRelayPath: '/engineering', profiles: {
      server: { apiBaseUrl: '', protocol: 'network-v1' }, gateway: { apiBaseUrl: 'http://127.0.0.1:8794', protocol: 'lora-v1' },
    } }
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.includes('network-config')
      ? new Response(JSON.stringify(config), { headers: { 'Content-Type': 'application/json' } }) : new Response('', { status: 401 })))
    network.workspace = 'real'; wrapper = mountView(); await flushPromises()
    await wrapper.findAll('.connection-modes button')[1]!.trigger('click'); await flushPromises()
    expect(network.configuration.gatewayRelayPath).toBe('/relay')
    expect(network.configuration.engineeringRelayPath).toBe('/engineering')
    expect(network.status).toBe('disabled')
  })
  it('labels unverified sources briefly without claiming measurement', async () => {
    network.workspace = 'real'; wrapper = mountView(); await wrapper.findAll('.connection-modes button')[1]!.trigger('click')
    network.snapshot = { ...makeSnapshot(), provenance: 'unknown' }; await wrapper.vm.$nextTick()
    expect(wrapper.find('.provenance-chip').text()).toBe('来源未确认')
    expect(wrapper.find('.provenance-chip').classes()).toContain('unverified')
    expect(wrapper.text()).not.toContain('服务声明：实测')
    expect(wrapper.find('[data-test="unverified-gateway"]').exists()).toBe(false)
  })
  it('always marks synthetic evidence and separates the receiver from reporting members', () => {
    wrapper = mountView()
    expect(wrapper.find('[data-test="network-synthetic"]').text()).toContain('模拟数据')
    expect(wrapper.findAll('[data-list-node]')).toHaveLength(6)
    expect(wrapper.find('.metrics').text()).toContain('不含接收网关')
  })
  it('selects and searches by MAC without relabeling node identities', async () => {
    wrapper = mountView()
    await wrapper.find('[data-list-node="02:00:00:01:00:02"]').trigger('click')
    expect(wrapper.find('.inspector h3').text()).toBe('NODE 02')
    await wrapper.find('input[type="search"]').setValue('01:00:02')
    expect(wrapper.findAll('[data-list-node]')).toHaveLength(1)
  })
  it('retains members and shows no geographic markers when GPS is unavailable', async () => {
    network.snapshot = makeSnapshot({ scenario: 'no-gps' }); wrapper = mountView()
    const button = wrapper.findAll('.segmented button').find(b => b.text().includes('GPS 布局'))!
    await button.trigger('click')
    expect(wrapper.text()).toContain('没有可用的 GPS 位置')
    expect(wrapper.findAll('[data-node]')).toHaveLength(0)
    expect(wrapper.findAll('[data-list-node]')).toHaveLength(6)
  })
  it('does not fabricate an empty graph or fake data on an unavailable backend', async () => {
    network.workspace = 'real'; wrapper = mountView(); await wrapper.findAll('.connection-modes button')[1]!.trigger('click')
    network.snapshot = null; network.status = 'error'; network.error = 'NETWORK_HTTP_503'; await wrapper.vm.$nextTick()
    expect(wrapper.find('[role="alert"]').text()).toContain('不会自动切换到模拟数据')
    expect(wrapper.findAll('[data-list-node]')).toHaveLength(0)
    expect(wrapper.find('[data-test="network-synthetic"]').exists()).toBe(false)
  })
  it('shows explicit disabled production state with no prefilled graph', async () => {
    network.workspace = 'real'; wrapper = mountView(); await wrapper.findAll('.connection-modes button')[1]!.trigger('click')
    network.snapshot = null; network.status = 'disabled'; await wrapper.vm.$nextTick()
    expect(wrapper.text()).toContain('网络数据服务尚未启用')
    expect(wrapper.find('.connection-state').classes()).toContain('neutral')
    expect(wrapper.findAll('[data-node]')).toHaveLength(0)
  })
  it('defaults to a clear logical layout so unlocated and missing members stay visible', () => {
    wrapper = mountView()
    expect(wrapper.find('.segmented button.active').text()).toContain('清晰布局')
    expect(wrapper.find('.segmented button.active').attributes('aria-pressed')).toBe('true')
    expect(wrapper.find('[data-test="gps-summary"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-node]')).toHaveLength(6) // the gateway remains visible but is never a mesh shortcut
  })
  it('retains explicit GPS layout with a north arrow, scale and unlocated exclusion', async () => {
    wrapper = mountView(); await wrapper.findAll('.segmented button').find(b => b.text().includes('GPS 布局'))!.trigger('click')
    expect(wrapper.find('[data-test="gps-summary"]').text()).toContain('5 / 6 GPS')
    expect(wrapper.find('[data-test="gps-map-guide"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-node]')).toHaveLength(5)
  })
  it('shows report timeouts without promoting never-observed inventory to an alert or graph node', () => {
    network.snapshot = makeSnapshot({ scenario: 'stale' }); const absent = network.snapshot!.nodes.find(n => n.role !== 'gateway')!
    absent.reportedAt = null; absent.registration = 'fleet'; wrapper = mountView()
    expect(wrapper.find('[data-test="network-alerts"]').text()).not.toContain('已登记 · 未收到报告')
    expect(wrapper.find('[data-test="network-alerts"]').text()).toContain('报告超时')
    expect(wrapper.findAll('.graph-node.unknown')).toHaveLength(0)
    expect(wrapper.findAll('.graph-node.stale').length).toBeGreaterThan(0)
    expect(wrapper.find('[data-test="network-relations"]').exists()).toBe(true)
  })
  it('lets an operator tag a NODE without changing its name, identity or flight binding', async () => {
    wrapper = mountView(); await wrapper.find('[data-list-node="02:00:00:01:00:02"]').trigger('click')
    expect(wrapper.find('#network-node-tag').element).toBeInstanceOf(HTMLSelectElement)
    expect((wrapper.find('#network-node-tag').element as HTMLSelectElement).value).toBe('node')
    await wrapper.find('#network-node-tag').setValue('robot')
    expect(wrapper.find('.inspector h3').text()).toBe('NODE 02')
    expect(wrapper.find('[data-list-node="02:00:00:01:00:02"]').text()).toContain('标签：机器人')
    expect(network.snapshot!.nodes[2]!.binding).toBeNull()
  })
  it('has only server and gateway choices in the real workspace', () => {
    network.workspace = 'real'; network.snapshot = null; network.status = 'disabled'; wrapper = mountView()
    expect(wrapper.findAll('.connection-modes button').map(b => b.text())).toEqual(['服务器', '本地网关'])
    expect(wrapper.find('[data-test="network-synthetic"]').exists()).toBe(false)
    expect(wrapper.find('#network-scenario').exists()).toBe(false)
    expect(wrapper.text()).toContain('未连接，不显示模拟数据')
  })
  it('describes a blocked mock service explicitly rather than presenting it as a connection', async () => {
    network.workspace = 'real'; wrapper = mountView(); await wrapper.findAll('.connection-modes button')[1]!.trigger('click')
    network.snapshot = null; network.status = 'error'; network.error = 'NETWORK_SYNTHETIC_REJECTED'; await wrapper.vm.$nextTick()
    expect(wrapper.find('[role="alert"]').text()).toContain('已阻止模拟数据进入真实工作区')
    expect(wrapper.findAll('[data-list-node]')).toHaveLength(0)
  })
  it('keeps the mock banner even when the demo backend has not returned any snapshot', () => {
    network.snapshot = null; network.status = 'error'; wrapper = mountView()
    expect(wrapper.find('[data-test="network-synthetic"]').text()).toContain('MOCK')
    expect(wrapper.find('[data-test="real-connection"]').exists()).toBe(false)
  })
})


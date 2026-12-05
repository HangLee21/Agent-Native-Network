// TEST ONLY: fabricated injection/trace fixtures, never a hardware or delivery claim.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import PacketLab from '@/components/network/PacketLab.vue'
import NetworkTopology from '@/components/network/NetworkTopology.vue'
import { gatewaySnapshot } from '@/network/gateway'
import { useNetworkStore } from '@/stores/network'
import { legacyGatewayFixture } from './fixtures/network'
import type { NetworkSnapshot } from '@/network/types'
import type { Transmission } from '@/network/transmission'

const at = 100000
const sample = () => gatewaySnapshot(legacyGatewayFixture(), at, 'TEST-ONLY-client')
const source = (s: NetworkSnapshot) => s.nodes.find(n => n.role !== 'gateway')!
const other = (s: NetworkSnapshot) => s.nodes.filter(n => n.role !== 'gateway')[1]!
const props = (s = sample()) => ({ snapshot: s, now: at, selected: source(s).id, disabled: false })

beforeEach(() => {
  vi.useFakeTimers(); vi.setSystemTime(at); localStorage.clear(); setActivePinia(createPinia())
  vi.stubGlobal('crypto', { randomUUID: () => '00000000-0000-0000-0000-000000000000' })
})
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

describe('explicit UART packet lab', () => {
  it('does not expose raw node addresses in selectable labels or errors', async () => {
    const s = sample(), a = source(s), b = other(s), network = useNetworkStore()
    a.label = a.id; b.label = b.id
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'tailscale', firmware_change_required: false, last: null, last_error: null }
    vi.spyOn(network, 'sendPacket').mockRejectedValue(new Error(`connection failed ${a.id}`))
    const w = mount(PacketLab, { props: props(s) })
    try {
      await w.find('form').trigger('submit'); await flushPromises()
      expect(w.text()).not.toContain(a.id)
      expect(w.text()).not.toContain(b.id)
      expect(w.text()).toContain('未识别节点')
    } finally { w.unmount() }
  })
  it('keeps listening for a matching relay that arrives after the destination record', async () => {
    const s = sample(), network = useNetworkStore(), a = source(s), b = other(s), relay = '02:00:00:00:00:03', sha = 'a'.repeat(64)
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'tailscale', firmware_change_required: false, last: null, last_error: null }
    vi.spyOn(network, 'sendPacket').mockResolvedValue({ ok: true, injection: { request_id: 'inj-000000000000000000000000', origin: a.id, dst: b.id, payload_sha256: sha, payload_bytes: 2, packet_seq: 7, origin_boot: 3, sent_at: at, status: 'sent', error: null }, result: { accepted: true, delivery_status: 'destination_unconfirmed', origin: a.id, dst: b.id, origin_boot: 3, seq: 7, admission_state: 'accepted', payload_sha256: sha } })
    const row = { packet_id: 'a'.repeat(64), origin: a.id, dst: b.id, origin_boot: 3, seq: 7, payload_sha256: sha, kind: 'destination_received' as const, payload_bytes: 2, segment: 1, record_at_ms: 1, observed_at: at + 1, observer_node: b.id, gap_before: 0 }
    vi.spyOn(network, 'packetPageAfter').mockImplementation(async () => ({ items: Date.now() >= at + 1000 ? [row, { ...row, packet_id: 'b'.repeat(64), kind: 'relay_received', observer_node: relay }] : [row], next: null }))
    const w = mount(PacketLab, { props: props(s) })
    try {
      await w.find('form').trigger('submit'); await flushPromises()
      expect(w.find('[data-test="packet-phase"]').text()).toBe('目的端已收到')
      await vi.advanceTimersByTimeAsync(1200); await flushPromises()
      expect(w.emitted('track')?.slice(-1)[0]?.[0]).toMatchObject({ status: 'arrived', relays: [relay], path: [] })
    } finally { w.unmount() }
  })
  it('reports only matching relay observations without claiming an ordered route', async () => {
    const s = sample(), network = useNetworkStore(), a = source(s), b = other(s), relay = '02:00:00:00:00:03', otherRelay = '02:00:00:00:00:04', sha = 'a'.repeat(64)
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'tailscale', firmware_change_required: false, last: null, last_error: null }
    vi.spyOn(network, 'sendPacket').mockResolvedValue({ ok: true, injection: { request_id: 'inj-000000000000000000000000', origin: a.id, dst: b.id, payload_sha256: sha, payload_bytes: 2, packet_seq: 7, origin_boot: 3, sent_at: at, status: 'sent', error: null }, result: { accepted: true, delivery_status: 'destination_unconfirmed', origin: a.id, dst: b.id, origin_boot: 3, seq: 7, admission_state: 'accepted_pending_events', payload_sha256: sha } })
    const row = { packet_id: 'a'.repeat(64), origin: a.id, dst: b.id, origin_boot: 3, seq: 7, payload_sha256: sha, kind: 'relay_received' as const, payload_bytes: 2, segment: 1, record_at_ms: 1, observed_at: at + 1, observer_node: relay, gap_before: 0 }
    vi.spyOn(network, 'packetPageAfter').mockResolvedValue({ items: [row, { ...row, observer_node: otherRelay, seq: 8 }], next: null })
    vi.spyOn(network, 'injectionRecord').mockResolvedValue(null)
    const w = mount(PacketLab, { props: props(s) })
    try {
      await w.find('form').trigger('submit'); await flushPromises()
      const track = w.emitted('track')?.slice(-1)[0]?.[0]
      expect(track).toMatchObject({ origin: a.id, dst: b.id, relays: [relay], path: [] })
      expect(w.find('.path').text()).toContain('顺序不代表路径')
      expect(w.find('[data-test="packet-phase"]').text()).not.toContain('目的端已收到')
    } finally { w.unmount() }
  })
  it('rechecks the original payload without resending and displays only matching destination evidence', async () => {
    const s = sample(), network = useNetworkStore(), a = source(s), b = other(s)
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'tailscale', firmware_change_required: false, last: null, last_error: null }
    const originalId = 'inj-000000000000000000000000', sha = 'a'.repeat(64)
    const send = vi.spyOn(network, 'sendPacket').mockResolvedValue({ ok: true, injection: { request_id: originalId, origin: a.id, dst: b.id, payload_sha256: sha, payload_bytes: 2, packet_seq: 7, origin_boot: 3, sent_at: at, status: 'sent', error: null }, result: { accepted: true, delivery_status: 'destination_unconfirmed', origin: a.id, dst: b.id, origin_boot: 3, seq: 7, admission_state: 'accepted_pending_events', payload_sha256: sha } })
    let rechecked = false
    const recheck = vi.spyOn(network, 'recheckInjection').mockImplementation(async () => { rechecked = true; return { ok: true, queued: true } })
    vi.spyOn(network, 'packetPageAfter').mockImplementation(async () => ({ items: rechecked ? [{ packet_id: 'a'.repeat(64), origin: a.id, dst: b.id, origin_boot: 3, seq: 7, payload_sha256: sha, kind: 'destination_received', payload_bytes: 2, segment: 1, record_at_ms: 1, observed_at: at + 1, observer_node: b.id, gap_before: 0 }] : [], next: null }))
    vi.spyOn(network, 'injectionRecord').mockResolvedValue({ request_id: originalId, origin: a.id, dst: b.id, payload_sha256: sha, payload_bytes: 2, packet_seq: 7, origin_boot: 3, sent_at: at, status: 'sent', error: null, receipt_collection: { state: 'unknown', reason: 'cache_scan_incomplete' } })
    const w = mount(PacketLab, { props: props(s) })
    try {
      await w.find('.payload input').setValue('hi')
      await w.find('form').trigger('submit'); await flushPromises()
      expect(w.find('[data-test="packet-phase"]').text()).toBe('收件采集未知')
      await w.find('.payload input').setValue('different')
      await w.find('[data-test="receipt-recheck"]').trigger('click'); await flushPromises()
      expect(recheck).toHaveBeenCalledWith(originalId, '6869')
      expect(send).toHaveBeenCalledTimes(1)
      expect(w.find('[data-test="packet-phase"]').text()).toBe('目的端已收到')
      expect(w.find('.timeline').text()).toContain('目的端已收到')
      await w.find('.actions button[type="button"]').trigger('click')
      expect(w.find('[data-test="receipt-recheck"]').exists()).toBe(false)
    } finally { w.unmount() }
  })
  it('ends tracking and clears the map at the receipt deadline without resending', async () => {
    const s = sample(), network = useNetworkStore(), a = source(s), b = other(s)
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'tailscale', firmware_change_required: false, last: null, last_error: null }
    const send = vi.spyOn(network, 'sendPacket').mockResolvedValue({ ok: true, injection: { request_id: 'inj-000000000000000000000000', origin: a.id, dst: b.id, payload_sha256: 'a'.repeat(64), payload_bytes: 2, packet_seq: 7, origin_boot: 3, sent_at: at, status: 'sent', error: null }, result: { accepted: true, delivery_status: 'destination_unconfirmed', origin: a.id, dst: b.id, origin_boot: 3, seq: 7, admission_state: 'accepted_pending_events', payload_sha256: 'a'.repeat(64) } })
    vi.spyOn(network, 'packetPageAfter').mockResolvedValue({ items: [], next: null })
    vi.spyOn(network, 'injectionRecord').mockResolvedValue(null)
    const w = mount(PacketLab, { props: props(s) })
    try {
      await w.find('form').trigger('submit'); await flushPromises()
      await vi.advanceTimersByTimeAsync(106000); await flushPromises()
      expect(w.find('[data-test="packet-phase"]').text()).toBe('等待回执超时')
      expect(w.find('[data-test="packet-send"]').text()).toBe('发送并追踪')
      expect(w.emitted('track')?.slice(-1)[0]).toEqual([null])
      expect(send).toHaveBeenCalledTimes(1)
    } finally { w.unmount() }
  })
  it.each([
    ['destination_unavailable', '未能读取目的端收件记录，消息是否到达未知'],
    ['destination_cache_unavailable', '目的端收件记录缓存不可用，消息是否到达未知'],
    ['destination_cache_stale', '目的端收件记录缓存未及时更新，消息是否到达未知'],
    ['cache_scan_incomplete', '目的端收件记录尚未查全，消息是否到达未知'],
    ['destination_identity_unverified', '无法核实目的端身份，消息是否到达未知'],
  ])('freezes endpoints and explains collection reason %s', async (reason, explanation) => {
    const s = sample(), network = useNetworkStore(), a = source(s), b = other(s)
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'tailscale', firmware_change_required: false, last: null, last_error: null }
    const send = vi.spyOn(network, 'sendPacket').mockResolvedValue({ ok: true, injection: { request_id: 'inj-000000000000000000000000', origin: a.id, dst: b.id, payload_sha256: 'a'.repeat(64), payload_bytes: 2, packet_seq: 7, origin_boot: 3, sent_at: at, status: 'sent', error: null }, result: { accepted: true, delivery_status: 'destination_unconfirmed', origin: a.id, dst: b.id, origin_boot: 3, seq: 7, admission_state: 'accepted_pending_events', payload_sha256: 'a'.repeat(64) } })
    const pages = vi.spyOn(network, 'packetPageAfter').mockResolvedValue({ items: [], next: null })
    vi.spyOn(network, 'injectionRecord').mockResolvedValueOnce(null).mockResolvedValue({ request_id: 'inj-000000000000000000000000', origin: a.id, dst: b.id, payload_sha256: 'a'.repeat(64), payload_bytes: 2, packet_seq: 7, origin_boot: 3, sent_at: at, status: 'sent', error: null, receipt_collection: { state: 'unknown', reason } })
    const w = mount(PacketLab, { props: props(s) })
    try {
      await w.find('form').trigger('submit'); await flushPromises()
      expect(w.find('[data-test="packet-phase"]').text()).toBe('源端已受理，等待目的端回执')
      expect(w.emitted('track')?.slice(-1)[0]?.[0]).toMatchObject({ origin: a.id, dst: b.id, status: 'accepted' })
      await w.setProps({ selected: b.id })
      await vi.advanceTimersByTimeAsync(3600); await flushPromises()
      expect(pages.mock.calls.every(call => call[0].includes(encodeURIComponent(a.id)))).toBe(true)
      expect(w.find('[data-test="packet-phase"]').text()).toBe('收件采集未知')
      expect(w.find('[role="alert"]').text()).toContain(`${explanation} (${reason})`)
      expect(w.find('[data-test="packet-send"]').text()).toBe('发送并追踪')
      expect(w.emitted('track')?.slice(-1)[0]).toEqual([null])
      expect(send).toHaveBeenCalledTimes(1)
    } finally { w.unmount() }
  })
  it('tracks a delayed Tailscale reply from before the response and waits for late collected evidence', async () => {
    const s = sample(), network = useNetworkStore(), a = source(s), b = other(s)
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'tailscale', firmware_change_required: false, last: null, last_error: null }
    vi.spyOn(network, 'sendPacket').mockImplementation(() => new Promise(resolve => setTimeout(() => resolve({
      ok: true,
      injection: { request_id: 'inj-000000000000000000000000', origin: a.id, dst: b.id, payload_sha256: 'a'.repeat(64), payload_bytes: 2, packet_seq: 11, origin_boot: 7, sent_at: at, status: 'sent', error: null },
      result: { accepted: true, delivery_status: 'destination_unconfirmed', origin: a.id, origin_boot: 7, seq: 11, dst: b.id, admission_state: 'accepted', payload_sha256: 'a'.repeat(64) },
    }), 21000)))
    const packets = vi.spyOn(network, 'packetPageAfter').mockImplementation(async query => ({
      items: Date.now() >= at + 111000 ? [{ packet_id: 'a'.repeat(64), origin: a.id, origin_boot: 7, seq: 11, dst: b.id, kind: 'destination_received', payload_bytes: 2, payload_sha256: 'a'.repeat(64), segment: 1, record_at_ms: 1, observed_at: at + 10000, observer_node: b.id, gap_before: 0 }] : [], next: null,
    }))
    const w = mount(PacketLab, { props: props(s) })
    try {
      await w.find('form').trigger('submit')
      await vi.advanceTimersByTimeAsync(21000); await flushPromises()
      expect(packets.mock.calls[0]?.[0]).toContain(`after_observed=${at - 3000}`)
      await vi.advanceTimersByTimeAsync(21000); await flushPromises()
      expect(w.find('[data-test="packet-phase"]').text()).toBe('源端已受理，等待目的端回执')
      await vi.advanceTimersByTimeAsync(69500); await flushPromises()
      expect(w.find('[data-test="packet-phase"]').text()).toBe('目的端已收到')
      expect(w.find('.timeline').text()).toContain('目的端已收到')
    } finally { w.unmount() }
  })
  it('does not retry automatically after an unknown injection result', async () => {
    const s = sample(), network = useNetworkStore()
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'tailscale', firmware_change_required: false, last: null, last_error: null }
    const send = vi.spyOn(network, 'sendPacket').mockRejectedValue(new Error('outcome unknown'))
    const query = vi.spyOn(network, 'injectionRecord').mockResolvedValue({ request_id: 'inj-000000000000000000000000', origin: source(s).id, dst: other(s).id, payload_sha256: 'a'.repeat(64), payload_bytes: 2, packet_seq: null, origin_boot: null, sent_at: at, status: 'unknown', error: null, receipt_collection: { state: 'unknown' } })
    const w = mount(PacketLab, { props: props(s) })
    try {
      await w.find('form').trigger('submit'); await flushPromises()
      await vi.advanceTimersByTimeAsync(30000)
      await w.find('form').trigger('submit'); await flushPromises()
      expect(send).toHaveBeenCalledTimes(1)
      expect(w.find('[data-test="retry-warning"]').exists()).toBe(true)
      expect(w.find('[data-test="receipt-recheck"]').exists()).toBe(false)
      expect(w.find('[data-test="injection-lookup"]').text()).toContain('inj-000000000000000000000000')
      await w.find('[data-test="injection-query"]').trigger('click'); await flushPromises()
      expect(query).toHaveBeenCalledWith('inj-000000000000000000000000')
      expect(w.find('[data-test="injection-query-result"]').text()).toContain('unknown')
      expect(send).toHaveBeenCalledTimes(1)
    } finally { w.unmount() }
  })
  it('identifies Tailscale and does not equate source acceptance with destination receipt', () => {
    const s = sample(), network = useNetworkStore()
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'tailscale', firmware_change_required: false, last: null, last_error: null }
    const w = mount(PacketLab, { props: props(s) })
    try { expect(w.text()).toContain('TAILSCALE'); expect(w.text()).toContain('源端接受不代表目的端收到'); expect(w.find('[data-test="packet-phase"]').text()).toContain('待命') } finally { w.unmount() }
  })
  it('queries an old command ID without sending a packet', async () => {
    const s = sample(), network = useNetworkStore()
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'lora', firmware_change_required: true, last: null, last_error: null }
    const send = vi.spyOn(network, 'sendPacket')
    const query = vi.spyOn(network, 'gatewayCommand').mockResolvedValue({cmd_id:'1cf6ec582d2e4924',source_id:'legacy:configured',target:source(s).id,gateway_tx_status:'rejected',gateway_tx_error:'TX_FREQ'})
    const w = mount(PacketLab, { props: props(s) })
    try {
      await w.find('[data-test="command-id"]').setValue('1cf6ec582d2e4924')
      await w.find('[data-test="command-refresh"]').trigger('click'); await flushPromises()
      expect(query).toHaveBeenCalledWith('1cf6ec582d2e4924')
      expect(w.find('[data-test="command-status"]').text()).toContain('TX_FREQ')
      expect(send).not.toHaveBeenCalled()
    } finally { w.unmount() }
  })
  it('updates a late rejection after a pending submit without re-sending', async () => {
    const s = sample(), network = useNetworkStore(), a = source(s), b = other(s)
    network.injectInfo = { schema:'network.inject.v2',configured:true,ports:[],max_payload_bytes:124,transport:'lora',firmware_change_required:true,last:null,last_error:null }
    const send = vi.spyOn(network,'sendPacket').mockResolvedValue({ok:true,injection:{request_id:'inj-000000000000000000000000',origin:a.id,dst:b.id,payload_sha256:'a'.repeat(64),payload_bytes:2,packet_seq:0,origin_boot:7,sent_at:at,status:'sent',error:null},result:{accepted:true,delivery_status:'lora_sent',origin:a.id,dst:b.id,origin_boot:7,seq:0,admission_state:'',payload_sha256:'a'.repeat(64),command_id:'1cf6ec582d2e4924',gateway_tx_status:'pending'}})
    vi.spyOn(network,'packetPageAfter').mockResolvedValue({items:[],next:null})
    vi.spyOn(network,'gatewayCommand')
      .mockResolvedValueOnce({cmd_id:'1cf6ec582d2e4924',source_id:'legacy:configured',target:a.id,dst:b.id,gateway_tx_status:'pending'})
      .mockResolvedValueOnce({cmd_id:'1cf6ec582d2e4924',source_id:'legacy:configured',target:a.id,dst:b.id,gateway_tx_status:'pending'})
      .mockResolvedValueOnce({cmd_id:'1cf6ec582d2e4924',source_id:'legacy:configured',target:a.id,dst:b.id,gateway_tx_status:'pending'})
      .mockResolvedValue({cmd_id:'1cf6ec582d2e4924',source_id:'legacy:configured',target:a.id,dst:b.id,gateway_tx_status:'rejected',gateway_tx_error:'TX_FREQ'})
    const w=mount(PacketLab,{props:props(s)})
    try {
      await w.find('form').trigger('submit');await flushPromises()
      expect(w.find('[data-test="command-status"]').text()).toContain('pending')
      await vi.advanceTimersByTimeAsync(3100);await flushPromises()
      expect(w.find('[data-test="command-status"]').text()).toContain('TX_FREQ')
      expect(w.find('[data-test="packet-phase"]').text()).toContain('发送被拒绝')
      expect(w.emitted('track')?.slice(-1)[0]).toEqual([null])
      expect(send).toHaveBeenCalledTimes(1)
    } finally { w.unmount() }
  })
  it('shows the gateway TX_FREQ rejection without claiming destination receipt', async () => {
    const s = sample(), network = useNetworkStore()
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'lora', firmware_change_required: true, last: null, last_error: null }
    vi.spyOn(network, 'sendPacket').mockRejectedValue(new Error('BASELINE_HTTP_503: LoRa gateway rejected transmission: TX_FREQ'))
    const w = mount(PacketLab, { props: props(s) })
    try {
      await w.find('form').trigger('submit'); await flushPromises()
      expect(w.find('[role="alert"]').text()).toContain('网关拒绝发射频率（TX_FREQ）')
      expect(w.find('[data-test="packet-phase"]').text()).not.toBe('已到达')
      expect(w.find('[data-test="packet-send"]').attributes('disabled')).toBeDefined()
      expect(w.find('[data-test="retry-warning"]').text()).toContain('先查询回执')
    } finally { w.unmount() }
  })
  it('fails closed without a configured port and enables send once configured', async () => {
    const network = useNetworkStore()
    const w = mount(PacketLab, { props: props() })
    expect(w.find('[data-test="packet-unconfigured"]').exists()).toBe(true)
    expect(w.find('[data-test="packet-send"]').attributes('disabled')).toBeDefined()
    network.injectInfo = { schema: 'network.inject.v1', configured: true, ports: [source(sample()).id], max_payload_bytes: 124, transport: 'uart', firmware_change_required: false, last: null, last_error: null }
    await flushPromises()
    expect(w.find('[data-test="packet-send"]').attributes('disabled')).toBeUndefined()
    w.unmount()
  })

  it('sends UTF-8 as hex and shows only observed hops', async () => {
    const s = sample(), network = useNetworkStore(), a = source(s), b = other(s)
    network.injectInfo = { schema: 'network.inject.v1', configured: true, ports: [a.id], max_payload_bytes: 124, transport: 'uart', firmware_change_required: false, last: null, last_error: null }
    network.captureInfo = { packets: 0, payload_bytes: 0, oldest_ms: null, newest_ms: null, by_kind: {}, seen: 0, inserted: 0, duplicates: 0, gaps: 0, database: 'test', upload: { pending: 0, failed: 0, uploaded: 0, configured: false } }
    const send = vi.spyOn(network, 'sendPacket').mockResolvedValue({
      ok: true,
      injection: { request_id: 'inj-000000000000000000000000', origin: a.id, dst: b.id, payload_sha256: 'a'.repeat(64), payload_bytes: 2, packet_seq: 11, origin_boot: 7, sent_at: at, status: 'sent', error: null },
      result: { accepted: true, delivery_status: 'destination_unconfirmed', origin: a.id, origin_boot: 7, seq: 11, dst: b.id, admission_state: 'locally_queued', payload_sha256: 'a'.repeat(64) },
    })
    vi.spyOn(network, 'packetPageAfter').mockResolvedValue({
      items: [
        { packet_id: '1'.repeat(64), origin: a.id, origin_boot: 7, seq: 11, dst: b.id, kind: 'source_submitted', payload_bytes: 2, payload_sha256: 'a'.repeat(64), segment: 1, record_at_ms: 1, observed_at: at + 1, observer_node: a.id, gap_before: 0 },
        { packet_id: '2'.repeat(64), origin: a.id, origin_boot: 7, seq: 11, dst: b.id, kind: 'destination_received', payload_bytes: 2, payload_sha256: 'a'.repeat(64), segment: 1, record_at_ms: 2, observed_at: at + 2, observer_node: b.id, gap_before: 0 },
      ],
      next: null,
    })
    const w = mount(PacketLab, { props: props(s) })
    await w.find('.payload input').setValue('hi')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(send).toHaveBeenCalledWith(a.id, b.id, '6869', 'inj-000000000000000000000000')
    expect(w.find('.timeline').text()).toContain('目的端已收到')
    expect(w.find('.path').text()).toContain(b.label)
    expect(w.find('[data-test="packet-result"]').text()).not.toContain(a.id)
    expect(w.find('[data-test="packet-result"]').text()).not.toContain(b.id)
    const tracks = (w.emitted('track') ?? []) as unknown[][]
    expect(tracks[tracks.length - 1]?.[0]).toMatchObject({ origin: a.id, dst: b.id, status: 'arrived' })
    w.unmount()
  })
  it('does not attribute a destination event to a LoRa command without a source seq', async () => {
    const s = sample(), network = useNetworkStore(), a = source(s), b = other(s)
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'lora', lora_base: 'http://127.0.0.1:8780', firmware_change_required: true, last: null, last_error: null }
    vi.spyOn(network, 'sendPacket').mockResolvedValue({
      ok: true,
      injection: { request_id: 'inj-000000000000000000000000', origin: a.id, dst: b.id, payload_sha256: 'a'.repeat(64), payload_bytes: 2, packet_seq: 0, origin_boot: 7, sent_at: at, status: 'sent', error: null },
      result: { accepted: true, delivery_status: 'lora_sent', origin: a.id, origin_boot: 7, seq: 0, dst: b.id, admission_state: 'lora_downlink', payload_sha256: 'a'.repeat(64) },
    })
    vi.spyOn(network, 'packetPageAfter').mockResolvedValue({
      items: [{ packet_id: '3'.repeat(64), origin: a.id, origin_boot: 7, seq: 11, dst: b.id, kind: 'destination_received', payload_bytes: 2, payload_sha256: 'a'.repeat(64), segment: 1, record_at_ms: 3, observed_at: at + 3, observer_node: b.id, gap_before: 0 }],
      next: null,
    })
    const w = mount(PacketLab, { props: props(s) })
    expect(w.text()).toContain('LoRa DOWNLINK')
    expect(w.text()).toContain('经网关下发给源节点')
    await w.find('.payload input').setValue('hi')
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.find('.timeline').text()).not.toContain('目的端已收到')
    expect(w.find('[data-test="packet-phase"]').text()).not.toBe('已到达')
    w.unmount()
  })
})

describe('transmission overlay', () => {
  it('marks evidence without inventing a route between observers', () => {
    const s = sample(), edge = s.links.find(e => e.kind === 'wifi')!
    const peer = s.nodes.find(n => n.id === edge.from)!; peer.directReport = true; peer.reportedAt = at
    const w = mount(NetworkTopology, { props: { snapshot: s, now: at, interrupted: false, selected: '', selectedLink: '', layout: 'clear', linkFilter: 'all', namespace: 'TEST', demo: false, transmission: { origin: edge.from, dst: edge.to, path: [edge.from, edge.to], status: 'arrived' } } })
    expect(w.find('.transmission-route').exists()).toBe(false)
    expect(w.findAll('.edge.transmitting')).toHaveLength(0)
    expect(w.findAll('.evidence-ring')).toHaveLength(2)
    expect(w.find('[data-test="transmission-status"]').text()).toContain('并非实际路由')
    w.unmount()
  })
})

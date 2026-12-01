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
  it('fails closed without a configured port and needs explicit confirmation', async () => {
    const network = useNetworkStore()
    const w = mount(PacketLab, { props: props() })
    expect(w.find('[data-test="packet-unconfigured"]').exists()).toBe(true)
    expect(w.find('[data-test="packet-send"]').attributes('disabled')).toBeDefined()
    network.injectInfo = { schema: 'network.inject.v1', configured: true, ports: [source(sample()).id], max_payload_bytes: 124, transport: 'uart', firmware_change_required: false, last: null, last_error: null }
    await flushPromises()
    expect(w.find('[data-test="packet-send"]').attributes('disabled')).toBeDefined()
    await w.find('.confirm input').setValue(true)
    expect(w.find('[data-test="packet-send"]').attributes('disabled')).toBeUndefined()
    w.unmount()
  })

  it('sends UTF-8 as hex and shows only observed hops', async () => {
    const s = sample(), network = useNetworkStore(), a = source(s), b = other(s)
    network.injectInfo = { schema: 'network.inject.v1', configured: true, ports: [a.id], max_payload_bytes: 124, transport: 'uart', firmware_change_required: false, last: null, last_error: null }
    network.captureInfo = { packets: 0, payload_bytes: 0, oldest_ms: null, newest_ms: null, by_kind: {}, seen: 0, inserted: 0, duplicates: 0, gaps: 0, database: 'test', upload: { pending: 0, failed: 0, uploaded: 0, configured: false } }
    const send = vi.spyOn(network, 'sendPacket').mockResolvedValue({
      ok: true,
      injection: { request_id: 'inj-test', origin: a.id, dst: b.id, payload_sha256: 'a'.repeat(64), payload_bytes: 2, packet_seq: 11, origin_boot: 7, sent_at: at, status: 'sent', error: null },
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
    await w.find('.confirm input').setValue(true)
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(send).toHaveBeenCalledWith(a.id, b.id, '6869', 'inj-000000000000000000000000')
    expect(w.find('.timeline').text()).toContain('目的端已收到')
    expect(w.find('.path').text()).toContain(b.label)
    const tracks = (w.emitted('track') ?? []) as unknown[][]
    expect(tracks[tracks.length - 1]?.[0]).toMatchObject({ origin: a.id, dst: b.id, status: 'arrived' })
    w.unmount()
  })
  it('shows LoRa guidance and tracks gateway-accepted commands without a source seq', async () => {
    const s = sample(), network = useNetworkStore(), a = source(s), b = other(s)
    network.injectInfo = { schema: 'network.inject.v2', configured: true, ports: [], max_payload_bytes: 124, transport: 'lora', lora_base: 'http://127.0.0.1:8780', firmware_change_required: true, last: null, last_error: null }
    vi.spyOn(network, 'sendPacket').mockResolvedValue({
      ok: true,
      injection: { request_id: 'inj-lora', origin: a.id, dst: b.id, payload_sha256: 'a'.repeat(64), payload_bytes: 2, packet_seq: 0, origin_boot: 7, sent_at: at, status: 'sent', error: null },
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
    await w.find('.confirm input').setValue(true)
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(w.find('.timeline').text()).toContain('目的端已收到')
    w.unmount()
  })
})

describe('transmission overlay', () => {
  it('draws a token and highlights only observed path edges', () => {
    const s = sample(), edge = s.links.find(e => e.kind === 'wifi')!
    const w = mount(NetworkTopology, { props: { snapshot: s, now: at, interrupted: false, selected: '', selectedLink: '', layout: 'clear', linkFilter: 'all', namespace: 'TEST', demo: false, transmission: { origin: edge.from, dst: edge.to, path: [edge.from, edge.to], status: 'arrived' } } })
    expect(w.find('.transmission-route').exists()).toBe(true)
    expect(w.findAll('.edge.transmitting').length).toBeGreaterThan(0)
    w.unmount()
  })
})

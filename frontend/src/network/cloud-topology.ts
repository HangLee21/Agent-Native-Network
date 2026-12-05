import { gatewaySnapshot } from './gateway'
import type { NetworkLink, NetworkSnapshot } from './types'
import type { GraphEdge, TopologyFrame } from './topology'

type Row = Record<string, unknown>
const object = (v: unknown): v is Row => !!v && typeof v === 'object' && !Array.isArray(v)
const whole = (v: unknown): v is number => Number.isSafeInteger(v) && Number(v) >= 0
export const validCloudSite = (v: string) => { if (!v.length || v.length > 128 || /[\x00-\x1f\x7f]/.test(v)) return false; try { encodeURIComponent(v); return true } catch { return false } }
const validPublisher = (v: string) => /^[A-Za-z0-9_-]{1,128}$/.test(v)
export interface CloudCursor { site: string; publisher: string; epoch: number; seq: number; residence: number; at: number }
export interface CloudView { snapshot: NetworkSnapshot; cursor: CloudCursor; sessionState: 'pending' | 'ready' | 'unknown'; freshness: 'recent' | 'stale_or_clock_unknown'; capturedAt: number; serverReceivedAt: number; serverNow: number; capturedGatewayObserved: boolean | null }

/** Server age already includes server residence; never add it a second time. */
export function parseCloudTopology(raw: unknown, site: string, receivedAt: number, previous?: CloudCursor): CloudView {
  if (!validCloudSite(site) || !object(raw) || raw.schema !== 'network.topology.view.v1' || raw.site_id !== site ||
      typeof raw.publisher_id !== 'string' || !validPublisher(raw.publisher_id) || !whole(raw.publisher_epoch) || !whole(raw.snapshot_seq) ||
      !whole(raw.captured_at_ms) || !whole(raw.server_received_at_ms) || !whole(raw.server_now_ms) || !whole(raw.server_residence_ms) ||
      !['recent', 'stale_or_clock_unknown'].includes(String(raw.freshness)) || typeof raw.source_clock_verified !== 'boolean' || typeof raw.transport_delay_known !== 'boolean' || (raw.publisher_session_pending !== undefined && typeof raw.publisher_session_pending !== 'boolean') || !object(raw.topology)) throw new Error('CLOUD_SCHEMA_INVALID')
  const sessionState = raw.publisher_session_pending === true ? 'pending' : raw.publisher_session_pending === false ? 'ready' : 'unknown'
  const epoch = raw.publisher_epoch, seq = raw.snapshot_seq, publisher = raw.publisher_id
  const same = previous && previous.site === site && previous.publisher === publisher && previous.epoch === epoch && previous.seq === seq
  if (previous && previous.site === site && (epoch < previous.epoch || (epoch === previous.epoch && (publisher !== previous.publisher || seq < previous.seq)))) throw new Error('CLOUD_SEQUENCE_REGRESSION')
  const residence = Math.max(raw.server_residence_ms, same ? previous.residence + Math.max(0, receivedAt - previous.at) : 0)
  const extra = residence - raw.server_residence_ms
  const topology = JSON.parse(JSON.stringify(raw.topology)) as Row
  const receiver = topology.receiver
  if (!object(receiver) || !Array.isArray(topology.reports)) throw new Error('CLOUD_TOPOLOGY_INVALID')
  const advance = (item: Row, fields: string[]) => { for (const field of fields) {
    const value = item[field]
    if (value === undefined || value === null) continue
    if (!whole(value) || value > Number.MAX_SAFE_INTEGER - extra) throw new Error('CLOUD_AGE_INVALID')
    item[field] = value + extra
  } }
  advance(receiver, ['last_rx_age_ms', 'gateway_last_seen_age_ms', 'gateway_last_pull_age_ms', 'gateway_status_age_ms'])
  for (const item of topology.reports) { if (!object(item)) throw new Error('CLOUD_TOPOLOGY_INVALID'); advance(item, ['pc_receive_age_ms', 'status_age_ms', 'gps_age_ms']) }
  const inconsistentClock = raw.server_now_ms < raw.server_received_at_ms || raw.captured_at_ms > raw.server_received_at_ms + 5000 || raw.server_received_at_ms - raw.captured_at_ms > 60000
  const freshness = sessionState === 'ready' && raw.freshness === 'recent' && raw.source_clock_verified && raw.transport_delay_known && residence < 35000 && raw.server_now_ms - raw.captured_at_ms + extra < 35000 && !inconsistentClock ? 'recent' : 'stale_or_clock_unknown'
  if (freshness !== 'recent') { receiver.gateway_observed = false; receiver.state = 'unavailable' }
  const snapshot = gatewaySnapshot(topology, receivedAt, `cloud:${site}:${publisher}:${epoch}`)
  return { snapshot, cursor: { site, publisher, epoch, seq, residence, at: receivedAt }, sessionState, freshness, capturedAt: raw.captured_at_ms, serverReceivedAt: raw.server_received_at_ms, serverNow: raw.server_now_ms, capturedGatewayObserved: object(raw.captured_receiver) && typeof raw.captured_receiver.gateway_observed === 'boolean' ? raw.captured_receiver.gateway_observed : null }
}

export class CloudHttpError extends Error { constructor(readonly status: number) { super(`CLOUD_HTTP_${status}`) } }
export async function fetchCloudTopology(site: string, signal?: AbortSignal): Promise<unknown> {
  if (!validCloudSite(site)) throw new Error('CLOUD_SITE_INVALID')
  const response = await fetch(`/api/v1/network/topology/latest?site_id=${encodeURIComponent(site)}`, { method: 'GET', credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal })
  if (!response.ok) throw new CloudHttpError(response.status)
  if (!(response.headers.get('content-type') ?? '').toLowerCase().includes('application/json')) throw new Error('CLOUD_RESPONSE_INVALID')
  return response.json() as Promise<unknown>
}

/** Read the deployment's default site; no site ID or credential is guessed. */
export async function fetchDefaultCloudSite(signal?: AbortSignal): Promise<string | null> {
  const response = await fetch('/api/v1/network/topology/default-site', { method: 'GET', credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal })
  if (!response.ok) throw new CloudHttpError(response.status)
  if (!(response.headers.get('content-type') ?? '').toLowerCase().includes('application/json')) throw new Error('CLOUD_RESPONSE_INVALID')
  const value: unknown = await response.json()
  if (!object(value) || value.schema !== 'network.topology.default-site.v1' || typeof value.configured !== 'boolean') throw new Error('CLOUD_CONFIG_INVALID')
  if (value.configured === false && value.site_id === null && value.reason === 'not_configured') return null
  if (value.configured === true && typeof value.site_id === 'string' && validCloudSite(value.site_id)) return value.site_id
  throw new Error('CLOUD_CONFIG_INVALID')
}

/** Preserve reported relationships as historical samples, including unknown ages. */
export function lastReportedFrame(snapshot: NetworkSnapshot): TopologyFrame {
  const ids = new Set(snapshot.nodes.map(n => n.id))
  const states: TopologyFrame['states'] = Object.create(null) as TopologyFrame['states']
  const groups = new Map<string, NetworkLink[]>()
  for (const link of snapshot.links) {
    const show = ids.has(link.from) && ids.has(link.to) && link.state !== 'lost'
    states[link.id] = show ? 'impaired' : 'hidden'
    if (!show) continue
    const [a, b] = [link.from, link.to].sort()
    const key = JSON.stringify([link.kind, a, b])
    const group = groups.get(key) ?? []; group.push(link); groups.set(key, group)
  }
  const edges: GraphEdge[] = [...groups.entries()].map(([id, directions]) => {
    const primary = directions[0]!, [from, to] = [primary.from, primary.to].sort() as [string, string]
    // No current-direction arrows are inferred from historical observations.
    return { id, from, to, kind: primary.kind, state: 'impaired', primary, directions, forward: false, reverse: false }
  })
  return { edges, states }
}

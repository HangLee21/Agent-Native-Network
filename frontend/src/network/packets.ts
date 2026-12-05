/** Wire shapes for observed business packets and explicit UART/LoRa injection. */
export interface PacketSummary {
  packet_id: string; origin: string; origin_boot: number; seq: number; dst: string
  kind: 'source_admitted' | 'source_submitted' | 'destination_received' | 'relay_received' | 'relay_submitted'
  payload_bytes: number; payload_sha256: string; segment: number | null; record_at_ms: number | null
  observed_at: number; observer_node: string; gap_before: number
}
export interface PacketDetail extends PacketSummary { payload_hex: string; native_cursor: number; source: string }
export interface PacketPage { items: PacketSummary[]; next: { observed_at: number; packet_id: string } | null }
export interface InjectStatus {
  schema: string; configured: boolean; ports: string[]; max_payload_bytes: number
  transport: 'uart' | 'lora' | 'tailscale'; lora_base?: string | null; firmware_change_required: boolean
  last: unknown; last_error: string | null
}
export interface CaptureStatus {
  packets: number; payload_bytes: number; oldest_ms: number | null; newest_ms: number | null
  by_kind: Record<string, number>; seen: number; inserted: number; duplicates: number; gaps: number
  database: string; upload: { pending: number; failed: number; uploaded: number; configured: boolean; reason?: string }
}
export interface Injection {
  request_id: string; origin: string; dst: string; payload_sha256: string; payload_bytes: number
  packet_seq: number | null; origin_boot: number | null; sent_at: number; status: string; error: string | null
  receipt_collection?: unknown
}
export interface InjectionResult {
  ok: boolean; injection: Injection; result: {
    accepted: boolean; delivery_status: string; origin: string; origin_boot: number; seq: number; dst: string
    admission_state: string; payload_sha256: string; firmware?: unknown; firmware_api?: unknown
    command_id?: string; gateway_tx_status?: 'pending' | 'accepted' | 'rejected' | 'unknown'; gateway_tx_error?: string | null
  }
}
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const text = (v: unknown): v is string => typeof v === 'string'
const whole = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const KINDS = ['source_admitted', 'source_submitted', 'destination_received', 'relay_received', 'relay_submitted']

export function packetPage(raw: unknown): PacketPage {
  if (!object(raw) || !Array.isArray(raw.items)) throw new Error('PACKETS_INVALID')
  const items = raw.items.map(item => {
    if (!object(item) || !text(item.packet_id) || !/^[a-f0-9]{64}$/.test(item.packet_id) || !text(item.origin) ||
      !text(item.dst) || !whole(item.origin_boot) || !whole(item.seq) || !KINDS.includes(String(item.kind)) ||
      !whole(item.payload_bytes) || !text(item.payload_sha256) || !text(item.observer_node) || !whole(item.observed_at)) throw new Error('PACKETS_INVALID')
    return item as unknown as PacketSummary
  })
  const next = object(raw.next) && whole(raw.next.observed_at) && text(raw.next.packet_id)
    ? { observed_at: raw.next.observed_at, packet_id: raw.next.packet_id } : null
  return { items, next }
}

export function injectStatus(raw: unknown): InjectStatus {
  if (!object(raw) || typeof raw.configured !== 'boolean' || !Array.isArray(raw.ports) ||
    !raw.ports.every(port => text(port)) || !whole(raw.max_payload_bytes)) throw new Error('INJECT_STATUS_INVALID')
  return raw as unknown as InjectStatus
}

export function captureStatus(raw: unknown): CaptureStatus {
  if (!object(raw) || !whole(raw.packets) || !whole(raw.seen) || !object(raw.upload) || !whole(raw.upload.pending)) throw new Error('CAPTURE_STATUS_INVALID')
  return raw as unknown as CaptureStatus
}

export function injection(raw: unknown): Injection | null {
  if (!object(raw) || !text(raw.request_id)) return null
  return raw as unknown as Injection
}

export function injectionResult(raw: unknown): InjectionResult {
  if (!object(raw) || raw.ok !== true || !object(raw.injection) || !object(raw.result) ||
    !text(raw.result.origin) || !text(raw.result.dst) || !whole(raw.result.seq)) throw new Error('INJECT_RESULT_INVALID')
  return raw as unknown as InjectionResult
}

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { t } from '@/i18n'
import MultiFlowPanel from './MultiFlowPanel.vue'
import { useNetworkStore } from '@/stores/network'
import type { Injection, PacketSummary } from '@/network/packets'
import type { NetworkSnapshot } from '@/network/types'
import type { Transmission } from '@/network/transmission'

const props = defineProps<{ snapshot: NetworkSnapshot; now: number; selected: string; disabled: boolean }>()
const emit = defineEmits<{ track: [value: Transmission | null] }>()
const network = useNetworkStore()
const source = ref(''), destination = ref(''), mode = ref<'text' | 'hex'>('text')
const text = ref('hello mesh'), hex = ref(''), confirmed = ref(false), busy = ref(false), error = ref('')
const injection = ref<Injection | null>(null), events = ref<PacketSummary[]>([])
const open = ref(false), activeTab = ref<'packet'|'multi'>('packet'), multiLocked = ref(false)
let packetTrack: Transmission | null = null, multiTrack: Transmission | null = null
function publishPacketTrack(value: Transmission | null) { packetTrack=value; if(activeTab.value==='packet') emit('track', value) }
function publishMultiTrack(value: Transmission | null) { multiTrack=value; if(activeTab.value==='multi') emit('track', value) }
function setMultiLock(value:boolean) { multiLocked.value=value; if(value && activeTab.value==='packet' && !busy.value) activeTab.value='multi' }
function selectTab(tab:'packet'|'multi') { activeTab.value=tab; emit('track',tab==='packet'?packetTrack:multiTrack) }

const blockedRetry = ref(false)
const path = ref<string[]>([]), phase = ref<'idle' | 'sending' | 'accepted' | 'observed' | 'arrived' | 'timeout' | 'unknown' | 'submit_unknown' | 'rejected'>('idle')
const commandId = ref(''), commandStatus = ref(''), commandError = ref(''), commandTarget = ref('')
const requestIdForLookup = ref(''), lookupResult = ref('')
function receiptReason(reason: unknown): string {
  const code = typeof reason === 'string' ? reason : 'unknown'
  const labels: Record<string, string> = {
    destination_unavailable: t('未能读取目的端收件记录，消息是否到达未知'),
    destination_cache_unavailable: t('目的端收件记录缓存不可用，消息是否到达未知'),
    destination_cache_stale: t('目的端收件记录缓存未及时更新，消息是否到达未知'),
    cache_scan_incomplete: t('目的端收件记录尚未查全，消息是否到达未知'),
    destination_identity_unverified: t('无法核实目的端身份，消息是否到达未知'),
    cursor_unavailable: t('目的端记录游标不可用'),
    read_retry_exhausted: t('目的端记录读取重试耗尽'), record_gap: t('目的端记录存在缺口'),
    destination_read_failed: t('目的端记录读取失败'), deadline_or_stop: t('采集超时或已停止'),
    queue_full: t('收件采集队列已满'), destination_identity_mismatch: t('目的端身份不匹配'),
  }
  return labels[code] ? `${labels[code]} (${code})` : code
}
let poll: ReturnType<typeof setTimeout> | undefined
let gatewayPoll: ReturnType<typeof setTimeout> | undefined
let generation = 0
type Trace = { requestId: string; origin: string; dst: string; boot: number; seq: number; sha: string; transport: string | undefined; payload: string; since: number }
let trace: Trace | null = null
const candidates = computed(() => props.snapshot.nodes.filter(n => n.role !== 'gateway'))
const maxBytes = computed(() => network.injectInfo?.max_payload_bytes ?? 124)
const bytes = computed<Uint8Array>(() => {
  if (mode.value === 'hex') {
    const value = hex.value.replace(/\s+/g, '')
    if (!value || value.length % 2 || !/^[0-9a-fA-F]+$/.test(value)) return new Uint8Array()
    return Uint8Array.from(value.match(/../g)!.map(pair => parseInt(pair, 16)))
  }
  return new TextEncoder().encode(text.value)
})
const payloadHex = computed(() => [...bytes.value].map(value => value.toString(16).padStart(2, '0')).join(''))
const ready = computed(() => !!source.value && !!destination.value && source.value !== destination.value &&
  bytes.value.length > 0 && bytes.value.length <= maxBytes.value && !!network.injectInfo?.configured &&
  !blockedRetry.value && !(injection.value && ['pending', 'unknown'].includes(commandStatus.value)))
const labelOf = (id: string) => { const label = props.snapshot.nodes.find(n => n.id === id)?.label; return label && !/^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$/i.test(label) ? label : t('未识别节点') }
const redactAddresses = (value: string) => value.replace(/(?:[0-9a-f]{2}:){5}[0-9a-f]{2}/gi, t('未识别节点'))
const timeline = computed(() => events.value.map(event => ({
  kind: event.kind, at: event.observed_at, observer: event.observer_node,
  label: ({ source_admitted: t('源端已入队'), source_submitted: t('源端已提交'), relay_received: t('中继已收到'), relay_submitted: t('中继已转发'), destination_received: t('目的端已收到') } as Record<string, string>)[event.kind] ?? event.kind,
})))

watch(() => props.selected, value => { if (value && candidates.value.some(n => n.id === value)) source.value = value }, { immediate: true })
watch(() => props.snapshot.nodes, () => {
  if (!candidates.value.some(n => n.id === source.value)) source.value = candidates.value[0]?.id ?? ''
  if (!candidates.value.some(n => n.id === destination.value) || destination.value === source.value) destination.value = candidates.value.find(n => n.id !== source.value)?.id ?? ''
}, { immediate: true })
onBeforeUnmount(() => { generation++; clearTimeout(poll); clearTimeout(gatewayPoll) })

function reset() {
  generation++; trace = null
  clearTimeout(poll); clearTimeout(gatewayPoll); injection.value = null; events.value = []; path.value = []; phase.value = 'idle'; error.value = ''; commandId.value = ''; commandStatus.value = ''; commandError.value = ''; commandTarget.value = ''; requestIdForLookup.value = ''; lookupResult.value = ''; blockedRetry.value = false
  publishPacketTrack(null)
}
async function send() {
  if (!ready.value || busy.value) return
  const run = ++generation
  const origin = source.value, dst = destination.value, payload = payloadHex.value, transport = network.injectInfo?.transport
  clearTimeout(poll); clearTimeout(gatewayPoll); injection.value = null; commandId.value = ''; commandStatus.value = ''; commandError.value = ''; commandTarget.value = ''
  busy.value = true; error.value = ''; events.value = []; path.value = [origin]; phase.value = 'sending'
  publishPacketTrack({ origin, dst, path: path.value, status: 'sending' })
  const requestId = 'inj-' + crypto.randomUUID().replace(/-/g, '').slice(0, 24)
  requestIdForLookup.value = requestId; lookupResult.value = ''
  const since = Date.now() - 3000
  const traceWindowMs = transport === 'tailscale' ? 105000 : 20000
  try {
    const value = await network.sendPacket(origin, dst, payload, requestId)
    if (run !== generation) return
    if (value.injection.request_id !== requestId || value.result.origin !== origin || value.result.dst !== dst || value.injection.origin !== origin || value.injection.dst !== dst) throw new Error('INJECTION_IDENTITY_MISMATCH')
    injection.value = value.injection
    trace = { requestId, origin, dst, boot: value.result.origin_boot, seq: value.result.seq, sha: value.result.payload_sha256, transport, payload, since }
    if (!value.result.accepted) { phase.value = 'rejected'; busy.value = false; blockedRetry.value = true; error.value = value.injection.error || value.result.admission_state || value.result.delivery_status; publishPacketTrack(null); return }
    if (transport !== 'lora') { phase.value = 'accepted'; publishPacketTrack({ origin, dst, path: path.value, status: 'accepted' }) }
    if (value.result.command_id && /^[a-f0-9]{16}$/.test(value.result.command_id)) {
      commandId.value = value.result.command_id
      commandStatus.value = value.result.gateway_tx_status ?? 'unknown'
      commandError.value = value.result.gateway_tx_error ?? ''
      if (commandStatus.value === 'rejected') {
        phase.value = 'rejected'; busy.value = false; blockedRetry.value = true
        error.value = commandError.value === 'TX_FREQ' ? t('网关拒绝发射频率（TX_FREQ），消息未下发给源节点。') : t('网关拒绝发射')
        publishPacketTrack(null)
      }
      void pollGateway(value.result.command_id, origin, dst)
    }
    void network.loadPacketLab().catch(() => { /* optional status refresh */ })
    void pollEvents(trace, since, traceWindowMs, run)
  } catch (e) {
    if (run !== generation) return
    const message = e instanceof Error ? e.message : 'INJECT_FAILED'
    error.value = message.includes('TX_FREQ') ? t('网关拒绝发射频率（TX_FREQ），消息未下发给源节点。') : message
    phase.value = message.includes('TX_FREQ') || message.includes('remote rejected:') ? 'rejected' : 'submit_unknown'; busy.value = false; blockedRetry.value = true
    publishPacketTrack(null)
  }
}
async function lookupInjection() {
  if (!requestIdForLookup.value) return
  const id = requestIdForLookup.value
  try {
    const value = await network.injectionRecord(id)
    if (id !== requestIdForLookup.value) return
    const collection = value?.receipt_collection
    const reason = collection && typeof collection === 'object' && 'reason' in collection && collection.reason ? receiptReason(collection.reason) : ''
    lookupResult.value = value ? (reason ? reason + ' · ' : '') + JSON.stringify({ status: value.status, error: value.error, receipt_collection: collection ?? null }) : t('请求记录不可用')
  } catch (e) { if (id === requestIdForLookup.value) lookupResult.value = t('请求记录不可用') + ': ' + (e instanceof Error ? e.message : String(e)) }
}
async function recheckReceipt() {
  const current = trace
  if (!current || current.transport !== 'tailscale' || !['unknown', 'timeout'].includes(phase.value) || busy.value || props.disabled) return
  const run = ++generation
  clearTimeout(poll)
  busy.value = true
  error.value = ''
  try {
    const result = await network.recheckInjection(current.requestId, current.payload)
    if (run !== generation) return
    if (result.ok !== true) throw new Error('RECHECK_NOT_ACCEPTED')
    phase.value = 'accepted'
    void pollEvents(current, current.since, 105000, run)
  } catch (e) {
    if (run !== generation) return
    phase.value = 'unknown'; busy.value = false; blockedRetry.value = true
    error.value = e instanceof Error ? e.message : String(e)
    publishPacketTrack(null)
  }
}
async function refreshCommand(expectedOrigin = '', expectedDst = '') {
  const id = commandId.value.trim().toLowerCase()
  if (!/^[a-f0-9]{16}$/.test(id)) { commandStatus.value = 'unknown'; commandError.value = ''; return }
  try {
    const value = await network.gatewayCommand(id)
    if (commandId.value.trim().toLowerCase() !== id) return
    const selectedSource = network.engineeringStatus?.sources?.selected_source_id
    if (value.cmd_id !== id || (selectedSource && value.source_id !== selectedSource) || (expectedOrigin && value.target !== expectedOrigin) || (expectedDst && value.dst !== expectedDst)) {
      commandStatus.value = 'unknown'; commandError.value = ''; return
    }
    commandTarget.value = typeof value.target === 'string' ? value.target : ''
    commandStatus.value = ['pending', 'accepted', 'rejected'].includes(String(value.gateway_tx_status)) ? String(value.gateway_tx_status) : 'unknown'
    commandError.value = typeof value.gateway_tx_error === 'string' && /^[A-Z_]{1,40}$/.test(value.gateway_tx_error) ? value.gateway_tx_error : ''
    if (commandStatus.value === 'rejected' && expectedOrigin) {
      phase.value = 'rejected'; busy.value = false; blockedRetry.value = true; clearTimeout(poll)
      error.value = commandError.value === 'TX_FREQ' ? t('网关拒绝发射频率（TX_FREQ），消息未下发给源节点。') : t('网关拒绝发射') + (commandError.value ? ': ' + commandError.value : '')
      publishPacketTrack(null)
    }
  } catch { if (commandId.value.trim().toLowerCase() === id) { commandStatus.value = 'unknown'; commandError.value = '' } }
}
async function pollGateway(id: string, origin: string, dst: string) {
  const deadline = Date.now() + 30000
  const step = async () => {
    if (commandId.value !== id) return
    await refreshCommand(origin, dst)
    if (commandId.value !== id || commandStatus.value === 'rejected' || commandStatus.value === 'accepted') return
    if (Date.now() < deadline) gatewayPoll = setTimeout(step, 1000)
  }
  await step()
}
async function pollEvents(current: Trace, since: number, traceWindowMs: number, run: number) {
  clearTimeout(poll)
  const deadline = Date.now() + traceWindowMs
  const isStopped = () => run !== generation || phase.value === 'rejected'
  let nextStatus = 0
  const step = async () => {
    if (isStopped()) return
    try {
      const page = await network.packetPageAfter(`?origin=${encodeURIComponent(current.origin)}&after_observed=${since}`)
      if (isStopped()) return
      // A zero sequence means the downlink acknowledgement did not identify the
      // routed packet. Matching only origin/payload could misattribute another send.
      const rows = page.items.filter(row => current.boot > 0 && current.seq > 0 && row.origin === current.origin && row.dst === current.dst && !!current.sha && row.payload_sha256 === current.sha && row.origin_boot === current.boot && row.seq === current.seq)
      if (rows.length) {
        events.value = rows
        const next = [rows[0]!.observer_node]
        for (const row of rows) if (row.observer_node !== next[next.length - 1]) next.push(row.observer_node)
        path.value = next
        phase.value = phase.value === 'arrived' || rows.some(row => row.kind === 'destination_received' && row.observer_node === current.dst) ? 'arrived'
          : rows.some(row => row.kind === 'source_submitted' && row.observer_node === current.origin) ? 'observed' : phase.value
        const relays = [...new Set(rows.filter(row => ['relay_received', 'relay_submitted'].includes(row.kind) && row.observer_node !== current.origin && row.observer_node !== current.dst).map(row => row.observer_node))]
        publishPacketTrack({ origin: current.origin, dst: current.dst, path: [], status: phase.value, relays })
        if (phase.value === 'arrived') busy.value = false
      }
    } catch (e) { error.value = e instanceof Error ? e.message : 'PACKETS_UNAVAILABLE' }
    if (isStopped()) return
    if (phase.value !== 'arrived' && current.transport === 'tailscale' && Date.now() >= nextStatus) {
      nextStatus = Date.now() + 3000
      try {
        const record = await network.injectionRecord(current.requestId)
        if (isStopped()) return
        const collection = record?.request_id === current.requestId && record.origin === current.origin && record.dst === current.dst && record.origin_boot === current.boot && record.packet_seq === current.seq && record.payload_sha256 === current.sha ? record.receipt_collection : null
        if (collection && typeof collection === 'object' && !Array.isArray(collection) && 'state' in collection && collection.state === 'unknown') {
          phase.value = 'unknown'; busy.value = false; blockedRetry.value = true
          error.value = receiptReason('reason' in collection ? collection.reason : null)
          publishPacketTrack(null); return
        }
      } catch { /* packet query continues; an unavailable status is not proof of failure */ }
    }
    if (isStopped()) return
    if (Date.now() >= deadline) { if (phase.value !== 'arrived') { phase.value = 'timeout'; busy.value = false; blockedRetry.value = true; publishPacketTrack(null) } return }
    poll = setTimeout(step, 600)
  }
  await step()
}
</script>

<template>
  <button class="lab-fab" type="button" :aria-expanded="open" data-test="packet-fab" @click="open = !open">
  <span class="lab-fab-icon">⇅</span>{{ t('发包') }}
</button>
<section v-show="open" class="packet-lab packet-lab-dialog" data-test="packet-lab">
  <button class="lab-close" type="button" :aria-label="t('关闭')" data-test="packet-close" @click="open = false">×</button>
  <div class="lab-tabs" role="tablist" :aria-label="t('业务包实验')"><button type="button" role="tab" :disabled="multiLocked" :aria-selected="activeTab === 'packet'" data-test="tab-packet" @click="selectTab('packet')">{{ t('普通发包') }}</button><button type="button" role="tab" :disabled="busy" :aria-selected="activeTab === 'multi'" data-test="tab-multi" @click="selectTab('multi')">{{ t('双流测试') }}</button></div>
  <div v-show="activeTab === 'packet'" role="tabpanel">
    <header>
      <div><span class="kicker">PACKET LAB · {{ network.injectInfo?.transport === 'lora' ? 'LoRa DOWNLINK' : network.injectInfo?.transport === 'tailscale' ? 'TAILSCALE' : 'UART' }}</span><h2>{{ t('业务包实验') }}</h2></div>
      <span class="phase" :class="phase" data-test="packet-phase">{{ phase === 'idle' ? t('待命') : phase === 'sending' ? t('提交中，等待源端确认') : phase === 'accepted' ? t('源端已受理，等待目的端回执') : phase === 'observed' ? t('源端已提交，等待目的端回执') : phase === 'arrived' ? t('目的端已收到') : phase === 'rejected' ? t('发送被拒绝') : phase === 'submit_unknown' ? t('提交结果未知') : phase === 'unknown' ? t('收件采集未知') : t('等待回执超时') }}</span>
    </header>
    <p class="note">{{ network.injectInfo?.transport === 'lora' ? t('经网关下发给源节点') : network.injectInfo?.transport === 'tailscale' ? t('经 Tailscale 下发给源节点；源端接受不代表目的端收到') : t('经串口下发给源节点') }}</p>

    <p v-if="!network.injectInfo?.configured" class="unconfigured" data-test="packet-unconfigured">{{ t('未配置发送通道') }}</p>
    <form class="packet-form" @submit.prevent="send">
      <label><span>{{ t('源节点') }}</span><select v-model="source" :disabled="busy || disabled"><option v-for="node in candidates" :key="node.id" :value="node.id">{{ labelOf(node.id) }}</option></select></label>
      <label><span>{{ t('目的节点') }}</span><select v-model="destination" :disabled="busy || disabled"><option v-for="node in candidates.filter(n => n.id !== source)" :key="node.id" :value="node.id">{{ labelOf(node.id) }}</option></select></label>
      <div class="mode"><button type="button" :aria-pressed="mode === 'text'" :class="{ active: mode === 'text' }" @click="mode = 'text'">{{ t('文本') }}</button><button type="button" :aria-pressed="mode === 'hex'" :class="{ active: mode === 'hex' }" @click="mode = 'hex'">HEX</button></div>
      <label class="payload"><span>{{ mode === 'text' ? t('内容（UTF-8）') : t('内容（十六进制）') }}</span><input v-if="mode === 'text'" v-model="text" :disabled="busy || disabled" maxlength="120" spellcheck="false"><input v-else v-model="hex" :disabled="busy || disabled" :maxlength="maxBytes * 2" spellcheck="false"><small :class="{ over: bytes.length > maxBytes }">{{ bytes.length }} / {{ maxBytes }} B</small></label>
      <div class="actions"><button class="send" type="submit" :disabled="!ready || busy || disabled" data-test="packet-send">{{ busy ? t('追踪中…') : t('发送并追踪') }}</button><button type="button" :disabled="busy" @click="reset">{{ t('清除') }}</button></div>
    </form>
    <p v-if="error" class="error" role="alert">{{ redactAddresses(error) }}</p>
    <p v-if="blockedRetry" data-test="retry-warning">{{ t('发送结果未确认或已拒绝；先查询回执，清除记录后才可发起新命令。') }}</p>
    <div v-if="requestIdForLookup" class="command-lookup" data-test="injection-lookup">
      <span>{{ t('请求编号') }}: {{ requestIdForLookup }}</span>
      <button type="button" data-test="injection-query" @click="lookupInjection">{{ t('查询请求状态（不重发）') }}</button>
      <button v-if="trace?.transport === 'tailscale' && ['unknown', 'timeout'].includes(phase)" type="button" data-test="receipt-recheck" :disabled="busy || disabled" @click="recheckReceipt">{{ t('重新查询收件（不重发）') }}</button>
      <p v-if="lookupResult" data-test="injection-query-result">{{ redactAddresses(lookupResult) }}</p>
    </div>
    <div class="command-lookup" v-if="network.injectInfo?.transport === 'lora'">
      <label>{{ t('网关命令编号') }} <input v-model="commandId" maxlength="16" data-test="command-id" /></label>
      <button type="button" data-test="command-refresh" @click="refreshCommand()">{{ t('查询回执（不重发）') }}</button>
      <p v-if="commandStatus" data-test="command-status">{{ t('网关回执') }}: {{ commandStatus }}{{ commandError ? ' · ' + commandError : '' }}{{ commandTarget ? ' · ' + labelOf(commandTarget) : '' }}<br>{{ t('网关接受不等于节点收件；未知时请查询回执，不要重复发送。') }}</p>
    </div>
    <div v-if="injection" class="result" data-test="packet-result">
      <div class="result-head"><strong>{{ injection.request_id }}</strong><span>{{ labelOf(injection.origin) }} → {{ labelOf(injection.dst) }} · {{ injection.payload_bytes }} B</span></div>
      <ol class="timeline"><li v-for="row in timeline" :key="row.kind + row.at"><b>{{ row.label }}</b><span>{{ labelOf(row.observer) }}</span><time>{{ new Date(row.at).toLocaleTimeString('en-GB', { hour12: false }) }}</time></li><li v-if="!timeline.length" class="waiting">{{ t('暂无匹配的报文记录') }}</li></ol>
      <p class="path">{{ t('观测到的节点（顺序不代表路径）') }}：{{ path.map(labelOf).join(' · ') || '—' }}</p>

    </div>
    <p v-if="network.captureInfo" class="capture">{{ t('已入库 {n} 包 · 缺口 {gaps} · 待上传 {pending}', { n: network.captureInfo.packets, gaps: network.captureInfo.gaps, pending: network.captureInfo.upload.pending }) }}</p>
  </div>
  <div v-show="activeTab === 'multi'" role="tabpanel"><MultiFlowPanel :snapshot="snapshot" :disabled="disabled" :ports="network.injectInfo?.ports ?? []" @track="publishMultiTrack" @lock="setMultiLock" /></div>

  </section>
</template>

<style scoped>
.packet-lab{margin:18px 0;background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:18px 20px}.packet-lab header{display:flex;justify-content:space-between;align-items:center;gap:15px}.packet-lab h2{font-size:17px;margin:6px 0}.kicker{font:10px var(--font-num);color:var(--accent);letter-spacing:1.6px}.phase{font:700 11px var(--font-num);padding:5px 9px;border-radius:4px;background:var(--panel-2);color:var(--text-dim)}.phase.sending{color:#efbb55}.phase.observed{color:#63bafa}.phase.arrived{color:#5ddbb5}.phase.timeout{color:#fb748c}.note{font-size:12px;color:var(--text-dim);line-height:1.7;margin:8px 0}.unconfigured{padding:10px 12px;border:1px solid #efbb5566;border-radius:6px;color:#efbb55;font-size:12px}.firmware{font-size:11px;color:#efbb55;line-height:1.6;margin:6px 0}.packet-form{display:grid;grid-template-columns:1fr 1fr auto;gap:12px 16px;align-items:end;margin:14px 0}.packet-form label{display:flex;flex-direction:column;gap:6px;font-size:11px;color:var(--text-dim)}.packet-form select,.packet-form input[type=text],.packet-form input:not([type]){background:var(--panel-2);border:1px solid var(--border);border-radius:5px;color:var(--text);padding:8px 10px;font:13px var(--font-ui)}.mode{display:flex;gap:4px}.mode button{background:var(--panel-2);border:1px solid var(--border);color:var(--text-dim);border-radius:5px;padding:8px 10px;font-size:11px;cursor:pointer}.mode button.active{border-color:var(--accent);color:var(--accent)}.payload{grid-column:1/3}.payload small{font-size:10px;color:var(--text-dim)}.payload small.over{color:#fb748c}.confirm{grid-column:1/3;flex-direction:row;align-items:center;gap:8px;font-size:12px;color:var(--text)}.actions{grid-column:3;display:flex;gap:8px}.actions button{border-radius:5px;border:1px solid var(--border);background:var(--panel-2);color:var(--text-dim);padding:9px 12px;cursor:pointer;font:12px var(--font-ui)}.actions .send{background:color-mix(in srgb,var(--accent) 18%,var(--panel));border-color:var(--accent);color:var(--accent);font-weight:700}.actions button:disabled{opacity:.45;cursor:not-allowed}.error{color:#fb748c;font-size:12px}.result{margin-top:12px;border-top:1px solid var(--border);padding-top:12px}.result-head{display:flex;justify-content:space-between;gap:12px;font-size:12px;color:var(--text-dim)}.result-head strong{color:var(--text);font-family:var(--font-num)}.timeline{list-style:none;padding:0;margin:10px 0;display:flex;flex-direction:column;gap:6px}.timeline li{display:grid;grid-template-columns:110px 1fr auto;gap:10px;font-size:12px;padding:6px 8px;border-left:2px solid var(--accent);background:var(--panel-2)}.timeline li b{color:var(--accent)}.timeline time{color:var(--text-dim);font-family:var(--font-num)}.timeline .waiting{color:var(--text-dim);border-left-color:var(--border)}.path{font-size:12px;color:var(--text)}.caveat,.capture{font-size:11px;color:var(--text-dim);line-height:1.6}@media(max-width:760px){.packet-form{grid-template-columns:1fr}.payload,.confirm,.actions{grid-column:1}.actions{flex-wrap:wrap}}
</style>

<style scoped>
.lab-tabs{display:flex;gap:8px;margin-bottom:12px}.lab-tabs button{border:1px solid var(--border);background:var(--panel-2);color:var(--text-dim);padding:7px 10px;border-radius:5px}.lab-tabs button[aria-selected="true"]{color:var(--accent);border-color:var(--accent)}
.lab-fab{position:fixed;right:22px;bottom:22px;z-index:60;display:inline-flex;align-items:center;gap:8px;
  padding:12px 18px;border-radius:999px;border:1px solid rgba(66,185,176,.55);background:#0f2b2a;color:#d9f5f1;
  font:600 13px/1 system-ui;cursor:pointer;box-shadow:0 6px 20px rgba(0,0,0,.45)}
.lab-fab:hover{background:#14403d}
.lab-fab-icon{font-size:15px;color:#7fe2d8}
.packet-lab-dialog{position:fixed;right:22px;bottom:84px;z-index:61;width:min(440px,92vw);max-height:72vh;overflow:auto;
  border-radius:16px;box-shadow:0 18px 48px rgba(0,0,0,.55)}
.lab-close{position:absolute;top:10px;right:12px;border:0;background:transparent;color:#9fc9c4;font-size:20px;cursor:pointer}
.lab-close:hover{color:#fff}
</style>

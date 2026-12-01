<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { t } from '@/i18n'
import { useNetworkStore } from '@/stores/network'
import type { Injection, PacketSummary } from '@/network/packets'
import type { NetworkSnapshot } from '@/network/types'

const props = defineProps<{ snapshot: NetworkSnapshot; now: number; selected: string; disabled: boolean }>()
const emit = defineEmits<{ track: [value: { origin: string; dst: string; path: string[]; status: string } | null] }>()
const network = useNetworkStore()
const source = ref(''), destination = ref(''), mode = ref<'text' | 'hex'>('text')
const text = ref('hello mesh'), hex = ref(''), confirmed = ref(false), busy = ref(false), error = ref('')
const injection = ref<Injection | null>(null), events = ref<PacketSummary[]>([])
const open = ref(false)
const path = ref<string[]>([]), phase = ref<'idle' | 'sending' | 'observed' | 'arrived' | 'timeout'>('idle')
let poll: ReturnType<typeof setTimeout> | undefined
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
  bytes.value.length > 0 && bytes.value.length <= maxBytes.value && !!network.injectInfo?.configured)
const labelOf = (id: string) => props.snapshot.nodes.find(n => n.id === id)?.label ?? id
const timeline = computed(() => events.value.map(event => ({
  kind: event.kind, at: event.observed_at, observer: event.observer_node,
  label: ({ source_admitted: t('源端已入队'), source_submitted: t('源端已提交'), relay_received: t('中继已收到'), relay_submitted: t('中继已转发'), destination_received: t('目的端已收到') } as Record<string, string>)[event.kind] ?? event.kind,
})))

watch(() => props.selected, value => { if (value && candidates.value.some(n => n.id === value)) source.value = value }, { immediate: true })
watch(() => props.snapshot.nodes, () => {
  if (!candidates.value.some(n => n.id === source.value)) source.value = candidates.value[0]?.id ?? ''
  if (!candidates.value.some(n => n.id === destination.value) || destination.value === source.value) destination.value = candidates.value.find(n => n.id !== source.value)?.id ?? ''
}, { immediate: true })
onBeforeUnmount(() => clearTimeout(poll))

function reset() {
  clearTimeout(poll); injection.value = null; events.value = []; path.value = []; phase.value = 'idle'; error.value = ''
  emit('track', null)
}
async function send() {
  if (!ready.value || busy.value || !confirmed.value) return
  busy.value = true; error.value = ''; events.value = []; path.value = [source.value]; phase.value = 'sending'
  emit('track', { origin: source.value, dst: destination.value, path: path.value, status: 'sending' })
  const requestId = 'inj-' + crypto.randomUUID().replace(/-/g, '').slice(0, 24)
  try {
    const value = await network.sendPacket(source.value, destination.value, payloadHex.value, requestId)
    injection.value = value.injection
    void network.loadPacketLab().catch(() => { /* optional status refresh */ })
    const since = Date.now() - 3000
    void pollEvents(value.result.origin_boot, value.result.seq, since, value.result.payload_sha256)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'INJECT_FAILED'; phase.value = 'timeout'; busy.value = false
    emit('track', null)
  }
}
async function pollEvents(boot: number, seq: number, since: number, sha: string) {
  clearTimeout(poll)
  let deadline = Date.now() + 20000
  let done: ReturnType<typeof setTimeout> | undefined
  const step = async () => {
    try {
      const page = await network.packetPageAfter(`?origin=${encodeURIComponent(source.value)}&after_observed=${since}`)
      const rows = page.items.filter(row => row.origin === source.value && (!sha || row.payload_sha256 === sha) && (!boot || row.origin_boot === boot) && (!seq || row.seq === seq))
      if (rows.length) {
        events.value = rows
        const next = [rows[0]!.observer_node]
        for (const row of rows) if (row.observer_node !== next[next.length - 1]) next.push(row.observer_node)
        path.value = next
        phase.value = rows.some(row => row.kind === 'destination_received' && row.observer_node === destination.value) ? 'arrived'
          : rows.some(row => row.kind === 'source_submitted') ? 'observed' : 'sending'
        emit('track', { origin: source.value, dst: destination.value, path: path.value, status: phase.value })
        if (phase.value === 'arrived') { busy.value = false; clearTimeout(done); done = setTimeout(() => { emit('track', null) }, 1500); return }
      }
    } catch (e) { error.value = e instanceof Error ? e.message : 'PACKETS_UNAVAILABLE' }
    if (Date.now() >= deadline) { phase.value = 'timeout'; busy.value = false; return }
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
    <header>
      <div><span class="kicker">PACKET LAB · {{ network.injectInfo?.transport === 'lora' ? 'LoRa DOWNLINK' : 'UART' }}</span><h2>{{ t('业务包实验') }}</h2></div>
      <span class="phase" :class="phase" data-test="packet-phase">{{ phase === 'idle' ? t('待命') : phase === 'sending' ? t('发送中') : phase === 'observed' ? t('已观测') : phase === 'arrived' ? t('已到达') : t('未观测到到达') }}</span>
    </header>
    <p class="note">{{ network.injectInfo?.transport === 'lora' ? t('经网关下发给源节点') : t('经串口下发给源节点') }}</p>
    
    <p v-if="!network.injectInfo?.configured" class="unconfigured" data-test="packet-unconfigured">{{ t('未配置发送通道') }}</p>
    <form class="packet-form" @submit.prevent="send">
      <label><span>{{ t('源节点') }}</span><select v-model="source" :disabled="busy || disabled"><option v-for="node in candidates" :key="node.id" :value="node.id">{{ node.label }}</option></select></label>
      <label><span>{{ t('目的节点') }}</span><select v-model="destination" :disabled="busy || disabled"><option v-for="node in candidates.filter(n => n.id !== source)" :key="node.id" :value="node.id">{{ node.label }}</option></select></label>
      <div class="mode"><button type="button" :aria-pressed="mode === 'text'" :class="{ active: mode === 'text' }" @click="mode = 'text'">{{ t('文本') }}</button><button type="button" :aria-pressed="mode === 'hex'" :class="{ active: mode === 'hex' }" @click="mode = 'hex'">HEX</button></div>
      <label class="payload"><span>{{ mode === 'text' ? t('内容（UTF-8）') : t('内容（十六进制）') }}</span><input v-if="mode === 'text'" v-model="text" :disabled="busy || disabled" maxlength="120" spellcheck="false"><input v-else v-model="hex" :disabled="busy || disabled" :maxlength="maxBytes * 2" spellcheck="false"><small :class="{ over: bytes.length > maxBytes }">{{ bytes.length }} / {{ maxBytes }} B</small></label>
      <label class="confirm"><input v-model="confirmed" type="checkbox" :disabled="busy || disabled"> {{ t('确认发送一包测试业务数据') }}</label>
      <div class="actions"><button class="send" type="submit" :disabled="!ready || !confirmed || busy || disabled" data-test="packet-send">{{ busy ? t('传输中…') : t('发送并追踪') }}</button><button type="button" :disabled="busy" @click="reset">{{ t('清除') }}</button></div>
    </form>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div v-if="injection" class="result" data-test="packet-result">
      <div class="result-head"><strong>{{ injection.request_id }}</strong><span>{{ injection.origin }} → {{ injection.dst }} · {{ injection.payload_bytes }} B</span></div>
      <ol class="timeline"><li v-for="row in timeline" :key="row.kind + row.at"><b>{{ row.label }}</b><span>{{ row.observer }}</span><time>{{ new Date(row.at).toLocaleTimeString('en-GB', { hour12: false }) }}</time></li><li v-if="!timeline.length" class="waiting">{{ t('等待源端记录…') }}</li></ol>
      <p class="path">{{ t('观测路径') }}：{{ path.map(labelOf).join(' → ') || '—' }}</p>
      
    </div>
    <p v-if="network.captureInfo" class="capture">{{ t('已入库 {n} 包 · 缺口 {gaps} · 待上传 {pending}', { n: network.captureInfo.packets, gaps: network.captureInfo.gaps, pending: network.captureInfo.upload.pending }) }}</p>
  </section>
</template>

<style scoped>
.packet-lab{margin:18px 0;background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:18px 20px}.packet-lab header{display:flex;justify-content:space-between;align-items:center;gap:15px}.packet-lab h2{font-size:17px;margin:6px 0}.kicker{font:10px var(--font-num);color:var(--accent);letter-spacing:1.6px}.phase{font:700 11px var(--font-num);padding:5px 9px;border-radius:4px;background:var(--panel-2);color:var(--text-dim)}.phase.sending{color:#efbb55}.phase.observed{color:#63bafa}.phase.arrived{color:#5ddbb5}.phase.timeout{color:#fb748c}.note{font-size:12px;color:var(--text-dim);line-height:1.7;margin:8px 0}.unconfigured{padding:10px 12px;border:1px solid #efbb5566;border-radius:6px;color:#efbb55;font-size:12px}.firmware{font-size:11px;color:#efbb55;line-height:1.6;margin:6px 0}.packet-form{display:grid;grid-template-columns:1fr 1fr auto;gap:12px 16px;align-items:end;margin:14px 0}.packet-form label{display:flex;flex-direction:column;gap:6px;font-size:11px;color:var(--text-dim)}.packet-form select,.packet-form input[type=text],.packet-form input:not([type]){background:var(--panel-2);border:1px solid var(--border);border-radius:5px;color:var(--text);padding:8px 10px;font:13px var(--font-ui)}.mode{display:flex;gap:4px}.mode button{background:var(--panel-2);border:1px solid var(--border);color:var(--text-dim);border-radius:5px;padding:8px 10px;font-size:11px;cursor:pointer}.mode button.active{border-color:var(--accent);color:var(--accent)}.payload{grid-column:1/3}.payload small{font-size:10px;color:var(--text-dim)}.payload small.over{color:#fb748c}.confirm{grid-column:1/3;flex-direction:row;align-items:center;gap:8px;font-size:12px;color:var(--text)}.actions{grid-column:3;display:flex;gap:8px}.actions button{border-radius:5px;border:1px solid var(--border);background:var(--panel-2);color:var(--text-dim);padding:9px 12px;cursor:pointer;font:12px var(--font-ui)}.actions .send{background:color-mix(in srgb,var(--accent) 18%,var(--panel));border-color:var(--accent);color:var(--accent);font-weight:700}.actions button:disabled{opacity:.45;cursor:not-allowed}.error{color:#fb748c;font-size:12px}.result{margin-top:12px;border-top:1px solid var(--border);padding-top:12px}.result-head{display:flex;justify-content:space-between;gap:12px;font-size:12px;color:var(--text-dim)}.result-head strong{color:var(--text);font-family:var(--font-num)}.timeline{list-style:none;padding:0;margin:10px 0;display:flex;flex-direction:column;gap:6px}.timeline li{display:grid;grid-template-columns:110px 1fr auto;gap:10px;font-size:12px;padding:6px 8px;border-left:2px solid var(--accent);background:var(--panel-2)}.timeline li b{color:var(--accent)}.timeline time{color:var(--text-dim);font-family:var(--font-num)}.timeline .waiting{color:var(--text-dim);border-left-color:var(--border)}.path{font-size:12px;color:var(--text)}.caveat,.capture{font-size:11px;color:var(--text-dim);line-height:1.6}@media(max-width:760px){.packet-form{grid-template-columns:1fr}.payload,.confirm,.actions{grid-column:1}.actions{flex-wrap:wrap}}
</style>

<style scoped>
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

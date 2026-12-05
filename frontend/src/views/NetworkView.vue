<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { t } from '@/i18n'
import NetworkTopology from '@/components/network/NetworkTopology.vue'
import NetworkAlerts from '@/components/network/NetworkAlerts.vue'
import NetworkRelations from '@/components/network/NetworkRelations.vue'
import NetworkEngineering from '@/components/network/NetworkEngineering.vue'
import PacketLab from '@/components/network/PacketLab.vue'
import type { Transmission } from '@/network/transmission'
import { useNetworkStore } from '@/stores/network'
import { loadNetworkConfig } from '@/network/api'
import { savedConnections } from '@/network/config'
import { hasPosition, nodeState } from '@/network/model'
import { TopologyProjector } from '@/network/topology'
import { CloudHttpError, fetchCloudTopology, fetchDefaultCloudSite, lastReportedFrame, parseCloudTopology, type CloudView } from '@/network/cloud-topology'
import { ageText, eventLabel, linkEvidenceLabel, reportedLinkLabel, roleLabel, stateLabel, tagLabel, timeText } from '@/network/presentation'
import type { ConnectionMode, LayoutMode, MockScenario, NetworkProtocol, NodeTag, Workspace } from '@/network/types'

const props = withDefaults(defineProps<{ workspace?: Workspace }>(), { workspace: 'real' })
const store = useNetworkStore()
const sourceMode = ref<ConnectionMode>('server')
const cloud = ref<CloudView | null>(null)
const cloudStatus = ref<'connecting' | 'online' | 'disabled' | 'error'>('connecting')
const cloudError = ref('')
const cloudClock = ref(Date.now())
const cloudReceived = ref(0)
const cloudPaused = ref(false)
const gatewayLoading = ref(false)
let cloudGeneration = 0, cloudTimer: ReturnType<typeof setTimeout> | undefined, cloudTick: ReturnType<typeof setInterval> | undefined, cloudRequest: AbortController | undefined
const cloudMode = computed(() => props.workspace === 'real' && sourceMode.value === 'server')
const cloudInterrupted = computed(() => cloudStatus.value !== 'online' || !cloud.value || cloud.value.freshness !== 'recent' || cloud.value.sessionState !== 'ready' || cloud.value.cursor.residence + Math.max(0, cloudClock.value - cloudReceived.value) >= 35000 || cloud.value.serverNow - cloud.value.capturedAt + Math.max(0, cloudClock.value - cloudReceived.value) >= 35000)
function stopCloud() { cloudGeneration++; cloudRequest?.abort(); clearTimeout(cloudTimer); clearInterval(cloudTick) }
async function refreshCloud(ticket: number) {
  const controller = new AbortController(); cloudRequest = controller
  const timeout = setTimeout(() => controller.abort(), 6000)
  try {
    const site = await fetchDefaultCloudSite(controller.signal)
    if (ticket !== cloudGeneration) return
    if (!site) { cloud.value = null; selected.value = ''; selectedLink.value = ''; cloudStatus.value = 'disabled'; cloudError.value = 'CLOUD_SITE_NOT_CONFIGURED'; return }
    if (cloud.value && cloud.value.cursor.site !== site) { cloud.value = null; selected.value = ''; selectedLink.value = '' }
    const raw = await fetchCloudTopology(site, controller.signal)
    if (ticket !== cloudGeneration) return
    const now = Date.now()
    cloud.value = parseCloudTopology(raw, site, now, cloud.value?.cursor)
    cloudReceived.value = now; cloudClock.value = now; cloudStatus.value = 'online'; cloudError.value = ''
  } catch (error) {
    if (ticket !== cloudGeneration) return
    if (error instanceof CloudHttpError && [401, 403, 404].includes(error.status)) { cloud.value = null; selected.value = ''; selectedLink.value = '' }
    cloudStatus.value = 'error'
    cloudError.value = error instanceof CloudHttpError ? `CLOUD_HTTP_${error.status}` : 'CLOUD_UNAVAILABLE'
  } finally {
    clearTimeout(timeout)
    if (ticket === cloudGeneration && !cloudPaused.value) cloudTimer = setTimeout(() => void refreshCloud(ticket), 2000)
  }
}
function startCloud() {
  stopCloud(); store.stop(); cloud.value = null; cloudStatus.value = 'connecting'; cloudError.value = ''; cloudPaused.value = false
  cloudTick = setInterval(() => { cloudClock.value = Date.now() }, 1000)
  void refreshCloud(cloudGeneration)
}
function toggleCloudPause() { cloudPaused.value = !cloudPaused.value; if (cloudPaused.value) { cloudGeneration++; cloudRequest?.abort(); clearTimeout(cloudTimer) } else void refreshCloud(cloudGeneration) }
// Present the existing workbench with the selected source while retaining the local store's controls.
const network = new Proxy(store, { get(target, key, receiver) {
  if (!cloudMode.value) return Reflect.get(target, key, receiver)
  if (key === 'snapshot' || key === 'displaySnapshot') return cloud.value?.snapshot ?? null
  if (key === 'configuration') return { ...target.configuration, mode: 'server' }
  if (key === 'connectionKey') return cloud.value ? `cloud:${cloud.value.cursor.site}:${cloud.value.cursor.epoch}` : 'cloud:default'
  if (key === 'status') return cloudStatus.value
  if (key === 'error') return cloudError.value
  if (key === 'now') return cloudClock.value
  if (key === 'interrupted') return cloudInterrupted.value
  if (key === 'recent') return cloudInterrupted.value ? 0 : cloud.value?.snapshot.nodes.filter(n => n.role !== 'gateway' && nodeState(n, cloud.value!.snapshot, cloudClock.value, false) === 'recent').length ?? 0
  if (key === 'mode') return 'live'
  if (key === 'paused') return cloudPaused.value
  if (key === 'busy') return false
  if (key === 'capabilities' || key === 'engineeringStatus') return null
  if (key === 'togglePause') return toggleCloudPause
  if (key === 'retry') return () => { cloudRequest?.abort(); clearTimeout(cloudTimer); cloudStatus.value = 'connecting'; void refreshCloud(++cloudGeneration) }
  return Reflect.get(target, key, receiver)
} })
const draftBase = ref('')
const draftProtocol = ref<NetworkProtocol>('network-v1')
watch(() => network.profile, profile => { draftBase.value = profile.apiBaseUrl; draftProtocol.value = profile.protocol }, { immediate: true })
const connectionLabel = computed(() => network.configuration.mode === 'server' ? t('服务器') : t('本地网关'))
const endpointLabel = computed(() => cloudMode.value ? location.origin : new URL(network.profile.apiBaseUrl || '/', location.origin).href.replace(/\/+$/, ''))
function clearRemoteRelays() {
  if (!['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname)) {
    store.configuration = { ...store.configuration, gatewayRelayPath: undefined, engineeringRelayPath: undefined }
  }
}
function connect() { if (!cloudMode.value && !gatewayLoading.value) { clearRemoteRelays(); void store.connect('gateway', { apiBaseUrl: draftBase.value, protocol: draftProtocol.value }) } }
async function prepareGateway(ticket: number) {
  gatewayLoading.value = true
  try {
    const config = savedConnections(await loadNetworkConfig('real'))
    if (ticket !== cloudGeneration || sourceMode.value !== 'gateway' || props.workspace !== 'real') return
    // A server-side relay is local only when the page itself is served on this device.
    if (!['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname)) { config.gatewayRelayPath = undefined; config.engineeringRelayPath = undefined }
    store.configuration = { ...config, enabled: false, mode: 'gateway' }
  } catch { /* keep the existing local defaults; connection failures remain visible */ }
  finally { if (ticket === cloudGeneration) gatewayLoading.value = false }
}
function changeMode(value: ConnectionMode) {
  if (value === sourceMode.value) return
  stopCloud(); store.disconnect(); transmission.value = null; selected.value = ''; selectedLink.value = ''; store.workspace = 'real'; sourceMode.value = value
  if (value === 'server') startCloud(); else { clearRemoteRelays(); store.selectConnectionMode('gateway'); void prepareGateway(cloudGeneration) }
}
const search = ref('')
const filter = ref('all')
// Default to every link kind: the Wi-Fi-only view hid both the gateway node and the LoRa
// uplink edges it anchors, which read as 'the gateway disappeared'.
const linkFilter = ref('all')
const topologyProjector = new TopologyProjector()
const topologyFrame = computed(() => network.displaySnapshot ? cloudMode.value && cloudInterrupted.value ? lastReportedFrame(network.displaySnapshot) : topologyProjector.project(network.displaySnapshot, network.now, `${network.connectionKey}:${network.mode}:${network.replay?.id ?? ''}`, network.interrupted) : undefined)
const transmission = ref<Transmission | null>(null)
function trackTransmission(value: Transmission | null) { transmission.value = value }
watch(() => network.engineeringStatus?.available, available => {
  if (!available) return
  void network.loadPacketLab().catch(() => { /* status stays unavailable; the panel says so */ })
}, { immediate: true })
const layout = ref<LayoutMode>('clear')
const selected = ref('')
const selectedLink = ref('')
const replayId = ref('')
try { const v = localStorage.getItem(`network.layout.mode.v2:${props.workspace}`); if (v === 'clear' || v === 'manual' || v === 'gps') layout.value = v } catch { /* optional */ }
watch(layout, v => { try { localStorage.setItem(`network.layout.mode.v2:${props.workspace}`, v) } catch { /* optional */ } })
watch(() => network.displaySnapshot, s => {
  if (!s) return
  if (!s.nodes.some(n => n.id === selected.value)) selected.value = s.nodes.find(n => n.role !== 'gateway')?.id ?? s.nodes[0]?.id ?? ''
  if (!s.links.some(e => e.id === selectedLink.value)) selectedLink.value = ''
})
onMounted(() => { if (props.workspace === 'real') startCloud(); else void store.start(props.workspace) })
watch(() => props.workspace, value => {
  stopCloud(); store.stop(); transmission.value = null; selected.value = ''; selectedLink.value = ''; sourceMode.value = 'server'
  if (value === 'real') { store.workspace = 'real'; startCloud() } else void store.start(value)
})
onBeforeUnmount(() => { stopCloud(); store.stop() })
const nodes = computed(() => network.displaySnapshot?.nodes.filter(n => {
  const matches = `${n.label} ${n.id} ${tagLabel(n.tag ?? 'node')} ${n.binding?.id ?? ''}`.toLowerCase().includes(search.value.toLowerCase().trim())
  const state = nodeState(n, network.snapshot!, network.now, network.interrupted)
  return matches && (filter.value === 'all' || state === filter.value)
}) ?? [])
const node = computed(() => network.displaySnapshot?.nodes.find(n => n.id === selected.value))
const edge = computed(() => network.displaySnapshot?.links.find(e => e.id === selectedLink.value))
const nodeLinks = computed(() => network.displaySnapshot?.links.filter(e => e.from === selected.value || e.to === selected.value) ?? [])
const maxAge = computed(() => {
  const ages = network.displaySnapshot?.nodes.filter(n => n.role !== 'gateway' && n.reportedAt !== null).map(n => Math.max(0, network.now - n.reportedAt!)) ?? []
  return ages.length ? Math.max(...ages) : null
})
const gpsCount = computed(() => network.displaySnapshot?.nodes.filter(n => (n.role !== 'gateway' || linkFilter.value !== 'wifi') && hasPosition(n, network.now, network.displaySnapshot!.reportTimeoutMs)).length ?? 0)
const healthyLabel = computed(() => cloudMode.value && cloudPaused.value ? t('观测已暂停') : cloudMode.value && cloudStatus.value === 'online' ? cloud.value?.sessionState === 'pending' ? t('等待新采集') : cloudInterrupted.value ? t('最近上报，当前状态未知') : t('观测服务已连接') : network.mode === 'replay' ? t('历史回放') : network.status === 'disabled' ? t('未配置数据服务') : network.status === 'connecting' ? t('正在连接') : network.interrupted ? t('数据服务连接中断') : network.paused ? t('观测已暂停') : network.snapshot?.receiver.state === 'unavailable' ? t('接收器观测中断') : network.snapshot?.receiver.state === 'waiting' ? t('接收器在线，等待节点') : t('观测服务已连接'))
const scenarios = computed<{ value: MockScenario; label: string }[]>(() => [
  { value: 'nominal', label: t('5 节点协同') }, { value: 'dense', label: t('30 节点组网') },
  { value: 'empty', label: t('零节点') }, { value: 'interrupted', label: t('接收中断') },
  { value: 'stale', label: t('报告过期') }, { value: 'no-gps', label: t('无 GPS') },
])
const errorHint = computed(() => cloudMode.value ? network.error === 'CLOUD_SITE_NOT_CONFIGURED' ? t('服务器尚未配置默认站点') : network.error === 'CLOUD_HTTP_401' ? t('需要登录后查看现场拓扑') : network.error === 'CLOUD_HTTP_403' ? t('无权查看该站点') : network.error === 'CLOUD_HTTP_404' ? t('站点尚无快照或读取接口不存在') : t('云端连接中断或响应无效') : network.error === 'NETWORK_SYNTHETIC_REJECTED' ? t('已阻止模拟数据进入真实工作区，请检查服务地址。') : network.error === 'NETWORK_REAL_DATA_IN_MOCK' ? t('演示入口已拒绝实测或未知数据，请使用真实工作区。') : network.error === 'NETWORK_PROVENANCE_UNVERIFIED' ? t('服务没有声明实测性质，已拒绝显示。') : network.error === 'NETWORK_REPLAY_PROVENANCE_MISMATCH' ? t('记录列表混入不同性质的数据，已拒绝载入。') : t('保留最后快照并标为历史，不会自动切换到模拟数据。'))
const labelOf = (id: string) => { const label = network.displaySnapshot?.nodes.find(n => n.id === id)?.label; return label && !/^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$/i.test(label) ? label : t('未识别节点') }
function choose(id: string) { selected.value = id; selectedLink.value = '' }
function chooseLink(id: string) { selectedLink.value = id; const e = network.displaySnapshot?.links.find(x => x.id === id); if (e && e.from !== selected.value && e.to !== selected.value) selected.value = e.to }
const sourceChange = (event: Event) => void network.selectSource((event.target as HTMLSelectElement).value)
const scenarioChange = (event: Event) => void network.setScenario((event.target as HTMLSelectElement).value as MockScenario)
</script>

<template>
  <div class="network-workspace" data-test="network-workspace">
    <header class="workspace-heading">
      <div><div class="kicker"><span class="signal-bars">▂▄▆</span> NETWORK OPERATIONS</div><h1>{{ t('网络观测工作台') }}<span class="version">{{ workspace === 'mock' ? 'MOCK / 02' : 'STUDIO / 02' }}</span></h1><p>{{ t('看见节点、连接与变化，让每一条链路都有据可查。') }}</p></div>
      <div class="workspace-status"><span class="connection-state" :class="{ warning: network.interrupted || network.status === 'error' || network.snapshot?.receiver.state === 'unavailable', neutral: network.status === 'disabled' || network.status === 'connecting' || network.paused || network.mode === 'replay' }"><i />{{ healthyLabel }}</span><span v-if="network.snapshot" class="num observation-clock">{{ timeText(network.snapshot.observedAt) }} UTC{{ new Date().getTimezoneOffset() <= 0 ? '+' : '−' }}{{ Math.abs(new Date().getTimezoneOffset() / 60) }}</span></div>
    </header>

    <div v-if="workspace === 'mock'" class="simulation-banner" role="status" data-test="network-synthetic"><span class="simulation-badge">MOCK · {{ t('模拟数据') }}</span><span>{{ t('独立模拟演示 · 所有 NODE、GPS 与射频均为合成数据，不接收实机数据。') }}</span><span class="simulation-end">SYNTHETIC ONLY</span></div>
    <section v-else class="connection-panel" data-test="real-connection">
      <div class="source-identity"><strong>{{ t('真实数据工作区') }}</strong><span class="source-kind">{{ connectionLabel }}</span><code>{{ endpointLabel }}</code><span class="provenance-chip" :class="{ unverified: network.snapshot?.provenance === 'unknown' }">{{ network.snapshot ? network.snapshot.provenance === 'measured' ? t('服务声明：实测') : t('来源未确认') : t('未连接，不显示模拟数据') }}</span></div>
      <form class="connection-form" @submit.prevent="connect">
        <div class="connection-modes" :aria-label="t('数据接入方式')"><button type="button" :aria-pressed="network.configuration.mode === 'server'" @click="changeMode('server')">{{ t('服务器') }}</button><button type="button" :aria-pressed="network.configuration.mode === 'gateway'" @click="changeMode('gateway')">{{ t('本地网关') }}</button></div>
        <label v-if="!cloudMode" class="endpoint-input"><span>{{ t('本机网关地址') }}</span><input v-model="draftBase" type="text" :aria-label="t('本机网关地址')" placeholder="http://127.0.0.1:8794" autocomplete="off" spellcheck="false"></label>
        <select v-if="network.configuration.mode === 'gateway'" v-model="draftProtocol" :aria-label="t('网关协议')"><option value="lora-v1">LoRa topology v1</option><option value="network-v1">Network snapshot v1</option></select>
        <template v-if="!cloudMode"><button type="submit" class="connect-button" :disabled="gatewayLoading">{{ t('保存并连接') }}</button><button type="button" class="disconnect-button" :disabled="network.status === 'disabled'" @click="network.disconnect">{{ t('断开') }}</button><span>{{ t('127.0.0.1 指当前浏览器所在设备') }}</span></template>
      </form>
      <p v-if="cloudMode" class="connection-note">{{ t('服务器模式：查看拓扑') }}<template v-if="cloud"> · {{ t('现场采集') }}：{{ new Date(cloud.capturedAt).toLocaleString() }} · {{ t('云端接收') }}：{{ new Date(cloud.serverReceivedAt).toLocaleString() }} <span v-if="cloudInterrupted">· {{ t('最近上报，当前状态未知') }}</span></template></p>
    </section>

    <section class="network-toolbar" :aria-label="t('观测工具')">
      <div v-if="network.capabilities?.engineering" class="segmented" :aria-label="t('邻居取证层')"><button :class="{ active: network.observationLayer === 'lora' }" :aria-pressed="network.observationLayer === 'lora'" :disabled="network.mode !== 'live' || network.busy" @click="network.selectObservationLayer('lora')">{{ t('LoRa 报告') }}</button><button :class="{ active: network.observationLayer === 'wifi' }" :aria-pressed="network.observationLayer === 'wifi'" :disabled="network.mode !== 'live' || network.busy" @click="network.selectObservationLayer('wifi')">{{ t('Wi-Fi 即时 / IP') }}</button></div>
      <div v-if="network.capabilities?.sources.length && network.observationLayer === 'lora'" class="toolbar-group"><span class="toolbar-label">{{ t('接收来源') }}</span><select :aria-label="t('接收来源')" :value="network.capabilities?.selectedSourceId ?? ''" :disabled="!network.capabilities?.sourceSelection || network.busy || network.mode === 'replay'" @change="sourceChange"><option v-if="!network.capabilities" value="">—</option><option v-for="source in network.capabilities?.sources" :key="source.id" :value="source.id" :disabled="source.selectable === false">{{ source.label }}</option></select></div>
      <span class="toolbar-divider" />
      <label class="uplink-toggle"><input type="checkbox" :checked="linkFilter !== 'wifi'" @change="linkFilter = ($event.target as HTMLInputElement).checked ? 'all' : 'wifi'"> {{ t('显示网关上行') }}</label>
      <div class="segmented" :aria-label="t('布局方式')"><button :class="{ active: layout === 'gps' }" :aria-pressed="layout === 'gps'" @click="layout = 'gps'">⌖ {{ t('GPS 布局') }}</button><button :class="{ active: layout === 'clear' }" :aria-pressed="layout === 'clear'" @click="layout = 'clear'">{{ t('清晰布局') }}</button><button :class="{ active: layout === 'manual' }" :aria-pressed="layout === 'manual'" @click="layout = 'manual'">{{ t('手动布局') }}</button></div>
      <div v-if="network.capabilities?.mock" class="scenario-control"><label for="network-scenario">{{ t('模拟场景') }}</label><select id="network-scenario" :value="network.capabilities.scenario" :disabled="network.busy || network.mode === 'replay'" @change="scenarioChange"><option v-for="scenario in scenarios" :key="scenario.value" :value="scenario.value">{{ scenario.label }}</option></select></div>
      <button v-if="network.mode === 'live'" class="observer-button" :disabled="network.status === 'disabled' || network.status === 'connecting' || network.busy" @click="network.togglePause">{{ network.paused ? t('继续观测') : t('暂停观测') }}</button><button v-else class="observer-button primary" @click="network.goLive">{{ t('返回实时') }}</button>
    </section>

    <div v-if="layout === 'gps'" class="gps-summary" data-test="gps-summary"><strong>⌖ {{ t('GPS 布局') }}</strong><span>{{ t('按有效经纬度等比例排列 · 未定位或定位过期的成员仅保留在列表') }}</span><span class="num">{{ gpsCount }} / {{ network.displaySnapshot?.nodes.filter(n => n.role !== 'gateway' || linkFilter !== 'wifi').length ?? 0 }} GPS</span></div>
    <div v-if="network.status === 'disabled' && !cloudMode" class="network-message" role="status"><strong>{{ workspace === 'mock' ? t('独立模拟服务尚未启用') : t('网络数据服务尚未启用') }}</strong><p>{{ workspace === 'mock' ? t('请使用独立演示启动器；真实工作区不会启动或回退到模拟数据。') : t('先选择服务器或本地网关，检查地址后连接。此页面不会载入演示数据。') }}</p></div>
    <div v-if="network.error" class="network-error" role="alert"><div><strong>{{ t('无法更新网络观测') }}</strong><span>{{ errorHint }}</span><code>{{ network.error }}</code></div><button v-if="network.mode === 'live'" @click="network.retry">{{ t('重试读取') }}</button></div>

    <section class="metrics" :aria-label="t('网络概览')">
      <div class="metric"><div class="metric-label"><span>{{ t('近期报告节点') }}</span><span class="metric-icon">◉</span></div><strong class="num">{{ cloudMode && cloudInterrupted ? '—' : network.recent }}<small>/ {{ network.displaySnapshot?.nodes.filter(n => n.role !== 'gateway').length ?? 0 }}</small></strong><span class="metric-hint">{{ t('不含接收网关 · 依报告年龄判断') }}</span></div>
      <div class="metric"><div class="metric-label"><span>{{ t('采样方向') }}</span><span class="metric-icon">⇄</span></div><strong class="num">{{ network.displaySnapshot?.links.filter(e => e.kind === 'wifi').length ?? 0 }}<small>{{ cloudMode ? t('上报') : 'ESP-NOW' }}</small></strong><span class="metric-hint">{{ t('发送方 → 报告者，不推断完整路径') }}</span></div>
      <div class="metric"><div class="metric-label"><span>{{ t('最久报告年龄') }}</span><span class="metric-icon">◷</span></div><strong class="num">{{ ageText(maxAge) }}</strong><span class="metric-hint">{{ t('超过有效期即标为过期') }}</span></div>
      <div class="metric"><div class="metric-label"><span>{{ t('有效定位') }}</span><span class="metric-icon">⌖</span></div><strong class="num">{{ gpsCount }}<small>GPS</small></strong><span class="metric-hint">{{ t('缺失或过期的位置不投到地图') }}</span></div>
    </section>

    <NetworkAlerts v-if="network.snapshot && !cloudMode" :snapshot="network.snapshot" :now="network.now" :interrupted="network.interrupted" :paused="network.paused" :replay="network.mode === 'replay'" @select="choose" />

    <div class="observation-grid">
      <aside class="node-panel">
        <div class="panel-title"><h2>{{ t('网络成员') }}</h2><span class="count num">{{ nodes.length }}</span></div>
        <div class="node-filters"><input v-model="search" type="search" :placeholder="t('搜索 NODE、标签或 MAC')" :aria-label="t('搜索网络成员')"><select v-model="filter" :aria-label="t('节点状态筛选')"><option value="all">{{ t('全部观测状态') }}</option><option value="recent">{{ t('近期报告') }}</option><option value="stale">{{ t('报告超时') }}</option><option value="unknown">{{ t('从未观测') }}</option><option value="interrupted">{{ t('观测中断') }}</option></select></div>
        <div class="node-list"><button v-for="n in nodes" :key="n.id" class="node-row" :class="{ selected: selected === n.id }" :aria-pressed="selected === n.id" :data-list-node="n.id" @click="choose(n.id)"><span class="role-icon" :class="[n.role, n.tag]">{{ n.role === 'gateway' ? '▥' : n.tag === 'drone' ? '✣' : n.tag === 'robot' ? '▱' : '◇' }}</span><span class="node-identity"><strong>{{ labelOf(n.id) }} <em v-if="n.role !== 'gateway' && n.tag !== 'node'" class="node-tag">{{ tagLabel(n.tag ?? 'node') }}</em></strong><span class="node-state" :class="network.snapshot && nodeState(n, network.snapshot, network.now, network.interrupted)"><i />{{ network.snapshot ? (cloudMode && cloudInterrupted ? t('当前状态未知') : stateLabel(nodeState(n, network.snapshot, network.now, network.interrupted))) : '—' }}</span></span><span class="row-chevron">›</span></button><p v-if="!nodes.length" class="list-empty">{{ search ? t('没有匹配的节点') : t('暂无节点报告') }}</p></div>
        <div class="node-footnote">{{ t('未定位成员仍保留在列表中。') }}</div>
      </aside>

      <NetworkTopology v-if="network.displaySnapshot" :snapshot="network.displaySnapshot" :namespace="network.connectionKey" :demo="workspace === 'mock'" :now="network.now" :interrupted="network.interrupted" :selected="selected" :selected-link="selectedLink" :layout="layout" :link-filter="linkFilter" :frame="topologyFrame" :historical="cloudMode && cloudInterrupted" :transmission="transmission" @select="choose" @link="chooseLink" />
      <section v-else class="topology-placeholder"><div class="placeholder-symbol">⌁</div><strong>{{ network.status === 'disabled' ? t('等待配置数据服务') : t('正在读取网络快照') }}</strong><span>{{ t('没有有效报告前，不预填节点或链路。') }}</span></section>

      <aside class="inspector">
        <div class="panel-title"><h2>{{ edge ? t('方向详情') : t('节点详情') }}</h2><span class="detail-dot" /></div>
        <template v-if="edge && network.snapshot"><div class="inspector-identity"><span class="detail-overline">LINK INSPECTOR</span><h3>{{ labelOf(edge.from) }} <span>→</span> {{ labelOf(edge.to) }}</h3><span class="type-chip">{{ edge.kind === 'lora' ? t('LoRa 上行') : cloudMode ? t('上报') : t('Wi-Fi / ESP-NOW 采样') }}</span></div><dl class="detail-list"><div><dt>{{ t('来源性质') }}</dt><dd>{{ network.snapshot.provenance === 'synthetic' ? t('合成样本') : t('观测样本') }}</dd></div><div><dt>{{ t('采样状态') }}</dt><dd class="link-evidence-state" data-test="link-evidence-state">{{ cloudMode && cloudInterrupted ? t('历史上报 · 当前状态未知') : linkEvidenceLabel(edge, network.snapshot, network.now, network.interrupted) }}</dd></div><div><dt>{{ t('上报关系') }}</dt><dd>{{ reportedLinkLabel(edge) }}</dd></div><div><dt>{{ t('链路有效期') }}</dt><dd data-test="link-validity">{{ edge.validForMs === null ? t('未提供') : ageText(edge.validForMs) }}</dd></div><div><dt>RSSI</dt><dd class="num">{{ edge.rssiDbm ?? '—' }}<small v-if="edge.rssiDbm !== null"> dBm</small></dd></div><div><dt>SNR</dt><dd class="num">{{ edge.snrDb ?? '—' }}<small v-if="edge.snrDb !== null"> dB</small></dd></div><div><dt>{{ t('信道') }}</dt><dd class="num">{{ edge.channel ?? '—' }}</dd></div><div><dt>{{ t('样本年龄') }}</dt><dd class="num">{{ ageText(edge.sampledAt === null ? null : network.now - edge.sampledAt) }}</dd></div></dl><p class="evidence-note">{{ edge.kind === 'lora' ? t('此方向是节点到网关的 LoRa 接收，不能当作板间 Wi-Fi 信号质量。') : t('此方向来自采样报告，不证明现在仍可通信，也不代表端到端交付。') }}</p><p v-if="edge.validForMs === null" class="evidence-note" data-test="unknown-validity-note">{{ t('源未提供链路有效期；近期不等于仍然有效，未知也不等于已经过期。') }}</p><button class="back-to-node" @click="selectedLink = ''">{{ t('返回节点详情') }}</button></template>
        <template v-else-if="node && network.snapshot"><div class="inspector-identity"><span class="detail-overline">NODE INSPECTOR</span><h3>{{ labelOf(node.id) }}</h3><span class="type-chip">{{ node.role === 'gateway' ? roleLabel(node.role) : tagLabel(node.tag ?? 'node') }}</span></div><div v-if="node.role !== 'gateway' && !cloudMode" class="tag-editor"><label for="network-node-tag">{{ t('NODE 类型标签') }}</label><select id="network-node-tag" :value="node.tag ?? 'node'" @change="network.setTag(node.id, ($event.target as HTMLSelectElement).value as NodeTag)"><option value="node">NODE</option><option value="drone">{{ t('标签：无人机') }}</option><option value="robot">{{ t('标签：机器人') }}</option></select><small>{{ t('仅本浏览器保存，不改变节点身份或绑定飞控。') }}</small></div><dl class="detail-list"><div><dt>{{ t('观测状态') }}</dt><dd>{{ cloudMode && cloudInterrupted ? t('当前状态未知') : stateLabel(nodeState(node, network.snapshot, network.now, network.interrupted)) }}</dd></div><div><dt>{{ t('报告年龄') }}</dt><dd class="num">{{ ageText(node.reportedAt === null ? null : network.now - node.reportedAt) }}</dd></div><div><dt>{{ t('电量') }}</dt><dd class="num">{{ node.batteryPercent ?? '—' }}{{ node.batteryPercent === null ? '' : '%' }}</dd></div><div><dt>{{ t('关联设备') }}</dt><dd class="binding">{{ node.binding?.id ?? t('未绑定') }}</dd></div><div><dt>RSSI / SNR</dt><dd class="num">{{ node.radio.rssiDbm ?? '—' }} / {{ node.radio.snrDb ?? '—' }}</dd></div><div><dt>{{ t('接收信道') }}</dt><dd class="num">{{ node.radio.channel ?? '—' }}</dd></div><div><dt>{{ t('频率') }}</dt><dd class="num">{{ node.radio.frequencyHz ? (node.radio.frequencyHz / 1e6).toFixed(3) + ' MHz' : '—' }}</dd></div></dl><div class="position-block"><span class="detail-overline">{{ t('位置来源') }}</span><template v-if="node.position"><strong class="num">{{ node.position.lat.toFixed(6) }}, {{ node.position.lon.toFixed(6) }}</strong><small>{{ node.position.source }} · {{ hasPosition(node, network.now, network.snapshot.reportTimeoutMs) ? t('有效定位') : t('定位过期') }}</small></template><span v-else>{{ t('未提供 GPS，不补造位置。') }}</span></div><div class="related-links"><span class="detail-overline">{{ t('相关方向') }} / {{ nodeLinks.length }}</span><button v-for="e in nodeLinks.slice(0, 6)" :key="e.id" @click="chooseLink(e.id)"><span>{{ labelOf(e.from) }} → {{ labelOf(e.to) }}</span><small>{{ e.kind.toUpperCase() }}</small></button></div></template>
        <p v-else class="list-empty">{{ t('选择节点或方向，查看原始观测依据。') }}</p>
      </aside>
    </div>

    <PacketLab v-if="workspace === 'real' && network.displaySnapshot && network.configuration.mode === 'gateway'" :snapshot="network.displaySnapshot" :now="network.now" :selected="selected" :disabled="network.mode !== 'live' || network.status !== 'online'" @track="trackTransmission" />
    <NetworkRelations v-if="network.displaySnapshot" :snapshot="network.displaySnapshot" :selected="selected" :selected-link="selectedLink" :now="network.now" :interrupted="network.interrupted" :link-filter="linkFilter" :frame="topologyFrame" :historical="cloudMode && cloudInterrupted" @link="chooseLink" />
    <NetworkEngineering v-if="workspace === 'real' && network.configuration.mode === 'gateway'" :key="network.connectionKey" />

    <section v-if="!cloudMode" class="network-history">
      <div class="history-heading"><div><span class="kicker">OBSERVATION TIMELINE</span><h2>{{ t('观测记录与回放') }}</h2></div><div class="history-actions"><select v-model="linkFilter" :aria-label="t('连线类型')"><option value="all">{{ t('全部连线') }}</option><option value="wifi">Wi-Fi / ESP-NOW</option><option value="lora">LoRa</option></select><button :disabled="!network.capabilities?.recording || network.mode !== 'live' || network.busy || (network.observationLayer !== 'lora' && !network.recording)" :class="{ recording: network.recording }" @click="network.toggleRecording"><i />{{ network.recording ? t('结束记录') : t('开始记录') }}</button><select v-model="replayId" :aria-label="t('选择网络记录')" @focus="network.loadSessions"><option value="">{{ t('选择网络记录') }}</option><option v-for="session in network.sessions" :key="session.id" :value="session.id">{{ session.label }} · {{ session.frames }} {{ t('帧') }}</option></select><button :disabled="!replayId || network.busy || !!network.recording" @click="network.openReplay(replayId)">{{ t('载入回放') }}</button></div></div>
      <p v-if="network.capabilities?.engineering" class="recording-note">{{ t('SQLite 持久记录仅保存 LoRa 拓扑，不含 IP/Agent 原包时间线。关闭浏览器不会结束录制；每页最多 25 帧，保留原采集时间，不给历史套用当前清单。') }}</p>
      <p v-if="network.capabilities?.mock" class="recording-note">{{ t('临时记录仅存内存，重启清空；每次最多 600 帧，结束记录后可载入回放。') }}</p>
      <div v-if="network.mode === 'replay' && network.replay" class="replay-controls" data-test="network-replay"><button class="play-button" :aria-label="network.playing ? t('暂停回放') : t('播放回放')" @click="network.play">{{ network.playing ? 'Ⅱ' : '▶' }}</button><input type="range" min="0" :max="network.replayTotal - 1" :disabled="network.busy" :value="network.frame" :aria-label="t('回放进度')" @input="network.seek(Number(($event.target as HTMLInputElement).value))"><span class="num">{{ network.frame + 1 }} / {{ network.replayTotal }}</span><select :value="network.speed" :aria-label="t('回放倍速')" @change="network.setSpeed(Number(($event.target as HTMLSelectElement).value))"><option :value="1">1×</option><option :value="2">2×</option><option :value="4">4×</option></select><span class="replay-badge">{{ t('历史快照，不发送任何无线数据') }}</span></div>
      <div class="event-strip"><div v-for="event in [...(network.displaySnapshot?.events ?? [])].reverse().slice(0, 6)" :key="event.id" class="event-item"><time class="num">{{ timeText(event.at) }}</time><span class="event-marker" :class="event.kind" /><div><strong>{{ eventLabel(event.code) }}</strong><small>{{ event.nodeId ? labelOf(event.nodeId) : network.displaySnapshot?.receiver.label }}</small></div></div><span v-if="!network.displaySnapshot?.events.length" class="no-events">{{ t('尚无观测事件') }}</span></div>
    </section>
  </div>
</template>

<style scoped>
.connection-panel{border:1px solid var(--border);border-left:3px solid var(--accent);border-radius:7px;background:var(--panel);padding:14px 16px;margin-bottom:18px;font-size:12px}.source-identity{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}.source-identity strong{color:var(--accent);font-size:12px}.source-kind{color:var(--text-dim);padding:2px 6px;border:1px solid var(--border);border-radius:3px}.source-identity code{font:11px var(--font-num);overflow-wrap:anywhere;color:var(--text-dim)}.provenance-chip{margin-left:auto;color:var(--text-dim);font-size:10px}.provenance-chip.unverified{color:var(--warn)}.connection-form{display:flex;align-items:flex-end;gap:9px;flex-wrap:wrap}.connection-modes{display:flex;border:1px solid var(--border);border-radius:5px;overflow:hidden}.connection-form button{border:1px solid var(--border);background:var(--panel-2);color:var(--text);border-radius:5px;min-height:34px;padding:7px 12px;cursor:pointer;font-size:11px}.connection-modes button{border:0;border-radius:0}.connection-modes button[aria-pressed=true]{background:color-mix(in srgb,var(--accent) 18%,var(--panel-2));color:var(--accent)}.endpoint-input{display:flex;flex-direction:column;gap:5px;flex:1;min-width:190px;color:var(--text-dim);font-size:10px}.endpoint-input input{width:100%;min-height:34px;padding:8px 10px;background:var(--panel-2);border:1px solid var(--border);border-radius:5px;color:var(--text);font:11px var(--font-num);box-sizing:border-box}.connection-form .connect-button{background:var(--accent);color:var(--bg);border-color:var(--accent);font-weight:600}.connection-form button:disabled{opacity:.4;cursor:default}.connection-note{font-size:10px;color:var(--text-dim);line-height:1.6;margin:9px 0 0}.gps-summary{display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding:9px 12px;margin:-5px 0 16px;border:1px solid color-mix(in srgb,var(--accent) 25%,var(--border));border-radius:5px;color:var(--text-dim);font-size:10px;background:color-mix(in srgb,var(--accent) 4%,var(--bg))}.gps-summary strong{color:var(--accent);font-size:11px}.gps-summary .num{margin-left:auto}.node-tag{font-style:normal;font-size:9px;color:var(--accent);font-weight:400}.tag-editor{display:flex;flex-direction:column;gap:7px;margin-bottom:15px;font-size:11px}.tag-editor small{color:var(--text-dim);font-size:10px;line-height:1.5}.tag-editor select{width:100%}@media(max-width:700px){.connection-panel{padding:12px}.endpoint-input{flex-basis:100%}.provenance-chip{margin-left:0}.connection-form{gap:8px}.connection-form select{max-width:200px}.source-identity{gap:7px}.gps-summary{gap:7px}.gps-summary>span:not(.num){flex-basis:100%;order:3}.gps-summary .num{margin-left:auto}}
.network-workspace{height:100%;overflow:auto;padding:26px 30px 16px;--network-teal:#42b9b0;scrollbar-gutter:stable}.workspace-heading{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:20px}.kicker{font:10px var(--font-num);letter-spacing:2px;color:var(--text-dim)}.signal-bars{color:var(--network-teal);letter-spacing:1px;margin-right:8px}h1{display:flex;gap:16px;align-items:center;margin:8px 0 7px;font-size:25px;letter-spacing:-.4px}.version{border-left:1px solid var(--border);padding-left:16px;font:10px var(--font-num);color:var(--text-dim);letter-spacing:1px}.workspace-heading p{font-size:12px;margin:0;color:var(--text-dim)}.workspace-status{text-align:right;display:flex;align-items:flex-end;flex-direction:column;gap:9px;font-size:11px}.connection-state{display:flex;align-items:center;gap:7px}.connection-state i,.workspace-footer i{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--ok)}.connection-state.warning{color:var(--warn)}.connection-state.warning i{background:var(--warn)}.connection-state.neutral i{background:var(--text-dim)}.observation-clock{color:var(--text-dim);font-size:10px}.simulation-banner{display:flex;gap:12px;align-items:center;border:1px solid color-mix(in srgb,var(--warn) 27%,var(--border));background:color-mix(in srgb,var(--warn) 6%,var(--panel));border-radius:7px;padding:10px 14px;color:var(--text-dim);font-size:11px;margin-bottom:17px;line-height:1.6}.simulation-badge{flex:none;border-radius:4px;background:color-mix(in srgb,var(--warn) 14%,transparent);padding:2px 7px;color:var(--warn);font-weight:600}.simulation-end{margin-left:auto;font:9px var(--font-num);color:var(--warn);letter-spacing:1px;white-space:nowrap}.network-toolbar{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:18px}.toolbar-group{display:flex;align-items:center;gap:9px}.toolbar-label,.scenario-control label{font-size:11px;color:var(--text-dim)}select,input,button{font:inherit}select{background:var(--panel);border:1px solid var(--border);border-radius:6px;color:var(--text);padding:7px 10px;font-size:11px;max-width:230px;min-height:32px}button{cursor:pointer}button:disabled,select:disabled{opacity:.45;cursor:not-allowed}button:focus-visible,select:focus-visible,input:focus-visible{outline:2px solid var(--accent);outline-offset:3px}.toolbar-divider{height:22px;border-left:1px solid var(--border)}.segmented{display:flex;background:var(--panel);border:1px solid var(--border);border-radius:6px;padding:3px}.segmented button{border:0;color:var(--text-dim);background:transparent;padding:6px 12px;border-radius:4px;font-size:11px}.segmented button.active{background:var(--panel-3);color:var(--text)}.scenario-control{display:flex;align-items:center;gap:8px;margin-left:auto}.observer-button{border:1px solid var(--border);background:var(--panel);color:var(--text);border-radius:6px;padding:8px 12px;font-size:11px}.primary{color:var(--accent);border-color:var(--accent)}.network-message,.network-error{padding:20px;background:var(--panel);border:1px solid var(--border);border-radius:8px;margin-bottom:16px;font-size:12px;line-height:1.8}.network-message p{color:var(--text-dim)}.network-message code{font-size:11px;color:var(--accent)}.network-error{border-color:var(--warn);display:flex;justify-content:space-between;gap:12px}.network-error span,.network-error code{display:block;color:var(--text-dim);font-size:11px}.network-error button{align-self:center;padding:7px;background:var(--panel-2);color:var(--text);border:1px solid var(--border);border-radius:5px}.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin-bottom:20px}.metric{padding:16px 18px;background:var(--panel);border:1px solid var(--border);border-radius:8px}.metric-label{display:flex;align-items:center;justify-content:space-between;font-size:11px;color:var(--text-dim)}.metric-icon{color:var(--network-teal);font-size:16px}.metric>strong{display:block;font-size:27px;font-weight:500;letter-spacing:-1px;margin:12px 0 9px}.metric strong small{font-size:11px;color:var(--text-dim);font-weight:400;letter-spacing:0;margin-left:9px}.metric-hint{font-size:10px;color:var(--text-dim)}.observation-grid{display:grid;grid-template-columns:225px minmax(320px,1fr) 260px;gap:16px;height:720px;min-height:450px}.node-panel,.inspector{background:var(--panel);border:1px solid var(--border);border-radius:var(--r-panel);min-height:0;overflow:hidden;display:flex;flex-direction:column}.panel-title{padding:18px 16px 14px;display:flex;justify-content:space-between;align-items:center}.panel-title h2{font-size:13px}.count{padding:2px 7px;background:var(--panel-3);border-radius:4px;color:var(--text-dim);font-size:10px}.node-filters{padding:0 12px 13px;display:flex;flex-direction:column;gap:8px;border-bottom:1px solid var(--border)}.node-filters input{width:100%;background:var(--bg);border:1px solid var(--border);border-radius:5px;color:var(--text);padding:9px;font-size:11px}.node-filters select{max-width:none;font-size:10px}.node-list{overflow:auto;flex:1;padding:5px 0}.node-row{border:0;border-left:2px solid transparent;background:transparent;width:100%;color:var(--text);display:flex;align-items:center;gap:10px;text-align:left;padding:13px 12px}.node-row:hover{background:var(--panel-2)}.node-row.selected{background:color-mix(in srgb,var(--accent) 8%,var(--panel));border-left-color:var(--accent)}.role-icon{width:30px;height:32px;display:flex;align-items:center;justify-content:center;border:1px solid var(--border);border-radius:7px;color:var(--accent);background:var(--panel-2);font-size:20px;flex:none}.role-icon.gateway{color:var(--network-teal)}.role-icon.robot{color:var(--dog-s10)}.node-identity{display:flex;flex-direction:column;gap:5px;min-width:0}.node-identity strong{font-size:12px;font-weight:500}.node-identity small{font-size:9px;color:var(--text-dim);text-overflow:ellipsis;overflow:hidden}.node-state{display:flex;align-items:center;gap:5px;font-size:9px;color:var(--text-dim)}.node-state i{width:4px;height:4px;border-radius:50%;background:var(--text-dim)}.node-state.recent i{background:var(--ok)}.node-state.stale i{background:var(--warn)}.row-chevron{color:var(--text-dim);margin-left:auto}.node-footnote{padding:11px 13px;border-top:1px solid var(--border);font-size:9px;line-height:1.6;color:var(--text-dim)}.list-empty{padding:20px 16px;color:var(--text-dim);font-size:11px;line-height:1.8}.topology-placeholder{border:1px solid var(--border);border-radius:10px;background:var(--panel);display:flex;align-items:center;justify-content:center;flex-direction:column;gap:12px;color:var(--text-dim);font-size:12px}.placeholder-symbol{font-size:52px;color:var(--accent);font-weight:300}.topology-placeholder strong{color:var(--text);font-size:15px}.detail-dot{width:5px;height:5px;border-radius:50%;background:var(--accent)}.inspector{overflow:auto}.inspector-identity{padding:5px 17px 18px;border-bottom:1px solid var(--border)}.detail-overline{display:block;font:9px var(--font-num);letter-spacing:1px;color:var(--text-dim)}.inspector-identity h3{font-size:18px;margin:10px 0;line-height:1.5;word-break:break-word}.inspector-identity h3 span{color:var(--accent)}.type-chip{display:inline-block;font-size:10px;color:var(--accent);padding:3px 7px;border-radius:4px;background:color-mix(in srgb,var(--accent) 9%,transparent)}.inspector-identity code{display:block;font-size:10px;color:var(--text-dim);margin-top:11px;word-break:break-all}.detail-list{margin:0;padding:11px 17px}.detail-list>div{display:flex;justify-content:space-between;align-items:baseline;gap:8px;padding:9px 0;font-size:11px}.detail-list dt{color:var(--text-dim);flex:none}.detail-list dd{margin:0;text-align:right;word-break:break-word}.detail-list dd small{color:var(--text-dim);font-size:9px}.binding{font-size:9px}.position-block{margin:0 17px 16px;padding:13px 0;border-top:1px solid var(--border);display:flex;flex-direction:column;gap:9px;font-size:10px;color:var(--text-dim)}.position-block strong{font-size:10px;color:var(--text);font-weight:400}.position-block small{font-size:9px}.related-links{padding:0 17px 15px}.related-links>span{margin-bottom:8px}.related-links button{display:flex;justify-content:space-between;align-items:center;width:100%;gap:8px;border:0;border-top:1px solid var(--border);background:transparent;color:var(--text);font-size:10px;text-align:left;padding:10px 0}.related-links small{font:8px var(--font-num);color:var(--text-dim)}.evidence-note{margin:4px 17px;padding:12px;background:var(--panel-2);font-size:10px;color:var(--text-dim);line-height:1.9;border-radius:5px}.back-to-node{margin:14px 17px;background:transparent;border:1px solid var(--border);color:var(--text);font-size:11px;padding:8px;border-radius:5px}.network-history{margin-top:18px;background:var(--panel);border:1px solid var(--border);border-radius:9px;padding:18px 20px}.history-heading{display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap}.history-heading h2{font-size:14px;margin-top:6px}.history-heading .kicker{font-size:8px}.history-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.history-actions select{max-width:220px}.history-actions button{border:1px solid var(--border);background:var(--panel-2);color:var(--text);padding:8px 10px;font-size:10px;border-radius:5px}.history-actions button i{display:inline-block;width:5px;height:5px;border-radius:50%;background:var(--danger);margin-right:5px}.history-actions button.recording{border-color:var(--danger);color:var(--danger)}.recording-note{font-size:10px;color:var(--text-dim);margin:13px 0 0}.event-strip{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:12px;margin-top:22px}.event-item{display:flex;align-items:flex-start;gap:8px;font-size:10px;min-width:0}.event-item time{font-size:9px;color:var(--text-dim);padding-top:2px}.event-marker{width:5px;height:5px;margin-top:5px;border-radius:50%;background:var(--accent);flex:none}.event-marker.link{background:var(--dog-s10)}.event-marker.receiver{background:var(--warn)}.event-item strong{font-size:10px;font-weight:400;display:block}.event-item small{display:block;color:var(--text-dim);font-size:9px;margin-top:5px}.no-events{font-size:11px;color:var(--text-dim)}.replay-controls{display:flex;align-items:center;gap:12px;padding:16px 0 0;font-size:10px}.replay-controls input{flex:1;accent-color:var(--accent);min-width:50px}.play-button{width:32px;height:30px;border:1px solid var(--border);background:var(--panel-2);color:var(--accent);border-radius:5px}.replay-badge{color:var(--warn);font-size:10px}.workspace-footer{display:flex;justify-content:space-between;gap:12px;margin-top:15px;color:var(--text-dim);font-size:9px;line-height:1.8}.workspace-footer i{width:4px;height:4px;margin-right:5px;background:var(--network-teal)}
@media(min-width:1800px){.network-workspace{padding:30px 42px}.observation-grid{height:760px;grid-template-columns:250px minmax(400px,1fr) 290px}}@media(max-width:1250px){.network-workspace{padding:20px 18px}.observation-grid{grid-template-columns:195px minmax(300px,1fr) 225px;gap:10px}.metric{padding:13px}.metric-hint{font-size:9px}.scenario-control{margin-left:0}.event-strip{grid-template-columns:repeat(3,1fr);row-gap:18px}.history-actions select{max-width:165px}}@media(max-width:980px){.observation-grid{grid-template-columns:190px minmax(300px,1fr);height:auto}.observation-grid>:nth-child(2){min-height:480px}.inspector{grid-column:1/-1;display:grid;grid-template-columns:1fr 1fr;max-height:400px}.inspector .panel-title{grid-column:1/-1}.inspector-identity{border-bottom:0}.detail-list{grid-column:2;grid-row:2/5}.node-panel{max-height:500px}.metrics{gap:8px}.metric-hint{display:none}.metric>strong{font-size:23px}.workspace-status{max-width:220px}.simulation-end{display:none}}@media(max-width:640px){.network-workspace{padding:18px 12px}.workspace-heading{align-items:flex-start}h1{font-size:21px}.version,.workspace-heading p,.observation-clock{display:none}.workspace-status{font-size:10px;max-width:130px;padding-top:20px}.simulation-banner{align-items:flex-start;font-size:10px;gap:8px}.metrics{grid-template-columns:repeat(2,1fr);margin-bottom:12px}.metric>strong{margin:8px 0 0}.observation-grid{grid-template-columns:1fr;gap:12px}.node-panel{grid-row:2;max-height:300px}.observation-grid>:nth-child(2){grid-row:1;min-height:430px}.inspector{grid-column:auto;display:flex;max-height:none}.toolbar-divider{display:none}.network-toolbar{gap:10px}.segmented button{padding:6px 9px}.scenario-control{order:3}.observer-button{margin-left:auto}.network-history{padding:14px}.event-strip{grid-template-columns:repeat(2,1fr)}.history-actions{gap:6px}.replay-badge{display:none}.workspace-footer{flex-direction:column;gap:4px}.toolbar-group select{max-width:175px}}
.network-workspace .link-evidence-state{max-width:175px;white-space:normal;overflow-wrap:anywhere;font-size:12px;line-height:1.6}
</style>

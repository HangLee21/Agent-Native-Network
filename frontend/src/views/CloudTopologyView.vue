<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { t } from '@/i18n'
import NetworkTopology from '@/components/network/NetworkTopology.vue'
import NetworkRelations from '@/components/network/NetworkRelations.vue'
import { CloudHttpError, fetchCloudTopology, parseCloudTopology, validCloudSite, lastReportedFrame, type CloudView } from '@/network/cloud-topology'
import { hasPosition, nodeState, observedSnapshot } from '@/network/model'
import { ageText, stateLabel } from '@/network/presentation'

const route = useRoute()
const site = ref(typeof route.query.site === 'string' ? route.query.site : '')
const connectedSite = ref(''), result = ref<CloudView | null>(null), receivedAt = ref(0), now = ref(Date.now())
const state = ref<'idle' | 'loading' | 'ok' | 'missing' | 'unauthorized' | 'forbidden' | 'error'>('idle')
const selected = ref(''), selectedLink = ref('')
let timer: ReturnType<typeof setTimeout> | undefined, clock: ReturnType<typeof setInterval> | undefined, controller: AbortController | undefined, generation = 0
const displaySnapshot = computed(() => result.value ? observedSnapshot(result.value.snapshot) : null)
const currentNow = computed(() => result.value ? result.value.snapshot.observedAt + Math.max(0, now.value - receivedAt.value) : now.value)
const stale = computed(() => !!result.value && (result.value.freshness !== 'recent' || result.value.cursor.residence + Math.max(0, now.value - receivedAt.value) >= 35000 || result.value.serverNow - result.value.capturedAt + Math.max(0, now.value - receivedAt.value) >= 35000))
const interrupted = computed(() => state.value !== 'ok' || stale.value || result.value?.snapshot.receiver.state === 'unavailable')
const historicalFrame = computed(() => interrupted.value && result.value ? lastReportedFrame(result.value.snapshot) : undefined)
const shownNodes = computed(() => {
  if (!result.value) return []
  if (!interrupted.value) return displaySnapshot.value?.nodes ?? []
  const mentioned = new Set(historicalFrame.value?.edges.flatMap(e => [e.from, e.to]) ?? [])
  return result.value.snapshot.nodes.filter(n => n.role === 'gateway' || n.directReport === true || n.reportedAt !== null || mentioned.has(n.id))
})
const selectedNode = computed(() => shownNodes.value.find(n => n.id === selected.value) ?? null)
const historicalPositions = computed<Record<string, { x: number; y: number }>>(() => {
  const nodes = shownNodes.value, radius = nodes.length > 10 ? 190 : 155
  return Object.fromEntries(nodes.map((n, index) => { const a = -Math.PI / 2 + 2 * Math.PI * index / Math.max(nodes.length, 1); return [n.id, { x: 450 + radius * Math.cos(a), y: 250 + radius * Math.sin(a) }] }))
})
const mentionedOnly = (node: { role: string; directReport?: boolean; reportedAt: number | null }) => node.role !== 'gateway' && node.directReport !== true && node.reportedAt === null

const cloudRecentlyReceived = computed(() => !!result.value && result.value.serverNow >= result.value.serverReceivedAt && result.value.cursor.residence + Math.max(0, now.value - receivedAt.value) < 35000)
const statusText = computed(() => state.value === 'idle' ? t('请输入站点编号') : state.value === 'loading' ? t('正在读取云端拓扑') : state.value === 'unauthorized' ? t('需要登录后查看现场拓扑') : state.value === 'forbidden' ? t('无权查看该站点') : state.value === 'missing' ? t('站点尚无快照或读取接口不存在') : state.value === 'error' ? t('云端连接中断或响应无效') : result.value?.sessionState === 'pending' ? t('发布会话已切换，等待新采集；当前显示旧快照') : result.value?.sessionState === 'unknown' ? t('发布会话状态未确认，当前显示历史快照') : stale.value ? (cloudRecentlyReceived.value ? t('云端近期收到快照，现场时间和当前连通性未知') : t('云端快照已旧，现场时间和当前连通性未知')) : result.value?.snapshot.receiver.state === 'unavailable' ? t('现场接收器状态不可用') : result.value?.snapshot.receiver.state === 'waiting' ? t('网关有报告，等待节点上报') : t('云端近期收到拓扑快照'))
function stop() { generation++; if (timer) clearTimeout(timer); controller?.abort(); controller = undefined }
async function refresh(ticket: number) {
  if (ticket !== generation || !connectedSite.value) return
  const request = new AbortController(); controller = request
  const timeout = setTimeout(() => request.abort(), 6000)
  try {
    const raw = await fetchCloudTopology(connectedSite.value, request.signal)
    if (ticket !== generation) return
    const at = Date.now(), value = parseCloudTopology(raw, connectedSite.value, at, result.value?.cursor)
    result.value = value; receivedAt.value = at; now.value = at; state.value = 'ok'
  } catch (error) {
    if (ticket !== generation) return
    state.value = error instanceof CloudHttpError ? error.status === 401 ? 'unauthorized' : error.status === 403 ? 'forbidden' : error.status === 404 ? 'missing' : 'error' : 'error'
    if (state.value === 'unauthorized' || state.value === 'forbidden' || state.value === 'missing') { result.value = null; selected.value = ''; selectedLink.value = '' }
  } finally {
    clearTimeout(timeout)
    if (ticket === generation) { controller = undefined; timer = setTimeout(() => void refresh(ticket), 3000) }
  }
}
function connect() {
  stop(); result.value = null; selected.value = ''; selectedLink.value = ''; receivedAt.value = 0
  const value = site.value
  if (!validCloudSite(value)) { connectedSite.value = ''; state.value = 'idle'; return }
  connectedSite.value = value; state.value = 'loading'; void refresh(generation)
}
onMounted(() => { clock = setInterval(() => { now.value = Date.now() }, 1000); if (validCloudSite(site.value)) connect() })
onBeforeUnmount(() => { stop(); if (clock) clearInterval(clock) })
</script>
<template>
  <main class="cloud-page" data-test="cloud-topology-page">
    <header><div><p class="eyebrow">CLOUD · READ ONLY</p><h1>{{ t('远程现场拓扑') }}</h1><p>{{ t('只读查看现场上报；不提供设备控制。') }}</p></div></header>
    <form class="cloud-controls" @submit.prevent="connect"><label>{{ t('站点编号') }} <input v-model="site" maxlength="128" autocomplete="off" data-test="cloud-site" /></label><button type="submit" :disabled="!validCloudSite(site)" data-test="cloud-connect">{{ t('查看站点') }}</button><span role="status" data-test="cloud-status">{{ statusText }}</span></form>
    <p class="notice">{{ t('现场时钟和上传延迟未核实；近期报告不代表当前无线连通。') }}</p>
    <p v-if="result && interrupted" class="history-note" data-test="cloud-history-note">{{ t('下图为最近上报的历史采样，不表示当前连通。') }}</p>
    <p v-if="result" class="notice" data-test="cloud-times">{{ t('现场采集') }}：{{ new Date(result.capturedAt).toLocaleString() }} · {{ t('云端接收') }}：{{ new Date(result.serverReceivedAt).toLocaleString() }} · {{ t('云端驻留至少') }} {{ ageText(result.cursor.residence + Math.max(0, now - receivedAt)) }}</p>
    <p v-if="result && result.capturedGatewayObserved !== null" class="notice" data-test="captured-gateway">{{ t('采样时网关心跳') }}：{{ result.capturedGatewayObserved ? t('有记录（历史）') : t('未确认（历史）') }}</p>
    <div v-if="result && displaySnapshot" class="cloud-grid">
      <section class="members"><h2>{{ t('节点报告') }}</h2><button v-for="node in shownNodes" :key="node.id" type="button" class="member" :class="{ selected: selected === node.id }" @click="selected = node.id; selectedLink = ''"><strong>{{ node.label }}</strong><span>{{ mentionedOnly(node) ? t('仅邻居提及') : stateLabel(nodeState(node, displaySnapshot, currentNow, interrupted)) }}</span></button><p v-if="!shownNodes.length">{{ t('尚无节点报告') }}</p></section>
      <section v-if="interrupted" class="history-graph" data-test="historical-graph" :aria-label="t('最近上报的历史关系')">
        <h2>{{ t('最近上报的历史关系') }}</h2>
        <p>{{ t('虚线是历史上报；采样时间或当前连通性可能未知。') }}</p>
        <svg viewBox="0 0 900 500" role="img" :aria-label="t('最近上报的历史关系')">
          <g v-for="edge in historicalFrame?.edges ?? []" :key="edge.id" class="history-edge" data-test="historical-edge"><line :x1="historicalPositions[edge.from]?.x" :y1="historicalPositions[edge.from]?.y" :x2="historicalPositions[edge.to]?.x" :y2="historicalPositions[edge.to]?.y" /></g>
          <g v-for="node in shownNodes" :key="node.id" class="history-node" :transform="`translate(${historicalPositions[node.id]!.x} ${historicalPositions[node.id]!.y})`" role="button" tabindex="0" @click="selected = node.id; selectedLink = ''" @keydown.enter="selected = node.id; selectedLink = ''"><circle r="22" /><text y="4" text-anchor="middle">{{ node.role === 'gateway' ? 'G' : '●' }}</text><text y="39" text-anchor="middle" class="history-label">{{ node.label }}</text><text v-if="mentionedOnly(node)" y="56" text-anchor="middle" class="history-caption">{{ t('仅邻居提及') }}</text></g>
        </svg>
      </section>
      <NetworkTopology v-else :snapshot="displaySnapshot" :now="currentNow" :interrupted="interrupted" :selected="selected" :selected-link="selectedLink" layout="clear" link-filter="all" :namespace="`cloud:${connectedSite}`" :demo="false" @select="selected = $event; selectedLink = ''" @link="selectedLink = $event" />
    </div>
    <section v-if="displaySnapshot && selectedNode" class="details" data-test="cloud-node-details"><h2>{{ selectedNode.label }} · {{ mentionedOnly(selectedNode) ? t('仅邻居提及') : t('节点报告') }}</h2><p>{{ t('报告年龄（估算）') }}：{{ ageText(selectedNode.reportedAt === null ? null : currentNow - selectedNode.reportedAt) }} · {{ t('LoRa 上行 RSSI') }}：{{ selectedNode.radio.rssiDbm === null ? '—' : `${selectedNode.radio.rssiDbm} dBm` }}</p><p>GPS：<template v-if="!interrupted && hasPosition(selectedNode, currentNow, displaySnapshot.reportTimeoutMs)">{{ selectedNode.position!.lat.toFixed(5) }}, {{ selectedNode.position!.lon.toFixed(5) }} · {{ selectedNode.position!.source }}</template><template v-else>{{ t('未提供或已过期') }}</template></p></section>
    <NetworkRelations v-if="!interrupted && result && displaySnapshot && selected" :snapshot="displaySnapshot" :now="currentNow" :interrupted="interrupted" :selected="selected" :selected-link="selectedLink" link-filter="all" :frame="historicalFrame" @link="selectedLink = $event" />
  </main>
</template>
<style scoped>
.cloud-page{padding:24px 30px;max-width:1600px;margin:auto;color:var(--text)}h1{font-size:22px;margin:4px 0}h2{font-size:14px}.eyebrow{font:10px var(--font-num);color:var(--accent);letter-spacing:2px}header p,.notice{font-size:12px;color:var(--text-dim)}.cloud-controls{display:flex;gap:10px;align-items:center;flex-wrap:wrap;background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:12px;margin:16px 0}.cloud-controls label{font-size:12px;display:flex;gap:8px;align-items:center}.cloud-controls input{max-width:190px;padding:7px;color:var(--text);background:var(--bg);border:1px solid var(--border);border-radius:5px}.cloud-controls button{padding:7px 12px;background:var(--accent);color:var(--bg);border:0;border-radius:5px;cursor:pointer}.cloud-controls button:disabled{opacity:.5;cursor:not-allowed}.cloud-controls span{font-size:12px;color:var(--text-dim)}.cloud-grid{display:grid;grid-template-columns:220px minmax(0,1fr);gap:14px;margin:14px 0}.history-graph{min-height:420px;padding:14px;background:var(--panel);border:1px solid var(--border);border-radius:8px}.history-graph p{font-size:11px;color:var(--text-dim)}.history-graph svg{display:block;width:100%;min-height:300px;max-height:500px}.history-edge line{stroke:var(--text-dim);stroke-width:2;stroke-dasharray:6 6;opacity:.65}.history-node{cursor:pointer}.history-node circle{fill:var(--panel-2);stroke:var(--text-dim);stroke-width:2;stroke-dasharray:5 4}.history-node text{fill:var(--text);font-size:14px}.history-node .history-label{font-size:14px;font-weight:600}.history-node .history-caption{fill:var(--text-dim);font-size:11px}.history-note{font-size:12px;color:var(--warn);border-left:2px solid var(--warn);padding-left:9px}.details{padding:12px;margin:14px 0;background:var(--panel);border:1px solid var(--border);border-radius:8px;font-size:12px}.details p{color:var(--text-dim);margin:6px 0}.members{background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:12px}.member{display:flex;justify-content:space-between;gap:8px;width:100%;padding:10px 4px;background:transparent;color:var(--text);border:0;border-bottom:1px solid var(--border);text-align:left;cursor:pointer}.member span{font-size:11px;color:var(--text-dim)}.member.selected{color:var(--accent)}@media(max-width:760px){.cloud-page{padding:16px}.cloud-grid{grid-template-columns:1fr}.members{max-height:160px;overflow:auto}}
</style>

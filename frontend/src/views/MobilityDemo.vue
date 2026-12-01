/**
 * Dev-only demo: play a scripted link table and watch paths change.
 *
 * This page is intentionally outside the deployed bundles: it is not listed in
 * `build.rollupOptions.input`, so `npm run build` never ships it. It exists so an
 * operator can show "links appear -> path changes -> packets arrive" without
 * touching the radios.
 */
<template>
  <div class="demo">
    <header class="demo-head">
      <div>
        <span class="kicker">MOBILITY DEMO · 仅本地</span>
        <h1>{{ script?.name || '移动链路演示' }}</h1>
      </div>
      <div class="head-actions">
        <select v-model="selected" data-test="script-select">
          <option v-for="name in scriptNames" :key="name" :value="name">{{ name }}</option>
        </select>
        <button type="button" class="primary" data-test="play" @click="toggle">{{ playing ? '暂停' : '播放' }}</button>
        <button type="button" data-test="reset" @click="reset">重置</button>
        <label class="speed">速度
          <select v-model.number="speed" data-test="speed">
            <option :value="0.5">0.5x</option>
            <option :value="1">1x</option>
            <option :value="2">2x</option>
            <option :value="4">4x</option>
          </select>
        </label>
      </div>
    </header>

    <section class="stage">
      <div class="board">
        <svg viewBox="0 0 640 400" role="img" aria-label="链路拓扑">
          <line v-for="edge in drawnLinks" :key="edge.key" :x1="edge.x1" :y1="edge.y1" :x2="edge.x2" :y2="edge.y2"
                :class="['wire', { up: edge.up, onPath: edge.onPath, directed: edge.directed }]" />
          <g v-for="node in drawnNodes" :key="node.id" class="node" :class="{ active: node.id === currentTarget }">
            <circle :cx="node.x" :cy="node.y" r="26" />
            <text :x="node.x" :y="node.y + 5" text-anchor="middle">{{ node.id }}</text>
          </g>
          <g v-if="movingDot" class="moving"><circle :cx="movingDot.x" :cy="movingDot.y" r="7" /></g>
        </svg>
        <div class="clock">t = {{ nowS.toFixed(1) }}s</div>
      </div>

      <aside class="panel">
        <h2>当前链路</h2>
        <ul class="links">
          <li v-for="link in currentLinks" :key="link.key" :class="{ up: link.up }">
            <b>{{ link.a }} — {{ link.b }}</b>
            <span>{{ link.up ? '连通' : '断开' }}</span>
            <small v-if="link.rssi !== null">{{ link.rssi }} dBm</small>
            <small v-if="link.dir !== '<>'">{{ link.dir }}</small>
          </li>
          <li v-if="!currentLinks.length" class="empty">尚未声明链路</li>
        </ul>

        <h2>当前路径</h2>
        <ul class="paths">
          <li v-for="flow in currentFlows" :key="flow.from + flow.to">
            <b>{{ flow.from }} → {{ flow.to }}</b>
            <span :class="{ ok: flow.path.length }">{{ flow.path.length ? flow.path.join(' → ') : '不可达' }}</span>
          </li>
        </ul>

        <h2>统计</h2>
        <dl class="stats">
          <div><dt>发包</dt><dd>{{ stats.sent }}</dd></div>
          <div><dt>送达</dt><dd>{{ stats.delivered }}</dd></div>
          <div><dt>丢失</dt><dd>{{ stats.lost }}</dd></div>
          <div><dt>首次送达</dt><dd>{{ stats.firstDelivery === null ? '—' : stats.firstDelivery.toFixed(1) + 's' }}</dd></div>
        </dl>

        <h2>时间线</h2>
        <ol class="timeline">
          <li v-for="(step, index) in script?.timeline || []" :key="index" :class="{ reached: step.at_s <= nowS }">
            <time>{{ step.at_s.toFixed(0) }}s</time>
            <span>{{ describe(step) }}</span>
          </li>
        </ol>
      </aside>
    </section>

    <footer class="scrub">
      <input type="range" :min="0" :max="duration" :step="0.1" :value="nowS" data-test="scrub" @input="scrubTo($event)" />
      <span>{{ nowS.toFixed(1) }} / {{ duration.toFixed(0) }}s</span>
    </footer>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'

interface NodeSpec { id: string; mac: string; number?: number }
interface LinkEntry { a: string; b: string; up: boolean; rssi: number | null; dir: string }
interface Flow { from: string; to: string }
interface Step { at_s: number; links?: unknown[]; traffic?: unknown }
interface Script { name: string; tick_ms: number; nodes: NodeSpec[]; timeline: Step[] }

const SCRIPTS = ['relay_arrival', 'relay_handover', 'shortcut', 'multi_flow'] as const

const selected = ref<string>(SCRIPTS[0])
const script = ref<Script | null>(null)
const scriptNames = ref<string[]>([...SCRIPTS])
const nowS = ref(0)
const playing = ref(false)
const speed = ref(1)
const stats = ref({ sent: 0, delivered: 0, lost: 0, firstDelivery: null as number | null })
let timer: ReturnType<typeof setInterval> | undefined

const duration = computed(() => {
  const steps = script.value?.timeline ?? []
  return steps.length ? steps[steps.length - 1]!.at_s + 30 : 60
})

const currentStep = computed<Step | null>(() => {
  let active: Step | null = null
  for (const step of script.value?.timeline ?? []) {
    if (step.at_s <= nowS.value) active = step
    else break
  }
  return active
})

const currentLinks = computed<LinkEntry[]>(() => {
  const raw = currentStep.value?.links ?? []
  return raw.map(parseLink).filter((link): link is LinkEntry => link !== null)
})

const currentFlows = computed<Flow[]>(() => {
  const traffic = currentStep.value?.traffic
  const list = Array.isArray(traffic) ? traffic : traffic ? [traffic] : []
  return list
    .filter((flow): flow is Flow => !!flow && typeof flow === 'object' && 'from' in flow && 'to' in flow)
    .map(flow => ({ from: String(flow.from), to: String(flow.to) }))
})

const adjacency = computed(() => {
  const table: Record<string, Record<string, number>> = {}
  for (const link of currentLinks.value) {
    if (!link.up) continue
    table[link.a] = table[link.a] ?? {}
    table[link.b] = table[link.b] ?? {}
    if (link.dir === '<>' || link.dir === 'a>b') (table[link.a] as Record<string, number>)[link.b] = link.rssi ?? -55
    if (link.dir === '<>' || link.dir === 'b>a') (table[link.b] as Record<string, number>)[link.a] = link.rssi ?? -55
  }
  return table
})

function pathBetween(from: string, to: string): string[] {
  const prev: Record<string, string | null> = { [from]: null }
  const queue = [from]
  while (queue.length) {
    const current = queue.shift() as string
    if (current === to) break
    for (const peer of Object.keys(adjacency.value[current] ?? {}).sort()) {
      if (!(peer in prev)) {
        prev[peer] = current
        queue.push(peer)
      }
    }
  }
  if (!(to in prev)) return []
  const out: string[] = []
  let cursor: string | null = to
  while (cursor !== null) {
    out.push(cursor)
    cursor = prev[cursor] ?? null
  }
  return out.reverse()
}

const paths = computed(() => currentFlows.value.map(flow => ({ ...flow, path: pathBetween(flow.from, flow.to) })))

const currentTarget = computed(() => paths.value.find(flow => flow.path.length)?.to ?? '')

const drawnNodes = computed(() => {
  const nodes = script.value?.nodes ?? []
  const radius = 130
  return nodes.map((node, index) => {
    const angle = (2 * Math.PI * index) / Math.max(nodes.length, 1) - Math.PI / 2
    return { id: node.id, x: 320 + radius * Math.cos(angle), y: 195 + radius * Math.sin(angle) }
  })
})

function positionOf(id: string): { x: number; y: number } | null {
  return drawnNodes.value.find(node => node.id === id) ?? null
}

const pathEdges = computed(() => {
  const edges = new Set<string>()
  for (const flow of paths.value) {
    for (let i = 0; i + 1 < flow.path.length; i++) {
      const a = flow.path[i] as string
      const b = flow.path[i + 1] as string
      edges.add([a, b].sort().join('|'))
    }
  }
  return edges
})

const drawnLinks = computed(() => currentLinks.value.map(link => {
  const from = positionOf(link.a)
  const to = positionOf(link.b)
  if (!from || !to) return null
  return {
    key: link.key, x1: from.x, y1: from.y, x2: to.x, y2: to.y,
    up: link.up, directed: link.dir !== '<>',
    onPath: pathEdges.value.has([link.a, link.b].sort().join('|')),
  }
}).filter((edge): edge is NonNullable<typeof edge> => edge !== null))

const movingDot = computed(() => {
  const flow = paths.value.find(item => item.path.length > 1)
  if (!flow) return null
  const points = flow.path.map(positionOf).filter((point): point is { x: number; y: number } => !!point)
  if (points.length < 2) return null
  const span = (duration.value || 1) / Math.max(points.length - 1, 1)
  const index = Math.min(points.length - 2, Math.max(0, Math.floor((nowS.value % 10) / (10 / (points.length - 1)))))
  const start = points[index] as { x: number; y: number }
  const end = points[index + 1] ?? start
  const t = Math.min(1, Math.max(0, ((nowS.value % 10) - index * (10 / (points.length - 1))) / (10 / (points.length - 1))))
  void span
  return { x: start.x + (end.x - start.x) * t, y: start.y + (end.y - start.y) * t }
})

function parseLink(raw: unknown): LinkEntry | null {
  if (!Array.isArray(raw) || raw.length < 3) return null
  const [a, b, up, rssi, dir] = raw as [string, string, boolean, number?, string?]
  return {
    key: [a, b].sort().join('|'),
    a: String(a), b: String(b), up: Boolean(up),
    rssi: typeof rssi === 'number' ? rssi : null,
    dir: dir ?? '<>',
  }
}

function describe(step: Step): string {
  const links = (step.links ?? []).map(parseLink).filter((link): link is LinkEntry => link !== null)
  return links.map(link => `${link.a}-${link.b} ${link.up ? '通' : '断'}`).join('，')
}

async function load(name: string) {
  const response = await fetch(`/mobility-scripts/${name}.json`, { cache: 'no-store' })
  script.value = (await response.json()) as Script
  reset()
}

function reset() {
  playing.value = false
  nowS.value = 0
  stats.value = { sent: 0, delivered: 0, lost: 0, firstDelivery: null }
}

function toggle() {
  if (playing.value) {
    playing.value = false
    return
  }
  if (nowS.value >= duration.value) reset()
  playing.value = true
  timer && clearInterval(timer)
  timer = setInterval(() => {
    const tick = (script.value?.tick_ms ?? 1000) / 1000
    nowS.value = Math.min(duration.value, nowS.value + tick * speed.value)
    for (const flow of paths.value) {
      stats.value.sent += 1
      if (flow.path.length) {
        stats.value.delivered += 1
        if (stats.value.firstDelivery === null) stats.value.firstDelivery = nowS.value
      } else {
        stats.value.lost += 1
      }
    }
    if (nowS.value >= duration.value) playing.value = false
  }, 1000 / speed.value)
}

function scrubTo(event: Event) {
  playing.value = false
  nowS.value = Number((event.target as HTMLInputElement).value)
}

watch(selected, name => void load(name), { immediate: true })
onBeforeUnmount(() => timer && clearInterval(timer))
</script>

<style scoped>
.demo { min-height: 100vh; background: #0b1416; color: #dbeeea; padding: 20px 24px 28px; font: 14px/1.5 system-ui, sans-serif; }
.demo-head { display: flex; justify-content: space-between; align-items: flex-end; gap: 16px; flex-wrap: wrap; }
.kicker { font: 11px/1 ui-monospace, monospace; letter-spacing: 2px; color: #4fc3b8; }
.demo-head h1 { font-size: 20px; margin: 6px 0 0; }
.head-actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
select, button { background: #12262a; color: #dbeeea; border: 1px solid #21454a; border-radius: 8px; padding: 7px 12px; font: inherit; }
button.primary { border-color: #42b9b0; color: #8ef0e4; font-weight: 600; cursor: pointer; }
button { cursor: pointer; }
.speed { display: inline-flex; align-items: center; gap: 6px; color: #8ba9a5; font-size: 12px; }
.stage { display: grid; grid-template-columns: minmax(0, 1fr) 340px; gap: 18px; margin-top: 18px; }
.board { position: relative; background: #0e1c1f; border: 1px solid #1d3a3e; border-radius: 14px; }
.board svg { width: 100%; height: auto; display: block; }
.clock { position: absolute; right: 14px; bottom: 10px; font: 12px ui-monospace, monospace; color: #6f9c97; }
.wire { stroke: #2a4a4e; stroke-width: 2; stroke-dasharray: 4 6; }
.wire.up { stroke: #3f7f78; stroke-dasharray: none; }
.wire.onPath { stroke: #ffc65c; stroke-width: 4; }
.wire.directed { stroke-dasharray: 8 4; }
.node circle { fill: #133034; stroke: #3f7f78; stroke-width: 2; }
.node.active circle { fill: #1d4a44; stroke: #ffc65c; }
.node text { fill: #dbeeea; font: 600 15px ui-monospace, monospace; }
.moving circle { fill: #ffc65c; }
.panel { background: #0e1c1f; border: 1px solid #1d3a3e; border-radius: 14px; padding: 14px 16px; }
.panel h2 { font-size: 12px; letter-spacing: 1px; color: #6f9c97; margin: 16px 0 8px; text-transform: uppercase; }
.panel h2:first-child { margin-top: 0; }
.links, .paths, .timeline { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.links li, .paths li { display: flex; gap: 8px; align-items: baseline; font-size: 12px; color: #9ab8b4; }
.links li.up { color: #8ef0e4; }
.links b, .paths b { font-family: ui-monospace, monospace; }
.links small { color: #6f9c97; }
.paths span.ok { color: #ffc65c; font-family: ui-monospace, monospace; }
.empty { color: #587b77; font-size: 12px; }
.stats { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin: 0; }
.stats div { background: #102227; border-radius: 8px; padding: 8px 10px; }
.stats dt { font-size: 11px; color: #6f9c97; }
.stats dd { margin: 2px 0 0; font: 600 16px ui-monospace, monospace; }
.timeline li { display: flex; gap: 10px; font-size: 12px; color: #587b77; }
.timeline li.reached { color: #9ab8b4; }
.timeline time { font-family: ui-monospace, monospace; min-width: 40px; }
.scrub { display: flex; align-items: center; gap: 12px; margin-top: 14px; }
.scrub input { flex: 1; }
.scrub span { font: 12px ui-monospace, monospace; color: #6f9c97; }
@media (max-width: 900px) { .stage { grid-template-columns: 1fr; } }
</style>

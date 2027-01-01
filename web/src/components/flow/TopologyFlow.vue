<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { VueFlow, useVueFlow, MarkerType } from '@vue-flow/core'
import { Background } from '@vue-flow/background'
import SourceNode from './SourceNode.vue'
import RouteNode from './RouteNode.vue'
import TargetNode from './TargetNode.vue'
import TemplateCardNode from './TemplateCardNode.vue'
import { store, apiGet } from '../../composables/store.js'
import { scheduleLiveSave } from '../../composables/actions.js'
import { toast } from '../../composables/store.js'

const props = defineProps({ readonly: { type: Boolean, default: false } })
const { getNodes, getEdges } = useVueFlow()
const X = [0, 360, 880]
const nodes = ref([])
const edges = ref([])
// 模板卡下拉选项：已保存模板（templates/get），供 TemplateCardNode 选择
const templateOptions = ref([])

// 来源 = 自定义来源卡（卡内下拉选来源）；目标 = 高级卡片(custom_targets) 或 简单 qq群/私聊(simple_targets)
const sources = computed(() => store.customSources)
const targetList = computed(() => (store.advancedTargets ? store.customTargets : store.simpleTargets))

// 目标 UMO：高级卡(adapter+group) 无 kind；简单卡(adapter+kind+value) 有 kind
const umoOf = t => ('kind' in t)
  ? ((t.adapter || 'aiocqhttp') + ':' + (t.kind === 'private' ? 'PrivateMessage' : 'GroupMessage') + ':' + (t.value || ''))
  : (t.adapter + ':GroupMessage:' + (t.group || ''))
const findTargetByUmo = umo => targetList.value.find(t => umoOf(t) === umo)

// ---- 添加 / 删除 ----
function addSource() {
  // 动态分配不冲突 id：加载旧卡 id 可能保留 src1/src2…，新卡 id 永远唯一，
  // 避免新建来源顶掉旧卡（旧卡 id 与新卡冲突时 VueFlow 复用节点）。
  const ids = new Set(store.customSources.map(s => s.id))
  let n = 1
  while (ids.has('src' + n)) n++
  store.customSources.push({ id: 'src' + n, uid: '', nickname: '', type: 'friend', group_id: '', group_name: '' })
  scheduleLiveSave(); build()
}
function delSource(source) {
  const i = store.customSources.indexOf(source)
  if (i >= 0) { store.customSources.splice(i, 1); scheduleLiveSave(); build() }
}
function addTarget() {
  const defAd = (store.platforms[0] && store.platforms[0].id) || 'aiocqhttp'
  if (store.advancedTargets) store.customTargets.push({ id: 'tgt' + (store.customTargets.length + 1), adapter: defAd, group: '' })
  else store.simpleTargets.push({ id: 's' + (store.simpleTargets.length + 1), adapter: defAd, kind: 'group', value: '' })
  scheduleLiveSave(); build()
}
function delTarget(t) {
  const old = umoOf(t)
  const list = store.advancedTargets ? store.customTargets : store.simpleTargets
  const i = list.indexOf(t)
  if (i >= 0) list.splice(i, 1)
  store.routes.forEach(r => {
    const ts = r.targets || []
    const k = ts.indexOf(old)
    if (k >= 0) ts.splice(k, 1)
    if (r.target === old) r.target = ''
  })
  scheduleLiveSave(); build()
}
function updateTarget(t, patch) {
  const old = umoOf(t)
  Object.assign(t, patch)
  const neu = umoOf(t)
  store.routes.forEach(r => {
    const ts = r.targets || []
    const k = ts.indexOf(old)
    if (k >= 0) ts[k] = neu
    if (r.target === old) r.target = neu
  })
  scheduleLiveSave(); buildEdges()  // 旧 UMO 已换新，重画边
}
let routeSeq = 0
function addRoute() {
  // 唯一名称：时间戳 + 序号，避免删中间路由后重名（_route_diff 按 name 匹配）
  store.routes.push({ name: 'route' + Date.now().toString(36) + '_' + (++routeSeq), target: '', targets: [], pos: null,
    match: { types: ['text', 'video_card'], senders_include: [] } })
  scheduleLiveSave(); build()
}
function moveRoute(route, d) {
  const i = store.routes.indexOf(route)
  const j = i + d
  if (i < 0 || j < 0 || j >= store.routes.length) return
  const t = store.routes[i]; store.routes[i] = store.routes[j]; store.routes[j] = t
  scheduleLiveSave(); build()
}
function delRoute(route) {
  const i = store.routes.indexOf(route)
  if (i >= 0) store.routes.splice(i, 1)
  scheduleLiveSave(); build()
}
// 模板卡实体（需求 5.1 连接级）：{id, enabled, templates:[模板名], routeIndex, pos}
// route 非空（路由卡按钮）→ 实体归属该路由；空（工具条）→ 用户自行连路由归属
let tcSeq = 0
function addTemplateCard(route) {
  const card = {
    id: 'tc' + Date.now().toString(36) + '_' + (++tcSeq),
    enabled: true, templates: [], routeIndex: null, pos: null
  }
  if (route) card.routeIndex = store.routes.indexOf(route)
  store.templateCards.push(card)
  scheduleLiveSave(); build()
}
function delTemplateCard(card) {
  const i = store.templateCards.indexOf(card)
  if (i >= 0) store.templateCards.splice(i, 1)
  // 清引用：各路由 tgt_cards[umo]=card.id 的映射项移除（该目标回归直连）
  store.routes.forEach(r => {
    if (!r.tgt_cards) return
    for (const k of Object.keys(r.tgt_cards)) if (r.tgt_cards[k] === card.id) delete r.tgt_cards[k]
  })
  scheduleLiveSave(); build()
}

// ---- 手动连接：来源→路由（uid 进 senders_include）/ 路由→目标（target=UMO） ----
function onConnect(c) {
  if (props.readonly) return
  const s = c.source || '', t = c.target || ''
  if (s.startsWith('src|') && t.startsWith('route|')) {
    const sid = s.split('|')[1]
    const r = store.routes[+t.split('|')[1]]  // 索引直取当前 store.routes（避免渲染快照旧对象）
    const srcObj = sources.value.find(x => x.id === sid)
    const uid = srcObj ? (srcObj.uid || '') : ''
    const gid = srcObj ? (srcObj.group_id || '') : ''
    const isGroup = !!(srcObj && srcObj.type === 'group')
    if (r && !uid && !gid) { toast('请先在来源卡选择来源，再连接到路由'); return }
    if (r && (uid || gid)) {
      if (!r.match) r.match = { types: [], senders_include: [], groups_include: [] }
      const arr = isGroup ? r.match.groups_include : r.match.senders_include
      const key = isGroup ? gid : uid
      if (!arr.includes(key)) arr.push(key)
      scheduleLiveSave()
      buildEdges()
    }
  } else if (s.startsWith('route|') && t.startsWith('tgt|')) {
    const tid = t.split('|')[1]
    const r = store.routes[+s.split('|')[1]]  // 索引直取当前 store.routes（避免渲染快照旧对象）
    const tgt = targetList.value.find(x => x.id === tid)
    if (r && tgt) {
      const umo = umoOf(tgt)
      const sess = String(umo).split(':')[2] || ''
      if (!sess) { toast('目标未填写群号/OpenID，请先填写目标再连接'); return }
      if (!r.targets) r.targets = []
      if (!r.targets.includes(umo)) r.targets.push(umo)
      scheduleLiveSave(); buildEdges()
    }
  } else if (s.startsWith('route|') && t.startsWith('tcard|')) {
    // 路由→模板卡：实体归属该路由（routeIndex）
    const card = store.templateCards.find(x => x.id === t.split('|')[1])
    if (card) {
      card.routeIndex = +s.split('|')[1]
      scheduleLiveSave(); buildEdges()
    }
  } else if (s.startsWith('tcard|') && t.startsWith('tgt|')) {
    // 模板卡→目标：写 route.targets + route.tgt_cards[umo]=card.id（该目标经此模板卡替换发送）
    const card = store.templateCards.find(x => x.id === s.split('|')[1])
    const r = card && store.routes[card.routeIndex]
    const tgt = targetList.value.find(x => x.id === t.split('|')[1])
    if (!r || !tgt) { toast('请先把模板卡连接到路由，再连向目标'); return }
    const umo = umoOf(tgt)
    const sess = String(umo).split(':')[2] || ''
    if (!sess) { toast('目标未填写群号/OpenID，请先填写目标再连接'); return }
    if (!r.targets) r.targets = []
    if (!r.targets.includes(umo)) r.targets.push(umo)
    if (!r.tgt_cards) r.tgt_cards = {}
    r.tgt_cards[umo] = card.id
    scheduleLiveSave(); buildEdges()
  }
}
function onEdgesChange(changes) {
  if (props.readonly) return
  // @edges-change 必然触发增删变化（@edges-delete 在某些环境不触发）；删除时边只剩 id，从 id 解析清路由
  const removed = (changes || []).filter(c => c.type === 'remove')
  if (!removed.length) return
  removed.forEach(c => {
    const p = (c.id || '').split('|')
    if (p[0] !== 'e' || p.length < 4) return
    if (p[1] === 'src') {
      // e|src|{sid}|{ri}：来源→路由，清 senders/groups_include
      const r = store.routes[+p[3]]
      if (!r || !r.match) return
      const src = sources.value.find(x => x.id === p[2])
      if (!src) return
      if (src.type === 'group') {
        const i = r.match.groups_include.indexOf(src.group_id)
        if (i >= 0) r.match.groups_include.splice(i, 1)
      } else if (src.uid) {
        const i = r.match.senders_include.indexOf(src.uid)
        if (i >= 0) r.match.senders_include.splice(i, 1)
      }
    } else if (p[1] === 'route') {
      // e|route|{ri}|{k}|{ti}：路由→目标，清 targets
      const r = store.routes[+p[2]]
      if (!r) return
      const t = targetList.value[+p[4]]
      if (!t) return
      const umo = umoOf(t)
      const ts = r.targets || []
      const i = ts.indexOf(umo)
      if (i >= 0) ts.splice(i, 1)
      if (r.target === umo) r.target = ''  // 兼容旧单 target
    } else if (p[1] === 'tcard') {
      // e|tcard|{tid}|{k}|{ti}：模板卡→目标，清 targets + tgt_cards[umo]
      const card = store.templateCards.find(x => x.id === p[2])
      const r = card && store.routes[card.routeIndex]
      if (!r) return
      const t = targetList.value[+p[4]]
      if (!t) return
      const umo = umoOf(t)
      const ts = r.targets || []
      const i = ts.indexOf(umo)
      if (i >= 0) ts.splice(i, 1)
      if (r.target === umo) r.target = ''
      if (r.tgt_cards && r.tgt_cards[umo] === card.id) delete r.tgt_cards[umo]
    } else if (p[1] === 'r2tc') {
      // e|r2tc|{ri}|{tid}：路由→模板卡，断开归属（routeIndex 置空，实体保留）
      const card = store.templateCards.find(x => x.id === p[3])
      if (card) card.routeIndex = null
    }
  })
  scheduleLiveSave()
  buildEdges()
}

// ---- 拖拽位置持久化 ----
function onDragStop({ node }) {
  if (props.readonly || !node) return
  const id = node.id || '', p = { x: Math.round(node.position.x), y: Math.round(node.position.y) }
  if (id.startsWith('src|')) {
    const src = sources.value.find(x => x.id === id.split('|')[1])
    if (src) src.pos = p
  } else if (id.startsWith('route|')) {
    const rn = getNodes.value.find(n => n.id === id)
    const r = rn && rn.data && rn.data.route
    if (r) r.pos = p
  } else if (id.startsWith('tcard|')) {
    const rn = getNodes.value.find(n => n.id === id)
    const card = rn && rn.data && rn.data.card
    if (card) card.pos = p
  } else if (id.startsWith('tgt|')) {
    const t = targetList.value.find(x => x.id === id.split('|')[1])
    if (t) t.pos = p
  }
  scheduleLiveSave()
}

// ---- 节点 / 边 ----
const posOf = id => { const n = getNodes.value.find(x => x.id === id); return n ? { x: n.position.x, y: n.position.y } : null }
function sourceNode(s, i) {
  const n = { id: 'src|' + s.id, type: 'source', data: { custom: true, source: s, del: delSource, readonly: props.readonly } }
  n.position = s.pos || posOf(n.id) || { x: X[0], y: i * 150 }
  return n
}
function routeNode(r, i) {
  const n = { id: 'route|' + i, type: 'route',
    data: { route: r, index: i, move: moveRoute, del: delRoute, addTC: addTemplateCard, readonly: props.readonly } }
  n.position = r.pos || posOf(n.id) || { x: X[1], y: i * 230 }
  return n
}
function targetNode(t, i) {
  const n = { id: 'tgt|' + t.id, type: 'target', data: { target: t, advanced: store.advancedTargets, update: updateTarget, del: delTarget, readonly: props.readonly } }
  n.position = t.pos || posOf(n.id) || { x: X[2], y: i * 180 }
  return n
}
function edgeTo(id, s, t, cls, data) {
  return { id, source: s, target: t, type: 'bezier', animated: cls === 'hit', data,
    markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 },
    style: { stroke: 'var(--accent)', strokeWidth: 2.2 } }
}
function tcardNode(card, i) {
  const n = { id: 'tcard|' + card.id, type: 'template-card',
    data: { card, templates: templateOptions.value, del: delTemplateCard, readonly: props.readonly } }
  n.position = card.pos || posOf(n.id) || { x: X[1] + 240, y: 40 + i * 160 }
  return n
}
function buildNodes() {
  const ns = []
  sources.value.forEach((s, i) => ns.push(sourceNode(s, i)))
  store.routes.forEach((r, i) => ns.push(routeNode(r, i)))
  store.templateCards.forEach((card, i) => ns.push(tcardNode(card, i)))   // 模板卡实体节点
  targetList.value.forEach((t, i) => ns.push(targetNode(t, i)))
  nodes.value = ns
}
function buildEdges() {
  const es = []
  sources.value.forEach(s => {
    const uid = s.uid || ''
    const gid = s.group_id || ''
    const isGroup = s.type === 'group'
    if (!uid && !gid) return
    store.routes.forEach((r, ri) => {
      const arr = isGroup ? ((r.match && r.match.groups_include) || []) : ((r.match && r.match.senders_include) || [])
      const key = isGroup ? gid : uid
      if (arr.includes(key))
        es.push(edgeTo(`e|src|${s.id}|${ri}`, 'src|' + s.id, 'route|' + ri, 'hit',
          { kind: 'src-route', uid, gid, route: r }))
    })
  })
  // 路由→模板卡：实体归属路由（routeIndex）
  store.templateCards.forEach(card => {
    const ri = card.routeIndex
    if (ri == null || ri === '' || !store.routes[ri]) return
    es.push(edgeTo(`e|r2tc|${ri}|${card.id}`, 'route|' + ri, 'tcard|' + card.id, 'hit',
      { kind: 'route-tcard', route: store.routes[ri] }))
  })
  store.routes.forEach((r, ri) => {
    const ts = r.targets && r.targets.length ? r.targets : (r.target ? [r.target] : [])
    ts.forEach((umo, k) => {
      const ti = targetList.value.findIndex(t => umoOf(t) === umo)
      if (ti >= 0) {
        // 目标边起点：该目标映射到启用模板卡 → 从模板卡 source 连；否则路由直连
        const tid = (r.tgt_cards || {})[umo]
        const card = tid && store.templateCards.find(x => x.id === tid)
        const tcActive = !!(card && card.enabled)
        const src = tcActive ? 'tcard|' + card.id : 'route|' + ri
        const pre = tcActive ? 'e|tcard|' + card.id + '|' : 'e|route|' + ri + '|'
        es.push(edgeTo(pre + k + '|' + ti, src, 'tgt|' + targetList.value[ti].id, 'hit',
          { kind: 'route-tgt', umo, route: r }))
      }
    })
  })
  edges.value = es
}
function build() { buildNodes(); buildEdges() }

// 内容变化（类型/来源连接）→ 只重建边（保焦点）；节点增删/换序由各操作显式 build()
watch(() => JSON.stringify(store.routes.map(r => ((r.match && r.match.types) || []).join(',') + '|' +
  ((r.match && r.match.senders_include) || []).join(',') + '|' +
  ((r.match && r.match.groups_include) || []).join(','))), buildEdges)

// 实时保存
let liveReady = false
watch(() => JSON.stringify({ r: store.routes, c: store.customSources, t: targetList.value,
  a: store.advancedTargets, tc: store.templateCards }),
  () => { if (liveReady && !props.readonly) scheduleLiveSave() })
async function loadTemplateOptions() {
  try {
    const d = await apiGet('templates/get')
    templateOptions.value = d && d.ok && Array.isArray(d.templates) ? d.templates : []
  } catch (_) {
    templateOptions.value = []
  }
  build()   // 刷新已渲染模板卡节点的下拉选项（异步拉取完成后重建）
}
onMounted(() => {
  build()
  loadTemplateOptions()
  setTimeout(() => { liveReady = true }, 600)
})
</script>

<template>
  <div class="vf-wrap">
    <div v-if="!readonly" class="vf-toolbar">
      <div class="bar">
        <button class="ghost" @click="addSource">+ 添加来源</button>
        <button class="ghost" @click="addRoute">+ 添加路由</button>
        <button class="ghost" @click="addTemplateCard()">+ 添加模板卡</button>
        <button class="ghost" @click="addTarget">+ 添加目标</button>
      </div>
      <div class="vf-toolbar-meta">
        <span class="muted">{{ store.routes.length }} 条路由 · {{ store.templateCards.length }} 张模板卡 · {{ targetList.length }} 个目标</span>
        <span v-if="store.liveSavedAt" class="badge badge-ok save-state">已保存 {{ store.liveSavedAt }}</span>
      </div>
    </div>
    <div class="vf-hint">
      <span v-if="readonly" class="muted">只读总览：滚轮缩放、拖拽空白平移。连线含义：来源 <strong>→</strong> 路由 <strong>→</strong> 目标；模板卡插在路由与目标之间表示该目标按模板卡渲染。修改请切换到「路由编辑」或「来源与目标」。</span>
      <span v-else class="muted">从连接桩拖动建立连接：来源 <strong>→</strong> 路由 <strong>→</strong> 目标；模板卡可插在路由与目标之间（该目标按模板卡渲染）。选中连线按 <kbd>Delete</kbd> 断开，拖拽节点自动保存布局。</span>
    </div>

    <div class="topo tall" :class="{ 'vf-readonly': readonly }">
       <VueFlow :nodes="nodes" :edges="edges" :min-zoom="0.3" :max-zoom="1.8"
         :default-edge-options="{ type: 'bezier' }" :nodes-connectable="!readonly" :edges-connectable="!readonly"
         :nodes-draggable="!readonly" :pan-on-drag="true" fit-view-on-init
         :delete-key-code="readonly ? [] : ['Delete', 'Backspace']" :delete-key-code-prevent-default="!readonly"
         @connect="onConnect" @edges-change="onEdgesChange" @node-drag-stop="onDragStop">
        <template #node-source="p"><SourceNode :data="p.data" /></template>
        <template #node-route="p"><RouteNode :data="p.data" /></template>
        <template #node-template-card="p"><TemplateCardNode :data="p.data" /></template>
        <template #node-target="p"><TargetNode :data="p.data" /></template>
        <Background pattern-color="#94a3b8" :gap="18" :size="1.2" />
      </VueFlow>
    </div>
  </div>
</template>

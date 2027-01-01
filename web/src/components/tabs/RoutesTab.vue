<script setup>
// 路由配置页：表单化编辑（路由 / 来源与目标）+ 只读拓扑总览。
// 数据模型不变：store.routes / customSources / customTargets / simpleTargets / templateCards，
// 改动经 scheduleLiveSave() 静默自动落盘（config/set no_reload）。
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { store, ROUTE_TYPES, toast, apiGet } from '../../composables/store.js'
import {
  scheduleLiveSave, loadFriends, loadSourceGroups, loadGroups, loadPlatforms, loadUmOs,
} from '../../composables/actions.js'
import TopologyFlow from '../flow/TopologyFlow.vue'

const mode = ref('routes') // routes | endpoints | topology
const selectedIndex = ref(0)
const templates = ref([])
const armedKey = ref('')
const targetPick = ref('')
const senderPick = ref('')
const senderManual = ref('')
const groupPick = ref('')
const groupManual = ref('')
const cardAddSel = reactive({})

let armTimer = null
let liveReady = false
let seq = 0

// ---- 目标卡工具 ----
const targetList = computed(() => (store.advancedTargets ? store.customTargets : store.simpleTargets))
const targetCount = computed(() => targetList.value.length)
const routeCount = computed(() => store.routes.length)
const boundRoutes = computed(() => store.routes.filter(r => (r.targets && r.targets.length) || r.target).length)

const umoOf = (t) => {
  const ad = t.adapter || 'aiocqhttp'
  if ('kind' in t) return ad + ':' + (t.kind === 'private' ? 'PrivateMessage' : 'GroupMessage') + ':' + (t.value || '')
  return ad + ':GroupMessage:' + (t.group || '')
}
const targetByUmo = umo => targetList.value.find(t => umoOf(t) === umo) || null

function targetKind(t) {
  return t.kind === 'private' ? 'private' : 'group'
}
function isOfficialAdapter(ad) {
  const p = store.platforms.find(x => x.id === ad)
  return p ? p.type === 'qq_official' : ad === 'qq_official'
}
function targetLabel(t) {
  const ad = t.adapter || 'aiocqhttp'
  const p = store.platforms.find(x => x.id === ad)
  const pname = p ? (p.name || p.type || ad) : ad
  if (store.advancedTargets) return `${pname} · 群聊 · ${t.group || '未填写群号'}`
  const kind = targetKind(t) === 'private' ? '私聊' : '群聊'
  const val = t.value || (targetKind(t) === 'private' ? '未填写 OpenID' : '未填写群号')
  return `${pname} · ${kind} · ${val}`
}
function umoLabel(umo) {
  const t = targetByUmo(umo)
  return t ? targetLabel(t) : '未在目标卡列表中的 UMO'
}

// ---- 路由工具 ----
const route = computed(() => store.routes[selectedIndex.value] || null)
const cardRouteIndex = (c) => (c && c.routeIndex != null && c.routeIndex !== '' ? Number(c.routeIndex) : null)
const selectedRouteCards = computed(() => store.templateCards.filter(c => cardRouteIndex(c) === selectedIndex.value))
const orphanCards = computed(() => store.templateCards.filter(c => {
  const ri = cardRouteIndex(c)
  return ri == null || !store.routes[ri]
}))

function ensureMatch(r) {
  if (!r.match || typeof r.match !== 'object') r.match = { types: [], senders_include: [], groups_include: [] }
  if (!Array.isArray(r.match.types)) r.match.types = []
  if (!Array.isArray(r.match.senders_include)) r.match.senders_include = []
  if (!Array.isArray(r.match.groups_include)) r.match.groups_include = []
  return r.match
}
function routeTypes(r) { return (r && r.match && r.match.types) || [] }
function matchList(r, key) {
  if (!r) return []
  if (!r.match) return []
  return Array.isArray(r.match[key]) ? r.match[key] : []
}
function toggleType(r, v) {
  const m = ensureMatch(r)
  const i = m.types.indexOf(v)
  if (i >= 0) m.types.splice(i, 1)
  else m.types.push(v)
}
function addMatchValue(r, key, raw) {
  if (!r) return
  const v = String(raw || '').trim()
  if (!v) { toast('请输入或选择来源'); return }
  const m = ensureMatch(r)
  if (m[key].includes(v)) { toast('已在匹配列表中'); return }
  m[key].push(v)
}
function removeMatchValue(r, key, v) {
  const m = ensureMatch(r)
  const i = m[key].indexOf(v)
  if (i >= 0) m[key].splice(i, 1)
}

function routeTargetList(r) {
  if (!r) return []
  if (Array.isArray(r.targets) && r.targets.length) return r.targets
  return r.target ? [r.target] : []
}
function ensureRouteTargets(r) {
  if (!Array.isArray(r.targets)) r.targets = r.target ? [r.target] : []
  return r.targets
}
function routeSummary(r) {
  const types = routeTypes(r).length ? `${routeTypes(r).length} 种类型` : '全部类型'
  const src = matchList(r, 'senders_include').length + matchList(r, 'groups_include').length
  const tgt = routeTargetList(r).length
  return `${types} · ${src} 来源 · ${tgt} 目标`
}
function sourceLabel(uid) {
  const s = (store.customSources || []).find(x => x.type !== 'group' && String(x.uid) === String(uid))
  if (s && s.nickname) return s.nickname
  const f = (store.friends || []).find(x => String(x.uid) === String(uid))
  if (f) return f.remark_name || f.nickname || String(uid)
  return uid
}
function groupLabel(gid) {
  const s = (store.customSources || []).find(x => x.type === 'group' && String(x.group_id) === String(gid))
  if (s && (s.group_name || s.nickname)) return s.group_name || s.nickname
  const g = (store.sourceGroups || []).find(x => String(x.group_id) === String(gid))
  if (g) return g.name || String(gid)
  return gid
}

const senderAddOptions = computed(() => {
  const out = []
  const seen = new Set()
  ;(store.customSources || []).filter(s => s.type !== 'group' && s.uid).forEach(s => {
    const uid = String(s.uid)
    if (seen.has(uid)) return
    seen.add(uid)
    out.push({ value: uid, label: `${s.nickname || uid}（来源卡）` })
  })
  ;(store.friends || []).filter(f => f.uid).forEach(f => {
    const uid = String(f.uid)
    if (seen.has(uid)) return
    seen.add(uid)
    out.push({ value: uid, label: `${f.remark_name || f.nickname || uid}（${uid}）` })
  })
  return out
})
const groupAddOptions = computed(() => {
  const out = []
  const seen = new Set()
  ;(store.customSources || []).filter(s => s.type === 'group' && s.group_id).forEach(s => {
    const gid = String(s.group_id)
    if (seen.has(gid)) return
    seen.add(gid)
    out.push({ value: gid, label: `${s.group_name || s.nickname || gid}（来源卡）` })
  })
  ;(store.sourceGroups || []).filter(g => g.group_id).forEach(g => {
    const gid = String(g.group_id)
    if (seen.has(gid)) return
    seen.add(gid)
    out.push({ value: gid, label: `${g.name || gid}（${gid}）` })
  })
  return out
})

const availableTargetOptions = computed(() => {
  const have = new Set(route.value ? routeTargetList(route.value) : [])
  const out = []
  targetList.value.forEach(t => {
    const umo = umoOf(t)
    const sess = umo.split(':')[2]
    if (!sess || have.has(umo)) return
    out.push({ umo, label: targetLabel(t) })
  })
  return out
})

function targetCardId(r, umo) {
  return (r && r.tgt_cards && r.tgt_cards[umo]) || ''
}
function setTargetCard(r, umo, cardId) {
  if (!cardId) {
    if (r.tgt_cards) delete r.tgt_cards[umo]
    return
  }
  if (!r.tgt_cards || typeof r.tgt_cards !== 'object') r.tgt_cards = {}
  r.tgt_cards[umo] = cardId
}
function cardOptionLabel(c) {
  const ri = cardRouteIndex(c)
  const owner = ri == null ? '未归属' : (ri === selectedIndex.value ? '本路由' : `路由 #${ri + 1}`)
  const tpls = c.templates && c.templates.length ? c.templates.join(' → ') : '未选模板'
  return `${c.id} · ${tpls}${c.enabled ? '' : '（停用）'} · ${owner}`
}

// ---- 二次确认（3 秒内再次点击生效） ----
function confirmKey(key) {
  if (armedKey.value === key) {
    armedKey.value = ''
    clearTimeout(armTimer)
    return true
  }
  armedKey.value = key
  clearTimeout(armTimer)
  armTimer = setTimeout(() => { armedKey.value = '' }, 3000)
  return false
}

// ---- 路由增删改 ----
function addRoute() {
  seq += 1
  const name = 'route' + Date.now().toString(36) + '_' + seq
  store.routes.push({
    name, target: '', targets: [], pos: null,
    match: { types: ['text', 'video_card'], senders_include: [], groups_include: [] },
  })
  selectedIndex.value = store.routes.length - 1
  targetPick.value = ''
}

function moveRoute(i, d) {
  const j = i + d
  if (i < 0 || j < 0 || j >= store.routes.length) return
  const arr = store.routes
  const tmp = arr[i]
  arr[i] = arr[j]
  arr[j] = tmp
  store.templateCards.forEach(c => {
    const ri = cardRouteIndex(c)
    if (ri === i) c.routeIndex = j
    else if (ri === j) c.routeIndex = i
  })
  if (selectedIndex.value === i) selectedIndex.value = j
  else if (selectedIndex.value === j) selectedIndex.value = i
}

function deleteRouteClick(i) {
  if (!confirmKey('route:' + i)) return
  deleteRoute(i)
}
function deleteRoute(i) {
  store.routes.splice(i, 1)
  store.templateCards.forEach(c => {
    const ri = cardRouteIndex(c)
    if (ri == null) return
    if (ri === i) c.routeIndex = null
    else if (ri > i) c.routeIndex = ri - 1
  })
  if (selectedIndex.value >= store.routes.length) selectedIndex.value = Math.max(0, store.routes.length - 1)
  else if (selectedIndex.value > i) selectedIndex.value -= 1
  targetPick.value = ''
}

function addSenderFromPick() {
  if (!senderPick.value) { toast('请先选择好友来源'); return }
  addMatchValue(route.value, 'senders_include', senderPick.value)
  senderPick.value = ''
}
function addSenderManual() {
  if (!senderManual.value.trim()) { toast('请输入 uid'); return }
  addMatchValue(route.value, 'senders_include', senderManual.value)
  senderManual.value = ''
}
function addGroupFromPick() {
  if (!groupPick.value) { toast('请先选择群聊来源'); return }
  addMatchValue(route.value, 'groups_include', groupPick.value)
  groupPick.value = ''
}
function addGroupManual() {
  if (!groupManual.value.trim()) { toast('请输入群号'); return }
  addMatchValue(route.value, 'groups_include', groupManual.value)
  groupManual.value = ''
}

function addRouteTarget() {
  const r = route.value
  const umo = targetPick.value
  if (!r || !umo) return
  const list = ensureRouteTargets(r)
  if (!list.includes(umo)) list.push(umo)
  targetPick.value = ''
}
function removeRouteTarget(r, umo) {
  const list = ensureRouteTargets(r)
  const i = list.indexOf(umo)
  if (i >= 0) list.splice(i, 1)
  if (r.target === umo) r.target = ''
  if (r.tgt_cards) delete r.tgt_cards[umo]
}

// ---- 模板卡实体 ----
function addTemplateCard() {
  if (!route.value) return
  seq += 1
  store.templateCards.push({
    id: 'tc' + Date.now().toString(36) + '_' + seq,
    enabled: true, templates: [], routeIndex: selectedIndex.value, pos: null,
  })
}
function deleteCardClick(c) {
  if (!confirmKey('card:' + c.id)) return
  const i = store.templateCards.indexOf(c)
  if (i >= 0) store.templateCards.splice(i, 1)
  store.routes.forEach(r => {
    if (!r.tgt_cards) return
    Object.keys(r.tgt_cards).forEach(k => { if (r.tgt_cards[k] === c.id) delete r.tgt_cards[k] })
  })
}
function adoptCard(c) {
  c.routeIndex = selectedIndex.value
}
function templatesNotIn(c) {
  const have = new Set(c.templates || [])
  return templates.value.filter(t => t.name && !have.has(t.name))
}
function addCardTpl(c) {
  const name = cardAddSel[c.id]
  if (name && !c.templates.includes(name)) c.templates.push(name)
  cardAddSel[c.id] = ''
}
function moveCardTpl(c, i, d) {
  const j = i + d
  if (i < 0 || j < 0 || j >= c.templates.length) return
  const tmp = c.templates[i]
  c.templates[i] = c.templates[j]
  c.templates[j] = tmp
}
function removeCardTpl(c, i) {
  c.templates.splice(i, 1)
}

// ---- 来源卡 ----
function addSource() {
  const ids = new Set((store.customSources || []).map(s => s.id))
  let n = 1
  while (ids.has('src' + n)) n++
  store.customSources.push({
    id: 'src' + n, uid: '', nickname: '', type: 'friend', group_id: '', group_name: '', pos: null,
  })
}
function deleteSourceClick(s) {
  if (!confirmKey('src:' + s.id)) return
  const i = store.customSources.indexOf(s)
  if (i >= 0) store.customSources.splice(i, 1)
}
function setSourceType(s, t) {
  s.type = t
  if (t === 'group') {
    s.uid = ''
  } else {
    s.group_id = ''
    s.group_name = ''
  }
}
function setSourceUid(s, v) {
  s.uid = String(v || '').trim()
  s.type = 'friend'
}
function setSourceGroupId(s, v) {
  s.group_id = String(v || '').trim()
  s.type = 'group'
}
function setSourceName(s, v) {
  const val = String(v || '')
  s.nickname = val
  if (s.type === 'group') s.group_name = val
}
function pickSourceFriend(s, uid) {
  if (!uid) return
  const f = (store.friends || []).find(x => String(x.uid) === String(uid))
  s.type = 'friend'
  s.uid = String(uid)
  s.nickname = f ? (f.remark_name || f.nickname || '') : s.nickname
  s.group_id = ''
  s.group_name = ''
}
function pickSourceGroup(s, gid) {
  if (!gid) return
  const g = (store.sourceGroups || []).find(x => String(x.group_id) === String(gid))
  s.type = 'group'
  s.group_id = String(gid)
  s.group_name = g ? (g.name || '') : s.group_name
  s.nickname = s.group_name
  s.uid = ''
}

// ---- 目标卡 ----
function addTarget() {
  seq += 1
  const defAd = (store.platforms[0] && store.platforms[0].id) || 'aiocqhttp'
  if (store.advancedTargets) {
    store.customTargets.push({ id: 'tgt' + Date.now().toString(36) + '_' + seq, adapter: defAd, group: '', pos: null })
  } else {
    store.simpleTargets.push({ id: 's' + Date.now().toString(36) + '_' + seq, adapter: defAd, kind: 'group', value: '', pos: null })
  }
}
function deleteTargetClick(t) {
  if (!confirmKey('tgt:' + t.id)) return
  deleteTarget(t)
}
function deleteTarget(t) {
  const old = umoOf(t)
  const list = targetList.value
  const i = list.indexOf(t)
  if (i >= 0) list.splice(i, 1)
  store.routes.forEach(r => {
    if (Array.isArray(r.targets)) {
      const k = r.targets.indexOf(old)
      if (k >= 0) r.targets.splice(k, 1)
    }
    if (r.target === old) r.target = ''
    if (r.tgt_cards) delete r.tgt_cards[old]
  })
}
function updateTarget(t, patch) {
  const old = umoOf(t)
  Object.assign(t, patch)
  const neu = umoOf(t)
  if (old === neu) return
  store.routes.forEach(r => {
    if (Array.isArray(r.targets)) {
      const k = r.targets.indexOf(old)
      if (k >= 0) r.targets[k] = neu
    }
    if (r.target === old) r.target = neu
    if (r.tgt_cards && Object.prototype.hasOwnProperty.call(r.tgt_cards, old)) {
      r.tgt_cards[neu] = r.tgt_cards[old]
      delete r.tgt_cards[old]
    }
  })
}
function setTargetAdapter(t, v) {
  const patch = { adapter: v }
  if (isOfficialAdapter(v) && targetKind(t) === 'private') patch.kind = 'group'
  updateTarget(t, patch)
}
function setTargetKind(t, v) {
  updateTarget(t, { kind: v })
}
function pickUmo(t, v) {
  if (!v) return
  const parts = String(v).split(':')
  if (parts.length < 3) return
  updateTarget(t, { adapter: parts[0], kind: parts[1] === 'PrivateMessage' ? 'private' : 'group', value: parts[2] })
}
function countRoutesForTarget(umo) {
  return store.routes.filter(r => (Array.isArray(r.targets) ? r.targets.includes(umo) : r.target === umo)).length
}
function toggleAdvanced() {
  store.advancedTargets = !store.advancedTargets
}

// ---- 好友 / 群列表懒加载 ----
function ensureFriends() {
  if (store.friendsLoading) return
  const stale = Date.now() - (store.friendsLoadedAt || 0) > 300000
  if (!store.friends.length || stale) loadFriends(true)
}
function ensureSourceGroups() {
  if (store.sourceGroupsLoading) return
  const stale = Date.now() - (store.sourceGroupsLoadedAt || 0) > 300000
  if (!store.sourceGroups.length || stale) loadSourceGroups(true)
}
function refreshFriends() { loadFriends(true) }
function refreshGroups() { loadSourceGroups(true) }

async function loadTemplateOptions() {
  try {
    const d = await apiGet('templates/get')
    templates.value = d && d.ok && Array.isArray(d.templates) ? d.templates : []
  } catch (_) {
    templates.value = []
  }
}

watch(selectedIndex, () => { targetPick.value = '' })
watch(() => store.routes.length, (n) => {
  if (selectedIndex.value >= n) selectedIndex.value = Math.max(0, n - 1)
})

// 任意改动自动静默保存（防抖 1.2s；挂载 600ms 后启用，避免初始构建误触发）
watch(
  () => JSON.stringify({
    r: store.routes,
    s: store.customSources,
    ct: store.customTargets,
    st: store.simpleTargets,
    tc: store.templateCards,
    a: store.advancedTargets,
  }),
  () => { if (liveReady) scheduleLiveSave() }
)

onMounted(() => {
  loadPlatforms()
  loadUmOs()
  loadTemplateOptions()
  setTimeout(() => { liveReady = true }, 600)
})
onBeforeUnmount(() => {
  clearTimeout(armTimer)
})
</script>

<template>
  <section class="page-stack routes-page">
    <div class="stat-strip">
      <div class="strip-item">
        <span class="muted">路由</span>
        <strong>{{ routeCount }}</strong>
        <small>{{ boundRoutes }} 条已绑定目标</small>
      </div>
      <div class="strip-item">
        <span class="muted">来源</span>
        <strong>{{ store.customSources.length }}</strong>
        <small>好友 / 群聊来源卡</small>
      </div>
      <div class="strip-item">
        <span class="muted">模板卡</span>
        <strong>{{ store.templateCards.length }}</strong>
        <small>连接级替换发送</small>
      </div>
      <div class="strip-item">
        <span class="muted">目标</span>
        <strong>{{ targetCount }}</strong>
        <small>{{ store.advancedTargets ? '高级目标卡' : '简单目标卡' }}</small>
      </div>
    </div>

    <div class="toolbar routes-toolbar">
      <div class="segmented">
        <button type="button" :class="{ on: mode === 'routes' }" @click="mode = 'routes'">路由编辑</button>
        <button type="button" :class="{ on: mode === 'endpoints' }" @click="mode = 'endpoints'">来源与目标</button>
        <button type="button" :class="{ on: mode === 'topology' }" @click="mode = 'topology'">拓扑总览</button>
      </div>
      <div class="toolbar-actions">
        <span v-if="store.liveSavedAt" class="badge badge-ok">已保存 {{ store.liveSavedAt }}</span>
        <span class="muted">修改自动保存</span>
      </div>
    </div>

    <!-- 路由编辑 -->
    <div v-if="mode === 'routes'" class="rt-layout">
      <aside class="panel rt-list-panel">
        <div class="panel-head">
          <div class="panel-title">
            <span class="panel-dot"></span>
            <h2>路由</h2>
            <span class="muted">{{ store.routes.length }} 条</span>
          </div>
          <button class="mini primary" type="button" @click="addRoute">+ 新建路由</button>
        </div>
        <div class="rt-list">
          <div v-if="!store.routes.length" class="empty">暂无路由，点击「+ 新建路由」</div>
          <button
            v-for="(r, i) in store.routes"
            :key="i"
            type="button"
            class="rt-item"
            :class="{ active: i === selectedIndex }"
            @click="selectedIndex = i"
          >
            <div class="rt-item-top">
              <span class="rt-item-name">{{ r.name || ('路由 ' + (i + 1)) }}</span>
              <span class="badge badge-idle">#{{ i + 1 }}</span>
            </div>
            <div class="rt-item-sub muted">{{ routeSummary(r) }}</div>
          </button>
        </div>
        <div class="rt-list-hint muted">路由按列表顺序匹配，一条消息可同时命中多条路由。</div>
      </aside>

      <section class="rt-editor">
        <div v-if="route" class="panel rt-editor-panel">
          <div class="rt-editor-head">
            <input class="rt-name-input" type="text" v-model="route.name" placeholder="路由名称" />
            <div class="rt-head-actions">
              <button class="mini ghost" type="button" :disabled="selectedIndex === 0" @click="moveRoute(selectedIndex, -1)">↑ 上移</button>
              <button class="mini ghost" type="button" :disabled="selectedIndex >= store.routes.length - 1" @click="moveRoute(selectedIndex, 1)">↓ 下移</button>
              <button class="mini danger" type="button" @click="deleteRouteClick(selectedIndex)">{{ armedKey === 'route:' + selectedIndex ? '再次点击确认删除' : '删除路由' }}</button>
            </div>
          </div>

          <div class="rt-section">
            <h3>匹配类型 <span class="muted">不选 = 匹配全部类型</span></h3>
            <div class="chips rt-chips">
              <button
                v-for="[v, l] in ROUTE_TYPES"
                :key="v"
                type="button"
                class="rt-chip"
                :class="{ on: routeTypes(route).includes(v) }"
                @click="toggleType(route, v)"
              >{{ l }}</button>
            </div>
          </div>

          <div class="rt-section">
            <h3>来源匹配 <span class="muted">未选来源 = 按类型匹配全部单聊 / 群聊</span></h3>

            <div class="rt-subsec">
              <div class="rt-subhead">好友来源（单聊）<span class="muted">{{ matchList(route, 'senders_include').length }} 个</span></div>
              <div class="chips">
                <span v-for="uid in matchList(route, 'senders_include')" :key="uid" class="chip" :title="uid">
                  {{ sourceLabel(uid) }}
                  <button type="button" title="移除" @click="removeMatchValue(route, 'senders_include', uid)">×</button>
                </span>
                <span v-if="!matchList(route, 'senders_include').length" class="muted">未限制（全部好友单聊）</span>
              </div>
              <div class="rt-addrow">
                <select v-model="senderPick">
                  <option value="">选择好友来源…</option>
                  <option v-for="o in senderAddOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
                </select>
                <button class="mini" type="button" @click="addSenderFromPick">添加</button>
                <button class="mini ghost" type="button" @click="refreshFriends">↻ 好友</button>
              </div>
              <div class="rt-addrow">
                <input type="text" v-model="senderManual" placeholder="或手动输入 uid" @keyup.enter="addSenderManual" />
                <button class="mini" type="button" @click="addSenderManual">添加 uid</button>
              </div>
            </div>

            <div class="rt-subsec">
              <div class="rt-subhead">群聊来源<span class="muted">{{ matchList(route, 'groups_include').length }} 个</span></div>
              <div class="chips">
                <span v-for="gid in matchList(route, 'groups_include')" :key="gid" class="chip" :title="gid">
                  {{ groupLabel(gid) }}
                  <button type="button" title="移除" @click="removeMatchValue(route, 'groups_include', gid)">×</button>
                </span>
                <span v-if="!matchList(route, 'groups_include').length" class="muted">未限制（全部群聊）</span>
              </div>
              <div class="rt-addrow">
                <select v-model="groupPick">
                  <option value="">选择群聊来源…</option>
                  <option v-for="o in groupAddOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
                </select>
                <button class="mini" type="button" @click="addGroupFromPick">添加</button>
                <button class="mini ghost" type="button" @click="refreshGroups">↻ 群聊</button>
              </div>
              <div class="rt-addrow">
                <input type="text" v-model="groupManual" placeholder="或手动输入群号" @keyup.enter="addGroupManual" />
                <button class="mini" type="button" @click="addGroupManual">添加群号</button>
              </div>
            </div>

            <div class="rt-hint muted">
              群聊消息优先按「群聊来源」匹配 group_id；未配置群聊来源时才按「好友来源」匹配发送者。两者都空则匹配全部群聊；仅配置群聊来源时不会匹配单聊。
            </div>
          </div>

          <div class="rt-section">
            <h3>目标与模板卡 <span class="muted">{{ routeTargetList(route).length }} 个目标</span></h3>
            <div v-if="!routeTargetList(route).length" class="empty rt-mini-empty">尚未绑定目标。在下方选择目标卡后点击添加。</div>
            <div v-for="umo in routeTargetList(route)" :key="umo" class="rt-target-row">
              <div class="rt-target-main">
                <span class="badge badge-accent rt-umo">{{ umo }}</span>
                <span class="rt-target-name muted">{{ umoLabel(umo) }}</span>
              </div>
              <label class="rt-target-card">
                <span class="rt-k">模板卡</span>
                <select :value="targetCardId(route, umo)" @change="setTargetCard(route, umo, $event.target.value)">
                  <option value="">直连（不使用模板卡）</option>
                  <option v-for="c in store.templateCards" :key="c.id" :value="c.id">{{ cardOptionLabel(c) }}</option>
                </select>
              </label>
              <button class="mini danger" type="button" @click="removeRouteTarget(route, umo)">移除</button>
            </div>
            <div class="rt-addrow">
              <select v-model="targetPick">
                <option value="">选择目标卡…</option>
                <option v-for="o in availableTargetOptions" :key="o.umo" :value="o.umo">{{ o.label }}</option>
              </select>
              <button class="mini" type="button" :disabled="!targetPick" @click="addRouteTarget">添加目标</button>
              <button class="mini ghost" type="button" @click="mode = 'endpoints'">管理目标卡</button>
            </div>
          </div>

          <div class="rt-section">
            <div class="rt-section-head">
              <h3>本路由模板卡 <span class="muted">{{ selectedRouteCards.length }} 张</span></h3>
              <button class="mini primary" type="button" @click="addTemplateCard">+ 新建模板卡</button>
            </div>
            <div class="rt-hint muted">模板卡按模板顺序渲染替换发送；在上方目标行选择模板卡即可生效。停用的模板卡自动回退直连。</div>
            <div v-if="!selectedRouteCards.length" class="empty rt-mini-empty">本路由暂无模板卡。</div>
            <div v-for="c in selectedRouteCards" :key="c.id" class="rt-card">
              <div class="rt-card-head">
                <label class="switch">
                  <input type="checkbox" v-model="c.enabled" />
                  <span class="switch-track"><span class="switch-thumb"></span></span>
                  <span class="switch-text">{{ c.enabled ? '启用' : '停用' }}</span>
                </label>
                <span class="badge badge-idle">{{ c.id }}</span>
                <button class="mini danger" type="button" @click="deleteCardClick(c)">{{ armedKey === 'card:' + c.id ? '再次点击确认删除' : '删除' }}</button>
              </div>
              <div class="rt-card-tpls">
                <div v-for="(n, ti) in c.templates" :key="n + ti" class="rt-card-tpl">
                  <span class="rt-card-tpl-name">{{ n }}</span>
                  <span class="rt-card-tpl-ops">
                    <button class="mini ghost" type="button" :disabled="ti === 0" @click="moveCardTpl(c, ti, -1)">↑</button>
                    <button class="mini ghost" type="button" :disabled="ti === c.templates.length - 1" @click="moveCardTpl(c, ti, 1)">↓</button>
                    <button class="mini danger" type="button" @click="removeCardTpl(c, ti)">移除</button>
                  </span>
                </div>
                <div v-if="!c.templates.length" class="muted">未选择模板（相当于直连）</div>
              </div>
              <div class="rt-addrow">
                <select v-model="cardAddSel[c.id]" @change="addCardTpl(c)">
                  <option value="">+ 添加模板</option>
                  <option v-for="t in templatesNotIn(c)" :key="t.id" :value="t.name">{{ t.name }}</option>
                </select>
                <span v-if="!templates.length" class="muted">暂无已保存模板（请先在「模板卡」页创建）</span>
              </div>
            </div>
            <div v-if="orphanCards.length" class="rt-orphans">
              <div class="rt-subhead">未归属路由的模板卡</div>
              <div v-for="c in orphanCards" :key="c.id" class="rt-orphan-row">
                <span class="badge badge-idle">{{ c.id }}</span>
                <span class="muted">{{ c.templates && c.templates.length ? c.templates.join(' → ') : '未选模板' }}</span>
                <button class="mini" type="button" @click="adoptCard(c)">归属本路由</button>
              </div>
            </div>
          </div>
        </div>
        <div v-else class="panel empty rt-no-route">暂无路由。点击左侧「+ 新建路由」开始配置。</div>
      </section>
    </div>

    <!-- 来源与目标管理 -->
    <div v-else-if="mode === 'endpoints'" class="grid2 rt-endpoints">
      <div class="panel rt-endpoint-panel">
        <div class="panel-head">
          <div class="panel-title">
            <span class="panel-dot"></span>
            <h2>来源卡</h2>
            <span class="muted">{{ store.customSources.length }} 个</span>
          </div>
          <button class="mini primary" type="button" @click="addSource">+ 添加来源卡</button>
        </div>
        <div class="rt-hint muted">来源卡用于在路由中快速选择好友或群聊；删除来源卡不会移除路由里已选中的 uid / 群号。</div>
        <div v-if="!store.customSources.length" class="empty">暂无来源卡</div>
        <div v-for="s in store.customSources" :key="s.id" class="rt-endpoint">
          <div class="rt-endpoint-head">
            <div class="segmented">
              <button type="button" :class="{ on: s.type !== 'group' }" @click="setSourceType(s, 'friend')">好友</button>
              <button type="button" :class="{ on: s.type === 'group' }" @click="setSourceType(s, 'group')">群聊</button>
            </div>
            <span class="muted">{{ s.id }}</span>
            <button class="mini danger" type="button" @click="deleteSourceClick(s)">{{ armedKey === 'src:' + s.id ? '再次点击确认删除' : '删除' }}</button>
          </div>
          <template v-if="s.type === 'group'">
            <div class="rt-endpoint-row">
              <span class="rt-k">群聊</span>
              <select :value="s.group_id" @focus="ensureSourceGroups" @change="pickSourceGroup(s, $event.target.value)">
                <option value="">选择群聊…</option>
                <option v-if="s.group_id && !groupAddOptions.some(o => o.value === String(s.group_id))" :value="s.group_id">{{ s.group_name || s.group_id }}（当前）</option>
                <option v-for="g in (store.sourceGroups || [])" :key="g.group_id" :value="g.group_id">{{ g.name || g.group_id }}（{{ g.group_id }}）</option>
              </select>
              <button class="mini" type="button" title="刷新群列表" @click="refreshGroups">↻</button>
            </div>
            <div class="rt-endpoint-row">
              <span class="rt-k">群号</span>
              <input type="text" :value="s.group_id" placeholder="手动输入群号" @input="setSourceGroupId(s, $event.target.value)" />
              <span class="rt-k">群名</span>
              <input type="text" :value="s.group_name || s.nickname" placeholder="群名（可选）" @input="setSourceName(s, $event.target.value)" />
            </div>
          </template>
          <template v-else>
            <div class="rt-endpoint-row">
              <span class="rt-k">好友</span>
              <select :value="s.uid" @focus="ensureFriends" @change="pickSourceFriend(s, $event.target.value)">
                <option value="">选择好友…</option>
                <option v-if="s.uid && !senderAddOptions.some(o => o.value === String(s.uid))" :value="s.uid">{{ s.nickname || s.uid }}（当前）</option>
                <option v-for="f in (store.friends || [])" :key="f.uid" :value="f.uid">{{ f.remark_name || f.nickname || f.uid }}（{{ f.uid }}）</option>
              </select>
              <button class="mini" type="button" title="刷新好友列表" @click="refreshFriends">↻</button>
            </div>
            <div class="rt-endpoint-row">
              <span class="rt-k">UID</span>
              <input type="text" :value="s.uid" placeholder="手动输入 uid" @input="setSourceUid(s, $event.target.value)" />
              <span class="rt-k">昵称</span>
              <input type="text" :value="s.nickname" placeholder="昵称（可选）" @input="setSourceName(s, $event.target.value)" />
            </div>
          </template>
        </div>
      </div>

      <div class="panel rt-endpoint-panel">
        <div class="panel-head">
          <div class="panel-title">
            <span class="panel-dot"></span>
            <h2>目标卡</h2>
            <span class="muted">{{ targetList.length }} 个 · {{ store.advancedTargets ? '高级模式' : '简单模式' }}</span>
          </div>
          <div class="rt-head-actions">
            <label class="switch" title="高级目标卡：每个目标卡直接配置平台实例 + 群号">
              <input type="checkbox" :checked="store.advancedTargets" @change="toggleAdvanced" />
              <span class="switch-track"><span class="switch-thumb"></span></span>
              <span class="switch-text">高级目标卡</span>
            </label>
            <button class="mini primary" type="button" @click="addTarget">+ 添加目标卡</button>
          </div>
        </div>
        <div class="rt-hint muted">修改目标卡会自动同步所有路由里对它的引用（targets / tgt_cards）；删除目标卡会从路由中移除对应目标。</div>
        <div v-if="!targetList.length" class="empty">暂无目标卡</div>
        <div v-for="t in targetList" :key="t.id" class="rt-endpoint">
          <div class="rt-endpoint-head">
            <span class="badge badge-accent rt-umo">{{ umoOf(t) }}</span>
            <span class="muted">{{ countRoutesForTarget(umoOf(t)) }} 条路由指向</span>
            <button class="mini danger" type="button" @click="deleteTargetClick(t)">{{ armedKey === 'tgt:' + t.id ? '再次点击确认删除' : '删除' }}</button>
          </div>
          <div class="rt-endpoint-row">
            <span class="rt-k">平台实例</span>
            <select :value="t.adapter || 'aiocqhttp'" @change="setTargetAdapter(t, $event.target.value)">
              <option v-if="!store.platforms.length" value="aiocqhttp">OneBot（未检测到实例）</option>
              <option v-if="t.adapter && !store.platforms.some(p => p.id === t.adapter)" :value="t.adapter">{{ t.adapter }}（已失效）</option>
              <option v-for="p in store.platforms" :key="p.id" :value="p.id">{{ p.name || p.type || p.id }}{{ p.type && p.type !== p.name ? '（' + p.type + '）' : '' }}</option>
            </select>
            <button class="mini" type="button" title="刷新平台实例" @click="loadPlatforms()">↻</button>
          </div>
          <template v-if="store.advancedTargets">
            <div class="rt-endpoint-row">
              <span class="rt-k">群号</span>
              <select
                v-if="store.groups.length && store.groupsPlatform === (t.adapter || 'aiocqhttp')"
                :value="t.group"
                @change="updateTarget(t, { group: $event.target.value })"
              >
                <option value="">选择群…</option>
                <option v-for="g in store.groups" :key="g.group_id" :value="g.group_id">{{ g.group_name || ('群 ' + g.group_id) }}（{{ g.group_id }}）</option>
              </select>
              <input v-else type="text" :value="t.group" placeholder="群号" @input="updateTarget(t, { group: $event.target.value })" />
              <button class="mini" type="button" title="加载该平台群列表" @click="loadGroups(t.adapter || 'aiocqhttp')">↻ 群列表</button>
            </div>
          </template>
          <template v-else>
            <div class="rt-endpoint-row">
              <span class="rt-k">目标类型</span>
              <select :value="targetKind(t)" @change="setTargetKind(t, $event.target.value)">
                <option value="group">群聊</option>
                <option value="private" :disabled="isOfficialAdapter(t.adapter)">私聊</option>
              </select>
              <span class="rt-k">{{ targetKind(t) === 'private' ? 'OpenID' : '群号' }}</span>
              <select
                v-if="targetKind(t) === 'group' && store.groups.length && store.groupsPlatform === (t.adapter || 'aiocqhttp')"
                :value="t.value"
                @change="updateTarget(t, { value: $event.target.value })"
              >
                <option value="">选择群…</option>
                <option v-for="g in store.groups" :key="g.group_id" :value="g.group_id">{{ g.group_name || ('群 ' + g.group_id) }}（{{ g.group_id }}）</option>
              </select>
              <input
                v-else
                type="text"
                :value="t.value"
                :placeholder="targetKind(t) === 'private' ? 'OpenID' : (store.groupsDetail || '群号')"
                @input="updateTarget(t, { value: $event.target.value })"
              />
              <button class="mini" type="button" title="加载该平台群列表" @click="loadGroups(t.adapter || 'aiocqhttp')">↻ 群列表</button>
            </div>
            <div v-if="(store.umos || []).length" class="rt-endpoint-row">
              <span class="rt-k">已记录会话</span>
              <select :value="umoOf(t)" @change="pickUmo(t, $event.target.value)">
                <option value="">选择已记录会话…</option>
                <option v-for="u in store.umos" :key="u.umo || u" :value="u.umo || u">{{ u.display_name || u.umo || u }}</option>
              </select>
            </div>
          </template>
        </div>
      </div>
    </div>

    <!-- 只读拓扑总览 -->
    <div v-else class="panel panel-flush routes-panel">
      <TopologyFlow readonly />
    </div>
  </section>
</template>

<style scoped>
.routes-toolbar { flex-wrap: wrap; }
.rt-layout {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}
.rt-list-panel { padding: 14px; position: sticky; top: 76px; }
.rt-list-panel .panel-head { margin-bottom: 10px; }
.rt-list { display: flex; flex-direction: column; gap: 6px; max-height: 60vh; overflow: auto; }
.rt-item {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 4px;
  text-align: left;
  padding: 9px 10px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--bg-soft);
  color: var(--text);
  cursor: pointer;
}
.rt-item:hover { border-color: var(--accent); color: var(--text); }
.rt-item.active { border-color: var(--accent); background: var(--accent-soft); box-shadow: 0 0 0 1px var(--accent) inset; }
.rt-item-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.rt-item-name { font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.rt-item-sub { font-size: 11.5px; }
.rt-list-hint { margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--border); line-height: 1.5; }

.rt-editor { min-width: 0; }
.rt-editor-panel { padding: 16px; display: flex; flex-direction: column; gap: 16px; }
.rt-editor-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.rt-name-input { flex: 1 1 220px; font-size: 14px; font-weight: 600; padding: 8px 10px; }
.rt-head-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }

.rt-section { border-top: 1px solid var(--border); padding-top: 14px; display: flex; flex-direction: column; gap: 10px; }
.rt-section:first-of-type { border-top: none; padding-top: 0; }
.rt-section h3 { font-size: 13px; font-weight: 700; display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.rt-section h3 .muted { font-weight: 400; }
.rt-section-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }

.rt-chips { gap: 6px; }
.rt-chip {
  padding: 4px 12px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--bg-soft);
  color: var(--muted);
  font-size: 12px;
  cursor: pointer;
  user-select: none;
}
.rt-chip:hover { border-color: var(--accent); color: var(--text); }
.rt-chip.on { background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 600; }
html[data-theme="dark"] .rt-chip.on { color: #06202a; }

.rt-subsec { display: flex; flex-direction: column; gap: 7px; padding: 10px 12px; border: 1px solid var(--border); border-radius: 12px; background: var(--bg-soft); }
.rt-subhead { display: flex; align-items: baseline; gap: 8px; font-size: 12.5px; font-weight: 600; }
.rt-addrow { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.rt-addrow select, .rt-addrow input { flex: 1 1 180px; min-width: 0; padding: 6px 8px; font-size: 12.5px; }
.rt-addrow button { flex: none; }
.rt-hint { font-size: 11.5px; line-height: 1.6; }

.rt-target-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-soft);
}
.rt-target-main { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; flex: 1 1 240px; }
.rt-umo { font-family: var(--mono); font-size: 11px; word-break: break-all; }
.rt-target-name { font-size: 12px; }
.rt-target-card { display: flex; align-items: center; gap: 6px; flex: 1 1 260px; min-width: 0; }
.rt-target-card select { flex: 1; min-width: 0; padding: 6px 8px; font-size: 12px; }
.rt-k { font-size: 11.5px; color: var(--muted); flex: none; white-space: nowrap; }
.rt-mini-empty { padding: 8px 0; text-align: left; }

.rt-card { display: flex; flex-direction: column; gap: 8px; padding: 10px 12px; border: 1px solid var(--border); border-radius: 12px; background: var(--bg-soft); }
.rt-card-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rt-card-head .mini.danger { margin-left: auto; }
.rt-card-tpls { display: flex; flex-direction: column; gap: 5px; }
.rt-card-tpl {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 5px 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--card);
}
.rt-card-tpl-name { font-size: 12.5px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rt-card-tpl-ops { display: flex; align-items: center; gap: 3px; flex: none; }
.rt-orphans { display: flex; flex-direction: column; gap: 6px; padding-top: 6px; border-top: 1px dashed var(--border); }
.rt-orphan-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

/* 来源与目标 */
.rt-endpoints { align-items: start; }
.rt-endpoint-panel { padding: 14px; display: flex; flex-direction: column; gap: 10px; }
.rt-endpoint { display: flex; flex-direction: column; gap: 8px; padding: 10px 12px; border: 1px solid var(--border); border-radius: 12px; background: var(--bg-soft); }
.rt-endpoint-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.rt-endpoint-head .mini.danger { margin-left: auto; }
.rt-endpoint-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.rt-endpoint-row select, .rt-endpoint-row input { flex: 1 1 140px; min-width: 0; padding: 6px 8px; font-size: 12.5px; }

.routes-panel { overflow: hidden; }

@media (max-width: 1024px) {
  .rt-layout { grid-template-columns: 1fr; }
  .rt-list-panel { position: static; }
  .rt-list { max-height: 240px; }
}
@media (max-width: 768px) {
  .rt-endpoint-panel .panel-head { flex-wrap: wrap; gap: 8px; }
  .rt-head-actions { width: 100%; }
  .rt-target-card { flex: 1 1 100%; }
}
</style>

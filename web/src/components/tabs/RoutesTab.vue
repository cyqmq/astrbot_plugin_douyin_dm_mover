<script setup>
// 转发规则页：路由（谁的什么消息 → 哪个 QQ 群 → 用哪张模板卡）+ 来源卡 + 目标卡。
// 改动经 scheduleLiveSave() 静默自动保存（config/set no_reload）。
import { computed, onMounted, ref, watch } from 'vue'
import { store, ROUTE_TYPES, ADAPTER_NAMES, toast, apiGet } from '../../composables/store.js'
import { scheduleLiveSave, loadFriends, loadSourceGroups, loadPlatforms, loadUmOs } from '../../composables/actions.js'

const mode = ref('routes')
const selectedIndex = ref(0)
const templates = ref([])
const targetPick = ref('')
const senderPick = ref('')
const groupPick = ref('')
const senderManual = ref('')
const groupManual = ref('')
const cardTplPick = ref({})
let liveReady = false
let seq = 0

// ---- 目标卡 ----
const targetList = computed(() => (store.advancedTargets ? store.customTargets : store.simpleTargets))
const umoOf = (t) => {
  const ad = t.adapter || 'aiocqhttp'
  if ('kind' in t) return ad + ':' + (t.kind === 'private' ? 'PrivateMessage' : 'GroupMessage') + ':' + (t.value || '')
  return ad + ':GroupMessage:' + (t.group || '')
}
const targetByUmo = umo => targetList.value.find(t => umoOf(t) === umo) || null
function targetLabel(t) {
  const ad = t.adapter || 'aiocqhttp'
  const p = (store.platforms || []).find(x => x.id === ad)
  const pname = p ? (p.name || p.type || ad) : (ADAPTER_NAMES[ad] || ad)
  if (store.advancedTargets) return `${pname} · 群聊 · ${t.group || '未填群号'}`
  const kind = t.kind === 'private' ? '私聊' : '群聊'
  return `${pname} · ${kind} · ${t.value || (t.kind === 'private' ? '未填用户' : '未填群号')}`
}
const umoLabel = umo => { const t = targetByUmo(umo); return t ? targetLabel(t) : umo }

// ---- 路由 ----
const route = computed(() => store.routes[selectedIndex.value] || null)
const cardRouteIndex = c => (c && c.routeIndex != null && c.routeIndex !== '' ? Number(c.routeIndex) : null)
const routeCards = computed(() => store.templateCards.filter(c => cardRouteIndex(c) === selectedIndex.value))

function ensureMatch(r) {
  if (!r.match || typeof r.match !== 'object') r.match = { types: [], senders_include: [], groups_include: [] }
  if (!Array.isArray(r.match.types)) r.match.types = []
  if (!Array.isArray(r.match.senders_include)) r.match.senders_include = []
  if (!Array.isArray(r.match.groups_include)) r.match.groups_include = []
  return r.match
}
function routeTypesHas(r, v) {
  return !!(r && r.match && Array.isArray(r.match.types) && r.match.types.includes(v))
}
function toggleType(r, v) {
  const m = ensureMatch(r)
  const i = m.types.indexOf(v)
  if (i >= 0) m.types.splice(i, 1)
  else m.types.push(v)
}
function addMatchValue(r, key, raw) {
  const v = String(raw || '').trim()
  if (!v) { toast('请先选择或填写'); return }
  const m = ensureMatch(r)
  if (m[key].includes(v)) { toast('已经在列表里了'); return }
  m[key].push(v)
}
function removeMatchValue(r, key, v) {
  const m = ensureMatch(r)
  const i = m[key].indexOf(v)
  if (i >= 0) m[key].splice(i, 1)
}
function routeTargets(r) {
  if (!r) return []
  if (Array.isArray(r.targets) && r.targets.length) return r.targets
  return r.target ? [r.target] : []
}
function ensureTargets(r) {
  if (!Array.isArray(r.targets)) r.targets = r.target ? [r.target] : []
  return r.targets
}
function sourceLabel(uid) {
  const s = (store.customSources || []).find(x => x.type !== 'group' && String(x.uid) === String(uid))
  if (s && s.nickname) return s.nickname
  const f = (store.friends || []).find(x => String(x.uid) === String(uid))
  if (f) return f.remark_name || f.nickname || String(uid)
  return '用户 ' + uid
}
function groupLabel(gid) {
  const s = (store.customSources || []).find(x => x.type === 'group' && String(x.group_id) === String(gid))
  if (s && (s.group_name || s.nickname)) return s.group_name || s.nickname
  const g = (store.sourceGroups || []).find(x => String(x.group_id) === String(gid))
  if (g) return g.name || ('群 ' + gid)
  return '群 ' + gid
}

const senderOptions = computed(() => {
  const out = []
  const seen = new Set()
  ;(store.customSources || []).filter(s => s.type !== 'group' && s.uid).forEach(s => {
    const uid = String(s.uid)
    if (seen.has(uid)) return
    seen.add(uid)
    out.push({ value: uid, label: s.nickname || ('用户 ' + uid) })
  })
  ;(store.friends || []).filter(f => f.uid).forEach(f => {
    const uid = String(f.uid)
    if (seen.has(uid)) return
    seen.add(uid)
    out.push({ value: uid, label: f.remark_name || f.nickname || ('用户 ' + uid) })
  })
  return out
})
const groupOptions = computed(() => {
  const out = []
  const seen = new Set()
  ;(store.customSources || []).filter(s => s.type === 'group' && s.group_id).forEach(s => {
    const gid = String(s.group_id)
    if (seen.has(gid)) return
    seen.add(gid)
    out.push({ value: gid, label: s.group_name || s.nickname || ('群 ' + gid) })
  })
  ;(store.sourceGroups || []).filter(g => g.group_id).forEach(g => {
    const gid = String(g.group_id)
    if (seen.has(gid)) return
    seen.add(gid)
    out.push({ value: gid, label: g.name || ('群 ' + gid) })
  })
  return out
})
const targetOptions = computed(() => {
  const have = new Set(route.value ? routeTargets(route.value) : [])
  return targetList.value.filter(t => {
    const umo = umoOf(t)
    return umo.split(':')[2] && !have.has(umo)
  }).map(t => ({ value: umoOf(t), label: targetLabel(t) }))
})

function addRoute() {
  seq += 1
  store.routes.push({
    name: '新规则 ' + (store.routes.length + 1),
    target: '', targets: [], pos: null,
    match: { types: ['text', 'video_card'], senders_include: [], groups_include: [] }
  })
  selectedIndex.value = store.routes.length - 1
  targetPick.value = ''
}
function deleteRoute(i) {
  if (!window.confirm('确定删除这条转发规则吗？')) return
  store.routes.splice(i, 1)
  store.templateCards.forEach(c => {
    const ri = cardRouteIndex(c)
    if (ri == null) return
    if (ri === i) c.routeIndex = null
    else if (ri > i) c.routeIndex = ri - 1
  })
  if (selectedIndex.value >= store.routes.length) selectedIndex.value = Math.max(0, store.routes.length - 1)
  else if (selectedIndex.value > i) selectedIndex.value -= 1
}
function addSender() { addMatchValue(route.value, 'senders_include', senderPick.value); senderPick.value = '' }
function addSenderManual() { addMatchValue(route.value, 'senders_include', senderManual.value); senderManual.value = '' }
function addGroup() { addMatchValue(route.value, 'groups_include', groupPick.value); groupPick.value = '' }
function addGroupManual() { addMatchValue(route.value, 'groups_include', groupManual.value); groupManual.value = '' }

function addRouteTarget() {
  const r = route.value
  if (!r || !targetPick.value) return
  const list = ensureTargets(r)
  if (!list.includes(targetPick.value)) list.push(targetPick.value)
  targetPick.value = ''
}
function removeRouteTarget(r, umo) {
  const list = ensureTargets(r)
  const i = list.indexOf(umo)
  if (i >= 0) list.splice(i, 1)
  if (r.target === umo) r.target = ''
  if (r.tgt_cards) delete r.tgt_cards[umo]
}
function cardFor(r, umo) { return (r && r.tgt_cards && r.tgt_cards[umo]) || '' }
function setCardFor(r, umo, cardId) {
  if (!r.tgt_cards || typeof r.tgt_cards !== 'object') r.tgt_cards = {}
  if (cardId) r.tgt_cards[umo] = cardId
  else delete r.tgt_cards[umo]
}
function cardLabel(c) {
  const tpls = (c.templates || []).length ? c.templates.join(' → ') : '未选模板'
  return `${c.id} · ${tpls}${c.enabled === false ? '（停用）' : ''}`
}

// 模板卡实体
function addCard() {
  if (!route.value) return
  seq += 1
  store.templateCards.push({ id: 'tc' + Date.now().toString(36) + '_' + seq, enabled: true, templates: [], routeIndex: selectedIndex.value, pos: null })
}
function deleteCard(c) {
  if (!window.confirm('确定删除这张模板卡吗？')) return
  const i = store.templateCards.indexOf(c)
  if (i >= 0) store.templateCards.splice(i, 1)
  store.routes.forEach(r => {
    if (!r.tgt_cards) return
    Object.keys(r.tgt_cards).forEach(k => { if (r.tgt_cards[k] === c.id) delete r.tgt_cards[k] })
  })
}
function addCardTpl(c) {
  const name = cardTplPick.value[c.id]
  if (name && !c.templates.includes(name)) c.templates.push(name)
  cardTplPick.value[c.id] = ''
}
function removeCardTpl(c, i) { c.templates.splice(i, 1) }
function moveCardTpl(c, i, d) {
  const j = i + d
  if (j < 0 || j >= c.templates.length) return
  const tmp = c.templates[i]; c.templates[i] = c.templates[j]; c.templates[j] = tmp
}

// 来源卡
function addSource() {
  const ids = new Set((store.customSources || []).map(s => s.id))
  let n = 1
  while (ids.has('src' + n)) n++
  store.customSources.push({ id: 'src' + n, uid: '', nickname: '', type: 'friend', group_id: '', group_name: '', pos: null })
}
function deleteSource(s) {
  if (!window.confirm('确定删除这个来源吗？')) return
  const i = store.customSources.indexOf(s)
  if (i >= 0) store.customSources.splice(i, 1)
}
function pickSourceFriend(s, uid) {
  if (!uid) return
  const f = (store.friends || []).find(x => String(x.uid) === String(uid))
  s.type = 'friend'; s.uid = String(uid)
  s.nickname = f ? (f.remark_name || f.nickname || '') : s.nickname
  s.group_id = ''; s.group_name = ''
}
function pickSourceGroup(s, gid) {
  if (!gid) return
  const g = (store.sourceGroups || []).find(x => String(x.group_id) === String(gid))
  s.type = 'group'; s.group_id = String(gid)
  s.group_name = g ? (g.name || '') : s.group_name
  s.nickname = s.group_name; s.uid = ''
}
function setSourceName(s, v) {
  s.nickname = v
  if (s.type === 'group') s.group_name = v
}

// 目标卡
function addTarget() {
  seq += 1
  const defAd = (store.platforms[0] && store.platforms[0].id) || 'aiocqhttp'
  if (store.advancedTargets) store.customTargets.push({ id: 'tgt' + Date.now().toString(36) + '_' + seq, adapter: defAd, group: '', pos: null })
  else store.simpleTargets.push({ id: 's' + Date.now().toString(36) + '_' + seq, adapter: defAd, kind: 'group', value: '', pos: null })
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
function deleteTarget(t) {
  if (!window.confirm('确定删除这个目标吗？使用它的规则会一起移除这个目标。')) return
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
function routesUsing(umo) {
  return store.routes.filter(r => (Array.isArray(r.targets) ? r.targets.includes(umo) : r.target === umo)).length
}
const adapterOptions = computed(() => {
  const out = [{ value: 'aiocqhttp', label: 'NapCat（QQ 机器人框架）' }, { value: 'qq_official', label: 'QQ 官方机器人' }]
  ;(store.platforms || []).forEach(p => {
    if (p.id && !out.some(o => o.value === p.id)) out.push({ value: p.id, label: p.name || p.type || p.id })
  })
  return out
})

async function loadTemplateOptions() {
  try {
    const d = await apiGet('templates/get')
    templates.value = d && d.ok && Array.isArray(d.templates) ? d.templates : []
  } catch (_) { templates.value = [] }
}
function templatesNotIn(c) {
  const have = new Set(c.templates || [])
  return templates.value.filter(t => t.name && !have.has(t.name))
}

watch(selectedIndex, () => { targetPick.value = '' })
watch(() => store.routes.length, n => { if (selectedIndex.value >= n) selectedIndex.value = Math.max(0, n - 1) })
watch(() => JSON.stringify({
  r: store.routes, s: store.customSources, ct: store.customTargets, st: store.simpleTargets,
  tc: store.templateCards, a: store.advancedTargets
}), () => { if (liveReady) scheduleLiveSave() })

onMounted(() => {
  loadPlatforms(); loadUmOs(); loadTemplateOptions(); loadFriends(); loadSourceGroups()
  setTimeout(() => { liveReady = true }, 600)
})
</script>

<template>
  <section class="stack">
    <div class="toolbar">
      <div class="seg">
        <button type="button" :class="{ on: mode === 'routes' }" @click="mode = 'routes'">转发规则 <span class="seg-count">{{ store.routes.length }}</span></button>
        <button type="button" :class="{ on: mode === 'sources' }" @click="mode = 'sources'">来源 <span class="seg-count">{{ store.customSources.length }}</span></button>
        <button type="button" :class="{ on: mode === 'targets' }" @click="mode = 'targets'">目标 <span class="seg-count">{{ targetList.length }}</span></button>
      </div>
      <div class="toolbar-actions">
        <span v-if="store.liveSavedAt" class="badge badge-ok">已自动保存 {{ store.liveSavedAt }}</span>
        <span class="muted">修改后会自动保存</span>
      </div>
    </div>

    <!-- 转发规则 -->
    <div v-if="mode === 'routes'" class="route-layout">
      <aside class="card">
        <div class="card-h" style="padding:12px 12px 0">
          <div class="card-title">规则列表</div>
          <button class="btn sm primary" type="button" @click="addRoute">+ 新建规则</button>
        </div>
        <div class="route-list">
          <button v-for="(r, i) in store.routes" :key="i" class="route-item" :class="{ on: i === selectedIndex }" type="button" @click="selectedIndex = i">
            <strong>{{ r.name || ('规则 ' + (i + 1)) }}</strong>
            <small>{{ routeTargets(r).length }} 个目标 · {{ (r.match?.types || []).length || '全部' }} 种消息</small>
          </button>
          <div v-if="!store.routes.length" class="empty">还没有规则，点「新建规则」开始</div>
        </div>
      </aside>

      <div v-if="route" class="card">
        <div class="card-h">
          <div class="card-title">规则设置</div>
          <button class="btn sm danger" type="button" @click="deleteRoute(selectedIndex)">删除这条规则</button>
        </div>
        <div class="card-b">
          <div class="section">
            <div class="field">
              <label class="field-label">规则名称</label>
              <input v-model="route.name" class="input" placeholder="例如：视频卡片 → 福利群">
            </div>
          </div>

          <div class="section">
            <div class="section-title">什么时候转发 <small>不选消息类型表示全部类型都转发</small></div>
            <div class="row wrap">
              <label v-for="[v, label] in ROUTE_TYPES" :key="v" class="chip">
                <input type="checkbox" :checked="routeTypesHas(route, v)" @change="toggleType(route, v)">
                {{ label }}
              </label>
            </div>
          </div>

          <div class="section">
            <div class="section-title">只转发这些好友 <small>留空表示所有好友的私信都转发</small></div>
            <div v-if="(route.match?.senders_include || []).length" class="chips" style="margin-bottom:8px">
              <span v-for="uid in route.match.senders_include" :key="uid" class="chip-item">{{ sourceLabel(uid) }}<button type="button" @click="removeMatchValue(route, 'senders_include', uid)">×</button></span>
            </div>
            <div class="match-row">
              <select v-model="senderPick" class="select">
                <option value="">— 从好友里选 —</option>
                <option v-for="o in senderOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
              </select>
              <button class="btn sm" type="button" @click="addSender">添加</button>
              <input v-model="senderManual" class="input" placeholder="或手动填用户 ID" @keydown.enter="addSenderManual">
              <button class="btn sm" type="button" @click="addSenderManual">添加</button>
            </div>
          </div>

          <div class="section">
            <div class="section-title">只转发这些抖音群聊 <small>留空表示不限群聊</small></div>
            <div v-if="(route.match?.groups_include || []).length" class="chips" style="margin-bottom:8px">
              <span v-for="gid in route.match.groups_include" :key="gid" class="chip-item">{{ groupLabel(gid) }}<button type="button" @click="removeMatchValue(route, 'groups_include', gid)">×</button></span>
            </div>
            <div class="match-row">
              <select v-model="groupPick" class="select">
                <option value="">— 从群聊里选 —</option>
                <option v-for="o in groupOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
              </select>
              <button class="btn sm" type="button" @click="addGroup">添加</button>
              <input v-model="groupManual" class="input" placeholder="或手动填群 ID" @keydown.enter="addGroupManual">
              <button class="btn sm" type="button" @click="addGroupManual">添加</button>
            </div>
          </div>

          <div class="section">
            <div class="section-title">转发到哪些 QQ 目标 <small>可同时发到多个群 / 私聊</small></div>
            <div v-for="umo in routeTargets(route)" :key="umo" class="target-item">
              <strong class="grow">{{ umoLabel(umo) }}</strong>
              <select class="select" :value="cardFor(route, umo)" @change="setCardFor(route, umo, $event.target.value)" title="这个目标用哪张模板卡">
                <option value="">默认模板</option>
                <option v-for="c in store.templateCards" :key="c.id" :value="c.id">{{ cardLabel(c) }}</option>
              </select>
              <button class="btn sm danger" type="button" @click="removeRouteTarget(route, umo)">移除</button>
            </div>
            <div class="match-row">
              <select v-model="targetPick" class="select">
                <option value="">— 选择要转发到的群 / 私聊 —</option>
                <option v-for="o in targetOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
              </select>
              <button class="btn sm" type="button" @click="addRouteTarget">添加目标</button>
              <button class="btn sm ghost" type="button" @click="mode = 'targets'">管理目标</button>
            </div>
            <p v-if="!targetList.length" class="hint">还没有可选的 QQ 目标，请先到「目标」里添加一个群或私聊。</p>
          </div>

          <div class="section">
            <div class="section-title">这条规则使用的模板卡 <small>一条消息按卡片里的模板顺序依次渲染，发到对应目标</small></div>
            <div v-for="c in routeCards" :key="c.id" class="card-line">
              <span class="badge badge-accent">{{ c.id }}</span>
              <span class="chips grow">
                <span v-for="(t, ti) in c.templates" :key="t" class="chip-item">
                  {{ t }}
                  <button type="button" title="上移" :disabled="ti === 0" @click="moveCardTpl(c, ti, -1)">↑</button>
                  <button type="button" title="移除" @click="removeCardTpl(c, ti)">×</button>
                </span>
                <span v-if="!c.templates.length" class="muted">还没有选模板</span>
              </span>
              <select class="select" style="width:auto" :value="cardTplPick[c.id] || ''" @change="cardTplPick[c.id] = $event.target.value">
                <option value="">— 添加模板 —</option>
                <option v-for="t in templatesNotIn(c)" :key="t.name" :value="t.name">{{ t.name }}</option>
              </select>
              <button class="btn sm" type="button" @click="addCardTpl(c)">添加</button>
              <button class="btn sm danger" type="button" @click="deleteCard(c)">删除卡片</button>
            </div>
            <button class="btn sm" type="button" @click="addCard">+ 为这条规则新建模板卡</button>
          </div>
        </div>
      </div>
      <div v-else class="card empty">还没有转发规则。点左侧「+ 新建规则」创建第一条。</div>
    </div>

    <!-- 来源 -->
    <div v-if="mode === 'sources'" class="stack">
      <div class="row between">
        <p class="hint" style="margin:0">来源用于在「转发规则」里快速选择好友或群聊。添加后也可以直接在规则里勾选。</p>
        <button class="btn sm primary" type="button" @click="addSource">+ 添加来源</button>
      </div>
      <div class="grid2">
        <div v-for="s in store.customSources" :key="s.id" class="card">
          <div class="card-b col">
            <div class="row between">
              <span class="badge badge-accent">{{ s.type === 'group' ? '抖音群聊' : '抖音好友' }}</span>
              <button class="btn sm danger" type="button" @click="deleteSource(s)">删除</button>
            </div>
            <template v-if="s.type === 'group'">
              <select class="select" :value="s.group_id" @change="pickSourceGroup(s, $event.target.value)">
                <option value="">— 选择群聊 —</option>
                <option v-for="g in (store.sourceGroups || [])" :key="g.group_id" :value="g.group_id">{{ g.name || ('群 ' + g.group_id) }}</option>
              </select>
              <input class="input" :value="s.group_name || s.nickname" placeholder="群名（可手动改）" @input="setSourceName(s, $event.target.value)">
            </template>
            <template v-else>
              <select class="select" :value="s.uid" @change="pickSourceFriend(s, $event.target.value)">
                <option value="">— 选择好友 —</option>
                <option v-for="f in (store.friends || [])" :key="f.uid" :value="f.uid">{{ f.remark_name || f.nickname || f.uid }}</option>
              </select>
              <input class="input" :value="s.nickname" placeholder="备注名（可手动改）" @input="setSourceName(s, $event.target.value)">
            </template>
          </div>
        </div>
      </div>
      <div v-if="!store.customSources.length" class="card empty">还没有来源</div>
    </div>

    <!-- 目标 -->
    <div v-if="mode === 'targets'" class="stack">
      <div class="row between">
        <p class="hint" style="margin:0">这里是能收到转发的 QQ 群或私聊。群号可从机器人已经加入的群列表里选，也可以手动填写。</p>
        <button class="btn sm primary" type="button" @click="addTarget">+ 添加目标</button>
      </div>
      <div class="grid2">
        <div v-for="t in targetList" :key="t.id" class="card">
          <div class="card-b col">
            <div class="row between">
              <strong>{{ targetLabel(t) }}</strong>
              <button class="btn sm danger" type="button" @click="deleteTarget(t)">删除</button>
            </div>
            <div class="row wrap">
              <select class="select" style="flex:1;min-width:120px" :value="t.adapter || 'aiocqhttp'" @change="updateTarget(t, { adapter: $event.target.value })">
                <option v-for="o in adapterOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
              </select>
              <template v-if="store.advancedTargets">
                <input class="input" style="flex:1;min-width:120px" :value="t.group || ''" placeholder="群号" @input="updateTarget(t, { group: $event.target.value.trim() })">
              </template>
              <template v-else>
                <select class="select" style="width:auto" :value="t.kind || 'group'" @change="updateTarget(t, { kind: $event.target.value })">
                  <option value="group">QQ 群</option>
                  <option value="private">QQ 私聊</option>
                </select>
                <input class="input" style="flex:1;min-width:120px" :value="t.value || ''" :placeholder="t.kind === 'private' ? '对方 QQ 号' : 'QQ 群号'" @input="updateTarget(t, { value: $event.target.value.trim() })">
              </template>
            </div>
            <div class="hint">被 {{ routesUsing(umoOf(t)) }} 条转发规则使用</div>
          </div>
        </div>
      </div>
      <div v-if="!targetList.length" class="card empty">还没有目标，点「添加目标」添加一个 QQ 群或私聊</div>
    </div>
  </section>
</template>

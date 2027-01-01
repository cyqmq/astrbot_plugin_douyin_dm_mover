<script setup>
// 转发规则页：转发规则（句子卡片 + 抽屉编辑）/ QQ 目标 / 抖音好友 / 抖音群聊。
// 改动经 scheduleLiveSave() 静默自动保存（config/set no_reload）。
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { store, ROUTE_TYPES, ADAPTER_NAMES, typeName, toast, apiGet, ICONS } from '../../composables/store.js'
import {
  scheduleLiveSave, loadFriends, loadSourceGroups, loadPlatforms, loadUmOs, followFriend, importCookies
} from '../../composables/actions.js'

const templates = ref([])
const editIndex = ref(-1)
const drawerOpen = ref(false)
const targetPick = ref('')
const senderPick = ref('')
const senderManual = ref('')
const cardTplPick = ref({})
const friendQ = ref('')
const groupQ = ref('')
const selGroup = ref(null)
const showImport = ref(false)
const importing = ref(false)
const followed = reactive({})
const imp = reactive({ cookie_str: '', ts_sign: '', private_key: '', client_cert: '', server_cert: '' })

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
const adapterOptions = computed(() => {
  const out = [{ value: 'aiocqhttp', label: 'NapCat（QQ 机器人框架）' }, { value: 'qq_official', label: 'QQ 官方机器人' }]
  ;(store.platforms || []).forEach(p => {
    if (p.id && !out.some(o => o.value === p.id)) out.push({ value: p.id, label: p.name || p.type || p.id })
  })
  return out
})

// ---- 规则 ----
const rule = computed(() => store.routes[editIndex.value] || null)
const routeCards = computed(() => store.templateCards.filter(c => cardRouteIndex(c) === editIndex.value))
const cardRouteIndex = c => (c && c.routeIndex != null && c.routeIndex !== '' ? Number(c.routeIndex) : null)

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

// 句子摘要
function senderSummary(r) {
  const list = (r.match && r.match.senders_include) || []
  if (!list.length) return '所有好友'
  const names = list.map(sourceLabel)
  return names.length > 2 ? `${names.slice(0, 2).join('、')} 等 ${names.length} 人` : names.join('、')
}
function typeLabels(r) {
  const types = (r.match && r.match.types) || []
  if (!types.length) return ['所有类型']
  return types.map(v => (ROUTE_TYPES.find(x => x[0] === v) || [v, v])[1])
}
function cardSummary(r) {
  const cards = store.templateCards.filter(c => cardRouteIndex(c) === store.routes.indexOf(r))
  if (!cards.length) return '默认模板'
  const names = cards.flatMap(c => c.templates || [])
  return names.length ? names.join(' → ') : '模板卡（未选模板）'
}
function groupSummary(r) {
  const list = (r.match && r.match.groups_include) || []
  return list.map(groupLabel)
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
  const have = new Set(rule.value ? routeTargets(rule.value) : [])
  return targetList.value.filter(t => {
    const umo = umoOf(t)
    return umo.split(':')[2] && !have.has(umo)
  }).map(t => ({ value: umoOf(t), label: targetLabel(t) }))
})

function openEdit(i) {
  editIndex.value = i
  targetPick.value = ''
  drawerOpen.value = true
}
function addRoute() {
  seq += 1
  store.routes.push({
    name: '新规则 ' + (store.routes.length + 1),
    target: '', targets: [], pos: null,
    match: { types: [], senders_include: [], groups_include: [] }
  })
  openEdit(store.routes.length - 1)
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
  if (drawerOpen.value) drawerOpen.value = false
  if (editIndex.value >= store.routes.length) editIndex.value = Math.max(0, store.routes.length - 1)
  else if (editIndex.value > i) editIndex.value -= 1
}
function addSender() { addMatchValue(rule.value, 'senders_include', senderPick.value); senderPick.value = '' }
function addSenderManual() { addMatchValue(rule.value, 'senders_include', senderManual.value); senderManual.value = '' }
function addGroup() { addMatchValue(rule.value, 'groups_include', groupPick.value); groupPick.value = '' }
function addGroupManual() { addMatchValue(rule.value, 'groups_include', groupManual.value); groupManual.value = '' }
const groupPick = ref('')
const groupManual = ref('')

function addRouteTarget() {
  const r = rule.value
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
  if (!rule.value) return
  seq += 1
  store.templateCards.push({ id: 'tc' + Date.now().toString(36) + '_' + seq, enabled: true, templates: [], routeIndex: editIndex.value, pos: null })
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
function templatesNotIn(c) {
  const have = new Set(c.templates || [])
  return templates.value.filter(t => t.name && !have.has(t.name))
}

// 目标卡操作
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

// ---- 好友 ----
const filteredFriends = computed(() => {
  const s = friendQ.value.trim().toLowerCase()
  const list = store.friends || []
  if (!s) return list
  return list.filter(f =>
    (f.nickname || '').toLowerCase().includes(s) ||
    (f.remark_name || '').toLowerCase().includes(s) ||
    String(f.uid || '').toLowerCase().includes(s))
})
async function doFollow(f) {
  if (!f || followed[f.uid]) return
  if (await followFriend(f)) followed[f.uid] = true
}
function friendState(f) {
  if (followed[f.uid]) return '已回关'
  const fs = Number(f.follow_status || 0)
  const fs2 = Number(f.follower_status || 0)
  if (fs >= 1 && fs2) return '互相关注'
  if (fs >= 1) return '已关注'
  return ''
}
function onFriendFocus() {
  const stale = Date.now() - (store.friendsLoadedAt || 0) > 30000
  if ((!store.friends.length || stale) && !store.friendsLoading) loadFriends(true)
}
async function doImport() {
  if (!imp.cookie_str.trim()) { store.friendsDetail = '请先粘贴 Cookie'; return }
  importing.value = true
  const ok = await importCookies({ ...imp })
  importing.value = false
  if (ok) {
    showImport.value = false
    imp.cookie_str = ''; imp.ts_sign = ''; imp.private_key = ''; imp.client_cert = ''; imp.server_cert = ''
    loadFriends(true)
  }
}

// ---- 群聊 ----
const filteredGroups = computed(() => {
  const s = groupQ.value.trim().toLowerCase()
  const list = store.sourceGroups || []
  if (!s) return list
  return list.filter(g => (g.name || '').toLowerCase().includes(s) || String(g.group_id || '').toLowerCase().includes(s))
})
const ROLE = { 1: '群主', 2: '管理员', 3: '成员' }
const roleOf = r => ROLE[Number(r || 0)] || '成员'
function toggleGroup(g) { selGroup.value = (selGroup.value && selGroup.value.group_id === g.group_id) ? null : g }

async function loadTemplateOptions() {
  try {
    const d = await apiGet('templates/get')
    templates.value = d && d.ok && Array.isArray(d.templates) ? d.templates : []
  } catch (_) { templates.value = [] }
}

watch(() => store.routes.length, n => { if (editIndex.value >= n) editIndex.value = Math.max(0, n - 1) })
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
    <div class="page-head">
      <div>
        <h1>转发规则</h1>
        <p>谁的什么消息，转发到哪个 QQ，用哪套模板。修改后会自动保存。</p>
      </div>
      <div class="page-actions">
        <span v-if="store.liveSavedAt" class="pill pill-ok">已自动保存 {{ store.liveSavedAt }}</span>
        <button v-if="store.rulesTab === 'rules'" class="btn primary" type="button" @click="addRoute">
          <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path :d="ICONS.plus"/></svg>
          新建规则
        </button>
      </div>
    </div>

    <div class="subtabs">
      <button class="subtab" :class="{ on: store.rulesTab === 'rules' }" type="button" @click="store.rulesTab = 'rules'">
        转发规则 <span class="seg-count">{{ store.routes.length }}</span>
      </button>
      <button class="subtab" :class="{ on: store.rulesTab === 'targets' }" type="button" @click="store.rulesTab = 'targets'">
        QQ 目标 <span class="seg-count">{{ targetList.length }}</span>
      </button>
      <button class="subtab" :class="{ on: store.rulesTab === 'friends' }" type="button" @click="store.rulesTab = 'friends'">
        抖音好友 <span class="seg-count">{{ store.friends.length }}</span>
      </button>
      <button class="subtab" :class="{ on: store.rulesTab === 'groups' }" type="button" @click="store.rulesTab = 'groups'">
        抖音群聊 <span class="seg-count">{{ store.sourceGroups.length }}</span>
      </button>
    </div>

    <!-- 转发规则 -->
    <div v-if="store.rulesTab === 'rules'" class="rule-list">
      <article v-for="(r, i) in store.routes" :key="i" class="rule-card">
        <span class="rule-num">{{ i + 1 }}</span>
        <div class="rule-sentence">
          <div class="rule-name">
            {{ r.name || ('规则 ' + (i + 1)) }}
            <span v-if="!routeTargets(r).length" class="pill pill-warn">还没设置目标</span>
          </div>
          <div class="rule-desc">
            <span>当</span>
            <b>{{ senderSummary(r) }}</b>
            <span>发来</span>
            <span v-for="t in typeLabels(r)" :key="t" class="pill">{{ t }}</span>
            <span>私信</span>
            <span class="arrow">→</span>
            <span>转发到</span>
            <span v-for="u in routeTargets(r)" :key="u" class="pill pill-qq">{{ umoLabel(u) }}</span>
            <template v-if="groupSummary(r).length">
              <span class="arrow">·</span>
              <span>只限群聊</span>
              <span v-for="g in groupSummary(r)" :key="g" class="pill">{{ g }}</span>
            </template>
            <span class="muted">· 模板：{{ cardSummary(r) }}</span>
          </div>
        </div>
        <div class="rule-actions">
          <button class="btn sm" type="button" @click="openEdit(i)">编辑</button>
          <button class="btn sm danger" type="button" @click="deleteRoute(i)">删除</button>
        </div>
      </article>
      <div v-if="!store.routes.length" class="card empty">还没有转发规则，点右上角「新建规则」创建第一条</div>
    </div>

    <!-- QQ 目标 -->
    <div v-if="store.rulesTab === 'targets'" class="stack">
      <p class="hint">这里是能收到转发的 QQ 群或私聊。群号可以从机器人已经加入的群列表里选，也可以手动填写。</p>
      <div class="grid-auto">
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
        <button class="card person" type="button" style="justify-content:center;min-height:120px;border-style:dashed;box-shadow:none;color:var(--text-2)" @click="addTarget">
          <span class="row" style="gap:6px"><svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path :d="ICONS.plus"/></svg> 添加 QQ 目标</span>
        </button>
      </div>
    </div>

    <!-- 抖音好友 -->
    <div v-if="store.rulesTab === 'friends'" class="stack">
      <div class="toolbar">
        <div class="search">
          <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path :d="ICONS.search"/></svg>
          <input v-model="friendQ" class="input" type="search" placeholder="搜索昵称 / 备注…" @focus="onFriendFocus">
        </div>
        <div class="toolbar-actions">
          <span class="muted small">{{ store.friends.length }} 位好友</span>
          <button class="btn sm" type="button" @click="loadFriends(true)">刷新</button>
          <button class="btn sm" type="button" @click="showImport = !showImport">{{ showImport ? '收起' : '导入网页登录状态' }}</button>
        </div>
      </div>

      <div v-if="showImport" class="card">
        <div class="card-h">
          <div class="card-title">导入网页登录状态</div>
          <button class="btn sm ghost" type="button" @click="showImport = false">取消</button>
        </div>
        <div class="card-b col">
          <p class="hint">部分好友数据（关注 / 粉丝）需要浏览器打开 www.douyin.com 登录后复制完整 Cookie 串粘贴到这里；下面的票据一般不用填。</p>
          <textarea v-model="imp.cookie_str" class="textarea" rows="4" spellcheck="false" placeholder="粘贴 Cookie 串（含 sessionid）"></textarea>
          <div class="grid2">
            <input v-model="imp.ts_sign" class="input" type="text" placeholder="ts_sign（可选）">
            <input v-model="imp.client_cert" class="input" type="text" placeholder="client_cert（可选）">
            <input v-model="imp.private_key" class="input" type="text" placeholder="private_key（可选）">
            <input v-model="imp.server_cert" class="input" type="text" placeholder="server_cert（可选）">
          </div>
          <div class="row">
            <button class="btn primary" type="button" :disabled="importing" @click="doImport">{{ importing ? '导入中…' : '导入' }}</button>
            <button class="btn" type="button" @click="showImport = false">取消</button>
          </div>
        </div>
      </div>

      <div v-if="store.friendsDetail" class="alert">{{ store.friendsDetail }}</div>

      <div class="people-grid">
        <div v-for="f in filteredFriends" :key="f.uid" class="person">
          <span class="avatar">{{ (f.nickname || f.remark_name || '好').slice(0, 1) }}</span>
          <span class="person-main">
            <strong>{{ f.nickname || f.remark_name || '好友' }}</strong>
            <small>{{ f.remark_name && f.nickname && f.remark_name !== f.nickname ? '备注：' + f.remark_name : '抖音好友' }}</small>
          </span>
          <button v-if="!friendState(f)" class="btn sm" type="button" @click="doFollow(f)">回关</button>
          <span v-else class="pill">{{ friendState(f) }}</span>
        </div>
        <div v-if="store.friendsLoading" class="empty">正在加载好友…</div>
        <div v-else-if="!filteredFriends.length" class="empty">{{ store.friendsDetail || '暂无好友（未登录或还没有好友）' }}</div>
      </div>
    </div>

    <!-- 抖音群聊 -->
    <div v-if="store.rulesTab === 'groups'" class="stack">
      <div class="toolbar">
        <div class="search">
          <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path :d="ICONS.search"/></svg>
          <input v-model="groupQ" class="input" type="search" placeholder="搜索群名…">
        </div>
        <div class="toolbar-actions">
          <span class="muted small">{{ store.sourceGroups.length }} 个群聊</span>
          <button class="btn sm" type="button" @click="loadSourceGroups(true)">刷新</button>
        </div>
      </div>

      <div v-if="store.sourceGroupsLoading" class="card empty">正在加载群聊…</div>
      <div v-else-if="!store.sourceGroups.length" class="card empty">暂无群聊（未登录或还没有加入群）</div>
      <template v-else>
        <div class="people-grid">
          <button v-for="g in filteredGroups" :key="g.group_id" class="person" :class="{ on: selGroup && selGroup.group_id === g.group_id }" type="button" @click="toggleGroup(g)">
            <span class="avatar qq">{{ (g.name || '群').slice(0, 1) }}</span>
            <span class="person-main">
              <strong>{{ g.name || '群聊' }}</strong>
              <small>{{ g.member_count || 0 }} 人 · 最近发言：{{ g.last_sender_nickname || '—' }}</small>
            </span>
            <span class="pill">群聊</span>
          </button>
        </div>
        <div v-if="selGroup" class="card">
          <div class="card-h">
            <div class="card-title">{{ selGroup.name || '群聊' }} <span class="muted" style="font-weight:400;font-size:12.5px">{{ selGroup.member_count || 0 }} 人</span></div>
            <button class="btn sm ghost" type="button" @click="selGroup = null">收起</button>
          </div>
          <div class="card-b">
            <div class="people-grid">
              <div v-for="m in (selGroup.members || [])" :key="m.uid" class="person">
                <span class="avatar ink">{{ (m.nickname || '成').slice(0, 1) }}</span>
                <span class="person-main"><strong>{{ m.nickname || m.uid }}</strong></span>
                <span class="pill" :class="{ 'pill-accent': Number(m.role) === 1 }">{{ roleOf(m.role) }}</span>
              </div>
              <div v-if="!(selGroup.members || []).length" class="empty">暂无成员信息</div>
            </div>
          </div>
        </div>
      </template>
    </div>

    <!-- 编辑规则抽屉 -->
    <div class="drawer-mask" :class="{ open: drawerOpen }" @click.self="drawerOpen = false"></div>
    <aside class="drawer" :class="{ open: drawerOpen }">
      <div class="drawer-h">
        <h3>编辑转发规则</h3>
        <button class="icon-btn" type="button" title="关闭" @click="drawerOpen = false">
          <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path :d="ICONS.close"/></svg>
        </button>
      </div>
      <div v-if="rule" class="drawer-b">
        <div class="drawer-sec">
          <div class="sec-title">规则名称</div>
          <input v-model="rule.name" class="input" placeholder="例如：视频卡片 → 福利群">
        </div>

        <div class="drawer-sec">
          <div class="sec-title">谁的私信</div>
          <div class="sec-hint">不选表示所有好友的私信都转发</div>
          <div v-if="(rule.match?.senders_include || []).length" class="chips" style="margin-bottom:8px">
            <span v-for="uid in rule.match.senders_include" :key="uid" class="chip-item">
              {{ sourceLabel(uid) }}<button type="button" @click="removeMatchValue(rule, 'senders_include', uid)">×</button>
            </span>
          </div>
          <div class="match-row">
            <select v-model="senderPick" class="select">
              <option value="">— 从好友里选 —</option>
              <option v-for="o in senderOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
            </select>
            <button class="btn sm" type="button" @click="addSender">添加</button>
          </div>
          <div class="match-row" style="margin-top:8px">
            <input v-model="senderManual" class="input" placeholder="或手动填用户 ID" @keydown.enter="addSenderManual">
            <button class="btn sm" type="button" @click="addSenderManual">添加</button>
          </div>
        </div>

        <div class="drawer-sec">
          <div class="sec-title">只转发这些抖音群聊</div>
          <div class="sec-hint">不选表示不限群聊</div>
          <div v-if="(rule.match?.groups_include || []).length" class="chips" style="margin-bottom:8px">
            <span v-for="gid in rule.match.groups_include" :key="gid" class="chip-item">
              {{ groupLabel(gid) }}<button type="button" @click="removeMatchValue(rule, 'groups_include', gid)">×</button>
            </span>
          </div>
          <div class="match-row">
            <select v-model="groupPick" class="select">
              <option value="">— 从群聊里选 —</option>
              <option v-for="o in groupOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
            </select>
            <button class="btn sm" type="button" @click="addGroup">添加</button>
          </div>
          <div class="match-row" style="margin-top:8px">
            <input v-model="groupManual" class="input" placeholder="或手动填群 ID" @keydown.enter="addGroupManual">
            <button class="btn sm" type="button" @click="addGroupManual">添加</button>
          </div>
        </div>

        <div class="drawer-sec">
          <div class="sec-title">什么类型的消息</div>
          <div class="sec-hint">不选表示所有类型都转发</div>
          <div class="row wrap">
            <label v-for="[v, label] in ROUTE_TYPES" :key="v" class="chip-toggle" :class="{ on: routeTypesHas(rule, v) }">
              <input type="checkbox" :checked="routeTypesHas(rule, v)" @change="toggleType(rule, v)">{{ label }}
            </label>
          </div>
        </div>

        <div class="drawer-sec">
          <div class="sec-title">发到哪些 QQ</div>
          <div class="sec-hint">可以同时发到多个群或私聊，每个目标可选一张模板卡</div>
          <div v-for="umo in routeTargets(rule)" :key="umo" class="target-row">
            <strong class="grow">{{ umoLabel(umo) }}</strong>
            <select class="select sm" style="width:auto;max-width:170px" :value="cardFor(rule, umo)" @change="setCardFor(rule, umo, $event.target.value)" title="这个目标用哪张模板卡">
              <option value="">默认模板</option>
              <option v-for="c in store.templateCards" :key="c.id" :value="c.id">{{ cardLabel(c) }}</option>
            </select>
            <button class="btn sm danger" type="button" @click="removeRouteTarget(rule, umo)">移除</button>
          </div>
          <div class="match-row" style="margin-top:8px">
            <select v-model="targetPick" class="select">
              <option value="">— 选择要转发到的群 / 私聊 —</option>
              <option v-for="o in targetOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
            </select>
            <button class="btn sm" type="button" @click="addRouteTarget">添加目标</button>
            <button class="btn sm ghost" type="button" @click="store.rulesTab = 'targets'">管理目标</button>
          </div>
          <p v-if="!targetList.length" class="hint" style="margin-top:8px">还没有可选的 QQ 目标，请先到「QQ 目标」里添加一个群或私聊。</p>
        </div>

        <div class="drawer-sec">
          <div class="sec-title">这条规则使用的模板卡</div>
          <div class="sec-hint">一条消息会按卡片里的模板顺序依次渲染，发到对应目标</div>
          <div v-for="c in routeCards" :key="c.id" class="card-line">
            <span class="pill pill-accent">{{ c.id }}</span>
            <span class="chips grow">
              <span v-for="(t, ti) in c.templates" :key="t" class="chip-item">
                {{ t }}
                <button type="button" title="上移" :disabled="ti === 0" @click="moveCardTpl(c, ti, -1)">↑</button>
                <button type="button" title="移除" @click="removeCardTpl(c, ti)">×</button>
              </span>
              <span v-if="!c.templates.length" class="muted small">还没有选模板</span>
            </span>
            <select class="select sm" style="width:auto;max-width:150px" :value="cardTplPick[c.id] || ''" @change="cardTplPick[c.id] = $event.target.value">
              <option value="">— 添加模板 —</option>
              <option v-for="t in templatesNotIn(c)" :key="t.name" :value="t.name">{{ t.name }}</option>
            </select>
            <button class="btn sm" type="button" @click="addCardTpl(c)">添加</button>
            <button class="btn sm danger" type="button" @click="deleteCard(c)">删除卡片</button>
          </div>
          <button class="btn sm" type="button" style="margin-top:8px" @click="addCard">+ 为这条规则新建模板卡</button>
        </div>
      </div>
      <div class="drawer-f">
        <button class="btn danger" type="button" :disabled="!rule" @click="deleteRoute(editIndex)">删除规则</button>
        <button class="btn primary" type="button" @click="drawerOpen = false">完成</button>
      </div>
    </aside>
  </section>
</template>

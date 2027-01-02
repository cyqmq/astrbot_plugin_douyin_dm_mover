<script setup>
// 资源选择器（两种模式）：
// - source：选「抖音好友 / 抖音群聊」（规则的匹配来源），结果 [{ kind, id }]
// - target：选「QQ 群 / QQ 私聊」（规则的转发目标），结果 [{ target_id }] 或手动填写的 { adapter_id, kind, target_id, value, display_name }
// 顶部 Tab（最近使用 / 好友 / 群聊 或 最近使用 / QQ 群 / QQ 私聊），搜索 200ms 防抖，短编号可复制，显示被多少条规则使用。
// 多选时底部显示已选数量 + 确定；单选点一下直接确认。超 50 项分页（显示更多）。
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { copyText, platformLabel, targetFullText, targetText } from '../shared.js'
import {
  friendName,
  inlineTargetFullText,
  shortId,
  umoOfTarget,
  usedBySource,
  usedByTarget,
} from '../ruleHelpers.js'
import { loadFriends, loadGroups, loadTargets, notify, store } from '../store.js'
import Icon from './Icon.vue'

const props = defineProps({
  open: { type: Boolean, default: false },
  mode: { type: String, default: 'source' }, // 'source' | 'target'
  selected: { type: Array, default: () => [] },
  single: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'confirm'])

const PAGE = 50

const tab = ref('')
const query = ref('')
const applied = ref('')
const limit = ref(PAGE)
const adapter = ref('')
const sel = ref([])
const loading = ref(false)
const errMsg = ref('')
const manualOpen = ref(false)
const manualMap = reactive({}) // 手动填写的目标：key -> { adapter_id, kind, target_id, value, display_name }
const mAdapter = ref('')
const mKind = ref('group')
const mValue = ref('')
const mName = ref('')
const searchEl = ref(null)
let debounceTimer = null

const platforms = computed(() => store.platforms || [])
const isSource = computed(() => props.mode === 'source')
const dialogTitle = computed(() => (isSource.value ? '选择好友或群' : '选择转发目标'))
const hintText = computed(() =>
  props.single
    ? '点一下直接选中。'
    : isSource.value
      ? '可以多选；同一类里选了好友或群，规则就只匹配这些来源。'
      : '可以多选；选好后每个目标还可以单独选模板。',
)
const searchPlaceholder = computed(() => (isSource.value ? '搜索昵称、备注或编号' : '搜索群名、备注或群号 / QQ 号'))

// ---------------------------------------------------------------------------
// 列表数据
// ---------------------------------------------------------------------------
function friendItems() {
  return (store.friends || []).map((f) => {
    const uid = String(f.uid || '')
    const name = friendName(f) || `好友 ${shortId(uid)}`
    const sub = f.remark_name && f.nickname && f.remark_name !== f.nickname ? `昵称：${f.nickname}` : '抖音好友'
    return {
      key: `private:${uid}`,
      kind: 'private',
      id: uid,
      name,
      sub,
      badge: '好友',
      badgeTone: 'b-info',
      tone: 'tone-info',
      refs: usedBySource(store.rules, 'private', uid),
      disabled: false,
      disabledReason: '',
    }
  })
}

function groupItems() {
  return (store.groups || []).map((g) => {
    const gid = String(g.group_id || '')
    const n = Number(g.member_count || (g.members && g.members.length) || 0)
    return {
      key: `group:${gid}`,
      kind: 'group',
      id: gid,
      name: g.name || `群 ${shortId(gid)}`,
      sub: n ? `${n} 位成员` : '抖音群聊',
      badge: '群聊',
      badgeTone: 'b-muted',
      tone: 'tone-muted',
      refs: usedBySource(store.rules, 'group', gid),
      disabled: false,
      disabledReason: '',
    }
  })
}

function targetItems() {
  return (store.targets || []).map((res) => {
    const draft = !!res.draft || !String(res.value || '').trim()
    const plat = platforms.value.find((p) => p.id === res.adapter)
    const platMissing = !plat
    let badge = '可用'
    let badgeTone = 'b-ok'
    let disabledReason = ''
    if (draft) {
      badge = '草稿'
      badgeTone = 'b-warn'
      disabledReason = '这个目标还没填完（草稿目标不能用在规则里）'
    } else if (!res.enabled) {
      badge = '已停用'
      badgeTone = 'b-muted'
      disabledReason = '这个目标已停用，请先在「设置」里启用'
    } else if (platMissing) {
      badge = '平台不可用'
      badgeTone = 'b-bad'
      disabledReason = `AstrBot 里现在没有平台「${res.adapter}」，这个目标暂时不能用`
    }
    const full = draft ? '' : targetFullText(store.platforms, store.targets, umoOfTarget(res))
    return {
      key: res.id,
      id: String(res.value || res.id),
      name: res.display_name || res.label || res.value || res.id,
      sub: full || res.label || targetText(store.platforms, { adapter_id: res.adapter, kind: res.kind, target_id: res.value }),
      badge,
      badgeTone,
      tone: 'tone-primary',
      refs: usedByTarget(store.rules, res.id),
      disabled: !!disabledReason,
      disabledReason,
      adapter: res.adapter,
      kind: res.kind,
      res,
    }
  })
}

const allItems = computed(() => (isSource.value ? [...friendItems(), ...groupItems()] : targetItems()))

const groupCount = computed(
  () => targetItems().filter((x) => x.kind === 'group' && (!adapter.value || x.adapter === adapter.value)).length,
)
const privateCount = computed(
  () => targetItems().filter((x) => x.kind === 'private' && (!adapter.value || x.adapter === adapter.value)).length,
)
const adapterCounts = computed(() => {
  const out = {}
  for (const x of targetItems()) out[x.adapter] = (out[x.adapter] || 0) + 1
  return out
})

const tabs = computed(() =>
  isSource.value
    ? [
        { key: 'recent', label: '最近使用' },
        { key: 'friends', label: '抖音好友', n: store.friends.length },
        { key: 'groups', label: '抖音群聊', n: store.groups.length },
      ]
    : [
        { key: 'recent', label: '最近使用' },
        { key: 'group', label: 'QQ 群', n: groupCount.value },
        { key: 'private', label: 'QQ 私聊', n: privateCount.value },
      ],
)

function recentOf(items) {
  return items.filter((x) => x.refs > 0).sort((a, b) => b.refs - a.refs)
}

const filtered = computed(() => {
  let list = allItems.value
  if (isSource.value) {
    if (tab.value === 'friends') list = list.filter((x) => x.kind === 'private')
    else if (tab.value === 'groups') list = list.filter((x) => x.kind === 'group')
    else list = recentOf(list)
  } else {
    if (adapter.value) list = list.filter((x) => x.adapter === adapter.value)
    if (tab.value === 'group') list = list.filter((x) => x.kind === 'group')
    else if (tab.value === 'private') list = list.filter((x) => x.kind === 'private')
    else list = recentOf(list)
  }
  const q = applied.value.trim().toLowerCase()
  if (q) {
    list = list.filter((x) => `${x.name} ${x.sub} ${x.id}`.toLowerCase().includes(q))
  }
  return list
})

const visible = computed(() => filtered.value.slice(0, limit.value))

const emptyText = computed(() => {
  if (applied.value.trim()) return `没有找到和「${applied.value.trim()}」匹配的结果。`
  if (isSource.value) {
    if (tab.value === 'recent') return '还没有在规则里用过的资源；可以切到「抖音好友」或「抖音群聊」里选。'
    if (tab.value === 'friends') return '还没有读到抖音好友列表。'
    return '还没有读到抖音群聊列表。'
  }
  if (tab.value === 'recent') return '还没有在规则里用过的目标；可以切到「QQ 群」或「QQ 私聊」里选。'
  return '这个分类下还没有目标。'
})

// ---------------------------------------------------------------------------
// 打开 / 关闭
// ---------------------------------------------------------------------------
function defaultTab() {
  const recent = recentOf(allItems.value)
  if (recent.length) return 'recent'
  return isSource.value ? 'friends' : 'group'
}

function initSelection() {
  const keys = []
  const map = {}
  for (const item of props.selected || []) {
    if (!item || typeof item !== 'object') continue
    if (isSource.value) {
      if (item.kind && item.id) keys.push(`${item.kind}:${item.id}`)
    } else if (item.adapter_id && item.kind && item.target_id) {
      const key = `inline:${item.adapter_id}:${item.kind}:${item.target_id}`
      map[key] = {
        adapter_id: item.adapter_id,
        kind: item.kind,
        target_id: String(item.target_id),
        value: String(item.target_id),
        display_name: String(item.display_name || ''),
      }
      keys.push(key)
    } else if (item.target_id) {
      keys.push(String(item.target_id))
    }
  }
  for (const k of Object.keys(manualMap)) delete manualMap[k]
  Object.assign(manualMap, map)
  sel.value = Array.from(new Set(keys))
}

async function load(force = false) {
  loading.value = true
  errMsg.value = ''
  try {
    if (isSource.value) {
      const [f, g] = await Promise.all([loadFriends(force), loadGroups(force)])
      const bad = !f.ok ? f : !g.ok ? g : null
      if (bad) errMsg.value = bad.detail || '读取抖音好友和群聊失败，请稍后再试'
    } else {
      const t = await loadTargets()
      if (!t.ok) errMsg.value = t.detail || '读取转发目标失败，请稍后再试'
    }
  } finally {
    loading.value = false
  }
}

watch(
  () => props.open,
  async (v) => {
    if (!v) {
      window.removeEventListener('keydown', onKey)
      clearTimeout(debounceTimer)
      return
    }
    query.value = ''
    applied.value = ''
    limit.value = PAGE
    errMsg.value = ''
    manualOpen.value = false
    mValue.value = ''
    mName.value = ''
    mKind.value = 'group'
    if (isSource.value) {
      await load(false)
      if (!adapter.value) adapter.value = ''
    } else {
      if (!store.targets.length) await load(false)
      const ids = platforms.value.map((p) => p.id)
      if (!adapter.value || !ids.includes(adapter.value)) {
        adapter.value = ids.includes(store.defaultAdapter) ? store.defaultAdapter : ids[0] || ''
      }
    }
    tab.value = defaultTab()
    initSelection()
    window.addEventListener('keydown', onKey)
  },
)

function onKey(e) {
  if (e.key === 'Escape') close()
}

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  clearTimeout(debounceTimer)
})

function close() {
  emit('close')
}

watch(query, (v) => {
  clearTimeout(debounceTimer)
  debounceTimer = setTimeout(() => {
    applied.value = v
    limit.value = PAGE
  }, 200)
})

function switchTab(key) {
  tab.value = key
  limit.value = PAGE
  nextTick(() => {
    const el = searchEl.value
    if (el) el.blur()
  })
}

async function refresh() {
  if (loading.value) return
  await load(true)
  limit.value = PAGE
  if (errMsg.value) notify(errMsg.value, 'bad')
  else notify('资源列表已刷新')
}

// ---------------------------------------------------------------------------
// 选择
// ---------------------------------------------------------------------------
function isSel(key) {
  return sel.value.includes(key)
}

function resultOf(key) {
  if (isSource.value) {
    const idx = key.indexOf(':')
    return { kind: key.slice(0, idx), id: key.slice(idx + 1) }
  }
  if (manualMap[key]) return { ...manualMap[key] }
  return { target_id: key }
}

function pick(item) {
  if (item.disabled) {
    notify(item.disabledReason || '这个资源现在不能选', 'info')
    return
  }
  if (props.single) {
    emit('confirm', [resultOf(item.key)])
    return
  }
  const i = sel.value.indexOf(item.key)
  if (i >= 0) sel.value.splice(i, 1)
  else sel.value.push(item.key)
}

function confirmSel() {
  if (!sel.value.length) {
    notify(isSource.value ? '还没有选好友或群' : '还没有选转发目标', 'info')
    return
  }
  emit('confirm', sel.value.map(resultOf))
}

async function copyId(id) {
  const ok = await copyText(String(id || ''))
  notify(ok ? `已复制完整编号 ${id}` : '复制失败，请手动选中复制', ok ? 'ok' : 'bad')
}

// ---------------------------------------------------------------------------
// 手动填写 ID
// ---------------------------------------------------------------------------
function toggleManual() {
  manualOpen.value = !manualOpen.value
}

function addManual() {
  const value = String(mValue.value || '').trim()
  if (!value) {
    notify('请先填写编号', 'bad')
    return
  }
  if (isSource.value) {
    const kind = mKind.value === 'group' ? 'group' : 'private'
    if (kind === 'group' && !/^\d+$/.test(value)) {
      notify('群号只能是数字', 'bad')
      return
    }
    const key = `${kind}:${value}`
    if (!sel.value.includes(key)) sel.value.push(key)
    if (props.single) emit('confirm', [{ kind, id: value }])
    mValue.value = ''
    notify(kind === 'group' ? `已添加群 ${shortId(value)}` : `已添加好友 ${shortId(value)}`)
    return
  }
  const ad = String(mAdapter.value || adapter.value || '')
  if (!ad) {
    notify('还没有可用的 QQ 平台', 'bad')
    return
  }
  if (!/^\d+$/.test(value)) {
    notify('群号 / QQ 号只能是数字', 'bad')
    return
  }
  const kind = mKind.value === 'group' ? 'group' : 'private'
  const existing = (store.targets || []).find(
    (x) => x.adapter === ad && x.kind === kind && String(x.value) === value,
  )
  if (existing) {
    const key = existing.id
    if (existing.draft || !existing.enabled) {
      notify('资源库里已有这个目标，但它还没填完或已停用，请先到「设置」里处理好', 'info')
      return
    }
    if (props.single) emit('confirm', [{ target_id: key }])
    else if (!sel.value.includes(key)) sel.value.push(key)
    mValue.value = ''
    mName.value = ''
    notify('资源库里已经有这个目标了，已直接选中')
    return
  }
  const key = `inline:${ad}:${kind}:${value}`
  manualMap[key] = { adapter_id: ad, kind, target_id: value, value, display_name: mName.value.trim() }
  if (props.single) {
    emit('confirm', [{ ...manualMap[key] }])
  } else if (!sel.value.includes(key)) {
    sel.value.push(key)
  }
  mValue.value = ''
  mName.value = ''
  notify(`已添加手动填写的${kind === 'group' ? '群聊' : '私聊'} ${shortId(value)}`)
}

// 手动填写的目标在列表里给一个「手动」预览（方便确认选了哪些）
const manualChips = computed(() => {
  if (isSource.value) return []
  return sel.value
    .filter((k) => manualMap[k])
    .map((k) => {
      const m = manualMap[k]
      return {
        key: k,
        name: m.display_name || shortId(m.value),
        sub: inlineTargetFullText(store.platforms, m),
      }
    })
})
</script>

<template>
  <div v-if="open" class="mask picker-mask" @click.self="close">
    <div class="modal picker-modal" role="dialog" aria-modal="true" :aria-label="dialogTitle">
      <div class="modal-head picker-head">
        <div>
          <h2>{{ dialogTitle }}</h2>
          <p class="hint">{{ hintText }}</p>
        </div>
        <button class="icon-btn" title="关闭" @click="close"><Icon name="close" :size="18" /></button>
      </div>

      <!-- 目标模式：先选平台 -->
      <div v-if="!isSource" class="picker-adapters">
        <span class="picker-label">平台</span>
        <div class="chip-row">
          <button
            v-for="p in platforms"
            :key="p.id"
            type="button"
            class="chip"
            :class="{ on: adapter === p.id }"
            :aria-pressed="adapter === p.id"
            @click="adapter = p.id"
          >{{ platformLabel(store.platforms, p.id) }}<span class="chip-n">{{ adapterCounts[p.id] || 0 }}</span></button>
        </div>
      </div>

      <!-- Tab -->
      <div class="picker-tabs" role="tablist">
        <button
          v-for="t in tabs"
          :key="t.key"
          type="button"
          role="tab"
          class="picker-tab"
          :class="{ on: tab === t.key }"
          :aria-selected="tab === t.key"
          @click="switchTab(t.key)"
        >{{ t.label }}<span v-if="t.n !== undefined" class="chip-n">{{ t.n }}</span></button>
      </div>

      <!-- 搜索 + 刷新 -->
      <div class="picker-search">
        <div class="picker-search-box">
          <Icon name="search" :size="15" />
          <input
            ref="searchEl"
            v-model="query"
            class="input"
            type="search"
            :placeholder="searchPlaceholder"
            :aria-label="searchPlaceholder"
          />
        </div>
        <button class="btn small" type="button" :disabled="loading" title="重新读取列表（跳过缓存）" @click="refresh">
          <Icon name="refresh" :size="13" /><span>{{ loading ? '刷新中…' : '刷新' }}</span>
        </button>
      </div>

      <!-- 列表 -->
      <div class="picker-list">
        <p v-if="errMsg" class="callout bad small">
          <Icon name="alert" :size="14" /><span>{{ errMsg }}</span>
        </p>
        <p v-else-if="!filtered.length" class="picker-empty">
          <span>{{ emptyText }}</span>
          <button class="btn small" type="button" @click="manualOpen = true">手动填写 ID</button>
        </p>
        <button
          v-for="it in visible"
          :key="it.key"
          type="button"
          class="pick-item"
          :class="{ sel: isSel(it.key), disabled: it.disabled }"
          :disabled="it.disabled"
          :title="it.disabled ? it.disabledReason : ''"
          :aria-pressed="isSel(it.key)"
          @click="pick(it)"
        >
          <span class="pick-avatar" :class="it.tone">{{ it.name.slice(0, 1) }}</span>
          <span class="pick-main">
            <span class="pick-name-line">
              <strong class="pick-name">{{ it.name }}</strong>
              <span v-if="it.badge" class="badge" :class="it.badgeTone">{{ it.badge }}</span>
            </span>
            <span class="pick-meta">{{ it.sub }}</span>
            <span class="pick-id-line">
              <code class="pick-id">{{ shortId(it.id) }}</code>
              <button type="button" class="pick-copy" :title="`复制完整编号 ${it.id}`" @click.stop="copyId(it.id)">
                <Icon name="copy" :size="12" /><span>复制</span>
              </button>
              <span class="pick-ref" :class="{ zero: !it.refs }">{{ it.refs ? `被 ${it.refs} 条规则使用` : '还没被规则使用' }}</span>
            </span>
          </span>
          <span class="pick-check" aria-hidden="true"><Icon v-if="isSel(it.key)" name="check" :size="14" /></span>
        </button>
        <button
          v-if="filtered.length > visible.length"
          type="button"
          class="btn small picker-more"
          @click="limit += PAGE"
        >显示更多（还有 {{ filtered.length - visible.length }} 项）</button>
      </div>

      <!-- 已选的手动目标 -->
      <div v-if="manualChips.length" class="picker-manual-chips">
        <span class="picker-label">手动填写</span>
        <span v-for="m in manualChips" :key="m.key" class="chip on">{{ m.name }}<span class="chip-n">{{ m.sub }}</span></span>
      </div>

      <!-- 手动填写 ID -->
      <div v-if="manualOpen" class="picker-manual">
        <div class="picker-manual-head">
          <strong>手动填写 ID</strong>
          <button class="icon-btn" title="收起" @click="manualOpen = false"><Icon name="close" :size="14" /></button>
        </div>
        <div v-if="!isSource" class="picker-manual-row">
          <select v-model="mAdapter" class="input" aria-label="平台">
            <option v-for="p in platforms" :key="p.id" :value="p.id">{{ platformLabel(store.platforms, p.id) }}</option>
          </select>
        </div>
        <div class="seg" role="group" aria-label="类型">
          <button type="button" :class="{ on: mKind === 'group' }" @click="mKind = 'group'">{{ isSource ? '抖音群' : '群聊' }}</button>
          <button type="button" :class="{ on: mKind === 'private' }" @click="mKind = 'private'">{{ isSource ? '抖音好友' : '私聊' }}</button>
        </div>
        <div class="picker-manual-row">
          <input
            v-model.trim="mValue"
            class="input"
            :inputmode="isSource ? 'text' : 'numeric'"
            :placeholder="mKind === 'group' ? '群号' : isSource ? '好友编号' : 'QQ 号'"
            aria-label="编号"
          />
          <input v-if="!isSource" v-model.trim="mName" class="input" maxlength="30" placeholder="备注名称（可选）" aria-label="备注名称" />
        </div>
        <p class="hint">{{ isSource ? '填好后点「添加」；编号是抖音好友的 uid 或群号。' : '填好后点「添加」；保存规则时会自动建好这个目标，之后可在「设置」里改名或停用。' }}</p>
        <div class="modal-actions">
          <button class="btn small primary" type="button" @click="addManual">添加</button>
        </div>
      </div>

      <!-- 底部 -->
      <div class="picker-foot">
        <button class="btn small ghost" type="button" @click="toggleManual">{{ manualOpen ? '收起手动填写' : '手动填写 ID' }}</button>
        <span class="picker-count">已选 <strong>{{ sel.length }}</strong> 项</span>
        <div class="picker-foot-actions">
          <button class="btn" type="button" @click="close">取消</button>
          <button v-if="!single" class="btn primary" type="button" :disabled="!sel.length" @click="confirmSel">确定</button>
        </div>
      </div>
    </div>
  </div>
</template>

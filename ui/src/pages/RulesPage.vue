<script setup>
// 转发规则页（7R-4）：规则卡片列表（顺序 / 启停 / 来源摘要 / 消息类型徽章 / 目标与模板 / 编辑·复制·删除·发测试消息）
// + 新建/编辑抽屉（RuleEditorDrawer）+ 资源选择器（ResourcePickerModal，在抽屉里打开）。
// 未登录时规则列表只读：新建 / 编辑 / 复制 / 删除 / 启停 / 调整顺序 / 测试发送点击都会拉起扫码登录。
// 兜底规则固定最后，不能上移或下移；普通规则之间可以调整顺序，但不能越过兜底。
import { computed, onMounted, reactive, ref } from 'vue'
import { TYPE_LABEL, targetText } from '../shared.js'
import {
  cloneRule,
  normalizeRuleForEdit,
  sourceLabel,
  sourceSentence,
} from '../ruleHelpers.js'
import {
  deleteRule,
  goPage,
  isNotLoggedIn,
  loadFriends,
  loadGroups,
  loadRules,
  loadTargets,
  notify,
  openLogin,
  reorderRules,
  saveRule,
  store,
  targetFullTextById,
  targetFullTextOf,
  templateName,
  testRule,
} from '../store.js'
import Icon from '../components/Icon.vue'
import RuleEditorDrawer from '../components/RuleEditorDrawer.vue'

const rules = computed(() => store.rules || [])
const notLoggedIn = computed(() => isNotLoggedIn())
const busy = ref('')
const reordering = ref(false)
const confirmTest = ref('')
const confirmDelete = ref('')
const state = ref('') // '' | 'saving' | 'ok' | 'bad'
const stateMsg = ref('所有修改保存后立即生效')

const editor = reactive({ open: false, rule: null })

const ctx = computed(() => ({
  rules: store.rules || [],
  targets: store.targets || [],
  templates: store.templates || [],
  platforms: store.platforms || [],
  friends: store.friends || [],
  groups: store.groups || [],
  maxMedia: store.settings ? store.settings.max_media_per_batch : 9,
}))

onMounted(() => {
  // 资源名称用于显示规则摘要；未登录时读取失败不影响页面（退回到显示短编号）
  loadFriends().catch(() => {})
  loadGroups().catch(() => {})
})

// ---------------------------------------------------------------------------
// 保存状态
// ---------------------------------------------------------------------------
function beginSave() {
  state.value = 'saving'
  stateMsg.value = '正在保存…'
}

function endSave(msg, bad = false) {
  state.value = bad ? 'bad' : 'ok'
  stateMsg.value = msg || (bad ? '保存没有成功' : '已保存，立即生效')
}

function firstIssue(res, fallback) {
  if (res && Array.isArray(res.errors) && res.errors.length && res.errors[0].message) return res.errors[0].message
  if (res && Array.isArray(res.issues) && res.issues.length) return String(res.issues[0])
  return (res && res.detail) || fallback
}

// ---------------------------------------------------------------------------
// 规则显示
// ---------------------------------------------------------------------------
function isFallback(rule) {
  return !!(rule && rule.fallback)
}

function sourceSummary(rule) {
  const sources = (rule.match && rule.match.sources) || []
  if (!sources.length) return '所有私信和群消息'
  if (sources.every((s) => s.kind === 'private' && !s.id)) return '所有私聊'
  if (sources.every((s) => s.kind === 'group' && !s.id)) return '所有群聊'
  const parts = []
  if (sources.some((s) => s.kind === 'private' && !s.id)) parts.push('所有私聊')
  if (sources.some((s) => s.kind === 'group' && !s.id)) parts.push('所有群聊')
  const priv = sources.filter((s) => s.kind === 'private' && s.id)
  const grp = sources.filter((s) => s.kind === 'group' && s.id)
  if (priv.length) {
    const names = priv.slice(0, 2).map((s) => sourceLabel(s, ctx.value))
    parts.push(priv.length <= 2 ? `私聊 ${priv.length} 个（${names.join('、')}）` : `私聊 ${priv.length} 个`)
  }
  if (grp.length) {
    const names = grp.slice(0, 2).map((s) => sourceLabel(s, ctx.value))
    parts.push(grp.length <= 2 ? `群聊 ${grp.length} 个（${names.join('、')}）` : `群聊 ${grp.length} 个`)
  }
  return parts.join('、')
}

function sourceTitle(rule) {
  const sources = (rule.match && rule.match.sources) || []
  if (!sources.length) return '所有私信和群消息'
  if (sources.length === 1 && !sources[0].id) return sources[0].kind === 'private' ? '所有私聊' : '所有群聊'
  return `指定来源：${sourceSentence(rule, ctx.value)}`
}

function typesOf(rule) {
  return (rule.match && rule.match.types) || []
}

function kwText(rule) {
  const m = rule.match || {}
  const inc = (m.keywords_include || []).map((x) => String(x).trim()).filter(Boolean)
  const ex = (m.keywords_exclude || []).map((x) => String(x).trim()).filter(Boolean)
  const parts = []
  if (inc.length) parts.push(`包含「${inc.join('、')}」`)
  if (ex.length) parts.push(`不含「${ex.join('、')}」`)
  return parts.join(' · ')
}

function targetsOf(rule) {
  return (rule.targets || []).map((t) => {
    const tplId = t && t.template_id
    if (t && t.target_id && !t.adapter_id) {
      const res = (store.targets || []).find((x) => x.id === t.target_id)
      const full = targetFullTextById(t.target_id)
      const draft = !!res && (res.draft || !String(res.value || '').trim())
      const tpl = tplId ? templateName(tplId) || '模板不存在' : '默认模板'
      return {
        key: `res:${t.target_id}`,
        name: full || '目标不存在',
        tpl,
        missing: !res,
        testable: !!res && !draft && !!res.enabled,
      }
    }
    const umo = t && t.adapter_id ? `${t.adapter_id}:${t.kind === 'group' ? 'GroupMessage' : 'FriendMessage'}:${t.target_id}` : ''
    const name = umo
      ? targetFullTextOf(umo) || targetText(store.platforms, { adapter_id: t.adapter_id, kind: t.kind, target_id: t.target_id })
      : '未知目标'
    const tpl = tplId ? templateName(tplId) || '模板不存在' : '默认模板'
    return { key: `old:${umo}`, name, tpl, missing: !umo, testable: !!umo }
  })
}

function testable(rule) {
  return targetsOf(rule).some((t) => t.testable)
}

function testTitle(rule) {
  if (notLoggedIn.value) return '先扫码登录抖音后才能测试发送'
  const list = targetsOf(rule)
  if (!list.length) return '这条规则还没有目标，不能测试'
  if (!list.some((t) => t.testable)) return '目标不存在、未填完或已停用，不能测试'
  return '给这条规则的所有目标发一条测试消息'
}

function testNames(rule) {
  const names = targetsOf(rule)
    .filter((t) => t.testable)
    .map((t) => t.name.split(' · ')[0])
  if (names.length <= 2) return names.join('、')
  return `${names.slice(0, 2).join('、')} 等 ${names.length} 个目标`
}

function switchTitle(rule) {
  if (notLoggedIn.value) return '先扫码登录抖音后才能修改规则'
  return rule.enabled ? '点击停用（停用后不再转发）' : '点击启用（立即生效）'
}

// 兜底固定最后；普通规则之间可以上下移动，但不能越过兜底规则
function canMoveUp(i) {
  if (reordering.value || notLoggedIn.value || i <= 0) return false
  return !isFallback(rules.value[i])
}

function canMoveDown(i) {
  if (reordering.value || notLoggedIn.value || i >= rules.value.length - 1) return false
  if (isFallback(rules.value[i])) return false
  return !isFallback(rules.value[i + 1])
}

// ---------------------------------------------------------------------------
// 新建 / 编辑 / 复制
// ---------------------------------------------------------------------------
function needLogin(text) {
  if (!notLoggedIn.value) return false
  notify(`还没有登录抖音，先扫码登录${text}`, 'info')
  openLogin()
  return true
}

function startNew() {
  if (needLogin('再新建规则')) return
  editor.rule = null
  editor.open = true
}

function editRule(rule) {
  if (needLogin('再修改规则')) return
  editor.rule = normalizeRuleForEdit(rule, ctx.value)
  editor.open = true
}

function copyRule(rule) {
  if (needLogin('再复制规则')) return
  const copy = normalizeRuleForEdit(rule, ctx.value)
  copy.id = ''
  copy.name = `${rule.name || '未命名规则'}（副本）`
  copy.fallback = false
  editor.rule = copy
  editor.open = true
}

function onSaved(saved) {
  endSave(`「${(saved && saved.name) || '规则'}」已保存并生效`)
}

// ---------------------------------------------------------------------------
// 启停 / 删除 / 排序 / 测试发送
// ---------------------------------------------------------------------------
async function toggleEnabled(rule) {
  if (busy.value) return
  if (needLogin('再启停规则')) return
  const key = 'toggle:' + rule.id
  busy.value = key
  beginSave()
  const updated = { ...cloneRule(rule), enabled: !rule.enabled }
  const res = await saveRule(updated, updated.enabled ? 'enable' : 'draft')
  busy.value = ''
  if (res.ok) {
    if (Array.isArray(res.rules)) store.rules = res.rules
    else await loadRules()
    endSave(res.detail || (updated.enabled ? '规则已启用，立即生效' : '规则已停用，不再转发'))
    notify(res.detail || (updated.enabled ? '规则已启用，立即生效' : '规则已停用，不再转发'))
    loadTargets().catch(() => {})
  } else {
    const msg = firstIssue(res, '规则没有保存')
    endSave(msg, true)
    notify(msg, 'bad')
  }
}

function askDelete(rule) {
  if (needLogin('再删除规则')) return
  confirmTest.value = ''
  confirmDelete.value = rule.id
}

async function doDelete(rule) {
  if (busy.value) return
  const key = 'del:' + rule.id
  busy.value = key
  beginSave()
  const res = await deleteRule(rule.id)
  busy.value = ''
  confirmDelete.value = ''
  if (res.ok) {
    if (Array.isArray(res.rules)) store.rules = res.rules
    else await loadRules()
    const msg = res.detail || '规则已删除'
    endSave(msg)
    notify(msg)
    loadTargets().catch(() => {})
  } else {
    const msg = firstIssue(res, '删除规则失败')
    endSave(msg, true)
    notify(msg, 'bad')
  }
}

async function move(i, delta) {
  if (reordering.value || busy.value) return
  const cur = rules.value[i]
  if (isFallback(cur)) {
    notify('兜底规则固定最后，不能调整顺序', 'info')
    return
  }
  const to = i + delta
  if (to < 0 || to >= rules.value.length) return
  if (isFallback(rules.value[to])) {
    notify('兜底规则固定最后，普通规则不能移到它后面', 'info')
    return
  }
  if (needLogin('再调整规则顺序')) return
  const ids = rules.value.map((r) => r.id)
  const [picked] = ids.splice(i, 1)
  ids.splice(to, 0, picked)
  reordering.value = true
  beginSave()
  const res = await reorderRules(ids)
  reordering.value = false
  if (res.ok) {
    if (Array.isArray(res.rules)) store.rules = res.rules
    endSave(res.detail || '规则顺序已保存，立即生效')
    notify(res.detail || '规则顺序已保存，立即生效')
  } else {
    const msg = firstIssue(res, '顺序没有保存')
    endSave(msg, true)
    notify(msg, 'bad')
    await loadRules()
  }
}

function askTest(rule) {
  if (busy.value) return
  if (needLogin('再测试发送')) return
  if (!testable(rule)) return
  confirmDelete.value = ''
  confirmTest.value = rule.id
}

async function doTest(rule) {
  if (busy.value) return
  const key = 'test:' + rule.id
  busy.value = key
  const res = await testRule(rule.id)
  busy.value = ''
  confirmTest.value = ''
  notify(res.detail || (res.ok ? '测试消息已发出' : '测试消息没有发出去'), res.ok ? 'ok' : 'bad')
}
</script>

<template>
  <div class="page">
    <header class="page-head row-head">
      <div>
        <h1>转发规则</h1>
        <p class="page-sub">按从上到下的顺序匹配；一条消息可以命中多条普通规则，命中的规则都会转发。兜底规则只在普通规则都没命中时才生效。</p>
      </div>
      <div class="rules-head-actions">
        <span class="rules-state" :class="state ? 'tone-' + state : ''" role="status">
          <span v-if="state" class="sdot"></span>{{ stateMsg }}
        </span>
        <button class="btn primary" type="button" @click="startNew">
          <Icon name="plus" :size="15" /><span>新建规则</span>
        </button>
      </div>
    </header>

    <!-- 未登录时优先提示「先扫码登录」 -->
    <div v-if="notLoggedIn" class="callout info callout-action">
      <Icon name="user" :size="16" />
      <span>还没有登录抖音。当前只能查看规则；登录后才能新建、修改、启停和调整顺序。已有规则在登录后照常生效。</span>
      <button class="btn small primary" type="button" @click="openLogin">先扫码登录</button>
    </div>

    <section class="card">
      <div class="card-head">
        <div>
          <h2>规则顺序 <span class="badge b-muted">{{ rules.length }}</span></h2>
          <p class="card-sub">越靠上的规则越先匹配；普通规则可用上下箭头调整，兜底规则固定最后，不能移动。顺序调整后立即生效。</p>
        </div>
      </div>

      <p v-if="!rules.length" class="empty">
        还没有规则。点右上角「新建规则」添加一条，命中的消息才会搬到 QQ；也可以回到首页看三步引导。
        <button v-if="notLoggedIn" class="btn small primary" type="button" @click="openLogin">先扫码登录</button>
        <button class="btn small" type="button" @click="goPage('home')">回到首页看引导</button>
      </p>

      <ol v-else class="rule-cards">
        <li v-for="(r, i) in rules" :key="r.id || i" class="rule-card" :class="{ off: !r.enabled, fb: r.fallback }">
          <div class="rule-card-top">
            <span class="rule-no">{{ i + 1 }}</span>
            <div class="rule-main">
              <div class="rule-title">
                <strong>{{ r.name || '未命名规则' }}</strong>
                <span v-if="r.fallback" class="badge b-info">兜底</span>
                <span v-if="!r.enabled" class="badge b-muted">已停用</span>
              </div>

              <div class="rule-line">
                <span :title="sourceTitle(r)">{{ sourceSummary(r) }}</span>
                <span class="sep">·</span>
                <span v-if="typesOf(r).length" class="rule-type-row">
                  <span v-for="t in typesOf(r)" :key="t" class="badge b-muted rule-type-badge">{{ TYPE_LABEL[t] || t }}</span>
                </span>
                <span v-else>所有类型</span>
                <template v-if="kwText(r)">
                  <span class="sep">·</span>
                  <span>{{ kwText(r) }}</span>
                </template>
              </div>

              <div class="rule-line rule-dst">
                <span class="sep">→</span>
                <span v-if="!targetsOf(r).length" class="bad">还没有目标</span>
                <span v-for="(t, j) in targetsOf(r)" :key="j" class="rule-target" :class="{ bad: t.missing }">
                  <span>{{ t.name }}</span>
                  <span class="rule-tpl">用「{{ t.tpl }}」</span>
                </span>
              </div>

              <div class="rule-actions">
                <template v-if="confirmTest === r.id">
                  <span class="rule-confirm-text">
                    将向 {{ testNames(r) }} 发一条测试消息{{ store.preview ? '（本地预览：不会真的发出）' : '' }}
                  </span>
                  <button class="btn small primary" type="button" :disabled="busy === 'test:' + r.id" @click="doTest(r)">
                    {{ busy === 'test:' + r.id ? '正在发送…' : '确认发送' }}
                  </button>
                  <button class="btn small" type="button" :disabled="busy === 'test:' + r.id" @click="confirmTest = ''">取消</button>
                </template>
                <template v-else-if="confirmDelete === r.id">
                  <span class="rule-confirm-text">删除后立即生效，这条规则不会再转发；用到的目标、模板不会跟着删除。</span>
                  <button class="btn small danger" type="button" :disabled="busy === 'del:' + r.id" @click="doDelete(r)">
                    {{ busy === 'del:' + r.id ? '正在删除…' : '确认删除' }}
                  </button>
                  <button class="btn small" type="button" :disabled="busy === 'del:' + r.id" @click="confirmDelete = ''">取消</button>
                </template>
                <template v-else>
                  <button class="btn small" type="button" @click="editRule(r)">
                    <Icon name="edit" :size="13" /><span>编辑</span>
                  </button>
                  <button class="btn small" type="button" @click="copyRule(r)">
                    <Icon name="copy" :size="13" /><span>复制</span>
                  </button>
                  <button class="btn small danger" type="button" @click="askDelete(r)">
                    <Icon name="trash" :size="13" /><span>删除</span>
                  </button>
                  <button
                    class="btn small"
                    type="button"
                    :disabled="!testable(r) || busy === 'test:' + r.id"
                    :title="testTitle(r)"
                    @click="askTest(r)"
                  >
                    <Icon name="bolt" :size="13" /><span>{{ busy === 'test:' + r.id ? '正在发送…' : '发测试消息' }}</span>
                  </button>
                </template>
              </div>
            </div>

            <div class="rule-card-right">
              <button
                class="switch sw-btn"
                type="button"
                role="switch"
                :aria-checked="!!r.enabled"
                :aria-label="r.enabled ? '停用这条规则' : '启用这条规则'"
                :title="switchTitle(r)"
                :disabled="busy === 'toggle:' + r.id"
                @click="toggleEnabled(r)"
              ><span class="track"></span></button>
              <div class="rule-order">
                <template v-if="isFallback(r)">
                  <span class="rule-lock" title="兜底规则只在其它规则都没命中时才使用，固定最后">固定最后</span>
                </template>
                <template v-else>
                  <button
                    class="icon-btn"
                    type="button"
                    :title="canMoveUp(i) ? '上移' : i <= 0 ? '已经是最前面了' : notLoggedIn ? '先扫码登录抖音' : '不能移到兜底规则后面'"
                    aria-label="上移这条规则"
                    :disabled="!canMoveUp(i)"
                    @click="move(i, -1)"
                  ><Icon name="arrow" :size="15" class="up" /></button>
                  <button
                    class="icon-btn"
                    type="button"
                    :title="canMoveDown(i) ? '下移' : i >= rules.length - 1 ? '已经是最后了' : notLoggedIn ? '先扫码登录抖音' : '兜底规则固定最后，不能移到它后面'"
                    aria-label="下移这条规则"
                    :disabled="!canMoveDown(i)"
                    @click="move(i, 1)"
                  ><Icon name="arrow" :size="15" class="down" /></button>
                </template>
              </div>
            </div>
          </div>
        </li>
      </ol>
    </section>

    <RuleEditorDrawer :open="editor.open" :initial="editor.rule" @close="editor.open = false" @saved="onSaved" />
  </div>
</template>

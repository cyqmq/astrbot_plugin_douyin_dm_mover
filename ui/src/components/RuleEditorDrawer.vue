<script setup>
// 规则编辑抽屉：四段单页滚动（基本信息 → 匹配来源 → 转发目标与模板 → 实时摘要），底部 取消 / 保存并生效 / 保存并测试发送。
// - 打开时深拷贝草稿，关闭时如果有改动先二次确认
// - 前端实时校验 + 后端校验，错误按 path 显示在对应输入框下面
// - 目标模板：官方机器人目标 + 模板媒体数 > 1 时阻止保存并说明原因
// - 规则目标里的「手动填写」在保存时由后端自动建好目标资源
import { computed, reactive, ref, watch } from 'vue'
import { TYPES } from '../shared.js'
import {
  SOURCE_MODES,
  bindingKey,
  emptyRule,
  findTemplate,
  inlineTargetFullText,
  isOfficialAdapter,
  keywordsText,
  mediaCountOfTemplate,
  normalizeRuleForEdit,
  payloadOfRule,
  setSourceMode,
  sourceKey,
  sourceLabel,
  sourceModeOf,
  splitKeywords,
  summaryOf,
  validateRuleDraft,
} from '../ruleHelpers.js'
import { loadTargets, notify, saveRule, store, targetFullTextById, testRule } from '../store.js'
import Icon from './Icon.vue'
import ResourcePickerModal from './ResourcePickerModal.vue'

const props = defineProps({
  open: { type: Boolean, default: false },
  initial: { type: Object, default: null }, // null = 新建；否则是已有规则（编辑或复制）
})
const emit = defineEmits(['close', 'saved'])

const draft = ref(emptyRule())
const baseline = ref('')
const serverErrors = ref([])
const touched = ref(false)
const saving = ref('') // '' | 'save' | 'test'
const confirmClose = ref(false)
const kwInRaw = ref('')
const kwExRaw = ref('')
const moreOpen = ref(false)
const manual = reactive({ open: false, adapter: '', kind: 'group', value: '', name: '' })
const picker = reactive({ open: false, mode: 'source', selected: [] })

const ctx = computed(() => ({
  rules: store.rules || [],
  targets: store.targets || [],
  templates: store.templates || [],
  platforms: store.platforms || [],
  friends: store.friends || [],
  groups: store.groups || [],
  maxMedia: store.settings ? store.settings.max_media_per_batch : 9,
}))

const isNew = computed(() => !draft.value.id)
const title = computed(() => (isNew.value ? '新建规则' : '编辑规则'))
const dirty = computed(() => JSON.stringify(draft.value) !== baseline.value)
const showErrors = computed(() => touched.value || dirty.value)
const localErrors = computed(() => validateRuleDraft(draft.value, ctx.value))
const rawErrors = computed(() =>
  touched.value && serverErrors.value.length ? serverErrors.value : localErrors.value,
)
const errors = computed(() => (showErrors.value ? rawErrors.value : []))
const summary = computed(() => summaryOf(draft.value, ctx.value))

// ---------------------------------------------------------------------------
// 错误定位
// ---------------------------------------------------------------------------
function errAt(path) {
  const e = errors.value.find((x) => x.path === path)
  return e ? e.message : ''
}

function errsUnder(prefix, exact = false) {
  return errors.value.filter(
    (e) =>
      e.path === prefix ||
      (!exact && (e.path.startsWith(prefix + '.') || e.path.startsWith(prefix + '['))),
  )
}

function targetErrs(i) {
  const base = `targets[${i}]`
  return errors.value.filter(
    (e) => e.path === base || e.path.startsWith(base + '.') || e.path.startsWith(base + '['),
  )
}

// ---------------------------------------------------------------------------
// 初始化 / 关闭
// ---------------------------------------------------------------------------
function initDraft() {
  const base = props.initial ? normalizeRuleForEdit(props.initial, ctx.value) : emptyRule()
  draft.value = base
  baseline.value = JSON.stringify(base)
  serverErrors.value = []
  touched.value = false
  saving.value = ''
  confirmClose.value = false
  kwInRaw.value = keywordsText(base.match.keywords_include)
  kwExRaw.value = keywordsText(base.match.keywords_exclude)
  moreOpen.value = !!(base.match.keywords_include.length || base.match.keywords_exclude.length)
  sourcePickMode.value = sourceModeOf(base) === 'pick'
  manual.open = false
  manual.kind = 'group'
  manual.value = ''
  manual.name = ''
  const ids = (store.platforms || []).map((p) => p.id)
  manual.adapter = ids.includes(store.defaultAdapter) ? store.defaultAdapter : ids[0] || ''
  picker.open = false
}

watch(
  () => props.open,
  (v) => {
    if (v) {
      initDraft()
      window.addEventListener('keydown', onKey)
    } else {
      window.removeEventListener('keydown', onKey)
    }
  },
)

watch(
  draft,
  () => {
    if (serverErrors.value.length) serverErrors.value = []
  },
  { deep: true },
)

function onKey(e) {
  if (!props.open || e.key !== 'Escape') return
  if (picker.open) return // 选择器自己处理 Esc
  if (confirmClose.value) {
    confirmClose.value = false
    return
  }
  requestClose()
}

function requestClose() {
  if (saving.value) return
  if (dirty.value) confirmClose.value = true
  else emit('close')
}

function discard() {
  confirmClose.value = false
  emit('close')
}

// ---------------------------------------------------------------------------
// ① 基本信息
// ---------------------------------------------------------------------------
const otherFallback = computed(() =>
  (store.rules || []).find((r) => r && r.fallback && r.id !== draft.value.id) || null,
)

function setFallback(checked) {
  draft.value.fallback = !!checked
}

// ---------------------------------------------------------------------------
// ② 匹配来源
// ---------------------------------------------------------------------------
// 「指定好友或群」刚点选时还没选任何好友/群，草稿里来源是空的（和「全部」一样）；
// 所以用一个界面状态记住用户选的是「指定」，等选好了好友/群再落进草稿。
const sourcePickMode = ref(false)
const sourceMode = computed(() => (sourcePickMode.value ? 'pick' : sourceModeOf(draft.value)))
const pickedSources = computed(() => (draft.value.match.sources || []).filter((s) => s && s.id))

const sourceModeHint = computed(() => {
  if (sourceMode.value === 'all') return '任何人发来的私信和所有群消息都算。'
  if (sourceMode.value === 'private') return '只匹配私聊消息（好友发来的），群消息不算。'
  if (sourceMode.value === 'group') return '只匹配抖音群里的消息，私聊不算。'
  return '只匹配下面选中的好友或群发来的消息；还没选具体好友或群时先按「全部」生效。'
})

function chooseSourceMode(mode) {
  if (mode === 'pick') {
    sourcePickMode.value = true
    // 清掉「所有私聊 / 所有群聊」这种整类标记，保留已经选好的具体好友/群
    draft.value.match.sources = (draft.value.match.sources || []).filter((s) => s && s.id)
    return
  }
  sourcePickMode.value = false
  setSourceMode(draft.value, mode)
}

function toggleType(key) {
  const list = draft.value.match.types
  const i = list.indexOf(key)
  if (i >= 0) list.splice(i, 1)
  else list.push(key)
}

function setKw(which, value) {
  if (which === 'include') {
    kwInRaw.value = value
    draft.value.match.keywords_include = splitKeywords(value)
  } else {
    kwExRaw.value = value
    draft.value.match.keywords_exclude = splitKeywords(value)
  }
}

// ---------------------------------------------------------------------------
// ③ 转发目标与模板
// ---------------------------------------------------------------------------
function bkey(b) {
  if (b.adapter_id) return `in:${b.adapter_id}:${b.kind}:${b.target_id}`
  return `res:${b.target_id}`
}

function normalizedBinding(item) {
  if (item.adapter_id) {
    const existing = (store.targets || []).find(
      (x) => x.adapter === item.adapter_id && x.kind === item.kind && String(x.value) === String(item.target_id),
    )
    if (existing) return { target_id: existing.id, template_id: '' }
    return {
      adapter_id: item.adapter_id,
      kind: item.kind,
      target_id: String(item.target_id),
      display_name: item.display_name || '',
      template_id: '',
    }
  }
  return { target_id: String(item.target_id), template_id: '' }
}

function resourceOf(b) {
  if (!b || b.adapter_id) return null
  return (store.targets || []).find((x) => x.id === b.target_id) || null
}

function adapterOf(b) {
  if (b.adapter_id) return b.adapter_id
  const res = resourceOf(b)
  return res ? res.adapter : ''
}

function bindingTitle(b) {
  if (b.adapter_id) return inlineTargetFullText(store.platforms, b)
  const res = resourceOf(b)
  if (!res) return '目标已删除'
  return targetFullTextById(b.target_id) || res.label || res.display_name || res.id
}

function bindingSub(b) {
  const parts = []
  if (b.adapter_id) {
    parts.push('手动填写，保存时自动建为目标')
  } else {
    const res = resourceOf(b)
    if (res) {
      if (res.draft || !String(res.value || '').trim()) parts.push('草稿目标')
      else if (!res.enabled) parts.push('已停用')
      else parts.push('可用')
    }
  }
  const ad = adapterOf(b)
  if (ad && isOfficialAdapter(ctx.value, ad)) parts.push('QQ 官方机器人：每条消息最多 1 个图片/视频')
  return parts.join(' · ')
}

const templateOptions = computed(() =>
  (store.templates || []).map((t) => {
    const n = mediaCountOfTemplate(t)
    return { id: t.id, label: n ? `${t.name}（${n} 个图片/视频）` : t.name }
  }),
)

function defaultTplLabel(b) {
  const res = resourceOf(b) || (store.targets || []).find((x) => x.id === b.target_id)
  const tpl = findTemplate(ctx.value, res && res.default_template_id)
  return tpl ? `（${tpl.name}）` : '（内置默认模板）'
}

function openPicker(mode) {
  picker.mode = mode
  picker.selected =
    mode === 'source'
      ? pickedSources.value.map((s) => ({ kind: s.kind, id: s.id }))
      : (draft.value.targets || []).map((b) =>
          b.adapter_id
            ? { adapter_id: b.adapter_id, kind: b.kind, target_id: b.target_id, display_name: b.display_name || '' }
            : { target_id: b.target_id },
        )
  picker.open = true
}

function closePicker() {
  picker.open = false
}

function onPicked(items) {
  const mode = picker.mode
  picker.open = false
  if (mode === 'source') {
    const map = new Map()
    for (const s of pickedSources.value) map.set(sourceKey(s), { kind: s.kind, id: String(s.id) })
    for (const it of items) {
      if (it && it.kind && it.id) map.set(`${it.kind}:${it.id}`, { kind: it.kind, id: String(it.id) })
    }
    draft.value.match.sources = Array.from(map.values())
    return
  }
  const have = new Set((draft.value.targets || []).map(bkey))
  let added = 0
  let skipped = 0
  for (const it of items) {
    if (!it) continue
    const nb = normalizedBinding(it)
    const k = bkey(nb)
    if (have.has(k)) {
      skipped += 1
      continue
    }
    have.add(k)
    draft.value.targets.push(nb)
    added += 1
  }
  if (added && skipped) notify(`已添加 ${added} 个目标，${skipped} 个已经在列表里`)
  else if (added) notify(`已添加 ${added} 个目标`)
  else if (skipped) notify('选中的目标都已经在列表里了', 'info')
}

function removeSource(s) {
  draft.value.match.sources = draft.value.match.sources.filter((x) => sourceKey(x) !== sourceKey(s))
}

function removeBinding(i) {
  if ((draft.value.targets || []).length <= 1) {
    notify('至少保留一个转发目标', 'info')
    return
  }
  draft.value.targets.splice(i, 1)
}

function toggleManual() {
  manual.open = !manual.open
}

function addManual() {
  const value = String(manual.value || '').trim()
  const ad = String(manual.adapter || '').trim()
  if (!ad) {
    notify('还没有可用的 QQ 平台，请先在 AstrBot 里配置 QQ 平台', 'bad')
    return
  }
  if (!value) {
    notify('请先填写群号或 QQ 号', 'bad')
    return
  }
  if (!/^\d+$/.test(value)) {
    notify('群号 / QQ 号只能是数字', 'bad')
    return
  }
  const nb = normalizedBinding({
    adapter_id: ad,
    kind: manual.kind,
    target_id: value,
    display_name: manual.name,
  })
  if ((draft.value.targets || []).some((b) => bkey(b) === bkey(nb))) {
    notify('这个目标已经在列表里了', 'info')
    return
  }
  draft.value.targets.push(nb)
  manual.value = ''
  manual.name = ''
  notify('已添加目标')
}

// ---------------------------------------------------------------------------
// 保存
// ---------------------------------------------------------------------------
async function doSave(andTest) {
  if (saving.value) return
  touched.value = true
  const errs = validateRuleDraft(draft.value, ctx.value)
  if (errs.length) {
    notify(errs[0].message, 'bad')
    return
  }
  const payload = payloadOfRule(draft.value)
  saving.value = andTest ? 'test' : 'save'
  const res = await saveRule(payload, payload.enabled ? 'enable' : 'draft')
  if (!res || !res.ok) {
    saving.value = ''
    serverErrors.value = res && Array.isArray(res.errors) ? res.errors : []
    notify((res && (res.detail || (res.issues && res.issues[0]))) || '规则没有保存，请稍后再试', 'bad')
    return
  }
  serverErrors.value = []
  if (Array.isArray(res.rules)) store.rules = res.rules
  await loadTargets()
  baseline.value = JSON.stringify(draft.value)
  const saved = res.rule
  if (!andTest) {
    saving.value = ''
    notify(res.detail || '规则已保存，立即生效', 'ok')
    emit('saved', saved)
    emit('close')
    return
  }
  const t = await testRule(saved && saved.id)
  saving.value = ''
  notify(t.detail || (t.ok ? '测试消息已发出' : '测试消息没有发出去'), t.ok ? 'ok' : 'bad')
  emit('saved', saved)
  emit('close')
}
</script>

<template>
  <div v-if="open" class="mask drawer-mask rule-editor-mask" @click.self="requestClose">
    <aside class="drawer rule-drawer" role="dialog" aria-modal="true" :aria-label="title">
      <div class="drawer-head">
        <div class="rule-drawer-title">
          <h2>{{ title }}</h2>
          <p class="hint">保存后立即生效；按从上到下的顺序匹配。</p>
        </div>
        <button class="icon-btn" title="关闭" @click="requestClose"><Icon name="close" :size="18" /></button>
      </div>

      <div class="drawer-body rule-drawer-body">
        <!-- ① 基本信息 -->
        <section class="drawer-sec">
          <h3>① 基本信息</h3>
          <div class="rule-field">
            <label for="rule-name">规则名称 <span class="req">必填</span></label>
            <input
              id="rule-name"
              v-model.trim="draft.name"
              class="input"
              maxlength="60"
              placeholder="例如：阿明的视频卡片 → 福利群"
              autocomplete="off"
            />
            <p v-if="errAt('name')" class="field-err">{{ errAt('name') }}</p>
          </div>
          <label class="switch">
            <input v-model="draft.enabled" type="checkbox" />
            <span class="track"></span>
            <span class="switch-text">{{ draft.enabled ? '启用（保存后立即生效）' : '停用（只保存不转发）' }}</span>
          </label>
          <div class="rule-fallback">
            <label class="switch">
              <input type="checkbox" :checked="draft.fallback" @change="setFallback($event.target.checked)" />
              <span class="track"></span>
              <span class="switch-text">设为兜底规则</span>
            </label>
            <p class="hint">兜底规则只在其它规则都没命中时才生效，固定排在最后，只能有一条。</p>
            <p v-if="draft.fallback && otherFallback" class="callout warn small">
              <Icon name="alert" :size="14" />
              <span>已有兜底规则「{{ otherFallback.name || '未命名规则' }}」：一条兜底规则就够用了。要换兜底，请先把原来那条的「兜底」取消再保存。</span>
            </p>
            <p v-if="errAt('fallback')" class="field-err">{{ errAt('fallback') }}</p>
          </div>
        </section>

        <!-- ② 匹配来源 -->
        <section class="drawer-sec">
          <h3>② 匹配来源</h3>
          <div class="rule-field">
            <span class="rule-label">谁发来的消息</span>
            <div class="seg" role="group" aria-label="匹配来源">
              <button
                v-for="m in SOURCE_MODES"
                :key="m.key"
                type="button"
                :class="{ on: sourceMode === m.key }"
                :aria-pressed="sourceMode === m.key"
                @click="chooseSourceMode(m.key)"
              >{{ m.label }}</button>
            </div>
            <p class="hint">{{ sourceModeHint }}</p>
            <template v-if="sourceMode === 'pick'">
              <div v-if="pickedSources.length" class="chip-row">
                <span v-for="s in pickedSources" :key="sourceKey(s)" class="chip on rule-src-chip">
                  <Icon :name="s.kind === 'private' ? 'user' : 'inbox'" :size="13" />
                  <span>{{ sourceLabel(s, ctx) }}</span>
                  <button
                    type="button"
                    class="chip-x"
                    :title="`移除 ${sourceLabel(s, ctx)}`"
                    :aria-label="`移除 ${sourceLabel(s, ctx)}`"
                    @click="removeSource(s)"
                  ><Icon name="close" :size="12" /></button>
                </span>
              </div>
              <p v-else class="hint">还没有选具体的好友或群。</p>
              <button class="btn small" type="button" @click="openPicker('source')">
                <Icon name="plus" :size="13" /><span>选择好友或群</span>
              </button>
            </template>
            <p v-for="(e, i) in errsUnder('match.sources')" :key="i" class="field-err">{{ e.message }}</p>
          </div>

          <div class="rule-field">
            <span class="rule-label">消息类型（可多选，不选 = 所有类型）</span>
            <div class="chip-row">
              <button
                v-for="t in TYPES"
                :key="t.key"
                type="button"
                class="chip"
                :class="{ on: draft.match.types.includes(t.key) }"
                :aria-pressed="draft.match.types.includes(t.key)"
                @click="toggleType(t.key)"
              >{{ t.label }}</button>
            </div>
            <p v-for="(e, i) in errsUnder('match.types')" :key="i" class="field-err">{{ e.message }}</p>
          </div>

          <details class="fold rule-more" :open="moreOpen" @toggle="moreOpen = $event.target.open">
            <summary class="fold-sum">
              <span>更多条件（关键词，可选）</span>
              <span class="fold-meta">
                {{ draft.match.keywords_include.length || draft.match.keywords_exclude.length
                  ? `包含 ${draft.match.keywords_include.length} 个 · 不含 ${draft.match.keywords_exclude.length} 个`
                  : '没有设置关键词' }}
              </span>
            </summary>
            <div class="rule-field">
              <label for="rule-kw-in">文字包含任意一个关键词才转发</label>
              <input
                id="rule-kw-in"
                class="input"
                :value="kwInRaw"
                placeholder="多个用逗号隔开，例如：福利，抽奖（最多 10 个，每个最多 30 字）"
                autocomplete="off"
                @input="setKw('include', $event.target.value)"
              />
              <p v-for="(e, i) in errsUnder('match.keywords_include')" :key="i" class="field-err">{{ e.message }}</p>
            </div>
            <div class="rule-field">
              <label for="rule-kw-ex">文字出现这些词就不转发</label>
              <input
                id="rule-kw-ex"
                class="input"
                :value="kwExRaw"
                placeholder="多个用逗号隔开，例如：广告，刷单"
                autocomplete="off"
                @input="setKw('exclude', $event.target.value)"
              />
              <p v-for="(e, i) in errsUnder('match.keywords_exclude')" :key="i" class="field-err">{{ e.message }}</p>
            </div>
            <p class="hint">只对文字消息生效：看的是消息文字、视频标题和链接，不区分大小写。</p>
          </details>
        </section>

        <!-- ③ 转发目标与模板 -->
        <section class="drawer-sec">
          <h3>③ 转发到哪、用什么模板</h3>
          <p v-for="(e, i) in errsUnder('targets', true)" :key="i" class="field-err">{{ e.message }}</p>
          <p v-if="!(draft.targets || []).length" class="hint">还没有转发目标。至少添加一个，规则才会转发。</p>
          <div
            v-for="(b, i) in draft.targets"
            :key="bindingKey(b, i)"
            class="tgt-item"
            :class="{ bad: targetErrs(i).length }"
          >
            <div class="tgt-item-head">
              <span class="tgt-no">{{ i + 1 }}</span>
              <div class="tgt-item-main">
                <strong class="tgt-name">{{ bindingTitle(b) }}</strong>
                <p class="tgt-item-sub">{{ bindingSub(b) }}</p>
              </div>
              <button
                class="icon-btn"
                type="button"
                :title="draft.targets.length <= 1 ? '至少保留一个转发目标' : '移除这个目标'"
                :disabled="draft.targets.length <= 1"
                @click="removeBinding(i)"
              ><Icon name="close" :size="15" /></button>
            </div>
            <div class="tgt-item-tpl">
              <label :for="`tgt-tpl-${i}`">用哪个模板</label>
              <select :id="`tgt-tpl-${i}`" v-model="b.template_id" class="input">
                <option value="">用目标默认模板{{ defaultTplLabel(b) }}</option>
                <option v-for="tpl in templateOptions" :key="tpl.id" :value="tpl.id">{{ tpl.label }}</option>
              </select>
            </div>
            <p v-for="(e, k) in targetErrs(i)" :key="k" class="field-err">{{ e.message }}</p>
          </div>

          <div class="tgt-add">
            <button class="btn" type="button" @click="openPicker('target')">
              <Icon name="plus" :size="14" /><span>添加目标</span>
            </button>
            <button class="btn ghost small" type="button" @click="toggleManual">
              {{ manual.open ? '收起手动填写' : '手动填写群号 / QQ 号' }}
            </button>
          </div>

          <div v-if="manual.open" class="tgt-manual">
            <div class="tgt-manual-row">
              <select v-model="manual.adapter" class="input" aria-label="平台">
                <option v-for="p in store.platforms" :key="p.id" :value="p.id">
                  {{ p.name || p.id }}
                </option>
              </select>
              <div class="seg" role="group" aria-label="目标类型">
                <button type="button" :class="{ on: manual.kind === 'group' }" @click="manual.kind = 'group'">群聊</button>
                <button type="button" :class="{ on: manual.kind === 'private' }" @click="manual.kind = 'private'">私聊</button>
              </div>
            </div>
            <div class="tgt-manual-row">
              <input
                v-model.trim="manual.value"
                class="input"
                inputmode="numeric"
                :placeholder="manual.kind === 'group' ? '群号，例如 987654321' : 'QQ 号，例如 123456789'"
                aria-label="群号或 QQ 号"
              />
              <input v-model.trim="manual.name" class="input" maxlength="30" placeholder="备注名称（可选）" aria-label="备注名称" />
              <button class="btn small primary" type="button" @click="addManual">添加</button>
            </div>
            <p class="hint">保存规则时会自动把填写的目标加进资源库，之后可在「设置」里改名或停用。</p>
          </div>
        </section>

        <!-- ④ 实时摘要 -->
        <section class="drawer-sec">
          <h3>④ 效果预览</h3>
          <div class="callout rule-summary" :class="{ bad: errors.length > 0 }">
            <Icon name="rules" :size="16" />
            <span>{{ summary }}</span>
          </div>
          <ul v-if="errors.length" class="rule-err-list">
            <li v-for="(e, i) in errors" :key="i">
              <Icon name="alert" :size="13" /><span>{{ e.message }}</span>
            </li>
          </ul>
        </section>
      </div>

      <div class="drawer-foot">
        <span v-if="errors.length" class="drawer-foot-err">
          <Icon name="alert" :size="14" /><span>{{ errors.length }} 个问题待处理</span>
        </span>
        <span v-else-if="showErrors" class="drawer-foot-ok">
          <Icon name="check" :size="14" /><span>检查通过，可以保存</span>
        </span>
        <span v-else class="drawer-foot-hint">填好后保存，立即生效</span>
        <div class="drawer-foot-actions">
          <button class="btn" type="button" :disabled="!!saving" @click="requestClose">取消</button>
          <button class="btn primary" type="button" :disabled="!!saving" @click="doSave(false)">
            {{ saving === 'save' ? '正在保存…' : '保存并生效' }}
          </button>
          <button class="btn" type="button" :disabled="!!saving" @click="doSave(true)">
            <Icon name="bolt" :size="14" /><span>{{ saving === 'test' ? '正在保存并测试…' : '保存并测试发送' }}</span>
          </button>
        </div>
      </div>

      <!-- 放弃修改确认 -->
      <div v-if="confirmClose" class="mask confirm-mask" @click.self="confirmClose = false">
        <div class="modal modal-small" role="alertdialog" aria-modal="true" aria-label="放弃修改">
          <h2>规则还没有保存</h2>
          <p class="hint">关闭后刚才的修改会丢掉，确定放弃吗？</p>
          <div class="modal-actions">
            <button class="btn" type="button" @click="confirmClose = false">继续编辑</button>
            <button class="btn danger" type="button" @click="discard">放弃修改</button>
          </div>
        </div>
      </div>

      <ResourcePickerModal
        :open="picker.open"
        :mode="picker.mode"
        :selected="picker.selected"
        @close="closePicker"
        @confirm="onPicked"
      />
    </aside>
  </div>
</template>

<script setup>
// 消息模板页（7R-3）：左边模板列表 + 模板库，中间积木编辑，右边 QQ 气泡预览 + 校验结果。
// 预览和校验走 templates/preview（和实际发送同一套排版）；保存前先校验，硬错误不保存、软提示允许保存。
// QQ 官方机器人每条消息只能带 1 个图片或视频：被官方机器人目标使用的模板固定按官方校验，其它模板可以手动切过去检查。
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { blockLabel, cloneBlockWithNewIds, cloneBlocks, isOfficial, newBlockId } from '../shared.js'
import {
  deleteTemplate,
  isNotLoggedIn,
  loadTemplates,
  notify,
  openLogin,
  previewTemplate,
  saveTemplate,
  store,
  ui,
} from '../store.js'
import Icon from '../components/Icon.vue'
import TemplateBlock from '../components/TemplateBlock.vue'

const templates = computed(() => store.templates || [])
const presets = computed(() => store.presets || [])
const placeholders = computed(() => store.placeholders || [])
const limits = computed(() => store.templateLimits || {})
const maxMediaGeneral = computed(() => Number(limits.value.max_media || 0) || 9)
const maxButtons = computed(() => Number(limits.value.max_buttons_per_row || 0) || 5)
const maxLength = computed(() => Number(limits.value.max_length || 0) || 1000)
const notLoggedIn = computed(() => isNotLoggedIn())

// 添加积木面板：常用的放在外面，「来源 / 时间 / 昵称 / 群名」收在「更多」里
const PALETTE = [
  {
    title: '文字',
    items: [
      { type: 'text', label: '文本' },
      { type: 'title', label: '标题' },
      { type: 'desc', label: '描述' },
      { type: 'link', label: '链接' },
      { type: 'info', label: '信息行' },
    ],
  },
  {
    title: '媒体',
    items: [
      { type: 'image', label: '图片' },
      { type: 'video', label: '视频' },
      { type: 'voice', label: '语音' },
    ],
  },
  {
    title: '装饰',
    items: [
      { type: 'divider', label: '分割线' },
      { type: 'gap', label: '间距' },
    ],
  },
  { title: '交互', items: [{ type: 'button', label: '按钮' }] },
]
const MORE_TEXT = [
  { type: 'source', label: '来源平台' },
  { type: 'time', label: '时间' },
  { type: 'nickname', label: '昵称' },
  { type: 'group', label: '群名' },
]

const DEFAULTS = {
  text: () => ({ text: '在这里写文字' }),
  title: () => ({ text: '${title}' }),
  desc: () => ({ text: '${desc}' }),
  link: () => ({ text: '${link}' }),
  info: () => ({}),
  source: () => ({}),
  time: () => ({}),
  nickname: () => ({}),
  group: () => ({}),
  image: () => ({ source: 'media', url: '' }),
  video: () => ({ source: 'media', url: '' }),
  voice: () => ({ source: 'media', url: '' }),
  divider: () => ({}),
  gap: () => ({ size: 12 }),
}

// ---------------------------------------------------------------------------
// 状态
// ---------------------------------------------------------------------------
const selectedId = ref('')
const draft = reactive({ id: '', name: '', blocks: [], preset: '', builtin: false })
const baseline = ref('')
const platformMode = ref('') // '' = 普通 QQ（NapCat 等）；'qq_official' = QQ 官方机器人
const busy = ref('')
const confirmDelete = ref(false)
const pendingSwitch = ref(null)
const sampleKey = ref('private')
const flashId = ref('')
const nameInput = ref(null)

const preview = reactive({
  ok: true,
  loading: false,
  text: '',
  lines: [],
  media: [],
  empty: false,
  fallback: false,
  issues: [],
  errors: [],
  warnings: [],
  maxMedia: 0,
  maxLength: 0,
})

const isBuiltin = computed(() => !!draft.builtin)
const isNew = computed(() => !draft.id)
const snapshot = computed(() => snapshotOf(draft.name, draft.blocks, draft.preset))
const dirty = computed(() => snapshot.value !== baseline.value)
const officialUsed = computed(() => isOfficialTemplate(draft.id))
const usage = computed(() => usageMap.value[draft.id] || { rules: [], targets: [] })
const usageCount = computed(() => usage.value.rules.length + usage.value.targets.length)
const officialLock = computed(() => platformMode.value === 'qq_official')
const maxMediaNow = computed(() => (officialLock.value ? 1 : maxMediaGeneral.value))
// 媒体上限的说明文字只有这一份来源：官方机器人固定锁 1（不跟随设置），其它平台才显示设置里的数字
const OFFICIAL_MEDIA_TEXT = 'QQ 官方机器人每条消息最多带 1 个图片/视频（固定限制，不跟随「设置」里的媒体数）'
const mediaLimitText = computed(() =>
  officialLock.value ? OFFICIAL_MEDIA_TEXT : `每条消息最多带 ${maxMediaGeneral.value} 个图片/视频（在「设置」里可以改）`,
)
const saveBlockedTip = computed(() => (notLoggedIn.value ? '先扫码登录抖音后才能保存模板' : ''))

const stateText = computed(() => {
  if (isBuiltin.value) return '内置默认模板（只读）'
  if (busy.value === 'save') return '正在保存…'
  if (dirty.value) return '有未保存的修改'
  if (isNew.value) return '新模板 · 还没保存'
  return '已保存'
})
const stateTone = computed(() => {
  if (isBuiltin.value) return 'tone-muted'
  if (busy.value === 'save') return 'tone-info'
  if (dirty.value) return 'tone-warn'
  if (isNew.value) return 'tone-info'
  return 'tone-ok'
})

// ---------------------------------------------------------------------------
// 模板列表 / 使用情况 / 平台
// ---------------------------------------------------------------------------
function snapshotOf(name, blocks, preset) {
  return JSON.stringify({ name: String(name || '').trim(), blocks: blocks || [], preset: String(preset || '') })
}

function normalizeBlocks(blocks) {
  for (const b of blocks || []) {
    if (!b || typeof b !== 'object') continue
    if ((b.type === 'title' || b.type === 'desc' || b.type === 'link') && b.text === undefined) {
      b.text = '${' + b.type + '}'
    }
    if ((b.type === 'image' || b.type === 'video' || b.type === 'voice') && !b.source) b.source = 'media'
    if (b.type === 'button' && !b.style) b.style = 'primary'
    if (b.type === 'gap' && b.size === undefined) b.size = 12
    if (Array.isArray(b.children)) normalizeBlocks(b.children)
  }
  return blocks
}

function countAll(blocks) {
  let n = 0
  for (const b of blocks || []) {
    if (!b || typeof b !== 'object') continue
    n += 1
    if (Array.isArray(b.children)) n += countAll(b.children)
  }
  return n
}

function blockCount(t) {
  return countAll(Array.isArray(t && t.blocks) ? t.blocks : [])
}

function presetName(id) {
  const p = presets.value.find((x) => x.id === id)
  return p ? p.name : id
}

function usageOf(tid) {
  const rules = []
  const targets = []
  if (!tid) return { rules, targets }
  for (const r of store.rules || []) {
    if ((r.targets || []).some((t) => t && t.template_id === tid)) rules.push(r.name || '未命名规则')
  }
  for (const t of store.targets || []) {
    if (t && t.default_template_id === tid) targets.push(t.display_name || t.label || '目标')
  }
  return { rules, targets }
}

const usageMap = computed(() => {
  const m = {}
  for (const t of templates.value) m[t.id] = usageOf(t.id)
  return m
})

function adapterOfficial(adapterId) {
  if (!adapterId) return false
  if (isOfficial(store.platforms, adapterId)) return true
  return String(adapterId).toLowerCase().startsWith('qq_official')
}

// 这个模板有没有被 QQ 官方机器人的目标用（规则里的连接级模板、目标的默认模板都算）
function isOfficialTemplate(tid) {
  if (!tid) return false
  for (const r of store.rules || []) {
    for (const t of r.targets || []) {
      if (!t || t.template_id !== tid) continue
      if (t.target_id && !t.adapter_id) {
        const res = (store.targets || []).find((x) => x.id === t.target_id)
        if (res && adapterOfficial(res.adapter)) return true
      } else if (t.adapter_id && adapterOfficial(t.adapter_id)) return true
    }
  }
  for (const t of store.targets || []) {
    if (t && t.default_template_id === tid && adapterOfficial(t.adapter)) return true
  }
  return false
}

function setPlatform(mode) {
  if (mode === platformMode.value) return
  if (mode !== 'qq_official' && officialUsed.value) {
    notify('这个模板正被 QQ 官方机器人的目标使用，固定按官方机器人校验', 'info')
    return
  }
  platformMode.value = mode
}

// ---------------------------------------------------------------------------
// 预览与校验
// ---------------------------------------------------------------------------
function samplePayload() {
  if (sampleKey.value === 'group') {
    return {
      source_kind: 'group',
      group: '福利群',
      nickname: '小红',
      title: '',
      desc: '大家好，这是群里的示例消息。',
      link: '',
    }
  }
  return { source_kind: 'private' }
}

let previewTimer = null
let previewSeq = 0

function schedulePreview() {
  preview.loading = true
  clearTimeout(previewTimer)
  previewTimer = setTimeout(() => {
    runPreview()
  }, 300)
}

async function runPreview() {
  clearTimeout(previewTimer)
  const seq = ++previewSeq
  preview.loading = true
  const payload = {
    name: draft.name,
    blocks: JSON.parse(JSON.stringify(draft.blocks)),
    platform_type: platformMode.value,
    sample: samplePayload(),
  }
  const res = await previewTemplate(payload)
  if (seq !== previewSeq) return
  preview.loading = false
  if (!res || !res.ok) {
    preview.ok = false
    preview.issues = []
    preview.errors = [(res && res.detail) || '预览没有成功，请稍后再试']
    preview.warnings = []
    preview.text = ''
    preview.lines = []
    preview.media = []
    preview.empty = true
    preview.fallback = false
    return
  }
  const rendered = res.rendered || {}
  preview.ok = true
  preview.text = String(rendered.text || '')
  preview.lines = Array.isArray(rendered.lines) ? rendered.lines : preview.text ? preview.text.split('\n') : []
  preview.media = Array.isArray(rendered.media) ? rendered.media : []
  preview.empty = !!rendered.empty
  preview.fallback = !!res.fallback
  preview.issues = Array.isArray(res.issues) ? res.issues : []
  preview.errors = preview.issues.filter((i) => i && i.severity === 'error')
  preview.warnings = preview.issues.filter((i) => i && i.severity !== 'error')
  preview.maxMedia = Number(res.max_media || 0)
  preview.maxLength = Number(res.max_length || 0)
}

watch(
  () => [draft.name, draft.blocks, platformMode.value, sampleKey.value],
  () => schedulePreview(),
  { deep: true },
)

const issuesBy = computed(() => {
  const m = {}
  for (const is of preview.issues) {
    const bid = String((is && is.block_id) || '')
    if (!bid) continue
    if (!m[bid]) m[bid] = []
    m[bid].push(is)
  }
  return m
})

const blockWhere = computed(() => {
  const m = {}
  const walk = (list, prefix) => {
    for (const b of list || []) {
      if (!b || !b.id) continue
      m[b.id] = `${prefix}（${blockLabel(b.type)}）`
      if (Array.isArray(b.children)) walk(b.children, prefix + ' 里的子积木')
    }
  }
  ;(draft.blocks || []).forEach((b, i) => {
    if (!b || !b.id) return
    m[b.id] = `第 ${i + 1} 个积木（${blockLabel(b.type)}）`
    if (Array.isArray(b.children)) walk(b.children, `第 ${i + 1} 个积木里`)
  })
  return m
})

function issueWhere(is) {
  const bid = String((is && is.block_id) || '')
  if (!bid) {
    if (is.path === 'name') return '模板名称'
    if (is.path === 'blocks') return '整个模板'
    return ''
  }
  return blockWhere.value[bid] || ''
}

function focusIssue(is) {
  if (!is) return
  const bid = String(is.block_id || '')
  if (!bid) {
    if (is.path === 'name' && nameInput.value) nameInput.value.focus()
    return
  }
  const el = [...document.querySelectorAll('.blk, .blk-sub')].find((x) => x.getAttribute('data-bid') === bid)
  if (!el) return
  try {
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
  } catch (e) {
    // 某些沙箱里不能滚动，忽略
  }
  flashId.value = bid
  setTimeout(() => {
    if (flashId.value === bid) flashId.value = ''
  }, 1600)
}

function mediaName(url) {
  const s = String(url || '')
  try {
    const u = new URL(s)
    const seg = u.pathname.split('/').filter(Boolean).pop()
    return seg || u.host
  } catch (e) {
    return s.slice(0, 40) || '示例媒体'
  }
}

// ---------------------------------------------------------------------------
// 打开 / 切换模板
// ---------------------------------------------------------------------------
function openTemplate(t, opts = {}) {
  if (!t) return
  selectedId.value = t.id || ''
  ui.templateId = t.id || ''
  draft.id = t.id || ''
  draft.name = t.name || ''
  draft.blocks = normalizeBlocks(cloneBlocks(t.blocks))
  draft.preset = t.preset || ''
  draft.builtin = !!t.builtin
  baseline.value = snapshotOf(draft.name, draft.blocks, draft.preset)
  confirmDelete.value = false
  if (isOfficialTemplate(draft.id)) platformMode.value = 'qq_official'
  else if (!opts.keepPlatform) platformMode.value = ''
  runPreview()
}

function openBlank() {
  selectedId.value = '__new__'
  ui.templateId = '__new__'
  draft.id = ''
  draft.name = ''
  draft.blocks = []
  draft.preset = ''
  draft.builtin = false
  baseline.value = snapshotOf('', [], '')
  confirmDelete.value = false
  platformMode.value = ''
  runPreview()
}

function selectTemplate(t) {
  if (!t || t.id === selectedId.value) return
  if (dirty.value) {
    pendingSwitch.value = { kind: 'template', id: t.id }
    return
  }
  openTemplate(t)
}

function startBlank() {
  if (selectedId.value === '__new__') return
  if (dirty.value) {
    pendingSwitch.value = { kind: 'blank' }
    return
  }
  openBlank()
}

function goPending(target) {
  if (!target) return
  if (target.kind === 'template') {
    const t = templates.value.find((x) => x.id === target.id)
    if (t) openTemplate(t)
  } else if (target.kind === 'blank') {
    openBlank()
  } else if (target.kind === 'preset') {
    const p = presets.value.find((x) => x.id === target.id)
    if (p) doCopyPreset(p)
  }
}

async function pendingSaveAndGo() {
  const target = pendingSwitch.value
  if (!target || busy.value) return
  if (String(draft.name || '').trim() || (draft.blocks || []).length) {
    const ok = await doSave()
    if (!ok) return
  }
  pendingSwitch.value = null
  goPending(target)
}

function pendingDiscard() {
  const target = pendingSwitch.value
  pendingSwitch.value = null
  goPending(target)
}

function cancelSwitch() {
  pendingSwitch.value = null
}

// ---------------------------------------------------------------------------
// 模板库复制
// ---------------------------------------------------------------------------
function issueText(x) {
  return typeof x === 'string' ? x : (x && x.message) || ''
}

function firstIssue(res) {
  const list = res && res.issues
  if (Array.isArray(list) && list.length) {
    const err = list.find((i) => i && i.severity === 'error')
    return issueText(err || list[0]) || res.detail || '操作没有成功'
  }
  return (res && res.detail) || '操作没有成功'
}

function copyPreset(p) {
  if (!p || busy.value) return
  if (dirty.value) {
    pendingSwitch.value = { kind: 'preset', id: p.id }
    return
  }
  doCopyPreset(p)
}

async function doCopyPreset(p) {
  if (!p || busy.value) return
  if (notLoggedIn.value) {
    notify('先扫码登录抖音，才能把模板库复制成新模板', 'info')
    openLogin()
    return
  }
  busy.value = `preset:${p.id}`
  const res = await saveTemplate({ preset: p.id, name: `${p.name} 副本` })
  busy.value = ''
  if (!res.ok) {
    notify(firstIssue(res), 'bad')
    return
  }
  const name = (res.template && res.template.name) || `${p.name} 副本`
  notify(`已从模板库复制到「已有模板」：${name}，可以在中间继续修改`, 'ok')
  await loadTemplates()
  const saved =
    (res.template && res.template.id && templates.value.find((t) => t.id === res.template.id)) || res.template
  if (saved) openTemplate(saved)
}

// ---------------------------------------------------------------------------
// 保存 / 另存 / 恢复 / 删除
// ---------------------------------------------------------------------------
function payloadOf(extra) {
  const out = {
    name: String(draft.name || '').trim(),
    blocks: JSON.parse(JSON.stringify(draft.blocks)),
    preset: draft.preset || '',
    platform_type: platformMode.value,
  }
  if (draft.id) out.id = draft.id
  return Object.assign(out, extra || {})
}

function applyServerIssues(res) {
  if (!res || !Array.isArray(res.issues) || !res.issues.length) return
  preview.issues = res.issues
  preview.errors = res.issues.filter((i) => i && i.severity === 'error')
  preview.warnings = res.issues.filter((i) => i && i.severity !== 'error')
}

async function doSave() {
  if (busy.value || isBuiltin.value) return false
  if (notLoggedIn.value) {
    notify('先扫码登录抖音，才能保存模板', 'info')
    openLogin()
    return false
  }
  if (!String(draft.name || '').trim()) {
    notify('模板名称不能为空，请先给模板起个名字', 'bad')
    if (nameInput.value) nameInput.value.focus()
    return false
  }
  busy.value = 'save'
  await runPreview()
  if (!preview.ok || preview.errors.length) {
    busy.value = ''
    if (preview.errors.length) {
      notify('模板还没有保存：请先修正标红的问题', 'bad')
      focusIssue(preview.errors[0])
    } else {
      notify('校验没有成功，请稍后再保存', 'bad')
    }
    return false
  }
  const res = await saveTemplate(payloadOf())
  busy.value = ''
  if (!res.ok) {
    applyServerIssues(res)
    notify(firstIssue(res) || '模板没有保存，请先修正标红的问题', 'bad')
    return false
  }
  const warned = Array.isArray(res.warnings) && res.warnings.length > 0
  notify(res.detail || '模板已保存', warned ? 'warn' : 'ok')
  await loadTemplates()
  const saved =
    (res.template && res.template.id && templates.value.find((t) => t.id === res.template.id)) || res.template
  if (saved) openTemplate(saved, { keepPlatform: true })
  return true
}

async function saveAsNew() {
  if (busy.value) return
  if (notLoggedIn.value) {
    notify('先扫码登录抖音，才能另存为新模板', 'info')
    openLogin()
    return
  }
  const name = String(draft.name || '').trim()
  const copyName = name ? `${name} 副本` : '未命名模板'
  busy.value = 'saveas'
  const res = await saveTemplate({
    name: copyName,
    blocks: JSON.parse(JSON.stringify(draft.blocks)),
    preset: draft.preset || '',
    platform_type: platformMode.value,
  })
  busy.value = ''
  if (!res.ok) {
    applyServerIssues(res)
    notify(firstIssue(res) || '模板没有保存，请先修正标红的问题', 'bad')
    return
  }
  const warned = Array.isArray(res.warnings) && res.warnings.length > 0
  const savedName = (res.template && res.template.name) || copyName
  notify(`已另存为新模板「${savedName}」`, warned ? 'warn' : 'ok')
  await loadTemplates()
  const saved =
    (res.template && res.template.id && templates.value.find((t) => t.id === res.template.id)) || res.template
  if (saved) openTemplate(saved, { keepPlatform: true })
}

function resetDraft() {
  if (!dirty.value || busy.value) return
  if (draft.id) {
    const t = templates.value.find((x) => x.id === draft.id)
    if (!t) return
    openTemplate(t, { keepPlatform: true })
    notify('已恢复到上次保存的内容', 'info')
  } else {
    openBlank()
    notify('已清空新模板的内容', 'info')
  }
}

function askDelete() {
  if (isBuiltin.value || busy.value) return
  if (usageCount.value) {
    notify(`还有 ${usageCount.value} 处在用这个模板，请先改掉再删`, 'info')
    return
  }
  confirmDelete.value = true
}

async function doDelete() {
  if (busy.value || !draft.id) return
  busy.value = 'delete'
  const res = await deleteTemplate(draft.id)
  busy.value = ''
  confirmDelete.value = false
  if (!res.ok) {
    notify(res.detail || '模板没有删除', 'bad')
    return
  }
  notify(res.detail || '模板已删除', 'ok')
  const oldId = draft.id
  await loadTemplates()
  const next = templates.value.find((t) => t.id !== oldId) || templates.value[0]
  if (next) openTemplate(next)
  else openBlank()
}

// ---------------------------------------------------------------------------
// 积木编辑
// ---------------------------------------------------------------------------
function countType(blocks, types) {
  let n = 0
  for (const b of blocks || []) {
    if (!b || typeof b !== 'object') continue
    if (types.includes(b.type)) n += 1
    if (Array.isArray(b.children)) n += countType(b.children, types)
  }
  return n
}

const mediaCount = computed(() => countType(draft.blocks, ['image', 'video']))
const hasVideo = computed(() => countType(draft.blocks, ['video']) > 0)
const mediaFull = computed(() => maxMediaNow.value > 0 && mediaCount.value >= maxMediaNow.value)

function paletteDisabled(type) {
  if (isBuiltin.value) return true
  if (type === 'button') return false
  if (type === 'video' && hasVideo.value) return true
  if ((type === 'image' || type === 'video') && mediaFull.value) return true
  return false
}

function paletteTitle(type) {
  if (isBuiltin.value) return '内置默认模板不能修改，先点「复制一份再改」'
  if (type === 'video' && hasVideo.value) return '视频最多放 1 个'
  if ((type === 'image' || type === 'video') && mediaFull.value) {
    return officialLock.value ? OFFICIAL_MEDIA_TEXT : mediaLimitText.value
  }
  return `添加一个「${blockLabel(type)}」积木`
}

function isButtonish(b) {
  if (!b) return false
  if (b.type === 'button') return true
  if (b.type === 'row') {
    const ch = Array.isArray(b.children) ? b.children : []
    return ch.length > 0 && ch.every((c) => c && c.type === 'button')
  }
  return false
}

function makeBlock(type) {
  const extra = DEFAULTS[type] ? DEFAULTS[type]() : {}
  return { id: newBlockId(), type, ...extra }
}

function newButtonBlock() {
  return { id: newBlockId(), type: 'button', label: '打开链接', url: '${link}', style: 'primary' }
}

// 新积木放哪：按钮固定最后；视频只能第一位或最后一位（有按钮时只能放第一位）
function insertIndexFor(type) {
  const blocks = draft.blocks
  if (type === 'video') {
    if (blocks.some(isButtonish)) return 0
    return blocks.length
  }
  let i = blocks.length
  while (i > 0 && isButtonish(blocks[i - 1])) i -= 1
  return i
}

function addBlock(type) {
  if (isBuiltin.value) return
  if (paletteDisabled(type)) {
    notify(paletteTitle(type), 'info')
    return
  }
  if (type === 'button') {
    addButton()
    return
  }
  const blocks = draft.blocks
  const at = insertIndexFor(type)
  blocks.splice(at, 0, makeBlock(type))
  if (type === 'video' && at === 0 && blocks.length > 1) {
    notify('视频只能放第一位或最后一位，已放到第一位', 'info')
  } else if (at < blocks.length - 1) {
    notify('已放到按钮前面（按钮必须放在最后面）', 'info')
  }
}

function addButton() {
  if (isBuiltin.value) return
  const blocks = draft.blocks
  const last = blocks[blocks.length - 1]
  if (last && last.type === 'row' && isButtonish(last)) {
    if (!Array.isArray(last.children)) last.children = []
    if (last.children.length < maxButtons.value) {
      last.children.push(newButtonBlock())
      return
    }
  }
  if (last && last.type === 'button') {
    // 末尾是单个按钮：把它和新按钮合并成一行
    blocks.splice(blocks.length - 1, 1, { id: newBlockId(), type: 'row', children: [last, newButtonBlock()] })
    return
  }
  blocks.push({ id: newBlockId(), type: 'row', children: [newButtonBlock()] })
}

// 按钮（单个按钮或整行按钮）必须排在最下面：不能上移到普通积木前面，普通积木也不能下移到按钮后面
function moveBlocked(i, delta) {
  const blocks = draft.blocks
  const j = i + delta
  if (j < 0 || j >= blocks.length) return ''
  const a = blocks[i]
  const b = blocks[j]
  if (isButtonish(a) && !isButtonish(b)) return '按钮必须放在所有其他积木的最后面，不能移到普通积木前面'
  if (!isButtonish(a) && isButtonish(b)) return '按钮必须放在所有其他积木的最后面，普通积木不能移到按钮后面'
  return ''
}

function moveBlock(i, delta) {
  if (isBuiltin.value) return
  const why = moveBlocked(i, delta)
  if (why) {
    notify(why, 'info')
    return
  }
  const blocks = draft.blocks
  const to = i + delta
  if (to < 0 || to >= blocks.length) return
  const tmp = blocks[i]
  blocks[i] = blocks[to]
  blocks[to] = tmp
}

function removeBlock(i) {
  if (isBuiltin.value) return
  draft.blocks.splice(i, 1)
}

function duplicateBlock(i) {
  if (isBuiltin.value) return
  const b = draft.blocks[i]
  if (!b) return
  if (b.type === 'video' && hasVideo.value) {
    notify('视频最多放 1 个', 'info')
    return
  }
  draft.blocks.splice(i + 1, 0, cloneBlockWithNewIds(b))
}

// ---------------------------------------------------------------------------
// 初始化
// ---------------------------------------------------------------------------
onMounted(async () => {
  if (!templates.value.length) await loadTemplates()
  const wanted = ui.templateId && templates.value.find((t) => t.id === ui.templateId)
  const first = wanted || templates.value.find((t) => !t.builtin) || templates.value[0]
  if (first) openTemplate(first)
  else openBlank()
})

onBeforeUnmount(() => {
  clearTimeout(previewTimer)
})
</script>

<template>
  <div class="page">
    <header class="page-head">
      <h1>消息模板</h1>
      <p class="page-sub">
        左边选模板，中间拼积木，右边看发到 QQ 的样子。预览和实际发送用同一套排版；保存前会自动校验，标红的问题改完才能保存。
      </p>
    </header>

    <!-- 未登录时优先提示「先扫码登录」 -->
    <div v-if="notLoggedIn" class="callout info callout-action">
      <Icon name="user" :size="16" />
      <span>还没有登录抖音。当前可先查看、试用和本地编辑模板；登录后才能保存并用于转发。</span>
      <button class="btn small primary" @click="openLogin">先扫码登录</button>
    </div>

    <div class="tpl-layout">
      <!-- 左：模板列表 + 模板库 -->
      <aside class="card tpl-list-card" aria-label="模板列表">
        <div class="card-head">
          <div>
            <h2>模板 <span class="badge b-muted">{{ templates.length }}</span></h2>
            <p class="card-sub">点一个模板，在中间修改，右边实时看效果。</p>
          </div>
        </div>
        <div class="tpl-list-actions">
          <button class="btn small" type="button" :disabled="!!busy" @click="startBlank">
            <Icon name="plus" :size="13" /><span>新建空白模板</span>
          </button>
        </div>
        <ul class="tpl-nav">
          <li v-for="t in templates" :key="t.id">
            <button
              type="button"
              class="tpl-nav-item"
              :class="{ on: selectedId === t.id }"
              :aria-current="selectedId === t.id ? 'true' : undefined"
              @click="selectTemplate(t)"
            >
              <span class="tpl-nav-name">{{ t.name || '未命名模板' }}</span>
              <span class="tpl-nav-meta">
                {{ blockCount(t) }} 个积木
                <template v-if="t.builtin"> · 内置默认</template>
                <template v-else-if="t.preset"> · 来自预设：{{ presetName(t.preset) }}</template>
              </span>
              <span v-if="t.builtin" class="tpl-nav-use muted">没指定模板时用它</span>
              <span v-else-if="(usageMap[t.id] && usageMap[t.id].rules.length + usageMap[t.id].targets.length) > 0" class="tpl-nav-use">
                在用 {{ usageMap[t.id].rules.length + usageMap[t.id].targets.length }} 处
              </span>
              <span v-else class="tpl-nav-use muted">没被规则使用</span>
            </button>
          </li>
          <li v-if="selectedId === '__new__'">
            <button type="button" class="tpl-nav-item on" aria-current="true">
              <span class="tpl-nav-name">{{ draft.name || '新模板' }}</span>
              <span class="tpl-nav-meta">新模板 · 还没保存</span>
            </button>
          </li>
        </ul>

        <div class="tpl-lib">
          <div class="tpl-lib-head">
            <strong>模板库</strong>
            <span class="hint">点「复制到已有模板」会存成一个新模板，并直接打开编辑。</span>
          </div>
          <div v-for="p in presets" :key="p.id" class="tpl-lib-item">
            <div class="tpl-lib-main">
              <strong>{{ p.name }}</strong>
              <p class="hint">{{ p.description }}</p>
            </div>
            <button
              class="btn small"
              type="button"
              :disabled="!!busy || notLoggedIn"
              :title="notLoggedIn ? saveBlockedTip : ''"
              @click="copyPreset(p)"
            >
              {{ busy === 'preset:' + p.id ? '正在复制…' : '复制到已有模板' }}
            </button>
          </div>
        </div>
      </aside>

      <!-- 中：积木编辑 -->
      <section class="card tpl-editor" aria-label="编辑模板">
        <div class="card-head tpl-editor-head">
          <div>
            <div class="tpl-name-row">
            <template v-if="isBuiltin">
              <h2>{{ draft.name || '默认模板' }}</h2>
              <span class="badge b-info">内置默认</span>
            </template>
            <template v-else>
              <input
                ref="nameInput"
                v-model.trim="draft.name"
                class="input tpl-name-input"
                maxlength="40"
                aria-label="模板名称"
                placeholder="给模板起个名字"
              />
              <span v-if="!draft.id" class="badge b-info">新模板 · 还没保存</span>
              <span v-else-if="draft.preset" class="badge b-muted">来自预设：{{ presetName(draft.preset) }}</span>
              <span v-else class="badge b-muted">自定义模板</span>
            </template>
          </div>

          <div class="tpl-save-actions">
            <span class="tpl-state" :class="stateTone"><span class="sdot"></span>{{ stateText }}</span>
            <template v-if="isBuiltin">
              <button
                class="btn small primary"
                type="button"
                :disabled="!!busy || notLoggedIn"
                :title="notLoggedIn ? saveBlockedTip : '复制成一个可编辑的新模板'"
                @click="saveAsNew"
              >
                <Icon name="copy" :size="13" /><span>{{ busy === 'saveas' ? '正在复制…' : '复制一份再改' }}</span>
              </button>
            </template>
            <template v-else>
              <button
                class="btn small primary"
                type="button"
                :disabled="!!busy || !dirty || notLoggedIn"
                :title="notLoggedIn ? saveBlockedTip : dirty ? '校验通过后保存，立即生效' : '还没有改动，不用保存'"
                @click="doSave"
              >
                <Icon name="check" :size="13" /><span>{{ busy === 'save' ? '正在保存…' : '保存修改' }}</span>
              </button>
              <button
                class="btn small"
                type="button"
                :disabled="!!busy || notLoggedIn"
                :title="notLoggedIn ? saveBlockedTip : '复制成一个新模板保存，当前模板不变'"
                @click="saveAsNew"
              >{{ busy === 'saveas' ? '正在另存…' : '另存为新模板' }}</button>
              <button
                class="btn small"
                type="button"
                :disabled="!!busy || !dirty"
                title="放弃修改，恢复成上次保存的样子"
                @click="resetDraft"
              >恢复上次保存</button>
              <button
                class="btn small ghost"
                type="button"
                :disabled="!!busy || (!!draft.id && usageCount > 0)"
                :title="draft.id && usageCount > 0 ? `还有 ${usageCount} 处在用这个模板，请先改掉再删` : '删除这个模板'"
                @click="askDelete"
              >删除</button>
            </template>
            </div>
          </div>
        </div>

        <!-- 使用情况 -->
        <p v-if="isBuiltin" class="tpl-usage">没有指定模板的规则和目标，都会用这个内置默认模板。</p>
        <p v-else-if="usageCount" class="tpl-usage">
          <span>正在使用：</span>
          <span v-for="(n, i) in usage.rules" :key="'r' + i" class="badge b-muted">规则「{{ n }}」</span>
          <span v-for="(n, i) in usage.targets" :key="'t' + i" class="badge b-muted">目标「{{ n }}」的默认模板</span>
        </p>
        <p v-else-if="!isNew" class="tpl-usage">现在没有规则或目标在用这个模板；可以放心修改，也可以删除。</p>

        <div v-if="isBuiltin" class="callout info">
          <Icon name="shield" :size="16" />
          <span>内置默认模板不能直接修改。点上面的「复制一份再改」会新建一个可编辑的模板，规则和目标可以指定用它。</span>
        </div>
        <div v-if="confirmDelete" class="callout warn callout-action">
          <Icon name="alert" :size="16" />
          <span>删除「{{ draft.name || '未命名模板' }}」？删除后不能恢复。</span>
          <button class="btn small danger" type="button" :disabled="busy === 'delete'" @click="doDelete">
            {{ busy === 'delete' ? '正在删除…' : '确认删除' }}
          </button>
          <button class="btn small" type="button" :disabled="busy === 'delete'" @click="confirmDelete = false">取消</button>
        </div>

        <!-- 添加积木 -->
        <div v-if="!isBuiltin" class="tpl-palette">
          <div class="tpl-palette-head">
            <strong>添加积木</strong>
            <span class="hint">点一下就加到模板里；文字默认纵向排列，一行多块请用「信息行」或「按钮行」。顺序用积木左边的箭头调整，按钮会自动排在最后。</span>
          </div>
          <div v-for="g in PALETTE" :key="g.title" class="tpl-pal-group">
            <span class="tpl-pal-title">{{ g.title }}</span>
            <div class="tpl-pal-btns">
              <button
                v-for="it in g.items"
                :key="it.type"
                type="button"
                class="btn small tpl-pal-btn"
                :disabled="paletteDisabled(it.type)"
                :title="paletteTitle(it.type)"
                @click="addBlock(it.type)"
              >
                <Icon name="plus" :size="12" /><span>{{ it.label }}</span>
              </button>
            </div>
          </div>
          <details class="tpl-pal-more">
            <summary class="hint">更多文字积木：来源平台 / 时间 / 昵称 / 群名</summary>
            <div class="tpl-pal-btns">
              <button
                v-for="it in MORE_TEXT"
                :key="it.type"
                type="button"
                class="btn small tpl-pal-btn"
                :disabled="paletteDisabled(it.type)"
                :title="paletteTitle(it.type)"
                @click="addBlock(it.type)"
              >
                <Icon name="plus" :size="12" /><span>{{ it.label }}</span>
              </button>
            </div>
          </details>
          <p v-if="officialLock" class="tpl-lock-note">
            <Icon name="shield" :size="14" />
            <span>QQ 官方机器人每条消息最多带 <strong>1</strong> 个图片/视频（固定限制，不跟随「设置」）；放满 1 个后，「图片」「视频」会变灰。</span>
          </p>
          <p v-if="officialLock && mediaCount > 1" class="tpl-lock-note tpl-lock-bad">
            <Icon name="alert" :size="14" />
            <span>这个模板里有 <strong>{{ mediaCount }}</strong> 个图片/视频，超过官方机器人的 1 个上限：请删到只剩 1 个，否则不能保存，也不能用于官方机器人目标。</span>
          </p>
          <p v-else-if="!officialLock && mediaFull" class="hint">
            图片和视频已经有 {{ mediaCount }} 个，达到每条消息上限 {{ maxMediaNow }} 个（在「设置」里可以改）。
          </p>
        </div>

        <!-- 积木列表 -->
        <div v-if="!draft.blocks.length" class="tpl-empty-blocks">
          <p class="empty">这个模板里还没有积木。点上面的「添加积木」开始拼；也可以从左边「模板库」复制一个现成的。</p>
        </div>
        <ol v-else class="blk-list">
          <li v-for="(b, i) in draft.blocks" :key="b.id || i" class="blk-li">
            <TemplateBlock
              :block="b"
              :index="i"
              :total="draft.blocks.length"
              :readonly="isBuiltin"
              :placeholders="placeholders"
              :issues-by="issuesBy"
              :max-buttons="maxButtons"
              :flash="flashId"
              :up-blocked="moveBlocked(i, -1)"
              :down-blocked="moveBlocked(i, 1)"
              @move="moveBlock(i, $event)"
              @remove="removeBlock(i)"
              @duplicate="duplicateBlock(i)"
            />
          </li>
        </ol>
        <p v-if="draft.blocks.length" class="hint">
          积木从上到下纵向排版，一行多块请用「信息行」或「按钮行」；按钮行会以「按钮文字：链接」的形式跟在最后面。最多 {{ maxLength }} 字一条，超出的按换行拆成多条，不会丢内容。
        </p>

        <details class="tpl-ph-ref">
          <summary class="hint">占位符速查：写进文字里，发送时会换成消息里的真实内容</summary>
          <ul class="tpl-ph-list">
            <li v-for="p in placeholders" :key="p.name">
              <code>{{ '${' + p.name + '}' }}</code> {{ p.label }}
            </li>
          </ul>
          <p class="hint">占位符取到空值（例如私聊没有标题、普通消息没有链接）时，这一行不显示；名字写错会标红。</p>
        </details>
      </section>

      <!-- 右：QQ 气泡预览 + 校验结果 -->
      <aside class="tpl-side">
        <section class="card tpl-preview-card" aria-label="QQ 预览与校验">
          <div class="card-head">
            <div>
              <h2>发到 QQ 的样子</h2>
              <p class="card-sub">用示例消息实时排版，和实际发送用同一套代码。</p>
            </div>
          </div>

          <div class="tpl-plat">
            <div class="tpl-plat-row">
              <span class="hint">按哪种 QQ 校验</span>
              <div class="seg" role="group" aria-label="按哪种 QQ 校验">
                <button
                  type="button"
                  :class="{ on: platformMode !== 'qq_official' }"
                  :disabled="officialUsed"
                  :title="officialUsed ? '这个模板正被 QQ 官方机器人的目标使用，固定按官方机器人校验' : ''"
                  @click="setPlatform('')"
                >NapCat（QQ）</button>
                <button
                  type="button"
                  :class="{ on: platformMode === 'qq_official' }"
                  @click="setPlatform('qq_official')"
                >QQ 官方机器人</button>
              </div>
            </div>
            <p v-if="officialLock" class="tpl-lock-note">
              <Icon name="shield" :size="14" />
              <span>QQ 官方机器人每条消息最多带 <strong>1</strong> 个图片/视频（固定限制，不跟随「设置」）。</span>
            </p>
            <p v-else class="hint">{{ mediaLimitText }}</p>
            <p v-if="officialUsed" class="hint">这个模板正被 QQ 官方机器人的目标使用，所以固定按官方机器人校验。</p>
          </div>

          <div class="tpl-plat-row">
            <span class="hint">示例消息</span>
            <div class="seg" role="group" aria-label="示例消息">
              <button type="button" :class="{ on: sampleKey === 'private' }" @click="sampleKey = 'private'">
                私聊 · 视频分享
              </button>
              <button type="button" :class="{ on: sampleKey === 'group' }" @click="sampleKey = 'group'">
                群聊 · 文字消息
              </button>
            </div>
          </div>

          <p v-if="preview.fallback" class="callout warn small">
            这个模板还有标红的问题，下面显示的是回退后的内置默认模板效果（实际发送时也会回退到它）。
          </p>

          <!-- QQ 聊天气泡 -->
          <div class="qq-chat" :class="{ 'qq-official': platformMode === 'qq_official' }">
            <div class="qq-chat-bar">
              <span class="qq-chat-title">
                {{ platformMode === 'qq_official' ? 'QQ 官方机器人' : 'QQ 群聊' }} ·
                {{ sampleKey === 'group' ? '群聊示例' : '私聊示例' }}
              </span>
              <span class="qq-chat-tag">预览</span>
            </div>
            <div class="qq-chat-body">
              <p v-if="!preview.ok" class="qq-empty">预览没有成功，请稍后再试。</p>
              <p v-else-if="preview.loading && !preview.lines.length && !preview.media.length" class="qq-empty">正在排版…</p>
              <p v-else-if="preview.empty" class="qq-empty">这个模板现在排不出内容，发送时会被跳过。</p>
              <div v-else class="qq-msg">
                <span class="qq-avatar" aria-hidden="true">搬</span>
                <div class="qq-col">
                  <div class="qq-name">抖音消息搬运 <span class="qq-time">刚刚</span></div>
                  <div class="qq-bubble">
                    <template v-for="(line, i) in preview.lines" :key="i">
                      <div v-if="line" class="qq-line">{{ line }}</div>
                      <div v-else class="qq-gap"></div>
                    </template>
                    <div v-if="preview.media.length" class="qq-media-list">
                      <div v-for="(m, i) in preview.media" :key="i" class="qq-media" :class="'qq-media-' + m.type">
                        <span class="qq-media-kind">{{ m.type === 'video' ? '视频' : m.type === 'voice' ? '语音' : '图片' }}</span>
                        <span class="qq-media-url">{{ mediaName(m.url) }}</span>
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
            <p class="qq-chat-foot">预览里的图片 / 视频只显示名字，实际发送时会带上媒体。</p>
          </div>

          <!-- 校验结果 -->
          <div class="tpl-check">
            <div class="tpl-check-head">
              <strong>校验结果</strong>
              <span v-if="preview.loading" class="hint">正在更新…</span>
              <span v-else-if="preview.ok && !preview.errors.length && !preview.warnings.length" class="badge b-ok">
                <Icon name="check" :size="12" /> 没有问题
              </span>
              <span v-else-if="preview.ok" class="tpl-check-count">
                <span v-if="preview.errors.length" class="badge b-bad">{{ preview.errors.length }} 个错误</span>
                <span v-if="preview.warnings.length" class="badge b-warn">{{ preview.warnings.length }} 个提示</span>
              </span>
            </div>
            <p v-if="!preview.ok" class="field-err">{{ preview.errors[0] }}</p>
            <ul v-else-if="preview.issues.length" class="tpl-issues">
              <li v-for="(is, i) in preview.issues" :key="i">
                <button
                  type="button"
                  class="tpl-issue"
                  :class="is.severity === 'error' ? 'is-err' : 'is-warn'"
                  :title="is.block_id ? '点一下跳到对应的积木' : ''"
                  @click="focusIssue(is)"
                >
                  <span class="badge" :class="is.severity === 'error' ? 'b-bad' : 'b-warn'">
                    {{ is.severity === 'error' ? '错误' : '提示' }}
                  </span>
                  <span class="tpl-issue-text">{{ is.message }}</span>
                  <span v-if="issueWhere(is)" class="tpl-issue-where">{{ issueWhere(is) }}</span>
                </button>
              </li>
            </ul>
            <p v-else-if="preview.ok && !preview.loading" class="hint">
              没有发现问题，可以保存。标红的错误会阻止保存；提示项不影响保存和发送。
            </p>
          </div>
        </section>
      </aside>
    </div>

    <!-- 切换模板前提醒保存 -->
    <div v-if="pendingSwitch" class="mask" @click.self="cancelSwitch">
      <div class="modal" role="dialog" aria-modal="true" aria-label="有未保存的修改">
        <div class="modal-head">
          <h2>有未保存的修改</h2>
        </div>
        <p class="hint">
          当前模板「{{ draft.name || (draft.id ? '未命名模板' : '新模板') }}」还有改动没保存。切换后这些改动会丢失。
        </p>
        <div class="modal-actions">
          <button class="btn" type="button" :disabled="!!busy" @click="cancelSwitch">留在当前</button>
          <button class="btn" type="button" :disabled="!!busy" @click="pendingDiscard">放弃修改并切换</button>
          <button
            v-if="!notLoggedIn && (String(draft.name || '').trim() || (draft.blocks || []).length)"
            class="btn primary"
            type="button"
            :disabled="!!busy"
            @click="pendingSaveAndGo"
          >{{ busy === 'save' ? '正在保存…' : '保存并切换' }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

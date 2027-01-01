// 界面共享数据：页面只调这里的函数和接口，不做业务判断。
import { reactive } from 'vue'
import { apiGet, apiPost, isPreview, previewMode } from './api.js'
import { platformLabel, targetText, umoToTarget } from './shared.js'

export const store = reactive({
  preview: isPreview(),
  previewKind: isPreview() ? previewMode() : '',
  ready: false,
  loadError: '',
  status: null,
  platforms: [],
  defaultAdapter: '',
  targets: [],
  templates: [],
  presets: [],
  placeholders: [],
  templateLimits: {},
  rules: [],
  settings: {},
  pending: { items: [], count: 0 },
  tick: 0, // 每次轮询 +1，页面用它触发「最近动态」刷新
  busy: {},
})

// 界面状态：当前页、抽屉、登录弹窗、记录页的二级标签
export const ui = reactive({
  page: 'home',
  drawer: false,
  login: false,
  recordsTab: 'activity',
  settingsAdvanced: false,
})

// 轻提示
export const toast = reactive({ on: false, text: '', tone: 'ok' })
let toastTimer = null

export function notify(text, tone = 'ok') {
  toast.text = String(text || '')
  toast.tone = tone
  toast.on = !!toast.text
  clearTimeout(toastTimer)
  if (toast.on) toastTimer = setTimeout(() => { toast.on = false }, 3400)
}

export function setBusy(key, value) {
  store.busy[key] = !!value
}

export function goPage(page, opts) {
  ui.page = page
  if (opts && opts.recordsTab) ui.recordsTab = opts.recordsTab
  if (opts && opts.advanced) ui.settingsAdvanced = true
  try {
    window.scrollTo({ top: 0 })
  } catch (e) {
    // 某些沙箱里不能滚动，忽略
  }
}

export function openLogin() {
  ui.login = true
}

export function openDrawer() {
  ui.drawer = true
}

// ---------------------------------------------------------------------------
// 读取
// ---------------------------------------------------------------------------
export async function loadStatus() {
  const res = await apiGet('status')
  if (res.ok) store.status = res
  else store.loadError = res.detail || '读取状态失败，请稍后再试'
  return res
}

export async function loadPlatforms() {
  const res = await apiGet('platforms')
  if (res.ok) store.platforms = res.platforms || []
  return res
}

export async function loadTargets() {
  const res = await apiGet('targets')
  if (res.ok) {
    store.targets = res.targets || []
    if (Array.isArray(res.platforms) && res.platforms.length) store.platforms = res.platforms
    if (res.default_adapter) store.defaultAdapter = res.default_adapter
  }
  return res
}

export async function loadTemplates() {
  const res = await apiGet('templates')
  if (res.ok) {
    store.templates = res.templates || []
    store.presets = res.presets || []
    store.placeholders = res.placeholders || []
    store.templateLimits = res.limits || {}
  }
  return res
}

export async function loadRules() {
  const res = await apiGet('rules')
  if (res.ok) store.rules = res.rules || []
  return res
}

export async function loadSettings() {
  const res = await apiGet('settings')
  if (res.ok) store.settings = res.settings || {}
  return res
}

export async function loadPending() {
  const res = await apiGet('pending')
  if (res.ok) store.pending = { items: res.items || [], count: Number(res.count || 0) }
  return res
}

export async function refreshCore() {
  const results = await Promise.all([
    loadStatus(),
    loadPlatforms(),
    loadTargets(),
    loadTemplates(),
    loadRules(),
    loadSettings(),
    loadPending(),
  ])
  const failed = results.find((r) => !r || !r.ok)
  store.loadError = failed ? failed.detail || '读取数据失败，请稍后再试' : ''
  store.ready = true
}

export async function refreshLive() {
  await Promise.all([loadStatus(), loadPending()])
  store.tick += 1
}

// ---------------------------------------------------------------------------
// 待处理动作
// ---------------------------------------------------------------------------
export function recoverNow() {
  return apiPost('recovery/run', {})
}
export function retryPending(id) {
  return apiPost('pending/retry', { id })
}
export function ignorePending(id) {
  return apiPost('pending/ignore', { id })
}
export function retryAllPending() {
  return apiPost('pending/retry_all', {})
}

// ---------------------------------------------------------------------------
// 显示用的派生函数
// ---------------------------------------------------------------------------
export function targetLabelByUmo(umo) {
  const t = typeof umo === 'string' ? umoToTarget(umo) : umo
  if (!t) return String(umo || '')
  const res = store.targets.find(
    (x) => x.adapter === t.adapter_id && x.kind === t.kind && String(x.value) === String(t.target_id),
  )
  if (res) return res.label || res.display_name || targetText(store.platforms, t)
  return targetText(store.platforms, t)
}

export function targetLabelById(targetId) {
  const res = store.targets.find((x) => x.id === targetId)
  return res ? res.label || res.display_name || res.id : ''
}

export function templateName(templateId) {
  if (!templateId) return ''
  const tpl = store.templates.find((x) => x.id === templateId)
  return tpl ? tpl.name : ''
}

export function platformNameOf(adapterId) {
  return platformLabel(store.platforms, adapterId)
}

export function hasOfficialPlatform() {
  return store.platforms.some((p) => String(p.type || p.id || '').toLowerCase().startsWith('qq_official'))
}

// 在待处理事项里找一条「发送失败」记录，用于在活动记录里显示「下次重试 / 立即重试 / 忽略」
export function pendingForFailed(detail) {
  if (!detail) return null
  const mid = String(detail.message_id || '')
  const target = String(detail.target || '')
  if (!mid && !target) return null
  return (
    store.pending.items.find(
      (it) => it.type === 'send_failed' && String(it.message_id || '') === mid && String(it.target || '') === target,
    ) || null
  )
}

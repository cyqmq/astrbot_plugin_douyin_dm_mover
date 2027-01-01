<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { apiGet, apiPost, isPreview, previewMode, togglePreviewTheme } from './api.js'

// ---------------------------------------------------------------------------
// 常量
// ---------------------------------------------------------------------------
const TYPES = [
  { key: 'text', label: '文本' },
  { key: 'image', label: '图片' },
  { key: 'video_card', label: '视频卡片' },
  { key: 'emoji', label: '表情' },
  { key: 'voice', label: '语音' },
  { key: 'other', label: '其他' },
]
const TYPE_LABEL = Object.fromEntries(TYPES.map((t) => [t.key, t.label]))

const ACTIVITY_FILTERS = [
  { kind: '', label: '全部' },
  { kind: 'received', label: '收到' },
  { kind: 'forwarded', label: '已转发' },
  { kind: 'failed', label: '失败' },
  { kind: 'recovered', label: '补回' },
  { kind: 'state', label: '状态变化' },
]

const SETTING_FIELDS = [
  { key: 'rate_limit_per_target_per_min', label: '每个 QQ 群 / 私聊每分钟最多发几条', hint: '填 0 表示不限制', type: 'number' },
  { key: 'rate_limit_global_per_min', label: '所有目标合计每分钟最多发几条', hint: '填 0 表示不限制', type: 'number' },
  { key: 'dedupe_window_seconds', label: '多久之内重复收到的消息只发一次（秒）', hint: '默认一天；填 0 关闭去重', type: 'number' },
  { key: 'retry_max_attempts', label: '发送失败最多试几次', hint: '默认 3 次；用完仍失败会在「最近动态」里显示', type: 'number' },
  { key: 'retry_backoff_seconds', label: '每次重试前等多久（秒）', hint: '用逗号隔开，例如 5, 30, 120', type: 'list' },
  { key: 'recovery_enabled', label: '断线重连后自动补拉漏掉的消息', hint: '只记录、不转发', type: 'switch' },
  { key: 'recovery_conversations', label: '补拉时检查多少个会话', hint: '默认 50', type: 'number' },
  { key: 'recovery_messages', label: '每个会话最多补拉多少条', hint: '默认 50', type: 'number' },
  { key: 'max_message_length', label: '单条消息最长字数', hint: '默认 1000；太长的会自动截断', type: 'number' },
  { key: 'max_media_per_batch', label: '每条 QQ 消息最多带几个图片 / 视频', hint: 'QQ 官方机器人固定为 1 个', type: 'number' },
  { key: 'log_level', label: '运行日志详细程度', hint: '平时用「正常」即可', type: 'select', options: [['DEBUG', '详细（排查问题用）'], ['INFO', '正常'], ['WARNING', '只看警告'], ['ERROR', '只看错误']] },
]

const ALERT_CUSTOM = '__custom__'

const LEVEL_TEXT = { DEBUG: '详细', INFO: '正常', WARNING: '警告', ERROR: '错误', CRITICAL: '严重' }

// ---------------------------------------------------------------------------
// 状态
// ---------------------------------------------------------------------------
const status = ref(null)
const rules = ref([])
const settings = ref({})
const platforms = ref([])
const events = ref([])
const logs = ref([])
const friends = ref([])
const groups = ref([])

const preview = isPreview()
const previewKind = preview ? previewMode() : ''
const busy = reactive({ refresh: false, reconnect: false, logout: false, code: false, test: false, recover: false, rule: false, settings: false })
const toast = reactive({ on: false, text: '', tone: 'ok' })
let toastTimer = null

const codeInput = ref('')
const testForm = reactive({ adapter_id: '', kind: 'group', target_id: '' })
const testResult = ref(null)
const recoverResult = ref(null)
const actFilter = reactive({ kind: '', q: '' })
const logFilter = reactive({ level: 'ALL', q: '' })
const settingsForm = reactive({})
const settingsIssues = ref([])
const settingsOpen = ref(false)
const alertChoice = ref('')
const alertCustom = ref('')

const login = reactive({ open: false, qr: null, detail: '', failed: false, timer: null })
const editor = reactive({ open: false, index: -1, form: blankRule(), issues: [], listHint: '', saving: false })

function blankRule() {
  return {
    id: '',
    name: '',
    enabled: true,
    fallback: false,
    match: { sources: [], types: [] },
    targets: [{ adapter_id: '', kind: 'group', target_id: '' }],
  }
}

// ---------------------------------------------------------------------------
// 小工具
// ---------------------------------------------------------------------------
function notify(text, tone = 'ok') {
  toast.text = text || ''
  toast.tone = tone
  toast.on = true
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toast.on = false }, 3200)
}

function fmtTime(ts) {
  const n = Number(ts)
  if (!n) return ''
  const d = new Date(n * 1000)
  const p = (x) => String(x).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

function levelText(level) {
  return LEVEL_TEXT[String(level || '').toUpperCase()] || level || ''
}

// 平台 id → 给人看的名字（aiocqhttp 统一叫「NapCat（QQ）」）
const PLATFORM_TEXT = {
  aiocqhttp: 'NapCat（QQ）',
  qq_official: 'QQ 官方机器人',
  telegram: 'Telegram',
  wecom: '企业微信',
}

function platformLabel(adapterId) {
  const p = platforms.value.find((x) => x.id === adapterId)
  return PLATFORM_TEXT[adapterId] || (p && p.name) || adapterId || 'QQ'
}

// QQ 官方机器人只能发到群聊（不能私聊）
function isOfficial(adapterId) {
  const p = platforms.value.find((x) => x.id === adapterId)
  const kind = String((p && p.type) || adapterId || '').toLowerCase()
  return kind.startsWith('qq_official')
}

function umoToTarget(umo) {
  const parts = String(umo || '').split(':')
  if (parts.length !== 3 || !parts[0] || !parts[2]) return null
  const mtype = parts[1].toLowerCase()
  const kind = mtype.startsWith('group') ? 'group' : mtype.startsWith('friend') ? 'private' : ''
  if (!kind) return null
  return { adapter_id: parts[0], kind, target_id: parts[2] }
}

// 告警通知会话的下拉选项：不通知 + 规则里用到的 QQ 目标 + 手动填写
const alertOptions = computed(() => {
  const out = [{ value: '', label: '不通知' }]
  const seen = new Set([''])
  for (const r of rules.value) {
    for (const t of r.targets || []) {
      const value = `${t.adapter_id}:${t.kind === 'group' ? 'GroupMessage' : 'FriendMessage'}:${t.target_id}`
      if (seen.has(value)) continue
      seen.add(value)
      out.push({ value, label: targetText(t) })
    }
  }
  const current = String(settings.value.alert_target || '')
  if (current && !seen.has(current)) {
    const t = umoToTarget(current)
    out.push({ value: current, label: t ? targetText(t) : '当前设置的会话' })
  }
  out.push({ value: ALERT_CUSTOM, label: '其他会话（手动填写）' })
  return out
})

// 「aiocqhttp:GroupMessage:123」→「NapCat（QQ）群 123」
function targetText(t) {
  const label = platformLabel(t.adapter_id)
  const kindText = t.kind === 'group' ? '群' : '私聊'
  const sep = label.endsWith('）') ? '' : ' '
  return `${label}${sep}${kindText} ${t.target_id}`
}

function friendName(id) {
  const f = friends.value.find((x) => x.uid === id)
  return (f && (f.remark_name || f.nickname)) || '某位好友'
}

function groupName(id) {
  const g = groups.value.find((x) => x.group_id === id)
  return (g && g.name) || '某个抖音群'
}

// ---------------------------------------------------------------------------
// 状态 / 头部
// ---------------------------------------------------------------------------
const acct = computed(() => (status.value && status.value.account) || {})
const recv = computed(() => (status.value && status.value.receiver) || {})
const queue = computed(() => (status.value && status.value.queue) || { pending: 0, failed: 0 })
const counters = computed(() => (status.value && status.value.counters) || { received: 0, forwarded: 0, failed: 0, recovered: 0 })

const accountLine = computed(() => {
  const name = String(acct.value.nickname || '').trim()
  const stateText = acct.value.state_text || ''
  if (name) return `${name}（${stateText}）`
  return stateText || '未登录'
})

const hero = computed(() => {
  const s = acct.value.state || 'stopped'
  const map = {
    online: { tone: 'ok', title: '一切正常，正在搬运' },
    logging_in: { tone: 'info', title: '正在登录抖音…' },
    reconnecting: { tone: 'warn', title: '正在重新连接抖音…' },
    needs_login: { tone: 'bad', title: '需要重新登录抖音' },
    stopped: { tone: 'warn', title: '还没有开始' },
  }
  let h = map[s] || map.stopped
  if (s === 'online' && !rules.value.length) {
    h = { tone: 'info', title: '已登录，还没有搬运规则' }
  }
  if (s === 'online' && queue.value.failed > 0) {
    h = { tone: 'warn', title: `有 ${queue.value.failed} 条消息没发出去` }
  }
  if (s === 'online' && recv.value.state === 'reconnecting') {
    h = { tone: 'warn', title: '正在重新连接抖音…' }
  }
  return h
})

// ---------------------------------------------------------------------------
// 读取
// ---------------------------------------------------------------------------
async function loadStatus() {
  const res = await apiGet('status')
  if (res.ok) status.value = res
}

async function loadPlatforms() {
  const res = await apiGet('platforms')
  if (res.ok) {
    platforms.value = res.platforms || []
    if (!testForm.adapter_id && platforms.value.length) testForm.adapter_id = platforms.value[0].id
    if (isOfficial(testForm.adapter_id)) testForm.kind = 'group'
    for (const t of editor.form.targets) {
      if (!t.adapter_id && platforms.value.length) t.adapter_id = platforms.value[0].id
      if (isOfficial(t.adapter_id)) t.kind = 'group'
    }
  }
}

function onTestPlatformChange() {
  if (isOfficial(testForm.adapter_id)) testForm.kind = 'group'
}

function onTargetPlatformChange(t) {
  if (isOfficial(t.adapter_id)) t.kind = 'group'
}

async function loadRules() {
  const res = await apiGet('rules')
  if (res.ok) rules.value = res.rules || []
}

function syncAlertForm(value) {
  const v = String(value || '')
  const known = alertOptions.value.some((o) => o.value === v && o.value !== ALERT_CUSTOM)
  if (v && !known) {
    alertChoice.value = ALERT_CUSTOM
    alertCustom.value = v
  } else {
    alertChoice.value = v
    alertCustom.value = ''
  }
}

async function loadSettings() {
  const res = await apiGet('settings')
  if (res.ok) {
    settings.value = res.settings || {}
    Object.assign(settingsForm, settingsToForm(settings.value))
    syncAlertForm(settings.value.alert_target)
  }
}

async function loadEvents() {
  const params = { limit: 50 }
  if (actFilter.kind) params.kind = actFilter.kind
  if (actFilter.q) params.q = actFilter.q
  const res = await apiGet('activity', params)
  if (res.ok) events.value = res.events || []
}

async function loadLogs() {
  const params = { limit: 200 }
  if (logFilter.level && logFilter.level !== 'ALL') params.level = logFilter.level
  if (logFilter.q) params.q = logFilter.q
  const res = await apiGet('logs', params)
  if (res.ok) logs.value = res.lines || []
}

function onLogsToggle(ev) {
  if (ev.target && ev.target.open) loadLogs()
}

// 把当前日志整段复制出来，出问题时可以直接发给作者
async function copyLogs() {
  const text = logs.value.map((l) => `${fmtTime(l.ts)} [${levelText(l.level)}] ${l.msg}`).join('\n')
  if (!text) {
    notify('暂时没有日志可以复制', 'bad')
    return
  }
  try {
    await navigator.clipboard.writeText(text)
    notify('日志已复制，可以直接发给作者')
    return
  } catch (e) {
    // 沙箱里的页面可能不让用剪贴板，换一种老办法再试一次
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    notify(ok ? '日志已复制，可以直接发给作者' : '复制没有成功，请手动选中日志文字复制', ok ? 'ok' : 'bad')
  } catch (e) {
    notify('复制没有成功，请手动选中日志文字复制', 'bad')
  }
}

// 好友 / 群聊名单：只用来把规则里的编号显示成昵称，读不到不影响搬运
let pickersLoaded = false
const pickerHint = ref('')

async function loadPickers() {
  const [f, g] = await Promise.all([apiGet('friends'), apiGet('groups')])
  friends.value = (f.ok && f.friends) || []
  groups.value = (g.ok && g.groups) || []
  const suffix = '可以先选「所有私信和群消息」。'
  if (!f.ok && !g.ok) {
    const fLogin = String(f.detail || '').includes('还没有登录')
    const gLogin = String(g.detail || '').includes('还没有登录')
    if (fLogin && gLogin) pickerHint.value = `还没有登录抖音，登录后才能读取好友和群聊。${suffix}`
    else pickerHint.value = `${f.detail || '好友列表读取失败'}；${g.detail || '群聊列表读取失败'}。${suffix}`
  } else {
    const hints = []
    if (f.detail) hints.push(f.detail)
    if (!f.ok && !f.detail) hints.push('好友列表读取失败')
    if (g.detail) hints.push(g.detail)
    if (!g.ok && !g.detail) hints.push('群聊列表读取失败')
    pickerHint.value = hints.length ? `${hints.join('；')}。${suffix}` : ''
  }
  pickersLoaded = true
}

async function refreshAll() {
  busy.refresh = true
  await Promise.all([loadStatus(), loadPlatforms(), loadRules(), loadSettings(), loadEvents()])
  busy.refresh = false
  if (!pickersLoaded) loadPickers()
}

function setActFilter(kind) {
  actFilter.kind = kind
  loadEvents()
}

// ---------------------------------------------------------------------------
// 账号
// ---------------------------------------------------------------------------
async function reconnect() {
  busy.reconnect = true
  const res = await apiPost('account/reconnect', {})
  busy.reconnect = false
  notify(res.detail || (res.ok ? '已重新连接' : '重连没有成功'), res.ok ? 'ok' : 'bad')
  loadStatus()
}

async function logout() {
  if (!window.confirm('确定退出抖音登录吗？退出后需要重新扫码才能继续搬运。')) return
  busy.logout = true
  const res = await apiPost('account/logout', {})
  busy.logout = false
  notify(res.detail || '已退出登录', res.ok ? 'ok' : 'bad')
  loadStatus()
}

async function submitCode() {
  const code = String(codeInput.value || '').trim()
  if (!code) { notify('请输入手机收到的验证码', 'bad'); return }
  busy.code = true
  const res = await apiPost('account/login', { code })
  busy.code = false
  notify(res.detail || (res.ok ? '验证码已提交' : '验证码没有提交成功'), res.ok ? 'ok' : 'bad')
  if (res.ok) codeInput.value = ''
  loadStatus()
}

function openLogin() {
  login.open = true
  login.detail = ''
  login.failed = false
  login.qr = null
  codeInput.value = ''
  fetchQr()
  clearInterval(login.timer)
  login.timer = setInterval(pollLogin, 2000)
}

function closeLogin() {
  login.open = false
  clearInterval(login.timer)
  login.timer = null
}

async function fetchQr() {
  login.failed = false
  login.detail = '正在生成二维码…'
  const res = await apiPost('account/qrcode', {})
  login.qr = res.qr || null
  login.failed = !res.ok
  login.detail = (res.qr && res.qr.detail) || res.detail || (res.ok ? '请用抖音 App 扫码登录' : '二维码没有生成成功，请重试')
}

async function pollLogin() {
  await loadStatus()
  if (acct.value.state === 'online') {
    notify('登录成功，已开始搬运')
    closeLogin()
    return
  }
  if (login.qr && login.qr.state === 'expired') {
    login.failed = true
    login.detail = '二维码已过期，请点「刷新二维码」'
  } else if (login.qr && login.qr.state === 'scanned') {
    login.detail = '已扫码，请在手机上确认登录'
  } else if (acct.value.mfa_waiting) {
    login.detail = `请输入手机收到的验证码（${acct.value.mfa_mobile || '请查看手机'}）`
  }
}

// ---------------------------------------------------------------------------
// 测试发送 / 补拉
// ---------------------------------------------------------------------------
async function sendTest() {
  const targetId = String(testForm.target_id || '').trim()
  if (!testForm.adapter_id) { testResult.value = { ok: false, detail: '请先选择平台（如果列表为空，说明还没有可用的 QQ 平台）' }; return }
  if (!targetId) { testResult.value = { ok: false, detail: testForm.kind === 'group' ? '请填写 QQ 群号' : '请填写对方 QQ 号' }; return }
  const mtype = testForm.kind === 'group' ? 'GroupMessage' : 'FriendMessage'
  busy.test = true
  const res = await apiPost('test/send', { target: `${testForm.adapter_id}:${mtype}:${targetId}` })
  busy.test = false
  testResult.value = { ok: !!res.ok, detail: res.detail || (res.ok ? '测试消息已发出' : '发送失败') }
}

async function recoverNow() {
  busy.recover = true
  const res = await apiPost('recovery/run', {})
  busy.recover = false
  recoverResult.value = { ok: !!res.ok, detail: res.detail || (res.ok ? '补拉完成（只记录，不转发）' : '补拉没有完成，请稍后再试') }
  loadEvents()
}

// ---------------------------------------------------------------------------
// 规则
// ---------------------------------------------------------------------------
function ruleFrom(r) {
  const sources = (r.match && r.match.sources) || []
  let from = '所有私信和群消息'
  if (sources.length) {
    from = sources
      .map((s) => (s.kind === 'group' ? `抖音群「${groupName(s.id)}」` : `好友「${friendName(s.id)}」`))
      .join('、')
  }
  const types = (r.match && r.match.types) || []
  const typeText = types.length ? types.map((t) => TYPE_LABEL[t] || t).join('、') : '所有内容'
  return `来自${from}的${typeText}`
}

function ruleTo(r) {
  const targets = r.targets || []
  return targets.length ? targets.map(targetText).join('、') : '还没有目标'
}

async function persistRules(next, onFail) {
  busy.rule = true
  const res = await apiPost('rules', { rules: next })
  busy.rule = false
  if (res.ok) {
    await loadRules()
    return true
  }
  const issues = res.issues && res.issues.length ? res.issues : [res.detail || '规则没有保存成功']
  if (onFail) onFail(issues)
  else notify(issues[0], 'bad')
  return false
}

async function moveRule(i, d) {
  const j = i + d
  if (j < 0 || j >= rules.value.length) return
  const next = rules.value.slice()
  const tmp = next[i]
  next[i] = next[j]
  next[j] = tmp
  await persistRules(next)
}

async function toggleRule(r) {
  const next = rules.value.map((x) => (x.id === r.id ? { ...x, enabled: !x.enabled } : x))
  await persistRules(next)
}

async function deleteRule(i) {
  const r = rules.value[i]
  if (!window.confirm(`确定删除规则「${r.name || '未命名规则'}」吗？`)) return
  const next = rules.value.slice()
  next.splice(i, 1)
  await persistRules(next)
}

function cloneRule(r) {
  return JSON.parse(JSON.stringify(r))
}

async function ensurePickers() {
  if (!platforms.value.length) await loadPlatforms()
  if (!pickersLoaded) await loadPickers()
  editor.listHint = pickerHint.value
}

function openEditor(index = -1) {
  editor.index = index
  editor.issues = []
  editor.form = index >= 0 ? cloneRule(rules.value[index]) : blankRule()
  if (!editor.form.targets || !editor.form.targets.length) editor.form.targets = [{ adapter_id: '', kind: 'group', target_id: '' }]
  if (!editor.form.match) editor.form.match = { sources: [], types: [] }
  if (!editor.form.match.sources) editor.form.match.sources = []
  if (!editor.form.match.types) editor.form.match.types = []
  for (const t of editor.form.targets) {
    if (!t.adapter_id && platforms.value.length) t.adapter_id = platforms.value[0].id
    if (isOfficial(t.adapter_id)) t.kind = 'group'
  }
  editor.open = true
  ensurePickers()
}

function closeEditor() {
  editor.open = false
}

function hasSource(kind, id) {
  return editor.form.match.sources.some((s) => s.kind === kind && s.id === id)
}

function toggleSource(kind, id) {
  const list = editor.form.match.sources
  const i = list.findIndex((s) => s.kind === kind && s.id === id)
  if (i >= 0) list.splice(i, 1)
  else list.push({ kind, id })
}

function clearSources() {
  editor.form.match.sources = []
}

function toggleType(key) {
  const list = editor.form.match.types
  const i = list.indexOf(key)
  if (i >= 0) list.splice(i, 1)
  else list.push(key)
}

function addTarget() {
  editor.form.targets.push({ adapter_id: platforms.value.length ? platforms.value[0].id : '', kind: 'group', target_id: '' })
}

async function saveRule() {
  const form = editor.form
  const issues = []
  if (!String(form.name || '').trim()) issues.push('请填写规则名称')
  const targets = []
  form.targets.forEach((t, i) => {
    const id = String(t.target_id || '').trim()
    if (!t.adapter_id) issues.push(`第 ${i + 1} 个目标：请选择平台`)
    else if (!id) issues.push(`第 ${i + 1} 个目标：请填写${t.kind === 'group' ? '群号' : ' QQ 号'}`)
    else targets.push({ adapter_id: t.adapter_id, kind: t.kind, target_id: id })
  })
  if (!targets.length && !issues.length) issues.push('请至少填一个要发到的 QQ 群或私聊')
  if (issues.length) { editor.issues = issues; return }
  const rule = {
    id: editor.index >= 0 ? rules.value[editor.index].id : `r_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`,
    name: String(form.name).trim(),
    enabled: !!form.enabled,
    fallback: !!form.fallback,
    match: {
      sources: form.match.sources.map((s) => ({ kind: s.kind, id: s.id })),
      types: form.match.types.slice(),
    },
    targets,
  }
  const next = rules.value.slice()
  if (editor.index >= 0) next.splice(editor.index, 1, rule)
  else next.push(rule)
  const ok = await persistRules(next, (list) => { editor.issues = list })
  if (ok) {
    editor.open = false
    notify(editor.index >= 0 ? '规则已更新，立即生效' : '规则已添加，立即生效')
  }
}

// ---------------------------------------------------------------------------
// 设置
// ---------------------------------------------------------------------------
function settingsToForm(s) {
  const out = {}
  for (const f of SETTING_FIELDS) {
    const v = s[f.key]
    if (f.type === 'list') out[f.key] = Array.isArray(v) ? v.join(', ') : ''
    else if (f.type === 'switch') out[f.key] = !!v
    else out[f.key] = v === undefined || v === null ? '' : v
  }
  return out
}

async function saveSettings() {
  const patch = {}
  const issues = []
  if (alertChoice.value === ALERT_CUSTOM) {
    const custom = String(alertCustom.value || '').trim()
    if (!custom) issues.push('告警通知会话：请填写会话，或选择「不通知」')
    else patch.alert_target = custom
  } else {
    patch.alert_target = alertChoice.value
  }
  for (const f of SETTING_FIELDS) {
    const raw = settingsForm[f.key]
    if (f.type === 'switch') { patch[f.key] = !!raw; continue }
    if (f.type === 'select') { patch[f.key] = String(raw); continue }
    if (f.type === 'list') {
      const parts = String(raw ?? '').split(/[,，\s]+/).filter(Boolean)
      const nums = parts.map((x) => Number(x))
      if (!parts.length || nums.some((n) => !Number.isFinite(n) || n < 0)) {
        issues.push(`${f.label}：请填用逗号隔开的秒数，例如 5, 30, 120`)
        continue
      }
      patch[f.key] = nums.map((n) => Math.round(n))
      continue
    }
    const text = String(raw ?? '').trim()
    const n = Number(text)
    if (text === '' || !Number.isFinite(n) || n < 0) {
      issues.push(`${f.label}：请填一个不小于 0 的数字`)
      continue
    }
    patch[f.key] = Math.round(n)
  }
  if (issues.length) { settingsIssues.value = issues; return }
  busy.settings = true
  const res = await apiPost('settings', { settings: patch })
  busy.settings = false
  if (res.ok) {
    settingsIssues.value = []
    notify(res.detail || '设置已保存并立即生效')
    await loadSettings()
  } else {
    settingsIssues.value = res.issues && res.issues.length ? res.issues : [res.detail || '设置没有保存成功']
  }
}

function previewTheme() {
  togglePreviewTheme()
}

// ---------------------------------------------------------------------------
// 生命周期
// ---------------------------------------------------------------------------
let pollTimer = null

onMounted(async () => {
  await refreshAll()
  // 本地预览专用：地址后加 #editor / #login / #settings / #dark 直接打开对应画面（在 AstrBot 里无效）
  if (preview) {
    const hash = String(window.location.hash || '').replace('#', '')
    if (hash === 'editor') openEditor(rules.value.length ? 0 : -1)
    else if (hash === 'login') openLogin()
    else if (hash === 'settings') settingsOpen.value = true
    else if (hash === 'dark') document.documentElement.setAttribute('data-theme', 'dark')
  }
  pollTimer = setInterval(async () => {
    await loadStatus()
    if (!actFilter.q) await loadEvents()
  }, 4000)
})

onBeforeUnmount(() => {
  clearInterval(pollTimer)
  clearInterval(login.timer)
  clearTimeout(toastTimer)
})
</script>

<template>
  <div class="page">
    <div v-if="toast.on" class="toast" :class="toast.tone">{{ toast.text }}</div>
    <div v-if="preview" class="preview-bar">本地预览 · {{ previewKind === 'empty' ? '空数据' : '假数据' }}</div>

    <!-- 现在怎么样 -->
    <header class="hero" :class="'tone-' + hero.tone">
      <div class="hero-main">
        <span class="dot"></span>
        <div>
          <h1>{{ hero.title }}</h1>
          <p v-if="acct.last_error" class="hero-reason">{{ acct.last_error }}</p>
        </div>
      </div>
      <div class="hero-meta">
        <span>抖音账号：{{ accountLine }}</span>
        <span>消息接收：{{ recv.state_text || '—' }}</span>
        <span :class="{ bad: queue.failed > 0 }">待发送 {{ queue.pending }} 条 · 发送失败 {{ queue.failed }} 条</span>
      </div>
      <div class="hero-actions">
        <button class="btn" :disabled="busy.refresh" @click="refreshAll">{{ busy.refresh ? '正在刷新…' : '刷新' }}</button>
        <button v-if="acct.state === 'needs_login' || acct.state === 'stopped' || !status" class="btn primary" @click="openLogin">扫码登录</button>
        <button v-else class="btn" :disabled="busy.reconnect" @click="reconnect">{{ busy.reconnect ? '正在连接…' : '重新连接' }}</button>
        <button v-if="acct.state === 'online' || acct.state === 'logging_in' || acct.state === 'reconnecting'" class="btn" :disabled="busy.logout" @click="logout">退出登录</button>
      </div>
      <form v-if="acct.mfa_waiting" class="mfa" @submit.prevent="submitCode">
        <label>手机收到的验证码（{{ acct.mfa_mobile || '请查看手机' }}）</label>
        <input v-model.trim="codeInput" inputmode="numeric" maxlength="8" placeholder="例如 123456" />
        <button class="btn primary" :disabled="busy.code">{{ busy.code ? '提交中…' : '提交验证码' }}</button>
      </form>
    </header>

    <section class="stats">
      <div class="stat"><b>{{ counters.received }}</b><span>收到</span></div>
      <div class="stat"><b>{{ counters.forwarded }}</b><span>已转发</span></div>
      <div class="stat" :class="{ bad: counters.failed > 0 }"><b>{{ counters.failed }}</b><span>失败</span></div>
      <div class="stat"><b>{{ counters.recovered }}</b><span>补回</span></div>
      <div class="stat"><b>{{ recv.duplicates || 0 }}</b><span>重复跳过</span></div>
    </section>

    <!-- 常用操作 -->
    <section class="actions">
      <div class="card">
        <h2>发一条测试消息</h2>
        <p class="hint">往 QQ 群或私聊发一条测试文字，确认能收到。</p>
        <div class="row test-form">
          <select v-model="testForm.adapter_id" @change="onTestPlatformChange">
            <option v-for="p in platforms" :key="p.id" :value="p.id">{{ platformLabel(p.id) }}</option>
          </select>
          <select v-model="testForm.kind">
            <option value="group">QQ 群</option>
            <option v-if="!isOfficial(testForm.adapter_id)" value="private">私聊</option>
          </select>
          <input v-model.trim="testForm.target_id" :placeholder="testForm.kind === 'group' ? '群号' : 'QQ 号'" />
          <button class="btn primary" :disabled="busy.test" @click="sendTest">{{ busy.test ? '发送中…' : '发送' }}</button>
        </div>
        <p v-if="testResult" class="result" :class="{ bad: !testResult.ok }">{{ testResult.detail }}</p>
      </div>
      <div class="card">
        <h2>登录抖音</h2>
        <p class="hint">{{ acct.state === 'online' ? '已登录；需要换号时再点。' : '用抖音 App 扫码登录，登录后自动开始搬运。' }}</p>
        <button class="btn primary" @click="openLogin">扫码登录</button>
      </div>
      <div class="card">
        <h2>补拉漏掉的消息</h2>
        <p class="hint">断线期间漏掉的消息只补记录、不转发。</p>
        <button class="btn" :disabled="busy.recover" @click="recoverNow">{{ busy.recover ? '正在补拉…' : '立即补拉一次' }}</button>
        <p v-if="recoverResult" class="result" :class="{ bad: !recoverResult.ok }">{{ recoverResult.detail }}</p>
      </div>
    </section>

    <!-- 规则 -->
    <section class="card">
      <div class="card-head">
        <h2>搬运规则</h2>
        <button class="btn primary" @click="openEditor()">新增规则</button>
      </div>
      <p class="hint">按从上到下的顺序，第一条对上的规则决定发到哪；都没对上就不转发。</p>
      <p v-if="!rules.length" class="empty">还没有规则。点「新增规则」，选一下把哪些私信搬到哪个 QQ 群。</p>
      <ul class="rules">
        <li v-for="(r, i) in rules" :key="r.id" class="rule" :class="{ off: !r.enabled }">
          <div class="rule-main">
            <div class="rule-title">
              <strong>{{ r.name || '未命名规则' }}</strong>
              <span v-if="r.fallback" class="tag">兜底</span>
              <span v-if="!r.enabled" class="tag muted">已停用</span>
            </div>
            <p class="rule-line">{{ ruleFrom(r) }} → {{ ruleTo(r) }}</p>
          </div>
          <div class="rule-ops">
            <button class="btn small" :disabled="i === 0" title="上移" @click="moveRule(i, -1)">↑</button>
            <button class="btn small" :disabled="i === rules.length - 1" title="下移" @click="moveRule(i, 1)">↓</button>
            <button class="btn small" @click="toggleRule(r)">{{ r.enabled ? '停用' : '启用' }}</button>
            <button class="btn small" @click="openEditor(i)">编辑</button>
            <button class="btn small danger" @click="deleteRule(i)">删除</button>
          </div>
        </li>
      </ul>
    </section>

    <!-- 最近动态 -->
    <section class="card">
      <div class="card-head">
        <h2>最近动态</h2>
        <button class="btn small" @click="loadEvents">刷新</button>
      </div>
      <div class="filters">
        <button
          v-for="f in ACTIVITY_FILTERS"
          :key="f.kind"
          class="chip"
          :class="{ on: actFilter.kind === f.kind }"
          @click="setActFilter(f.kind)"
        >{{ f.label }}</button>
        <input v-model.trim="actFilter.q" class="search" placeholder="搜索关键词，回车" @keyup.enter="loadEvents" />
      </div>
      <p v-if="!events.length" class="empty">暂时没有记录。</p>
      <ul class="events">
        <li v-for="(e, i) in events" :key="i" class="event" :class="['k-' + e.kind, { bad: !e.ok }]">
          <span class="ev-time">{{ fmtTime(e.ts) }}</span>
          <span class="ev-kind">{{ e.kind_text }}</span>
          <div class="ev-body">
            <p>{{ e.summary }}</p>
            <p v-if="e.detail && e.detail.error && !String(e.summary).includes(e.detail.error)" class="ev-error">
              原因：{{ e.detail.error }}
            </p>
          </div>
        </li>
      </ul>
    </section>

    <!-- 更多设置 -->
    <details class="card fold" :open="settingsOpen" @toggle="settingsOpen = $event.target.open">
      <summary>
        <h2>更多设置</h2>
        <span class="hint">限速、重试、补拉、告警</span>
      </summary>
      <form class="settings" @submit.prevent="saveSettings">
        <div v-for="f in SETTING_FIELDS" :key="f.key" class="field" :class="{ inline: f.type === 'switch' }">
          <label :for="'set-' + f.key">{{ f.label }}</label>
          <div class="field-ctl">
            <input v-if="f.type === 'switch'" :id="'set-' + f.key" v-model="settingsForm[f.key]" type="checkbox" />
            <select v-else-if="f.type === 'select'" :id="'set-' + f.key" v-model="settingsForm[f.key]">
              <option v-for="[val, text] in f.options" :key="val" :value="val">{{ text }}</option>
            </select>
            <input v-else-if="f.type === 'list'" :id="'set-' + f.key" v-model.trim="settingsForm[f.key]" placeholder="例如 5, 30, 120" />
            <input v-else :id="'set-' + f.key" v-model="settingsForm[f.key]" :type="f.type === 'number' ? 'number' : 'text'" :min="f.type === 'number' ? 0 : undefined" />
            <p class="hint">{{ f.hint }}</p>
          </div>
        </div>
        <div class="field">
          <label for="set-alert_target">告警通知会话</label>
          <div class="field-ctl">
            <select id="set-alert_target" v-model="alertChoice">
              <option v-for="o in alertOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
            </select>
            <input v-if="alertChoice === ALERT_CUSTOM" v-model.trim="alertCustom" placeholder="例如 aiocqhttp:GroupMessage:123456" />
            <p class="hint">抖音登录失效或消息发不出去时提醒你一次</p>
          </div>
        </div>
        <div v-if="settingsIssues.length" class="issues">
          <p v-for="(it, i) in settingsIssues" :key="i">{{ it }}</p>
        </div>
        <div class="form-actions">
          <button class="btn primary" type="submit" :disabled="busy.settings">{{ busy.settings ? '保存中…' : '保存设置' }}</button>
        </div>
      </form>
    </details>

    <!-- 运行日志 -->
    <details class="card fold" @toggle="onLogsToggle">
      <summary>
        <h2>运行日志</h2>
      </summary>
      <div class="filters">
        <select v-model="logFilter.level" @change="loadLogs">
          <option value="ALL">全部</option>
          <option value="DEBUG">详细</option>
          <option value="INFO">正常</option>
          <option value="WARNING">警告</option>
          <option value="ERROR">错误</option>
        </select>
        <input v-model.trim="logFilter.q" class="search" placeholder="搜索日志，回车" @keyup.enter="loadLogs" />
        <button class="btn small" @click="loadLogs">刷新</button>
        <button class="btn small" @click="copyLogs">复制日志</button>
      </div>
      <p v-if="!logs.length" class="empty">暂时没有日志。</p>
      <ul class="logs">
        <li v-for="(l, i) in logs" :key="i" :class="'l-' + String(l.level).toLowerCase()">
          <span class="log-time">{{ fmtTime(l.ts) }}</span>
          <span class="log-level">{{ levelText(l.level) }}</span>
          <span class="log-msg">{{ l.msg }}</span>
        </li>
      </ul>
    </details>

    <footer v-if="preview" class="foot">
      <span>本地预览 · {{ previewKind === 'empty' ? '空数据' : '假数据' }}（仅用于看界面）</span>
      <button class="btn small" @click="previewTheme">切换深浅色</button>
    </footer>

    <!-- 登录弹窗 -->
    <div v-if="login.open" class="mask" @click.self="closeLogin">
      <div class="modal">
        <h2>扫码登录抖音</h2>
        <p class="hint">用抖音 App 扫下面的二维码，并在手机上确认。</p>
        <div class="qr-box">
          <img v-if="login.qr && login.qr.image_base64" :src="'data:image/png;base64,' + login.qr.image_base64" alt="登录二维码" />
          <p v-else-if="login.qr && login.qr.url" class="qr-url">{{ login.qr.url }}</p>
          <p v-else class="hint">正在生成二维码…</p>
        </div>
        <p class="result" :class="{ bad: login.failed }">{{ login.detail }}</p>
        <form v-if="acct.mfa_waiting" class="mfa" @submit.prevent="submitCode">
          <input v-model.trim="codeInput" inputmode="numeric" maxlength="8" placeholder="短信验证码" />
          <button class="btn primary" :disabled="busy.code">{{ busy.code ? '提交中…' : '提交验证码' }}</button>
        </form>
        <div class="form-actions">
          <button class="btn" @click="fetchQr">刷新二维码</button>
          <button class="btn" @click="closeLogin">关闭</button>
        </div>
      </div>
    </div>

    <!-- 规则编辑弹窗 -->
    <div v-if="editor.open" class="mask" @click.self="closeEditor">
      <div class="modal wide">
        <h2>{{ editor.index < 0 ? '新增规则' : '编辑规则' }}</h2>
        <div class="field">
          <label>规则名称</label>
          <input v-model.trim="editor.form.name" placeholder="例如：阿明的私信 → 福利群" />
        </div>
        <div class="field">
          <label>哪些来源的消息（不选 = 所有私信和群消息）</label>
          <div class="pick">
            <label class="pick-item">
              <input type="checkbox" :checked="editor.form.match.sources.length === 0" @change="clearSources" /> 所有私信和群消息
            </label>
            <label v-for="f in friends" :key="'f' + f.uid" class="pick-item">
              <input type="checkbox" :checked="hasSource('private', f.uid)" @change="toggleSource('private', f.uid)" /> 好友 {{ f.remark_name || f.nickname || '未知好友' }}
            </label>
            <label v-for="g in groups" :key="'g' + g.group_id" class="pick-item">
              <input type="checkbox" :checked="hasSource('group', g.group_id)" @change="toggleSource('group', g.group_id)" /> 抖音群 {{ g.name || '未知群聊' }}
            </label>
          </div>
          <p v-if="editor.listHint" class="hint">{{ editor.listHint }}</p>
        </div>
        <div class="field">
          <label>哪些内容（不选 = 全部）</label>
          <div class="pick">
            <label v-for="t in TYPES" :key="t.key" class="pick-item">
              <input type="checkbox" :checked="editor.form.match.types.includes(t.key)" @change="toggleType(t.key)" /> {{ t.label }}
            </label>
          </div>
        </div>
        <div class="field">
          <label>发到哪些 QQ 群 / 私聊</label>
          <div v-for="(t, i) in editor.form.targets" :key="i" class="row target-row">
            <select v-model="t.adapter_id" @change="onTargetPlatformChange(t)">
              <option v-for="p in platforms" :key="p.id" :value="p.id">{{ platformLabel(p.id) }}</option>
            </select>
            <select v-model="t.kind">
              <option value="group">QQ 群</option>
              <option v-if="!isOfficial(t.adapter_id)" value="private">私聊</option>
            </select>
            <input v-model.trim="t.target_id" :placeholder="t.kind === 'group' ? '群号' : 'QQ 号'" />
            <button class="btn small danger" :disabled="editor.form.targets.length <= 1" @click="editor.form.targets.splice(i, 1)">删除</button>
          </div>
          <p v-if="editor.form.targets.some((t) => isOfficial(t.adapter_id))" class="hint">QQ 官方机器人只能发到群聊。</p>
          <button class="btn small" @click="addTarget">+ 再加一个目标</button>
        </div>
        <div class="checks">
          <label class="pick-item"><input v-model="editor.form.fallback" type="checkbox" /> 兜底规则：其它规则都没命中时才用它</label>
          <label class="pick-item"><input v-model="editor.form.enabled" type="checkbox" /> 启用这条规则</label>
        </div>
        <div v-if="editor.issues.length" class="issues">
          <p v-for="(it, i) in editor.issues" :key="i">{{ it }}</p>
        </div>
        <div class="form-actions">
          <button class="btn" @click="closeEditor">取消</button>
          <button class="btn primary" :disabled="busy.rule" @click="saveRule">{{ busy.rule ? '保存中…' : '保存' }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

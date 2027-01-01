import { reactive, computed } from 'vue'

// ---- 桥接 SDK ----
const V = window.AstrBotPluginView || window.AstrBotPluginPage

export const toastMsg = reactive({ text: '', on: false })
let toastTimer = null

export function toast(msg) {
  toastMsg.text = msg || ''
  toastMsg.on = true
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toastMsg.on = false }, 2400)
}

export async function apiGet(ep) {
  try {
    // bridge SDK 校验 endpoint 不能含 '?'/'://'#'/'\\'：把查询串拆成
    // path + params 单独传（父窗口 axios get(endpoint, {params}) 序列化）。
    const [path, params] = _splitQuery(ep)
    return await V.apiGet(path, params)
  } catch (e) {
    toast('请求失败: ' + _err(e))
    return { ok: false, detail: '请求失败: ' + _err(e) }
  }
}
export async function apiPost(ep) {
  try {
    const [path, params] = _splitQuery(ep)
    return await V.apiPost(path, {}, params)
  } catch (e) {
    toast('请求失败: ' + _err(e))
    return { ok: false, detail: '请求失败: ' + _err(e) }
  }
}
export async function apiPostBody(ep, body) {
  try {
    const [path, params] = _splitQuery(ep)
    return await V.apiPost(path, body, params)
  } catch (e) {
    // 不 swallow 成 {}：返回 ok:false + detail，让调用方弹真实错误（如 saveConfig）
    return { ok: false, detail: '请求失败: ' + _err(e) }
  }
}
function _err(e) {
  return (e && e.message) ? e.message : String(e)
}
// 拆 endpoint 查询串 -> [path, params]（params 无查询时为 undefined）。
function _splitQuery(ep) {
  const qi = typeof ep === 'string' ? ep.indexOf('?') : -1
  if (qi < 0) return [ep, undefined]
  const path = ep.slice(0, qi)
  const params = {}
  for (const kv of ep.slice(qi + 1).split('&')) {
    if (!kv) continue
    const i = kv.indexOf('=')
    params[i >= 0 ? kv.slice(0, i) : kv] = i >= 0 ? decodeURIComponent(kv.slice(i + 1)) : ''
  }
  return [path, params]
}

// ---- 主题 ----
const THEME_KEY = 'dyf_theme'

export function applyTheme(t) {
  const theme = t === 'dark' ? 'dark' : 'light'
  document.documentElement.dataset.theme = theme
  store.theme = theme
  try { localStorage.setItem(THEME_KEY, theme) } catch (_) { /* ignore */ }
}

export function toggleTheme() {
  applyTheme(store.theme === 'dark' ? 'light' : 'dark')
}

export function initTheme() {
  let saved = ''
  try { saved = localStorage.getItem(THEME_KEY) || '' } catch (_) { /* ignore */ }
  applyTheme(saved === 'dark' ? 'dark' : 'light')
}

// ---- 常量 ----
export const TYPE_NAMES = { text: '文本', video_card: '视频卡片', image: '图片', emoji: '表情', voice: '语音', other: '其他' }
export const typeName = t => TYPE_NAMES[t] || t || '其他'
export const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]))
export const fmtTs = ts => ts ? new Date(Number(ts) * 1000).toLocaleString('zh-CN', { hour12: false }) : '—'

// 相对时间（秒/毫秒自动兼容）：刚刚 / N 分钟前 / 日期
export const fmtRel = ts => {
  if (!ts) return '—'
  const ms = Number(ts) < 1e12 ? Number(ts) * 1000 : Number(ts)
  const diff = Date.now() - ms
  if (diff < 0) return fmtTs(Math.floor(ms / 1000))
  if (diff < 60e3) return '刚刚'
  if (diff < 3600e3) return Math.floor(diff / 60e3) + ' 分钟前'
  if (diff < 86400e3) return Math.floor(diff / 3600e3) + ' 小时前'
  return fmtTs(Math.floor(ms / 1000))
}

export const ROUTE_TYPES = [['text', '文本'], ['video_card', '视频卡片'], ['image', '图片'], ['emoji', '表情'], ['voice', '语音'], ['other', '其他']]

// ---- 图标（24x24 stroke path） ----
export const ICONS = {
  overview: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
  receiver: 'M12 3v10m0 0a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM5 10a7 7 0 0 1 14 0M2 10a10 10 0 0 1 20 0',
  monitor: 'M3 17l5-5 4 4 8-9M15 7h5v5',
  logs: 'M5 5h14v14H5zM8 9h8M8 13h8M8 17h5',
  routes: 'M5 6h6a3 3 0 0 1 3 3v6a3 3 0 0 0 3 3h2M16 15l3 3-3 3M5 6l3-3M5 6l3 3',
  cards_test: 'M4 5h16v14H4zM4 9h16M8 5v14M8 14h8',
  policy: 'M4 7h16M4 12h16M4 17h9',
  settings: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9L17 7M7 17l-2.1 2.1',
  friends: 'M16 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM8 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM2 20v-1.5C2 16 5.3 14.5 8 14.5s6 1.5 6 4V20M16 14.5c2.8 0 6 1.5 6 4V20h-4',
  groups: 'M12 3a9 9 0 1 0 9 9M12 3v9h9M8 13h8M8 17h5',
  refresh: 'M20 11a8 8 0 1 0 2 5M20 4v7h-7',
  sun: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4',
  moon: 'M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5z',
  more: 'M6 12h.01M12 12h.01M18 12h.01',
  menu: 'M4 7h16M4 12h16M4 17h16',
  play: 'M8 5v14l11-7z',
  check: 'M5 12l4 4L19 6',
  close: 'M6 6l12 12M18 6L6 18',
  bolt: 'M13 2L4 14h7l-1 8 9-12h-7z',
  link: 'M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1',
  shield: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6zM9 12l2 2 4-4',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-4.5-4.5',
  copy: 'M9 9h11v11H9zM5 15H4V4h11v1',
  trash: 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6'
}

export const NAV_GROUPS = [
  {
    label: '工作台',
    items: [
      ['overview', '总览'],
      ['receiver', '接收通道'],
      ['monitor', '监控'],
      ['logs', '日志']
    ]
  },
  {
    label: '配置',
    items: [
      ['routes', '路由拓扑'],
      ['cards_test', '模板卡'],
      ['policy', '策略'],
      ['settings', '设置']
    ]
  },
  {
    label: '数据',
    items: [
      ['friends', '好友'],
      ['groups', '群聊']
    ]
  }
]

export const NAV_ITEMS = NAV_GROUPS.flatMap(g => g.items.map(([key, label]) => [key, label, ICONS[key] || ICONS.overview]))

export const TITLES = {
  overview: ['总览', '登录态、接收链路与最近搬运概览'],
  receiver: ['接收通道', 'Desktop Frontier 实时接收、游标与断线补拉'],
  monitor: ['监控', '发信者与搬运明细'],
  logs: ['日志', '插件运行日志'],
  routes: ['路由拓扑', '表单化路由编辑（来源 → 路由 → 目标 / 模板卡），拓扑图只读总览'],
  cards_test: ['模板卡', '线性积木编辑 + 实时预览（视频首/末位、按钮置底）'],
  policy: ['策略', '限流 / 去重 / 重试 / 过滤 / 告警'],
  settings: ['设置', '登录、接收、转发与运行配置'],
  friends: ['好友', '抖音好友列表与回关'],
  groups: ['群聊', '抖音群列表与成员']
}

export const LABELS = {
  douyin_cookies: '登录 Cookie', douyin_web_protect: 'Web 防护', douyin_keys: '密钥',
  self_uid: '本机 UID', device_id: '设备 ID', gateway_mode: '网关模式', login_backend: '登录后端',
  mfa_mode: 'MFA 模式', login_timeout: '登录超时(秒)', login_mfa_timeout: 'MFA 超时(秒)',
  auth_watchdog_minutes: '看门狗(分)', auth_failure_close_codes: '失效关闭码', auth_failure_keywords: '失效关键词',
  max_message_length: '最大消息长度', include_link: '附带链接', card_enabled: '信息卡片图',
  max_media_per_batch: '图集分批大小', header_template: '转发模板',
  default_target_group: '默认目标群', rate_limit_global_enabled: '全局限流', rate_limit_global_max_per_min: '全局限流(次/分)',
  rate_limit_sender_enabled: '单人限流', rate_limit_sender_max_per_min: '单人限流(次/分)',
  dedup_enabled: '去重', dedup_window_seconds: '去重窗口(秒)', retry_enabled: '失败重试',
  retry_interval_seconds: '重试间隔(秒)', retry_max_attempts: '重试次数上限',
  keyword_filters: '关键词过滤', alert_target: '告警目标', alert_only_once: '仅告警一次',
  qq_adapter_id: 'QQ 适配器', sources: '来源配置', routes: '路由表',
  log_level: '日志级别',
  frontier_recover_enabled: '断线自动补拉', frontier_recover_conversations: '补拉会话数（1-50）',
  frontier_recover_messages: '每会话补拉条数（1-50）', frontier_http_timeout: 'HTTP 超时（秒）',
  frontier_cursor_persist: '游标持久化', frontier_heartbeat_seconds: '心跳间隔（秒）',
  ua: 'User-Agent', video_detail_enabled: '视频详情解析', markdown_enabled: 'Markdown 渲染',
  sanitize_body: '正文净化', require_peer: '必须识别对端',
  senders_whitelist: '发信者白名单', senders_blacklist: '发信者黑名单'
}
export const lbl = k => LABELS[k] || k

export const SELECTS = {
  login_backend: [['alemonjs', '@alemonjs/douyin（纯 Python，imdesktop 扫码）'], ['alemonjs_www', 'www 扫码（自动产票，关注/粉丝/回关）'], ['douyin_spider', '旧 vendored']],
  gateway_mode: [['inprocess', '进程内（默认）'], ['subprocess', '子进程隔离']],
  mfa_mode: [['auto_sms', '自动短信'], ['manual_command', '手动指令'], ['alert_wait', '仅告警等 App']],
  qq_adapter_id: [['aiocqhttp', 'NapCat (aiocqhttp)'], ['qq_official', 'QQ 官方机器人'], ['telegram', 'Telegram'], ['wecom', '企业微信']],
  log_level: [['DEBUG', 'DEBUG（全部，含调试 dump）'], ['INFO', 'INFO（默认）'], ['WARNING', 'WARNING'], ['ERROR', 'ERROR（仅错误）']]
}

export const UMO_KEYS = ['default_target_group', 'alert_target']
export const JSON_KEYS = ['sources', 'keyword_filters']

export const POLICY_KEYS = ['rate_limit_global_enabled', 'rate_limit_global_max_per_min', 'rate_limit_sender_enabled',
  'rate_limit_sender_max_per_min', 'dedup_enabled', 'dedup_window_seconds', 'retry_enabled',
  'retry_interval_seconds', 'retry_max_attempts', 'keyword_filters',
  'alert_target', 'alert_only_once', 'qq_adapter_id']

export const SETTINGS_GROUPS = [
  ['登录与账号', ['login_backend', 'mfa_mode', 'self_uid', 'device_id', 'login_timeout', 'login_mfa_timeout', 'auth_watchdog_minutes', 'auth_failure_close_codes', 'auth_failure_keywords', 'douyin_cookies', 'douyin_web_protect', 'douyin_keys']],
  ['接收与补拉', ['frontier_recover_enabled', 'frontier_recover_conversations', 'frontier_recover_messages', 'frontier_http_timeout', 'frontier_cursor_persist', 'frontier_heartbeat_seconds', 'ua']],
  ['转发与内容', ['max_message_length', 'include_link', 'card_enabled', 'max_media_per_batch', 'header_template', 'default_target_group', 'sources', 'markdown_enabled', 'sanitize_body', 'video_detail_enabled']],
  ['过滤', ['require_peer', 'senders_whitelist', 'senders_blacklist']],
  ['运行', ['gateway_mode', 'log_level']]
]

export const POLICY_GROUPS = [
  ['限流', ['rate_limit_global_enabled', 'rate_limit_global_max_per_min', 'rate_limit_sender_enabled', 'rate_limit_sender_max_per_min']],
  ['去重', ['dedup_enabled', 'dedup_window_seconds']],
  ['重试', ['retry_enabled', 'retry_interval_seconds', 'retry_max_attempts']],
  ['过滤', ['keyword_filters']],
  ['告警与适配', ['alert_target', 'alert_only_once', 'qq_adapter_id']]
]

export const SETTINGS_KEYS = SETTINGS_GROUPS.flatMap(([, keys]) => keys)

export const ST_MAP = {
  ok: ['ok', '已登录', '已连接'],
  expired: ['bad', '登录失效', '点击重新登录'],
  unknown: ['warn', '未知', '状态未知'],
  idle: ['idle', '未登录', '点击扫码登录']
}

export const RECEIVER_STATES = {
  connected: ['ok', '实时接收中', 'Frontier WebSocket 已连接'],
  connecting: ['warn', '连接中', '正在建立 Frontier 连接'],
  disconnected: ['warn', '已断开', '等待自动重连'],
  auth_expired: ['bad', '登录失效', '接收已停止，请重新登录'],
  idle: ['idle', '未启动', '接收器空闲']
}

export const umoSplit = val => {
  const m = String(val || '').match(/^([^:]*):GroupMessage:(.*)$/)
  return { adapter: m ? m[1] : 'aiocqhttp', group: m ? m[2] : (String(val || '')) }
}

// ---- 全局单例状态 ----
export const store = reactive({
  ready: false,
  isMobile: false,
  tab: 'overview',
  theme: 'light',
  authState: 'idle',
  authUid: '',
  profile: { uid: '', nickname: '', avatar: '' },
  status: {},
  receiver: {},
  recovery: {},
  receiverUpdatedAt: 0,
  refreshBusy: false,
  senders: [],
  records: [],
  logs: [],
  qr: '',
  qrDetail: '',
  mfaCode: '',
  modalOpen: false,
  moreOpen: false,
  friends: [],
  friendsDetail: '',
  friendsLoading: false,
  friendsLoadedAt: 0,
  sourceGroups: [],
  sourceGroupsLoading: false,
  sourceGroupsLoadedAt: 0,
  umos: [],
  groups: [],
  groupsDetail: '',
  groupsLoading: false,
  groupsPlatform: '',
  platforms: [],
  platformsDetail: '',
  platformsLoading: false,
  sourceMode: 'senders',
  customSources: [],
  customTargets: [],
  simpleTargets: [],
  advancedTargets: false,
  cfg: {},
  schema: {},
  routes: [],
  templateCards: [],
  liveSavedAt: '',
  floatLog: { enabled: false, open: false, logs: [], loading: false },
  auto: true,
  autoSec: 5
})

export const sendersTop = computed(() => store.senders.slice(0, 6))

export function senderVals(wrap) {
  return Array.from(wrap.querySelectorAll('.chip')).map(c => c.textContent.replace('×', '').trim()).filter(Boolean)
}

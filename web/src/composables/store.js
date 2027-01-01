import { reactive } from 'vue'

// ---- 与 AstrBot 页面桥接 ----
const V = window.AstrBotPluginView || window.AstrBotPluginPage

export const toastMsg = reactive({ text: '', on: false })
let toastTimer = null

export function toast(msg) {
  toastMsg.text = msg || ''
  toastMsg.on = true
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toastMsg.on = false }, 2400)
}

function _err(e) {
  return (e && e.message) ? e.message : String(e)
}

// 桥接 SDK 校验 endpoint 不能含 '?'：查询串拆成 path + params 单独传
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

export async function apiGet(ep) {
  try {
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
    return { ok: false, detail: '请求失败: ' + _err(e) }
  }
}

// ---- 主题 ----
const THEME_KEY = 'dyf_theme'

export function applyTheme(t) {
  const theme = t === 'dark' ? 'dark' : 'light'
  document.documentElement.dataset.theme = theme
  store.theme = theme
  try { localStorage.setItem(THEME_KEY, theme) } catch (_) { /* ignore */ }
}
export function toggleTheme() { applyTheme(store.theme === 'dark' ? 'light' : 'dark') }
export function initTheme() {
  let saved = ''
  try { saved = localStorage.getItem(THEME_KEY) || '' } catch (_) { /* ignore */ }
  applyTheme(saved === 'dark' ? 'dark' : 'light')
}

// ---- 通用工具 ----
export const TYPE_NAMES = { text: '文本', video_card: '视频卡片', image: '图片', emoji: '表情', voice: '语音', other: '其他' }
export const typeName = t => TYPE_NAMES[t] || t || '其他'
export const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]))
export const fmtTs = ts => ts ? new Date(Number(ts) * 1000).toLocaleString('zh-CN', { hour12: false }) : '—'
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

// ---- 图标（24x24 线条路径） ----
export const ICONS = {
  home: 'M3 10.5 12 3l9 7.5M5.5 9.5V21h4.5v-6h4v6h4.5V9.5',
  receiver: 'M12 3v10m0 0a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM5 10a7 7 0 0 1 14 0M2 10a10 10 0 0 1 20 0',
  monitor: 'M3 17l5-5 4 4 8-9M15 7h5v5',
  logs: 'M5 5h14v14H5zM8 9h8M8 13h8M8 17h5',
  routes: 'M5 7h6a3 3 0 0 1 3 3v4a3 3 0 0 0 3 3h2M16 14l3 3-3 3M5 7l3-3M5 7l3 3',
  cards: 'M4 5h16v14H4zM4 9.5h16M9 5v14M9 14.5h11',
  settings: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.2 5.2l2.1 2.1M16.7 16.7l2.1 2.1M18.8 5.2l-2.1 2.1M7.3 16.7l-2.1 2.1',
  friends: 'M16 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM8 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM2 20v-1.5C2 16 5.3 14.5 8 14.5s6 1.5 6 4V20M16 14.5c2.8 0 6 1.5 6 4V20h-4',
  groups: 'M12 3a9 9 0 1 0 9 9M12 3v9h9M8 13h8M8 17h5',
  refresh: 'M20 11a8 8 0 1 0 2 5M20 4v7h-7',
  sun: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4',
  moon: 'M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5z',
  menu: 'M4 7h16M4 12h16M4 17h16',
  check: 'M5 12l4 4L19 6',
  close: 'M6 6l12 12M18 6L6 18',
  bolt: 'M13 2L4 14h7l-1 8 9-12h-7z',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-4.5-4.5',
  trash: 'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6',
  plus: 'M12 5v14M5 12h14',
  edit: 'M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17v3zM14 7l3 3',
  target: 'M12 3v3M12 18v3M3 12h3M18 12h3M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10z',
  arrow: 'M5 12h14M13 6l6 6-6 6',
  user: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c0-4 3.6-6.5 8-6.5s8 2.5 8 6.5'
}

// ---- 导航（顶栏 / 移动端底部导航共用） ----
export const NAV = [
  { key: 'home', label: '首页', short: '首页', icon: 'home' },
  { key: 'rules', label: '转发规则', short: '规则', icon: 'routes' },
  { key: 'templates', label: '消息模板', short: '模板', icon: 'cards' },
  { key: 'records', label: '记录', short: '记录', icon: 'monitor' },
  { key: 'settings', label: '设置', short: '设置', icon: 'settings' }
]

export const TITLES = {
  home: ['首页', '一眼看清搬运状态'],
  rules: ['转发规则', '谁的消息，转发到哪个 QQ，用哪套模板'],
  templates: ['消息模板', '拼出转发到 QQ 的消息长什么样'],
  records: ['记录', '搬运记录、接收状态与运行日志'],
  settings: ['设置', '账号、外观与转发偏好']
}

// 配置项的中文说明（只展示用户看得懂的项目，其余保留在配置文件里不动）
export const LABELS = {
  default_target_group: '默认发送目标（没有命中任何规则时发到这里）',
  frontier_recover_enabled: '断线后自动补拉漏掉的消息',
  frontier_recover_conversations: '检查最近多少个聊天',
  frontier_recover_messages: '每个聊天补拉多少条',
  max_message_length: '单条消息最大字数',
  include_link: '附带原视频链接',
  card_enabled: '生成视频信息卡片图',
  max_media_per_batch: '图集每次最多发几张',
  video_detail_enabled: '补全视频文案和封面',
  markdown_enabled: '使用 Markdown 富文本（仅 QQ 官方机器人有效）',
  sanitize_body: '清理消息中的非法字符',
  senders_whitelist: '只转发这些发送者（留空表示不限制）',
  senders_blacklist: '不转发这些发送者',
  log_level: '日志详细程度',
  rate_limit_global_enabled: '启用总发送限流',
  rate_limit_global_max_per_min: '全部聊天每分钟最多发几条',
  rate_limit_sender_enabled: '限制单个发送者的频率',
  rate_limit_sender_max_per_min: '每个发送者每分钟最多发几条',
  dedup_enabled: '过滤重复推送的消息',
  dedup_window_seconds: '多久内的重复算同一条（秒）',
  retry_enabled: '发送失败自动重试',
  retry_interval_seconds: '重试间隔（秒）',
  retry_max_attempts: '最多重试几次',
  keyword_filters: '关键词过滤（命中就丢弃，逗号分隔）',
  alert_target: '告警通知发到哪里',
  alert_only_once: '登录失效只提醒一次',
  qq_adapter_id: 'QQ 发送通道',
  float_log_enabled: '右下角显示浮动日志'
}
export const lbl = k => LABELS[k] || k

export const SELECTS = {
  qq_adapter_id: [['aiocqhttp', 'NapCat（QQ 机器人框架）'], ['qq_official', 'QQ 官方机器人'], ['telegram', 'Telegram'], ['wecom', '企业微信']],
  log_level: [['DEBUG', '详细（调试用）'], ['INFO', '普通'], ['WARNING', '只看警告和错误'], ['ERROR', '只看错误']]
}

export const UMO_KEYS = ['default_target_group', 'alert_target']
export const CHIP_KEYS = ['senders_whitelist', 'senders_blacklist']

export const CONFIG_GROUPS = [
  ['消息接收', ['frontier_recover_enabled', 'frontier_recover_conversations', 'frontier_recover_messages']],
  ['转发内容', ['max_message_length', 'include_link', 'card_enabled', 'max_media_per_batch', 'video_detail_enabled', 'markdown_enabled', 'sanitize_body']],
  ['默认目标与发送者过滤', ['default_target_group', 'senders_whitelist', 'senders_blacklist']],
  ['发送频率与防护', ['rate_limit_global_enabled', 'rate_limit_global_max_per_min', 'rate_limit_sender_enabled', 'rate_limit_sender_max_per_min', 'dedup_enabled', 'dedup_window_seconds', 'retry_enabled', 'retry_interval_seconds', 'retry_max_attempts', 'keyword_filters']],
  ['告警与发送通道', ['alert_target', 'alert_only_once', 'qq_adapter_id']],
  ['运行', ['log_level']]
]
export const CONFIG_KEYS = CONFIG_GROUPS.flatMap(([, keys]) => keys)

export const ST_MAP = {
  ok: ['ok', '已登录', '正常接收中'],
  expired: ['bad', '登录已失效', '请重新扫码登录'],
  unknown: ['warn', '状态未知', '正在确认登录状态'],
  idle: ['idle', '未登录', '点击扫码登录']
}

export const RECEIVER_STATES = {
  connected: ['ok', '接收正常', '正在实时接收抖音私信'],
  connecting: ['warn', '正在连接', '正在连上抖音服务器'],
  disconnected: ['warn', '连接断开', '会自动重连，不用管'],
  auth_expired: ['bad', '登录失效', '已停止接收，请重新登录'],
  idle: ['idle', '未开始接收', '登录后会自动开始']
}

export const ADAPTER_NAMES = {
  aiocqhttp: 'NapCat（QQ）', qq_official: 'QQ 官方机器人', telegram: 'Telegram', wecom: '企业微信'
}
// 把内部会话标识（aiocqhttp:GroupMessage:123）转成人能看懂的目标描述
export function umoText(umo) {
  const p = String(umo || '').split(':')
  if (p.length === 3) {
    const [ad, kind, id] = p
    const name = ADAPTER_NAMES[ad] || ad
    const kindText = kind === 'GroupMessage' ? '群' : (kind === 'PrivateMessage' ? '私聊' : kind)
    return `${name} ${kindText} ${id}`
  }
  return umo || '未指定目标'
}

export const umoSplit = val => {
  const m = String(val || '').match(/^([^:]*):GroupMessage:(.*)$/)
  return { adapter: m ? m[1] : 'aiocqhttp', group: m ? m[2] : (String(val || '')) }
}

export const store = reactive({
  ready: false,
  isMobile: false,
  tab: 'home',
  theme: 'light',
  authState: 'idle',
  authUid: '',
  mfaWaiting: false,
  mfaMobile: '',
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
  customSources: [],
  customTargets: [],
  simpleTargets: [],
  advancedTargets: false,
  cfg: {},
  schema: {},
  routes: [],
  templateCards: [],
  liveSavedAt: '',
  rulesTab: 'rules',
  recordsTab: 'records',
  recordsFilter: 'all',
  floatLog: { enabled: false, open: false, logs: [], loading: false },
  auto: true,
  autoSec: 5
})

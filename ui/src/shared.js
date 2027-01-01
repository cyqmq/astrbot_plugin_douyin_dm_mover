// 界面公用的小工具：时间 / 平台与目标显示 / 文案映射 / 复制与导出。
// 所有面向用户的文字都是普通中文；平台统一显示成「NapCat（QQ）」「QQ 官方机器人」。

export const PLATFORM_TEXT = {
  aiocqhttp: 'NapCat（QQ）',
  qq_official: 'QQ 官方机器人',
  telegram: 'Telegram',
  wecom: '企业微信',
}

export const TYPES = [
  { key: 'text', label: '文本' },
  { key: 'image', label: '图片' },
  { key: 'video_card', label: '视频卡片' },
  { key: 'emoji', label: '表情' },
  { key: 'voice', label: '语音' },
  { key: 'other', label: '其他' },
]
export const TYPE_LABEL = Object.fromEntries(TYPES.map((t) => [t.key, t.label]))

export const LEVEL_TEXT = { DEBUG: '详细', INFO: '正常', WARNING: '警告', ERROR: '错误', CRITICAL: '严重' }

// 活动类型在界面上的叫法（接口里的 kind_text 是「断线补回」，记录页筛选项按设计叫「断线缺口」）
export const KIND_TEXT = {
  received: '收到',
  forwarded: '已转发',
  failed: '发送失败',
  skipped: '已跳过',
  ignored: '已忽略',
  recovered: '断线缺口',
  state: '状态变化',
}

export const KIND_TONE = {
  received: 'info',
  forwarded: 'ok',
  failed: 'bad',
  skipped: 'muted',
  ignored: 'muted',
  recovered: 'warn',
  state: 'info',
}

export function kindText(kind, fallback) {
  return KIND_TEXT[kind] || fallback || kind || ''
}

export function kindTone(kind) {
  return KIND_TONE[kind] || 'muted'
}

export function platformLabel(platforms, id) {
  const aid = String(id || '')
  const p = (platforms || []).find((x) => x.id === aid)
  return PLATFORM_TEXT[aid] || (p && p.name) || aid || 'QQ'
}

export function isOfficial(platforms, id) {
  const p = (platforms || []).find((x) => x.id === id)
  const kind = String((p && p.type) || id || '').toLowerCase()
  return kind.startsWith('qq_official')
}

// 「aiocqhttp:GroupMessage:123」→ { adapter_id, kind, target_id }
export function umoToTarget(umo) {
  const parts = String(umo || '').split(':')
  if (parts.length !== 3 || !parts[0] || !parts[2]) return null
  const mtype = parts[1].toLowerCase()
  const kind = mtype.startsWith('group') ? 'group' : mtype.startsWith('friend') ? 'private' : ''
  if (!kind) return null
  return { adapter_id: parts[0], kind, target_id: parts[2] }
}

// 「aiocqhttp:GroupMessage:123」→「NapCat（QQ）群 123」（找不到目标名时的兜底）
export function targetText(platforms, t) {
  if (!t) return '未知目标'
  const label = platformLabel(platforms, t.adapter_id || t.adapter)
  const kindText = (t.kind || 'group') === 'group' ? '群' : '私聊'
  const sep = label.endsWith('）') ? '' : ' '
  return `${label}${sep}${kindText} ${t.target_id || t.value || ''}`.trim()
}

// 目标键（平台:类型:编号）→ 给人看的名字：优先用目标资源里的名字，其次用「NapCat（QQ）群 123」
export function targetLabelOf(platforms, targets, umo) {
  const t = typeof umo === 'string' ? umoToTarget(umo) : umo
  if (!t) return String(umo || '')
  const res = (targets || []).find(
    (x) => x.adapter === t.adapter_id && x.kind === t.kind && String(x.value) === String(t.target_id),
  )
  if (res) return res.display_name || res.label || targetText(platforms, t)
  return targetText(platforms, t)
}

// ---------------------------------------------------------------------------
// 时间
// ---------------------------------------------------------------------------
const pad = (x) => String(x).padStart(2, '0')

export function fmtTime(ts) {
  const n = Number(ts)
  if (!n) return ''
  const d = new Date(n * 1000)
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

export function fmtClock(ts) {
  const n = Number(ts)
  if (!n) return ''
  const d = new Date(n * 1000)
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

export function fmtRelative(ts, now) {
  const n = Number(ts)
  if (!n) return ''
  const cur = now === undefined ? Date.now() / 1000 : Number(now)
  const diff = Math.max(0, cur - n)
  if (diff < 10) return '刚刚'
  if (diff < 60) return `${Math.floor(diff)} 秒前`
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`
  return fmtTime(n).slice(0, 11)
}

export function fmtFuture(ts, now) {
  const n = Number(ts)
  if (!n) return ''
  const cur = now === undefined ? Date.now() / 1000 : Number(now)
  const diff = n - cur
  if (diff <= 1) return `马上（${fmtClock(n)}）`
  if (diff < 60) return `约 ${Math.ceil(diff)} 秒后（${fmtClock(n)}）`
  return `约 ${Math.ceil(diff / 60)} 分钟后（${fmtClock(n)}）`
}

export function fmtGap(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0))
  if (s < 60) return `${s} 秒`
  if (s < 3600) {
    const m = Math.floor(s / 60)
    const r = s % 60
    return r ? `${m} 分 ${r} 秒` : `${m} 分钟`
  }
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  return m ? `${h} 小时 ${m} 分钟` : `${h} 小时`
}

// 时长简写（用于设置摘要）：「2 分钟」「1 小时」「1 天」
export function shortDuration(seconds) {
  const s = Math.round(Number(seconds) || 0)
  if (s <= 0) return '0 秒'
  if (s % 86400 === 0) return `${s / 86400} 天`
  if (s % 3600 === 0) return `${s / 3600} 小时`
  if (s % 60 === 0) return `${s / 60} 分钟`
  return `${s} 秒`
}

// 重试间隔解析：「5, 30, 120」→ { ok, list } 或 { ok: false, error }
export function parseBackoff(text) {
  const parts = String(text ?? '')
    .split(/[,，\s]+/)
    .filter(Boolean)
  if (!parts.length) return { ok: false, error: '请填用逗号隔开的秒数，例如 5, 30, 120' }
  const nums = parts.map((x) => Number(x))
  if (nums.some((n) => !Number.isFinite(n) || n < 0 || n > 86400)) {
    return { ok: false, error: '请填 0 到 86400 之间的秒数，用逗号隔开' }
  }
  return { ok: true, list: nums.map((n) => Math.round(n)) }
}

// 联动提示：按「最多试几次 + 每次重试前等多久」说明实际的重试节奏
export function describeBackoff(attempts, list) {
  const max = Number(attempts)
  if (!Number.isFinite(max) || max < 1) return ''
  if (max === 1) return '失败后不自动重试，直接记为发送失败'
  const waits = []
  for (let i = 0; i < max - 1; i += 1) {
    if (i < list.length) waits.push(shortDuration(list[i]))
  }
  if (!waits.length) return '失败后不自动重试，直接记为发送失败'
  const steps = waits.map((w, i) => `第 ${i + 1} 次失败后等 ${w}`).join('，')
  return `最多试 ${max} 次：${steps}；之后不再重试，记为发送失败`
}

// ---------------------------------------------------------------------------
// 复制 / 导出
// ---------------------------------------------------------------------------
export async function copyText(text) {
  const value = String(text || '')
  if (!value) return false
  try {
    await navigator.clipboard.writeText(value)
    return true
  } catch (e) {
    // 沙箱里的页面可能不让用剪贴板，换一种老办法再试一次
  }
  try {
    const ta = document.createElement('textarea')
    ta.value = value
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return ok
  } catch (e) {
    return false
  }
}

export function downloadText(filename, text) {
  try {
    const blob = new Blob([String(text || '')], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    return true
  } catch (e) {
    return false
  }
}

export function stampName(date) {
  const d = date || new Date()
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`
}

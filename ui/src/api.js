// 页面桥：在 AstrBot 里是 window.AstrBotPluginView（AstrBot 注入的页面桥），
// 本地预览时由 ui/mock/server.py 在同一地址提供一份替身，页面代码不用区分两边。
const bridge = () => window.AstrBotPluginView || window.AstrBotPluginPage

function wrap(data) {
  if (data && typeof data === 'object') return data
  return { ok: true, data }
}

function fail(e) {
  const msg = e && e.message ? String(e.message) : ''
  return { ok: false, detail: msg || '请求失败，请稍后再试' }
}

// endpoint 是插件内相对路径，例如 'status'、'rules'、'activity'（不带 douyin_dm_mover/ 前缀）
export async function apiGet(endpoint, params) {
  try {
    return wrap(await bridge().apiGet(endpoint, params || {}))
  } catch (e) {
    return fail(e)
  }
}

export async function apiPost(endpoint, body) {
  try {
    return wrap(await bridge().apiPost(endpoint, body || {}))
  } catch (e) {
    return fail(e)
  }
}

export function isPreview() {
  return !!(window.AstrBotPluginView && window.AstrBotPluginView.__preview)
}

// 预览数据：'fake' = 假数据，'empty' = 空数据（刚装好、还没登录的样子）
export function previewMode() {
  const b = window.AstrBotPluginView
  return (b && b.__previewMode) || 'fake'
}

export function togglePreviewTheme() {
  const b = window.AstrBotPluginView
  if (b && typeof b.toggleTheme === 'function') return b.toggleTheme()
  return false
}

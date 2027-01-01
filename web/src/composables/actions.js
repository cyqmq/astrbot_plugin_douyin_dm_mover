import { store, apiGet, apiPost, apiPostBody, toast, esc } from './store.js'

export async function refreshStatus() {
  const d = await apiGet('status')
  store.status = d || {}
  store.authState = (d && d.auth_state) || 'idle'
  store.authUid = (d && d.self_uid) || ''
  store.receiver = (d && d.receiver && typeof d.receiver === 'object') ? d.receiver : {}
  store.recovery = (d && d.recovery && typeof d.recovery === 'object')
    ? d.recovery
    : (store.receiver.sync || {})
  store.receiverUpdatedAt = Date.now()
}

export async function refreshSenders() {
  const d = await apiGet('senders')
  store.senders = (d && d.senders) || []
}

export async function refreshRecords() {
  const d = await apiGet('records')
  store.records = (d && d.records) || []
}

export async function refreshQr() {
  const d = await apiGet('qrcode')
  store.qrDetail = (d && d.detail) || ''
  store.qr = (d && d.qr) || ''
}

export async function refreshLogs() {
  const d = await apiGet('logs')
  store.logs = (d && d.logs) || []
}

export async function refreshAll() {
  await Promise.all([refreshStatus(), refreshSenders(), refreshRecords(), refreshQr(), refreshLogs()])
}

export async function triggerRecovery() {
  const d = await apiPost('recovery')
  toast((d && (d.detail || (d.ok ? '补拉完成' : '补拉失败'))) || '已触发补拉')
  await refreshStatus()
  return d
}

export async function loadConfig() {
  const d = await apiGet('config/get')
  if (!d || !d.config) return
  store.cfg = d.config
  store.schema = d.schema || {}
  // 迁移兼容：旧配置单 target → targets: [target]（多目标卡）
  store.routes = (JSON.parse(JSON.stringify(d.config.routes || [])) || []).map(r => {
    if (!r.targets && r.target) r.targets = [r.target]
    return r
  })
  store.customSources = (d.config.custom_sources || []).map((s, i) => ({
    id: s.id || ('srcm' + (i + 1)), uid: s.uid || '', nickname: s.nickname || '', pos: s.pos || null,
    // 群聊字段必须保留，否则加载后退化为好友、group_id 空、无法连路由
    type: s.type || 'friend', group_id: s.group_id || '', group_name: s.group_name || ''
  }))
  store.customTargets = JSON.parse(JSON.stringify(d.config.custom_targets || []))
  store.simpleTargets = JSON.parse(JSON.stringify(d.config.simple_targets || []))
  store.templateCards = JSON.parse(JSON.stringify(d.config.template_cards || []))
  store.advancedTargets = !!d.config.advanced_target_cards
  store.floatLog.enabled = !!d.config.float_log_enabled
}

export async function saveConfig(cfg, opts) {
  // 兜底：JSON 深拷贝剥离 Vue 响应式 Proxy（postMessage structured clone 无法克隆 Proxy）
  const d = await apiPostBody('config/set', { config: JSON.parse(JSON.stringify(cfg)), no_reload: !!(opts && opts.no_reload) })
  if (!(opts && opts.silent)) toast(d.ok ? '已保存' : (d.detail || '保存失败'))
  return d
}

// 实时静默保存：只落盘不重载（防高频 reload）；供路由页自动保存用
let liveTimer = null
export function scheduleLiveSave(delay = 1200) {
  clearTimeout(liveTimer)
  liveTimer = setTimeout(async () => {
    // 落盘前清空会话为空的 target（UMO 形如 adapter:GroupMessage: 群号空，发送必失败）
    const routes = JSON.parse(JSON.stringify(store.routes)).map(r => {
      if (r && r.target) {
        const p = String(r.target).split(':')
        if (p.length === 3 && !p[2]) r.target = ''
      }
      return r
    })
    await saveConfig({ routes,
      custom_sources: JSON.parse(JSON.stringify(store.customSources)),
      custom_targets: JSON.parse(JSON.stringify(store.customTargets)),
      simple_targets: JSON.parse(JSON.stringify(store.simpleTargets)),
      template_cards: JSON.parse(JSON.stringify(store.templateCards)),
      advanced_target_cards: !!store.advancedTargets }, { no_reload: true, silent: true })
    store.liveSavedAt = new Date().toLocaleTimeString('zh-CN', { hour12: false })
  }, delay)
}

export async function addSender(key, uid) {
  const cur = String(store.cfg[key] || '').split(',').map(s => s.trim()).filter(Boolean)
  if (cur.includes(uid)) { toast('已在名单中'); return }
  cur.push(uid)
  await saveConfig({ [key]: cur.join(',') })
  await loadConfig()
}

export async function loadFriends(refresh) {
  store.friendsLoading = true
  store.friendsDetail = ''
  const d = await apiGet(refresh ? 'friends?refresh=1' : 'friends')
  store.friendsLoading = false
  if (d && d.detail) store.friendsDetail = d.detail
  store.friends = (d && d.friends) || []
  store.friendsLoadedAt = Date.now()
}

export async function loadSourceGroups(refresh) {
  store.sourceGroupsLoading = true
  const d = await apiGet(refresh ? 'source_groups?refresh=1' : 'source_groups')
  store.sourceGroupsLoading = false
  store.sourceGroups = (d && d.groups) || []
  store.sourceGroupsLoadedAt = Date.now()
}

export async function loadUmOs() {
  const d = await apiGet('umos')
  store.umos = (d && d.umos) || []
}

export async function followFriend(f) {
  if (!f || !f.uid || !f.sec_uid) { toast('缺少 uid/sec_uid'); return false }
  const d = await apiPostBody('follow', { uid: f.uid, sec_uid: f.sec_uid, action: 1 })
  if (d.ok) { toast(d.detail || '已关注'); return true }
  toast(d.detail || '关注失败'); return false
}

export async function importCookies(payload) {
  const d = await apiPostBody('import_cookies', payload)
  if (d.ok) { toast(d.detail || '登录态已导入'); return true }
  toast(d.detail || '导入失败'); return false
}

export async function loadGroups(platformId) {
  store.groupsLoading = true
  store.groupsDetail = ''
  const q = platformId ? ('?platform_id=' + encodeURIComponent(platformId)) : ''
  const d = await apiGet('groups' + q)
  store.groupsLoading = false
  if (d && d.detail) store.groupsDetail = d.detail
  store.groups = (d && d.groups) || []
  store.groupsPlatform = platformId || ''
}

export async function loadPlatforms() {
  store.platformsLoading = true
  store.platformsDetail = ''
  const d = await apiGet('platforms')
  store.platformsLoading = false
  if (d && d.detail) store.platformsDetail = d.detail
  store.platforms = (d && d.platforms) || []
}

export function pill(k, cls, v) {
  return `<span class="pill"><span class="dot dot-${cls}"></span>${esc(k)}：${v}</span>`
}
export function stat(k, cls, v) {
  return `<div class="stat"><div class="k"><span class="dot dot-${cls}"></span>${esc(k)}</div><div class="v">${v}</div></div>`
}
export function listItems(arr, renderer) { return arr.length ? arr.map(renderer).join('') : '<li class="empty">暂无</li>' }

<script setup>
// 记录页：搬运记录 / 最近私信 / 接收状态 / 运行日志。
import { computed, ref } from 'vue'
import { store, RECEIVER_STATES, typeName, fmtTs, fmtRel, umoText, apiPost, toast, ICONS } from '../../composables/store.js'
import { refreshStatus, refreshRecords, refreshSenders, refreshLogs, triggerRecovery } from '../../composables/actions.js'

const q = ref('')
const logQ = ref('')
const level = ref('ALL')
const recovering = ref(false)
const refreshing = ref(false)

const mode = computed({
  get: () => store.recordsTab,
  set: v => { store.recordsTab = v }
})
const filter = computed({
  get: () => store.recordsFilter || 'all',
  set: v => { store.recordsFilter = v }
})

const records = computed(() => store.records || [])
const senders = computed(() => store.senders || [])
const logs = computed(() => store.logs || [])
const recv = computed(() => store.receiver || {})
const sync = computed(() => store.recovery || recv.value.sync || {})
const recvSt = computed(() => RECEIVER_STATES[recv.value.state] || RECEIVER_STATES.idle)
const n = v => Number(v || 0)

const okCount = computed(() => records.value.filter(x => x.ok).length)
const failCount = computed(() => records.value.filter(x => !x.ok).length)

const filteredRecords = computed(() => {
  const s = q.value.trim().toLowerCase()
  return records.value.filter(x => {
    if (filter.value === 'ok' && !x.ok) return false
    if (filter.value === 'fail' && x.ok) return false
    if (!s) return true
    return [x.peer, x.target, typeName(x.type), x.error].some(v => String(v || '').toLowerCase().includes(s))
  })
})
const filteredSenders = computed(() => {
  const s = q.value.trim().toLowerCase()
  if (!s) return senders.value
  return senders.value.filter(x => [x.peer_id, x.peer_name, typeName(x.type), x.text].some(v => String(v || '').toLowerCase().includes(s)))
})

const recvStats = computed(() => {
  const r = recv.value
  return [
    { k: '收到私信', v: n(r.messages), s: '实时收到的消息数' },
    { k: '重复已过滤', v: n(r.duplicates), s: '同一条只转发一次' },
    { k: '接收异常', v: n(r.decode_errors), s: '自动忽略，不影响接收' },
    { k: '断线重连', v: n(r.reconnects), s: r.attempt ? '正在重试第 ' + r.attempt + ' 次' : '断开后会自动重连' }
  ]
})
const recvConfigRows = computed(() => {
  const c = store.cfg || {}
  return [
    ['断线后自动补拉', c.frontier_recover_enabled === false ? '关闭' : '开启'],
    ['检查最近多少个聊天', c.frontier_recover_conversations ?? 50],
    ['每个聊天补拉多少条', c.frontier_recover_messages ?? 50]
  ]
})
const recentLogs = computed(() => {
  const re = /私信|接收|补拉|登录|断开|重连|连接|失败|消息/i
  return logs.value.filter(l => re.test(String(l.msg || ''))).slice(0, 20)
})

const LEVELS = [['ALL', '全部'], ['INFO', '普通'], ['WARNING', '警告'], ['ERROR', '错误'], ['DEBUG', '调试']]
const levelCounts = computed(() => {
  const c = { ALL: logs.value.length, DEBUG: 0, INFO: 0, WARNING: 0, ERROR: 0 }
  logs.value.forEach(l => {
    const k = String(l.level || '').toUpperCase()
    if (k in c) c[k] += 1
  })
  return c
})
const filteredLogs = computed(() => {
  const s = logQ.value.trim().toLowerCase()
  return logs.value.filter(l => {
    const lv = String(l.level || '').toUpperCase()
    if (level.value !== 'ALL' && lv !== level.value) return false
    if (s && !String(l.msg || '').toLowerCase().includes(s)) return false
    return true
  })
})
const lvlText = l => ({ error: '错误', warning: '警告', debug: '调试' }[String(l.level || '').toLowerCase()] || '普通')
const lvlClass = l => ({ error: 'lv-error', warning: 'lv-warn', debug: 'lv-debug' }[String(l.level || '').toLowerCase()] || 'lv-info')

async function onRefresh() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    if (mode.value === 'receiver') await refreshStatus()
    else if (mode.value === 'senders') await refreshSenders()
    else if (mode.value === 'logs') await refreshLogs()
    else await refreshRecords()
    toast('已刷新')
  } finally { refreshing.value = false }
}
async function onRecover() {
  if (recovering.value) return
  recovering.value = true
  try { await triggerRecovery() } finally { recovering.value = false }
}
async function clearRecords() {
  if (!window.confirm('确定清空全部搬运记录吗？')) return
  const d = await apiPost('records/clear')
  toast((d && d.detail) || '已清空')
  await refreshRecords()
}
async function clearLogs() {
  if (!window.confirm('确定清空全部日志吗？')) return
  const d = await apiPost('logs/clear')
  toast((d && d.detail) || '已清空')
  await refreshLogs()
}
async function copyLogs() {
  const text = filteredLogs.value.map(l => `${fmtTs(l.ts)} [${lvlText(l)}] ${l.msg}`).join('\n')
  if (!text) { toast('暂无日志可复制'); return }
  try {
    await navigator.clipboard.writeText(text)
    toast('已复制当前筛选的日志')
  } catch (_) {
    toast('复制失败，请手动选择文本')
  }
}
</script>

<template>
  <section class="stack">
    <div class="page-head">
      <div>
        <h1>记录</h1>
        <p>每条私信搬到了哪里、接收是否正常、插件最近做了什么。</p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" :disabled="refreshing" @click="onRefresh">
          <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.refresh"/></svg>
          {{ refreshing ? '刷新中…' : '刷新' }}
        </button>
      </div>
    </div>

    <div class="subtabs">
      <button class="subtab" :class="{ on: mode === 'records' }" type="button" @click="mode = 'records'">
        搬运记录 <span class="seg-count">{{ records.length }}</span>
      </button>
      <button class="subtab" :class="{ on: mode === 'senders' }" type="button" @click="mode = 'senders'">
        最近私信 <span class="seg-count">{{ senders.length }}</span>
      </button>
      <button class="subtab" :class="{ on: mode === 'receiver' }" type="button" @click="mode = 'receiver'">
        <span class="dot" :class="'dot-' + recvSt[0]"></span>接收状态
      </button>
      <button class="subtab" :class="{ on: mode === 'logs' }" type="button" @click="mode = 'logs'">
        运行日志 <span class="seg-count">{{ logs.length }}</span>
      </button>
    </div>

    <!-- 搬运记录 -->
    <template v-if="mode === 'records'">
      <div class="toolbar">
        <div class="seg">
          <button type="button" :class="{ on: filter === 'all' }" @click="filter = 'all'">全部 <span class="seg-count">{{ records.length }}</span></button>
          <button type="button" :class="{ on: filter === 'ok' }" @click="filter = 'ok'">成功 <span class="seg-count">{{ okCount }}</span></button>
          <button type="button" :class="{ on: filter === 'fail' }" @click="filter = 'fail'">失败 <span class="seg-count">{{ failCount }}</span></button>
        </div>
        <div class="search">
          <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path :d="ICONS.search"/></svg>
          <input v-model="q" class="input" type="search" placeholder="搜索来源 / 目标 / 错误…">
        </div>
        <div class="toolbar-actions">
          <span class="muted small">等待重试 {{ store.status.failed_cache || 0 }} 条</span>
          <button class="btn sm danger" type="button" @click="clearRecords">清空记录</button>
        </div>
      </div>

      <div class="card">
        <div class="card-b" style="padding-top:14px">
          <div class="feed">
            <div v-for="x in filteredRecords" :key="x.ts + x.peer + x.target" class="feed-item">
              <span class="avatar" :class="{ ink: x.ok }">{{ (x.peer || '抖').slice(0, 1) }}</span>
              <div class="feed-main">
                <div class="feed-title">
                  <strong>{{ x.peer || '未知来源' }}</strong>
                  <span class="pill">{{ typeName(x.type) }}</span>
                  <span class="to">→</span>
                  <span class="pill pill-qq">{{ umoText(x.target) }}</span>
                </div>
                <div class="feed-sub" :class="{ bad: !!x.error }">{{ fmtTs(x.ts) }}<template v-if="x.error"> · {{ x.error }}</template></div>
              </div>
              <div class="feed-side">
                <span class="pill" :class="x.ok ? 'pill-ok' : 'pill-bad'">{{ x.ok ? '成功' : '失败' }}</span>
              </div>
            </div>
            <div v-if="!filteredRecords.length" class="empty">暂无匹配的搬运记录</div>
          </div>
        </div>
      </div>
    </template>

    <!-- 最近私信 -->
    <template v-if="mode === 'senders'">
      <div class="toolbar">
        <div class="search">
          <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path :d="ICONS.search"/></svg>
          <input v-model="q" class="input" type="search" placeholder="搜索发送者 / 内容…">
        </div>
        <div class="toolbar-actions"><span class="muted small">{{ filteredSenders.length }} 条</span></div>
      </div>
      <div class="card">
        <div class="card-b" style="padding-top:14px">
          <div class="feed">
            <div v-for="s in filteredSenders" :key="s.peer_id + s.ts" class="feed-item">
              <span class="avatar">{{ (s.peer_name || '用').slice(0, 1) }}</span>
              <div class="feed-main">
                <div class="feed-title">
                  <strong>{{ s.peer_name || ('用户 ' + s.peer_id) }}</strong>
                  <span class="pill">{{ typeName(s.type) }}</span>
                </div>
                <div class="feed-sub">{{ fmtTs(s.ts) }}<template v-if="s.text"> · {{ s.text }}</template></div>
              </div>
              <div class="feed-side">{{ fmtRel(s.ts) }}</div>
            </div>
            <div v-if="!filteredSenders.length" class="empty">暂无匹配的私信</div>
          </div>
        </div>
      </div>
    </template>

    <!-- 接收状态 -->
    <template v-if="mode === 'receiver'">
      <div class="card">
        <div class="card-b">
          <div class="receiver-banner">
            <span class="big-dot" :style="{ background: 'var(--' + (recvSt[0] === 'ok' ? 'ok' : (recvSt[0] === 'bad' ? 'bad' : (recvSt[0] === 'warn' ? 'warn' : 'text-3'))) + ')' }"></span>
            <div>
              <h2>{{ recvSt[1] }}</h2>
              <p>{{ recvSt[2] }}</p>
            </div>
            <span class="spacer"></span>
            <span class="muted small">最近收到消息：{{ recv.last_frame_ts ? fmtRel(recv.last_frame_ts) : '暂无' }}</span>
            <button class="btn primary" type="button" :disabled="recovering" @click="onRecover">
              <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.bolt"/></svg>
              {{ recovering ? '补拉中…' : '立即补拉' }}
            </button>
          </div>
          <div v-if="recv.last_error" class="alert bad" style="margin-top:14px">最近一次异常：{{ recv.last_error }}</div>
        </div>
      </div>

      <div class="stat-row">
        <div v-for="s in recvStats" :key="s.k" class="stat-cell">
          <div class="k">{{ s.k }}</div>
          <div class="v">{{ s.v }}</div>
          <div class="s">{{ s.s }}</div>
        </div>
      </div>

      <div class="grid2">
        <div class="card">
          <div class="card-h">
            <div class="card-title">断线补拉</div>
            <span class="pill" :class="sync.in_progress ? 'pill-warn' : (sync.seeded ? 'pill-ok' : '')">
              {{ sync.in_progress ? '补拉中' : (sync.seeded ? '已就绪' : '尚未就绪') }}
            </span>
          </div>
          <div class="card-b">
            <div class="kv">
              <div class="kv-row"><span>已记录的聊天</span><strong>{{ n(sync.checkpoints) }} 个</strong></div>
              <div class="kv-row"><span>累计补回消息</span><strong>{{ n(sync.recovered_messages) }} 条（{{ n(sync.recovered_threads) }} 个聊天）</strong></div>
              <div class="kv-row"><span>上次补拉</span><strong>{{ sync.last_recover_ts ? fmtTs(sync.last_recover_ts) : '还没有补拉过' }}</strong></div>
              <div class="kv-row"><span>补拉失败</span><strong>{{ n(sync.recover_failures) }} 次</strong></div>
            </div>
            <p class="hint" style="margin-top:12px">
              首次连接时会记下每个聊天看到哪里；之后如果连接断了，重新连上会自动补回漏掉的私信。补回的历史消息只记录，不会再转发，避免刷屏。
            </p>
            <div v-if="sync.last_error" class="alert bad" style="margin-top:10px">{{ sync.last_error }}</div>
          </div>
        </div>

        <div class="card">
          <div class="card-h">
            <div class="card-title">接收设置</div>
            <button class="btn sm ghost" type="button" @click="store.tab = 'settings'">去修改</button>
          </div>
          <div class="card-b">
            <div class="kv">
              <div v-for="[k, v] in recvConfigRows" :key="k" class="kv-row"><span>{{ k }}</span><strong>{{ v }}</strong></div>
              <div class="kv-row"><span>上次连接</span><strong>{{ recv.last_open_ts ? fmtTs(recv.last_open_ts) : '—' }}</strong></div>
            </div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-h">
          <div class="card-title">最近接收日志</div>
          <button class="btn sm ghost" type="button" @click="mode = 'logs'">查看全部日志</button>
        </div>
        <div class="card-b" style="padding:12px 0 0">
          <div class="log-view" style="border-radius:0 0 var(--r-lg) var(--r-lg)">
            <div v-for="(l, i) in recentLogs" :key="i" class="log-line" :class="lvlClass(l)">
              <span class="log-time">{{ fmtTs(l.ts) }}</span>
              <span class="log-lv">{{ lvlText(l) }}</span>
              <span class="log-msg">{{ l.msg }}</span>
            </div>
            <div v-if="!recentLogs.length" class="empty">暂无接收相关日志</div>
          </div>
        </div>
      </div>
    </template>

    <!-- 运行日志 -->
    <template v-if="mode === 'logs'">
      <div class="toolbar">
        <div class="seg">
          <button v-for="[lv, label] in LEVELS" :key="lv" type="button" :class="{ on: level === lv }" @click="level = lv">
            {{ label }} <span class="seg-count">{{ levelCounts[lv] || 0 }}</span>
          </button>
        </div>
        <div class="search">
          <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path :d="ICONS.search"/></svg>
          <input v-model="logQ" class="input" type="search" placeholder="搜索日志内容…">
        </div>
        <div class="toolbar-actions">
          <button class="btn sm" type="button" @click="copyLogs">复制</button>
          <button class="btn sm danger" type="button" @click="clearLogs">清空</button>
        </div>
      </div>
      <div class="card" style="overflow:hidden">
        <div class="card-h">
          <div class="card-title">运行日志</div>
          <span class="muted small">{{ filteredLogs.length }} / {{ logs.length }} 条</span>
        </div>
        <div class="log-view">
          <div v-for="(l, i) in filteredLogs" :key="i" class="log-line" :class="lvlClass(l)">
            <span class="log-time">{{ fmtTs(l.ts) }}</span>
            <span class="log-lv">{{ lvlText(l) }}</span>
            <span class="log-msg">{{ l.msg }}</span>
          </div>
          <div v-if="!filteredLogs.length" class="empty">暂无匹配的日志</div>
        </div>
      </div>
    </template>
  </section>
</template>

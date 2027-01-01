<script setup>
import { computed, ref } from 'vue'
import { store, RECEIVER_STATES, fmtTs, fmtRel, ICONS } from '../../composables/store.js'
import { refreshStatus, triggerRecovery } from '../../composables/actions.js'

const recv = computed(() => store.receiver || {})
const sync = computed(() => store.recovery || recv.value.sync || {})
const stateMeta = computed(() => RECEIVER_STATES[recv.value.state] || RECEIVER_STATES.idle)
const recovering = ref(false)
const refreshing = ref(false)

const n = v => Number(v || 0)
const stats = computed(() => {
  const r = recv.value
  return [
    { label: '收到私信', value: n(r.messages), sub: '实时收到的消息数', tone: 'ok' },
    { label: '重复已过滤', value: n(r.duplicates), sub: '同一条只转发一次', tone: n(r.duplicates) ? 'warn' : 'neutral' },
    { label: '接收异常', value: n(r.decode_errors), sub: '自动忽略，不影响接收', tone: n(r.decode_errors) ? 'bad' : 'neutral' },
    { label: '断线重连', value: n(r.reconnects), sub: r.attempt ? '正在重试第 ' + r.attempt + ' 次' : '断开后会自动重连', tone: n(r.reconnects) ? 'warn' : 'neutral' }
  ]
})

const configRows = computed(() => {
  const c = store.cfg || {}
  return [
    ['断线后自动补拉', c.frontier_recover_enabled === false ? '关闭' : '开启'],
    ['检查最近多少个聊天', c.frontier_recover_conversations ?? 50],
    ['每个聊天补拉多少条', c.frontier_recover_messages ?? 50]
  ]
})

const recentLogs = computed(() => {
  const re = /私信|接收|补拉|登录|断开|重连|连接|失败|失败|消息/i
  return (store.logs || []).filter(l => re.test(String(l.msg || ''))).slice(0, 20)
})
const lvlText = l => ({ error: '错误', warning: '警告', debug: '调试' }[String(l.level || '').toLowerCase()] || '普通')
const lvlClass = l => ({ error: 'lv-error', warning: 'lv-warn', debug: 'lv-debug' }[String(l.level || '').toLowerCase()] || 'lv-info')

async function onRefresh() {
  if (refreshing.value) return
  refreshing.value = true
  try { await refreshStatus() } finally { refreshing.value = false }
}
async function onRecover() {
  if (recovering.value) return
  recovering.value = true
  try { await triggerRecovery() } finally { recovering.value = false }
}
</script>

<template>
  <section class="stack">
    <div class="card">
      <div class="card-b" style="display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap">
        <div class="row" style="gap:12px">
          <span class="dot" :class="'dot-' + stateMeta[0]" style="width:14px;height:14px"></span>
          <div>
            <div style="font-size:18px;font-weight:700">{{ stateMeta[1] }}</div>
            <div class="muted">{{ stateMeta[2] }}</div>
          </div>
        </div>
        <div class="row wrap">
          <span class="muted">最近收到消息：{{ recv.last_frame_ts ? fmtRel(recv.last_frame_ts) : '暂无' }}</span>
          <button class="btn primary" type="button" :disabled="recovering" @click="onRecover">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.bolt"/></svg>
            {{ recovering ? '补拉中…' : '立即补拉' }}
          </button>
          <button class="btn" type="button" :disabled="refreshing" @click="onRefresh">刷新</button>
        </div>
      </div>
      <div v-if="recv.last_error" class="card-b" style="padding-top:0">
        <div class="alert bad">最近一次异常：{{ recv.last_error }}</div>
      </div>
    </div>

    <div class="grid4">
      <div v-for="s in stats" :key="s.label" class="card stat">
        <div class="stat-label">{{ s.label }}</div>
        <div class="stat-value">{{ s.value }}</div>
        <div class="stat-sub">{{ s.sub }}</div>
      </div>
    </div>

    <div class="grid2">
      <div class="card">
        <div class="card-h">
          <div class="card-title">断线补拉</div>
          <span class="badge" :class="sync.in_progress ? 'badge-warn' : (sync.seeded ? 'badge-ok' : 'badge')">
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
          <p class="hint" style="margin:12px 0 0">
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
            <div v-for="[k, v] in configRows" :key="k" class="kv-row"><span>{{ k }}</span><strong>{{ v }}</strong></div>
            <div class="kv-row"><span>上次连接</span><strong>{{ recv.last_open_ts ? fmtTs(recv.last_open_ts) : '—' }}</strong></div>
          </div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-h">
        <div class="card-title">最近接收日志</div>
        <button class="btn sm ghost" type="button" @click="store.tab = 'logs'">查看全部日志</button>
      </div>
      <div class="log-view">
        <div v-for="(l, i) in recentLogs" :key="i" class="log-line" :class="lvlClass(l)">
          <span class="log-time">{{ fmtTs(l.ts) }}</span>
          <span class="log-lv">{{ lvlText(l) }}</span>
          <span class="log-msg">{{ l.msg }}</span>
        </div>
        <div v-if="!recentLogs.length" class="empty">暂无接收相关日志</div>
      </div>
    </div>
  </section>
</template>

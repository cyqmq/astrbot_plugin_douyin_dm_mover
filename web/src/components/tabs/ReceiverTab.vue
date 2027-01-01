<script setup>
import { computed, ref } from 'vue'
import {
  store, RECEIVER_STATES, fmtTs, fmtRel, ICONS
} from '../../composables/store.js'
import { refreshStatus, triggerRecovery } from '../../composables/actions.js'

const recv = computed(() => store.receiver || {})
const sync = computed(() => store.recovery || recv.value.sync || {})
const stateMeta = computed(() => RECEIVER_STATES[recv.value.state] || RECEIVER_STATES.idle)
const recovering = ref(false)
const refreshing = ref(false)

const n = v => Number(v || 0)
const metrics = computed(() => {
  const r = recv.value
  return [
    { label: '总帧数', value: n(r.frames_total), sub: 'frames_total', tone: 'neutral' },
    { label: '已解码', value: n(r.frames_decoded), sub: 'frames_decoded', tone: 'neutral' },
    { label: '消息数', value: n(r.messages), sub: '实时推送解析成功', tone: 'ok' },
    { label: 'ACK 回执', value: n(r.acks_sent), sub: 'QoS 确认帧', tone: 'ok' },
    { label: '游标控制帧', value: n(r.control_frames), sub: 'frame_type 16 / 32', tone: 'neutral' },
    { label: '去重丢弃', value: n(r.duplicates), sub: 'QoS2 游标去重', tone: n(r.duplicates) ? 'warn' : 'neutral' },
    { label: '解码错误', value: n(r.decode_errors), sub: '单帧失败不中断', tone: n(r.decode_errors) ? 'bad' : 'neutral' },
    { label: '重连次数', value: n(r.reconnects), sub: r.attempt ? `当前退避第 ${r.attempt} 次` : '指数退避 1s→30s', tone: n(r.reconnects) ? 'warn' : 'neutral' }
  ]
})

const cursor = computed(() => recv.value.cursors || {})
const syncCards = computed(() => {
  const s = sync.value
  return [
    { label: 'Checkpoint 会话', value: n(s.checkpoints), sub: s.persisted ? '已持久化' : '仅内存' },
    { label: '补拉执行', value: n(s.recover_runs), sub: `失败 ${n(s.recover_failures)} 次` },
    { label: '累计补拉消息', value: n(s.recovered_messages), sub: `涉及 ${n(s.recovered_threads)} 个会话` },
    { label: '最近补拉', value: n(s.last_recovered), sub: s.last_recover_ts ? fmtRel(s.last_recover_ts) : '尚未补拉' }
  ]
})

const frontierConfig = computed(() => {
  const c = store.cfg || {}
  return [
    ['断线自动补拉', c.frontier_recover_enabled ? '开启' : '关闭'],
    ['补拉会话数', c.frontier_recover_conversations ?? 50],
    ['每会话补拉条数', c.frontier_recover_messages ?? 50],
    ['HTTP 超时', (c.frontier_http_timeout ?? 20) + ' 秒'],
    ['游标持久化', c.frontier_cursor_persist === false ? '关闭' : '开启'],
    ['心跳间隔', (c.frontier_heartbeat_seconds ?? 15) + ' 秒']
  ]
})

const filteredLogs = computed(() => {
  const re = /frontier|补拉|checkpoint|接收|连接|receiver|websocket|登录态|同步/i
  return (store.logs || []).filter(l => re.test(String(l.msg || ''))).slice(0, 40)
})
const lvlClass = l => l.level === 'error' ? 'lv-error' : (l.level === 'warning' ? 'lv-warn' : 'lv-info')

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
  <section class="page-stack receiver-page">
    <div class="panel receiver-hero" :class="'hero-' + stateMeta[0]">
      <div class="receiver-hero-main">
        <div class="receiver-state-row">
          <span class="receiver-pulse" :class="'pulse-' + stateMeta[0]">
            <span class="dot" :class="'dot-' + stateMeta[0]"></span>
          </span>
          <div>
            <div class="receiver-state-label">{{ stateMeta[1] }}</div>
            <div class="receiver-state-sub">{{ stateMeta[2] }}</div>
          </div>
        </div>
        <div class="receiver-proto">
          <span class="badge badge-accent">Desktop Frontier</span>
          <span class="badge badge-idle">pbbp2</span>
          <span class="badge badge-idle">LZ4</span>
          <span class="badge badge-idle">QoS2 Cursor</span>
        </div>
        <div class="receiver-endpoint">
          <span class="muted">WebSocket</span>
          <code>{{ recv.url || 'wss://frontier100-normal.zijieapi.com/ws/v2' }}</code>
        </div>
        <div v-if="recv.last_error" class="receiver-error">
          <strong>最近错误</strong>
          <span>{{ recv.last_error }}</span>
        </div>
      </div>
      <div class="receiver-hero-side">
        <div class="receiver-side-row"><span class="muted">最近连接</span><strong>{{ fmtRel(recv.last_open_ts) }}</strong></div>
        <div class="receiver-side-row"><span class="muted">最近断开</span><strong>{{ fmtRel(recv.last_close_ts) }}</strong></div>
        <div class="receiver-side-row"><span class="muted">最近帧</span><strong>{{ fmtRel(recv.last_frame_ts) }}</strong></div>
        <div class="receiver-side-row"><span class="muted">关闭码</span><strong>{{ recv.close_code ?? '—' }}</strong></div>
        <div class="receiver-hero-actions">
          <button class="primary" type="button" :disabled="recovering" @click="onRecover">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.bolt"/></svg>
            {{ recovering ? '补拉中…' : '立即补拉' }}
          </button>
          <button type="button" :disabled="refreshing" @click="onRefresh">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.refresh"/></svg>
            刷新
          </button>
        </div>
      </div>
    </div>

    <div class="metric-grid metric-grid-4">
      <div v-for="m in metrics" :key="m.label" class="metric-card" :class="'tone-' + m.tone">
        <div class="metric-label">{{ m.label }}</div>
        <div class="metric-value">{{ m.value }}</div>
        <div class="metric-sub">{{ m.sub }}</div>
      </div>
    </div>

    <div class="grid2">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title"><span class="panel-dot"></span><h2>连接与游标</h2></div>
          <span class="muted">Frontier 会话</span>
        </div>
        <div class="kv-list">
          <div class="kv-row"><span>协议</span><strong>{{ recv.protocol || 'desktop_frontier' }}</strong></div>
          <div class="kv-row"><span>已连接</span><strong>{{ recv.connected ? '是' : '否' }}</strong></div>
          <div class="kv-row"><span>已建立过连接</span><strong>{{ recv.opened ? '是' : '否' }}</strong></div>
          <div class="kv-row"><span>文本帧</span><strong>{{ n(recv.text_frames) }}</strong></div>
          <div class="kv-row"><span>游标文件</span><strong>{{ cursor.file_name || '—' }}</strong></div>
          <div class="kv-row"><span>游标数量</span><strong>{{ n(cursor.count) }}</strong></div>
          <div class="kv-row"><span>游标持久化</span><strong>{{ cursor.persisted ? '已开启' : '未开启' }}</strong></div>
          <div class="kv-row"><span>关闭原因</span><strong>{{ recv.close_reason || '—' }}</strong></div>
          <div class="kv-row"><span>最近连接时间</span><strong>{{ fmtTs(recv.last_open_ts) }}</strong></div>
          <div class="kv-row"><span>最近帧时间</span><strong>{{ fmtTs(recv.last_frame_ts) }}</strong></div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="panel-title"><span class="panel-dot"></span><h2>断线补拉</h2></div>
          <span class="badge" :class="sync.in_progress ? 'badge-warn' : (sync.seeded ? 'badge-ok' : 'badge-idle')">
            {{ sync.in_progress ? '进行中' : (sync.seeded ? '已初始化' : '未初始化') }}
          </span>
        </div>
        <div class="sync-cards">
          <div v-for="c in syncCards" :key="c.label" class="sync-card">
            <div class="sync-label">{{ c.label }}</div>
            <div class="sync-value">{{ c.value }}</div>
            <div class="sync-sub">{{ c.sub }}</div>
          </div>
        </div>
        <div class="sync-meta">
          <div class="kv-row"><span>自动补拉</span><strong>{{ sync.recover_enabled === false ? '关闭' : '开启' }}</strong></div>
          <div class="kv-row"><span>检查会话数 / 每会话条数</span><strong>{{ sync.recover_conversations ?? '—' }} / {{ sync.recover_messages ?? '—' }}</strong></div>
          <div class="kv-row"><span>首次初始化</span><strong>{{ fmtTs(sync.last_seed_ts) }}</strong></div>
          <div class="kv-row"><span>最近补拉</span><strong>{{ fmtTs(sync.last_recover_ts) }}</strong></div>
          <div class="kv-row"><span>最近同步</span><strong>{{ fmtTs(sync.last_sync_ts) }}</strong></div>
          <div class="kv-row"><span>补拉批次数</span><strong>{{ n(sync.recover_batches) }}</strong></div>
        </div>
        <div v-if="sync.last_error" class="inline-alert">{{ sync.last_error }}</div>
        <p class="hint-note">
          首次连接会用 <code>cmd=203</code> 初始化各会话 checkpoint；断线重连后用 <code>cmd=301</code> 拉取遗漏历史，
          通过独立批处理回调交付，<strong>不会触发实时路由转发</strong>。
        </p>
      </div>
    </div>

    <div class="grid2">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title"><span class="panel-dot"></span><h2>接收配置</h2></div>
          <button class="mini ghost" type="button" @click="store.tab = 'settings'">前往设置</button>
        </div>
        <div class="kv-list">
          <div v-for="[k, v] in frontierConfig" :key="k" class="kv-row"><span>{{ k }}</span><strong>{{ v }}</strong></div>
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="panel-title"><span class="panel-dot"></span><h2>接收链路日志</h2></div>
          <button class="mini ghost" type="button" @click="store.tab = 'logs'">全部日志</button>
        </div>
        <div class="recv-logs">
          <div v-for="(l, i) in filteredLogs" :key="i" class="recv-log-line" :class="lvlClass(l)">
            <span class="recv-log-time">{{ fmtTs(l.ts) }}</span>
            <span class="recv-log-lv">{{ l.level }}</span>
            <span class="recv-log-msg">{{ l.msg }}</span>
          </div>
          <div v-if="!filteredLogs.length" class="empty">暂无接收链路日志</div>
        </div>
      </div>
    </div>
  </section>
</template>

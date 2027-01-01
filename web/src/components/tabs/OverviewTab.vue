<script setup>
import { computed, ref } from 'vue'
import {
  store, ST_MAP, RECEIVER_STATES, typeName, fmtTs, fmtRel, ICONS
} from '../../composables/store.js'
import { triggerRecovery } from '../../composables/actions.js'

const st = computed(() => store.status || {})
const recv = computed(() => store.receiver || {})
const sync = computed(() => store.recovery || recv.value.sync || {})
const authSt = computed(() => ST_MAP[st.value.auth_state || 'idle'] || ST_MAP.idle)
const recvSt = computed(() => RECEIVER_STATES[recv.value.state] || RECEIVER_STATES.idle)
const recovering = ref(false)

const BACKEND_NAMES = {
  alemonjs: '@alemonjs/douyin（imdesktop 扫码）',
  alemonjs_www: 'www 扫码（自动产票）',
  alemonjs_node: 'Node 桥接',
  douyin_spider: '旧 vendored'
}
const backendName = computed(() => {
  const active = st.value.login_backend_active || st.value.login_backend || ''
  return BACKEND_NAMES[active] || active || '（未知）'
})
const backendMismatch = computed(() =>
  !!(st.value.login_backend_active && st.value.login_backend && st.value.login_backend_active !== st.value.login_backend)
)

const statCards = computed(() => [
  {
    label: '登录账号',
    value: st.value.self_uid ? String(st.value.self_uid) : '未登录',
    sub: backendName.value,
    cls: authSt.value[0],
    hint: backendMismatch.value ? '配置未生效，需重载插件' : (store.profile.nickname || '')
  },
  {
    label: '接收通道',
    value: recvSt.value[1],
    sub: 'Desktop Frontier · pbbp2',
    cls: recvSt.value[0],
    hint: recv.value.reconnects ? `已重连 ${recv.value.reconnects} 次` : '实时推送'
  },
  {
    label: '转发路由',
    value: (st.value.routes || 0) + ' 条',
    sub: store.templateCards.length + ' 张模板卡',
    cls: (st.value.routes || 0) > 0 ? 'ok' : 'idle',
    hint: st.value.default_target_group || '未设置默认目标群'
  },
  {
    label: '搬运记录',
    value: String(st.value.records_count || 0),
    sub: (st.value.senders_count || 0) + ' 位发信者',
    cls: st.value.failed_cache ? 'warn' : 'ok',
    hint: st.value.failed_cache ? `${st.value.failed_cache} 条失败缓存` : '无失败缓存'
  }
])

const pipeline = computed(() => {
  const r = recv.value
  const s = sync.value
  return [
    {
      key: 'recv',
      title: 'Frontier 接收',
      sub: r.connected ? 'WebSocket 在线' : (recvSt.value[1] || '未连接'),
      cls: r.connected ? 'ok' : recvSt.value[0],
      tab: 'receiver'
    },
    {
      key: 'route',
      title: '路由匹配',
      sub: `${st.value.routes || 0} 条路由`,
      cls: (st.value.routes || 0) > 0 ? 'ok' : 'idle',
      tab: 'routes'
    },
    {
      key: 'card',
      title: '模板卡渲染',
      sub: `${store.templateCards.length} 张模板卡`,
      cls: store.templateCards.length ? 'ok' : 'idle',
      tab: 'cards_test'
    },
    {
      key: 'sync',
      title: '游标 / 补拉',
      sub: s.seeded ? `已同步 ${s.checkpoints || 0} 个会话` : '等待首次初始化',
      cls: s.in_progress ? 'warn' : (s.seeded ? 'ok' : 'idle'),
      tab: 'receiver'
    }
  ]
})

const recentSenders = computed(() => (store.senders || []).slice(0, 6))
const recentRecords = computed(() => (store.records || []).slice(0, 6))

async function onRecover() {
  if (recovering.value) return
  recovering.value = true
  try { await triggerRecovery() } finally { recovering.value = false }
}
</script>

<template>
  <section class="page-stack overview">
    <div class="hero-card">
      <div class="hero-main">
        <div class="hero-eyebrow">
          <span class="dot" :class="'dot-' + authSt[0]"></span>
          {{ authSt[1] }} · {{ st.douyin_enabled ? '抖音来源已启用' : '抖音来源已停用' }}
        </div>
        <h2 class="hero-title">私信搬运控制台</h2>
        <p class="hero-desc">
          Desktop Frontier 实时接收抖音私信，经路由与模板卡渲染后投递到目标群聊。
          <template v-if="recv.connected">当前接收通道在线，最近一帧 {{ fmtRel(recv.last_frame_ts) }}。</template>
          <template v-else>接收通道当前为「{{ recvSt[1] }}」。</template>
        </p>
        <div class="hero-actions">
          <button class="primary" type="button" @click="store.modalOpen = true">
            {{ st.auth_state === 'ok' ? '账号与连接' : '扫码登录' }}
          </button>
          <button type="button" @click="store.tab = 'receiver'">接收通道详情</button>
          <button type="button" :disabled="recovering" @click="onRecover">
            {{ recovering ? '补拉中…' : '立即补拉' }}
          </button>
        </div>
      </div>
      <div class="hero-side">
        <div class="hero-orbit">
          <div class="orbit-ring"></div>
          <div class="orbit-core" :class="'core-' + recvSt[0]">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.receiver"/></svg>
          </div>
          <span class="orbit-label">Frontier</span>
        </div>
        <div class="hero-side-meta">
          <div><span class="muted">网关模式</span><strong>{{ st.gateway_mode || 'inprocess' }}</strong></div>
          <div><span class="muted">去重 / 限流</span><strong>{{ st.dedup ? '开' : '关' }} · {{ st.rate_limit_global ? '开' : '关' }}</strong></div>
          <div><span class="muted">MFA</span><strong>{{ st.mfa_mode || '—' }}</strong></div>
        </div>
      </div>
    </div>

    <div class="metric-grid">
      <div v-for="c in statCards" :key="c.label" class="metric-card">
        <div class="metric-top">
          <span class="metric-label"><span class="dot" :class="'dot-' + c.cls"></span>{{ c.label }}</span>
        </div>
        <div class="metric-value">{{ c.value }}</div>
        <div class="metric-sub">{{ c.sub }}</div>
        <div v-if="c.hint" class="metric-hint" :class="{ warn: c.hint.includes('未生效') }">{{ c.hint }}</div>
      </div>
    </div>

    <div class="panel pipeline-panel">
      <div class="panel-head">
        <div class="panel-title"><span class="panel-dot"></span><h2>搬运链路</h2></div>
        <span class="muted">实时状态一览</span>
      </div>
      <div class="pipeline">
        <template v-for="(p, i) in pipeline" :key="p.key">
          <button class="pipe-node" type="button" @click="store.tab = p.tab">
            <span class="pipe-dot" :class="'dot-' + p.cls"></span>
            <span class="pipe-text">
              <strong>{{ p.title }}</strong>
              <small>{{ p.sub }}</small>
            </span>
          </button>
          <span v-if="i < pipeline.length - 1" class="pipe-arrow">→</span>
        </template>
      </div>
    </div>

    <div class="grid2 overview-lists">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title"><span class="panel-dot"></span><h2>最近发信者</h2></div>
          <button class="mini ghost" type="button" @click="store.tab = 'monitor'">查看全部</button>
        </div>
        <ul class="feed">
          <li v-for="s in recentSenders" :key="s.peer_id + s.ts">
            <div class="feed-avatar">{{ (s.peer_name || '用').slice(0, 1) }}</div>
            <div class="feed-main">
              <div class="feed-title">
                <strong>{{ s.peer_name || ('用户 ' + s.peer_id) }}</strong>
                <span class="badge badge-idle">{{ typeName(s.type) }}</span>
              </div>
              <div class="feed-sub">{{ fmtTs(s.ts) }}<template v-if="s.text"> · {{ s.text }}</template></div>
            </div>
          </li>
          <li v-if="!recentSenders.length" class="empty">暂无发信记录</li>
        </ul>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="panel-title"><span class="panel-dot"></span><h2>最近搬运</h2></div>
          <button class="mini ghost" type="button" @click="store.tab = 'monitor'">查看全部</button>
        </div>
        <ul class="feed">
          <li v-for="x in recentRecords" :key="x.ts + x.peer + x.target">
            <div class="feed-avatar" :class="x.ok ? 'av-ok' : 'av-bad'">{{ x.ok ? '✓' : '!' }}</div>
            <div class="feed-main">
              <div class="feed-title">
                <strong>{{ x.peer || '未知来源' }}</strong>
                <span class="badge" :class="x.ok ? 'badge-ok' : 'badge-bad'">{{ x.ok ? '成功' : '失败' }}</span>
              </div>
              <div class="feed-sub">{{ fmtTs(x.ts) }} · [{{ x.type }}] → {{ x.target || '未指定目标' }}<template v-if="x.error"> · {{ x.error }}</template></div>
            </div>
          </li>
          <li v-if="!recentRecords.length" class="empty">暂无搬运记录</li>
        </ul>
      </div>
    </div>
  </section>
</template>

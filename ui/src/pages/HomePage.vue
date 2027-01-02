<script setup>
// 首页：未登录时是三步引导；运行中是健康摘要 + 待处理事项 + 只读流程条 + 指标 + 最近动态。
import { computed, onMounted, ref, watch } from 'vue'
import { apiGet } from '../api.js'
import { fmtGap, fmtRelative } from '../shared.js'
import {
  goPage,
  ignorePending,
  notify,
  openDrawer,
  openLogin,
  refreshLive,
  retryAllPending,
  retryPending,
  store,
} from '../store.js'
import Icon from '../components/Icon.vue'
import PendingItem from '../components/PendingItem.vue'
import EventRow from '../components/EventRow.vue'

const events = ref([])
const busyId = ref('')
const retryingAll = ref(false)
const confirmAll = ref(false)
const refreshing = ref(false)
const openMetric = ref('')
const range = ref('today')
const now = ref(Date.now() / 1000)

const status = computed(() => store.status || {})
const acct = computed(() => status.value.account || {})
const recv = computed(() => status.value.receiver || {})
const queue = computed(() => status.value.queue || { pending: 0, failed: 0, ignored: 0, retrying: 0 })
const hb = computed(() => status.value.heartbeat || {})
const metrics = computed(() => status.value.metrics || { today: {}, total: {}, definitions: {}, day: '' })
const state = computed(() => acct.value.state || 'stopped')
const nickname = computed(() => String(acct.value.nickname || '').trim())
const isStopped = computed(() => state.value === 'stopped' || state.value === 'needs_login')
const pendingItems = computed(() => store.pending.items || [])
const retryableCount = computed(() => pendingItems.value.filter((it) => (it.actions || []).includes('retry')).length)

const health = computed(() => {
  const s = state.value
  if (s === 'logging_in') {
    return { tone: 'info', title: '正在登录抖音…', sub: '用抖音 App 扫码并在手机上确认，登录后自动开始接收消息。' }
  }
  if (s === 'reconnecting') {
    return { tone: 'warn', title: '正在重新连接抖音…', sub: '网络恢复后会自动继续搬运，不用手动操作。' }
  }
  if (recv.value.state === 'reconnecting') {
    return { tone: 'warn', title: '正在重新连接抖音…', sub: '暂时收不到新消息，恢复后会自动继续。' }
  }
  if (hb.value.worker_running === false) {
    return { tone: 'bad', title: '发送已暂停', sub: '发送线程没有在运行，消息会先留在队列里；可以到「账号与连接」里重新连接，或重载插件。' }
  }
  if (!store.rules.length) {
    return {
      tone: 'info',
      title: '已登录，还没有转发规则',
      sub: '添加一条规则，告诉它把哪些私信搬到哪个 QQ 群。',
      action: 'rules',
    }
  }
  return {
    tone: 'ok',
    title: '运行中，一切正常',
    sub: `${nickname.value ? `抖音账号「${nickname.value}」` : '抖音账号'}在线，接收正常。`,
  }
})

const healthMeta = computed(() => {
  const out = []
  out.push({ k: '抖音账号', v: nickname.value || '未登录' })
  out.push({ k: '消息接收', v: recv.value.state_text || '—' })
  if (recv.value.connected_at) out.push({ k: '连接了', v: fmtGap(now.value - recv.value.connected_at) })
  out.push({ k: '最近收到', v: recv.value.last_message_at ? fmtRelative(recv.value.last_message_at, now.value) : '还没有' })
  out.push({ k: '发送队列', v: `待发送 ${queue.value.pending || 0} · 等待重试 ${queue.value.retrying || 0}` })
  return out
})

// 流程条：消息级口径（条），四步数字能对得上：收到 = 跳过 + 命中；命中 = 今日结果 + 待出结果
const flowNodes = computed(() => {
  const t = metrics.value.today || {}
  const defs = metrics.value.definitions || {}
  const rules = store.rules || []
  const received = Number(t.received || 0)
  const skipped = Number(t.skipped || 0)
  const matched = Number(t.matched ?? Math.max(0, received - skipped))
  return [
    {
      key: 'in',
      icon: 'inbox',
      title: '抖音收到',
      unit: '条',
      value: received,
      sub: `跳过 ${skipped} 条\n重复 ${t.skipped_duplicate || 0} · 未命中 ${t.skipped_no_rule || 0} · 空内容 ${t.skipped_empty || 0}`,
      tip: defs.received || '',
    },
    {
      key: 'rule',
      icon: 'rules',
      title: '命中规则',
      unit: '条',
      value: matched,
      sub: rules.length
        ? `规则 ${rules.length} 条\n启用 ${rules.filter((r) => r.enabled).length} · 兜底 ${rules.filter((r) => r.fallback).length}`
        : '还没有规则',
      tip: '命中规则 = 收到 − 跳过；按规则从上到下匹配，都没命中就不转发。',
    },
    {
      key: 'tpl',
      icon: 'templates',
      title: '排版并排队',
      unit: '条',
      value: matched,
      sub: `模板 ${(store.templates || []).length} 个\n此刻待发送 ${queue.value.pending || 0} · 等待重试 ${queue.value.retrying || 0}`,
      tip: '每条命中规则的消息按模板排版后排队；长文字按换行拆成多条 QQ 消息。排队任务存在本地，重启也不会丢。',
    },
    {
      key: 'out',
      icon: 'bolt',
      title: '今日结果',
      unit: '条',
      value: matched,
      sub: `已送达 ${t.forwarded || 0} · 失败 ${t.failed || 0} · 媒体失败 ${t.media_failed || 0} · 部分成功 ${t.partial || 0}`,
      tip: defs.forwarded || '',
    },
  ]
})

// 对账：收到 = 跳过 + 已送达 + 部分成功 + 发送失败 + 媒体下载失败 + 待出结果
const reconcile = computed(() => {
  const t = metrics.value.today || {}
  const received = Number(t.received || 0)
  const skipped = Number(t.skipped || 0)
  const forwarded = Number(t.forwarded || 0)
  const partial = Number(t.partial || 0)
  const failed = Number(t.failed || 0)
  const mediaFailed = Number(t.media_failed || 0)
  const inFlight = Math.max(0, received - skipped - forwarded - partial - failed - mediaFailed)
  return {
    received,
    skipped,
    forwarded,
    partial,
    failed,
    mediaFailed,
    inFlight,
    recovered: Number(t.recovered || 0),
    abandoned: Number(t.abandoned || 0),
  }
})

// 待处理事项按类型计数：发送失败、媒体下载失败、登录失效分开显示
const pendingBreakdown = computed(() => {
  const counts = {}
  for (const it of pendingItems.value) {
    const label = String(it.type_text || '需要处理')
    counts[label] = (counts[label] || 0) + 1
  }
  return Object.entries(counts)
    .map(([label, n]) => `${label} ${n}`)
    .join(' · ')
})

const METRIC_ITEMS = [
  { key: 'received', label: '收到', tone: 'info' },
  { key: 'forwarded', label: '已送达', tone: 'ok' },
  { key: 'partial', label: '部分成功', tone: 'warn' },
  { key: 'failed', label: '发送失败', tone: 'bad', note: '只算今天新失败的' },
  { key: 'abandoned', label: '已放弃待处理', tone: 'warn', note: '此刻数量，不计入发送失败' },
  { key: 'media_failed', label: '媒体下载失败', tone: 'warn', note: '单列，不算在发送失败里' },
  { key: 'skipped', label: '已跳过', tone: 'muted' },
  { key: 'recovered', label: '断线补回', tone: 'warn', note: '仅记录，不转发' },
  { key: 'retrying', label: '等待重试', tone: 'muted', note: '此刻数量' },
]
const EXTRA_LABELS = {
  ignored: '已忽略',
  skipped_duplicate: '重复跳过',
  skipped_no_rule: '未命中规则',
  skipped_empty: '空内容',
}

const m = computed(() => (range.value === 'today' ? metrics.value.today : metrics.value.total) || {})
const defs = computed(() => metrics.value.definitions || {})

function defLabel(key) {
  const item = METRIC_ITEMS.find((x) => x.key === key)
  return item ? item.label : EXTRA_LABELS[key] || key
}

const metricDetail = computed(() => {
  const key = openMetric.value
  if (!key) return null
  const item = METRIC_ITEMS.find((x) => x.key === key)
  if (!item) return null
  const cur = m.value
  const rows = []
  if (key === 'skipped') {
    rows.push({ label: '重复消息（去重窗口内）', value: cur.skipped_duplicate || 0 })
    rows.push({ label: '没有规则命中', value: cur.skipped_no_rule || 0 })
    rows.push({ label: '没有可发送的内容', value: cur.skipped_empty || 0 })
  } else if (key === 'failed') {
    rows.push({ label: '其中已忽略（不再提醒，仍算失败）', value: cur.ignored || 0 })
    rows.push({ label: '已放弃、还没处理的（此刻在待处理里，不计入这里）', value: cur.abandoned || 0 })
  } else if (key === 'abandoned') {
    rows.push({ label: '此刻还留在首页「待处理事项」里的已放弃发送失败', value: cur.abandoned || 0 })
    rows.push({ label: '其中已忽略（不再提醒，不再出现在待处理里）', value: cur.ignored || 0 })
    rows.push({ label: '今天新失败并计入「发送失败」的消息', value: cur.failed || 0 })
  } else if (key === 'received') {
    rows.push({ label: '其中已跳过', value: cur.skipped || 0 })
    rows.push({ label: '其中已送达', value: cur.forwarded || 0 })
    rows.push({ label: '其中部分成功', value: cur.partial || 0 })
    rows.push({ label: '其中发送失败', value: cur.failed || 0 })
    rows.push({ label: '其中媒体下载失败', value: cur.media_failed || 0 })
    rows.push({ label: '断线补回（不计入收到）', value: cur.recovered || 0 })
  } else if (key === 'media_failed') {
    rows.push({ label: '在「待处理事项」里等处理', value: cur.media_failed || 0 })
    rows.push({ label: '记录里按「媒体失败」筛选可查', value: '' })
  }
  return { item, def: defs.value[key] || '', rows }
})

const metricNote = computed(() => {
  if (openMetric.value === 'failed') {
    return '「发送失败」只算当天新失败、消息本身没发出去的消息（已忽略的仍算在内）；之前还没处理的「已放弃」在首页待处理事项里单独列出，不计入今日「发送失败」。媒体下载失败单列在「媒体下载失败」，登录失效不算在指标里、只出现在「待处理事项」中。'
  }
  if (openMetric.value === 'abandoned') {
    return '「已放弃待处理」是此刻还留在首页待处理里的发送失败（含今天以前失败的），重试成功或忽略后就会减少；它是此刻数量，不计入「发送失败」，只有当天新失败的消息才计入今日「发送失败」。'
  }
  if (openMetric.value === 'media_failed') {
    return '媒体下载失败的消息没能发送出去，单独计数、不算在「发送失败」里；处理进度看上方「待处理事项」，点「查看关联记录」可看原消息、会话、媒体序号和失败原因。'
  }
  if (openMetric.value === 'received') {
    return '收到 = 已跳过 + 已送达 + 部分成功 + 发送失败 + 媒体下载失败 + 待出结果。等待重试或还在发送中的消息，要等有结果后才会计入已送达 / 失败。断线补回只记录，不计入收到。'
  }
  if (openMetric.value === 'recovered') {
    return '断线补回的消息只记录、不转发，也不算在「收到」里。'
  }
  return ''
})

function toggleMetric(key) {
  openMetric.value = openMetric.value === key ? '' : key
}

// 首页「查看全部」：带上当前选中的指标作为记录筛选（例如点了「发送失败」再看全部，就直接筛出发送失败）
function goRecords() {
  let kind = METRIC_ITEMS.some((x) => x.key === openMetric.value) ? openMetric.value : ''
  if (kind === 'abandoned') kind = 'failed'
  goPage('records', { recordsTab: 'activity', recordsKind: kind })
}

// 媒体下载失败 → 记录页按「媒体失败」筛选
function onViewRecord(item) {
  goPage('records', { recordsTab: 'activity', recordsKind: 'media_failed' })
  notify(`已打开「媒体失败」记录，可查看 ${item && item.detail && item.detail.message_id ? `原消息 ${item.detail.message_id} ` : ''}的详情`, 'ok')
}

async function loadEvents() {
  const res = await apiGet('activity', { limit: 8 })
  if (res.ok) events.value = res.events || []
}

async function manualRefresh() {
  refreshing.value = true
  await refreshLive()
  refreshing.value = false
}

async function onRetry(item) {
  if (busyId.value) return
  busyId.value = item.id
  const res = await retryPending(item.id)
  busyId.value = ''
  notify(res.detail || (res.ok ? '已重新加入发送队列' : '重试没有成功'), res.ok ? 'ok' : 'bad')
  await refreshLive()
}

async function onIgnore(item) {
  if (busyId.value) return
  busyId.value = item.id
  const res = await ignorePending(item.id)
  busyId.value = ''
  notify(res.ok ? '已忽略，不再提醒；可在「记录」里撤销' : res.detail || '忽略没有成功', res.ok ? 'ok' : 'bad')
  await refreshLive()
}

async function onRetryAll() {
  if (retryingAll.value) return
  retryingAll.value = true
  const res = await retryAllPending()
  retryingAll.value = false
  confirmAll.value = false
  notify(res.detail || (res.ok ? '已重新加入发送队列' : '批量重试没有成功'), res.ok ? 'ok' : 'bad')
  await refreshLive()
}

onMounted(loadEvents)
watch(
  () => store.tick,
  () => {
    now.value = Date.now() / 1000
    loadEvents()
  },
)
</script>

<template>
  <div class="page">
    <!-- 空态：还没登录（或登录失效） -->
    <section v-if="isStopped" class="card guide">
      <div class="guide-head">
        <span class="guide-icon"><Icon name="user" :size="20" /></span>
        <div>
          <h1>三步开始使用</h1>
          <p class="page-sub">登录抖音、添加一条转发规则、发条测试消息确认能收到。</p>
        </div>
      </div>
      <p v-if="state === 'needs_login'" class="callout bad">
        <Icon name="alert" :size="16" />
        <span>{{ acct.last_error || '抖音登录已失效，需要重新扫码登录。' }}</span>
      </p>
      <ol class="guide-steps">
        <li class="guide-step active">
          <span class="step-no">1</span>
          <div class="step-body">
            <strong>扫码登录抖音</strong>
            <p>用抖音 App 扫码，确认后自动开始接收私信和群消息。</p>
            <button class="btn primary" @click="openLogin">{{ state === 'needs_login' ? '重新扫码登录' : '扫码登录' }}</button>
          </div>
        </li>
        <li class="guide-step">
          <span class="step-no">2</span>
          <div class="step-body">
            <strong>添加转发规则</strong>
            <p>选一下把哪些私信 / 群消息，搬到哪个 QQ 群或私聊。</p>
          </div>
        </li>
        <li class="guide-step">
          <span class="step-no">3</span>
          <div class="step-body">
            <strong>发条测试消息</strong>
            <p>到 QQ 群里看看收到没有，确认一切正常。</p>
          </div>
        </li>
      </ol>
      <p class="hint">登录后，本页会显示运行状态、搬运指标和待处理事项。</p>
    </section>

    <template v-else>
      <!-- 运行中：健康摘要 -->
      <section class="card health" :class="'tone-' + health.tone">
        <div class="health-main">
          <span class="sdot big"></span>
          <div class="health-text">
            <h1>{{ health.title }}</h1>
            <p class="page-sub">{{ health.sub }}</p>
          </div>
          <div class="health-actions">
            <button v-if="health.action === 'rules'" class="btn primary" @click="goPage('rules')">去添加规则</button>
            <button class="btn" :disabled="refreshing" @click="manualRefresh">
              <Icon name="refresh" :size="15" /><span>{{ refreshing ? '正在刷新…' : '刷新' }}</span>
            </button>
            <button class="btn" @click="openDrawer">
              <Icon name="link" :size="15" /><span>账号与连接</span>
            </button>
          </div>
        </div>
        <div class="health-meta">
          <span v-for="item in healthMeta" :key="item.k"><em>{{ item.k }}</em>{{ item.v }}</span>
        </div>
      </section>

      <!-- 待处理事项（首页顶部健康卡不再重复提示，只在这里集中处理） -->
      <section v-if="pendingItems.length" class="card pending-card">
        <div class="card-head pending-head">
          <div>
            <h2>待处理事项 <span class="badge b-warn">{{ pendingItems.length }}</span></h2>
            <p class="card-sub">{{ pendingBreakdown }}。发送失败、媒体下载失败、登录失效分开列；「已放弃」的发送失败会一直留在这里，直到重试成功或忽略，不计入「今日发送失败」；处理完就不再显示。</p>
          </div>
          <div v-if="retryableCount" class="pending-actions">
            <template v-if="confirmAll">
              <span class="pend-confirm-text">发送失败里有些需要先处理（例如先把机器人拉进群），没处理好可能仍会失败；媒体下载失败会重新拉取媒体。</span>
              <button class="btn small primary" :disabled="retryingAll" @click="onRetryAll">
                {{ retryingAll ? '正在处理…' : '确认全部重试 / 重新拉取' }}
              </button>
              <button class="btn small" :disabled="retryingAll" @click="confirmAll = false">取消</button>
            </template>
            <button v-else class="btn small" @click="confirmAll = true">
              全部重试 / 重新拉取（{{ retryableCount }}）
            </button>
          </div>
        </div>
        <div class="pend-list">
          <PendingItem
            v-for="it in pendingItems"
            :key="it.id"
            :item="it"
            :busy="busyId === it.id"
            :now="now"
            @retry="onRetry"
            @ignore="onIgnore"
            @relogin="openLogin"
            @view="onViewRecord"
          />
        </div>
      </section>

      <!-- 只读流程条 -->
      <section class="card">
        <div class="card-head">
          <div>
            <h2>处理流程</h2>
            <p class="card-sub">今日数字（从服务器本地 0 点算起）；数字单位是「消息条数」，「此刻待发送 / 等待重试」是当前队列快照。</p>
          </div>
        </div>
        <ol class="flow">
          <li v-for="(n, i) in flowNodes" :key="n.key" class="flow-node" :title="n.tip">
            <div class="flow-top"><Icon :name="n.icon" :size="15" /><span>{{ n.title }}</span></div>
            <strong class="flow-v">{{ n.value }}<small>{{ n.unit }}</small></strong>
            <p class="flow-sub">{{ n.sub }}</p>
            <span v-if="i < flowNodes.length - 1" class="flow-arrow"><Icon name="arrow" :size="16" /></span>
          </li>
        </ol>
        <p class="hint flow-check">
          对账：收到 {{ reconcile.received }} = 跳过 {{ reconcile.skipped }} + 已送达 {{ reconcile.forwarded }} + 部分成功 {{ reconcile.partial }} + 发送失败 {{ reconcile.failed }} + 媒体下载失败 {{ reconcile.mediaFailed }}<template v-if="reconcile.inFlight"> + 待出结果 {{ reconcile.inFlight }}</template>。断线补回 {{ reconcile.recovered }} 条只记录、不转发，不计入「收到」；媒体下载失败单列，不算在发送失败里；已放弃待处理 {{ reconcile.abandoned }} 条单独列在待处理里（可能是今天以前失败的），不计入今日发送失败。
        </p>
      </section>

      <!-- 指标 -->
      <section class="card">
        <div class="card-head">
          <div>
            <h2>转发指标</h2>
            <p class="card-sub">{{ range === 'today' ? `今日从服务器本地 0 点算起（${metrics.day || '今天'}）` : '累计不重置，重启也保留' }}</p>
          </div>
          <div class="seg" role="tablist" aria-label="指标范围">
            <button :class="{ on: range === 'today' }" @click="range = 'today'">今日</button>
            <button :class="{ on: range === 'total' }" @click="range = 'total'">总计</button>
          </div>
        </div>
        <div class="metric-grid">
          <button
            v-for="it in METRIC_ITEMS"
            :key="it.key"
            class="metric"
            :class="['tone-' + it.tone, { on: openMetric === it.key, zero: !m[it.key] }]"
            @click="toggleMetric(it.key)"
          >
            <strong class="metric-v">{{ m[it.key] || 0 }}</strong>
            <span class="metric-k">{{ it.label }}</span>
            <span v-if="it.note" class="metric-note">{{ it.note }}</span>
          </button>
        </div>
        <div v-if="metricDetail" class="metric-detail">
          <div class="metric-detail-head">
            <strong>{{ metricDetail.item.label }}</strong>
            <span class="hint">{{ metricDetail.def }}</span>
          </div>
          <ul v-if="metricDetail.rows.length" class="metric-rows">
            <li v-for="r in metricDetail.rows" :key="r.label"><span>{{ r.label }}</span><strong>{{ r.value }}</strong></li>
          </ul>
          <p v-if="metricNote" class="hint">{{ metricNote }}</p>
        </div>
        <p v-else class="hint metric-tip">点任意指标可以看口径和拆解。</p>
        <details class="metric-defs">
          <summary>口径说明</summary>
          <ul>
            <li v-for="(text, key) in defs" :key="key"><span>{{ defLabel(key) }}</span>{{ text }}</li>
          </ul>
        </details>
      </section>

      <!-- 最近动态 -->
      <section class="card">
        <div class="card-head">
          <div>
            <h2>最近动态</h2>
            <p class="card-sub">只显示重要结果；没命中规则、重复消息都归为「已跳过」。</p>
          </div>
          <button class="btn small" @click="goRecords">{{ openMetric ? `查看全部「${metricDetail ? metricDetail.item.label : '记录'}」` : '查看全部' }}</button>
        </div>
        <p v-if="!events.length" class="empty">暂时没有动态。收到消息、已送达、发送失败都会显示在这里；断线补回只记录、不转发。</p>
        <div v-else class="ev-list">
          <EventRow v-for="(e, i) in events" :key="i" :event="e" compact :now="now" />
        </div>
      </section>
    </template>
  </div>
</template>

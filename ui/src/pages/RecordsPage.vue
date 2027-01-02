<script setup>
// 记录页：活动记录（默认）+ 运行日志（二级）。支持筛选（带条数）、实时搜索、复制 / 导出当前筛选结果；
// 失败行带原因 / 目标 / 次数 / 下次重试时间与立即重试 / 忽略（需确认）；断线补回标注「仅记录，不转发」；
// 已忽略的记录可以回看，也可以撤销忽略。
import { computed, onMounted, ref, watch } from 'vue'
import { apiGet } from '../api.js'
import {
  LEVEL_TEXT,
  copyText,
  downloadText,
  fmtGap,
  fmtTime,
  kindText,
  stampName,
} from '../shared.js'
import {
  ignorePending,
  notify,
  pendingForFailed,
  refreshLive,
  restorePending,
  retryPending,
  store,
  targetFullTextOf,
  ui,
} from '../store.js'
import Icon from '../components/Icon.vue'
import EventRow from '../components/EventRow.vue'

// 每条记录只有一个类型，所以各类型的条数加起来 = 全部（后端返回的 total 与 counts 同源，一定加得平）。
// 「收到并排队」只算「收到消息、已加入发送队列」这类记录；之后的「已送达 / 发送失败」是另一条记录，分开统计。
const FILTERS = [
  { kind: '', label: '全部' },
  { kind: 'received', label: '收到并排队' },
  { kind: 'forwarded', label: '已送达' },
  { kind: 'failed', label: '发送失败' },
  { kind: 'media_failed', label: '媒体失败' },
  { kind: 'ignored', label: '已忽略' },
  { kind: 'recovered', label: '断线补回' },
  { kind: 'state', label: '状态变化' },
  { kind: 'skipped', label: '未命中或跳过' },
]

const tab = computed(() => (ui.recordsTab === 'logs' ? 'logs' : 'activity'))
// 从首页（待处理「查看关联记录」、指标「查看全部」）跳过来时，预先选中对应筛选
const initialKind = String(ui.recordsKind || '')
const kind = ref(FILTERS.some((f) => f.kind === initialKind) ? initialKind : '')
const query = ref('')
const appliedQuery = ref('')
const events = ref([])
const counts = ref({})
const totalAll = ref(0)
const loading = ref(false)
const busyId = ref('')
const now = ref(Date.now() / 1000)
const exportFormat = ref('txt')

const logLevel = ref('ALL')
const logQuery = ref('')
const appliedLogQuery = ref('')
const logs = ref([])
const logsLoading = ref(false)

const filterLabel = computed(() => (FILTERS.find((f) => f.kind === kind.value) || FILTERS[0]).label)
const emptyText = computed(() => {
  if (appliedQuery.value) return `没有找到包含「${appliedQuery.value}」的记录。换个关键词，或者清掉搜索再看全部。`
  if (kind.value) return `暂时没有「${filterLabel.value}」的记录。可以切换到「全部」看看其它记录。`
  return '暂时没有记录。收到消息、已送达、发送失败、媒体下载失败、跳过都会显示在这里；如果刚装好，先登录抖音并添加一条转发规则。'
})

const sumCounts = computed(() => Object.values(counts.value).reduce((sum, n) => sum + Number(n || 0), 0))
// 「全部」优先用后端给的 total（和 counts 同源）；老数据没给 total 时退回各类型之和，保证一定加得平
const totalCount = computed(() => (Number(totalAll.value || 0) > 0 ? Number(totalAll.value) : sumCounts.value))

function countOf(f) {
  if (!f.kind) return totalCount.value
  return Number(counts.value[f.kind] || 0)
}

const LOG_TONE = { DEBUG: 'muted', INFO: 'info', WARNING: 'warn', ERROR: 'bad', CRITICAL: 'bad' }

function setTab(next) {
  ui.recordsTab = next === 'logs' ? 'logs' : 'activity'
  if (ui.recordsTab === 'logs' && !logs.value.length) loadLogs()
}

function pendingIdOf(e) {
  const p = pendingForFailed(e && e.detail)
  return p ? p.id : ''
}

async function loadEvents() {
  loading.value = true
  const params = { limit: 200 }
  if (kind.value) params.kind = kind.value
  if (appliedQuery.value) params.q = appliedQuery.value
  const res = await apiGet('activity', params)
  loading.value = false
  if (res.ok) {
    events.value = res.events || []
    if (res.counts && typeof res.counts === 'object') counts.value = res.counts
    totalAll.value = Number(res.total || 0)
  } else {
    notify(res.detail || '读取活动记录失败', 'bad')
  }
}

function search() {
  appliedQuery.value = String(query.value || '').trim()
  loadEvents()
}

function clearSearch() {
  query.value = ''
  appliedQuery.value = ''
  loadEvents()
}

async function onRetry(id) {
  if (!id || busyId.value) return
  busyId.value = id
  const res = await retryPending(id)
  busyId.value = ''
  notify(res.detail || (res.ok ? '已重新加入发送队列' : '重试没有成功'), res.ok ? 'ok' : 'bad')
  await refreshLive()
  await loadEvents()
}

async function onIgnore(id) {
  if (!id || busyId.value) return
  busyId.value = id
  const res = await ignorePending(id)
  busyId.value = ''
  notify(res.ok ? '已忽略，不再提醒；可在本页「已忽略」里撤销' : res.detail || '忽略没有成功', res.ok ? 'ok' : 'bad')
  await refreshLive()
  await loadEvents()
}

async function onRestore(id) {
  if (!id || busyId.value) return
  busyId.value = id
  const res = await restorePending(id)
  busyId.value = ''
  notify(res.detail || (res.ok ? '已撤销忽略' : '撤销没有成功'), res.ok ? 'ok' : 'bad')
  await refreshLive()
  await loadEvents()
}

// ---- 复制 / 导出当前筛选结果 ----
function detailOf(e) {
  return e.detail && typeof e.detail === 'object' ? e.detail : {}
}

function fieldsOf(e) {
  const d = detailOf(e)
  const target = d.target ? targetFullTextOf(d.target) : ''
  let reason = ''
  if (e.kind === 'failed' || e.kind === 'ignored' || e.kind === 'media_failed') reason = d.error || d.summary || ''
  else if (e.kind === 'skipped') reason = d.reason_text || d.reason || ''
  else if (e.kind === 'recovered') reason = d.reason_text || ''
  else if (e.kind === 'state') reason = d.last_error || ''
  return {
    time: fmtTime(e.ts),
    kind: kindText(e.kind, e.kind_text),
    summary: e.summary || '',
    target,
    attempts: d.attempts ? String(d.attempts) : '',
    reason,
  }
}

function lineFor(e) {
  const d = detailOf(e)
  const lines = [`${fmtTime(e.ts)} [${kindText(e.kind, e.kind_text)}] ${e.summary}`]
  const extra = []
  if (e.kind === 'failed') {
    if (d.target) extra.push(`目标：${targetFullTextOf(d.target)}`)
    if (d.attempts) extra.push(`尝试 ${d.attempts} 次`)
    if (d.error) extra.push(`原因：${d.error}`)
  } else if (e.kind === 'media_failed') {
    if (d.target) extra.push(`目标：${targetFullTextOf(d.target)}`)
    if (d.source && (d.source.chat_name || d.source.sender_name)) {
      extra.push(`会话：${d.source.chat_name || d.source.sender_name}`)
    }
    if (d.message_id) extra.push(`原消息：${d.message_id}`)
    if (d.media_index) extra.push(`第 ${d.media_index} 个媒体`)
    if (d.error) extra.push(`原因：${d.error}`)
    if (d.url) extra.push(`链接：${d.url}`)
  } else if (e.kind === 'recovered') {
    extra.push('仅记录，不转发')
    if (d.reason_text) extra.push(d.reason_text)
    if (d.gap_seconds) extra.push(`离线约 ${fmtGap(d.gap_seconds)}`)
    extra.push(`断线补回 ${Number(d.recovered || 0)} 条`)
  } else if (e.kind === 'skipped' && (d.reason_text || d.reason)) {
    extra.push(`原因：${d.reason_text || d.reason}`)
  } else if (e.kind === 'ignored') {
    if (d.target) extra.push(`目标：${targetFullTextOf(d.target)}`)
    if (d.error) extra.push(`原因：${d.error}`)
  } else if (e.kind === 'forwarded' && d.target) {
    extra.push(`目标：${targetFullTextOf(d.target)}`)
  }
  if (extra.length) lines.push(`    ${extra.join(' · ')}`)
  return lines.join('\n')
}

function csvCell(value) {
  const text = String(value ?? '')
  if (/[",\r\n]/.test(text)) return `"${text.replace(/"/g, '""')}"`
  return text
}

function resultsCsv() {
  const head = ['时间', '类型', '内容', '目标', '尝试次数', '原因']
  const rows = events.value.map((e) => {
    const f = fieldsOf(e)
    return [f.time, f.kind, f.summary, f.target, f.attempts, f.reason].map(csvCell).join(',')
  })
  return `\ufeff${[head.join(','), ...rows].join('\r\n')}\r\n`
}

function resultsText() {
  const cond = [`筛选：${filterLabel.value}`]
  if (appliedQuery.value) cond.push(`关键词：${appliedQuery.value}`)
  const head = `抖音消息搬运 · 活动记录（${cond.join('，')}） 共 ${events.value.length} 条`
  return [head, ...events.value.map(lineFor)].join('\n')
}

const canCopyExport = computed(() => events.value.length > 0 && !loading.value)

async function copyResults() {
  if (!canCopyExport.value) return
  const ok = await copyText(resultsText())
  notify(ok ? `已复制当前筛选结果（${events.value.length} 条）` : '复制没有成功，请手动选中文字复制', ok ? 'ok' : 'bad')
}

function exportResults() {
  if (!canCopyExport.value) return
  const csv = exportFormat.value === 'csv'
  const name = `搬运记录-${stampName()}.${csv ? 'csv' : 'txt'}`
  const ok = downloadText(name, csv ? resultsCsv() : resultsText())
  notify(ok ? `已导出当前筛选结果（${csv ? '表格 .csv' : '文本 .txt'}）` : '导出没有成功', ok ? 'ok' : 'bad')
}

// ---- 运行日志 ----
async function loadLogs() {
  logsLoading.value = true
  const params = { limit: 300 }
  if (logLevel.value && logLevel.value !== 'ALL') params.level = logLevel.value
  if (appliedLogQuery.value) params.q = appliedLogQuery.value
  const res = await apiGet('logs', params)
  logsLoading.value = false
  if (res.ok) logs.value = res.lines || []
  else notify(res.detail || '读取运行日志失败', 'bad')
}

function searchLogs() {
  appliedLogQuery.value = String(logQuery.value || '').trim()
  loadLogs()
}

function clearLogSearch() {
  logQuery.value = ''
  appliedLogQuery.value = ''
  loadLogs()
}

async function copyLogs() {
  const text = logs.value.map((l) => `${fmtTime(l.ts)} [${LEVEL_TEXT[l.level] || l.level}] ${l.msg}`).join('\n')
  if (!text) {
    notify('暂时没有日志可以复制', 'bad')
    return
  }
  const ok = await copyText(text)
  notify(ok ? '日志已复制，可以直接发给作者' : '复制没有成功，请手动选中日志文字复制', ok ? 'ok' : 'bad')
}

// 搜索框边打字边过滤（停 300 毫秒后自动查），按回车马上查
let searchTimer = null
let logTimer = null
watch(query, (v) => {
  clearTimeout(searchTimer)
  if (String(v || '').trim() === appliedQuery.value) return
  searchTimer = setTimeout(() => {
    appliedQuery.value = String(query.value || '').trim()
    loadEvents()
  }, 300)
})
watch(logQuery, (v) => {
  clearTimeout(logTimer)
  if (String(v || '').trim() === appliedLogQuery.value) return
  logTimer = setTimeout(() => {
    appliedLogQuery.value = String(logQuery.value || '').trim()
    loadLogs()
  }, 300)
})
watch(kind, () => loadEvents())

onMounted(() => {
  ui.recordsKind = ''
  if (tab.value === 'logs') loadLogs()
  else loadEvents()
})

watch(
  () => store.tick,
  () => {
    now.value = Date.now() / 1000
    if (tab.value === 'activity' && !busyId.value && !appliedQuery.value) loadEvents()
  },
)
</script>

<template>
  <div class="page">
    <header class="page-head row-head">
      <div>
        <h1>记录</h1>
        <p class="page-sub">看看最近搬了什么、哪条没发出去、为什么。</p>
      </div>
      <div class="seg" role="tablist" aria-label="记录类型">
        <button :class="{ on: tab === 'activity' }" @click="setTab('activity')">活动记录</button>
        <button :class="{ on: tab === 'logs' }" @click="setTab('logs')">运行日志</button>
      </div>
    </header>

    <!-- 活动记录 -->
    <section v-if="tab === 'activity'" class="card">
      <div class="filters">
        <div class="chip-row">
          <button
            v-for="f in FILTERS"
            :key="f.kind"
            class="chip"
            :class="{ on: kind === f.kind }"
            :title="f.kind ? `只显示「${f.label}」这类记录` : '全部记录 = 各类型之和（每条记录只算一个类型）'"
            @click="kind = f.kind"
          >{{ f.label }} <span class="chip-n">{{ countOf(f) }}</span></button>
        </div>
        <form class="search-row" @submit.prevent="search">
          <div class="search-box">
            <Icon name="search" :size="15" />
            <input v-model.trim="query" class="input" placeholder="搜索关键词（昵称、群名、原因），边打字边过滤，按回车马上查" />
          </div>
          <button v-if="appliedQuery" class="btn ghost" type="button" @click="clearSearch">清除</button>
        </form>
        <div class="filters-actions">
          <button class="btn small" :disabled="loading" @click="loadEvents()">
            <Icon name="refresh" :size="14" /><span>{{ loading ? '正在读取…' : '刷新' }}</span>
          </button>
          <button class="btn small" :disabled="!canCopyExport" @click="copyResults">
            <Icon name="copy" :size="14" /><span>复制结果</span>
          </button>
          <select
            v-model="exportFormat"
            class="input small-input"
            aria-label="导出格式"
            :disabled="!canCopyExport"
            :title="canCopyExport ? '选择导出格式' : '没有记录可导出'"
          >
            <option value="txt">导出为文本 .txt</option>
            <option value="csv">导出为表格 .csv</option>
          </select>
          <button class="btn small" :disabled="!canCopyExport" @click="exportResults">
            <Icon name="download" :size="14" /><span>导出</span>
          </button>
        </div>
        <p class="hint">
          复制 / 导出的是当前筛选出的 {{ events.length }} 条：文本 .txt 每条记录一段、方便直接粘贴；表格 .csv 可用 Excel 打开（列为时间、类型、内容、目标、尝试次数、原因）。没有记录时按钮会置灰。
        </p>
      </div>
      <p class="result-line">
        共 <strong>{{ events.length }}</strong> 条
        <template v-if="kind">（筛选：{{ filterLabel }}）</template>
        <template v-if="appliedQuery">（关键词：{{ appliedQuery }}）</template>
        <template v-if="!kind && !appliedQuery && totalCount > events.length">
          （最多显示最近 {{ events.length }} 条，共保留 {{ totalCount }} 条）
        </template>
      </p>
      <p v-if="!events.length && !loading" class="empty">{{ emptyText }}</p>
      <div v-else class="ev-list">
        <EventRow
          v-for="(e, i) in events"
          :key="i"
          :event="e"
          :now="now"
          :busy="!!busyId && busyId === pendingIdOf(e)"
          @retry="onRetry"
          @ignore="onIgnore"
          @restore="onRestore"
        />
      </div>
    </section>

    <!-- 运行日志 -->
    <section v-else class="card">
      <div class="filters">
        <div class="chip-row">
          <select v-model="logLevel" class="input small-input" aria-label="日志级别" @change="loadLogs">
            <option value="ALL">全部级别</option>
            <option value="DEBUG">详细</option>
            <option value="INFO">正常</option>
            <option value="WARNING">警告</option>
            <option value="ERROR">错误</option>
          </select>
          <form class="search-row" @submit.prevent="searchLogs">
            <div class="search-box">
              <Icon name="search" :size="15" />
              <input v-model.trim="logQuery" class="input" placeholder="搜索日志内容，边打字边过滤，按回车马上查" />
            </div>
            <button v-if="appliedLogQuery" class="btn ghost" type="button" @click="clearLogSearch">清除</button>
          </form>
        </div>
        <div class="filters-actions">
          <button class="btn small" :disabled="logsLoading" @click="loadLogs">
            <Icon name="refresh" :size="14" /><span>{{ logsLoading ? '正在读取…' : '刷新' }}</span>
          </button>
          <button class="btn small" :disabled="!logs.length" @click="copyLogs"><Icon name="copy" :size="14" /><span>复制日志</span></button>
        </div>
      </div>
      <p class="result-line">共 {{ logs.length }} 条 · 给排查问题用，平时看活动记录就够了</p>
      <p v-if="!logs.length" class="empty">暂时没有日志。登录抖音并收到消息后，这里会显示运行过程。</p>
      <div v-else class="log-list">
        <div v-for="(l, i) in logs" :key="i" class="log-row" :class="'l-' + String(l.level).toLowerCase()">
          <span class="log-time">{{ fmtTime(l.ts) }}</span>
          <span class="badge" :class="'b-' + (LOG_TONE[l.level] || 'muted')">{{ LEVEL_TEXT[l.level] || l.level }}</span>
          <span class="log-msg">{{ l.msg }}</span>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
// 记录页：活动记录（默认）+ 运行日志（二级）。支持筛选、搜索、复制 / 导出当前筛选结果；
// 失败行带原因 / 目标 / 次数 / 下次重试时间与立即重试 / 忽略；断线缺口标注「仅记录，不转发」。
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
  retryPending,
  store,
  targetLabelByUmo,
  ui,
} from '../store.js'
import Icon from '../components/Icon.vue'
import EventRow from '../components/EventRow.vue'

const FILTERS = [
  { kind: '', label: '全部' },
  { kind: 'received', label: '收到' },
  { kind: 'forwarded', label: '已转发' },
  { kind: 'failed', label: '发送失败' },
  { kind: 'recovered', label: '断线缺口' },
  { kind: 'state', label: '状态变化' },
  { kind: 'skipped', label: '未命中或跳过' },
]

const tab = computed(() => (ui.recordsTab === 'logs' ? 'logs' : 'activity'))
const kind = ref('')
const query = ref('')
const appliedQuery = ref('')
const events = ref([])
const loading = ref(false)
const busyId = ref('')
const now = ref(Date.now() / 1000)

const logLevel = ref('ALL')
const logQuery = ref('')
const appliedLogQuery = ref('')
const logs = ref([])
const logsLoading = ref(false)

const filterLabel = computed(() => (FILTERS.find((f) => f.kind === kind.value) || FILTERS[0]).label)
const emptyText = computed(() => {
  if (appliedQuery.value) return `没有找到包含「${appliedQuery.value}」的记录。`
  if (kind.value) return `暂时没有「${filterLabel.value}」的记录。`
  return '暂时没有记录。收到消息、转发成功、失败、跳过都会显示在这里。'
})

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
  if (res.ok) events.value = res.events || []
  else notify(res.detail || '读取活动记录失败', 'bad')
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
  notify(res.detail || (res.ok ? '已忽略' : '忽略没有成功'), res.ok ? 'ok' : 'bad')
  await refreshLive()
  await loadEvents()
}

// ---- 复制 / 导出当前筛选结果 ----
function lineFor(e) {
  const d = e.detail && typeof e.detail === 'object' ? e.detail : {}
  const lines = [`${fmtTime(e.ts)} [${kindText(e.kind, e.kind_text)}] ${e.summary}`]
  const extra = []
  if (e.kind === 'failed') {
    if (d.target) extra.push(`目标：${targetLabelByUmo(d.target)}`)
    if (d.attempts) extra.push(`尝试 ${d.attempts} 次`)
    if (d.error) extra.push(`原因：${d.error}`)
  } else if (e.kind === 'recovered') {
    extra.push('仅记录，不转发')
    if (d.reason_text) extra.push(d.reason_text)
    if (d.gap_seconds) extra.push(`离线约 ${fmtGap(d.gap_seconds)}`)
    extra.push(`补回 ${Number(d.recovered || 0)} 条`)
  } else if (e.kind === 'skipped' && (d.reason_text || d.reason)) {
    extra.push(`原因：${d.reason_text || d.reason}`)
  } else if (e.kind === 'ignored') {
    if (d.target) extra.push(`目标：${targetLabelByUmo(d.target)}`)
    if (d.error) extra.push(`原因：${d.error}`)
  }
  if (extra.length) lines.push(`    ${extra.join(' · ')}`)
  return lines.join('\n')
}

function resultsText() {
  const cond = [`筛选：${filterLabel.value}`]
  if (appliedQuery.value) cond.push(`关键词：${appliedQuery.value}`)
  const head = `抖音消息搬运 · 活动记录（${cond.join('，')}） 共 ${events.value.length} 条`
  return [head, ...events.value.map(lineFor)].join('\n')
}

async function copyResults() {
  if (!events.value.length) {
    notify('当前筛选没有记录可以复制', 'bad')
    return
  }
  const ok = await copyText(resultsText())
  notify(ok ? '已复制当前筛选结果' : '复制没有成功，请手动选中文字复制', ok ? 'ok' : 'bad')
}

function exportResults() {
  if (!events.value.length) {
    notify('当前筛选没有记录可以导出', 'bad')
    return
  }
  const ok = downloadText(`搬运记录-${stampName()}.txt`, resultsText())
  notify(ok ? '已导出当前筛选结果' : '导出没有成功', ok ? 'ok' : 'bad')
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

watch(kind, () => loadEvents())

onMounted(() => {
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
            @click="kind = f.kind"
          >{{ f.label }}</button>
        </div>
        <form class="search-row" @submit.prevent="search">
          <div class="search-box">
            <Icon name="search" :size="15" />
            <input v-model.trim="query" class="input" placeholder="搜索关键词（昵称、群名、原因）" />
          </div>
          <button class="btn" type="submit">搜索</button>
          <button v-if="appliedQuery" class="btn ghost" type="button" @click="clearSearch">清除</button>
        </form>
        <div class="filters-actions">
          <button class="btn small" :disabled="loading" @click="loadEvents()">
            <Icon name="refresh" :size="14" /><span>{{ loading ? '正在读取…' : '刷新' }}</span>
          </button>
          <button class="btn small" @click="copyResults"><Icon name="copy" :size="14" /><span>复制结果</span></button>
          <button class="btn small" @click="exportResults"><Icon name="download" :size="14" /><span>导出</span></button>
        </div>
      </div>
      <p class="result-line">
        共 <strong>{{ events.length }}</strong> 条
        <template v-if="kind">（筛选：{{ filterLabel }}）</template>
        <template v-if="appliedQuery">（关键词：{{ appliedQuery }}）</template>
      </p>
      <p v-if="!events.length" class="empty">{{ emptyText }}</p>
      <div v-else class="ev-list">
        <EventRow
          v-for="(e, i) in events"
          :key="i"
          :event="e"
          :now="now"
          :busy="!!busyId && busyId === pendingIdOf(e)"
          @retry="onRetry"
          @ignore="onIgnore"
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
              <input v-model.trim="logQuery" class="input" placeholder="搜索日志内容" />
            </div>
            <button class="btn" type="submit">搜索</button>
            <button v-if="appliedLogQuery" class="btn ghost" type="button" @click="clearLogSearch">清除</button>
          </form>
        </div>
        <div class="filters-actions">
          <button class="btn small" :disabled="logsLoading" @click="loadLogs">
            <Icon name="refresh" :size="14" /><span>{{ logsLoading ? '正在读取…' : '刷新' }}</span>
          </button>
          <button class="btn small" @click="copyLogs"><Icon name="copy" :size="14" /><span>复制日志</span></button>
        </div>
      </div>
      <p class="result-line">共 {{ logs.length }} 条 · 给排查问题用，平时看活动记录就够了</p>
      <p v-if="!logs.length" class="empty">暂时没有日志。</p>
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

<script setup>
import { computed, ref } from 'vue'
import { store, typeName, fmtTs, apiPost, toast } from '../../composables/store.js'
import { refreshRecords } from '../../composables/actions.js'

const mode = ref('records')
const q = ref('')
const onlyFailed = ref(false)

const failedCount = computed(() => (store.records || []).filter(x => !x.ok).length)

const filteredRecords = computed(() => {
  const s = q.value.trim().toLowerCase()
  return (store.records || []).filter(x => {
    if (onlyFailed.value && x.ok) return false
    if (!s) return true
    return [x.peer, x.target, x.type, x.error].some(v => String(v || '').toLowerCase().includes(s))
  })
})

const filteredSenders = computed(() => {
  const s = q.value.trim().toLowerCase()
  return (store.senders || []).filter(x => {
    if (!s) return true
    return [x.peer_id, x.peer_name, x.type, x.text].some(v => String(v || '').toLowerCase().includes(s))
  })
})

async function clearRecords() {
  const d = await apiPost('records/clear')
  toast((d && d.detail) || '已清空')
  await refreshRecords()
}
</script>

<template>
  <section class="page-stack monitor-page">
    <div class="toolbar">
      <div class="segmented">
        <button type="button" :class="{ on: mode === 'records' }" @click="mode = 'records'">
          搬运记录 <span class="seg-count">{{ store.records.length }}</span>
        </button>
        <button type="button" :class="{ on: mode === 'senders' }" @click="mode = 'senders'">
          发信者 <span class="seg-count">{{ store.senders.length }}</span>
        </button>
      </div>
      <div class="search-box">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.5-4.5"/></svg>
        <input v-model="q" type="search" placeholder="搜索来源 / 目标 / 类型 / 错误…">
      </div>
      <div class="toolbar-actions">
        <label v-if="mode === 'records'" class="check-filter">
          <input v-model="onlyFailed" type="checkbox">
          <span>仅失败</span>
        </label>
        <button v-if="mode === 'records'" class="danger" type="button" @click="clearRecords">清空记录</button>
      </div>
    </div>

    <div class="metric-grid metric-grid-4">
      <div class="metric-card tone-neutral">
        <div class="metric-label">搬运记录</div>
        <div class="metric-value">{{ store.records.length }}</div>
        <div class="metric-sub">全部投递明细</div>
      </div>
      <div class="metric-card" :class="failedCount ? 'tone-bad' : 'tone-ok'">
        <div class="metric-label">失败记录</div>
        <div class="metric-value">{{ failedCount }}</div>
        <div class="metric-sub">失败缓存 {{ store.status.failed_cache || 0 }} 条</div>
      </div>
      <div class="metric-card tone-neutral">
        <div class="metric-label">发信者</div>
        <div class="metric-value">{{ store.senders.length }}</div>
        <div class="metric-sub">最近私信来源</div>
      </div>
      <div class="metric-card tone-neutral">
        <div class="metric-label">转发路由</div>
        <div class="metric-value">{{ store.status.routes || 0 }}</div>
        <div class="metric-sub">当前生效路由</div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <div class="panel-title"><span class="panel-dot"></span><h2>{{ mode === 'records' ? '搬运记录明细' : '发信者明细' }}</h2></div>
        <span class="muted">{{ mode === 'records' ? filteredRecords.length : filteredSenders.length }} 条</span>
      </div>

      <div v-if="mode === 'records'" class="table-list">
        <div v-for="x in filteredRecords" :key="x.ts + x.peer + x.target" class="table-row">
          <div class="row-ico" :class="x.ok ? 'av-ok' : 'av-bad'">{{ x.ok ? '✓' : '!' }}</div>
          <div class="row-main">
            <div class="row-title">
              <strong>{{ x.peer || '未知来源' }}</strong>
              <span class="badge badge-idle">{{ x.type || 'other' }}</span>
              <span class="row-arrow">→</span>
              <span class="row-target">{{ x.target || '未指定目标' }}</span>
              <span class="badge" :class="x.ok ? 'badge-ok' : 'badge-bad'">{{ x.ok ? '成功' : '失败' }}</span>
            </div>
            <div class="row-sub">
              <span>{{ fmtTs(x.ts) }}</span>
              <span v-if="x.error" class="row-error">{{ x.error }}</span>
            </div>
          </div>
        </div>
        <div v-if="!filteredRecords.length" class="empty">暂无匹配的搬运记录</div>
      </div>

      <div v-else class="table-list">
        <div v-for="s in filteredSenders" :key="s.peer_id + s.ts" class="table-row">
          <div class="row-ico av-neutral">{{ (s.peer_name || '用').slice(0, 1) }}</div>
          <div class="row-main">
            <div class="row-title">
              <strong>{{ s.peer_name || ('用户 ' + s.peer_id) }}</strong>
              <span class="badge badge-idle">{{ typeName(s.type) }}</span>
              <span class="row-target">peer_id={{ s.peer_id }}</span>
            </div>
            <div class="row-sub">
              <span>{{ fmtTs(s.ts) }}</span>
              <span v-if="s.text">{{ s.text }}</span>
            </div>
          </div>
        </div>
        <div v-if="!filteredSenders.length" class="empty">暂无匹配的发信者</div>
      </div>
    </div>
  </section>
</template>

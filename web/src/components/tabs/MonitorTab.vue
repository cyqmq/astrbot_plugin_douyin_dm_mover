<script setup>
import { computed, ref } from 'vue'
import { store, typeName, fmtTs, umoText, apiPost, toast } from '../../composables/store.js'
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
    return [x.peer, x.target, typeName(x.type), x.error].some(v => String(v || '').toLowerCase().includes(s))
  })
})

const filteredSenders = computed(() => {
  const s = q.value.trim().toLowerCase()
  return (store.senders || []).filter(x => {
    if (!s) return true
    return [x.peer_id, x.peer_name, typeName(x.type), x.text].some(v => String(v || '').toLowerCase().includes(s))
  })
})

async function clearRecords() {
  if (!window.confirm('确定清空全部搬运记录吗？')) return
  const d = await apiPost('records/clear')
  toast((d && d.detail) || '已清空')
  await refreshRecords()
}
</script>

<template>
  <section class="stack">
    <div class="toolbar">
      <div class="seg">
        <button type="button" :class="{ on: mode === 'records' }" @click="mode = 'records'">
          搬运记录 <span class="seg-count">{{ store.records.length }}</span>
        </button>
        <button type="button" :class="{ on: mode === 'senders' }" @click="mode = 'senders'">
          最近私信 <span class="seg-count">{{ store.senders.length }}</span>
        </button>
      </div>
      <div class="search">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-4.5-4.5"/></svg>
        <input v-model="q" class="input" type="search" :placeholder="mode === 'records' ? '搜索来源 / 目标 / 错误…' : '搜索发送者 / 内容…'">
      </div>
      <div class="toolbar-actions">
        <label v-if="mode === 'records'" class="row">
          <input v-model="onlyFailed" type="checkbox">
          <span>只看失败</span>
        </label>
        <button v-if="mode === 'records'" class="btn danger sm" type="button" @click="clearRecords">清空记录</button>
      </div>
    </div>

    <div class="grid4">
      <div class="card stat"><div class="stat-label">搬运记录</div><div class="stat-value">{{ store.records.length }}</div><div class="stat-sub">全部发送记录</div></div>
      <div class="card stat"><div class="stat-label">失败记录</div><div class="stat-value">{{ failedCount }}</div><div class="stat-sub">等待重试 {{ store.status.failed_cache || 0 }} 条</div></div>
      <div class="card stat"><div class="stat-label">最近私信</div><div class="stat-value">{{ store.senders.length }}</div><div class="stat-sub">收到私信的发送者</div></div>
      <div class="card stat"><div class="stat-label">转发规则</div><div class="stat-value">{{ store.status.routes || 0 }}</div><div class="stat-sub">当前生效规则</div></div>
    </div>

    <div class="card">
      <div class="card-h">
        <div class="card-title">{{ mode === 'records' ? '搬运记录' : '最近私信' }}</div>
        <span class="muted">{{ mode === 'records' ? filteredRecords.length : filteredSenders.length }} 条</span>
      </div>
      <div class="card-b">
        <div v-if="mode === 'records'" class="list">
          <div v-for="x in filteredRecords" :key="x.ts + x.peer + x.target" class="list-item">
            <span class="item-ico" :class="x.ok ? 'ok' : 'bad'">{{ x.ok ? '✓' : '!' }}</span>
            <div class="item-main">
              <div class="item-title">
                <strong>{{ x.peer || '未知来源' }}</strong>
                <span class="badge">{{ typeName(x.type) }}</span>
                <span class="muted">→</span>
                <span>{{ umoText(x.target) }}</span>
                <span class="badge" :class="x.ok ? 'badge-ok' : 'badge-bad'">{{ x.ok ? '成功' : '失败' }}</span>
              </div>
              <div class="item-sub">{{ fmtTs(x.ts) }}</div>
              <div v-if="x.error" class="item-sub bad">{{ x.error }}</div>
            </div>
          </div>
          <div v-if="!filteredRecords.length" class="empty">暂无匹配的搬运记录</div>
        </div>

        <div v-else class="list">
          <div v-for="s in filteredSenders" :key="s.peer_id + s.ts" class="list-item">
            <span class="item-ico">{{ (s.peer_name || '用').slice(0, 1) }}</span>
            <div class="item-main">
              <div class="item-title">
                <strong>{{ s.peer_name || ('用户 ' + s.peer_id) }}</strong>
                <span class="badge">{{ typeName(s.type) }}</span>
              </div>
              <div class="item-sub">{{ fmtTs(s.ts) }}<template v-if="s.text"> · {{ s.text }}</template></div>
            </div>
          </div>
          <div v-if="!filteredSenders.length" class="empty">暂无匹配的私信</div>
        </div>
      </div>
    </div>
  </section>
</template>

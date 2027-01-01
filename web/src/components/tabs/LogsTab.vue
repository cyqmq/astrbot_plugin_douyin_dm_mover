<script setup>
import { computed, ref } from 'vue'
import { store, fmtTs, apiPost, toast } from '../../composables/store.js'
import { refreshLogs } from '../../composables/actions.js'

const level = ref('ALL')
const q = ref('')

const counts = computed(() => {
  const c = { ALL: (store.logs || []).length, DEBUG: 0, INFO: 0, WARNING: 0, ERROR: 0 }
  ;(store.logs || []).forEach(l => {
    const k = String(l.level || '').toUpperCase()
    if (k in c) c[k] += 1
  })
  return c
})

const filtered = computed(() => {
  const s = q.value.trim().toLowerCase()
  return (store.logs || []).filter(l => {
    const lv = String(l.level || '').toUpperCase()
    if (level.value !== 'ALL' && lv !== level.value) return false
    if (s && !String(l.msg || '').toLowerCase().includes(s)) return false
    return true
  })
})

const lvlClass = l => {
  const v = String(l.level || '').toLowerCase()
  return v === 'error' ? 'lv-error' : (v === 'warning' ? 'lv-warn' : (v === 'debug' ? 'lv-debug' : 'lv-info'))
}

async function clearLogs() {
  const d = await apiPost('logs/clear')
  toast((d && d.detail) || '已清空')
  await refreshLogs()
}
async function copyLogs() {
  const text = filtered.value.map(l => `${fmtTs(l.ts)} [${l.level}] ${l.msg}`).join('\n')
  if (!text) { toast('暂无日志可复制'); return }
  try {
    await navigator.clipboard.writeText(text)
    toast('已复制当前筛选日志')
  } catch (_) {
    toast('复制失败，请手动选择文本')
  }
}
</script>

<template>
  <section class="page-stack logs-page">
    <div class="toolbar">
      <div class="segmented wrap">
        <button v-for="lv in ['ALL', 'DEBUG', 'INFO', 'WARNING', 'ERROR']" :key="lv" type="button"
          :class="{ on: level === lv }" @click="level = lv">
          {{ lv === 'ALL' ? '全部' : lv }} <span class="seg-count">{{ counts[lv] || 0 }}</span>
        </button>
      </div>
      <div class="search-box">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.5-4.5"/></svg>
        <input v-model="q" type="search" placeholder="搜索日志内容…">
      </div>
      <div class="toolbar-actions">
        <button type="button" @click="refreshLogs">刷新</button>
        <button type="button" @click="copyLogs">复制筛选结果</button>
        <button class="danger" type="button" @click="clearLogs">清空日志</button>
      </div>
    </div>

    <div class="panel log-panel">
      <div class="panel-head">
        <div class="panel-title"><span class="panel-dot"></span><h2>运行日志</h2></div>
        <span class="muted">{{ filtered.length }} / {{ store.logs.length }} 条</span>
      </div>
      <div class="log-view">
        <div v-for="(l, i) in filtered" :key="i" class="log-line" :class="lvlClass(l)">
          <span class="log-time">{{ fmtTs(l.ts) }}</span>
          <span class="log-lv">{{ l.level }}</span>
          <span class="log-msg">{{ l.msg }}</span>
        </div>
        <div v-if="!filtered.length" class="empty">暂无匹配日志</div>
      </div>
    </div>
  </section>
</template>

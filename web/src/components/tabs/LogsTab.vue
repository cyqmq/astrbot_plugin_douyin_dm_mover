<script setup>
import { computed, ref } from 'vue'
import { store, fmtTs, apiPost, toast } from '../../composables/store.js'
import { refreshLogs } from '../../composables/actions.js'

const level = ref('ALL')
const q = ref('')
const LEVELS = [['ALL', '全部'], ['INFO', '普通'], ['WARNING', '警告'], ['ERROR', '错误'], ['DEBUG', '调试']]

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

const lvlText = l => ({ error: '错误', warning: '警告', debug: '调试' }[String(l.level || '').toLowerCase()] || '普通')
const lvlClass = l => ({ error: 'lv-error', warning: 'lv-warn', debug: 'lv-debug' }[String(l.level || '').toLowerCase()] || 'lv-info')

async function clearLogs() {
  if (!window.confirm('确定清空全部日志吗？')) return
  const d = await apiPost('logs/clear')
  toast((d && d.detail) || '已清空')
  await refreshLogs()
}
async function copyLogs() {
  const text = filtered.value.map(l => `${fmtTs(l.ts)} [${lvlText(l)}] ${l.msg}`).join('\n')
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
    <div class="toolbar">
      <div class="seg">
        <button v-for="[lv, label] in LEVELS" :key="lv" type="button" :class="{ on: level === lv }" @click="level = lv">
          {{ label }} <span class="seg-count">{{ counts[lv] || 0 }}</span>
        </button>
      </div>
      <div class="search">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-4.5-4.5"/></svg>
        <input v-model="q" class="input" type="search" placeholder="搜索日志内容…">
      </div>
      <div class="toolbar-actions">
        <button class="btn sm" type="button" @click="refreshLogs">刷新</button>
        <button class="btn sm" type="button" @click="copyLogs">复制</button>
        <button class="btn sm danger" type="button" @click="clearLogs">清空</button>
      </div>
    </div>

    <div class="card">
      <div class="card-h">
        <div class="card-title">运行日志</div>
        <span class="muted">{{ filtered.length }} / {{ store.logs.length }} 条</span>
      </div>
      <div class="log-view">
        <div v-for="(l, i) in filtered" :key="i" class="log-line" :class="lvlClass(l)">
          <span class="log-time">{{ fmtTs(l.ts) }}</span>
          <span class="log-lv">{{ lvlText(l) }}</span>
          <span class="log-msg">{{ l.msg }}</span>
        </div>
        <div v-if="!filtered.length" class="empty">暂无匹配的日志</div>
      </div>
    </div>
  </section>
</template>

<script setup>
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { store, apiGet, apiPost, toast, fmtTs, esc } from '../composables/store.js'

const POS_KEY = 'dyf_float_log_pos'
const DEF_W = 320, DEF_H = 260
const panel = ref(null)
let timer = null
let pullSeq = 0

const pos = ref(loadPos())
function loadPos() {
  try { const p = JSON.parse(localStorage.getItem(POS_KEY) || 'null'); if (p && typeof p.x === 'number') return p } catch {}
  return { x: Math.max(8, window.innerWidth - DEF_W - 16), y: Math.max(8, window.innerHeight - DEF_H - 56) }
}
function savePos() { try { localStorage.setItem(POS_KEY, JSON.stringify(pos.value)) } catch {} }

function toggle() {
  if (suppressClick) { suppressClick = false; return }
  store.floatLog.open = !store.floatLog.open
  if (store.floatLog.open) startPoll()
  else stopPoll()
}
function startPoll() { stopPoll(); pull(); timer = setInterval(pull, 3000) }
function stopPoll() { if (timer) { clearInterval(timer); timer = null } }
async function pull() {
  const my = ++pullSeq
  const d = await apiGet('logs')
  if (my !== pullSeq) return
  store.floatLog.logs = (d && d.logs) || []
}
async function clearLogs() {
  pullSeq++
  store.floatLog.logs = []
  const d = await apiPost('logs/clear')
  toast((d && d.detail) || '已清空')
  await pull()
}

let drag = null
let suppressClick = false
function onDown(e) {
  if (e.target.closest('.fl-btn')) return
  drag = { sx: e.clientX, sy: e.clientY, x: e.clientX - pos.value.x, y: e.clientY - pos.value.y, moved: false }
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
}
function onMove(e) {
  if (!drag) return
  if (Math.abs(e.clientX - drag.sx) > 3 || Math.abs(e.clientY - drag.sy) > 3) drag.moved = true
  pos.value.x = Math.max(0, Math.min(e.clientX - drag.x, window.innerWidth - 120))
  pos.value.y = Math.max(0, Math.min(e.clientY - drag.y, window.innerHeight - 40))
}
function onUp() {
  suppressClick = !!(drag && drag.moved)
  drag = null
  window.removeEventListener('pointermove', onMove)
  window.removeEventListener('pointerup', onUp)
  savePos()
}

watch(() => store.floatLog.logs.length, (n, o) => {
  if (!store.floatLog.open) return
  const before = panel.value ? panel.value.scrollHeight : 0
  nextTick(() => {
    const el = panel.value
    if (!el) return
    const diff = el.scrollHeight - before
    if (el.scrollTop <= 1 || diff <= 0) { el.scrollTop = 0; return }
    el.scrollTop += diff
  })
})

const lvlCls = l => l.level === 'error' ? 'ferr' : (l.level === 'warning' ? 'fwarn' : 'finfo')
const line = l => `${fmtTs(l.ts)} [${l.level}] ${esc(l.msg)}`

onBeforeUnmount(stopPoll)
</script>

<template>
  <div class="float-log" :style="{ left: pos.x + 'px', top: pos.y + 'px' }">
    <div v-if="store.floatLog.open" class="fl-panel">
      <div class="fl-head" @pointerdown="onDown">
        <span>运行日志</span>
        <span>
          <button class="fl-btn" title="清空" @click="clearLogs">清空</button>
          <button class="fl-btn" title="收起" @click="store.floatLog.open = false; stopPoll()">收起</button>
        </span>
      </div>
      <div ref="panel" class="fl-body">
        <div v-for="(l, i) in store.floatLog.logs" :key="i" class="fl-line" :class="lvlCls(l)" v-html="line(l)"></div>
        <div v-if="!store.floatLog.logs.length" class="fl-line finfo">暂无日志</div>
      </div>
    </div>
    <button v-else class="fl-ball" @pointerdown="onDown" @click="toggle" title="展开运行日志">
      <span class="fl-dot"></span>日志
    </button>
  </div>
</template>

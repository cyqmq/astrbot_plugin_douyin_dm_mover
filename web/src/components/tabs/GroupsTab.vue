<script setup>
import { computed, onMounted, ref } from 'vue'
import { store } from '../../composables/store.js'
import { loadSourceGroups } from '../../composables/actions.js'

const q = ref('')
const sel = ref(null)
const ROLE = { 1: '群主', 2: '管理员', 3: '成员' }

const filtered = computed(() => {
  const s = q.value.trim().toLowerCase()
  const list = store.sourceGroups || []
  if (!s) return list
  return list.filter(g => (g.name || '').toLowerCase().includes(s) || String(g.group_id || '').toLowerCase().includes(s))
})
const roleOf = r => ROLE[Number(r || 0)] || '成员'
const avatarChar = g => (g.name || '群').slice(0, 1)
const lastSender = g => g.last_sender_nickname || '—'
function toggle(g) { sel.value = (sel.value && sel.value.group_id === g.group_id) ? null : g }

onMounted(() => {
  const stale = Date.now() - (store.sourceGroupsLoadedAt || 0) > 300000
  if (!store.sourceGroups.length || stale) loadSourceGroups(!store.sourceGroups.length)
})
</script>

<template>
  <section class="stack">
    <div class="toolbar">
      <div class="search">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-4.5-4.5"/></svg>
        <input v-model="q" class="input" type="search" placeholder="搜索群名…">
      </div>
      <div class="toolbar-actions">
        <span class="muted">{{ store.sourceGroups.length }} 个群聊</span>
        <button class="btn sm" type="button" @click="loadSourceGroups(true)">刷新</button>
      </div>
    </div>

    <div v-if="store.sourceGroupsLoading" class="card empty">正在加载群聊…</div>
    <div v-else-if="!store.sourceGroups.length" class="card empty">暂无群聊（未登录或还没有加入群）</div>

    <div v-else class="people-grid">
      <button v-for="g in filtered" :key="g.group_id" class="card person" :style="sel && sel.group_id === g.group_id ? 'border-color:var(--accent)' : ''" type="button" @click="toggle(g)">
        <span class="avatar">{{ avatarChar(g) }}</span>
        <span class="person-main" style="text-align:left">
          <strong>{{ g.name || '群聊' }}</strong>
          <small>{{ g.member_count || 0 }} 人 · 最近发言：{{ lastSender(g) }}</small>
        </span>
        <span class="badge">成员</span>
      </button>
    </div>

    <div v-if="sel" class="card">
      <div class="card-h">
        <div class="card-title">{{ sel.name || '群聊' }} <span class="muted" style="font-weight:400">{{ sel.member_count || 0 }} 人</span></div>
        <button class="btn sm ghost" type="button" @click="sel = null">收起</button>
      </div>
      <div class="card-b">
        <div class="list">
          <div v-for="m in (sel.members || [])" :key="m.uid" class="list-item">
            <span class="item-ico">{{ (m.nickname || '成').slice(0, 1) }}</span>
            <div class="item-main row between">
              <strong>{{ m.nickname || m.uid }}</strong>
              <span class="badge" :class="{ 'badge-accent': Number(m.role) === 1 }">{{ roleOf(m.role) }}</span>
            </div>
          </div>
          <div v-if="!(sel.members || []).length" class="empty">暂无成员信息</div>
        </div>
      </div>
    </div>
  </section>
</template>

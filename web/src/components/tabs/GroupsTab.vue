<script setup>
import { computed, onMounted, ref } from 'vue'
import { store } from '../../composables/store.js'
import { loadSourceGroups } from '../../composables/actions.js'

const q = ref('')
const sel = ref(null) // 选中群详情
const ROLE = { 1: '群主', 2: '管理员', 3: '成员' }

const filtered = computed(() => {
  const s = q.value.trim().toLowerCase()
  const list = store.sourceGroups || []
  if (!s) return list
  return list.filter(g =>
    (g.name || '').toLowerCase().includes(s) ||
    String(g.group_id || '').toLowerCase().includes(s))
})

function roleOf(r) { return ROLE[Number(r || 0)] || '成员' }
function avatarChar(g) { return (g.name || '群').slice(0, 1) }
function lastSender(g) { return g.last_sender_nickname || g.last_sender_uid || '—' }
function toggle(g) { sel.value = (sel.value && sel.value.group_id === g.group_id) ? null : g }

onMounted(() => {
  const stale = Date.now() - (store.sourceGroupsLoadedAt || 0) > 300000
  if (!store.sourceGroups.length || stale) loadSourceGroups(!store.sourceGroups.length)
})
</script>

<template>
  <section class="page-stack groups-page">
    <div class="toolbar">
      <div class="search-box">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.5-4.5"/></svg>
        <input v-model="q" type="search" placeholder="搜索群名 / 群 ID…">
      </div>
      <div class="toolbar-actions">
        <button type="button" title="强制重拉群列表" @click="loadSourceGroups(true)">刷新</button>
        <span class="muted">{{ store.sourceGroups.length }} 个群聊</span>
      </div>
    </div>

    <div v-if="store.sourceGroupsLoading" class="panel empty-state">加载中…</div>
    <div v-else-if="!store.sourceGroups.length" class="panel empty-state">暂无群聊（未登录或拉取失败）</div>

    <div v-else class="gr-grid">
      <button v-for="g in filtered" :key="g.group_id" class="gr-card" :class="{ sel: sel && sel.group_id === g.group_id }"
        type="button" @click="toggle(g)">
        <div class="gr-head">
          <div class="gr-avatar">{{ avatarChar(g) }}</div>
          <div class="gr-title">
            <div class="gr-name">{{ g.name || '群聊' }}</div>
            <div class="muted">{{ g.group_id }}</div>
          </div>
        </div>
        <div class="gr-meta">
          <span class="badge badge-idle">{{ g.member_count || 0 }} 人</span>
          <span class="muted">最近：{{ lastSender(g) }}</span>
        </div>
        <div class="gr-more muted">{{ sel && sel.group_id === g.group_id ? '收起详情' : '点击查看成员' }}</div>
      </button>
    </div>

    <div v-if="sel" class="panel gr-detail">
      <div class="gr-detail-head">
        <div class="gr-avatar">{{ avatarChar(sel) }}</div>
        <div>
          <strong>{{ sel.name || '群聊' }}</strong>
          <div class="muted">{{ sel.group_id }} · {{ sel.member_count || 0 }} 人</div>
        </div>
        <button class="mini ghost" type="button" @click="sel = null">收起</button>
      </div>
      <ul class="list gr-members">
        <li v-for="m in (sel.members || [])" :key="m.uid">
          <img v-if="m.avatar" :src="m.avatar" class="gr-mavatar" alt="">
          <span v-else class="gr-mavatar gr-mavatar-ph">{{ (m.nickname || '成').slice(0, 1) }}</span>
          <span class="fr-name">{{ m.nickname || m.uid }}</span>
          <span class="gr-role" :class="{ lead: Number(m.role) === 1 }">{{ roleOf(m.role) }}</span>
          <span class="muted">{{ m.uid }}</span>
        </li>
        <li v-if="!(sel.members || []).length" class="empty">无成员数据（群列表仅返回前 100 人，更大群需 cmd=605 分页）</li>
      </ul>
    </div>
  </section>
</template>

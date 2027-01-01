<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { store } from '../../composables/store.js'
import { followFriend, importCookies, loadFriends } from '../../composables/actions.js'

const q = ref('')
const followed = reactive({}) // uid -> true 本会话已回关
const showImport = ref(false)
const importing = ref(false)
const imp = reactive({ cookie_str: '', ts_sign: '', private_key: '', client_cert: '', server_cert: '' })

async function doImport() {
  if (!imp.cookie_str.trim()) { store.friendsDetail = '请粘贴 Cookie 串'; return }
  importing.value = true
  const payload = { ...imp }
  const ok = await importCookies(payload)
  importing.value = false
  if (ok) {
    showImport.value = false
    imp.cookie_str = ''; imp.ts_sign = ''; imp.private_key = ''; imp.client_cert = ''; imp.server_cert = ''
    loadFriends(true)
  }
}

const filtered = computed(() => {
  const s = q.value.trim().toLowerCase()
  const list = store.friends || []
  if (!s) return list
  return list.filter(f =>
    (f.nickname || '').toLowerCase().includes(s) ||
    (f.remark_name || '').toLowerCase().includes(s) ||
    String(f.uid || '').toLowerCase().includes(s))
})

async function doFollow(f) {
  if (!f || followed[f.uid]) return
  if (await followFriend(f)) followed[f.uid] = true
}
// 三态：'' 未回关 | '已回关'（乐观）| '互关' | '已关注'（持久）
function stateOf(f) {
  if (followed[f.uid]) return '已回关'
  const fs = Number(f.follow_status || 0)
  const fs2 = Number(f.follower_status || 0)
  if (fs >= 1 && fs2) return '互关'
  if (fs >= 1) return '已关注'
  return ''
}
function onFocus() {
  const stale = Date.now() - (store.friendsLoadedAt || 0) > 30000
  if ((!store.friends.length || stale) && !store.friendsLoading) loadFriends(true)
}
onMounted(() => {
  const stale = Date.now() - (store.friendsLoadedAt || 0) > 300000
  if (!store.friends.length || stale) loadFriends(!store.friends.length)
})
</script>

<template>
  <section class="page-stack friends-page">
    <div class="toolbar">
      <div class="search-box">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.5-4.5"/></svg>
        <input v-model="q" type="search" placeholder="搜索昵称 / 备注 / UID…" @focus="onFocus">
      </div>
      <div class="toolbar-actions">
        <button type="button" title="强制重拉好友列表，跳过 300s 缓存" @click="loadFriends(true)">刷新</button>
        <button type="button" title="手动导入 www 网页登录 Cookie" @click="showImport = !showImport">
          {{ showImport ? '收起导入' : '导入 Cookie' }}
        </button>
        <span class="muted">{{ store.friends.length }} 位好友</span>
      </div>
    </div>

    <div v-if="showImport" class="panel import-panel">
      <div class="panel-head">
        <div class="panel-title"><span class="panel-dot"></span><h2>导入 www 网页登录 Cookie</h2></div>
        <button class="mini ghost" type="button" @click="showImport = false">取消</button>
      </div>
      <p class="hint-note">浏览器打开 www.douyin.com 登录后复制完整 Cookie 串；票据可自动解析，或手动补填 ts_sign / private_key / client_cert / server_cert。</p>
      <textarea v-model="imp.cookie_str" rows="4" spellcheck="false" placeholder="粘贴 Cookie 串（含 sessionid）"></textarea>
      <div class="import-grid">
        <input v-model="imp.ts_sign" type="text" placeholder="ts_sign（可选）">
        <input v-model="imp.client_cert" type="text" placeholder="client_cert（可选）">
        <input v-model="imp.private_key" type="text" placeholder="private_key（可选）">
        <input v-model="imp.server_cert" type="text" placeholder="server_cert（可选）">
      </div>
      <div class="bar">
        <button class="primary" type="button" :disabled="importing" @click="doImport">{{ importing ? '导入中…' : '导入' }}</button>
        <button type="button" @click="showImport = false">取消</button>
      </div>
    </div>

    <div v-if="store.friendsDetail" class="inline-alert">{{ store.friendsDetail }}</div>

    <div class="friend-grid">
      <div v-for="f in filtered" :key="f.uid" class="friend-card">
        <div class="friend-avatar">
          <img v-if="f.avatar" :src="f.avatar" alt="" @error="$event.target.style.display = 'none'">
          <span>{{ (f.nickname || f.remark_name || '好').slice(0, 1) }}</span>
        </div>
        <div class="friend-info">
          <strong>{{ f.nickname || f.remark_name || '好友' }}</strong>
          <span class="muted">{{ f.uid }}<template v-if="f.sec_uid"> · {{ f.sec_uid }}</template></span>
        </div>
        <button v-if="!stateOf(f)" class="mini fr-follow" type="button" title="回关该好友" @click="doFollow(f)">回关</button>
        <span v-else class="fr-followed">{{ stateOf(f) }}</span>
      </div>
      <div v-if="store.friendsLoading" class="empty-state">加载中…</div>
      <div v-else-if="!filtered.length" class="empty-state">{{ store.friendsDetail || '暂无好友（未登录或拉取失败）' }}</div>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { store } from '../../composables/store.js'
import { followFriend, importCookies, loadFriends } from '../../composables/actions.js'

const q = ref('')
const followed = reactive({})
const showImport = ref(false)
const importing = ref(false)
const imp = reactive({ cookie_str: '', ts_sign: '', private_key: '', client_cert: '', server_cert: '' })

async function doImport() {
  if (!imp.cookie_str.trim()) { store.friendsDetail = '请先粘贴 Cookie'; return }
  importing.value = true
  const ok = await importCookies({ ...imp })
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
function stateOf(f) {
  if (followed[f.uid]) return '已回关'
  const fs = Number(f.follow_status || 0)
  const fs2 = Number(f.follower_status || 0)
  if (fs >= 1 && fs2) return '互相关注'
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
  <section class="stack">
    <div class="toolbar">
      <div class="search">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-4.5-4.5"/></svg>
        <input v-model="q" class="input" type="search" placeholder="搜索昵称 / 备注…" @focus="onFocus">
      </div>
      <div class="toolbar-actions">
        <span class="muted">{{ store.friends.length }} 位好友</span>
        <button class="btn sm" type="button" @click="loadFriends(true)">刷新</button>
        <button class="btn sm" type="button" @click="showImport = !showImport">{{ showImport ? '收起' : '导入网页登录状态' }}</button>
      </div>
    </div>

    <div v-if="showImport" class="card">
      <div class="card-h">
        <div class="card-title">导入网页登录状态</div>
        <button class="btn sm ghost" type="button" @click="showImport = false">取消</button>
      </div>
      <div class="card-b col">
        <p class="hint" style="margin:0">部分好友数据（关注 / 粉丝）需要浏览器打开 www.douyin.com 登录后复制完整 Cookie 串粘贴到这里；下面的票据一般不用填。</p>
        <textarea v-model="imp.cookie_str" class="textarea" rows="4" spellcheck="false" placeholder="粘贴 Cookie 串（含 sessionid）"></textarea>
        <div class="grid2">
          <input v-model="imp.ts_sign" class="input" type="text" placeholder="ts_sign（可选）">
          <input v-model="imp.client_cert" class="input" type="text" placeholder="client_cert（可选）">
          <input v-model="imp.private_key" class="input" type="text" placeholder="private_key（可选）">
          <input v-model="imp.server_cert" class="input" type="text" placeholder="server_cert（可选）">
        </div>
        <div class="row">
          <button class="btn primary" type="button" :disabled="importing" @click="doImport">{{ importing ? '导入中…' : '导入' }}</button>
          <button class="btn" type="button" @click="showImport = false">取消</button>
        </div>
      </div>
    </div>

    <div v-if="store.friendsDetail" class="alert">{{ store.friendsDetail }}</div>

    <div class="people-grid">
      <div v-for="f in filtered" :key="f.uid" class="card person">
        <span class="avatar">{{ (f.nickname || f.remark_name || '好').slice(0, 1) }}</span>
        <div class="person-main">
          <strong>{{ f.nickname || f.remark_name || '好友' }}</strong>
          <small>{{ f.remark_name && f.nickname && f.remark_name !== f.nickname ? '备注：' + f.remark_name : '抖音好友' }}</small>
        </div>
        <button v-if="!stateOf(f)" class="btn sm" type="button" @click="doFollow(f)">回关</button>
        <span v-else class="badge">{{ stateOf(f) }}</span>
      </div>
      <div v-if="store.friendsLoading" class="empty">正在加载好友…</div>
      <div v-else-if="!filtered.length" class="empty">{{ store.friendsDetail || '暂无好友（未登录或还没有好友）' }}</div>
    </div>
  </section>
</template>

<script setup>
import { computed, watch } from 'vue'
import { store, ST_MAP, RECEIVER_STATES, NAV_GROUPS, ICONS, apiGet } from '../composables/store.js'
import logo from '../assets/logo.png'

const st = computed(() => ST_MAP[store.authState] || ST_MAP.idle)
const recvSt = computed(() => RECEIVER_STATES[store.receiver?.state] || RECEIVER_STATES.idle)
const stateLabel = computed(() => st.value[1])
const stateSub = computed(() => {
  if (store.authState === 'ok') return store.profile.nickname || (store.authUid ? ('UID ' + store.authUid) : '已连接')
  return st.value[2]
})
const AV_KEY = 'dyf_avatar_cache'
const avatar = computed(() => store.profile.avatar || readCachedAvatar() || logo)
function readCachedAvatar() {
  try { return localStorage.getItem(AV_KEY) || '' } catch { return '' }
}
function onAvatarLoad(e) {
  try { localStorage.setItem(AV_KEY, e.target.src) } catch (_) { /* ignore */ }
}
function onAvatarError(e) {
  const src = e.target.src || ''
  if (src && !src.startsWith('data:') && store.profile.avatar && src.includes(store.profile.avatar)) {
    store.profile.avatar = ''
  }
  const cached = readCachedAvatar()
  if (cached && src !== cached && !src.startsWith('data:')) e.target.src = cached
  else e.target.src = logo
}

async function loadProfile() {
  if (store.authState !== 'ok') return
  const d = await apiGet('profile')
  if (d && d.profile) store.profile = d.profile
}
watch(() => store.authState, s => { if (s === 'ok') loadProfile() }, { immediate: true })

function go(key) {
  store.tab = key
  store.moreOpen = false
}
</script>

<template>
  <aside class="shell-side">
    <div class="side-brand">
      <div class="brand-logo"><img :src="logo" alt="logo"></div>
      <div class="brand-text">
        <div class="brand-name">私信搬运</div>
        <div class="brand-sub">Douyin DM Mover</div>
      </div>
      <span class="brand-ver">1.51</span>
    </div>

    <nav class="side-nav">
      <div v-for="group in NAV_GROUPS" :key="group.label" class="nav-group">
        <div class="nav-group-label">{{ group.label }}</div>
        <button
          v-for="[key, label] in group.items"
          :key="key"
          class="nav-item"
          :class="{ active: store.tab === key }"
          type="button"
          @click="go(key)"
        >
          <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS[key]"/></svg>
          <span>{{ label }}</span>
          <span v-if="key === 'receiver'" class="nav-live" :class="'dot-' + recvSt[0]"></span>
        </button>
      </div>
    </nav>

    <div class="side-foot">
      <button class="side-recv" type="button" @click="go('receiver')">
        <span class="dot" :class="'dot-' + recvSt[0]"></span>
        <div class="side-recv-text">
          <div class="lbl">Frontier 接收</div>
          <div class="sub">{{ recvSt[1] }}<template v-if="store.receiver?.reconnects"> · 重连 {{ store.receiver.reconnects }}</template></div>
        </div>
      </button>
      <button class="side-user" type="button" title="账号与登录" @click="store.modalOpen = true">
        <img v-if="store.authState === 'ok'" :src="avatar" class="side-avatar" alt="" @load="onAvatarLoad" @error="onAvatarError">
        <span v-else class="side-avatar side-avatar-ph">
          <span class="dot" :class="'dot-' + st[0]"></span>
        </span>
        <div class="side-user-text">
          <div class="lbl">{{ stateLabel }}</div>
          <div class="sub">{{ stateSub }}</div>
        </div>
        <svg class="ic side-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M9 6l6 6-6 6"/></svg>
      </button>
    </div>
  </aside>
</template>

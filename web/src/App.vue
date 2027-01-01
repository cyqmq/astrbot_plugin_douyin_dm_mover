<script setup>
import { computed, watch } from 'vue'
import {
  store, NAV, ST_MAP, RECEIVER_STATES, ICONS, toastMsg, toggleTheme
} from './composables/store.js'
import { loadProfile } from './composables/actions.js'
import LoginModal from './components/LoginModal.vue'
import HomeTab from './components/tabs/HomeTab.vue'
import RulesTab from './components/tabs/RulesTab.vue'
import TemplatesTab from './components/tabs/TemplatesTab.vue'
import RecordsTab from './components/tabs/RecordsTab.vue'
import SettingsTab from './components/tabs/SettingsTab.vue'
import FloatLog from './components/FloatLog.vue'

const TABS = {
  home: HomeTab,
  rules: RulesTab,
  templates: TemplatesTab,
  records: RecordsTab,
  settings: SettingsTab
}

const currentTab = computed(() => TABS[store.tab] || HomeTab)
const recvSt = computed(() => RECEIVER_STATES[store.receiver?.state] || RECEIVER_STATES.idle)
const authSt = computed(() => ST_MAP[store.authState] || ST_MAP.idle)
const avatarText = computed(() => {
  if (store.authState === 'ok') return (store.profile.nickname || '已').slice(0, 1)
  return '登'
})
const accountName = computed(() => {
  if (store.authState === 'ok') return store.profile.nickname || '已登录'
  return authSt.value[1]
})

watch(() => store.authState, s => { if (s === 'ok') loadProfile() }, { immediate: true })

function go(key) { store.tab = key }
function goReceiver() { store.recordsTab = 'receiver'; store.tab = 'records' }
</script>

<template>
  <div class="shell">
    <header class="topbar">
      <div class="topbar-in">
        <button class="brand" type="button" @click="go('home')">
          <img class="brand-logo" src="./assets/logo.png" alt="">
          <span class="brand-text">
            <strong>私信搬运站</strong>
            <span>抖音 → QQ</span>
          </span>
        </button>

        <nav class="nav">
          <button
            v-for="item in NAV" :key="item.key"
            class="nav-btn" :class="{ on: store.tab === item.key }" type="button"
            @click="go(item.key)"
          >
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS[item.icon]"/></svg>
            <span>{{ item.label }}</span>
          </button>
        </nav>

        <div class="topbar-right">
          <button class="live-pill" type="button" title="查看接收状态" @click="goReceiver">
            <span class="dot" :class="'dot-' + recvSt[0] + (recvSt[0] === 'ok' ? ' live' : '')"></span>
            <span>{{ recvSt[1] }}</span>
          </button>
          <button class="icon-btn" type="button" :title="store.theme === 'dark' ? '切换浅色' : '切换深色'" @click="toggleTheme">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path :d="store.theme === 'dark' ? ICONS.sun : ICONS.moon"/></svg>
          </button>
          <button class="avatar-btn" type="button" title="账号与登录" @click="store.modalOpen = true">
            <span class="avatar" :class="{ qq: store.authState !== 'ok' }">{{ avatarText }}</span>
            <span class="avatar-name">{{ accountName }}</span>
          </button>
        </div>
      </div>
    </header>

    <main class="page">
      <component :is="currentTab" />
    </main>

    <nav class="bottom-nav">
      <button
        v-for="item in NAV" :key="item.key"
        :class="{ on: store.tab === item.key }" type="button"
        @click="go(item.key)"
      >
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS[item.icon]"/></svg>
        <span>{{ item.short }}</span>
      </button>
    </nav>
  </div>

  <LoginModal />
  <FloatLog v-if="store.floatLog.enabled" />
  <transition name="toast">
    <div class="toast" :class="{ show: toastMsg.on }">{{ toastMsg.text }}</div>
  </transition>
</template>

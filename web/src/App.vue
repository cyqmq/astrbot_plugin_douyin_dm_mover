<script setup>
import { computed, watch } from 'vue'
import {
  store, TITLES, ICONS, ST_MAP, RECEIVER_STATES, toastMsg, toggleTheme
} from './composables/store.js'
import { refreshAll, loadProfile } from './composables/actions.js'
import LoginModal from './components/LoginModal.vue'
import HomeTab from './components/tabs/HomeTab.vue'
import ReceiverTab from './components/tabs/ReceiverTab.vue'
import MonitorTab from './components/tabs/MonitorTab.vue'
import LogsTab from './components/tabs/LogsTab.vue'
import RoutesTab from './components/tabs/RoutesTab.vue'
import CardsTab from './components/tabs/CardsTab.vue'
import FriendsTab from './components/tabs/FriendsTab.vue'
import GroupsTab from './components/tabs/GroupsTab.vue'
import PolicyTab from './components/tabs/PolicyTab.vue'
import SettingsTab from './components/tabs/SettingsTab.vue'
import FloatLog from './components/FloatLog.vue'

const TABS = {
  home: HomeTab,
  receiver: ReceiverTab,
  monitor: MonitorTab,
  logs: LogsTab,
  routes: RoutesTab,
  cards: CardsTab,
  friends: FriendsTab,
  groups: GroupsTab,
  policy: PolicyTab,
  settings: SettingsTab
}

const NAV_GROUPS = [
  { label: '常用', items: [['home', '首页'], ['receiver', '接收状态'], ['monitor', '消息记录'], ['logs', '运行日志']] },
  { label: '设置', items: [['routes', '转发规则'], ['cards', '消息模板'], ['policy', '限流与过滤'], ['settings', '系统设置']] },
  { label: '账号数据', items: [['friends', '抖音好友'], ['groups', '抖音群聊']] }
]

const title = computed(() => TITLES[store.tab]?.[0] || '')
const sub = computed(() => TITLES[store.tab]?.[1] || '')
const currentTab = computed(() => TABS[store.tab] || HomeTab)
const authSt = computed(() => ST_MAP[store.authState] || ST_MAP.idle)
const recvSt = computed(() => RECEIVER_STATES[store.receiver?.state] || RECEIVER_STATES.idle)
const avatarText = computed(() => (store.profile.nickname || '抖').slice(0, 1))
const userSub = computed(() => {
  if (store.authState === 'ok') return store.profile.nickname || '已登录'
  return authSt.value[2]
})

watch(() => store.authState, s => { if (s === 'ok') loadProfile() }, { immediate: true })

async function onRefresh() {
  if (store.refreshBusy) return
  store.refreshBusy = true
  try { await refreshAll() } finally { store.refreshBusy = false }
}
</script>

<template>
  <div class="app">
    <aside class="side">
      <div class="side-brand">
        <img src="./assets/logo.png" alt="">
        <div class="brand-text">
          <div class="brand-name">私信搬运</div>
          <div class="brand-sub">抖音 → QQ</div>
        </div>
      </div>
      <nav class="side-nav">
        <div v-for="g in NAV_GROUPS" :key="g.label" class="nav-group">
          <div class="nav-label">{{ g.label }}</div>
          <button
            v-for="[key, label] in g.items" :key="key"
            class="nav-item" :class="{ on: store.tab === key }" type="button"
            @click="store.tab = key"
          >
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS[key] || ICONS.home"/></svg>
            <span>{{ label }}</span>
            <span v-if="key === 'receiver'" class="dot" :class="'dot-' + recvSt[0]"></span>
          </button>
        </div>
      </nav>
      <div class="side-foot">
        <button class="side-recv" type="button" @click="store.tab = 'receiver'">
          <span class="dot" :class="'dot-' + recvSt[0]"></span>
          <div>
            <div class="lbl">消息接收</div>
            <div class="sub">{{ recvSt[1] }}</div>
          </div>
        </button>
        <button class="user-btn" type="button" title="账号与登录" @click="store.modalOpen = true">
          <span class="avatar">{{ avatarText }}</span>
          <div class="user-text">
            <div class="lbl">{{ authSt[1] }}</div>
            <div class="sub">{{ userSub }}</div>
          </div>
        </button>
      </div>
    </aside>

    <div class="main">
      <header class="topbar">
        <div>
          <h1>{{ title }}</h1>
          <div class="topbar-sub">{{ sub }}</div>
        </div>
        <div class="topbar-actions">
          <button class="status-chip" type="button" title="打开账号与登录" @click="store.modalOpen = true">
            <span class="dot" :class="'dot-' + authSt[0]"></span>
            <span>{{ authSt[1] }}</span>
          </button>
          <button class="status-chip" type="button" title="查看接收状态" @click="store.tab = 'receiver'">
            <span class="dot" :class="'dot-' + recvSt[0]"></span>
            <span>{{ recvSt[1] }}</span>
          </button>
          <label class="row muted" title="自动刷新">
            <input v-model="store.auto" type="checkbox">
            <span>自动刷新</span>
          </label>
          <select v-model.number="store.autoSec" class="select" style="width:auto;padding:6px 8px" title="刷新间隔">
            <option :value="2">2 秒</option>
            <option :value="5">5 秒</option>
            <option :value="10">10 秒</option>
            <option :value="30">30 秒</option>
          </select>
          <button class="btn icon" type="button" title="立即刷新" @click="onRefresh">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.refresh"/></svg>
          </button>
          <button class="btn icon" type="button" :title="store.theme === 'dark' ? '切换浅色' : '切换深色'" @click="toggleTheme">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path :d="store.theme === 'dark' ? ICONS.sun : ICONS.moon"/></svg>
          </button>
        </div>
      </header>
      <main class="page">
        <component :is="currentTab" />
      </main>
    </div>
  </div>
  <LoginModal />
  <FloatLog v-if="store.floatLog.enabled" />
  <transition name="toast">
    <div class="toast" :class="{ show: toastMsg.on }">{{ toastMsg.text }}</div>
  </transition>
</template>

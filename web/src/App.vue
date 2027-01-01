<script setup>
import { computed } from 'vue'
import {
  store, TITLES, ICONS, ST_MAP, RECEIVER_STATES, toastMsg, toggleTheme
} from './composables/store.js'
import { refreshAll } from './composables/actions.js'
import Sidebar from './components/Sidebar.vue'
import MobileNav from './components/MobileNav.vue'
import LoginModal from './components/LoginModal.vue'
import OverviewTab from './components/tabs/OverviewTab.vue'
import ReceiverTab from './components/tabs/ReceiverTab.vue'
import RoutesTab from './components/tabs/RoutesTab.vue'
import CardsTestTab from './components/tabs/CardsTestTab.vue'
import FriendsTab from './components/tabs/FriendsTab.vue'
import GroupsTab from './components/tabs/GroupsTab.vue'
import PolicyTab from './components/tabs/PolicyTab.vue'
import MonitorTab from './components/tabs/MonitorTab.vue'
import LogsTab from './components/tabs/LogsTab.vue'
import SettingsTab from './components/tabs/SettingsTab.vue'
import FloatLog from './components/FloatLog.vue'

const TABS = {
  overview: OverviewTab,
  receiver: ReceiverTab,
  routes: RoutesTab,
  cards_test: CardsTestTab,
  friends: FriendsTab,
  groups: GroupsTab,
  policy: PolicyTab,
  monitor: MonitorTab,
  logs: LogsTab,
  settings: SettingsTab
}

const title = computed(() => TITLES[store.tab]?.[0] || '')
const sub = computed(() => TITLES[store.tab]?.[1] || '')
const currentTab = computed(() => TABS[store.tab] || OverviewTab)
const authSt = computed(() => ST_MAP[store.authState] || ST_MAP.idle)
const recvSt = computed(() => RECEIVER_STATES[store.receiver?.state] || RECEIVER_STATES.idle)

async function onRefresh() {
  if (store.refreshBusy) return
  store.refreshBusy = true
  try { await refreshAll() } finally { store.refreshBusy = false }
}
</script>

<template>
  <div class="app">
    <Sidebar />
    <div class="shell-main">
      <header class="topbar">
        <div class="topbar-left">
          <button class="icon-btn mobile-menu" title="打开导航" @click="store.moreOpen = true">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path :d="ICONS.menu"/></svg>
          </button>
          <div class="topbar-title">
            <div class="crumb">抖音私信搬运 <span>/</span> {{ title }}</div>
            <h1>{{ title }} <span class="topbar-sub">{{ sub }}</span></h1>
          </div>
        </div>
        <div class="topbar-right">
          <button class="status-chip" :class="'st-' + authSt[0]" title="点击打开登录面板" @click="store.modalOpen = true">
            <span class="dot" :class="'dot-' + authSt[0]"></span>
            <span>{{ authSt[1] }}</span>
          </button>
          <button class="status-chip receiver-chip" :class="'st-' + recvSt[0]" title="查看接收通道" @click="store.tab = 'receiver'">
            <span class="dot" :class="'dot-' + recvSt[0]"></span>
            <span>接收 · {{ recvSt[1] }}</span>
          </button>
          <label class="auto-toggle" title="自动刷新">
            <input type="checkbox" v-model="store.auto">
            <span>自动</span>
          </label>
          <select v-model.number="store.autoSec" class="interval-select" title="自动刷新间隔（秒）">
            <option :value="2">2s</option>
            <option :value="5">5s</option>
            <option :value="10">10s</option>
            <option :value="30">30s</option>
            <option :value="60">60s</option>
          </select>
          <button class="icon-btn" :class="{ spinning: store.refreshBusy }" title="立即刷新" @click="onRefresh">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.refresh"/></svg>
          </button>
          <button class="icon-btn" :title="store.theme === 'dark' ? '切换浅色' : '切换深色'" @click="toggleTheme">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
              <path :d="store.theme === 'dark' ? ICONS.sun : ICONS.moon"/>
            </svg>
          </button>
        </div>
      </header>
      <main class="page" :class="{ 'page-flush': store.tab === 'cards_test' }">
        <component :is="currentTab" />
      </main>
    </div>
    <MobileNav />
  </div>
  <LoginModal />
  <FloatLog v-if="store.floatLog.enabled" />
  <transition name="toast">
    <div v-if="toastMsg.on" id="toast" class="toast-show">{{ toastMsg.text }}</div>
  </transition>
</template>

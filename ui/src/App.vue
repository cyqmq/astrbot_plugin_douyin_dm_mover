<script setup>
// 2.0 界面外壳：顶栏（品牌 + 导航 + 全局状态芯片 + 主题切换）、页面切换、轮询、轻提示、登录弹窗与账号抽屉。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { togglePreviewTheme } from './api.js'
import { goPage, openDrawer, openLogin, refreshCore, refreshLive, store, toast, ui } from './store.js'
import Icon from './components/Icon.vue'
import AccountDrawer from './components/AccountDrawer.vue'
import LoginModal from './components/LoginModal.vue'
import HomePage from './pages/HomePage.vue'
import RulesPage from './pages/RulesPage.vue'
import TemplatesPage from './pages/TemplatesPage.vue'
import RecordsPage from './pages/RecordsPage.vue'
import SettingsPage from './pages/SettingsPage.vue'

const NAV = [
  { key: 'home', label: '首页', icon: 'home' },
  { key: 'rules', label: '转发规则', icon: 'rules' },
  { key: 'templates', label: '消息模板', icon: 'templates' },
  { key: 'records', label: '记录', icon: 'records' },
  { key: 'settings', label: '设置', icon: 'settings' },
]
const PAGES = {
  home: HomePage,
  rules: RulesPage,
  templates: TemplatesPage,
  records: RecordsPage,
  settings: SettingsPage,
}
const currentPage = computed(() => PAGES[ui.page] || HomePage)
// 本地预览横幅：小胶囊，可关闭（只是提示，不影响页面功能）
const previewHidden = ref(false)

// ---------------------------------------------------------------------------
// 主题
// ---------------------------------------------------------------------------
function initialTheme() {
  const attr = document.documentElement.getAttribute('data-theme')
  if (attr === 'dark' || attr === 'light') return attr
  try {
    const saved = localStorage.getItem('dyf-theme')
    if (saved === 'dark' || saved === 'light') return saved
  } catch (e) {
    // 沙箱里可能不让用 localStorage，忽略
  }
  try {
    if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) return 'dark'
  } catch (e) {
    // 忽略
  }
  return 'light'
}
const theme = ref(initialTheme())

function setTheme(next) {
  theme.value = next === 'dark' ? 'dark' : 'light'
  document.documentElement.setAttribute('data-theme', theme.value)
  if (!store.preview) {
    try {
      localStorage.setItem('dyf-theme', theme.value)
    } catch (e) {
      // 忽略
    }
  }
}

function toggleTheme() {
  if (store.preview) {
    const next = togglePreviewTheme()
    theme.value = next === 'dark' ? 'dark' : 'light'
    return
  }
  setTheme(theme.value === 'dark' ? 'light' : 'dark')
}

// ---------------------------------------------------------------------------
// 顶栏全局状态芯片
// ---------------------------------------------------------------------------
const chip = computed(() => {
  const s = store.status
  if (!s) return { tone: 'muted', text: '读取中', pending: 0 }
  const a = s.account || {}
  const r = s.receiver || {}
  const hb = s.heartbeat || {}
  const pending = Number(s.pending_count || 0)
  const st = a.state || 'stopped'
  let tone = 'muted'
  let text = '未登录'
  if (st === 'online') {
    tone = 'ok'
    text = '运行中'
    if (r.state === 'reconnecting') {
      tone = 'warn'
      text = '正在重连'
    } else if (hb.worker_running === false) {
      tone = 'warn'
      text = '发送暂停'
    } else if (pending > 0) {
      tone = 'warn'
    }
  } else if (st === 'logging_in') {
    tone = 'info'
    text = '正在登录'
  } else if (st === 'reconnecting') {
    tone = 'warn'
    text = '正在重连'
  } else if (st === 'needs_login') {
    tone = 'bad'
    text = '需要重新登录'
  }
  return { tone, text, pending }
})

// ---------------------------------------------------------------------------
// 本地预览专用：地址后加 #dark / #drawer / #login / #records / #logs / #settings / #advanced / #rules / #templates
// ---------------------------------------------------------------------------
function applyHash() {
  const hash = String(window.location.hash || '').replace('#', '')
  if (!hash) return
  const parts = hash.split(',').map((x) => x.trim()).filter(Boolean)
  if (store.preview && parts.includes('dark')) setTheme('dark')
  if (parts.includes('rules')) goPage('rules')
  else if (parts.includes('templates')) goPage('templates')
  else if (parts.includes('records')) goPage('records')
  else if (parts.includes('logs')) goPage('records', { recordsTab: 'logs' })
  else if (parts.includes('settings')) goPage('settings')
  else if (parts.includes('advanced')) goPage('settings', { advanced: true })
  if (parts.includes('drawer')) openDrawer()
  if (parts.includes('login')) openLogin()
}

// ---------------------------------------------------------------------------
// 读取与轮询
// ---------------------------------------------------------------------------
const loading = ref(true)

async function retryLoad() {
  loading.value = true
  await refreshCore()
  loading.value = false
}

let pollTimer = null

onMounted(async () => {
  const attr = document.documentElement.getAttribute('data-theme')
  if (attr === 'dark' || attr === 'light') theme.value = attr
  else setTheme(theme.value)
  await refreshCore()
  loading.value = false
  applyHash()
  pollTimer = setInterval(() => {
    refreshLive()
  }, 4000)
})

onBeforeUnmount(() => {
  clearInterval(pollTimer)
})
</script>

<template>
  <div class="app">
    <header class="topbar">
      <div class="topbar-in" :class="{ 'topbar-wide': ui.page === 'templates' }">
        <div class="brand">
          <span class="brand-logo"><Icon name="bolt" :size="16" /></span>
          <span class="brand-name">抖音消息搬运</span>
          <span class="brand-tag">控制台</span>
        </div>
        <nav class="nav" aria-label="页面">
          <button
            v-for="n in NAV"
            :key="n.key"
            class="nav-item"
            :class="{ on: ui.page === n.key }"
            :aria-current="ui.page === n.key ? 'page' : undefined"
            @click="goPage(n.key)"
          >
            <Icon :name="n.icon" :size="16" /><span>{{ n.label }}</span>
          </button>
        </nav>
        <div class="topbar-right">
          <button class="status-chip" :class="'tone-' + chip.tone" title="账号与连接" @click="openDrawer">
            <span class="sdot"></span>
            <span class="status-text">{{ chip.text }}</span>
            <span v-if="chip.pending" class="chip-badge">{{ chip.pending }} 条待处理</span>
          </button>
          <button class="icon-btn theme-btn" :title="theme === 'dark' ? '切换到浅色' : '切换到深色'" @click="toggleTheme">
            <Icon :name="theme === 'dark' ? 'sun' : 'moon'" :size="18" />
          </button>
        </div>
      </div>
    </header>

    <main class="main" :class="{ 'main-wide': ui.page === 'templates' }">
      <div v-if="store.preview && !previewHidden" class="preview-bar">
        <span>本地预览 · {{ store.previewKind === 'empty' ? '空数据' : '假数据' }}（不会发真实消息）</span>
        <button class="preview-close" type="button" aria-label="关闭预览提示" title="关闭提示" @click="previewHidden = true">
          <Icon name="close" :size="12" />
        </button>
      </div>
      <div v-if="store.loadError" class="callout bad">
        <Icon name="alert" :size="16" />
        <span>{{ store.loadError }}</span>
        <button class="btn small" @click="retryLoad">重试</button>
      </div>
      <div v-if="loading || !store.ready" class="card loading">正在读取…</div>
      <component :is="currentPage" v-else />
    </main>

    <AccountDrawer />
    <LoginModal />

    <div v-if="toast.on" class="toast" :class="'tone-' + toast.tone" role="status">{{ toast.text }}</div>
  </div>
</template>

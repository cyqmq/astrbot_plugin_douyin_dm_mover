<script setup>
import { computed } from 'vue'
import { store, apiGet, apiPost, apiPostBody, toast, ST_MAP, RECEIVER_STATES, ICONS } from '../composables/store.js'
import { refreshAll } from '../composables/actions.js'

const isLoggedIn = computed(() => store.authState === 'ok')
const title = computed(() => isLoggedIn.value ? '账号与连接' : '扫码登录')
const authSt = computed(() => ST_MAP[store.authState] || ST_MAP.idle)
const recvSt = computed(() => RECEIVER_STATES[store.receiver?.state] || RECEIVER_STATES.idle)
const qrDetail = computed(() => {
  if (isLoggedIn.value) return store.authUid ? ('UID ' + store.authUid) : '已连接，正常搬运转发'
  return store.qrDetail || '等待生成二维码'
})

async function refreshQr() {
  const d = await apiGet('qrcode')
  store.qrDetail = (d && d.detail) || ''
  store.qr = (d && d.qr) || ''
}
async function onRefresh() {
  const d = await apiPost('login')
  toast((d && d.detail) || '已触发')
  await refreshQr()
}
async function onLogout() {
  const d = await apiPost('logout')
  toast((d && d.detail) || '已登出')
  await refreshAll()
}
async function onReload() {
  toast('正在重载插件 …')
  const d = await apiPost('reload')
  toast((d && d.detail) || (d && d.ok ? '重载中' : '重载失败'))
}
async function onMfa() {
  const code = store.mfaCode.trim()
  if (!code) { toast('请输入验证码'); return }
  const d = await apiPostBody('mfa', { code })
  toast((d && d.detail) || (d && d.ok ? '已提交' : '提交失败'))
  store.mfaCode = ''
}
</script>

<template>
  <div class="modal-mask" :class="{ open: store.modalOpen }" @click.self="store.modalOpen = false">
    <div class="modal login-modal">
      <button class="modal-x" title="关闭" type="button" @click="store.modalOpen = false">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path :d="ICONS.close"/></svg>
      </button>

      <div class="login-hero">
        <div class="login-hero-badge">
          <span class="dot" :class="'dot-' + authSt[0]"></span>{{ authSt[1] }}
        </div>
        <h2>{{ title }}</h2>
        <p class="login-hero-sub">Desktop Frontier 接收协议 · pbbp2 / LZ4 / QoS2 游标</p>
        <div class="login-status-list">
          <div class="login-status-row">
            <span>登录账号</span>
            <strong>{{ store.profile.nickname || (store.authUid ? ('UID ' + store.authUid) : '—') }}</strong>
          </div>
          <div class="login-status-row">
            <span>接收通道</span>
            <strong><span class="dot" :class="'dot-' + recvSt[0]"></span>{{ recvSt[1] }}</strong>
          </div>
          <div class="login-status-row">
            <span>登录后端</span>
            <strong>{{ store.status.login_backend_active || store.status.login_backend || '—' }}</strong>
          </div>
        </div>
      </div>

      <div class="modal-body login-body">
        <div id="mQr" class="qr-box">
          <div v-if="isLoggedIn" class="qr-ok">
            <span class="qr-ok-icon">
              <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.check"/></svg>
            </span>
            <strong>已登录</strong>
            <span class="muted">{{ store.authUid ? ('UID ' + store.authUid) : '连接正常' }}</span>
          </div>
          <img v-else-if="store.qr" :src="store.qr" alt="登录二维码">
          <div v-else class="ph">{{ store.qrDetail || '暂无二维码' }}</div>
        </div>

        <div class="modal-actions">
          <div class="note">{{ qrDetail }}</div>
          <button v-if="!isLoggedIn" class="primary" type="button" @click="onRefresh">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.refresh"/></svg>
            刷新二维码
          </button>
          <button v-if="!isLoggedIn" type="button" @click="refreshQr">读取当前二维码</button>
          <button type="button" @click="onReload">重载插件</button>
          <button class="danger" type="button" @click="onLogout">登出并清除会话</button>
        </div>
      </div>

      <div class="modal-foot login-foot">
        <span class="muted">短信验证码</span>
        <input v-model="store.mfaCode" type="text" placeholder="输入验证码后回车" @keydown.enter="onMfa">
        <button type="button" @click="onMfa">提交</button>
      </div>
    </div>
  </div>
</template>

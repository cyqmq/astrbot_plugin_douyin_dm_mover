<script setup>
import { computed } from 'vue'
import { store, apiGet, apiPost, apiPostBody, toast, ST_MAP, RECEIVER_STATES, ICONS } from '../composables/store.js'
import { refreshAll } from '../composables/actions.js'

const isLoggedIn = computed(() => store.authState === 'ok')
const title = computed(() => isLoggedIn.value ? '账号与连接' : '扫码登录')
const authSt = computed(() => ST_MAP[store.authState] || ST_MAP.idle)
const recvSt = computed(() => RECEIVER_STATES[store.receiver?.state] || RECEIVER_STATES.idle)
const accountName = computed(() => {
  if (!isLoggedIn.value) return '—'
  return store.profile.nickname || '已登录'
})
const pillCls = computed(() => ({ ok: 'pill-ok', bad: 'pill-bad', warn: 'pill-warn' }[authSt.value[0]] || ''))

async function refreshQr() {
  const d = await apiGet('qrcode')
  store.qrDetail = (d && d.detail) || ''
  store.qr = (d && d.qr) || ''
}
async function onRefresh() {
  const d = await apiPost('login')
  toast((d && d.detail) || '已开始获取二维码')
  await refreshQr()
}
async function onLogout() {
  const d = await apiPost('logout')
  toast((d && d.detail) || '已退出登录')
  store.profile = { uid: '', nickname: '', avatar: '' }
  await refreshAll()
}
async function onReload() {
  toast('正在重新加载插件…')
  const d = await apiPost('reload')
  toast((d && d.detail) || (d && d.ok ? '正在重新加载' : '重新加载失败'))
}
async function onMfa() {
  const code = store.mfaCode.trim()
  if (!code) { toast('请输入短信验证码'); return }
  const d = await apiPostBody('mfa', { code })
  toast((d && d.detail) || (d && d.ok ? '已提交' : '提交失败'))
  store.mfaCode = ''
}
</script>

<template>
  <div class="modal-mask" :class="{ open: store.modalOpen }" @click.self="store.modalOpen = false">
    <div class="modal">
      <button class="modal-x" title="关闭" type="button" @click="store.modalOpen = false">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path :d="ICONS.close"/></svg>
      </button>

      <div class="login-head">
        <span class="pill pill-lg" :class="pillCls">
          <span class="dot" :class="'dot-' + authSt[0]"></span>{{ authSt[1] }}
        </span>
        <h2>{{ title }}</h2>
        <p>{{ isLoggedIn ? '账号已登录，私信会自动搬运到 QQ' : '用抖音 App 扫一扫登录' }}</p>
      </div>

      <div class="login-body">
        <div class="qr-box">
          <div v-if="isLoggedIn" class="qr-ok">
            <span class="ok-icon">
              <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.check"/></svg>
            </span>
            <strong>{{ accountName }}</strong>
            <span class="muted">{{ recvSt[1] }}</span>
          </div>
          <img v-else-if="store.qr" :src="store.qr" alt="登录二维码">
          <div v-else class="ph">{{ store.qrDetail || '还没有二维码，点下方「刷新二维码」' }}</div>
        </div>

        <div class="kv">
          <div class="kv-row"><span>登录账号</span><strong>{{ accountName }}</strong></div>
          <div class="kv-row">
            <span>消息接收</span>
            <strong class="row"><span class="dot" :class="'dot-' + recvSt[0]"></span>{{ recvSt[1] }}</strong>
          </div>
        </div>

        <div v-if="store.mfaWaiting" class="mfa-box">
          <strong>抖音要求短信验证码</strong>
          <span class="hint">验证码已发到手机上{{ store.mfaMobile ? '（' + store.mfaMobile + '）' : '' }}，填好后点提交即可继续登录。</span>
          <div class="row">
            <input v-model="store.mfaCode" class="input" type="text" inputmode="numeric" placeholder="输入短信验证码" @keydown.enter="onMfa">
            <button class="btn primary" type="button" @click="onMfa">提交</button>
          </div>
        </div>

        <div class="row wrap">
          <template v-if="!isLoggedIn">
            <button class="btn primary" type="button" @click="onRefresh">
              <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.refresh"/></svg>
              刷新二维码
            </button>
            <button class="btn" type="button" @click="refreshQr">读取当前二维码</button>
          </template>
          <button class="btn" type="button" @click="onReload">重新加载插件</button>
          <button v-if="isLoggedIn" class="btn danger" type="button" @click="onLogout">退出登录</button>
        </div>
        <div v-if="!isLoggedIn" class="hint">{{ store.qrDetail }}</div>
      </div>
    </div>
  </div>
</template>

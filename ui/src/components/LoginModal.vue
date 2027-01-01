<script setup>
// 扫码登录弹窗：打开后生成二维码并轮询账号状态；需要短信验证码时直接在这里输入。
import { computed, onBeforeUnmount, reactive, watch } from 'vue'
import { apiPost } from '../api.js'
import { loadStatus, notify, store, ui } from '../store.js'

const state = reactive({ qr: null, detail: '', failed: false, loading: false, code: '', submitting: false })
let timer = null

const acct = computed(() => (store.status && store.status.account) || {})
const open = computed(() => ui.login)

watch(open, (v) => {
  if (v) start()
  else stop()
})

function start() {
  state.qr = null
  state.detail = ''
  state.failed = false
  state.code = ''
  fetchQr()
  clearInterval(timer)
  timer = setInterval(poll, 2000)
}

function stop() {
  clearInterval(timer)
  timer = null
}

onBeforeUnmount(stop)

async function fetchQr() {
  state.failed = false
  state.loading = true
  state.detail = '正在生成二维码…'
  const res = await apiPost('account/qrcode', {})
  state.loading = false
  state.qr = res.qr || null
  state.failed = !res.ok
  state.detail =
    (res.qr && res.qr.detail) ||
    res.detail ||
    (res.ok ? '请用抖音 App 扫码登录' : '二维码没有生成成功，请重试')
}

async function poll() {
  await loadStatus()
  const a = acct.value
  if (a.state === 'online') {
    notify('登录成功，已开始搬运')
    ui.login = false
    return
  }
  if (state.qr && state.qr.state === 'expired') {
    state.failed = true
    state.detail = '二维码已过期，请点「刷新二维码」'
  } else if (state.qr && state.qr.state === 'scanned') {
    state.detail = '已扫码，请在手机上确认登录'
  } else if (a.mfa_waiting) {
    state.detail = `请输入手机收到的验证码（${a.mfa_mobile || '请查看手机'}）`
  }
}

async function submitCode() {
  const code = String(state.code || '').trim()
  if (!code) {
    notify('请输入手机收到的验证码', 'bad')
    return
  }
  state.submitting = true
  const res = await apiPost('account/login', { code })
  state.submitting = false
  notify(res.detail || (res.ok ? '验证码已提交' : '验证码没有提交成功'), res.ok ? 'ok' : 'bad')
  if (res.ok) state.code = ''
  loadStatus()
}

function close() {
  ui.login = false
}
</script>

<template>
  <div v-if="open" class="mask" @click.self="close">
    <div class="modal" role="dialog" aria-modal="true" aria-label="扫码登录抖音">
      <div class="modal-head">
        <h2>扫码登录抖音</h2>
        <button class="icon-btn" title="关闭" @click="close">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18" /></svg>
        </button>
      </div>
      <p class="hint">用抖音 App 扫下面的二维码，并在手机上确认登录。</p>
      <div class="qr-box">
        <img v-if="state.qr && state.qr.image_base64" :src="'data:image/png;base64,' + state.qr.image_base64" alt="登录二维码" />
        <p v-else-if="state.qr && state.qr.url" class="qr-url">{{ state.qr.url }}</p>
        <p v-else class="hint">正在生成二维码…</p>
      </div>
      <p class="result" :class="{ bad: state.failed }">{{ state.detail }}</p>
      <form v-if="acct.mfa_waiting" class="mfa" @submit.prevent="submitCode">
        <label for="login-code">手机收到的验证码（{{ acct.mfa_mobile || '请查看手机' }}）</label>
        <div class="mfa-row">
          <input id="login-code" v-model.trim="state.code" class="input" inputmode="numeric" maxlength="8" placeholder="例如 123456" />
          <button class="btn primary" type="submit" :disabled="state.submitting">{{ state.submitting ? '提交中…' : '提交验证码' }}</button>
        </div>
      </form>
      <div class="modal-actions">
        <button class="btn" :disabled="state.loading" @click="fetchQr">{{ state.loading ? '正在生成…' : '刷新二维码' }}</button>
        <button class="btn" @click="close">关闭</button>
      </div>
    </div>
  </div>
</template>

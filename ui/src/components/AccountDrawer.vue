<script setup>
// 「账号与连接」抽屉：抖音账号状态、登录 / 重连 / 退出、接收、QQ 发送通道、队列与心跳、立即补拉。
import { computed, ref } from 'vue'
import { apiPost } from '../api.js'
import { fmtClock, fmtGap, fmtRelative, fmtTime } from '../shared.js'
import { notify, openLogin, recoverNow, refreshLive, store, ui } from '../store.js'
import Icon from './Icon.vue'

const busy = ref('')
const recoverText = ref('')
const recoverOk = ref(true)
const confirmLogout = ref(false)

const status = computed(() => store.status || {})
const acct = computed(() => status.value.account || {})
const recv = computed(() => status.value.receiver || {})
const queue = computed(() => status.value.queue || { pending: 0, failed: 0, ignored: 0, retrying: 0 })
const hb = computed(() => status.value.heartbeat || {})
const channels = computed(() => status.value.channels || [])
const state = computed(() => acct.value.state || 'stopped')
const nickname = computed(() => String(acct.value.nickname || '').trim())

const STATE_TONE = {
  online: 'ok',
  logging_in: 'info',
  reconnecting: 'warn',
  needs_login: 'bad',
  stopped: 'muted',
}
const tone = computed(() => STATE_TONE[state.value] || 'muted')

const canReconnect = computed(() => ['online', 'reconnecting', 'logging_in'].includes(state.value))
const canLogout = computed(() => ['online', 'reconnecting', 'logging_in', 'needs_login'].includes(state.value))
const now = computed(() => Date.now() / 1000)

function close() {
  ui.drawer = false
  confirmLogout.value = false
}

async function reconnect() {
  if (busy.value) return
  busy.value = 'reconnect'
  const res = await apiPost('account/reconnect', {})
  busy.value = ''
  notify(res.detail || (res.ok ? '已重新连接' : '重连没有成功'), res.ok ? 'ok' : 'bad')
  refreshLive()
}

function askLogout() {
  if (busy.value) return
  confirmLogout.value = true
}

async function logout() {
  if (busy.value) return
  busy.value = 'logout'
  const res = await apiPost('account/logout', {})
  busy.value = ''
  confirmLogout.value = false
  notify(res.detail || (res.ok ? '已退出登录' : '退出登录没有成功'), res.ok ? 'ok' : 'bad')
  refreshLive()
}

async function runRecover() {
  if (busy.value) return
  busy.value = 'recover'
  const res = await recoverNow()
  busy.value = ''
  recoverOk.value = !!res.ok
  recoverText.value = res.detail || (res.ok ? '断线补回完成（只记录，不转发）' : '断线补回没有完成，请稍后再试')
  notify(recoverText.value, res.ok ? 'ok' : 'bad')
  refreshLive()
}
</script>

<template>
  <div v-if="ui.drawer" class="mask drawer-mask" @click.self="close">
    <aside class="drawer" role="dialog" aria-modal="true" aria-label="账号与连接">
      <div class="drawer-head">
        <h2>账号与连接</h2>
        <button class="icon-btn" title="关闭" @click="close"><Icon name="close" :size="18" /></button>
      </div>

      <div class="drawer-body">
        <!-- 抖音账号 -->
        <section class="drawer-sec">
          <h3>抖音账号</h3>
          <div class="acct">
            <span class="avatar" :class="'tone-' + tone">{{ nickname ? nickname.slice(0, 1) : '抖' }}</span>
            <div class="acct-main">
              <strong>{{ nickname || '还没有登录' }}</strong>
              <div class="acct-sub">
                <span class="badge" :class="'b-' + tone">{{ acct.state_text || '未启动' }}</span>
                <span v-if="acct.mfa_waiting" class="badge b-info">等待验证码</span>
              </div>
            </div>
          </div>
          <p v-if="acct.last_error" class="callout bad small">
            <Icon name="alert" :size="15" /><span>{{ acct.last_error }}</span>
          </p>
          <div class="drawer-actions">
            <button v-if="state === 'online' || state === 'reconnecting'" class="btn primary" :disabled="!!busy || !canReconnect" @click="reconnect">
              {{ busy === 'reconnect' ? '正在连接…' : '重新连接' }}
            </button>
            <button v-if="state === 'stopped' || state === 'needs_login'" class="btn primary" @click="openLogin">
              {{ state === 'needs_login' ? '重新扫码登录' : '扫码登录' }}
            </button>
            <button v-if="state === 'logging_in'" class="btn" @click="openLogin">查看登录二维码</button>
            <button v-if="canLogout" class="btn danger" :disabled="!!busy" @click="askLogout">
              退出登录
            </button>
          </div>
        </section>

        <!-- 消息接收 -->
        <section class="drawer-sec">
          <h3>消息接收</h3>
          <div class="kv-grid">
            <div><span>接收状态</span><strong>{{ recv.state_text || '—' }}</strong></div>
            <div><span>最近收到消息</span><strong>{{ recv.last_message_at ? fmtRelative(recv.last_message_at, now) : '还没有' }}</strong></div>
            <div v-if="recv.connected_at"><span>连接了</span><strong>{{ fmtGap(now - recv.connected_at) }}</strong></div>
            <div><span>收到 / 重复 / 错误 / 重连</span><strong>{{ recv.messages || 0 }} / {{ recv.duplicates || 0 }} / {{ recv.errors || 0 }} / {{ recv.reconnects || 0 }}</strong></div>
          </div>
          <p v-if="recv.state === 'reconnecting'" class="hint">正在重新连接抖音，恢复后会自动继续接收。</p>
        </section>

        <!-- QQ 发送通道 -->
        <section class="drawer-sec">
          <h3>QQ 发送通道</h3>
          <p v-if="!channels.length" class="hint">AstrBot 里还没有可用的 QQ 平台，请先在 AstrBot 里配置 NapCat（QQ）或 QQ 官方机器人。</p>
          <ul class="channels">
            <li v-for="c in channels" :key="c.adapter_id" class="channel" :class="{ off: !c.available }">
              <div class="channel-head">
                <strong>{{ c.name || c.adapter_id }}</strong>
                <span v-if="c.official" class="badge b-info">官方</span>
                <span v-if="!c.available" class="badge b-warn">当前不可用</span>
              </div>
              <p class="channel-meta">
                <span>已发送 {{ c.sent || 0 }} 条</span>
                <span :class="{ bad: c.failed > 0 }">失败 {{ c.failed || 0 }} 条</span>
                <span v-if="c.last_success_at">最近成功 {{ fmtRelative(c.last_success_at, now) }}</span>
              </p>
              <p v-if="c.last_error" class="channel-err">最近失败：{{ c.last_error }}<template v-if="c.last_error_at">（{{ fmtTime(c.last_error_at) }}）</template></p>
              <p v-if="!c.available" class="hint">AstrBot 里现在没有这个平台，发到它的目标会失败。</p>
            </li>
          </ul>
        </section>

        <!-- 队列与心跳 -->
        <section class="drawer-sec">
          <h3>发送队列与心跳</h3>
          <div class="kv-grid">
            <div><span>待发送</span><strong>{{ queue.pending || 0 }} 条</strong></div>
            <div><span>等待重试</span><strong>{{ queue.retrying || 0 }} 条</strong></div>
            <div><span>发送失败</span><strong :class="{ bad: queue.failed > 0 }">{{ queue.failed || 0 }} 条<template v-if="queue.ignored">（已忽略 {{ queue.ignored }}）</template></strong></div>
            <div><span>发送线程</span><strong :class="{ bad: hb.worker_running === false }">{{ hb.worker_running ? '运行中' : '未运行' }}</strong></div>
            <div><span>最近一次处理</span><strong>{{ hb.last_tick ? `${fmtClock(hb.last_tick)}（${fmtRelative(hb.last_tick, now)}）` : '还没有运行过' }}</strong></div>
          </div>
        </section>

        <!-- 断线补回 -->
        <section class="drawer-sec">
          <h3>断线补回</h3>
          <p class="hint">断线期间漏掉的消息只补记录、不转发，避免重复刷屏；补回的内容会显示在「记录 → 断线补回」里，也不计入「收到」。</p>
          <div class="drawer-actions">
            <button class="btn" :disabled="!!busy" @click="runRecover">{{ busy === 'recover' ? '正在补回…' : '立即补回一次' }}</button>
          </div>
          <p v-if="recoverText" class="result" :class="{ bad: !recoverOk }">{{ recoverText }}</p>
        </section>
      </div>
    </aside>
  </div>

  <div v-if="confirmLogout" class="mask" @click.self="confirmLogout = false">
    <div class="modal modal-small" role="dialog" aria-modal="true" aria-label="退出抖音登录">
      <div class="modal-head">
        <h2>退出抖音登录？</h2>
        <button class="icon-btn" title="关闭" @click="confirmLogout = false"><Icon name="close" :size="18" /></button>
      </div>
      <p class="hint">退出后需要重新扫码才能继续搬运；已经设好的转发规则、消息模板和记录都不会丢。</p>
      <div class="modal-actions">
        <button class="btn" :disabled="!!busy" @click="confirmLogout = false">取消</button>
        <button class="btn danger" :disabled="!!busy" @click="logout">{{ busy === 'logout' ? '正在退出…' : '退出登录' }}</button>
      </div>
    </div>
  </div>
</template>

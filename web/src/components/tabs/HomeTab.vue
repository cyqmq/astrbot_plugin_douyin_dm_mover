<script setup>
import { computed, ref } from 'vue'
import { store, ST_MAP, RECEIVER_STATES, typeName, fmtTs, fmtRel, umoText, ICONS } from '../../composables/store.js'
import { triggerRecovery } from '../../composables/actions.js'

const st = computed(() => store.status || {})
const recv = computed(() => store.receiver || {})
const authSt = computed(() => ST_MAP[store.authState] || ST_MAP.idle)
const recvSt = computed(() => RECEIVER_STATES[recv.value.state] || RECEIVER_STATES.idle)
const recovering = ref(false)

const failedCount = computed(() => (store.records || []).filter(x => !x.ok).length)
const accountName = computed(() => {
  if (store.authState !== 'ok') return '未登录'
  return store.profile.nickname || '已登录'
})

const stats = computed(() => [
  { label: '登录账号', value: accountName.value, sub: store.authState === 'ok' ? '抖音账号正常' : '点右上角登录', dot: authSt.value[0] },
  { label: '消息接收', value: recvSt.value[1], sub: recv.value.last_frame_ts ? '最近收到消息 ' + fmtRel(recv.value.last_frame_ts) : '还没有收到消息', dot: recvSt.value[0] },
  { label: '转发规则', value: (st.value.routes || 0) + ' 条', sub: (store.templateCards || []).length + ' 张模板卡', dot: (st.value.routes || 0) ? 'ok' : 'idle' },
  { label: '搬运记录', value: String((store.records || []).length), sub: failedCount.value ? failedCount.value + ' 条失败' : '没有失败', dot: failedCount.value ? 'warn' : 'ok' }
])

const recentRecords = computed(() => (store.records || []).slice(0, 8))
const recentSenders = computed(() => (store.senders || []).slice(0, 6))

async function onRecover() {
  if (recovering.value) return
  recovering.value = true
  try { await triggerRecovery() } finally { recovering.value = false }
}
</script>

<template>
  <section class="stack">
    <div class="hero">
      <div>
        <div class="hero-eyebrow">
          <span class="dot" :class="'dot-' + authSt[0]"></span>
          {{ authSt[1] }} · {{ recvSt[1] }}
        </div>
        <h2 class="hero-title">抖音私信自动搬到 QQ</h2>
        <p class="hero-desc">
          收到的抖音私信会按「转发规则」匹配，套用「消息模板」，自动发到指定的 QQ 群或私聊。
          <template v-if="recv.connected">现在接收正常，最近一次收到消息是 {{ fmtRel(recv.last_frame_ts) }}。</template>
          <template v-else>当前接收状态：{{ recvSt[1] }}。</template>
        </p>
        <div class="hero-actions">
          <button class="btn primary" type="button" @click="store.modalOpen = true">
            {{ store.authState === 'ok' ? '查看账号' : '扫码登录' }}
          </button>
          <button class="btn" type="button" @click="store.tab = 'routes'">设置转发规则</button>
          <button class="btn" type="button" @click="store.tab = 'cards'">编辑消息模板</button>
          <button class="btn" type="button" :disabled="recovering" @click="onRecover">
            {{ recovering ? '补拉中…' : '补拉漏掉的消息' }}
          </button>
        </div>
      </div>
    </div>

    <div class="grid4">
      <div v-for="s in stats" :key="s.label" class="card stat">
        <div class="stat-label"><span class="dot" :class="'dot-' + s.dot"></span>{{ s.label }}</div>
        <div class="stat-value">{{ s.value }}</div>
        <div class="stat-sub">{{ s.sub }}</div>
      </div>
    </div>

    <div class="grid2">
      <div class="card">
        <div class="card-h">
          <div class="card-title">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.monitor"/></svg>
            最近搬运
          </div>
          <button class="btn sm ghost" type="button" @click="store.tab = 'monitor'">查看全部</button>
        </div>
        <div class="card-b">
          <div class="list">
            <div v-for="x in recentRecords" :key="x.ts + x.peer + x.target" class="list-item">
              <span class="item-ico" :class="x.ok ? 'ok' : 'bad'">{{ x.ok ? '✓' : '!' }}</span>
              <div class="item-main">
                <div class="item-title">
                  <strong>{{ x.peer || '未知来源' }}</strong>
                  <span class="badge">{{ typeName(x.type) }}</span>
                  <span class="badge" :class="x.ok ? 'badge-ok' : 'badge-bad'">{{ x.ok ? '成功' : '失败' }}</span>
                </div>
                <div class="item-sub">{{ fmtTs(x.ts) }} · 发到 {{ umoText(x.target) }}</div>
                <div v-if="x.error" class="item-sub bad">{{ x.error }}</div>
              </div>
            </div>
            <div v-if="!recentRecords.length" class="empty">还没有搬运记录</div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-h">
          <div class="card-title">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.friends"/></svg>
            最近发私信的人
          </div>
          <button class="btn sm ghost" type="button" @click="store.tab = 'monitor'">查看全部</button>
        </div>
        <div class="card-b">
          <div class="list">
            <div v-for="s in recentSenders" :key="s.peer_id + s.ts" class="list-item">
              <span class="item-ico">{{ (s.peer_name || '用').slice(0, 1) }}</span>
              <div class="item-main">
                <div class="item-title">
                  <strong>{{ s.peer_name || ('用户 ' + s.peer_id) }}</strong>
                  <span class="badge">{{ typeName(s.type) }}</span>
                </div>
                <div class="item-sub">{{ fmtTs(s.ts) }}<template v-if="s.text"> · {{ s.text }}</template></div>
              </div>
            </div>
            <div v-if="!recentSenders.length" class="empty">还没有收到私信</div>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

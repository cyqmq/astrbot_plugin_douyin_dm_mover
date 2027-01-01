<script setup>
import { computed, ref } from 'vue'
import { store, ST_MAP, RECEIVER_STATES, typeName, fmtTs, fmtRel, umoText, ADAPTER_NAMES, ICONS } from '../../composables/store.js'
import { triggerRecovery } from '../../composables/actions.js'

const recovering = ref(false)
const authSt = computed(() => ST_MAP[store.authState] || ST_MAP.idle)
const recv = computed(() => store.receiver || {})
const recvSt = computed(() => RECEIVER_STATES[recv.value.state] || RECEIVER_STATES.idle)
const isLogged = computed(() => store.authState === 'ok')
const accountName = computed(() => isLogged.value ? (store.profile.nickname || '已登录') : '未登录')

const records = computed(() => store.records || [])
const okCount = computed(() => records.value.filter(x => x.ok).length)
const failedCount = computed(() => records.value.filter(x => !x.ok).length)
const recentRecords = computed(() => records.value.slice(0, 6))
const recentSenders = computed(() => (store.senders || []).slice(0, 5))

const targets = computed(() => (store.advancedTargets ? store.customTargets : store.simpleTargets) || [])
const targetHint = computed(() => {
  if (!targets.value.length) return '还没有添加 QQ 目标'
  const kinds = new Set(targets.value.map(t => t.kind || 'group'))
  const n = targets.value.length
  return kinds.has('private') ? `${n} 个 QQ 群或私聊` : `${n} 个 QQ 群`
})

const headline = computed(() => {
  if (!isLogged.value) return '先登录抖音账号'
  if (recv.value.connected) return '私信正在自动搬往 QQ'
  return '账号已登录，等待接收私信'
})
const subline = computed(() => {
  if (!isLogged.value) return '用抖音 App 扫码登录后，收到的私信会按规则自动转发到 QQ。'
  const rules = store.routes.length
  const when = recv.value.last_frame_ts ? `最近一次收到私信 ${fmtRel(recv.value.last_frame_ts)}` : '还没有收到私信'
  return `${when}，${rules ? rules + ' 条规则正在生效' : '还没有设置转发规则'}。`
})

const stats = computed(() => [
  { k: '收到私信', v: String(Number(recv.value.messages || 0)), s: recv.value.last_frame_ts ? '最近 ' + fmtRel(recv.value.last_frame_ts) : '还没有收到', dot: recvSt.value[0] },
  { k: '已转发', v: String(okCount.value), s: '最近记录中成功转发', dot: 'ok' },
  { k: '发送失败', v: String(failedCount.value), s: failedCount.value ? '点击右侧「记录」查看' : '没有失败的消息', dot: failedCount.value ? 'bad' : 'idle' },
  { k: '转发规则', v: store.routes.length + ' 条', s: (store.templateCards || []).length + ' 张模板卡', dot: store.routes.length ? 'ok' : 'idle' }
])

async function onRecover() {
  if (recovering.value) return
  recovering.value = true
  try { await triggerRecovery() } finally { recovering.value = false }
}
function goRecords(tab, filter) {
  store.recordsTab = tab || 'records'
  store.recordsFilter = filter || 'all'
  store.tab = 'records'
}
</script>

<template>
  <section class="stack">
    <div class="hero">
      <div>
        <div class="eyebrow">
          <span class="dot" :class="'dot-' + authSt[0] + (recvSt[0] === 'ok' ? ' live' : '')"></span>
          {{ authSt[1] }} · {{ recvSt[1] }}
        </div>
        <h1>{{ headline }}</h1>
        <p>{{ subline }}</p>
        <div class="hero-actions">
          <button class="btn primary lg" type="button" @click="store.modalOpen = true">
            {{ isLogged ? '查看账号' : '扫码登录' }}
          </button>
          <button class="btn lg" type="button" :disabled="recovering" @click="onRecover">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.bolt"/></svg>
            {{ recovering ? '补拉中…' : '补拉漏掉的消息' }}
          </button>
          <button class="btn lg ghost" type="button" @click="store.tab = 'rules'">设置转发规则</button>
        </div>
      </div>

      <div class="pipeline">
        <button class="pipe-node" type="button" @click="goRecords('receiver')">
          <span class="pipe-ico douyin">抖</span>
          <span class="grow">
            <strong>{{ accountName }}</strong>
            <small>抖音账号 · {{ recvSt[1] }}</small>
          </span>
          <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 6l6 6-6 6"/></svg>
        </button>
        <div class="pipe-line"><i></i></div>
        <button class="pipe-node" type="button" @click="store.tab = 'rules'">
          <span class="pipe-ico rules">
            <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS.routes"/></svg>
          </span>
          <span class="grow">
            <strong>{{ store.routes.length }} 条转发规则</strong>
            <small>{{ (store.templateCards || []).length }} 张模板卡</small>
          </span>
          <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 6l6 6-6 6"/></svg>
        </button>
        <div class="pipe-line"><i></i></div>
        <button class="pipe-node" type="button" @click="store.rulesTab = 'targets'; store.tab = 'rules'">
          <span class="pipe-ico qq">Q</span>
          <span class="grow">
            <strong>{{ targets.length ? targetHint : '还没有 QQ 目标' }}</strong>
            <small>转发到 {{ targets.length ? (ADAPTER_NAMES[targets[0].adapter] || targets[0].adapter || 'QQ') : 'QQ 群或私聊' }}</small>
          </span>
          <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 6l6 6-6 6"/></svg>
        </button>
      </div>
    </div>

    <div v-if="failedCount" class="alert bad">
      <span>有 {{ failedCount }} 条消息发送失败，可能是网络抖动，可以到「记录」里看看详情。</span>
      <button class="btn sm" type="button" @click="goRecords('records', 'fail')">去看看</button>
    </div>

    <div class="stat-row">
      <div v-for="s in stats" :key="s.k" class="stat-cell">
        <div class="k"><span class="dot" :class="'dot-' + s.dot"></span>{{ s.k }}</div>
        <div class="v" :class="{ text: s.k === '转发规则' }">{{ s.v }}</div>
        <div class="s">{{ s.s }}</div>
      </div>
    </div>

    <div class="grid2">
      <div class="card">
        <div class="card-h">
          <div class="card-title">最近搬运</div>
          <button class="btn sm ghost" type="button" @click="goRecords('records')">查看全部</button>
        </div>
        <div class="card-b">
          <div class="feed">
            <div v-for="x in recentRecords" :key="x.ts + x.peer + x.target" class="feed-item">
              <span class="avatar ink">{{ (x.peer || '抖').slice(0, 1) }}</span>
              <div class="feed-main">
                <div class="feed-title">
                  <strong>{{ x.peer || '未知来源' }}</strong>
                  <span class="pill">{{ typeName(x.type) }}</span>
                  <span class="to">→</span>
                  <span class="pill pill-qq">{{ umoText(x.target) }}</span>
                </div>
                <div class="feed-sub">{{ fmtTs(x.ts) }}<template v-if="x.error"> · {{ x.error }}</template></div>
              </div>
              <div class="feed-side">
                <span class="pill" :class="x.ok ? 'pill-ok' : 'pill-bad'">{{ x.ok ? '成功' : '失败' }}</span>
              </div>
            </div>
            <div v-if="!recentRecords.length" class="empty">还没有搬运记录</div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-h">
          <div class="card-title">最近发私信的人</div>
          <button class="btn sm ghost" type="button" @click="goRecords('senders')">查看全部</button>
        </div>
        <div class="card-b">
          <div class="feed">
            <div v-for="s in recentSenders" :key="s.peer_id + s.ts" class="feed-item">
              <span class="avatar">{{ (s.peer_name || '用').slice(0, 1) }}</span>
              <div class="feed-main">
                <div class="feed-title">
                  <strong>{{ s.peer_name || ('用户 ' + s.peer_id) }}</strong>
                  <span class="pill">{{ typeName(s.type) }}</span>
                </div>
                <div class="feed-sub">{{ fmtTs(s.ts) }}<template v-if="s.text"> · {{ s.text }}</template></div>
              </div>
              <div class="feed-side">{{ fmtRel(s.ts) }}</div>
            </div>
            <div v-if="!recentSenders.length" class="empty">还没有收到私信</div>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

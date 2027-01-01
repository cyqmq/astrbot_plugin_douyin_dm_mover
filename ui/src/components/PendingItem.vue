<script setup>
// 待处理事项的一行：发送失败 / 登录失效 / 媒体下载失败等，带可执行的操作。
// 目标统一显示「名字 + 平台 · 类型 编号」；忽略前要再确认一次；问题类可以展开看详情、跳到关联记录。
// 发送失败点「立即重试」前也要再确认一次（避免没拉机器人进群就反复点）。
import { computed, ref } from 'vue'
import { fmtFuture, retryHint } from '../shared.js'
import { targetFullTextOf } from '../store.js'

const props = defineProps({
  item: { type: Object, required: true },
  busy: { type: Boolean, default: false },
  now: { type: Number, default: 0 },
})
const emit = defineEmits(['retry', 'ignore', 'relogin', 'view'])

const confirming = ref(false)
const confirmingRetry = ref(false)
const showDetail = ref(false)

const actions = computed(() => (Array.isArray(props.item.actions) ? props.item.actions : []))
const has = (name) => actions.value.includes(name)
const isJob = computed(() => props.item.type === 'send_failed')
const isMedia = computed(() => props.item.type === 'media_download_failed')

const FAILURE_TEXT = {
  retryable: '可以立即重试',
  uncertain: '不确定是否已送达，可以手动再试',
  non_retryable: '重试也没用，请检查原因后忽略',
}

const failureText = computed(() => {
  const kind = String(props.item.failure_kind || '')
  return FAILURE_TEXT[kind] || ''
})

const tone = computed(() => {
  if (props.item.status === 'retrying') return 'info'
  return 'bad'
})

const nextText = computed(() => {
  const ts = Number(props.item.next_retry_at || 0)
  if (!ts) return ''
  return `下次重试：${fmtFuture(ts, props.now)}`
})

const targetText = computed(() => {
  const key = String(props.item.target || '')
  if (key) return targetFullTextOf(key) || props.item.target_text || ''
  return String(props.item.target_text || '')
})

// 发送失败：先处理原因再点重试；需要先做外部动作（拉机器人进群等）的，把重试降为次要按钮
const hint = computed(() => (isJob.value ? retryHint(props.item.error, props.item.failure_kind) : ''))
const prereq = computed(() => /拉进|群号是否正确|QQ 平台是否在线/.test(hint.value))
const retryLabel = computed(() => (isJob.value ? '立即重试' : '重新拉取'))
const retryConfirmText = computed(() => {
  if (prereq.value) return `${hint.value}。还没处理好的话，重试仍会失败，确定现在重试吗？`
  if (hint.value) return `${hint.value}。确定现在再试一次吗？`
  return '确定现在再试一次吗？'
})

const issueHint = computed(() => {
  if (isJob.value || props.item.status !== 'open') return ''
  if (has('retry')) return '点「重新拉取」会重新下载媒体并马上发送一次。'
  if (isMedia.value) {
    return '媒体链接过期或下载失败后，系统不会自动再拉取：请让对方重新发一次，或忽略这条。'
  }
  return ''
})

const DETAIL_LABELS = {
  message_id: '原消息编号',
  url: '媒体链接',
  job_id: '发送任务编号',
  route_id: '规则编号',
  type: '问题类型',
  summary: '摘要',
  last_error: '原因',
  error: '失败原因',
  attempts: '尝试次数',
  failure_kind: '失败分类',
  media_index: '媒体序号',
  source: '来源会话',
  target: '目标',
  chat_name: '会话',
}

function detailValue(key, value) {
  if (value === '' || value === null || value === undefined) return ''
  if (key === 'source' && typeof value === 'object') {
    return value.chat_name || value.sender_name || value.chat_id || ''
  }
  if (key === 'target' && typeof value === 'string') {
    return targetFullTextOf(value) || value
  }
  if (key === 'media_index') return `第 ${value} 个`
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

const detailRows = computed(() => {
  const d = props.item.detail && typeof props.item.detail === 'object' ? props.item.detail : {}
  const rows = []
  for (const [key, value] of Object.entries(d)) {
    const text = detailValue(key, value)
    if (!text) continue
    rows.push({ label: DETAIL_LABELS[key] || key, value: text })
  }
  return rows
})

function askIgnore() {
  confirmingRetry.value = false
  confirming.value = true
}

function cancelIgnore() {
  confirming.value = false
}

function confirmIgnore() {
  if (props.busy) return
  confirming.value = false
  emit('ignore', props.item)
}

function askRetry() {
  // 发送失败：先二次确认；媒体问题点「重新拉取」直接走
  if (isJob.value) {
    confirming.value = false
    confirmingRetry.value = true
    return
  }
  emit('retry', props.item)
}

function confirmRetry() {
  if (props.busy) return
  confirmingRetry.value = false
  emit('retry', props.item)
}
</script>

<template>
  <div class="pend" :class="'tone-' + tone">
    <div class="pend-main">
      <div class="pend-title">
        <span class="badge" :class="'b-' + tone">{{ item.type_text || '需要处理' }}</span>
        <span v-if="item.status_text" class="badge b-muted">{{ item.status_text }}</span>
        <span v-if="nextText" class="pend-next">{{ nextText }}</span>
      </div>
      <p class="pend-summary">{{ item.summary }}</p>
      <p class="pend-meta">
        <span v-if="targetText">目标：{{ targetText }}</span>
        <span v-if="item.attempts">已尝试 {{ item.attempts }} 次</span>
        <span v-if="failureText">{{ failureText }}</span>
        <span v-if="isJob && item.error && !String(item.summary || '').includes(item.error)">原因：{{ item.error }}</span>
      </p>
      <p v-if="hint" class="pend-hint" :class="{ warn: prereq }">{{ hint }}</p>
      <p v-if="issueHint" class="pend-hint">{{ issueHint }}</p>

      <div v-if="showDetail" class="pend-detail">
        <p v-if="!detailRows.length" class="hint">这条问题没有更多细节。</p>
        <dl v-else class="pend-detail-list">
          <template v-for="(r, i) in detailRows" :key="i">
            <dt>{{ r.label }}</dt>
            <dd>{{ r.value }}</dd>
          </template>
        </dl>
      </div>
    </div>
    <div class="pend-actions">
      <template v-if="confirming">
        <span class="pend-confirm-text">忽略后不再提醒，可在「记录」里撤销</span>
        <button class="btn small danger" :disabled="busy" @click="confirmIgnore">确认忽略</button>
        <button class="btn small" :disabled="busy" @click="cancelIgnore">取消</button>
      </template>
      <template v-else-if="confirmingRetry">
        <span class="pend-confirm-text">{{ retryConfirmText }}</span>
        <button class="btn small primary" :disabled="busy" @click="confirmRetry">仍要重试</button>
        <button class="btn small" :disabled="busy" @click="confirmingRetry = false">取消</button>
      </template>
      <template v-else>
        <button
          v-if="has('retry')"
          class="btn small"
          :class="{ primary: !prereq }"
          :disabled="busy"
          @click="askRetry"
        >
          {{ busy ? '处理中…' : retryLabel }}
        </button>
        <button v-if="has('relogin')" class="btn small primary" :disabled="busy" @click="$emit('relogin', item)">去登录</button>
        <button v-if="isMedia" class="btn small" @click="$emit('view', item)">查看关联记录</button>
        <button v-if="!isJob && detailRows.length" class="btn small" @click="showDetail = !showDetail">
          {{ showDetail ? '收起详情' : '查看详情' }}
        </button>
        <button v-if="has('ignore')" class="btn small" :disabled="busy" @click="askIgnore">忽略</button>
      </template>
    </div>
  </div>
</template>

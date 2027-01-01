<script setup>
// 一条活动记录：收到 / 已送达 / 发送失败 / 媒体下载失败 / 已跳过 / 已忽略 / 断线补回 / 状态变化。
// 首页用 compact 模式（时间带日期、类型和一句话）；记录页显示明细与操作（重试 / 忽略需确认 / 撤销忽略）。
import { computed, ref } from 'vue'
import { fmtFuture, fmtGap, fmtTime, kindText, kindTone, retryHint } from '../shared.js'
import { pendingForFailed, targetFullTextOf } from '../store.js'

const props = defineProps({
  event: { type: Object, required: true },
  compact: { type: Boolean, default: false },
  now: { type: Number, default: 0 },
  busy: { type: Boolean, default: false },
})
const emit = defineEmits(['retry', 'ignore', 'restore'])

const confirming = ref(false)

const e = computed(() => props.event || {})
const d = computed(() => (e.value.detail && typeof e.value.detail === 'object' ? e.value.detail : {}))
const tone = computed(() => kindTone(e.value.kind))
const kindLabel = computed(() => kindText(e.value.kind, e.value.kind_text))

const pend = computed(() => (props.compact ? null : pendingForFailed(d.value)))
const pendActions = computed(() => (pend.value && Array.isArray(pend.value.actions) ? pend.value.actions : []))

const FAILURE_TEXT = {
  retryable: '可以立即重试',
  uncertain: '不确定是否已送达，可以手动再试',
  non_retryable: '重试也没用',
}
const failureText = computed(() => FAILURE_TEXT[String(d.value.failure_kind || '')] || '')

const hasReason = computed(() => !!d.value.error && !String(e.value.summary || '').includes(d.value.error))

const targetName = computed(() => (d.value.target ? targetFullTextOf(d.value.target) : ''))

const retryTip = computed(() => {
  if (props.compact || e.value.kind !== 'failed') return ''
  if (!pend.value || pend.value.status === 'retrying') return ''
  return retryHint(d.value.error, d.value.failure_kind)
})

const nextText = computed(() => {
  if (!props.compact && e.value.kind === 'failed' && pend.value) {
    if (pend.value.status === 'retrying') return `下次重试：${fmtFuture(pend.value.next_retry_at, props.now)}`
    return '不再自动重试'
  }
  return ''
})

const skipReason = computed(() => {
  if (e.value.kind !== 'skipped') return ''
  if (d.value.reason_text) return d.value.reason_text
  return { no_rule: '没有规则命中', duplicate: '重复消息', empty: '没有可发送的内容' }[d.value.reason] || ''
})

const recovery = computed(() => {
  if (e.value.kind !== 'recovered') return null
  const gap = Number(d.value.gap_seconds || 0)
  const convs = Array.isArray(d.value.conversations_detail) ? d.value.conversations_detail : []
  return {
    reason: d.value.reason_text || '',
    gap: gap > 0 ? `离线约 ${fmtGap(gap)}` : '',
    count: `断线补回 ${Number(d.value.recovered || 0)} 条`,
    convCount: `涉及 ${Number(d.value.conversations || 0)} 个会话`,
    failed: d.value.ok === false,
    note: d.value.note || '',
    convs,
  }
})

// 已忽略的记录：能撤销时给出撤销按钮（发送失败用 job:<编号>，其它问题用问题编号）
const restoreId = computed(() => {
  if (e.value.kind !== 'ignored') return ''
  if (d.value.job_id) return `job:${d.value.job_id}`
  if (d.value.issue_id) return String(d.value.issue_id)
  return ''
})

function askIgnore() {
  confirming.value = true
}

function confirmIgnore() {
  if (props.busy || !pend.value) return
  confirming.value = false
  emit('ignore', pend.value.id)
}
</script>

<template>
  <div class="ev" :class="['tone-' + tone, { compact, bad: e.ok === false }]">
    <span class="ev-time" :title="fmtTime(e.ts)">{{ compact ? fmtTime(e.ts).slice(0, 11) : fmtTime(e.ts) }}</span>
    <span class="badge" :class="'b-' + tone">{{ kindLabel }}</span>
    <div class="ev-body">
      <p class="ev-summary">{{ e.summary }}</p>

      <!-- 发送失败：原因 / 目标 / 次数 / 下次重试时间 -->
      <template v-if="e.kind === 'failed' && !compact">
        <p v-if="hasReason" class="ev-reason">原因：{{ d.error }}</p>
        <div class="ev-meta">
          <span v-if="targetName" class="ev-chip">目标：{{ targetName }}</span>
          <span v-if="d.attempts" class="ev-chip">已尝试 {{ d.attempts }} 次</span>
          <span v-if="failureText" class="ev-chip">{{ failureText }}</span>
          <span v-if="nextText" class="ev-chip" :class="{ warn: pend && pend.status === 'retrying' }">{{ nextText }}</span>
        </div>
        <p v-if="retryTip" class="ev-hint">{{ retryTip }}</p>
      </template>

      <!-- 媒体下载失败：原消息 / 会话 / 媒体序号 / 失败原因 -->
      <template v-if="e.kind === 'media_failed' && !compact">
        <p v-if="d.error" class="ev-reason">原因：{{ d.error }}</p>
        <div class="ev-meta">
          <span v-if="targetName" class="ev-chip">目标：{{ targetName }}</span>
          <span v-if="d.source && (d.source.chat_name || d.source.sender_name)" class="ev-chip">
            会话：{{ d.source.chat_name || d.source.sender_name }}
          </span>
          <span v-if="d.message_id" class="ev-chip">原消息：{{ d.message_id }}</span>
          <span v-if="d.media_index" class="ev-chip">第 {{ d.media_index }} 个媒体</span>
          <span v-if="d.url" class="ev-chip ev-chip-url">链接：{{ d.url }}</span>
        </div>
      </template>

      <!-- 断线补回：只记录不转发 -->
      <template v-if="e.kind === 'recovered' && !compact && recovery">
        <div class="ev-meta">
          <span class="badge b-warn">仅记录，不转发</span>
          <span v-if="recovery.reason" class="ev-chip">{{ recovery.reason }}</span>
          <span v-if="recovery.gap" class="ev-chip">{{ recovery.gap }}</span>
          <span class="ev-chip">{{ recovery.count }}</span>
          <span class="ev-chip">{{ recovery.convCount }}</span>
        </div>
        <p v-if="recovery.failed" class="ev-reason">{{ recovery.note || '这次断线补回没有完成，稍后会自动再试' }}</p>
        <div v-if="recovery.convs.length" class="ev-meta">
          <span v-for="(c, i) in recovery.convs" :key="i" class="ev-chip">
            {{ c.chat_name || '未知会话' }} × {{ c.count }}
          </span>
        </div>
      </template>

      <!-- 未命中 / 重复 / 空内容：已跳过 -->
      <template v-if="e.kind === 'skipped' && !compact && skipReason">
        <div class="ev-meta"><span class="ev-chip">{{ skipReason }}</span></div>
      </template>

      <!-- 已忽略：可回看明细，也可以撤销忽略 -->
      <template v-if="e.kind === 'ignored' && !compact">
        <div v-if="targetName || hasReason || d.summary" class="ev-meta">
          <span v-if="targetName" class="ev-chip">目标：{{ targetName }}</span>
          <span v-if="hasReason" class="ev-chip">原因：{{ d.error }}</span>
          <span v-if="d.summary && !String(e.summary || '').includes(d.summary)" class="ev-chip">{{ d.summary }}</span>
        </div>
      </template>

      <!-- 已送达 -->
      <template v-if="e.kind === 'forwarded' && !compact && targetName">
        <div class="ev-meta">
          <span class="ev-chip">目标：{{ targetName }}</span>
          <span v-if="d.attempts" class="ev-chip">第 {{ d.attempts }} 次发出</span>
        </div>
      </template>
    </div>
    <div v-if="!compact && e.kind === 'failed' && (pendActions.length || confirming)" class="ev-actions">
      <template v-if="confirming">
        <span class="ev-confirm-text">确认忽略？</span>
        <button class="btn small danger" :disabled="busy" @click="confirmIgnore">确认忽略</button>
        <button class="btn small" :disabled="busy" @click="confirming = false">取消</button>
      </template>
      <template v-else>
        <button v-if="pendActions.includes('retry')" class="btn small primary" :disabled="busy" @click="$emit('retry', pend.id)">
          {{ busy ? '处理中…' : '立即重试' }}
        </button>
        <button v-if="pendActions.includes('ignore')" class="btn small" :disabled="busy" @click="askIgnore">忽略</button>
      </template>
    </div>
    <div v-else-if="!compact && e.kind === 'ignored' && restoreId" class="ev-actions">
      <button class="btn small" :disabled="busy" @click="$emit('restore', restoreId)">撤销忽略</button>
    </div>
  </div>
</template>

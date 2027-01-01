<script setup>
// 待处理事项的一行：发送失败 / 登录失效 / 媒体下载失败等，带可执行的操作。
import { computed } from 'vue'
import { fmtFuture } from '../shared.js'

const props = defineProps({
  item: { type: Object, required: true },
  busy: { type: Boolean, default: false },
  now: { type: Number, default: 0 },
})
defineEmits(['retry', 'ignore', 'relogin'])

const actions = computed(() => (Array.isArray(props.item.actions) ? props.item.actions : []))
const has = (name) => actions.value.includes(name)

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
  if (props.item.type === 'login_expired') return 'bad'
  return 'bad'
})

const nextText = computed(() => {
  const ts = Number(props.item.next_retry_at || 0)
  if (!ts) return ''
  return `下次重试：${fmtFuture(ts, props.now)}`
})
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
        <span v-if="item.target_text">目标：{{ item.target_text }}</span>
        <span v-if="item.attempts">已尝试 {{ item.attempts }} 次</span>
        <span v-if="failureText">{{ failureText }}</span>
        <span v-if="item.type === 'send_failed' && item.error && !String(item.summary || '').includes(item.error)">原因：{{ item.error }}</span>
      </p>
    </div>
    <div class="pend-actions">
      <button v-if="has('retry')" class="btn small primary" :disabled="busy" @click="$emit('retry', item)">
        {{ busy ? '处理中…' : '立即重试' }}
      </button>
      <button v-if="has('relogin')" class="btn small primary" :disabled="busy" @click="$emit('relogin', item)">去登录</button>
      <button v-if="has('ignore')" class="btn small" :disabled="busy" @click="$emit('ignore', item)">忽略</button>
    </div>
  </div>
</template>

<script setup>
// 单个积木的输入字段（文本 / 媒体 / 按钮 / 间距等）。
// 「插入占位符」会把占位符插到刚才光标所在的位置；只改这一块积木自己的字段。
import { computed, nextTick, ref } from 'vue'

const props = defineProps({
  block: { type: Object, required: true },
  readonly: { type: Boolean, default: false },
  placeholders: { type: Array, default: () => [] },
})

const TEXT_LABEL = { text: '文字内容', title: '标题文字', desc: '描述文字', link: '链接文字' }
const TEXT_HINT = {
  text: '例如：${source} · ${nickname} · ${time}',
  title: '默认用消息里的标题；清空后不显示标题这一行',
  desc: '默认用消息里的正文；清空后不显示描述这一行',
  link: '默认用消息里的链接；没有链接时不显示',
}
const MEDIA_WORD = { image: '图片', video: '视频', voice: '语音' }
const MEDIA_HINT = {
  image: '消息里有图片就带上；没有就跳过，不影响文字。',
  video: '消息里有视频就带上；没有就跳过，不影响文字。',
  voice: '消息里有语音时，会发成一行「语音：地址」。',
}
const SIMPLE_HINT = {
  divider: '发出去是一条「———」分割线。',
  info: '发出去是「[抖音] 昵称 · 时:分」；群聊消息是「[抖音群] 群名 · 昵称 · 时:分」。',
  source: '发出去是「抖音」。',
  time: '发出去是消息时间（时:分）。',
  nickname: '发出去是发送者昵称。',
  group: '发出去是群名；私聊消息不显示这一行。',
  button: 'QQ 里会显示成一行「按钮文字：链接」，点链接可以直接打开。',
}

const isText = computed(() => Object.prototype.hasOwnProperty.call(TEXT_LABEL, props.block.type))
const isMedia = computed(() => Object.prototype.hasOwnProperty.call(MEDIA_WORD, props.block.type))
const mediaWord = computed(() => MEDIA_WORD[props.block.type] || '媒体')
const mediaMode = computed(() => (props.block.source === 'url' ? 'url' : 'media'))
const multiline = computed(() => props.block.type === 'text' || props.block.type === 'desc')

// 记住最后一次获得焦点的输入框，插入占位符时插到它的光标处
const lastField = ref(null)

function remember(e, key) {
  lastField.value = { el: e.target, key }
}

function defaultKey(b) {
  if (b.type === 'button') return 'label'
  if ((b.type === 'image' || b.type === 'video' || b.type === 'voice') && b.source === 'url') return 'url'
  return 'text'
}

function pickPlaceholder(e) {
  const name = e.target.value
  e.target.value = ''
  if (!name) return
  const b = props.block
  const token = '${' + name + '}'
  const lf = lastField.value
  let key = lf && lf.key && Object.prototype.hasOwnProperty.call(b, lf.key) ? lf.key : defaultKey(b)
  if (key === 'url' && b.type !== 'button' && b.source !== 'url') key = defaultKey(b)
  if (b[key] === undefined) b[key] = ''
  const cur = String(b[key] ?? '')
  const el = lf && lf.key === key && lf.el && document.body.contains(lf.el) ? lf.el : null
  let s = cur.length
  let t = cur.length
  if (el && typeof el.selectionStart === 'number') {
    s = Math.max(0, Math.min(el.selectionStart, cur.length))
    t = Math.max(s, Math.min(el.selectionEnd, cur.length))
  }
  b[key] = cur.slice(0, s) + token + cur.slice(t)
  nextTick(() => {
    if (!el || !document.body.contains(el)) return
    el.focus()
    try {
      const p = s + token.length
      el.setSelectionRange(p, p)
    } catch (err) {
      // 某些输入类型不支持设置光标，忽略
    }
  })
}

function setGap(e) {
  const raw = e.target.value
  props.block.size = raw === '' ? 0 : Number(raw)
}
</script>

<template>
  <div class="blk-fields">
    <!-- 文本类：文本 / 标题 / 描述 / 链接 -->
    <template v-if="isText">
      <label class="blk-field">
        <span class="blk-label">{{ TEXT_LABEL[block.type] }}</span>
        <textarea
          v-if="multiline"
          class="input blk-textarea"
          rows="2"
          :value="block.text ?? ''"
          :disabled="readonly"
          :placeholder="TEXT_HINT[block.type]"
          @input="block.text = $event.target.value"
          @focus="remember($event, 'text')"
        ></textarea>
        <input
          v-else
          class="input"
          :value="block.text ?? ''"
          :disabled="readonly"
          :placeholder="TEXT_HINT[block.type]"
          @input="block.text = $event.target.value"
          @focus="remember($event, 'text')"
        />
      </label>
      <div v-if="!readonly" class="blk-ph-row">
        <select class="input blk-ph-select" aria-label="插入占位符" @change="pickPlaceholder">
          <option value="">插入占位符…</option>
          <option v-for="p in placeholders" :key="p.name" :value="p.name">{{ p.label }}</option>
        </select>
        <span class="hint">插到刚才光标的位置。</span>
      </div>
    </template>

    <!-- 媒体：图片 / 视频 / 语音 -->
    <template v-else-if="isMedia">
      <div class="blk-field">
        <span class="blk-label">{{ mediaWord }}从哪来</span>
        <div class="seg" role="group" :aria-label="mediaWord + '从哪来'">
          <button
            type="button"
            :class="{ on: mediaMode === 'media' }"
            :disabled="readonly"
            @click="block.source = 'media'"
          >用消息里的{{ mediaWord }}</button>
          <button
            type="button"
            :class="{ on: mediaMode === 'url' }"
            :disabled="readonly"
            @click="block.source = 'url'"
          >固定地址</button>
        </div>
        <p v-if="mediaMode === 'media'" class="hint">{{ MEDIA_HINT[block.type] }}</p>
        <template v-else>
          <input
            class="input"
            :value="block.url ?? ''"
            :disabled="readonly"
            placeholder="https://…"
            aria-label="固定地址"
            @input="block.url = $event.target.value"
            @focus="remember($event, 'url')"
          />
          <div v-if="!readonly" class="blk-ph-row">
            <select class="input blk-ph-select" aria-label="插入占位符" @change="pickPlaceholder">
              <option value="">插入占位符…</option>
              <option v-for="p in placeholders" :key="p.name" :value="p.name">{{ p.label }}</option>
            </select>
            <span class="hint">插到刚才光标的位置。</span>
          </div>
        </template>
      </div>
    </template>

    <!-- 按钮 -->
    <template v-else-if="block.type === 'button'">
      <div class="blk-field-grid">
        <label class="blk-field">
          <span class="blk-label">按钮文字</span>
          <input
            class="input"
            :value="block.label ?? ''"
            :disabled="readonly"
            placeholder="例如：打开视频"
            @input="block.label = $event.target.value"
            @focus="remember($event, 'label')"
          />
        </label>
        <label class="blk-field">
          <span class="blk-label">跳转链接</span>
          <input
            class="input"
            :value="block.url ?? ''"
            :disabled="readonly"
            placeholder="https://…（默认用消息里的链接）"
            @input="block.url = $event.target.value"
            @focus="remember($event, 'url')"
          />
        </label>
      </div>
      <div v-if="!readonly" class="blk-ph-row">
        <select class="input blk-ph-select" aria-label="插入占位符" @change="pickPlaceholder">
          <option value="">插入占位符…</option>
          <option v-for="p in placeholders" :key="p.name" :value="p.name">{{ p.label }}</option>
        </select>
        <span class="hint">{{ SIMPLE_HINT.button }}</span>
      </div>
      <p v-else class="hint">{{ SIMPLE_HINT.button }}</p>
    </template>

    <!-- 间距 -->
    <label v-else-if="block.type === 'gap'" class="blk-field">
      <span class="blk-label">间距高度</span>
      <span class="input-unit">
        <input
          class="input"
          type="number"
          min="0"
          max="64"
          step="1"
          :value="block.size ?? 12"
          :disabled="readonly"
          @input="setGap"
        />
        <span>（0–64，越大空行越高）</span>
      </span>
    </label>

    <!-- 不需要填内容的积木 -->
    <p v-else-if="SIMPLE_HINT[block.type]" class="hint">{{ SIMPLE_HINT[block.type] }}</p>
    <p v-else class="hint">这个积木不需要填写内容。</p>
  </div>
</template>

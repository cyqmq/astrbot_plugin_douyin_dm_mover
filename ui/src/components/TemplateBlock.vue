<script setup>
// 一个积木的编辑卡片：上下移 / 复制 / 删除 + 它自己的字段；按钮行和纵向容器会展开子积木。
// 校验问题按 block_id 直接显示在对应积木上；只改传进来的这一块数据。
import { computed } from 'vue'
import { blockLabel, blockSummary, cloneBlockWithNewIds, newBlockId } from '../shared.js'
import Icon from './Icon.vue'
import BlockFields from './BlockFields.vue'

const props = defineProps({
  block: { type: Object, required: true },
  index: { type: Number, default: 0 },
  total: { type: Number, default: 1 },
  readonly: { type: Boolean, default: false },
  placeholders: { type: Array, default: () => [] },
  issuesBy: { type: Object, default: () => ({}) },
  maxButtons: { type: Number, default: 5 },
  flash: { type: String, default: '' },
  depth: { type: Number, default: 0 },
  // 不能上移 / 下移的原因（例如按钮必须排在最后）；空 = 可以移
  upBlocked: { type: String, default: '' },
  downBlocked: { type: String, default: '' },
})

defineEmits(['move', 'remove', 'duplicate'])

const label = computed(() => blockLabel(props.block.type))
const summary = computed(() => blockSummary(props.block))
const isRow = computed(() => props.block.type === 'row')
const isColumn = computed(() => props.block.type === 'column')
const children = computed(() => (Array.isArray(props.block.children) ? props.block.children : []))
const myIssues = computed(() => props.issuesBy[props.block.id] || [])
const hasErr = computed(() => myIssues.value.some((i) => i.severity === 'error'))
const hasWarn = computed(() => myIssues.value.some((i) => i.severity !== 'error'))
const allButtons = computed(() => children.value.every((c) => c && c.type === 'button'))
const rowFull = computed(() => children.value.length >= props.maxButtons)

function childIssues(c) {
  return (c && props.issuesBy[c.id]) || []
}

function childHasErr(c) {
  return childIssues(c).some((i) => i.severity === 'error')
}

function childHasWarn(c) {
  return childIssues(c).some((i) => i.severity !== 'error')
}

function moveChild(j, delta) {
  if (props.readonly) return
  const to = j + delta
  const list = props.block.children
  if (!Array.isArray(list) || to < 0 || to >= list.length) return
  const tmp = list[j]
  list[j] = list[to]
  list[to] = tmp
}

function removeChild(j) {
  if (props.readonly || !Array.isArray(props.block.children)) return
  props.block.children.splice(j, 1)
}

function duplicateChild(j) {
  if (props.readonly || !Array.isArray(props.block.children)) return
  props.block.children.splice(j + 1, 0, cloneBlockWithNewIds(props.block.children[j]))
}

function addButton() {
  if (props.readonly || rowFull.value) return
  if (!Array.isArray(props.block.children)) props.block.children = []
  props.block.children.push({ id: newBlockId(), type: 'button', label: '打开链接', url: '${link}', style: 'primary' })
}
</script>

<template>
  <div
    class="blk"
    :class="{
      'blk-bad': hasErr,
      'blk-warn': hasWarn,
      'blk-ro': readonly,
      'blk-flash': flash && flash === block.id,
      'blk-nested': depth > 0,
    }"
    :data-bid="block.id || ''"
  >
    <div class="blk-head">
      <div v-if="depth === 0" class="blk-order">
        <button
          class="icon-btn"
          type="button"
          :title="readonly ? '内置默认模板不能调整顺序' : index <= 0 ? '已经是第一个了' : upBlocked || '上移'"
          aria-label="上移这个积木"
          :disabled="readonly || index <= 0 || !!upBlocked"
          @click="$emit('move', -1)"
        ><Icon name="arrow" :size="13" class="up" /></button>
        <button
          class="icon-btn"
          type="button"
          :title="readonly ? '内置默认模板不能调整顺序' : index >= total - 1 ? '已经是最后一个了' : downBlocked || '下移'"
          aria-label="下移这个积木"
          :disabled="readonly || index >= total - 1 || !!downBlocked"
          @click="$emit('move', 1)"
        ><Icon name="arrow" :size="13" class="down" /></button>
      </div>
      <span v-if="depth === 0" class="blk-no">{{ index + 1 }}</span>
      <span class="badge b-muted blk-type">{{ label }}</span>
      <span class="blk-sum" :title="summary">{{ summary }}</span>
      <div v-if="!readonly && depth === 0" class="blk-tools">
        <button class="icon-btn" type="button" title="复制这个积木" aria-label="复制这个积木" @click="$emit('duplicate')">
          <Icon name="copy" :size="14" />
        </button>
        <button class="icon-btn" type="button" title="删除这个积木" aria-label="删除这个积木" @click="$emit('remove')">
          <Icon name="close" :size="14" />
        </button>
      </div>
    </div>

    <!-- 普通积木 -->
    <BlockFields v-if="!isRow && !isColumn" :block="block" :readonly="readonly" :placeholders="placeholders" />

    <!-- 按钮行 / 行容器 -->
    <template v-else-if="isRow">
      <p v-if="!children.length" class="hint">这一行还没有积木。</p>
      <div
        v-for="(c, j) in children"
        :key="c.id || j"
        class="blk-sub"
        :class="{ 'blk-bad': childHasErr(c), 'blk-warn': childHasWarn(c), 'blk-flash': flash && flash === c.id }"
        :data-bid="c.id || ''"
      >
        <div class="blk-sub-head">
          <span class="badge b-muted blk-type">{{ blockLabel(c.type) }}</span>
          <span class="blk-sum" :title="blockSummary(c)">{{ blockSummary(c) }}</span>
          <div v-if="!readonly" class="blk-tools">
            <button
              class="icon-btn"
              type="button"
              :title="j <= 0 ? '已经是这一行的第一个了' : '前移'"
              aria-label="前移"
              :disabled="j <= 0"
              @click="moveChild(j, -1)"
            ><Icon name="arrow" :size="12" class="up" /></button>
            <button
              class="icon-btn"
              type="button"
              :title="j >= children.length - 1 ? '已经是这一行的最后一个了' : '后移'"
              aria-label="后移"
              :disabled="j >= children.length - 1"
              @click="moveChild(j, 1)"
            ><Icon name="arrow" :size="12" class="down" /></button>
            <button
              v-if="allButtons"
              class="icon-btn"
              type="button"
              title="复制这个按钮"
              aria-label="复制这个按钮"
              @click="duplicateChild(j)"
            ><Icon name="copy" :size="13" /></button>
            <button class="icon-btn" type="button" title="删除" aria-label="删除这个子积木" @click="removeChild(j)">
              <Icon name="close" :size="13" />
            </button>
          </div>
        </div>
        <BlockFields :block="c" :readonly="readonly" :placeholders="placeholders" />
        <p
          v-for="(is, k) in childIssues(c)"
          :key="'i' + k"
          class="blk-issue"
          :class="is.severity === 'error' ? 'field-err' : 'field-warn'"
        >{{ is.severity === 'error' ? '错误' : '提示' }}：{{ is.message }}</p>
      </div>
      <div v-if="!readonly && allButtons" class="blk-row-add">
        <button class="btn small" type="button" :disabled="rowFull" @click="addButton">
          <Icon name="plus" :size="13" />
          <span>{{ rowFull ? `一行最多 ${maxButtons} 个按钮` : '再放一个按钮' }}</span>
        </button>
        <span v-if="rowFull" class="hint">还想加就点上面「添加积木」里的「按钮」，会自动新起一行。</span>
      </div>
    </template>

    <!-- 纵向容器（旧模板兼容） -->
    <template v-else>
      <p v-if="!children.length" class="hint">这个容器里还没有积木。</p>
      <TemplateBlock
        v-for="(c, j) in children"
        :key="c.id || j"
        :block="c"
        :index="j"
        :total="children.length"
        :readonly="readonly"
        :placeholders="placeholders"
        :issues-by="issuesBy"
        :max-buttons="maxButtons"
        :flash="flash"
        :depth="depth + 1"
        @move="moveChild(j, $event)"
        @remove="removeChild(j)"
        @duplicate="duplicateChild(j)"
      />
    </template>

    <p
      v-for="(is, k) in myIssues"
      :key="'i' + k"
      class="blk-issue"
      :class="is.severity === 'error' ? 'field-err' : 'field-warn'"
    >{{ is.severity === 'error' ? '错误' : '提示' }}：{{ is.message }}</p>
  </div>
</template>

<script setup>
// 消息模板页（7R-2 先只读显示；三栏积木编辑 + QQ 气泡预览在 7R-3 实现）。
import { computed } from 'vue'
import { fmtTime } from '../shared.js'
import { store } from '../store.js'

const templates = computed(() => store.templates || [])
const presets = computed(() => store.presets || [])

function presetName(id) {
  const p = presets.value.find((x) => x.id === id)
  return p ? p.name : ''
}

function blockCount(t) {
  const blocks = Array.isArray(t.blocks) ? t.blocks : []
  let n = 0
  for (const b of blocks) {
    n += 1
    if (b && Array.isArray(b.children)) n += b.children.length
  }
  return n
}
</script>

<template>
  <div class="page">
    <header class="page-head">
      <h1>消息模板</h1>
      <p class="page-sub">排版和实际发送用同一套代码，预览看到什么样，发到 QQ 就是什么样。</p>
    </header>

    <div class="callout info">
      <span>模板编辑界面正在升级，本页暂时只读；已有的模板照常生效。</span>
    </div>

    <section class="card">
      <div class="card-head">
        <div>
          <h2>已有模板 <span class="badge b-muted">{{ templates.length }}</span></h2>
          <p class="card-sub">规则可以给某个目标指定模板；不指定时用目标默认模板，再没有就用内置默认模板。</p>
        </div>
      </div>
      <ul class="tpl-list">
        <li v-for="t in templates" :key="t.id" class="tpl-row">
          <div class="tpl-main">
            <div class="rule-title">
              <strong>{{ t.name || '未命名模板' }}</strong>
              <span v-if="t.builtin" class="badge b-info">内置默认</span>
              <span v-else-if="t.preset" class="badge b-muted">预设：{{ presetName(t.preset) || t.preset }}</span>
            </div>
            <p class="rule-line">
              <span>{{ blockCount(t) }} 个积木</span>
              <span v-if="t.updated_at" class="sep">·</span>
              <span v-if="t.updated_at">更新于 {{ fmtTime(t.updated_at) }}</span>
              <span v-if="t.builtin" class="sep">·</span>
              <span v-if="t.builtin">不能修改，可以复制后改</span>
            </p>
          </div>
        </li>
      </ul>
    </section>

    <section class="card">
      <div class="card-head">
        <div>
          <h2>预设</h2>
          <p class="card-sub">新建模板时可以从这些预设复制一份再改。</p>
        </div>
      </div>
      <ul class="tpl-list">
        <li v-for="p in presets" :key="p.id" class="tpl-row">
          <div class="tpl-main">
            <div class="rule-title"><strong>{{ p.name }}</strong></div>
            <p class="rule-line">{{ p.description }}</p>
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>

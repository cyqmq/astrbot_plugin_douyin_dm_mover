<script setup>
// 转发规则页（7R-2 先只读显示；规则列表 + 右侧抽屉编辑在 7R-4 实现）。
import { computed } from 'vue'
import { TYPE_LABEL, targetText } from '../shared.js'
import { goPage, store, targetLabelById, templateName } from '../store.js'

const rules = computed(() => store.rules || [])

function sourceText(rule) {
  const sources = (rule.match && rule.match.sources) || []
  if (!sources.length) return '所有私信和群消息'
  const priv = sources.filter((s) => s.kind === 'private').length
  const grp = sources.filter((s) => s.kind === 'group').length
  const parts = []
  if (priv) parts.push(`私聊 ${priv} 个`)
  if (grp) parts.push(`群聊 ${grp} 个`)
  return `指定来源（${parts.join('、')}）`
}

function typeText(rule) {
  const types = (rule.match && rule.match.types) || []
  if (!types.length) return '所有内容'
  return types.map((t) => TYPE_LABEL[t] || t).join('、')
}

function targetLine(t) {
  if (t && t.target_id && !t.adapter_id) {
    const name = targetLabelById(t.target_id) || '目标不存在'
    const tpl = templateName(t.template_id) || '默认模板'
    return { name, tpl }
  }
  const name = t && t.adapter_id ? targetText(store.platforms, { adapter_id: t.adapter_id, kind: t.kind, target_id: t.target_id }) : '未知目标'
  const tpl = templateName(t && t.template_id) || '默认模板'
  return { name, tpl }
}

function targetsOf(rule) {
  return (rule.targets || []).map(targetLine)
}
</script>

<template>
  <div class="page">
    <header class="page-head">
      <h1>转发规则</h1>
      <p class="page-sub">按从上到下的顺序匹配；第一条对上的规则决定发到哪，都没对上就不转发。</p>
    </header>

    <div class="callout info">
      <span>规则编辑界面正在升级，本页暂时只读；已有的规则照常生效。</span>
    </div>

    <section class="card">
      <div class="card-head">
        <div>
          <h2>已有规则 <span class="badge b-muted">{{ rules.length }}</span></h2>
          <p class="card-sub">兜底规则只在其它规则都没命中时才使用。</p>
        </div>
      </div>
      <p v-if="!rules.length" class="empty">
        还没有规则。
        <button class="btn small" @click="goPage('home')">回到首页看引导</button>
      </p>
      <ol v-else class="rule-list">
        <li v-for="(r, i) in rules" :key="r.id || i" class="rule-row" :class="{ off: !r.enabled }">
          <span class="rule-no">{{ i + 1 }}</span>
          <div class="rule-main">
            <div class="rule-title">
              <strong>{{ r.name || '未命名规则' }}</strong>
              <span v-if="r.fallback" class="badge b-info">兜底</span>
              <span v-if="!r.enabled" class="badge b-muted">已停用</span>
            </div>
            <p class="rule-line">
              <span>{{ sourceText(r) }}</span>
              <span class="sep">·</span>
              <span>{{ typeText(r) }}</span>
              <span class="sep">→</span>
              <span v-if="!targetsOf(r).length" class="bad">还没有目标</span>
              <template v-else>
                <span v-for="(t, j) in targetsOf(r)" :key="j" class="rule-target">{{ t.name }}（{{ t.tpl }}）</span>
              </template>
            </p>
          </div>
        </li>
      </ol>
    </section>
  </div>
</template>

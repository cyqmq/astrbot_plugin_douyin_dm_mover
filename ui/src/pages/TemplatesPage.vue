<script setup>
// 消息模板页（7R-2 只读列表 + 积木明细 / 预览示例 / 复制为自定义模板；三栏积木编辑在 7R-3 实现）。
// 未登录时优先提示「先扫码登录」；预览与实际发送走同一套排版逻辑。
import { computed, reactive, ref } from 'vue'
import { fmtTime } from '../shared.js'
import {
  isNotLoggedIn,
  loadTemplates,
  notify,
  openLogin,
  previewTemplate,
  saveTemplate,
  store,
} from '../store.js'
import Icon from '../components/Icon.vue'

const templates = computed(() => store.templates || [])
const presets = computed(() => store.presets || [])
const notLoggedIn = computed(() => isNotLoggedIn())
const busy = ref('')
const detailKey = ref('')
const renamingId = ref('')
const renameText = ref('')
const preview = reactive({ key: '', loading: false, text: '', errors: [], warnings: [], empty: false, fallback: false })

const BLOCK_LABEL = {
  info: '信息行',
  title: '标题',
  desc: '描述',
  link: '链接',
  voice: '语音',
  image: '图片',
  video: '视频',
  divider: '分割线',
  row: '按钮行',
  button: '按钮',
  text: '文本',
  gap: '间距',
  at: '@提醒',
  reply: '引用回复',
}

function presetName(id) {
  const p = presets.value.find((x) => x.id === id)
  return p ? p.name : ''
}

function blocksOf(t) {
  return Array.isArray(t && t.blocks) ? t.blocks : []
}

function blockCount(t) {
  let n = 0
  for (const b of blocksOf(t)) {
    n += 1
    if (b && Array.isArray(b.children)) n += b.children.length
  }
  return n
}

function blockSummary(b) {
  if (!b) return ''
  if (b.type === 'button') return `“${b.label || '按钮'}” → ${b.url || '（没填链接）'}`
  if (b.type === 'text' || b.type === 'title' || b.type === 'desc' || b.type === 'link') {
    return `“${b.text || '（空）'}”`
  }
  if (b.type === 'image') return b.url ? `固定图片：${b.url}` : b.source === 'media' ? '用消息里的图片' : '图片'
  if (b.type === 'video') return '用消息里的视频'
  if (b.type === 'gap') return `高度 ${b.size || 0}`
  return b.label || b.url || ''
}

function blockLabel(type) {
  return BLOCK_LABEL[type] || type || '积木'
}

function toggleDetail(key) {
  detailKey.value = detailKey.value === key ? '' : key
}

function issueText(x) {
  return typeof x === 'string' ? x : (x && x.message) || ''
}

async function runPreview(key, payload) {
  if (preview.key === key && !preview.loading) {
    preview.key = ''
    return
  }
  preview.key = key
  preview.loading = true
  preview.text = ''
  preview.errors = []
  preview.warnings = []
  preview.empty = false
  preview.fallback = false
  const res = await previewTemplate(payload)
  preview.loading = false
  if (!res.ok) {
    preview.errors = [res.detail || '预览没有成功，请稍后再试']
    return
  }
  const rendered = res.rendered || {}
  preview.text = String(rendered.text || '')
  preview.empty = !!rendered.empty
  preview.fallback = !!res.fallback
  preview.errors = (res.errors || []).map(issueText).filter(Boolean)
  preview.warnings = (res.warnings || []).map(issueText).filter(Boolean)
}

function previewTemplateOf(t) {
  runPreview(`t:${t.id}`, { template_id: t.id })
}

function previewPreset(p) {
  runPreview(`p:${p.id}`, { preset: p.id })
}

function firstIssue(res) {
  const list = res && res.issues
  if (Array.isArray(list) && list.length) return issueText(list[0]) || res.detail
  return (res && res.detail) || '操作没有成功'
}

const COPY_HINT = '可先点「重命名」改个名字；积木编辑将在下一版开放'

async function copyTemplate(t) {
  const key = `copy:t:${t.id}`
  if (busy.value) return
  busy.value = key
  const blocks = JSON.parse(JSON.stringify(blocksOf(t)))
  const res = await saveTemplate({
    name: `${t.name || '未命名模板'} 副本`,
    blocks,
    preset: t.preset || '',
  })
  busy.value = ''
  if (res.ok) {
    const name = (res.template && res.template.name) || `${t.name || '未命名模板'} 副本`
    notify(`已复制为「${name}」，${COPY_HINT}`, 'ok')
    await loadTemplates()
  } else {
    notify(firstIssue(res), 'bad')
  }
}

async function copyPreset(p) {
  const key = `copy:p:${p.id}`
  if (busy.value) return
  busy.value = key
  const res = await saveTemplate({ preset: p.id, name: `${p.name} 副本` })
  busy.value = ''
  if (res.ok) {
    const name = (res.template && res.template.name) || `${p.name} 副本`
    notify(`已从模板库复制到「已有模板」：${name}，${COPY_HINT}`, 'ok')
    await loadTemplates()
  } else {
    notify(firstIssue(res), 'bad')
  }
}

function startRename(t) {
  if (t.builtin) return
  renamingId.value = t.id
  renameText.value = t.name || ''
}

function cancelRename() {
  renamingId.value = ''
  renameText.value = ''
}

async function saveRename(t) {
  const name = String(renameText.value || '').trim()
  if (!name) {
    notify('模板名称不能为空', 'bad')
    return
  }
  const key = `rename:${t.id}`
  if (busy.value) return
  busy.value = key
  const res = await saveTemplate({
    id: t.id,
    name,
    blocks: JSON.parse(JSON.stringify(blocksOf(t))),
    preset: t.preset || '',
  })
  busy.value = ''
  if (res.ok) {
    renamingId.value = ''
    notify(`模板已改名为「${name}」`, 'ok')
    await loadTemplates()
  } else {
    notify(firstIssue(res), 'bad')
  }
}
</script>

<template>
  <div class="page">
    <header class="page-head">
      <h1>消息模板</h1>
      <p class="page-sub">排版和实际发送用同一套代码，预览看到什么样，发到 QQ 就是什么样。</p>
    </header>

    <!-- 未登录时优先提示「先扫码登录」 -->
    <div v-if="notLoggedIn" class="callout info callout-action">
      <Icon name="user" :size="16" />
      <span>还没有登录抖音。登录后可以配置和保存模板；已有模板照常生效。</span>
      <button class="btn small primary" @click="openLogin">先扫码登录</button>
    </div>
    <div v-else class="callout info">
      <Icon name="alert" :size="16" />
      <span>模板编辑界面正在升级（下一版开放积木编辑）。现在可以查看积木明细、预览示例效果、复制为自定义模板并重命名；已有模板照常生效。</span>
    </div>

    <section class="card">
      <div class="card-head">
        <div>
          <h2>已有模板 <span class="badge b-muted">{{ templates.length }}</span></h2>
          <p class="card-sub">规则可以给某个目标指定模板；不指定时用目标默认模板，再没有就用内置默认模板。</p>
        </div>
      </div>
      <ul class="tpl-list">
        <li v-for="t in templates" :key="t.id" class="tpl-item">
          <div class="tpl-row">
            <div class="tpl-main">
              <div v-if="renamingId === t.id" class="rule-title tpl-rename">
                <input
                  v-model.trim="renameText"
                  class="input small-input"
                  maxlength="40"
                  aria-label="模板名称"
                  placeholder="给模板起个名字"
                  @keyup.enter="saveRename(t)"
                />
                <button class="btn small primary" :disabled="busy === 'rename:' + t.id" @click="saveRename(t)">
                  {{ busy === 'rename:' + t.id ? '正在保存…' : '保存' }}
                </button>
                <button class="btn small" :disabled="busy === 'rename:' + t.id" @click="cancelRename">取消</button>
              </div>
              <div v-else class="rule-title">
                <strong>{{ t.name || '未命名模板' }}</strong>
                <span v-if="t.builtin" class="badge b-info">内置默认</span>
                <span v-else-if="t.preset" class="badge b-muted">来自预设：{{ presetName(t.preset) || t.preset }}</span>
              </div>
              <p class="rule-line">
                <span>{{ blockCount(t) }} 个积木</span>
                <span v-if="t.updated_at" class="sep">·</span>
                <span v-if="t.updated_at">更新于 {{ fmtTime(t.updated_at) }}</span>
                <span v-if="t.builtin" class="sep">·</span>
                <span v-if="t.builtin">不能直接修改，可以复制一份再改</span>
              </p>
            </div>
            <div class="tpl-actions">
              <button class="btn small" @click="toggleDetail('t:' + t.id)">
                {{ detailKey === 't:' + t.id ? '收起积木明细' : '查看积木明细' }}
              </button>
              <button class="btn small" :disabled="preview.loading && preview.key === 't:' + t.id" @click="previewTemplateOf(t)">
                {{ preview.key === 't:' + t.id && !preview.loading ? '收起预览' : preview.loading && preview.key === 't:' + t.id ? '正在预览…' : '预览示例效果' }}
              </button>
              <button v-if="!t.builtin" class="btn small" @click="startRename(t)">重命名</button>
              <button class="btn small" :disabled="!!busy" @click="copyTemplate(t)">
                {{ busy === 'copy:t:' + t.id ? '正在复制…' : '复制为自定义模板' }}
              </button>
            </div>
          </div>

          <!-- 积木明细 -->
          <ol v-if="detailKey === 't:' + t.id" class="block-list">
            <li v-for="(b, i) in blocksOf(t)" :key="b.id || i" class="block-row">
              <span class="badge b-muted">{{ blockLabel(b.type) }}</span>
              <span class="block-text">{{ blockSummary(b) }}</span>
              <span v-if="b.children && b.children.length" class="block-children">
                <span v-for="(c, j) in b.children" :key="c.id || j" class="block-child">
                  <span class="badge b-muted">{{ blockLabel(c.type) }}</span>{{ blockSummary(c) }}
                </span>
              </span>
            </li>
          </ol>

          <!-- 预览示例效果 -->
          <div v-if="preview.key === 't:' + t.id" class="tpl-preview-box">
            <p v-if="preview.loading" class="hint">正在用示例消息排版…</p>
            <template v-else>
              <p v-if="preview.fallback" class="hint">这个模板有错误，下面显示的是内置默认模板的效果。</p>
              <p v-if="preview.empty" class="hint">这个模板渲染示例消息后没有内容，发送时会被跳过。</p>
              <pre v-else class="tpl-preview">{{ preview.text }}</pre>
              <p v-for="(e, i) in preview.errors" :key="'e' + i" class="field-err">错误：{{ e }}</p>
              <p v-for="(w, i) in preview.warnings" :key="'w' + i" class="field-warn">提示：{{ w }}</p>
            </template>
          </div>
        </li>
      </ul>
    </section>

    <section class="card">
      <div class="card-head">
        <div>
          <h2>模板库</h2>
          <p class="card-sub">这里的预设是模板库，点「复制到已有模板」后会出现在上面的「已有模板」里（可以重命名）；也可以先预览示例效果。</p>
        </div>
      </div>
      <ul class="tpl-list">
        <li v-for="p in presets" :key="p.id" class="tpl-item">
          <div class="tpl-row">
            <div class="tpl-main">
              <div class="rule-title">
                <strong>{{ p.name }}</strong>
                <span class="badge b-muted">{{ blockCount(p) }} 个积木</span>
              </div>
              <p class="rule-line">{{ p.description }}</p>
            </div>
            <div class="tpl-actions">
              <button class="btn small" @click="toggleDetail('p:' + p.id)">
                {{ detailKey === 'p:' + p.id ? '收起积木明细' : '查看积木明细' }}
              </button>
              <button class="btn small" :disabled="preview.loading && preview.key === 'p:' + p.id" @click="previewPreset(p)">
                {{ preview.key === 'p:' + p.id && !preview.loading ? '收起预览' : preview.loading && preview.key === 'p:' + p.id ? '正在预览…' : '预览示例效果' }}
              </button>
              <button class="btn small" :disabled="!!busy" @click="copyPreset(p)">
                {{ busy === 'copy:p:' + p.id ? '正在复制…' : '复制到已有模板' }}
              </button>
            </div>
          </div>

          <ol v-if="detailKey === 'p:' + p.id" class="block-list">
            <li v-for="(b, i) in blocksOf(p)" :key="b.id || i" class="block-row">
              <span class="badge b-muted">{{ blockLabel(b.type) }}</span>
              <span class="block-text">{{ blockSummary(b) }}</span>
              <span v-if="b.children && b.children.length" class="block-children">
                <span v-for="(c, j) in b.children" :key="c.id || j" class="block-child">
                  <span class="badge b-muted">{{ blockLabel(c.type) }}</span>{{ blockSummary(c) }}
                </span>
              </span>
            </li>
          </ol>

          <div v-if="preview.key === 'p:' + p.id" class="tpl-preview-box">
            <p v-if="preview.loading" class="hint">正在用示例消息排版…</p>
            <template v-else>
              <p v-if="preview.empty" class="hint">这个预设渲染示例消息后没有内容。</p>
              <pre v-else class="tpl-preview">{{ preview.text }}</pre>
              <p v-for="(e, i) in preview.errors" :key="'e' + i" class="field-err">错误：{{ e }}</p>
              <p v-for="(w, i) in preview.warnings" :key="'w' + i" class="field-warn">提示：{{ w }}</p>
            </template>
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>

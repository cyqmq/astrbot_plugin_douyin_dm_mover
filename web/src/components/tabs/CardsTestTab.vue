<script setup>
// 模板卡编辑页：积木行（卡片可左右并排）+ 积木库 + 常驻实时预览。
// 数据模型不变：模板 blocks 仍为扁平卡（{id,type,kind,label,url,style,value,x,y}），
// 后端按 (y,x) 排序渲染；本编辑器按数组顺序写回 y/x（applyOrder）：
//   同一 y 的连续同类积木 = 同一行（按钮 → QQ ActionRow；text/desc → 一行文本，空格拼接）。
// 约束与后端 templates_set 一致：视频最多 1 个且只能首/末位；按钮最多 5 个且位于所有积木之后。
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { apiGet, apiPostBody, toast } from '../../composables/store.js'
import { renderPreview } from '../cards/renderBlocks.js'
import {
  KIND_INFO, KIND_ORDER, kindInfo, isVideoKind, isButtonKind, rowInfo, sameRowCat, isInlineTextKind,
  PALETTE, PALETTE_CATS, normalizeTemplates, normalizeBlock, applyOrder,
  validateBlockLocal, validateTemplate, genBlockId,
} from '../cards/kindInfo.js'

const MSG_TYPES = [
  { id: 'auto', label: '自动' },
  { id: 'markdown', label: 'Markdown' },
  { id: 'media', label: '媒体' },
]
const MSG_TYPE_HINT = {
  auto: '按全局 Markdown 开关自动选择渲染方式',
  markdown: '按 Markdown 渲染（支持标题、按钮、视频标记）',
  media: '以媒体链发送图片 / 视频（不渲染 Markdown 文本）',
}

const templates = ref([])
const selectedId = ref('')
const formError = ref('')
const saving = ref(false)
const savedAt = ref('')
const deleteArmed = ref(false)
const paletteCat = ref('all')
const previewSample = ref(true)

let saveTimer = null
let armTimer = null
let pendingSave = false
let pendingOpts = null

const selectedTemplate = computed(() => templates.value.find(t => t.id === selectedId.value) || null)
const blocks = computed(() => (selectedTemplate.value && selectedTemplate.value.blocks) || [])
const currentIssues = computed(() => (selectedTemplate.value ? validateTemplate(selectedTemplate.value) : []))
const paletteItems = computed(() => (
  paletteCat.value === 'all' ? PALETTE : PALETTE.filter(p => p.cat === paletteCat.value)
))
const msgTypeHint = computed(() => MSG_TYPE_HINT[(selectedTemplate.value && selectedTemplate.value.msg_type) || 'auto'])
const saveState = computed(() => {
  if (saving.value) return '保存中…'
  if (savedAt.value) return '已保存 ' + savedAt.value
  return '修改后自动保存'
})

function msgTypeLabel(mt) {
  const m = MSG_TYPES.find(x => x.id === (mt || 'auto'))
  return m ? m.label : (mt || '自动')
}

// 仅顺序约束（不含字段必填校验），用于移动 / 拖拽 / 切换类型的即时拦截
function orderOnlyIssues(list) {
  const out = []
  const vids = list.map((b, i) => (isVideoKind(b.kind) ? i : -1)).filter(i => i >= 0)
  if (vids.length > 1) out.push('视频积木最多 1 个')
  if (vids.length === 1 && vids[0] !== 0 && vids[0] !== list.length - 1) out.push('视频积木只能在第一位或最后一位')
  const btns = list.map((b, i) => (isButtonKind(b.kind) ? i : -1)).filter(i => i >= 0)
  if (btns.length > 5) out.push('按钮最多 5 个')
  if (btns.length) {
    const first = btns[0]
    if (list.slice(first).some(b => !isButtonKind(b.kind))) out.push('按钮必须位于所有其他积木之后')
  }
  // 同一行（连续按钮同 y）最多 5 个（QQ 官方上限）
  let rowCount = 0
  let prevY = null
  list.forEach((b) => {
    if (b && isButtonKind(b.kind)) {
      const y = Number(b.y)
      rowCount = (prevY !== null && y === prevY) ? rowCount + 1 : 1
      prevY = y
      if (rowCount > 5) out.push('按钮每行最多 5 个')
    } else {
      rowCount = 0
      prevY = null
    }
  })
  return out
}

// ---- 加载与保存 ----
async function loadTemplates() {
  try {
    const d = await apiGet('templates/get')
    templates.value = d && d.ok && Array.isArray(d.templates) ? normalizeTemplates(d.templates) : []
  } catch (_) {
    templates.value = []
  }
  if (templates.value.length) {
    if (!selectedId.value || !templates.value.some(t => t.id === selectedId.value)) {
      selectedId.value = templates.value[0].id
    }
  } else {
    selectedId.value = ''
  }
}

function allIssues() {
  const out = []
  templates.value.forEach((t) => {
    validateTemplate(t).forEach(e => out.push(`${t.name || '未命名'}：${e}`))
  })
  return out
}

async function persist({ silent = true } = {}) {
  if (saving.value) {
    pendingSave = true
    pendingOpts = { silent }
    return false
  }
  const errs = allIssues()
  if (errs.length) {
    formError.value = errs[0]
    if (!silent) toast(errs[0])
    return false
  }
  const payload = JSON.parse(JSON.stringify(templates.value))
  payload.forEach(t => applyOrder(t.blocks))
  templates.value.forEach(t => applyOrder(t.blocks))
  saving.value = true
  try {
    const res = await apiPostBody('templates/set', { templates: payload })
    if (res && res.ok !== false) {
      savedAt.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
      formError.value = ''
      if (!silent) toast((res && res.detail) || '已保存')
      return true
    }
    formError.value = (res && res.detail) || '保存失败，请重试'
    if (!silent) toast(formError.value)
    return false
  } catch (e) {
    formError.value = '保存失败：' + (e && e.message ? e.message : e)
    return false
  } finally {
    saving.value = false
    if (pendingSave) {
      const opts = pendingOpts || { silent: true }
      pendingSave = false
      pendingOpts = null
      persist(opts)
    }
  }
}

function scheduleSave() {
  clearTimeout(saveTimer)
  saveTimer = setTimeout(() => {
    saveTimer = null
    const errs = allIssues()
    if (errs.length) {
      formError.value = errs[0]
      return
    }
    persist({ silent: true })
  }, 600)
}

function onEdit() {
  formError.value = ''
  scheduleSave()
}

async function saveNow() {
  clearTimeout(saveTimer)
  saveTimer = null
  await persist({ silent: false })
}

// ---- 模板操作 ----
function selectTemplate(t) {
  selectedId.value = t.id
}

function createTemplate() {
  const id = 'tpl_' + Date.now() + Math.random().toString(36).slice(2, 6)
  const t = {
    id,
    name: '模板 ' + (templates.value.length + 1),
    blocks: [],
    layout: {},
    for_media: false,
    msg_type: 'auto',
  }
  templates.value.push(t)
  selectedId.value = id
  deleteArmed.value = false
  formError.value = ''
  persist({ silent: true })
  return t
}

function ensureTemplate() {
  if (selectedTemplate.value) return true
  if (!templates.value.length) {
    createTemplate()
    return !!selectedTemplate.value
  }
  selectedId.value = templates.value[0].id
  return !!selectedTemplate.value
}

function setMsgType(m) {
  if (!selectedTemplate.value) return
  selectedTemplate.value.msg_type = m
  onEdit()
}

function onDeleteClick() {
  if (!deleteArmed.value) {
    deleteArmed.value = true
    clearTimeout(armTimer)
    armTimer = setTimeout(() => { deleteArmed.value = false }, 3000)
    return
  }
  deleteArmed.value = false
  clearTimeout(armTimer)
  deleteTemplate()
}

async function deleteTemplate() {
  const idx = templates.value.findIndex(x => x.id === selectedId.value)
  if (idx < 0) return
  templates.value.splice(idx, 1)
  const next = templates.value[idx] || templates.value[idx - 1] || null
  selectedId.value = next ? next.id : ''
  formError.value = ''
  clearTimeout(saveTimer)
  await persist({ silent: true })
}

// ---- 积木操作 ----
function insertionIndex(b) {
  const list = blocks.value
  const firstBtn = list.findIndex(x => isButtonKind(x.kind))
  // 视频只能位于首位或末位：末尾已有按钮时只能插到首位，否则追加到末尾
  if (isVideoKind(b.kind)) return firstBtn >= 0 ? 0 : list.length
  let idx = list.length
  if (!isButtonKind(b.kind)) {
    if (firstBtn >= 0) idx = firstBtn
    const vi = list.findIndex(x => isVideoKind(x.kind))
    if (vi >= 0 && vi === list.length - 1 && list.length > 1 && idx > vi) idx = vi
  }
  return idx
}

function paletteDisabled(p) {
  if (!selectedTemplate.value) return false
  if (isVideoKind(p.kind)) return blocks.value.some(x => isVideoKind(x.kind))
  if (isButtonKind(p.kind)) return blocks.value.filter(x => isButtonKind(x.kind)).length >= 5
  return false
}

function addBlock(p) {
  if (!ensureTemplate()) return
  const b = normalizeBlock({ id: genBlockId(), kind: p.kind, ...(p.defaults || {}) })
  if (isVideoKind(b.kind) && blocks.value.some(x => isVideoKind(x.kind))) {
    toast('视频积木最多 1 个')
    return
  }
  if (isButtonKind(b.kind) && blocks.value.filter(x => isButtonKind(x.kind)).length >= 5) {
    toast('按钮最多 5 个')
    return
  }
  // 新积木默认独占一行（y 取唯一值）；同类积木（按钮 / 行内文本）自动并入相邻行
  b.y = -1
  const idx = insertionIndex(b)
  const list = blocks.value
  const prev = list[idx - 1]
  const next = list[idx]
  const canJoin = (other) => sameRowCat(other, b)
    && !(isButtonKind(b.kind) && rowInfo(list, list.indexOf(other)).total >= 5)
  if (canJoin(prev)) b.y = Number(prev.y)
  else if (canJoin(next)) b.y = Number(next.y)
  list.splice(idx, 0, b)
  applyOrder(list)
  onEdit()
  nextTick(() => {
    const el = document.getElementById('ce-b-' + b.id)
    if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  })
}

function removeBlock(i) {
  blocks.value.splice(i, 1)
  applyOrder(blocks.value)
  onEdit()
}

function moveBlock(i, d) {
  const j = i + d
  if (j < 0 || j >= blocks.value.length) return
  const trial = blocks.value.slice()
  const tmp = trial[i]
  trial[i] = trial[j]
  trial[j] = tmp
  const issues = orderOnlyIssues(trial)
  if (issues.length) { toast(issues[0]); return }
  blocks.value.splice(0, blocks.value.length, ...trial)
  applyOrder(blocks.value)
  onEdit()
}

function duplicateBlock(i) {
  const src = blocks.value[i]
  if (!src) return
  const copy = JSON.parse(JSON.stringify(src))
  copy.id = genBlockId()
  if (isVideoKind(copy.kind)) { toast('视频积木最多 1 个'); return }
  // 副本：按钮独占一行；行内文本复制到原块同一行（便于横向拼装）
  if (isInlineTextKind(copy.kind)) {
    copy.y = Number(src.y)
  } else {
    copy.y = Math.max(-1, ...blocks.value.map(x => Number(x.y) || 0)) + 44
  }
  let trial
  if (isButtonKind(copy.kind)) {
    trial = [...blocks.value, copy]
  } else {
    trial = blocks.value.slice()
    trial.splice(i + 1, 0, copy)
  }
  const issues = orderOnlyIssues(trial)
  if (issues.length) { toast(issues[0]); return }
  blocks.value.splice(0, blocks.value.length, ...trial)
  applyOrder(blocks.value)
  onEdit()
}

function changeKind(i, kind) {
  const b = blocks.value[i]
  if (!b || b.kind === kind) return
  const info = kindInfo(kind)
  const next = { ...b, kind, type: info.type }
  if (isButtonKind(kind)) {
    if (next.style == null) next.style = 'primary'
    if (next.label == null) next.label = ''
    if (next.url == null) next.url = ''
  }
  if (kind === 'gap' && (next.value == null || next.value === '')) next.value = 16
  const trial = blocks.value.slice()
  trial[i] = next
  const issues = orderOnlyIssues(trial)
  if (issues.length) { toast(issues[0]); return }
  blocks.value[i] = next
  applyOrder(blocks.value)
  onEdit()
}

function setNum(b, key, e) {
  b[key] = Number(e.target.value) || 0
  onEdit()
}

// ---- 卡片同行（同一 y = 同一行：按钮 → QQ 一行多钮，最多 5 个；text/desc → 一行文本，空格拼接）----
function inMultiRow(i) {
  return rowInfo(blocks.value, i).total > 1
}
function canJoinRow(i) {
  const list = blocks.value
  const b = list[i]
  const prev = list[i - 1]
  return sameRowCat(prev, b) && !inMultiRow(i)
}
function toggleRow(i) {
  const list = blocks.value
  const b = list[i]
  if (!b) return
  if (inMultiRow(i)) {
    // 拆行：当前块独立成一行
    b.y = Number(b.y) + 1
  } else {
    const prev = list[i - 1]
    if (!sameRowCat(prev, b)) { toast('上一个积木不是同类，无法同行'); return }
    if (isButtonKind(b.kind) && rowInfo(list, i - 1).total >= 5) { toast('按钮每行最多 5 个'); return }
    b.y = Number(prev.y)
  }
  applyOrder(list)
  onEdit()
}

// 编辑器按行分组展示：同一 y 的连续同类积木渲染为同一行卡片（左右并排）
const blockRows = computed(() => {
  const list = blocks.value
  const rows = []
  list.forEach((b, i) => {
    const last = rows[rows.length - 1]
    if (last && sameRowCat(last.lastB, b) && Number(last.lastB.y) === Number(b.y)) {
      last.items.push({ b, i })
      last.lastB = b
    } else {
      rows.push({ key: b.id, items: [{ b, i }], lastB: b })
    }
  })
  return rows
})

// ---- 拖拽排序 ----
const dragFrom = ref(-1)
const dragOver = ref(-1)

function onDragStart(i, e) {
  dragFrom.value = i
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'move'
    e.dataTransfer.setData('text/plain', String(i))
  }
}
function onDragOver(i) {
  if (dragFrom.value < 0 || dragFrom.value === i) return
  dragOver.value = i
}
function onDragLeave(i) {
  if (dragOver.value === i) dragOver.value = -1
}
function onDragEnd() {
  dragFrom.value = -1
  dragOver.value = -1
}
function onDrop(i) {
  const from = dragFrom.value
  onDragEnd()
  if (from < 0 || from === i) return
  // 在副本上重排与定行，校验通过后再写回（避免校验失败时污染状态）
  const trial = blocks.value.map(x => ({ ...x }))
  const moved = trial.splice(from, 1)[0]
  trial.splice(i, 0, moved)
  // 拖到同类积木旁边 → 自动并入同一行（卡片左右拼装）；否则独占一行
  const prev = trial[i - 1]
  const next = trial[i + 1]
  const rowFull = (idx) => isButtonKind(moved.kind) && rowInfo(trial, idx).total >= 5
  if (sameRowCat(prev, moved) && !rowFull(i - 1)) moved.y = Number(prev.y)
  else if (sameRowCat(moved, next) && !rowFull(i + 1)) moved.y = Number(next.y)
  else moved.y = -1
  applyOrder(trial)
  const issues = orderOnlyIssues(trial)
  if (issues.length) { toast(issues[0]); return }
  blocks.value.splice(0, blocks.value.length, ...trial)
  onEdit()
}

// ---- 导出 ----
function downloadJson(obj, filename) {
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

function exportTemplate() {
  const t = selectedTemplate.value
  if (!t) return
  const json = {
    name: t.name || '未命名模板',
    msg_type: t.msg_type || 'auto',
    exported_at: new Date().toISOString(),
    blocks: JSON.parse(JSON.stringify(t.blocks)).map((b, i) => ({ ...b, row_index: i, x_cell: 0, width_cells: 1 })),
  }
  downloadJson(json, (t.name || 'template') + '.json')
  toast('已导出模板 JSON')
}

// ---- 实时预览 ----
const SAMPLE_IMG = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='320' height='160'%3E%3Crect width='100%25' height='100%25' fill='%230891b2'/%3E%3Ctext x='50%25' y='50%25' fill='%23ffffff' font-size='20' font-family='sans-serif' text-anchor='middle' dominant-baseline='middle'%3ECOVER%3C/text%3E%3C/svg%3E"
const SAMPLE_CTX = {
  source: '抖音', peer_name: '阿明', time: '14:32',
  title: '示例标题', desc: '示例描述',
  link: 'https://example.com/video/1', image_url: SAMPLE_IMG,
  video_url: 'https://example.com/video.mp4',
}
const previewCtx = computed(() => (previewSample.value ? SAMPLE_CTX : {}))

const previewSegments = computed(() => {
  const list = blocks.value
  if (!list.length) return []
  const ctx = previewCtx.value
  const vi = list.findIndex(b => isVideoKind(b.kind))
  if (vi < 0) return [{ type: 'md', html: renderPreview(list, ctx) }]
  const others = list.filter((_, i) => i !== vi)
  const mdHtml = others.length ? renderPreview(others, ctx) : ''
  const videoSeg = { type: 'video', text: '▶ ' + (list[vi].label || '视频') }
  const segs = []
  if (vi === 0) {
    segs.push(videoSeg)
    if (mdHtml) segs.push({ type: 'md', html: mdHtml })
  } else {
    if (mdHtml) segs.push({ type: 'md', html: mdHtml })
    segs.push(videoSeg)
  }
  return segs
})

watch(selectedId, () => {
  deleteArmed.value = false
  formError.value = ''
})

onMounted(loadTemplates)
onBeforeUnmount(() => {
  clearTimeout(saveTimer)
  clearTimeout(armTimer)
})
</script>

<template>
  <div class="ce-page">
    <div class="ce-grid">
      <!-- 左：模板列表 -->
      <aside class="ce-col ce-tpls panel">
        <div class="ce-col-head">
          <h2>模板</h2>
          <button class="mini primary" type="button" @click="createTemplate">+ 新建</button>
        </div>
        <div class="ce-tpl-list">
          <button
            v-for="t in templates"
            :key="t.id"
            type="button"
            class="ce-tpl"
            :class="{ active: t.id === selectedId }"
            @click="selectTemplate(t)"
          >
            <span class="ce-tpl-name">{{ t.name || '未命名' }}</span>
            <span class="ce-tpl-meta">
              <span class="badge" :class="'mt-' + (t.msg_type || 'auto')">{{ msgTypeLabel(t.msg_type) }}</span>
              <span class="muted">{{ (t.blocks || []).length }} 块</span>
            </span>
          </button>
          <div v-if="!templates.length" class="empty">暂无模板，点击「+ 新建」</div>
        </div>
        <div class="ce-tpl-foot muted">共 {{ templates.length }} 个模板</div>
      </aside>

      <!-- 中：积木列表 + 积木库 -->
      <section class="ce-col ce-main">
        <template v-if="selectedTemplate">
          <div class="ce-main-head panel">
            <div class="ce-title">
              <strong>{{ selectedTemplate.name || '未命名模板' }}</strong>
              <span class="badge" :class="'mt-' + (selectedTemplate.msg_type || 'auto')">{{ msgTypeLabel(selectedTemplate.msg_type) }}</span>
              <span class="muted">{{ blocks.length }} 个积木</span>
            </div>
            <div class="ce-head-actions">
              <span class="muted ce-save-state">{{ saveState }}</span>
              <button class="mini" type="button" @click="exportTemplate">导出 JSON</button>
            </div>
          </div>

          <div v-if="currentIssues.length" class="inline-alert ce-issues">
            <strong>当前模板有待修复的问题</strong>
            <ul>
              <li v-for="(e, i) in currentIssues" :key="i">{{ e }}</li>
            </ul>
          </div>

          <div class="ce-blocks panel">
            <div v-if="!blocks.length" class="empty ce-empty">
              还没有积木。从下方「积木库」点击添加，或先添加一个文本积木。
            </div>
            <div
              v-for="row in blockRows"
              :key="row.key"
              class="ce-row"
              :class="{ multi: row.items.length > 1 }"
            >
              <div
                v-for="({ b, i }) in row.items"
                :key="b.id"
                :id="'ce-b-' + b.id"
                class="ce-block"
                :class="{
                  dragging: dragFrom === i,
                  dragover: dragOver === i,
                  invalid: !!validateBlockLocal(b),
                }"
                @dragover.prevent="onDragOver(i)"
                @dragleave="onDragLeave(i)"
                @drop.prevent="onDrop(i)"
              >
                <span
                  class="ce-grip"
                  draggable="true"
                  title="拖动排序（拖到同类积木旁边自动并排成一行）"
                  @dragstart="onDragStart(i, $event)"
                  @dragend="onDragEnd"
                >⋮⋮</span>
                <span class="ce-index">{{ i + 1 }}</span>
                <span class="ce-kind-badge" :class="'kg-' + kindInfo(b.kind).group">{{ kindInfo(b.kind).label }}</span>
                <span
                  v-if="rowInfo(blocks, i).total > 1"
                  class="ce-row-tag"
                  :title="isButtonKind(b.kind) ? '同一行按钮：QQ 中横向排列（每行最多 5 个）' : '同一行文本：QQ 中拼成一行（空格分隔）'"
                >同行 {{ rowInfo(blocks, i).pos + 1 }}/{{ rowInfo(blocks, i).total }}</span>

                <div class="ce-fields">
                  <label v-for="f in kindInfo(b.kind).fields" :key="f.key" class="ce-field">
                    <span class="ce-field-label">{{ f.label }}</span>
                    <select v-if="f.type === 'select'" v-model="b[f.key]" @change="onEdit">
                      <option v-for="o in f.options" :key="o.value" :value="o.value">{{ o.label }}</option>
                    </select>
                    <input
                      v-else-if="f.type === 'number'"
                      type="number"
                      min="0"
                      :value="b[f.key]"
                      :placeholder="f.ph || ''"
                      @input="setNum(b, f.key, $event)"
                    />
                    <input
                      v-else
                      type="text"
                      v-model="b[f.key]"
                      :placeholder="f.ph || ''"
                      @input="onEdit"
                    />
                  </label>
                  <div v-if="!kindInfo(b.kind).fields.length" class="ce-nofield muted">无内容属性</div>
                  <div v-if="validateBlockLocal(b)" class="ce-block-err">{{ validateBlockLocal(b) }}</div>
                </div>

                <select
                  class="ce-kind-select"
                  :value="b.kind"
                  title="切换积木类型"
                  @change="changeKind(i, $event.target.value)"
                >
                  <option v-for="k in KIND_ORDER" :key="k" :value="k">{{ KIND_INFO[k].label }}</option>
                </select>

                <div class="ce-row-actions">
                  <button class="mini ghost" type="button" title="上移" :disabled="i === 0" @click="moveBlock(i, -1)">↑</button>
                  <button class="mini ghost" type="button" title="下移" :disabled="i === blocks.length - 1" @click="moveBlock(i, 1)">↓</button>
                  <button
                    v-if="canJoinRow(i) || inMultiRow(i)"
                    class="mini ghost"
                    :class="{ 'ce-row-on': inMultiRow(i) }"
                    type="button"
                    :title="inMultiRow(i) ? '拆出为独立一行' : '与上一个同类积木并排放在同一行（按钮 → QQ 一行多钮；文本 → QQ 一行拼接）'"
                    @click="toggleRow(i)"
                  >{{ inMultiRow(i) ? '拆行' : '同行' }}</button>
                  <button class="mini ghost" type="button" title="复制" @click="duplicateBlock(i)">复制</button>
                  <button class="mini danger" type="button" title="删除" @click="removeBlock(i)">删除</button>
                </div>
              </div>
            </div>
          </div>

          <div class="ce-palette panel">
            <div class="ce-palette-head">
              <h2>积木库</h2>
              <div class="segmented wrap">
                <button
                  v-for="c in PALETTE_CATS"
                  :key="c.id"
                  type="button"
                  :class="{ on: paletteCat === c.id }"
                  @click="paletteCat = c.id"
                >{{ c.label }}</button>
              </div>
            </div>
            <div class="ce-palette-grid">
              <button
                v-for="p in paletteItems"
                :key="p.id"
                type="button"
                class="ce-palette-item"
                :class="'kg-' + kindInfo(p.kind).group"
                :disabled="paletteDisabled(p)"
                :title="paletteDisabled(p) ? (isVideoKind(p.kind) ? '视频积木最多 1 个' : '按钮最多 5 个') : '点击添加'"
                @click="addBlock(p)"
              >
                <span class="ce-palette-name">{{ p.label }}</span>
                <span class="ce-palette-type">{{ kindInfo(p.kind).label }}</span>
              </button>
            </div>
            <div class="ce-palette-hint muted">点击添加（自动遵守视频首/末位、按钮置底最多 5 个的规则）。同一行的多个卡片左右并排：添加同类积木会自动并入相邻行，也可把卡片拖到另一张卡片旁边，或点行内「同行 / 拆行」。QQ 侧：同一行文本拼成一行（空格分隔），同一行按钮合并为一行按钮（每行最多 5 个）。</div>
          </div>
        </template>

        <div v-else class="panel empty ce-no-tpl">
          暂无模板。点击左侧「+ 新建」创建一个模板开始编辑。
        </div>
      </section>

      <!-- 右：模板属性 + 实时预览 -->
      <aside class="ce-col ce-side">
        <div class="panel ce-props">
          <div class="panel-head">
            <div class="panel-title"><span class="panel-dot"></span><h2>模板属性</h2></div>
          </div>
          <template v-if="selectedTemplate">
            <div class="ce-prop">
              <label>模板名称</label>
              <input type="text" v-model="selectedTemplate.name" placeholder="模板名称" @input="onEdit" />
            </div>
            <div class="ce-prop">
              <label>渲染方式</label>
              <div class="segmented">
                <button
                  v-for="m in MSG_TYPES"
                  :key="m.id"
                  type="button"
                  :class="{ on: selectedTemplate.msg_type === m.id }"
                  @click="setMsgType(m.id)"
                >{{ m.label }}</button>
              </div>
              <small class="muted">{{ msgTypeHint }}</small>
            </div>
            <div class="ce-prop-row">
              <button class="primary" type="button" @click="saveNow">保存模板</button>
              <button class="danger" type="button" @click="onDeleteClick">{{ deleteArmed ? '再次点击确认删除' : '删除模板' }}</button>
            </div>
            <div v-if="formError" class="inline-alert ce-formerr">{{ formError }}</div>
            <div v-if="savedAt" class="muted ce-saved">最近保存：{{ savedAt }}</div>
          </template>
          <div v-else class="empty">未选择模板</div>
        </div>

        <div class="panel ce-preview">
          <div class="panel-head">
            <div class="panel-title"><span class="panel-dot"></span><h2>实时预览</h2></div>
            <div class="segmented">
              <button type="button" :class="{ on: previewSample }" @click="previewSample = true">示例值</button>
              <button type="button" :class="{ on: !previewSample }" @click="previewSample = false">占位符</button>
            </div>
          </div>
          <div class="ce-chat">
            <div v-if="!blocks.length" class="empty">暂无积木</div>
            <template v-else>
              <div class="ce-chat-time">14:32</div>
              <div class="ce-chat-msg">
                <div class="ce-chat-avatar">群</div>
                <div class="ce-chat-main">
                  <div class="ce-chat-name">接收群</div>
                  <template v-for="(seg, si) in previewSegments" :key="si">
                    <div v-if="seg.type === 'video'" class="ce-chat-bubble video">{{ seg.text }}</div>
                    <div v-else class="ce-chat-bubble" v-html="seg.html"></div>
                  </template>
                </div>
              </div>
            </template>
          </div>
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.ce-page { width: 100%; }
.ce-grid {
  display: grid;
  grid-template-columns: 220px minmax(0, 1fr) 340px;
  gap: 14px;
  align-items: start;
}
.ce-col { min-width: 0; }
.ce-main { display: flex; flex-direction: column; gap: 12px; }
.ce-side { display: flex; flex-direction: column; gap: 14px; }

/* ---- 模板列表 ---- */
.ce-tpls {
  position: sticky;
  top: 76px;
  max-height: calc(100vh - 96px);
  display: flex;
  flex-direction: column;
  padding: 12px;
}
.ce-col-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
.ce-tpl-list { display: flex; flex-direction: column; gap: 6px; overflow: auto; min-height: 0; flex: 1; }
.ce-tpl {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 5px;
  text-align: left;
  padding: 9px 10px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--bg-soft);
  color: var(--text);
  cursor: pointer;
}
.ce-tpl:hover { border-color: var(--accent); color: var(--text); }
.ce-tpl.active { border-color: var(--accent); background: var(--accent-soft); box-shadow: 0 0 0 1px var(--accent) inset; }
.ce-tpl-name { font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ce-tpl-meta { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.ce-tpl-foot { margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--border); }

/* 渲染方式徽标 */
.badge.mt-auto { color: #3b82f6; border-color: rgba(59, 130, 246, .35); background: rgba(59, 130, 246, .1); }
.badge.mt-markdown { color: #059669; border-color: rgba(5, 150, 105, .35); background: rgba(5, 150, 105, .1); }
.badge.mt-media { color: #8b5cf6; border-color: rgba(139, 92, 246, .35); background: rgba(139, 92, 246, .1); }

/* ---- 中部标题 / 提示 ---- */
.ce-main-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 11px 14px;
}
.ce-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.ce-title strong { font-size: 14px; }
.ce-head-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.ce-issues { display: block; }
.ce-issues ul { margin: 6px 0 0; padding-left: 18px; font-size: 12px; line-height: 1.6; }

/* ---- 积木列表（按行分组：同一行卡片左右并排） ---- */
.ce-blocks { padding: 12px; }
.ce-empty { padding: 26px 0; }
.ce-row {
  display: flex;
  align-items: stretch;
  gap: 8px;
  margin-bottom: 8px;
}
.ce-row:last-child { margin-bottom: 0; }
.ce-row > .ce-block { flex: 1 1 0; min-width: 0; margin-bottom: 0; }
.ce-row.multi .ce-field { flex: 1 1 100%; }
.ce-row.multi .ce-kind-badge { min-width: auto; }
.ce-row.multi .ce-block { padding: 8px 8px 8px 6px; gap: 6px; }
.ce-row.multi .ce-row-actions { flex: 1 1 auto; justify-content: flex-end; }
.ce-block {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 10px 10px 8px;
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent);
  border-radius: 12px;
  background: var(--bg-soft);
  transition: border-color .12s, box-shadow .12s, opacity .12s;
}
.ce-block.dragging { opacity: .45; }
.ce-block.dragover { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent-soft); }
.ce-block.invalid { border-left-color: var(--bad); }
.ce-block.kg-media, .ce-palette-item.kg-media { border-left-color: #a78bfa; }
.ce-block.kg-button, .ce-palette-item.kg-button { border-left-color: #f59e0b; }
.ce-block.kg-decor, .ce-palette-item.kg-decor { border-left-color: #94a3b8; }
.ce-grip {
  flex: none;
  width: 18px;
  line-height: 28px;
  text-align: center;
  color: var(--muted);
  cursor: grab;
  user-select: none;
  font-size: 12px;
  letter-spacing: -1px;
}
.ce-grip:active { cursor: grabbing; }
.ce-index {
  flex: none;
  width: 22px;
  height: 22px;
  margin-top: 3px;
  border-radius: 7px;
  background: var(--card);
  border: 1px solid var(--border);
  color: var(--muted);
  font-size: 11px;
  display: grid;
  place-items: center;
  font-family: var(--mono);
}
.ce-kind-badge {
  flex: none;
  min-width: 72px;
  padding: 3px 8px;
  margin-top: 2px;
  border-radius: 8px;
  font-size: 11.5px;
  font-weight: 600;
  text-align: center;
  color: var(--accent);
  background: var(--accent-soft);
  border: 1px solid color-mix(in srgb, var(--accent) 30%, transparent);
  white-space: nowrap;
}
.ce-kind-badge.kg-media { color: #8b5cf6; background: rgba(139, 92, 246, .12); border-color: rgba(139, 92, 246, .3); }
.ce-kind-badge.kg-button { color: #d97706; background: rgba(245, 158, 11, .12); border-color: rgba(245, 158, 11, .3); }
.ce-kind-badge.kg-decor { color: var(--muted); background: var(--card); border-color: var(--border); }
.ce-row-tag {
  flex: none;
  margin-top: 2px;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 600;
  color: #d97706;
  background: rgba(245, 158, 11, .12);
  border: 1px solid rgba(245, 158, 11, .3);
  white-space: nowrap;
}
.ce-row-actions button.ce-row-on { color: #d97706; border-color: rgba(245, 158, 11, .5); background: rgba(245, 158, 11, .12); }

.ce-fields { flex: 1 1 260px; min-width: 0; display: flex; flex-wrap: wrap; gap: 8px 10px; align-items: flex-end; }
.ce-field { flex: 1 1 150px; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.ce-field-label { font-size: 11px; color: var(--muted); }
.ce-field input, .ce-field select { width: 100%; padding: 6px 8px; font-size: 12.5px; }
.ce-nofield { padding: 7px 0; font-size: 12px; }
.ce-block-err { flex: 1 1 100%; font-size: 11.5px; color: var(--bad); }

.ce-kind-select { flex: none; width: 112px; padding: 6px 6px; font-size: 12px; }
.ce-row-actions { flex: none; display: flex; align-items: center; gap: 3px; flex-wrap: wrap; }
.ce-row-actions button { padding: 3px 7px; }

/* ---- 积木库 ---- */
.ce-palette { padding: 12px; }
.ce-palette-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
.ce-palette-grid { display: flex; flex-wrap: wrap; gap: 8px; }
.ce-palette-item {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 38px;
  padding: 0 12px;
  border-radius: 10px;
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent);
  background: var(--bg-soft);
  color: var(--text);
  cursor: pointer;
}
.ce-palette-item:hover:not(:disabled) { border-color: var(--accent); color: var(--text); background: var(--accent-soft); }
.ce-palette-name { font-size: 12.5px; }
.ce-palette-type { font-size: 10.5px; color: var(--muted); }
.ce-palette-hint { margin-top: 9px; }

/* ---- 右栏：属性与预览 ---- */
.ce-props, .ce-preview { padding: 14px; }
.ce-prop { display: flex; flex-direction: column; gap: 6px; margin-bottom: 12px; }
.ce-prop > label { font-size: 12px; color: var(--muted); }
.ce-prop input { width: 100%; }
.ce-prop small { line-height: 1.5; }
.ce-prop-row { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 4px; }
.ce-prop-row button { flex: 1; min-width: 110px; }
.ce-formerr { margin-top: 10px; }
.ce-saved { margin-top: 8px; }
.ce-preview .panel-head { flex-wrap: wrap; gap: 8px; }
.ce-preview .segmented button { padding: 4px 10px; font-size: 12px; }

.ce-chat {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px;
  max-height: 560px;
  overflow: auto;
}
.ce-chat-time { text-align: center; font-size: 11px; color: var(--muted); margin-bottom: 10px; }
.ce-chat-msg { display: flex; gap: 8px; }
.ce-chat-avatar {
  flex: none;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  background: linear-gradient(135deg, var(--accent), var(--accent-2));
  color: #fff;
  display: grid;
  place-items: center;
  font-size: 12px;
  font-weight: 600;
}
.ce-chat-main { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 6px; }
.ce-chat-name { font-size: 11px; color: var(--muted); }
.ce-chat-bubble {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 12px;
  border-top-left-radius: 4px;
  padding: 10px 12px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--text);
  word-break: break-word;
}
.ce-chat-bubble.video {
  display: flex;
  align-items: center;
  justify-content: center;
  background: #1f2937;
  border-color: #1f2937;
  color: #fff;
  padding: 16px;
}
.ce-chat-bubble :deep(img) { max-width: 100%; border-radius: 6px; display: block; margin: 4px 0; }
.ce-chat-bubble :deep(h3) { margin: 4px 0; font-size: 15px; }
.ce-chat-bubble :deep(a) { color: var(--accent); }
.ce-chat-bubble :deep(a.btn) {
  display: block;
  margin: 6px 0;
  padding: 8px 10px;
  text-align: center;
  color: #fff;
  border-radius: 8px;
  text-decoration: none;
  font-size: 13px;
}
.ce-chat-bubble :deep(a.btn--primary) { background: var(--accent); }
.ce-chat-bubble :deep(a.btn--default) { background: #6b7280; }
.ce-chat-bubble :deep(a.btn--success) { background: #16a34a; }
.ce-chat-bubble :deep(a.btn--danger) { background: #dc2626; }
/* 同一行按钮：横向等宽排列（对齐 QQ ActionRow 一行多钮） */
.ce-chat-bubble :deep(.btn-row) { display: flex; gap: 6px; margin: 6px 0; }
.ce-chat-bubble :deep(.btn-row a.btn) { flex: 1 1 0; min-width: 0; margin: 0; padding: 8px 6px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.ce-no-tpl { padding: 48px 16px; }

@media (max-width: 1280px) {
  .ce-grid { grid-template-columns: 200px minmax(0, 1fr); }
  .ce-tpls { top: 72px; }
  .ce-side { grid-column: 1 / -1; display: grid; grid-template-columns: 300px minmax(0, 1fr); gap: 14px; align-items: start; }
}
@media (max-width: 820px) {
  .ce-grid { grid-template-columns: 1fr; }
  .ce-tpls { position: static; max-height: 240px; }
  .ce-side { grid-template-columns: 1fr; }
  .ce-block { padding: 9px 8px; }
  .ce-kind-select { width: 100%; }
  .ce-row-actions { width: 100%; justify-content: flex-end; }
}
</style>

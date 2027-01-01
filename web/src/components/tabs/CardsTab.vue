<script setup>
// 消息模板页：左边模板列表，中间积木拼装，右边实时预览。
// 数据模型不变：blocks 为扁平卡 {id,type,kind,label,url,style,value,x,y}；
// 同一 y 的连续同类积木 = 同一行（文本 → QQ 一行文本，按钮 → QQ 一行按钮，最多 5 个）。
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { apiGet, apiPostBody, toast } from '../../composables/store.js'
import { renderPreview } from '../cards/renderBlocks.js'
import {
  KIND_INFO, KIND_ORDER, kindInfo, isVideoKind, isButtonKind, rowInfo, sameRowCat, isInlineTextKind,
  PALETTE, PALETTE_CATS, normalizeTemplates, normalizeBlock, applyOrder,
  validateBlockLocal, validateTemplate, genBlockId
} from '../cards/kindInfo.js'

const MSG_TYPES = [
  { id: 'auto', label: '自动' },
  { id: 'markdown', label: 'Markdown' },
  { id: 'media', label: '媒体' }
]
const MSG_TYPE_HINT = {
  auto: '按全局 Markdown 开关自动选择',
  markdown: '按 Markdown 发送（支持标题、按钮）',
  media: '以图片/视频链接发送'
}

const templates = ref([])
const selectedId = ref('')
const formError = ref('')
const saving = ref(false)
const savedAt = ref('')
const paletteCat = ref('all')
const previewSample = ref(true)

let saveTimer = null
let pendingSave = false
let pendingOpts = null

const selectedTemplate = computed(() => templates.value.find(t => t.id === selectedId.value) || null)
const blocks = computed(() => (selectedTemplate.value && selectedTemplate.value.blocks) || [])
const currentIssues = computed(() => (selectedTemplate.value ? validateTemplate(selectedTemplate.value) : []))
const paletteItems = computed(() => (paletteCat.value === 'all' ? PALETTE : PALETTE.filter(p => p.cat === paletteCat.value)))
const msgTypeHint = computed(() => MSG_TYPE_HINT[(selectedTemplate.value && selectedTemplate.value.msg_type) || 'auto'])
const saveState = computed(() => saving.value ? '保存中…' : (savedAt.value ? '已保存 ' + savedAt.value : '修改后会自动保存'))
function msgTypeLabel(mt) {
  const m = MSG_TYPES.find(x => x.id === (mt || 'auto'))
  return m ? m.label : (mt || '自动')
}

function orderOnlyIssues(list) {
  const out = []
  const vids = list.map((b, i) => (isVideoKind(b.kind) ? i : -1)).filter(i => i >= 0)
  if (vids.length > 1) out.push('视频积木最多 1 个')
  if (vids.length === 1 && vids[0] !== 0 && vids[0] !== list.length - 1) out.push('视频积木只能放在第一位或最后一位')
  const btns = list.map((b, i) => (isButtonKind(b.kind) ? i : -1)).filter(i => i >= 0)
  if (btns.length > 5) out.push('按钮最多 5 个')
  if (btns.length) {
    const first = btns[0]
    if (list.slice(first).some(b => !isButtonKind(b.kind))) out.push('按钮必须放在所有其他积木后面')
  }
  let rowCount = 0
  let prevY = null
  list.forEach(b => {
    if (b && isButtonKind(b.kind)) {
      const y = Number(b.y)
      rowCount = (prevY !== null && y === prevY) ? rowCount + 1 : 1
      prevY = y
      if (rowCount > 5) out.push('按钮每行最多 5 个')
    } else { rowCount = 0; prevY = null }
  })
  return out
}

async function loadTemplates() {
  try {
    const d = await apiGet('templates/get')
    templates.value = d && d.ok && Array.isArray(d.templates) ? normalizeTemplates(d.templates) : []
  } catch (_) { templates.value = [] }
  if (templates.value.length) {
    if (!selectedId.value || !templates.value.some(t => t.id === selectedId.value)) selectedId.value = templates.value[0].id
  } else selectedId.value = ''
}

function allIssues() {
  const out = []
  templates.value.forEach(t => validateTemplate(t).forEach(e => out.push(`${t.name || '未命名'}：${e}`)))
  return out
}

async function persist({ silent = true } = {}) {
  if (saving.value) { pendingSave = true; pendingOpts = { silent }; return false }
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
    if (allIssues().length) { formError.value = allIssues()[0]; return }
    persist({ silent: true })
  }, 600)
}
function onEdit() { formError.value = ''; scheduleSave() }
async function saveNow() {
  clearTimeout(saveTimer); saveTimer = null
  await persist({ silent: false })
}

function createTemplate() {
  const id = 'tpl_' + Date.now() + Math.random().toString(36).slice(2, 6)
  templates.value.push({ id, name: '模板 ' + (templates.value.length + 1), blocks: [], layout: {}, for_media: false, msg_type: 'auto' })
  selectedId.value = id
  formError.value = ''
  persist({ silent: true })
}
function ensureTemplate() {
  if (selectedTemplate.value) return true
  if (!templates.value.length) { createTemplate(); return !!selectedTemplate.value }
  selectedId.value = templates.value[0].id
  return !!selectedTemplate.value
}
function deleteTemplate() {
  const idx = templates.value.findIndex(x => x.id === selectedId.value)
  if (idx < 0) return
  if (!window.confirm('确定删除模板「' + (templates.value[idx].name || '未命名') + '」吗？')) return
  templates.value.splice(idx, 1)
  const next = templates.value[idx] || templates.value[idx - 1] || null
  selectedId.value = next ? next.id : ''
  formError.value = ''
  clearTimeout(saveTimer)
  persist({ silent: true })
}

function insertionIndex(b) {
  const list = blocks.value
  const firstBtn = list.findIndex(x => isButtonKind(x.kind))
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
  if (isVideoKind(b.kind) && blocks.value.some(x => isVideoKind(x.kind))) { toast('视频积木最多 1 个'); return }
  if (isButtonKind(b.kind) && blocks.value.filter(x => isButtonKind(x.kind)).length >= 5) { toast('按钮最多 5 个'); return }
  b.y = -1
  const idx = insertionIndex(b)
  const list = blocks.value
  const prev = list[idx - 1]
  const next = list[idx]
  const canJoin = (other) => sameRowCat(other, b) && !(isButtonKind(b.kind) && rowInfo(list, list.indexOf(other)).total >= 5)
  if (canJoin(prev)) b.y = Number(prev.y)
  else if (canJoin(next)) b.y = Number(next.y)
  list.splice(idx, 0, b)
  applyOrder(list)
  onEdit()
}
function removeBlock(i) { blocks.value.splice(i, 1); applyOrder(blocks.value); onEdit() }
function moveBlock(i, d) {
  const j = i + d
  if (j < 0 || j >= blocks.value.length) return
  const trial = blocks.value.slice()
  const tmp = trial[i]; trial[i] = trial[j]; trial[j] = tmp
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
  if (isInlineTextKind(copy.kind)) copy.y = Number(src.y)
  else copy.y = Math.max(-1, ...blocks.value.map(x => Number(x.y) || 0)) + 44
  let trial
  if (isButtonKind(copy.kind)) trial = [...blocks.value, copy]
  else { trial = blocks.value.slice(); trial.splice(i + 1, 0, copy) }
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
function setNum(b, key, e) { b[key] = Number(e.target.value) || 0; onEdit() }

function inMultiRow(i) { return rowInfo(blocks.value, i).total > 1 }
function canJoinRow(i) {
  const list = blocks.value
  return sameRowCat(list[i - 1], list[i]) && !inMultiRow(i)
}
function toggleRow(i) {
  const list = blocks.value
  const b = list[i]
  if (!b) return
  if (inMultiRow(i)) b.y = Number(b.y) + 1
  else {
    const prev = list[i - 1]
    if (!sameRowCat(prev, b)) { toast('上一个积木不是同类，不能放在同一行'); return }
    if (isButtonKind(b.kind) && rowInfo(list, i - 1).total >= 5) { toast('按钮每行最多 5 个'); return }
    b.y = Number(prev.y)
  }
  applyOrder(list)
  onEdit()
}

const blockRows = computed(() => {
  const list = blocks.value
  const rows = []
  list.forEach((b, i) => {
    const last = rows[rows.length - 1]
    if (last && sameRowCat(last.lastB, b) && Number(last.lastB.y) === Number(b.y)) {
      last.items.push({ b, i }); last.lastB = b
    } else rows.push({ key: b.id, items: [{ b, i }], lastB: b })
  })
  return rows
})

// 拖拽排序（拖到同类积木旁边自动并排）
const dragFrom = ref(-1)
const dragOver = ref(-1)
function onDragStart(i, e) {
  dragFrom.value = i
  if (e.dataTransfer) { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(i)) }
}
function onDragOver(i) { if (dragFrom.value >= 0 && dragFrom.value !== i) dragOver.value = i }
function onDragLeave(i) { if (dragOver.value === i) dragOver.value = -1 }
function onDragEnd() { dragFrom.value = -1; dragOver.value = -1 }
function onDrop(i) {
  const from = dragFrom.value
  onDragEnd()
  if (from < 0 || from === i) return
  const trial = blocks.value.map(x => ({ ...x }))
  const moved = trial.splice(from, 1)[0]
  trial.splice(i, 0, moved)
  const prev = trial[i - 1]
  const next = trial[i + 1]
  const rowFull = idx => isButtonKind(moved.kind) && rowInfo(trial, idx).total >= 5
  if (sameRowCat(prev, moved) && !rowFull(i - 1)) moved.y = Number(prev.y)
  else if (sameRowCat(moved, next) && !rowFull(i + 1)) moved.y = Number(next.y)
  else moved.y = -1
  applyOrder(trial)
  const issues = orderOnlyIssues(trial)
  if (issues.length) { toast(issues[0]); return }
  blocks.value.splice(0, blocks.value.length, ...trial)
  onEdit()
}

const SAMPLE_IMG = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='320' height='160'%3E%3Crect width='100%25' height='100%25' fill='%232563eb'/%3E%3Ctext x='50%25' y='50%25' fill='%23ffffff' font-size='20' font-family='sans-serif' text-anchor='middle' dominant-baseline='middle'%3E%E5%B0%81%E9%9D%A2%E5%9B%BE%3C/text%3E%3C/svg%3E"
const SAMPLE_CTX = {
  source: '抖音', peer_name: '阿明', time: '14:32', title: '示例标题', desc: '示例描述',
  link: 'https://example.com/video/1', image_url: SAMPLE_IMG, video_url: 'https://example.com/video.mp4'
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
  if (vi === 0) { segs.push(videoSeg); if (mdHtml) segs.push({ type: 'md', html: mdHtml }) }
  else { if (mdHtml) segs.push({ type: 'md', html: mdHtml }); segs.push(videoSeg) }
  return segs
})

watch(selectedId, () => { formError.value = '' })
onMounted(loadTemplates)
onBeforeUnmount(() => { clearTimeout(saveTimer) })
</script>

<template>
  <div class="tpl-layout">
    <!-- 模板列表 -->
    <aside class="card">
      <div class="card-h" style="padding:12px 12px 0">
        <div class="card-title">模板</div>
        <button class="btn sm primary" type="button" @click="createTemplate">+ 新建</button>
      </div>
      <div class="tpl-list">
        <button v-for="t in templates" :key="t.id" class="tpl-item" :class="{ on: t.id === selectedId }" type="button" @click="selectedId = t.id">
          <strong>{{ t.name || '未命名模板' }}</strong>
          <small>{{ msgTypeLabel(t.msg_type) }} · {{ (t.blocks || []).length }} 个积木</small>
        </button>
        <div v-if="!templates.length" class="empty">还没有模板</div>
      </div>
    </aside>

    <!-- 编辑区 -->
    <section class="stack">
      <template v-if="selectedTemplate">
        <div class="card">
          <div class="card-b col">
            <div class="row wrap">
              <input v-model="selectedTemplate.name" class="input" style="flex:1;min-width:160px" placeholder="模板名称" @input="onEdit">
              <button class="btn sm danger" type="button" @click="deleteTemplate">删除模板</button>
            </div>
            <div class="row wrap">
              <div class="seg">
                <button v-for="m in MSG_TYPES" :key="m.id" type="button" :class="{ on: (selectedTemplate.msg_type || 'auto') === m.id }"
                  @click="selectedTemplate.msg_type = m.id; onEdit()">{{ m.label }}</button>
              </div>
              <span class="hint">{{ msgTypeHint }}</span>
            </div>
            <div class="row between">
              <span class="hint">修改后自动保存：{{ saveState }}</span>
              <button class="btn sm" type="button" @click="saveNow">立即保存</button>
            </div>
            <ul v-if="currentIssues.length" class="issues">
              <li v-for="(e, i) in currentIssues" :key="i">{{ e }}</li>
            </ul>
            <div v-if="formError" class="alert bad">{{ formError }}</div>
          </div>
        </div>

        <div class="card">
          <div class="card-h">
            <div class="card-title">消息内容</div>
            <span class="muted">拖到同类积木旁边可并排成一行</span>
          </div>
          <div class="card-b">
            <div v-for="row in blockRows" :key="row.key" class="block-row">
              <div
                v-for="({ b, i }) in row.items" :key="b.id" :id="'ce-b-' + b.id"
                class="block-card" :class="{ invalid: !!validateBlockLocal(b), dragging: dragFrom === i, dragover: dragOver === i }"
                @dragover.prevent="onDragOver(i)" @dragleave="onDragLeave(i)" @drop.prevent="onDrop(i)"
              >
                <div class="block-head">
                  <span
                    draggable="true" class="muted" style="cursor:grab" title="拖动排序"
                    @dragstart="onDragStart(i, $event)" @dragend="onDragEnd"
                  >⋮⋮</span>
                  <span class="block-idx">#{{ i + 1 }}</span>
                  <span class="kind-badge" :class="'kg-' + kindInfo(b.kind).group">{{ kindInfo(b.kind).label }}</span>
                  <span v-if="rowInfo(blocks, i).total > 1" class="row-tag">同一行 {{ rowInfo(blocks, i).pos + 1 }}/{{ rowInfo(blocks, i).total }}</span>
                  <select class="select" style="width:auto;padding:3px 6px;font-size:12px" :value="b.kind" title="切换积木类型" @change="changeKind(i, $event.target.value)">
                    <option v-for="k in KIND_ORDER" :key="k" :value="k">{{ KIND_INFO[k].label }}</option>
                  </select>
                  <div class="block-actions">
                    <button class="btn sm ghost" type="button" title="上移" :disabled="i === 0" @click="moveBlock(i, -1)">↑</button>
                    <button class="btn sm ghost" type="button" title="下移" :disabled="i === blocks.length - 1" @click="moveBlock(i, 1)">↓</button>
                    <button v-if="canJoinRow(i) || inMultiRow(i)" class="btn sm ghost" type="button"
                      :title="inMultiRow(i) ? '拆成独立一行' : '和上一个同类积木放在同一行'" @click="toggleRow(i)">
                      {{ inMultiRow(i) ? '拆开' : '并排' }}
                    </button>
                    <button class="btn sm ghost" type="button" title="复制" @click="duplicateBlock(i)">复制</button>
                    <button class="btn sm danger" type="button" title="删除" @click="removeBlock(i)">删除</button>
                  </div>
                </div>
                <div class="block-fields">
                  <label v-for="f in kindInfo(b.kind).fields" :key="f.key" class="field">
                    <span class="field-label">{{ f.label }}</span>
                    <select v-if="f.type === 'select'" v-model="b[f.key]" class="select" @change="onEdit">
                      <option v-for="o in f.options" :key="o.value" :value="o.value">{{ o.label }}</option>
                    </select>
                    <input v-else-if="f.type === 'number'" class="input" type="number" min="0" :value="b[f.key]" :placeholder="f.ph || ''" @input="setNum(b, f.key, $event)">
                    <input v-else class="input" type="text" v-model="b[f.key]" :placeholder="f.ph || ''" @input="onEdit">
                  </label>
                  <div v-if="!kindInfo(b.kind).fields.length" class="muted">没有可填的内容</div>
                </div>
                <div v-if="validateBlockLocal(b)" class="block-err">{{ validateBlockLocal(b) }}</div>
              </div>
            </div>
            <div v-if="!blocks.length" class="empty">还没有内容。点下面「添加积木」开始拼装。</div>

            <div class="section" style="padding-bottom:0">
              <div class="section-title">添加积木</div>
              <div class="row wrap" style="margin-bottom:10px">
                <div class="seg">
                  <button type="button" :class="{ on: paletteCat === 'all' }" @click="paletteCat = 'all'">全部</button>
                  <button v-for="c in PALETTE_CATS" :key="c.id" type="button" :class="{ on: paletteCat === c.id }" @click="paletteCat = c.id">{{ c.label }}</button>
                </div>
              </div>
              <div class="palette" style="margin-top:0">
                <button v-for="p in paletteItems" :key="p.label + p.kind" class="palette-btn" type="button" :disabled="paletteDisabled(p)" @click="addBlock(p)">
                  <strong>{{ p.label }}</strong>
                  <small>{{ kindInfo(p.kind).label }}</small>
                </button>
              </div>
              <p class="hint" style="margin:10px 0 0">
                视频只能放在第一或最后；按钮放在最后且最多 5 个。同一行的文字会拼成一行（空格隔开）；同一行的按钮在 QQ 里会横向排成一行（最多 5 个）。
              </p>
            </div>
          </div>
        </div>
      </template>
      <div v-else class="card empty">还没有模板，点左上角「+ 新建」创建一个</div>
    </section>

    <!-- 预览 -->
    <aside class="card preview-col">
      <div class="card-h">
        <div class="card-title">预览</div>
        <label class="row muted" style="font-size:12.5px">
          <input v-model="previewSample" type="checkbox">
          <span>用示例内容</span>
        </label>
      </div>
      <div class="preview-wrap">
        <div class="phone">
          <div class="phone-head">
            <span class="avatar" style="width:28px;height:28px;font-size:12px">抖</span>
            <div>
              <strong>QQ 收到的样子</strong>
              <div><small>来自抖音的消息</small></div>
            </div>
          </div>
          <template v-if="previewSegments.length">
            <template v-for="(seg, i) in previewSegments" :key="i">
              <div v-if="seg.type === 'video'" class="bubble video">{{ seg.text }}</div>
              <div v-else class="bubble" v-html="seg.html"></div>
            </template>
          </template>
          <div v-else class="muted" style="padding:18px;text-align:center">添加内容后这里会显示预览</div>
        </div>
      </div>
    </aside>
  </div>
</template>

<style scoped>
.block-card.dragging { opacity: .5; }
.block-card.dragover { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
</style>

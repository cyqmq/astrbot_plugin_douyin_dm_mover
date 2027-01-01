// 扁平积木（模板卡）元数据与线性编辑辅助。
// 与后端 dyf_core/model.py FLAT_KIND_INFO 保持同源：
//   type = 粗分类（约束/配色），kind = 细类型（内容语义与属性）
//   block = { id, type, kind, label?, url?, style?, value?, x, y }（无 data 字段）
// 后端按扁平卡的 (y, x) 排序；线性编辑器按数组顺序重写 y/x（assignOrder）：
//   - 普通积木独占一行：y = row * ROW_H、x = 0
//   - 同一行的连续按钮：y 相同、x 递增（0,1,2…）→ 后端合并为一行 ActionRow（每行最多 5 个）

export const ROW_H = 44

export const BUTTON_STYLES = [
  { value: 'primary', label: '主题色' },
  { value: 'default', label: '灰色' },
  { value: 'success', label: '绿色' },
  { value: 'danger', label: '红色' },
]

// 每种积木的显示名、所属分类、必填字段与可编辑字段
export const KIND_INFO = {
  text: {
    type: 'text', label: '文本', group: 'text', required: ['label'],
    fields: [{ key: 'label', label: '内容', type: 'text', ph: '输入文本，可使用 {source} 等占位符' }],
  },
  title: {
    type: 'text', label: '标题', group: 'text', required: ['label'],
    fields: [{ key: 'label', label: '标题文字', type: 'text', ph: '输入标题' }],
  },
  desc: {
    type: 'text', label: '描述', group: 'text', required: ['label'],
    fields: [{ key: 'label', label: '描述文字', type: 'text', ph: '输入描述' }],
  },
  image: {
    type: 'image', label: '转发的图片', group: 'media', required: [],
    fields: [{ key: 'label', label: '说明文字', type: 'text', ph: '可选，留空使用卡片标题' }],
  },
  image_url: {
    type: 'image', label: '自定义图片', group: 'media', required: ['url'],
    fields: [
      { key: 'url', label: '图片地址', type: 'text', ph: 'https://… 或 {image_url}' },
      { key: 'label', label: '说明文字', type: 'text', ph: '可选' },
    ],
  },
  video: {
    type: 'image', label: '转发的视频', group: 'media', required: [],
    fields: [{ key: 'label', label: '说明文字', type: 'text', ph: '可选' }],
  },
  video_url: {
    type: 'image', label: '自定义视频', group: 'media', required: ['url'],
    fields: [
      { key: 'url', label: '视频地址', type: 'text', ph: 'https://… 或 {video_url}' },
      { key: 'label', label: '说明文字', type: 'text', ph: '可选' },
    ],
  },
  gif: {
    type: 'image', label: 'GIF 动图', group: 'media', required: ['url'],
    fields: [
      { key: 'url', label: '动图地址', type: 'text', ph: 'https://…' },
      { key: 'label', label: '说明文字', type: 'text', ph: '可选' },
    ],
  },
  button: {
    type: 'button', label: '按钮', group: 'button', required: ['label'],
    fields: [
      { key: 'label', label: '按钮文字', type: 'text', ph: '请输入按钮文字' },
      { key: 'url', label: '跳转链接', type: 'text', ph: '可选，留空使用视频链接 {link}' },
      { key: 'style', label: '按钮颜色', type: 'select', options: BUTTON_STYLES },
    ],
  },
  link: {
    type: 'button', label: '链接按钮', group: 'button', required: ['label'],
    fields: [
      { key: 'label', label: '链接文字', type: 'text', ph: '请输入链接文字' },
      { key: 'url', label: '跳转链接', type: 'text', ph: '可选，留空使用视频链接 {link}' },
      { key: 'style', label: '按钮颜色', type: 'select', options: BUTTON_STYLES },
    ],
  },
  divider: {
    type: 'divider', label: '分割线', group: 'decor', required: [], fields: [],
  },
  gap: {
    type: 'divider', label: '间距', group: 'decor', required: [],
    fields: [{ key: 'value', label: '间距(px)', type: 'number', ph: '16' }],
  },
}

export const KIND_ORDER = Object.keys(KIND_INFO)

export const KIND_GROUPS = [
  { id: 'text', label: '文本' },
  { id: 'media', label: '媒体' },
  { id: 'button', label: '按钮' },
  { id: 'decor', label: '装饰' },
]

export function kindInfo(kind) {
  return KIND_INFO[kind] || KIND_INFO.text
}

// 兼容旧数据：无 kind 时按 type + label 推断
export function deriveKind(b) {
  if (b && b.kind && KIND_INFO[b.kind]) return b.kind
  const m = { '标题': 'title', '描述文字': 'desc', '视频': 'video', 'GIF动图': 'gif', '链接按钮': 'link', '间距': 'gap' }
  if (b && m[b.label]) return m[b.label]
  if (b && b.type === 'button') return 'button'
  if (b && b.type === 'image') return 'image'
  if (b && b.type === 'divider') return 'divider'
  if (b && b.kind === 'heading') return 'title'
  return 'text'
}

export const isVideoKind = k => k === 'video' || k === 'video_url'
export const isButtonKind = k => k === 'button' || k === 'link'
// 行内文本：同一 y 的连续 text/desc 积木合并为一行（空格分隔），与后端 _merge_inline_rows 对齐
export const isInlineTextKind = k => k === 'text' || k === 'desc'
// 可同行的两类积木：按钮（ActionRow 一行多钮）与行内文本（文本行）
export function sameRowCat(a, b) {
  if (!a || !b) return false
  if (isButtonKind(a.kind) && isButtonKind(b.kind)) return true
  if (isInlineTextKind(a.kind) && isInlineTextKind(b.kind)) return true
  return false
}

// 积木库（含占位符预设）：点击后追加到模板
export const PALETTE_CATS = [
  { id: 'all', label: '全部' },
  { id: 'placeholder', label: '占位符' },
  { id: 'text', label: '文本' },
  { id: 'media', label: '媒体' },
  { id: 'button', label: '按钮' },
  { id: 'decor', label: '装饰' },
]

export const PALETTE = [
  { id: 'b_txt', kind: 'text', cat: 'text', label: '文本' },
  { id: 'b_title', kind: 'title', cat: 'text', label: '标题' },
  { id: 'b_desc', kind: 'desc', cat: 'text', label: '描述' },
  { id: 'b_img', kind: 'image', cat: 'media', label: '转发的图片' },
  { id: 'b_imgurl', kind: 'image_url', cat: 'media', label: '自定义图片' },
  { id: 'b_video', kind: 'video', cat: 'media', label: '转发的视频' },
  { id: 'b_videourl', kind: 'video_url', cat: 'media', label: '自定义视频' },
  { id: 'b_gif', kind: 'gif', cat: 'media', label: 'GIF 动图' },
  { id: 'b_btn', kind: 'button', cat: 'button', label: '按钮' },
  { id: 'b_link', kind: 'link', cat: 'button', label: '链接按钮' },
  { id: 'b_div', kind: 'divider', cat: 'decor', label: '分割线' },
  { id: 'b_gap', kind: 'gap', cat: 'decor', label: '间距' },
  // 占位符预设：转发时由后端替换为真实值
  { id: 'p_source', kind: 'text', cat: 'placeholder', label: '来源平台', defaults: { label: '{source}' } },
  { id: 'p_peer', kind: 'text', cat: 'placeholder', label: '对方昵称', defaults: { label: '{peer_name}' } },
  { id: 'p_time', kind: 'text', cat: 'placeholder', label: '消息时间', defaults: { label: '{time}' } },
  { id: 'p_title', kind: 'title', cat: 'placeholder', label: '卡片标题', defaults: { label: '{title}' } },
  { id: 'p_desc', kind: 'desc', cat: 'placeholder', label: '卡片描述', defaults: { label: '{desc}' } },
  { id: 'p_link', kind: 'link', cat: 'placeholder', label: '视频链接', defaults: { label: '{link}', url: '{link}' } },
  { id: 'p_img', kind: 'image_url', cat: 'placeholder', label: '封面图', defaults: { url: '{image_url}' } },
  // 行内多元素：QQ 消息是纯文本流，同一行的多个信息写在同一个文本积木里（不支持多列排版）
  { id: 'p_inline', kind: 'text', cat: 'placeholder', label: '信息行（来源·昵称·时间）', defaults: { label: '{source} · {peer_name} · {time}' } },
]

let _seq = 0
export function genBlockId() {
  _seq += 1
  return 'c_' + Date.now().toString(36) + '_' + _seq
}

// 归一化单个积木：补 id/kind/type/默认属性
export function normalizeBlock(b, idx = 0) {
  const src = (b && typeof b === 'object') ? b : {}
  const kind = deriveKind(src)
  const info = kindInfo(kind)
  const out = {
    ...src,
    id: src.id || genBlockId(),
    type: info.type,
    kind,
  }
  if (kind === 'button' || kind === 'link') {
    if (!BUTTON_STYLES.some(s => s.value === out.style)) out.style = 'primary'
    if (out.label == null) out.label = ''
    if (out.url == null) out.url = ''
  } else if (kind === 'gap') {
    if (out.value == null || out.value === '') out.value = 16
    else out.value = Number(out.value) || 0
  } else if (info.fields.some(f => f.key === 'label') && out.label == null) {
    out.label = ''
  }
  // 线性编辑器不保留几何布局字段，仅保留顺序（y/x）；
  // 连续按钮同 y 表示同一行（QQ 一行多按钮），由 assignOrder 归一化
  delete out.width_cells
  out.x = 0
  const y = Number(out.y)
  out.y = Number.isFinite(y) ? y : idx * ROW_H
  return out
}

// 顺序归一化：把数组顺序写回 y/x，保留「连续同行块同 y = 同一行」的分组。
//   - 普通积木独占一行：y = row * ROW_H, x = 0
//   - 同一行的连续按钮：y 相同，x 递增（0,1,2…），后端合并为一行 ActionRow（每行最多 5 个）
//   - 同一行的连续 text/desc：y 相同，x 递增，后端合并为一行文本（空格分隔）
export function assignOrder(blocks) {
  const list = Array.isArray(blocks) ? blocks : []
  const origY = list.map(b => Number(b && b.y) || 0)
  let row = 0
  let col = 0
  list.forEach((b, i) => {
    if (!b) return
    if (i > 0) {
      const prev = list[i - 1]
      const sameRow = sameRowCat(prev, b) && origY[i] === origY[i - 1]
      if (sameRow) col += 1
      else { row += 1; col = 0 }
    }
    b.y = row * ROW_H
    b.x = col
    delete b.width_cells
  })
  return list
}

// 模板 blocks 归一化：按旧 (y, x) 顺序展开成线性顺序
export function normalizeBlocks(blocks) {
  const arr = Array.isArray(blocks) ? blocks : []
  const withIdx = arr.map((b, i) => ({ b, i }))
  withIdx.sort((a, c) => {
    const ay = Number(a.b && a.b.y) || 0
    const cy = Number(c.b && c.b.y) || 0
    if (ay !== cy) return ay - cy
    const ax = Number(a.b && a.b.x) || 0
    const cx = Number(c.b && c.b.x) || 0
    if (ax !== cx) return ax - cx
    return a.i - c.i
  })
  return assignOrder(withIdx.map(({ b }, i) => normalizeBlock(b, i)))
}

export function normalizeTemplates(list) {
  return (Array.isArray(list) ? list : []).map((t) => ({
    ...t,
    id: t.id || ('tpl_' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6)),
    name: t.name || '未命名模板',
    blocks: normalizeBlocks(t.blocks),
    layout: t.layout && typeof t.layout === 'object' ? t.layout : {},
    for_media: !!t.for_media,
    msg_type: ['auto', 'markdown', 'media'].includes(t.msg_type) ? t.msg_type : 'auto',
  }))
}

// 重写顺序字段（写回后端前必须调用，保证渲染顺序一致；保留按钮同行分组）
export function applyOrder(blocks) {
  return assignOrder(blocks)
}

// 返回第 i 块所在行的信息：{ pos, total }（仅可同行积木且行内 >1 时 total>1）
export function rowInfo(blocks, i) {
  const list = Array.isArray(blocks) ? blocks : []
  const b = list[i]
  if (!b) return { pos: 0, total: 1 }
  let start = i
  while (start > 0 && sameRowCat(list[start - 1], b) && Number(list[start - 1].y) === Number(b.y)) start -= 1
  let end = i
  while (end < list.length - 1 && sameRowCat(b, list[end + 1]) && Number(list[end + 1].y) === Number(b.y)) end += 1
  return { pos: i - start, total: end - start + 1 }
}

// 单个积木校验（与后端 validate_block 扁平卡分支一致）
export function validateBlockLocal(b) {
  const kind = b && b.kind
  const info = KIND_INFO[kind]
  if (!info) return `非法积木类型: ${kind || '空'}`
  if (b.type !== info.type) return `积木 kind「${kind}」的 type 必须为「${info.type}」`
  for (const k of info.required) {
    const v = b[k]
    if (v == null || !String(v).trim()) return `${info.label}缺少${k === 'label' ? '内容' : k === 'url' ? '地址' : k}`
  }
  if (isButtonKind(kind) && b.style != null && !BUTTON_STYLES.some(s => s.value === String(b.style))) {
    return `按钮颜色非法: ${b.style}`
  }
  return ''
}

// 顺序与数量约束（与后端 templates_set 校验 + QQ 按钮规则一致）
export function validateOrder(blocks) {
  const list = Array.isArray(blocks) ? blocks : []
  const issues = []
  list.forEach((b, i) => {
    const e = validateBlockLocal(b)
    if (e) issues.push(`第 ${i + 1} 块：${e}`)
    if (!b || !b.id) issues.push(`第 ${i + 1} 块：缺少 id`)
  })
  const vids = list.map((b, i) => (b && isVideoKind(b.kind) ? i : -1)).filter(i => i >= 0)
  if (vids.length > 1) issues.push('视频积木最多 1 个')
  if (vids.length === 1 && vids[0] !== 0 && vids[0] !== list.length - 1) {
    issues.push('视频积木只能在第一位或最后一位')
  }
  const btns = list.map((b, i) => (b && isButtonKind(b.kind) ? i : -1)).filter(i => i >= 0)
  if (btns.length > 5) issues.push('按钮最多 5 个')
  if (btns.length) {
    const firstBtn = btns[0]
    if (list.slice(firstBtn).some(b => b && !isButtonKind(b.kind))) {
      issues.push('按钮必须位于所有其他积木之后')
    }
  }
  // 同一行（连续按钮同 y）最多 5 个（QQ 官方上限；后端 templates_set 同校验）
  let rowCount = 0
  let prevY = null
  list.forEach((b) => {
    if (b && isButtonKind(b.kind)) {
      const y = Number(b.y)
      rowCount = (prevY !== null && y === prevY) ? rowCount + 1 : 1
      prevY = y
      if (rowCount > 5) issues.push('按钮每行最多 5 个')
    } else {
      rowCount = 0
      prevY = null
    }
  })
  return issues
}

export function validateTemplate(t) {
  const issues = []
  if (!t) return ['未选择模板']
  if (!String(t.name || '').trim()) issues.push('模板名称不能为空')
  if (!['auto', 'markdown', 'media'].includes(t.msg_type || 'auto')) issues.push('模板类型必须为 auto/markdown/media')
  issues.push(...validateOrder(t.blocks || []))
  return issues
}

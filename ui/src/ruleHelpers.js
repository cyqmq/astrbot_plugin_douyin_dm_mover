// 转发规则页的纯工具：规则草稿的读取 / 规范化 / 本地校验 / 一句话摘要（不依赖界面组件）。
// 校验规则和真实后端 validate_route_detail 一致：错误按 path 定位到草稿里的字段。
import { TYPE_LABEL, platformLabel, targetFullText } from './shared.js'

export const SOURCE_MODES = [
  { key: 'all', label: '全部' },
  { key: 'private', label: '仅私聊' },
  { key: 'group', label: '仅群聊' },
  { key: 'pick', label: '指定好友或群' },
]

export const KEYWORD_MAX_COUNT = 10
export const KEYWORD_MAX_LENGTH = 30

export function shortId(id) {
  const s = String(id ?? '')
  if (!s) return ''
  return s.length > 10 ? `${s.slice(0, 4)}…${s.slice(-4)}` : s
}

export function sourceKey(s) {
  return `${s.kind}:${s.id}`
}

export function umoOfTarget(res) {
  if (!res) return ''
  return `${res.adapter}:${res.kind === 'group' ? 'GroupMessage' : 'FriendMessage'}:${res.value}`
}

// 「手动填写」的目标（还没变成目标资源）：草稿里带 adapter_id + kind + target_id（编号）
export function isInlineBinding(b) {
  return !!(b && b.adapter_id && b.kind && String(b.target_id || '').trim())
}

export function inlineKey(b) {
  return `inline:${b.adapter_id}:${b.kind}:${b.target_id}`
}

export function bindingKey(b, i) {
  if (!b) return `b${i}`
  if (b.adapter_id) return inlineKey(b)
  return `res:${b.target_id}`
}

export function inlineUmo(b) {
  if (!b) return ''
  return `${b.adapter_id}:${b.kind === 'group' ? 'GroupMessage' : 'FriendMessage'}:${b.target_id}`
}

// 手动填写的目标 → 完整叫法（和 targetFullText 同一种格式：名字 · 平台 · 群聊 / 私聊 编号）
export function inlineTargetFullText(platforms, b) {
  if (!b) return ''
  const label = platformLabel(platforms, b.adapter_id)
  const sep = label.endsWith('）') ? '' : ' '
  const kindText = b.kind === 'group' ? '群聊' : '私聊'
  const detail = `${label}${sep}· ${kindText} ${b.target_id}`
  const name = String(b.display_name || '').trim()
  return name ? `${name} · ${detail}` : detail
}

// 规则来源条件 → 界面上的四种选法（全部 / 仅私聊 / 仅群聊 / 指定）
export function sourceModeOf(rule) {
  const sources = (rule && rule.match && rule.match.sources) || []
  if (!sources.length) return 'all'
  if (sources.every((s) => s.kind === 'private' && !s.id)) return 'private'
  if (sources.every((s) => s.kind === 'group' && !s.id)) return 'group'
  return 'pick'
}

// 切换来源选法：只改 match.sources；「指定」保留已经选好的具体好友/群
export function setSourceMode(rule, mode) {
  if (!rule.match) rule.match = {}
  const cur = Array.isArray(rule.match.sources) ? rule.match.sources : []
  if (mode === 'all') rule.match.sources = []
  else if (mode === 'private') rule.match.sources = [{ kind: 'private', id: '' }]
  else if (mode === 'group') rule.match.sources = [{ kind: 'group', id: '' }]
  else rule.match.sources = cur.filter((s) => s && s.id)
}

export function friendName(f) {
  return (f && (f.remark_name || f.nickname)) || ''
}

export function sourceLabel(s, ctx) {
  const kind = s && s.kind
  const id = String((s && s.id) || '')
  if (!id) return kind === 'private' ? '所有私聊' : '所有群聊'
  if (kind === 'private') {
    const f = ((ctx && ctx.friends) || []).find((x) => String(x.uid) === id)
    if (f) return friendName(f) || `私聊 ${shortId(id)}`
    return `私聊 ${shortId(id)}`
  }
  const g = ((ctx && ctx.groups) || []).find((x) => String(x.group_id) === id)
  if (g && g.name) return g.name
  return `群 ${shortId(id)}`
}

export function sourceSentence(rule, ctx) {
  const sources = (rule && rule.match && rule.match.sources) || []
  if (!sources.length) return '任何私信或群消息'
  if (sources.every((s) => s.kind === 'private' && !s.id)) return '所有私聊'
  if (sources.every((s) => s.kind === 'group' && !s.id)) return '所有群聊'
  const parts = []
  if (sources.some((s) => s.kind === 'private' && !s.id)) parts.push('所有私聊')
  if (sources.some((s) => s.kind === 'group' && !s.id)) parts.push('所有群聊')
  for (const s of sources) {
    if (s.id) parts.push(sourceLabel(s, ctx))
  }
  return parts.join('、')
}

export function typeTextOf(types) {
  const list = Array.isArray(types) ? types : []
  if (!list.length) return '所有内容'
  return list.map((t) => TYPE_LABEL[t] || t).join('、')
}

// 关键词输入框（逗号 / 换行分隔）→ 数组
export function splitKeywords(text) {
  const out = []
  for (const part of String(text ?? '').split(/[,，;；\n]+/)) {
    const k = part.trim()
    if (k && !out.includes(k)) out.push(k)
  }
  return out
}

export function keywordsText(list) {
  return (Array.isArray(list) ? list : []).join('，')
}

// 模板里的媒体块数量（图片 + 视频；和后端 validate_template 的算法一致：纵向流程里算，行里不算）
export function mediaCountOfTemplate(tpl) {
  if (!tpl || !Array.isArray(tpl.blocks)) return 0
  let n = 0
  const walk = (blocks) => {
    for (const b of blocks || []) {
      if (!b || typeof b !== 'object') continue
      if (b.type === 'column' && Array.isArray(b.children)) {
        walk(b.children)
        continue
      }
      if (b.type === 'image' || b.type === 'video') n += 1
    }
  }
  walk(tpl.blocks)
  return n
}

export function findTemplate(ctx, id) {
  const tid = String(id || '')
  if (!tid) return null
  return ((ctx && ctx.templates) || []).find((t) => t.id === tid) || null
}

export function platformOf(ctx, adapterId) {
  return ((ctx && ctx.platforms) || []).find((p) => p.id === adapterId) || null
}

export function isOfficialAdapter(ctx, adapterId) {
  const p = platformOf(ctx, adapterId)
  const kind = String((p && p.type) || adapterId || '').toLowerCase()
  return kind.startsWith('qq_official')
}

// 这条「目标绑定」实际会用的模板 id（指定模板 → 目标默认模板 → 内置默认模板）
export function effectiveTemplateId(binding, res) {
  return String((binding && binding.template_id) || (res && res.default_template_id) || 'tpl_default')
}

export function emptyRule() {
  return {
    id: '',
    name: '',
    enabled: true,
    fallback: false,
    match: { sources: [], types: [], keywords_include: [], keywords_exclude: [] },
    targets: [],
  }
}

export function cloneRule(rule) {
  return JSON.parse(JSON.stringify(rule || {}))
}

// 把规则整理成编辑器用的干净草稿（缺的字段补默认值；旧式内嵌目标换成目标资源引用）
export function normalizeRuleForEdit(rule, ctx) {
  const r = cloneRule(rule)
  r.id = String(r.id || '')
  r.name = String(r.name || '')
  r.enabled = r.enabled !== false
  r.fallback = !!r.fallback
  const m = r.match && typeof r.match === 'object' ? r.match : {}
  r.match = {
    sources: (Array.isArray(m.sources) ? m.sources : [])
      .filter((s) => s && (s.kind === 'private' || s.kind === 'group'))
      .map((s) => ({ kind: s.kind, id: String(s.id ?? '') })),
    types: Array.isArray(m.types) ? m.types.filter((t) => TYPE_LABEL[t]) : [],
    keywords_include: Array.isArray(m.keywords_include) ? m.keywords_include.map((x) => String(x)) : [],
    keywords_exclude: Array.isArray(m.keywords_exclude) ? m.keywords_exclude.map((x) => String(x)) : [],
  }
  const targets = (ctx && ctx.targets) || []
  r.targets = (Array.isArray(r.targets) ? r.targets : [])
    .map((t) => {
      if (!t || typeof t !== 'object') return null
      if (t.target_id && !t.adapter_id) {
        return { target_id: String(t.target_id), template_id: String(t.template_id || '') }
      }
      // 旧式内嵌写法：按「平台 + 类型 + 编号」找已有的目标资源
      const found = targets.find(
        (x) => x.adapter === t.adapter_id && x.kind === t.kind && String(x.value) === String(t.target_id),
      )
      return found ? { target_id: found.id, template_id: String(t.template_id || '') } : null
    })
    .filter(Boolean)
  return r
}

// 提交给后端的干净写法（去掉界面用的临时字段）
export function payloadOfRule(draft) {
  const r = cloneRule(draft)
  const m = r.match || {}
  const cleanKw = (list) => {
    const out = []
    for (const k of Array.isArray(list) ? list : []) {
      const text = String(k ?? '').trim()
      if (text && !out.includes(text)) out.push(text)
    }
    return out
  }
  r.name = String(r.name || '').trim()
  r.enabled = r.enabled !== false
  r.fallback = !!r.fallback
  r.match = {
    sources: (Array.isArray(m.sources) ? m.sources : [])
      .filter((s) => s && (s.kind === 'private' || s.kind === 'group'))
      .map((s) => ({ kind: s.kind, id: String(s.id ?? '').trim() })),
    types: Array.isArray(m.types) ? m.types.slice() : [],
    keywords_include: cleanKw(m.keywords_include),
    keywords_exclude: cleanKw(m.keywords_exclude),
  }
  r.targets = (Array.isArray(r.targets) ? r.targets : []).map((b) => {
    if (b && b.adapter_id) {
      return {
        adapter_id: String(b.adapter_id),
        kind: String(b.kind),
        target_id: String(b.target_id || '').trim(),
        display_name: String(b.display_name || '').trim(),
        template_id: String(b.template_id || '').trim(),
      }
    }
    return {
      target_id: String((b && b.target_id) || '').trim(),
      template_id: String((b && b.template_id) || '').trim(),
    }
  })
  delete r.updated_at
  return r
}

// 本地校验（和后端规则一致）：返回 [{ path, code, message }]，空 = 通过
export function validateRuleDraft(draft, ctx) {
  const errors = []
  const add = (path, code, message) => errors.push({ path, code, message })
  const rules = (ctx && ctx.rules) || []
  const targets = (ctx && ctx.targets) || []
  const templates = (ctx && ctx.templates) || []
  const platforms = (ctx && ctx.platforms) || []
  const maxMedia = Math.max(1, Number((ctx && ctx.maxMedia) || 9))
  if (!draft) return [{ path: '', code: 'invalid', message: '规则格式不正确' }]

  const name = String(draft.name || '').trim()
  if (!name) add('name', 'missing_name', '请填写规则名称')
  else if (name.length > 60) add('name', 'name_too_long', '规则名称最多 60 个字')

  if (draft.fallback) {
    const other = rules.find((r) => r && r.fallback && r.id !== draft.id)
    if (other) {
      add(
        'fallback',
        'fallback_duplicate',
        `已经有兜底规则「${other.name || '未命名规则'}」了：一条兜底规则就够用了；要换兜底，先把原来那条的「兜底」取消再保存`,
      )
    }
  }

  const match = draft.match || {}
  const sources = Array.isArray(match.sources) ? match.sources : []
  sources.forEach((s, i) => {
    if (!s || !['private', 'group'].includes(s.kind) || typeof s.id !== 'string') {
      add(`match.sources[${i}]`, 'invalid_source', `第 ${i + 1} 个来源格式不正确（只能是好友或群聊）`)
    }
  })
  const types = Array.isArray(match.types) ? match.types : []
  types.forEach((t, i) => {
    if (!TYPE_LABEL[t]) add(`match.types[${i}]`, 'invalid_type', `消息类型不正确：${t}`)
  })
  for (const [key, label] of [
    ['keywords_include', '包含关键词'],
    ['keywords_exclude', '排除关键词'],
  ]) {
    const kws = match[key]
    if (kws === undefined || kws === null) continue
    if (!Array.isArray(kws)) {
      add(`match.${key}`, 'invalid_keywords', `${label}格式不正确`)
      continue
    }
    if (kws.length > KEYWORD_MAX_COUNT) add(`match.${key}`, 'too_many_keywords', `${label}最多 ${KEYWORD_MAX_COUNT} 个`)
    kws.forEach((k, i) => {
      const text = String(k ?? '').trim()
      if (!text) add(`match.${key}[${i}]`, 'invalid_keywords', `${label}不能有空白项`)
      else if (text.length > KEYWORD_MAX_LENGTH) {
        add(`match.${key}[${i}]`, 'keyword_too_long', `${label}「${text.slice(0, 10)}…」太长（最多 ${KEYWORD_MAX_LENGTH} 个字）`)
      }
    })
  }

  const bindings = Array.isArray(draft.targets) ? draft.targets : []
  if (!bindings.length) add('targets', 'no_targets', '请至少添加一个转发目标')
  const seen = new Set()
  const seenInline = new Set()
  bindings.forEach((b, i) => {
    const base = `targets[${i}]`
    if (b && b.adapter_id) {
      // 手动填写的目标：平台 + 类型 + 群号 / QQ 号
      const adapter = String(b.adapter_id || '')
      const kind = String(b.kind || '')
      const value = String(b.target_id || '').trim()
      const plat = platforms.find((p) => p.id === adapter)
      if (!adapter || !plat) {
        add(base, 'adapter_missing', `第 ${i + 1} 个目标的平台「${adapter || '未填写'}」在 AstrBot 里不可用，请换一个平台`)
      }
      if (!['group', 'private'].includes(kind)) {
        add(base, 'invalid_target_kind', `第 ${i + 1} 个目标的类型不正确（只能是群聊或私聊）`)
      }
      if (!value) add(base, 'target_missing', `第 ${i + 1} 个目标缺少群号或 QQ 号`)
      else if (!/^\d+$/.test(value)) add(base, 'target_invalid', `第 ${i + 1} 个目标的群号 / QQ 号只能是数字`)
      const key = `${adapter}|${kind}|${value}`
      if (value && seenInline.has(key)) {
        add(base, 'target_duplicate', `第 ${i + 1} 个目标和前面的重复了，同一个目标只需要加一次`)
      }
      seenInline.add(key)
      const existing = targets.find((x) => x.adapter === adapter && x.kind === kind && String(x.value) === value)
      const eff = effectiveTemplateId(b, existing)
      const tplId = String(b.template_id || '')
      const tpl = findTemplate(ctx, eff)
      if (tplId && !tpl) {
        add(`${base}.template_id`, 'template_missing', `第 ${i + 1} 个目标指定的模板不存在（可能已经删除），请重新选择`)
        return
      }
      if (tpl && value && /^\d+$/.test(value)) {
        const official = isOfficialAdapter(ctx, adapter)
        const count = mediaCountOfTemplate(tpl)
        const limit = official ? 1 : maxMedia
        if (count > limit) {
          const tip = official
            ? 'QQ 官方机器人每条消息最多带 1 个图片/视频（固定限制）'
            : `每条消息最多带 ${maxMedia} 个图片/视频（在「设置」里可以改）`
          add(
            `${base}.template_id`,
            'media_limit',
            `模板「${tpl.name}」有 ${count} 个图片/视频，超过上限：${tip}。请换一个模板，或换到其它平台的目标`,
          )
        }
      }
      return
    }

    const tid = String((b && b.target_id) || '')
    if (!tid) {
      add(base, 'target_missing', `第 ${i + 1} 个目标缺少目标编号`)
      return
    }
    if (seen.has(tid)) {
      add(base, 'target_duplicate', `第 ${i + 1} 个目标和前面的重复了，同一个目标只需要加一次`)
      return
    }
    seen.add(tid)
    const res = targets.find((x) => x.id === tid)
    if (!res) {
      add(base, 'target_missing', `第 ${i + 1} 个目标找不到（可能已经删除），请重新选择`)
      return
    }
    const label = res.display_name || res.label || res.value || res.id
    const draftTarget = !!res.draft || !String(res.value || '').trim()
    if (draftTarget) add(base, 'target_draft', `目标「${label}」还没填完（草稿目标不能用在规则里）`)
    else if (!res.enabled) add(base, 'target_disabled', `目标「${label}」已停用，请先启用或换一个目标`)
    const adapter = String(res.adapter || '')
    const plat = platforms.find((p) => p.id === adapter)
    if (adapter && !plat) {
      add(base, 'adapter_missing', `目标「${label}」的平台「${adapter}」在 AstrBot 里不可用，请换一个目标`)
    }
    const tplId = String((b && b.template_id) || '')
    const path = tplId ? `${base}.template_id` : base
    const effective = effectiveTemplateId(b, res)
    const tpl = findTemplate(ctx, effective)
    if (tplId && !tpl) {
      add(path, 'template_missing', `第 ${i + 1} 个目标指定的模板不存在（可能已经删除），请重新选择`)
      return
    }
    if (tpl && !draftTarget) {
      const official = isOfficialAdapter(ctx, adapter)
      const count = mediaCountOfTemplate(tpl)
      const limit = official ? 1 : maxMedia
      if (count > limit) {
        const tip = official
          ? 'QQ 官方机器人每条消息最多带 1 个图片/视频（固定限制）'
          : `每条消息最多带 ${maxMedia} 个图片/视频（在「设置」里可以改）`
        add(
          path,
          'media_limit',
          `模板「${tpl.name}」有 ${count} 个图片/视频，超过上限：${tip}。请换一个模板，或换到其它平台的目标`,
        )
      }
    }
  })
  return errors
}

// 每个目标绑定的一句话：「福利群 · NapCat（QQ）· 群聊 987654321」用「模板名」
export function targetPartsOf(draft, ctx) {
  const targets = (ctx && ctx.targets) || []
  const platforms = (ctx && ctx.platforms) || []
  return ((draft && draft.targets) || []).map((b) => {
    let res = null
    let name = ''
    if (b && b.adapter_id) {
      res = targets.find((x) => x.adapter === b.adapter_id && x.kind === b.kind && String(x.value) === String(b.target_id)) || null
      name = res ? targetFullText(platforms, targets, umoOfTarget(res)) : inlineTargetFullText(platforms, b)
    } else {
      res = targets.find((x) => x.id === (b && b.target_id)) || null
      if (!res) return '「目标已删除」'
      const draftTarget = !!res.draft || !String(res.value || '').trim()
      const full = draftTarget ? '' : targetFullText(platforms, targets, umoOfTarget(res))
      name = full || res.label || res.display_name || res.id
    }
    const tplId = effectiveTemplateId(b, res)
    const tpl = findTemplate(ctx, tplId)
    const tplName = tpl ? tpl.name : b.template_id ? '模板不存在' : '默认模板'
    return `「${name}」用「${tplName}」`
  })
}

// 实时摘要：当「阿明、渡鸦」发来「视频卡片」→ 转发到「福利群（NapCat（QQ）· 群聊 987654321）」用「视频卡片（封面+链接）」
export function summaryOf(draft, ctx) {
  if (!draft) return ''
  const match = draft.match || {}
  const types = Array.isArray(match.types) ? match.types : []
  const typeText = types.length ? types.map((t) => TYPE_LABEL[t] || t).join('、') : '任何类型'
  const inc = (Array.isArray(match.keywords_include) ? match.keywords_include : []).map((x) => String(x).trim()).filter(Boolean)
  const exc = (Array.isArray(match.keywords_exclude) ? match.keywords_exclude : []).map((x) => String(x).trim()).filter(Boolean)
  let cond = ''
  if (draft.fallback) {
    cond = `其它规则都没命中时（${sourceSentence(draft, ctx)}`
    if (types.length) cond += `，${typeText}`
    cond += '）'
  } else {
    cond = `当「${sourceSentence(draft, ctx)}」发来「${typeText}」`
  }
  if (inc.length) cond += `，且文字包含「${inc.join('、')}」`
  if (exc.length) cond += `，且文字不含「${exc.join('、')}」`
  const parts = targetPartsOf(draft, ctx)
  return `${cond} → 转发到 ${parts.length ? parts.join('、') : '（还没有转发目标）'}`
}

// 资源被多少条规则用到（引用计数）
export function usedByTarget(rules, targetId) {
  return (rules || []).filter((r) => (r.targets || []).some((t) => t && t.target_id === targetId && !t.adapter_id)).length
}

export function usedBySource(rules, kind, id) {
  return (rules || []).filter((r) =>
    ((r.match && r.match.sources) || []).some((s) => s && s.kind === kind && String(s.id) === String(id)),
  ).length
}

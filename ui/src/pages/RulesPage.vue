<script setup>
// 转发规则页（7R-2 只读列表 + 可排序、可发测试消息；完整的规则编辑抽屉在 7R-4 实现）。
// 未登录时优先提示「先扫码登录」；规则目标统一显示「名字 + 平台 · 群聊 / 私聊 编号」。
// 兜底规则固定最后，不能用上下箭头移动；普通规则之间可以调整顺序，但不能越过兜底。
// 测试发送前要再确认一次（真实模式会真的发一条消息）。
import { computed, ref } from 'vue'
import { TYPE_LABEL, targetText } from '../shared.js'
import {
  goPage,
  isNotLoggedIn,
  loadRules,
  notify,
  openLogin,
  saveRules,
  store,
  targetFullTextById,
  targetFullTextOf,
  templateName,
  testTargetSend,
} from '../store.js'
import Icon from '../components/Icon.vue'

const rules = computed(() => store.rules || [])
const notLoggedIn = computed(() => isNotLoggedIn())
const busy = ref('')
const reordering = ref(false)
const confirmKey = ref('')

function isFallback(rule) {
  return !!(rule && rule.fallback)
}

// 兜底固定最后；普通规则之间可以上下移动，但不能越过兜底规则
function canMoveUp(i) {
  if (reordering.value || i <= 0) return false
  return !isFallback(rules.value[i])
}

function canMoveDown(i) {
  if (reordering.value || i >= rules.value.length - 1) return false
  if (isFallback(rules.value[i])) return false
  return !isFallback(rules.value[i + 1])
}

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
  const tpl = templateName(t && t.template_id) || '默认模板'
  // 新写法：引用目标资源（只有 target_id，没有平台）
  if (t && t.target_id && !t.adapter_id) {
    const res = (store.targets || []).find((x) => x.id === t.target_id)
    const full = targetFullTextById(t.target_id)
    const draft = !!res && (res.draft || !String(res.value || '').trim())
    return {
      key: `res:${t.target_id}`,
      name: full || '目标不存在',
      tpl,
      missing: !res,
      testable: !!res && !draft,
      payload: { target_id: t.target_id },
    }
  }
  // 旧写法：直接写了平台 / 类型 / 群号
  const umo = t && t.adapter_id ? `${t.adapter_id}:${t.kind === 'group' ? 'GroupMessage' : 'FriendMessage'}:${t.target_id}` : ''
  const name = umo
    ? targetFullTextOf(umo) || targetText(store.platforms, { adapter_id: t.adapter_id, kind: t.kind, target_id: t.target_id })
    : '未知目标'
  return {
    key: `old:${umo}`,
    name,
    tpl,
    missing: !umo,
    testable: !!umo,
    payload: umo ? { target: umo } : null,
  }
}

function targetsOf(rule) {
  return (rule.targets || []).map(targetLine)
}

async function move(index, delta) {
  if (reordering.value) return
  const cur = rules.value[index]
  if (isFallback(cur)) {
    notify('兜底规则固定最后，不能调整顺序', 'info')
    return
  }
  const to = index + delta
  if (to < 0 || to >= rules.value.length) return
  if (isFallback(rules.value[to])) {
    notify('兜底规则固定最后，普通规则不能移到它后面', 'info')
    return
  }
  const next = rules.value.slice()
  const tmp = next[index]
  next[index] = next[to]
  next[to] = tmp
  reordering.value = true
  const res = await saveRules(next, 'enable')
  reordering.value = false
  if (res.ok) {
    notify(res.detail || '规则顺序已保存，立即生效')
    await loadRules()
  } else {
    const first = res.issues && res.issues.length ? res.issues[0] : res.detail || '顺序没有保存'
    notify(first, 'bad')
  }
}

function askTest(line) {
  if (!line.testable || !line.payload || busy.value) return
  confirmKey.value = line.key
}

function cancelTest() {
  if (busy.value) return
  confirmKey.value = ''
}

async function confirmTest(line) {
  if (!line.testable || !line.payload || busy.value) return
  busy.value = line.key
  const res = await testTargetSend(line.payload)
  busy.value = ''
  confirmKey.value = ''
  notify(res.detail || (res.ok ? '测试消息已发出' : '测试消息没有发出去'), res.ok ? 'ok' : 'bad')
}
</script>

<template>
  <div class="page">
    <header class="page-head">
      <h1>转发规则</h1>
      <p class="page-sub">按从上到下的顺序匹配；一条消息可以命中多条普通规则，命中的规则都会转发。兜底规则只在普通规则都没命中时才生效。</p>
    </header>

    <!-- 未登录时优先提示「先扫码登录」 -->
    <div v-if="notLoggedIn" class="callout info callout-action">
      <Icon name="user" :size="16" />
      <span>还没有登录抖音。登录后才能配置和修改转发规则；已有规则在登录后照常生效。</span>
      <button class="btn small primary" @click="openLogin">先扫码登录</button>
    </div>
    <div v-else class="callout info">
      <Icon name="alert" :size="16" />
      <span>规则编辑界面正在升级（下一版开放完整的新建 / 编辑抽屉）。现在可以调整规则顺序、给目标发测试消息；完整编辑请先到「AstrBot 控制台 → 插件 → 抖音消息搬运 → 配置」里的旧版配置页。已有规则照常生效。</span>
    </div>

    <section class="card">
      <div class="card-head">
        <div>
          <h2>已有规则 <span class="badge b-muted">{{ rules.length }}</span></h2>
          <p class="card-sub">普通规则可用上下箭头调整，兜底固定最后；顺序调整后立即生效。</p>
        </div>
      </div>
      <p v-if="!rules.length" class="empty">
        还没有规则。添加一条规则后，命中的消息才会搬到 QQ；可以回到首页看三步引导，或者先扫码登录。
        <button v-if="notLoggedIn" class="btn small primary" @click="openLogin">先扫码登录</button>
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
              <span
                v-for="(t, j) in targetsOf(r)"
                :key="j"
                class="rule-target"
                :class="{ bad: t.missing }"
              >{{ t.name }}（{{ t.tpl }}）</span>
            </p>
            <div v-if="targetsOf(r).length" class="rule-actions">
              <template v-for="(t, j) in targetsOf(r)" :key="'t' + j">
                <template v-if="confirmKey === t.key">
                  <span class="rule-confirm-text">
                    将向「{{ t.name.split(' · ')[0] }}」发一条测试消息{{ store.preview ? '（本地预览：不会真的发出）' : '' }}
                  </span>
                  <button class="btn small primary" :disabled="busy === t.key" @click="confirmTest(t)">
                    {{ busy === t.key ? '正在发送…' : '确认发送' }}
                  </button>
                  <button class="btn small" :disabled="busy === t.key" @click="cancelTest">取消</button>
                </template>
                <button
                  v-else
                  class="btn small"
                  :disabled="!t.testable || busy === t.key"
                  :title="t.missing ? '目标不存在，不能测试' : !t.testable ? '目标还没填完，不能测试' : '给这个目标发一条测试消息'"
                  @click="askTest(t)"
                >
                  <Icon name="bolt" :size="13" />
                  <span>{{ busy === t.key ? '正在发送…' : `给「${t.name.split(' · ')[0]}」发测试消息` }}</span>
                </button>
              </template>
            </div>
          </div>
          <div class="rule-order">
            <template v-if="isFallback(r)">
              <span class="rule-lock" title="兜底规则只在其它规则都没命中时才使用，固定最后">固定最后</span>
            </template>
            <template v-else>
              <button
                class="icon-btn"
                :title="canMoveUp(i) ? '上移' : '已经是最前面了'"
                aria-label="上移这条规则"
                :disabled="!canMoveUp(i)"
                @click="move(i, -1)"
              ><Icon name="arrow" :size="15" class="up" /></button>
              <button
                class="icon-btn"
                :title="canMoveDown(i) ? '下移' : '不能移到兜底规则后面'"
                aria-label="下移这条规则"
                :disabled="!canMoveDown(i)"
                @click="move(i, 1)"
              ><Icon name="arrow" :size="15" class="down" /></button>
            </template>
          </div>
        </li>
      </ol>
    </section>
  </div>
</template>

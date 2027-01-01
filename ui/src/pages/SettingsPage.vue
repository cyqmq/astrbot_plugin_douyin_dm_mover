<script setup>
// 设置页：分组卡片 + 组标题右侧摘要 + 底部 sticky 保存栏；高级与诊断默认折叠；
// 联动提示（重试间隔解析、去重时长、官方机器人媒体锁 1 等）。
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { apiPost } from '../api.js'
import { LEVEL_TEXT, describeBackoff, fmtClock, fmtGap, parseBackoff, shortDuration } from '../shared.js'
import {
  goPage,
  hasOfficialPlatform,
  notify,
  recoverNow,
  refreshCore,
  store,
  targetLabelByUmo,
  ui,
} from '../store.js'
import Icon from '../components/Icon.vue'

const ALERT_CUSTOM = '__custom__'

const NUM_FIELDS = {
  rate_limit_per_target_per_min: { min: 0, max: 600, label: '每个 QQ 群 / 私聊每分钟最多发几条' },
  rate_limit_global_per_min: { min: 0, max: 6000, label: '所有目标合计每分钟最多发几条' },
  retry_max_attempts: { min: 1, max: 10, label: '发送失败最多试几次' },
  dedupe_window_seconds: { min: 0, max: null, label: '多久之内重复收到的消息只发一次（秒）' },
  recovery_conversations: { min: 1, max: 500, label: '补拉时检查多少个会话' },
  recovery_messages: { min: 1, max: 500, label: '每个会话最多补拉多少条' },
  max_message_length: { min: 1, max: 10000, label: '单条消息最长字数' },
  max_media_per_batch: { min: 1, max: 30, label: '每条 QQ 消息最多带几个图片 / 视频' },
}

const form = reactive({
  rate_limit_per_target_per_min: '',
  rate_limit_global_per_min: '',
  retry_max_attempts: '',
  retry_backoff_text: '',
  dedupe_window_seconds: '',
  max_message_length: '',
  max_media_per_batch: '',
  recovery_enabled: true,
  recovery_conversations: '',
  recovery_messages: '',
  log_level: 'INFO',
  alertChoice: '',
  alertCustom: '',
})

const baseline = ref(null)
const serverIssues = ref([])
const saving = ref(false)
const savedAt = ref(0)
const diag = reactive({ recoverBusy: false, recoverText: '', recoverOk: true, migrateBusy: false, migrateText: '', report: null })

// ---------------------------------------------------------------------------
// 表单 ⇄ 设置
// ---------------------------------------------------------------------------
function alertTargetText(value) {
  const v = String(value || '')
  if (!v) return '不通知'
  return `发到 ${targetLabelByUmo(v)}`
}

function syncAlert(value) {
  const v = String(value || '')
  const known = alertOptions.value.some((o) => o.value === v && o.value !== ALERT_CUSTOM)
  if (v && !known) {
    form.alertChoice = ALERT_CUSTOM
    form.alertCustom = v
  } else {
    form.alertChoice = v
    form.alertCustom = ''
  }
}

const alertOptions = computed(() => {
  const out = [{ value: '', label: '不通知' }]
  const seen = new Set([''])
  for (const t of store.targets || []) {
    if (t.draft) continue
    const value = `${t.adapter}:${t.kind === 'group' ? 'GroupMessage' : 'FriendMessage'}:${t.value}`
    if (seen.has(value)) continue
    seen.add(value)
    out.push({ value, label: `发到 ${t.label || t.display_name || t.value}` })
  }
  const cur = baseline.value ? String(baseline.value.alert_target || '') : ''
  if (cur && !seen.has(cur)) out.push({ value: cur, label: alertTargetText(cur) })
  out.push({ value: ALERT_CUSTOM, label: '其他会话（手动填写）' })
  return out
})

function toForm(s) {
  const src = s || {}
  form.rate_limit_per_target_per_min = String(src.rate_limit_per_target_per_min ?? '')
  form.rate_limit_global_per_min = String(src.rate_limit_global_per_min ?? '')
  form.retry_max_attempts = String(src.retry_max_attempts ?? '')
  form.retry_backoff_text = Array.isArray(src.retry_backoff_seconds) ? src.retry_backoff_seconds.join(', ') : ''
  form.dedupe_window_seconds = String(src.dedupe_window_seconds ?? '')
  form.max_message_length = String(src.max_message_length ?? '')
  form.max_media_per_batch = String(src.max_media_per_batch ?? '')
  form.recovery_enabled = !!src.recovery_enabled
  form.recovery_conversations = String(src.recovery_conversations ?? '')
  form.recovery_messages = String(src.recovery_messages ?? '')
  form.log_level = String(src.log_level || 'INFO')
  syncAlert(src.alert_target)
}

function syncFromStore() {
  toForm(store.settings)
  baseline.value = JSON.parse(JSON.stringify(store.settings || {}))
}

function buildPatch() {
  const issues = {}
  const patch = {}
  for (const [key, spec] of Object.entries(NUM_FIELDS)) {
    const raw = String(form[key] ?? '').trim()
    const n = Number(raw)
    if (raw === '' || !Number.isFinite(n) || !Number.isInteger(n)) {
      issues[key] = `${spec.label}：请填一个整数`
      continue
    }
    if (n < spec.min || (spec.max !== null && n > spec.max)) {
      issues[key] =
        spec.max !== null
          ? `${spec.label}：请填 ${spec.min} 到 ${spec.max} 之间的整数`
          : `${spec.label}：请填不小于 ${spec.min} 的整数`
      continue
    }
    patch[key] = n
  }
  const bo = parseBackoff(form.retry_backoff_text)
  if (bo.ok) patch.retry_backoff_seconds = bo.list
  else issues.retry_backoff_text = `重试前等待时间：${bo.error}`
  patch.recovery_enabled = !!form.recovery_enabled
  patch.log_level = String(form.log_level || 'INFO')
  if (form.alertChoice === ALERT_CUSTOM) {
    const custom = String(form.alertCustom || '').trim()
    if (!custom) issues.alert = '告警通知会话：请填写会话，或选择「不通知」'
    else patch.alert_target = custom
  } else {
    patch.alert_target = String(form.alertChoice || '')
  }
  return { patch, issues }
}

const parsed = computed(() => buildPatch())
const clientIssues = computed(() => parsed.value.issues)
const hasIssues = computed(() => Object.keys(clientIssues.value).length > 0)

const dirty = computed(() => {
  if (!baseline.value) return false
  const p = parsed.value.patch
  const keys = Object.keys(baseline.value)
  if (Object.keys(p).length !== keys.length) return true
  return keys.some((k) => JSON.stringify(p[k]) !== JSON.stringify(baseline.value[k]))
})

const canSave = computed(() => dirty.value && !hasIssues.value && !saving.value)

// ---------------------------------------------------------------------------
// 组标题右侧摘要
// ---------------------------------------------------------------------------
const sRate = computed(() => {
  const p = parsed.value.patch
  if (clientIssues.value.rate_limit_per_target_per_min || clientIssues.value.rate_limit_global_per_min) return '请先修正标红的项'
  return `每目标 ${p.rate_limit_per_target_per_min ? `${p.rate_limit_per_target_per_min} 条/分` : '不限'} · 全局 ${p.rate_limit_global_per_min ? `${p.rate_limit_global_per_min} 条/分` : '不限'}`
})

const sRetry = computed(() => {
  const p = parsed.value.patch
  if (clientIssues.value.retry_max_attempts || clientIssues.value.retry_backoff_text) return '请先修正标红的项'
  const waits = (p.retry_backoff_seconds || []).slice(0, Math.max(0, p.retry_max_attempts - 1)).map((w) => shortDuration(w))
  if (!waits.length) return `最多试 ${p.retry_max_attempts} 次 · 失败后不自动重试`
  return `最多试 ${p.retry_max_attempts} 次 · 间隔 ${waits.join(' / ')}`
})

const backoffHint = computed(() => {
  const p = parsed.value.patch
  if (clientIssues.value.retry_max_attempts) return { bad: true, text: clientIssues.value.retry_max_attempts }
  if (clientIssues.value.retry_backoff_text) return { bad: true, text: clientIssues.value.retry_backoff_text }
  return { bad: false, text: describeBackoff(p.retry_max_attempts, p.retry_backoff_seconds || []) }
})

function secondsText(s) {
  const exact = shortDuration(s)
  if (s >= 60 && exact.endsWith('秒')) return `${s} 秒（约 ${fmtGap(s)}）`
  return `${s} 秒（${exact}）`
}

const dedupeHint = computed(() => {
  if (clientIssues.value.dedupe_window_seconds) return clientIssues.value.dedupe_window_seconds
  const s = parsed.value.patch.dedupe_window_seconds
  if (s === 0) return '0 = 关闭去重：同一条消息重复推来也会再转发一次'
  return `当前 ${secondsText(s)}；窗口内重复推来的同一条消息只转发一次`
})

const official = computed(() => hasOfficialPlatform())
const mediaWarn = computed(() => official.value && Number(parsed.value.patch.max_media_per_batch) > 1)

const sContent = computed(() => {
  const p = parsed.value.patch
  if (
    clientIssues.value.dedupe_window_seconds ||
    clientIssues.value.max_message_length ||
    clientIssues.value.max_media_per_batch
  ) return '请先修正标红的项'
  const dedupe = p.dedupe_window_seconds === 0 ? '去重关闭' : `去重 ${shortDuration(p.dedupe_window_seconds)}`
  return `${dedupe} · 最长 ${p.max_message_length} 字 · 每批 ${p.max_media_per_batch} 个媒体`
})

const sRecovery = computed(() => {
  const p = parsed.value.patch
  if (clientIssues.value.recovery_conversations || clientIssues.value.recovery_messages) return '请先修正标红的项'
  if (!form.recovery_enabled) return '已关闭（断线后不补拉）'
  return `已开启 · 检查 ${p.recovery_conversations} 个会话 · 每个 ${p.recovery_messages} 条`
})

const sAlert = computed(() => {
  if (form.alertChoice === ALERT_CUSTOM) {
    const v = String(form.alertCustom || '').trim()
    return v ? `发到 ${targetLabelByUmo(v)}` : '请填写会话'
  }
  return alertTargetText(form.alertChoice)
})

const sDiag = computed(() => `日志：${LEVEL_TEXT[form.log_level] || form.log_level}`)

const alertFormatWarn = computed(() => {
  if (form.alertChoice !== ALERT_CUSTOM) return ''
  const v = String(form.alertCustom || '').trim()
  if (!v) return ''
  if (!/^[^:\s]+:[^:\s]+:[^:\s]+$/.test(v)) {
    return '格式看起来不对：应写成「平台:群:群号」或「平台:私聊:QQ号」，例如 aiocqhttp:GroupMessage:123456'
  }
  return ''
})

// ---------------------------------------------------------------------------
// 保存 / 放弃
// ---------------------------------------------------------------------------
const barTone = computed(() => {
  if (serverIssues.value.length || hasIssues.value) return 'bad'
  if (dirty.value) return 'warn'
  return 'ok'
})
const barTitle = computed(() => {
  if (serverIssues.value.length) return serverIssues.value[0]
  if (hasIssues.value) return '有未保存的更改，请先修正标红的项'
  if (dirty.value) return '有未保存的更改'
  if (savedAt.value) return `已保存，${fmtClock(savedAt.value / 1000)} 已生效`
  return '已保存'
})
const barHint = computed(() => {
  if (dirty.value && !hasIssues.value) return '保存后立即生效，不用重载插件。'
  if (hasIssues.value) return '改好后就能保存。'
  if (savedAt.value) return '与当前生效的设置一致。'
  return '与当前生效的设置一致。'
})

async function save() {
  if (!canSave.value) return
  saving.value = true
  serverIssues.value = []
  const res = await apiPost('settings', { settings: parsed.value.patch })
  saving.value = false
  if (res.ok) {
    notify(res.detail || '设置已保存并立即生效')
    await store.loadSettings()
    savedAt.value = Date.now()
  } else {
    serverIssues.value = res.issues && res.issues.length ? res.issues : [res.detail || '设置没有保存成功']
    notify(serverIssues.value[0], 'bad')
  }
}

function discard() {
  toForm(store.settings)
  serverIssues.value = []
}

function setDedupe(sec) {
  form.dedupe_window_seconds = String(sec)
}

// ---------------------------------------------------------------------------
// 诊断动作
// ---------------------------------------------------------------------------
async function runRecover() {
  if (diag.recoverBusy) return
  diag.recoverBusy = true
  const res = await recoverNow()
  diag.recoverBusy = false
  diag.recoverOk = !!res.ok
  diag.recoverText = res.detail || (res.ok ? '补拉完成（只记录，不转发）' : '补拉没有完成，请稍后再试')
  notify(diag.recoverText, res.ok ? 'ok' : 'bad')
  store.tick += 1
}

async function runMigrate() {
  if (diag.migrateBusy) return
  diag.migrateBusy = true
  const res = await apiPost('migrate/legacy', {})
  diag.migrateBusy = false
  diag.migrateText = res.detail || ''
  diag.report = res.report || null
  notify(diag.migrateText || (res.ok ? '已完成' : '转换没有完成'), res.ok ? 'ok' : 'bad')
  if (res.ok) {
    await refreshCore()
    savedAt.value = Date.now()
  }
}

const reportWarnings = computed(() => {
  const r = diag.report
  return r && Array.isArray(r.warnings) ? r.warnings : []
})

watch(
  () => store.settings,
  () => syncFromStore(),
)
watch(
  () => JSON.stringify(parsed.value.patch) + JSON.stringify(parsed.value.issues),
  () => {
    if (serverIssues.value.length) serverIssues.value = []
  },
)

onMounted(syncFromStore)
</script>

<template>
  <div class="page">
    <header class="page-head">
      <h1>设置</h1>
      <p class="page-sub">改完点最下面的「保存并生效」，不用重载插件。</p>
    </header>

    <!-- 发送频率 -->
    <section class="card set-group">
      <div class="set-head">
        <h2>发送频率</h2>
        <span class="set-sum">{{ sRate }}</span>
      </div>
      <p class="set-desc">避免短时间内往同一个 QQ 群刷屏；被限速的消息会排队稍后发，不会丢。</p>
      <div class="field-row">
        <label for="set-rate-target">每个 QQ 群 / 私聊每分钟最多发几条</label>
        <div class="field-ctl">
          <div class="input-unit">
            <input id="set-rate-target" v-model="form.rate_limit_per_target_per_min" class="input" type="number" min="0" max="600" inputmode="numeric" />
            <span>条 / 分钟</span>
          </div>
          <p class="hint">填 0 表示不限制</p>
          <p v-if="clientIssues.rate_limit_per_target_per_min" class="field-err">{{ clientIssues.rate_limit_per_target_per_min }}</p>
        </div>
      </div>
      <div class="field-row">
        <label for="set-rate-global">所有目标合计每分钟最多发几条</label>
        <div class="field-ctl">
          <div class="input-unit">
            <input id="set-rate-global" v-model="form.rate_limit_global_per_min" class="input" type="number" min="0" max="6000" inputmode="numeric" />
            <span>条 / 分钟</span>
          </div>
          <p class="hint">填 0 表示不限制</p>
          <p v-if="clientIssues.rate_limit_global_per_min" class="field-err">{{ clientIssues.rate_limit_global_per_min }}</p>
        </div>
      </div>
    </section>

    <!-- 失败重试 -->
    <section class="card set-group">
      <div class="set-head">
        <h2>失败重试</h2>
        <span class="set-sum">{{ sRetry }}</span>
      </div>
      <p class="set-desc">发送失败时自动再试几次；都用完还没发出去，会出现在首页的「待处理事项」里，可以手动重试或忽略。</p>
      <div class="field-row">
        <label for="set-retry-max">发送失败最多试几次</label>
        <div class="field-ctl">
          <div class="input-unit">
            <input id="set-retry-max" v-model="form.retry_max_attempts" class="input" type="number" min="1" max="10" inputmode="numeric" />
            <span>次（含第一次）</span>
          </div>
          <p class="hint">填 1 表示失败后不自动重试，直接记为发送失败</p>
          <p v-if="clientIssues.retry_max_attempts" class="field-err">{{ clientIssues.retry_max_attempts }}</p>
        </div>
      </div>
      <div class="field-row">
        <label for="set-backoff">每次重试前等多久（秒）</label>
        <div class="field-ctl">
          <input id="set-backoff" v-model.trim="form.retry_backoff_text" class="input" placeholder="例如 5, 30, 120" />
          <p class="hint">用逗号隔开；最多用到「次数 − 1」个数字</p>
          <p v-if="clientIssues.retry_backoff_text" class="field-err">{{ clientIssues.retry_backoff_text }}</p>
        </div>
      </div>
      <div class="callout" :class="backoffHint.bad ? 'bad' : 'info'">
        <Icon :name="backoffHint.bad ? 'alert' : 'bolt'" :size="16" />
        <span>{{ backoffHint.text }}</span>
      </div>
    </section>

    <!-- 消息内容 -->
    <section class="card set-group">
      <div class="set-head">
        <h2>消息内容</h2>
        <span class="set-sum">{{ sContent }}</span>
      </div>
      <p class="set-desc">去重、字数上限和每条消息带的媒体数量。</p>
      <div class="field-row">
        <label for="set-dedupe">多久之内重复收到的消息只发一次（秒）</label>
        <div class="field-ctl">
          <div class="input-unit">
            <input id="set-dedupe" v-model="form.dedupe_window_seconds" class="input" type="number" min="0" inputmode="numeric" />
            <span>秒</span>
          </div>
          <div class="quick-row">
            <button type="button" class="chip" :class="{ on: form.dedupe_window_seconds === '3600' }" @click="setDedupe(3600)">1 小时</button>
            <button type="button" class="chip" :class="{ on: form.dedupe_window_seconds === '86400' }" @click="setDedupe(86400)">1 天</button>
            <button type="button" class="chip" :class="{ on: form.dedupe_window_seconds === '604800' }" @click="setDedupe(604800)">7 天</button>
            <button type="button" class="chip" :class="{ on: form.dedupe_window_seconds === '0' }" @click="setDedupe(0)">关闭</button>
          </div>
          <p class="hint" :class="{ 'field-err': !!clientIssues.dedupe_window_seconds }">{{ dedupeHint }}</p>
        </div>
      </div>
      <div class="field-row">
        <label for="set-maxlen">单条消息最长字数</label>
        <div class="field-ctl">
          <div class="input-unit">
            <input id="set-maxlen" v-model="form.max_message_length" class="input" type="number" min="1" max="10000" inputmode="numeric" />
            <span>字</span>
          </div>
          <p class="hint">太长的消息会按这个字数截断，默认 1000</p>
          <p v-if="clientIssues.max_message_length" class="field-err">{{ clientIssues.max_message_length }}</p>
        </div>
      </div>
      <div class="field-row">
        <label for="set-media">
          每条 QQ 消息最多带几个图片 / 视频
          <span v-if="mediaWarn" class="badge b-warn">官方机器人仍锁 1</span>
        </label>
        <div class="field-ctl">
          <div class="input-unit">
            <input id="set-media" v-model="form.max_media_per_batch" class="input" type="number" min="1" max="30" inputmode="numeric" />
            <span>个</span>
          </div>
          <p class="hint">图集、多图消息会按这个数量分批送；默认 9</p>
          <p v-if="clientIssues.max_media_per_batch" class="field-err">{{ clientIssues.max_media_per_batch }}</p>
        </div>
      </div>
      <div v-if="official" class="callout" :class="mediaWarn ? 'warn' : 'info'">
        <Icon name="alert" :size="16" />
        <span>当前有 QQ 官方机器人平台：它每条消息固定最多 1 个媒体，不受这项影响{{ mediaWarn ? '（这里填的数字只对 NapCat 等其它平台生效）' : '' }}。</span>
      </div>
    </section>

    <!-- 断线补拉 -->
    <section class="card set-group">
      <div class="set-head">
        <h2>断线补拉</h2>
        <span class="set-sum">{{ sRecovery }}</span>
      </div>
      <p class="set-desc">断线重连后补拉漏掉的消息；补拉回来的消息只记录在「记录 → 断线缺口」里，不会转发，避免重复刷屏。</p>
      <div class="field-row">
        <label for="set-recovery-on">断线重连后自动补拉漏掉的消息</label>
        <div class="field-ctl">
          <label class="switch">
            <input id="set-recovery-on" v-model="form.recovery_enabled" type="checkbox" />
            <span class="track"></span>
            <span class="switch-text">{{ form.recovery_enabled ? '开启' : '关闭' }}</span>
          </label>
          <p class="hint">只记录、不转发</p>
        </div>
      </div>
      <div class="field-row" :class="{ dim: !form.recovery_enabled }">
        <label for="set-rec-conv">补拉时检查多少个会话</label>
        <div class="field-ctl">
          <div class="input-unit">
            <input id="set-rec-conv" v-model="form.recovery_conversations" class="input" type="number" min="1" max="500" inputmode="numeric" />
            <span>个</span>
          </div>
          <p class="hint">默认 50；越多越慢</p>
          <p v-if="clientIssues.recovery_conversations" class="field-err">{{ clientIssues.recovery_conversations }}</p>
        </div>
      </div>
      <div class="field-row" :class="{ dim: !form.recovery_enabled }">
        <label for="set-rec-msg">每个会话最多补拉多少条</label>
        <div class="field-ctl">
          <div class="input-unit">
            <input id="set-rec-msg" v-model="form.recovery_messages" class="input" type="number" min="1" max="500" inputmode="numeric" />
            <span>条</span>
          </div>
          <p class="hint">默认 50</p>
          <p v-if="clientIssues.recovery_messages" class="field-err">{{ clientIssues.recovery_messages }}</p>
        </div>
      </div>
    </section>

    <!-- 告警通知 -->
    <section class="card set-group">
      <div class="set-head">
        <h2>告警通知</h2>
        <span class="set-sum">{{ sAlert }}</span>
      </div>
      <p class="set-desc">抖音登录失效、消息最终发不出去时，通过 AstrBot 现有的消息通道提醒一次；同一问题 5 分钟内不重复提醒。</p>
      <div class="field-row">
        <label for="set-alert">告警通知会话</label>
        <div class="field-ctl">
          <select id="set-alert" v-model="form.alertChoice" class="input">
            <option v-for="o in alertOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
          </select>
          <template v-if="form.alertChoice === ALERT_CUSTOM">
            <input v-model.trim="form.alertCustom" class="input" placeholder="例如 aiocqhttp:GroupMessage:123456" />
            <p v-if="alertFormatWarn" class="field-warn">{{ alertFormatWarn }}</p>
          </template>
          <p v-if="clientIssues.alert" class="field-err">{{ clientIssues.alert }}</p>
          <p class="hint">不通知就选「不通知」；想先测试能不能收到，可以到「转发规则」里给目标发一条测试消息。</p>
        </div>
      </div>
    </section>

    <!-- 高级与诊断（默认折叠） -->
    <details class="card fold" :open="ui.settingsAdvanced" @toggle="ui.settingsAdvanced = $event.target.open">
      <summary class="set-head fold-head">
        <div>
          <h2>高级与诊断</h2>
          <p class="set-desc">日志详细程度、立即补拉、重新转换旧数据。平时不用动。</p>
        </div>
        <span class="set-sum">{{ sDiag }}</span>
      </summary>
      <div class="fold-body">
        <div class="field-row">
          <label for="set-log-level">运行日志详细程度</label>
          <div class="field-ctl">
            <select id="set-log-level" v-model="form.log_level" class="input">
              <option value="DEBUG">详细（排查问题用）</option>
              <option value="INFO">正常</option>
              <option value="WARNING">只看警告</option>
              <option value="ERROR">只看错误</option>
            </select>
            <p class="hint">平时用「正常」即可；日志在「记录 → 运行日志」里看</p>
            <button type="button" class="btn small" @click="goPage('records', { recordsTab: 'logs' })">去查看运行日志</button>
          </div>
        </div>

        <div class="diag-row">
          <div>
            <strong>立即补拉一次</strong>
            <p class="hint">断线期间漏掉的消息只补记录、不转发。</p>
          </div>
          <button class="btn" :disabled="diag.recoverBusy" @click="runRecover">{{ diag.recoverBusy ? '正在补拉…' : '立即补拉' }}</button>
        </div>
        <p v-if="diag.recoverText" class="result" :class="{ bad: !diag.recoverOk }">{{ diag.recoverText }}</p>

        <div class="diag-row">
          <div>
            <strong>重新转换旧数据</strong>
            <p class="hint">把旧版插件留下的规则和设置再转换一次（只补空文件，不覆盖已有数据）。</p>
          </div>
          <button class="btn" :disabled="diag.migrateBusy" @click="runMigrate">{{ diag.migrateBusy ? '正在转换…' : '重新转换' }}</button>
        </div>
        <p v-if="diag.migrateText" class="result">{{ diag.migrateText }}</p>
        <div v-if="diag.report" class="diag-report">
          <p>
            <strong>转换结果：</strong>{{ diag.report.migrated ? '已写入新文件' : '没有写入新文件' }}
            <template v-if="diag.report.reason">（{{ diag.report.reason }}）</template>
          </p>
          <p v-if="diag.report.routes || diag.report.targets || diag.report.templates">
            规则 {{ diag.report.routes || 0 }} 条 · 目标 {{ diag.report.targets || 0 }} 个 · 模板 {{ diag.report.templates || 0 }} 个
          </p>
          <div v-if="reportWarnings.length">
            <strong>需要注意</strong>
            <ul>
              <li v-for="(w, i) in reportWarnings" :key="i">{{ w }}</li>
            </ul>
          </div>
          <div v-if="diag.report.discarded && diag.report.discarded.length">
            <strong>没有迁移的旧模板积木（{{ diag.report.discarded.length }} 项）</strong>
            <ul>
              <li v-for="(d, i) in diag.report.discarded.slice(0, 8)" :key="i">
                {{ d.template || '模板' }} · {{ d.type || '积木' }}：{{ d.reason }}
              </li>
            </ul>
          </div>
        </div>
      </div>
    </details>

    <!-- 底部保存栏 -->
    <div class="savebar" :class="'tone-' + barTone">
      <div class="savebar-state">
        <span class="sdot"></span>
        <div>
          <strong>{{ barTitle }}</strong>
          <p class="hint">{{ barHint }}</p>
        </div>
      </div>
      <div class="savebar-actions">
        <button v-if="dirty" class="btn" :disabled="saving" @click="discard">放弃更改</button>
        <button class="btn primary" :disabled="!canSave" @click="save">{{ saving ? '正在保存…' : '保存并生效' }}</button>
      </div>
    </div>
  </div>
</template>

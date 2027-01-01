<script setup>
import { computed, ref, watch } from 'vue'
import { store, CONFIG_GROUPS, CONFIG_KEYS, ST_MAP, RECEIVER_STATES, applyTheme, toast, apiPost } from '../../composables/store.js'
import { saveConfig, refreshAll } from '../../composables/actions.js'
import ConfigField from '../ConfigField.vue'

const saving = ref(false)
const snapshot = ref('')
const isLogged = computed(() => store.authState === 'ok')
const authSt = computed(() => ST_MAP[store.authState] || ST_MAP.idle)
const recvSt = computed(() => RECEIVER_STATES[store.receiver?.state] || RECEIVER_STATES.idle)
const accountName = computed(() => isLogged.value ? (store.profile.nickname || '已登录') : '未登录')
const pillCls = computed(() => ({ ok: 'pill-ok', bad: 'pill-bad', warn: 'pill-warn' }[authSt.value[0]] || ''))

function pick() {
  const out = {}
  CONFIG_KEYS.forEach(k => {
    if (Object.prototype.hasOwnProperty.call(store.cfg, k)) out[k] = JSON.parse(JSON.stringify(store.cfg[k]))
  })
  return out
}
const present = k => Object.prototype.hasOwnProperty.call(store.cfg, k) || Object.prototype.hasOwnProperty.call(store.schema, k)
const dirty = computed(() => snapshot.value && JSON.stringify(pick()) !== snapshot.value)
watch(() => store.cfg, () => { snapshot.value = JSON.stringify(pick()) }, { immediate: true, deep: true })

async function save() {
  if (saving.value) return
  saving.value = true
  try {
    const res = await saveConfig(pick())
    if (res && res.ok) snapshot.value = JSON.stringify(pick())
  } finally { saving.value = false }
}

async function toggleFloat(e) {
  store.floatLog.enabled = e.target.checked
  if (!e.target.checked) store.floatLog.open = false
  await saveConfig({ float_log_enabled: !!store.floatLog.enabled }, { no_reload: true, silent: true })
}
async function toggleAdv(e) {
  store.advancedTargets = e.target.checked
  await saveConfig({ advanced_target_cards: !!store.advancedTargets }, { no_reload: true, silent: true })
}
async function onLogout() {
  const d = await apiPost('logout')
  toast((d && d.detail) || '已退出登录')
  store.profile = { uid: '', nickname: '', avatar: '' }
  await refreshAll()
}
async function onReload() {
  toast('正在重新加载插件…')
  const d = await apiPost('reload')
  toast((d && d.detail) || (d && d.ok ? '正在重新加载' : '重新加载失败'))
}
</script>

<template>
  <section class="stack">
    <div class="page-head">
      <div>
        <h1>设置</h1>
        <p>账号、外观与转发偏好。改完点底部保存即可生效。</p>
      </div>
    </div>

    <!-- 账号 -->
    <div class="card">
      <div class="card-b">
        <div class="account-card">
          <div class="acc-main">
            <span class="avatar lg" :class="{ qq: !isLogged }">{{ isLogged ? (store.profile.nickname || '已').slice(0, 1) : '登' }}</span>
            <div>
              <h3>{{ accountName }}</h3>
              <p>
                <span class="pill pill-lg" :class="pillCls"><span class="dot" :class="'dot-' + authSt[0]"></span>{{ authSt[1] }}</span>
                <span class="pill pill-lg" style="margin-left:6px"><span class="dot" :class="'dot-' + recvSt[0]"></span>{{ recvSt[1] }}</span>
              </p>
            </div>
          </div>
          <div class="row wrap">
            <button class="btn primary" type="button" @click="store.modalOpen = true">{{ isLogged ? '查看账号' : '扫码登录' }}</button>
            <button class="btn" type="button" @click="onReload">重新加载插件</button>
            <button v-if="isLogged" class="btn danger" type="button" @click="onLogout">退出登录</button>
          </div>
        </div>
      </div>
    </div>

    <!-- 外观与显示 -->
    <div class="card">
      <div class="card-h"><div class="card-title">外观与显示</div></div>
      <div class="card-b" style="padding-top:8px">
        <div class="field-row">
          <div class="field-text"><strong>界面主题</strong><small>浅色清爽，深色适合长时间看着</small></div>
          <div class="field-ctrl">
            <div class="theme-pick">
              <button class="theme-opt" :class="{ on: store.theme !== 'dark' }" type="button" @click="applyTheme('light')">
                <span class="theme-swatch light"></span>浅色
              </button>
              <button class="theme-opt" :class="{ on: store.theme === 'dark' }" type="button" @click="applyTheme('dark')">
                <span class="theme-swatch dark"></span>深色
              </button>
            </div>
          </div>
        </div>
        <div class="field-row">
          <div class="field-text"><strong>右下角浮动日志</strong><small>方便边看界面边看运行日志，可拖动</small></div>
          <div class="field-ctrl">
            <label class="switch">
              <input type="checkbox" :checked="store.floatLog.enabled" @change="toggleFloat($event)">
              <span class="switch-track"><span class="switch-thumb"></span></span>
            </label>
          </div>
        </div>
        <div class="field-row">
          <div class="field-text"><strong>目标使用高级卡片</strong><small>一般不用开；开启后「转发规则」里的目标改用适配器 + 群号填写</small></div>
          <div class="field-ctrl">
            <label class="switch">
              <input type="checkbox" :checked="store.advancedTargets" @change="toggleAdv($event)">
              <span class="switch-track"><span class="switch-thumb"></span></span>
            </label>
          </div>
        </div>
      </div>
    </div>

    <!-- 分组配置 -->
    <div class="cfg-grid">
      <div v-for="[gtitle, gkeys] in CONFIG_GROUPS" :key="gtitle" class="card">
        <div class="card-h">
          <div class="card-title">{{ gtitle }}</div>
          <span class="muted small">{{ gkeys.filter(present).length }} 项</span>
        </div>
        <div class="card-b" style="padding-top:6px">
          <ConfigField v-for="k in gkeys.filter(present)" :key="k" :field="k" />
        </div>
      </div>
    </div>

    <div class="savebar">
      <span class="muted small">修改后点保存，插件会自动重新加载并立即生效</span>
      <div class="row">
        <span v-if="dirty" class="pill pill-warn">有未保存的修改</span>
        <span v-else class="pill pill-ok">已保存</span>
        <button class="btn primary" type="button" :disabled="saving" @click="save">{{ saving ? '保存中…' : '保存' }}</button>
      </div>
    </div>
  </section>
</template>

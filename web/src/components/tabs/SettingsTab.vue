<script setup>
import { computed, ref, watch } from 'vue'
import { store, SETTINGS_GROUPS, SETTINGS_KEYS, applyTheme } from '../../composables/store.js'
import { saveConfig } from '../../composables/actions.js'
import ConfigField from '../ConfigField.vue'

const isDark = computed(() => store.theme === 'dark')
const saving = ref(false)
const snapshot = ref('')

function pick() {
  const out = {}
  SETTINGS_KEYS.forEach(k => {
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

async function toggleAdv(e) {
  store.advancedTargets = e.target.checked
  await saveConfig({ advanced_target_cards: !!store.advancedTargets })
}
async function toggleFloat(e) {
  store.floatLog.enabled = e.target.checked
  if (!e.target.checked) store.floatLog.open = false
  await saveConfig({ float_log_enabled: !!store.floatLog.enabled })
}
</script>

<template>
  <section class="stack">
    <div class="card">
      <div class="card-h"><div class="card-title">外观与显示</div></div>
      <div class="card-b" style="padding-top:6px">
        <div class="field-row">
          <div class="field-text"><strong>界面主题</strong><small>浅色清爽，深色适合长时间看着</small></div>
          <div class="field-ctrl">
            <div class="seg">
              <button type="button" :class="{ on: !isDark }" @click="applyTheme('light')">浅色</button>
              <button type="button" :class="{ on: isDark }" @click="applyTheme('dark')">深色</button>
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

    <div class="cfg-grid">
      <div v-for="[gtitle, gkeys] in SETTINGS_GROUPS" :key="gtitle" class="card">
        <div class="card-h">
          <div class="card-title">{{ gtitle }}</div>
          <span class="muted">{{ gkeys.filter(present).length }} 项</span>
        </div>
        <div class="card-b" style="padding-top:6px">
          <ConfigField v-for="k in gkeys.filter(present)" :key="k" :field="k" />
        </div>
      </div>
    </div>

    <div class="savebar">
      <span class="muted">修改后点保存，插件会自动重新加载并生效</span>
      <div class="row">
        <span v-if="dirty" class="badge badge-warn">有未保存的修改</span>
        <span v-else class="badge badge-ok">已保存</span>
        <button class="btn primary" type="button" :disabled="saving" @click="save">{{ saving ? '保存中…' : '保存' }}</button>
      </div>
    </div>
  </section>
</template>

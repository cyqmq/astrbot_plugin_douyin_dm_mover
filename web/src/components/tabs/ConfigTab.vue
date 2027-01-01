<script setup>
import { computed, ref, watch } from 'vue'
import { store, POLICY_GROUPS, SETTINGS_GROUPS, POLICY_KEYS, SETTINGS_KEYS } from '../../composables/store.js'
import { saveConfig } from '../../composables/actions.js'
import ConfigField from '../ConfigField.vue'

const props = defineProps({ mode: { type: String, required: true } })
const isPolicy = computed(() => props.mode === 'policy')
const groups = computed(() => isPolicy.value ? POLICY_GROUPS : SETTINGS_GROUPS)
const keys = computed(() => isPolicy.value ? POLICY_KEYS : SETTINGS_KEYS)
const title = computed(() => isPolicy.value ? '保存策略' : '保存设置')
const desc = computed(() => isPolicy.value
  ? '修改后保存会自动重载插件，策略即时生效。'
  : '修改后保存会自动重载插件；部分登录项需重新扫码或重载后生效。')

const saving = ref(false)
const snapshot = ref('')

function pick() {
  const out = {}
  keys.value.forEach(k => {
    if (Object.prototype.hasOwnProperty.call(store.cfg, k)) {
      // store.cfg 是 Vue 深度响应式 Proxy——postMessage structured clone 无法克隆
      // Proxy（对象/数组字段），需 JSON 深拷贝剥离 Proxy
      out[k] = JSON.parse(JSON.stringify(store.cfg[k]))
    }
  })
  return out
}
function present(k) {
  return Object.prototype.hasOwnProperty.call(store.cfg, k) || Object.prototype.hasOwnProperty.call(store.schema, k)
}
const dirty = computed(() => snapshot.value && JSON.stringify(pick()) !== snapshot.value)
watch(() => store.cfg, () => { snapshot.value = JSON.stringify(pick()) }, { immediate: true })

async function save() {
  if (saving.value) return
  saving.value = true
  try {
    const res = await saveConfig(pick())
    if (res && res.ok) snapshot.value = JSON.stringify(pick())
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section class="config-page">
    <div class="config-grid">
      <div v-for="[gtitle, gkeys] in groups" :key="gtitle" class="panel cfg-card">
        <div class="panel-head">
          <div class="panel-title">
            <span class="panel-dot"></span>
            <h2>{{ gtitle }}</h2>
          </div>
          <span class="muted">{{ gkeys.filter(present).length }} 项</span>
        </div>
        <div class="cfg-fields">
          <ConfigField v-for="k in gkeys.filter(present)" :key="k" :field="k" />
        </div>
      </div>
    </div>

    <div class="config-savebar">
      <div class="savebar-info">
        <span class="muted">{{ desc }}</span>
        <span v-if="dirty" class="badge badge-warn">有未保存的更改</span>
        <span v-else class="badge badge-ok">已同步</span>
      </div>
      <button class="primary" type="button" :disabled="saving" @click="save">
        {{ saving ? '保存中…' : title }}
      </button>
    </div>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { store, POLICY_GROUPS, POLICY_KEYS } from '../../composables/store.js'
import { saveConfig } from '../../composables/actions.js'
import ConfigField from '../ConfigField.vue'

const saving = ref(false)
const snapshot = ref('')

function pick() {
  const out = {}
  POLICY_KEYS.forEach(k => {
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
</script>

<template>
  <section class="stack">
    <div class="cfg-grid">
      <div v-for="[gtitle, gkeys] in POLICY_GROUPS" :key="gtitle" class="card">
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
      <span class="muted">修改后点保存，插件会自动重新加载并立即生效</span>
      <div class="row">
        <span v-if="dirty" class="badge badge-warn">有未保存的修改</span>
        <span v-else class="badge badge-ok">已保存</span>
        <button class="btn primary" type="button" :disabled="saving" @click="save">{{ saving ? '保存中…' : '保存' }}</button>
      </div>
    </div>
  </section>
</template>

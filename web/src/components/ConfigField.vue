<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { store, SELECTS, UMO_KEYS, JSON_KEYS, lbl, umoSplit, apiGet, toast } from '../composables/store.js'

const props = defineProps({ field: { type: String, required: true } })
const key = computed(() => props.field)
const schema = computed(() => store.schema[key.value] || {})
const hint = computed(() => schema.value.hint || schema.value.description || '')

const fieldType = computed(() => {
  if (SELECTS[key.value]) return 'select'
  if (UMO_KEYS.includes(key.value)) return 'umo'
  if (JSON_KEYS.includes(key.value)) return 'json'
  if (key.value === 'senders_whitelist' || key.value === 'senders_blacklist') return 'chips'
  if (schema.value.type === 'bool') return 'bool'
  if (schema.value.type === 'int') return 'int'
  return 'text'
})

// 通用 v-model 读写（写回 store.cfg）
const val = computed({
  get: () => store.cfg[key.value],
  set: v => { store.cfg[key.value] = v }
})

// UMO 会话下拉：走 bridge SDK 调插件端点 /umos
const umos = ref([])
async function loadUmOs() {
  try {
    const d = await apiGet('umos')
    umos.value = (d && d.umos) || []
  } catch (_) {
    umos.value = []
  }
}
function pickUmo(e) {
  const v = e.target.value
  if (v) store.cfg[key.value] = v
}
onMounted(() => { if (fieldType.value === 'umo') loadUmOs() })

// sender list（逗号分隔）
const items = computed(() => String(val.value || '').split(',').map(s => s.trim()).filter(Boolean))
const addInput = ref('')
function addItem() {
  const v = addInput.value.trim()
  if (!v) return
  if (items.value.includes(v)) { toast('已在名单中'); return }
  store.cfg[key.value] = items.value.concat(v).join(',')
  addInput.value = ''
}
function delItem(v) { store.cfg[key.value] = items.value.filter(x => x !== v).join(',') }

// json textarea
const jsonText = ref()
const jsonEditing = ref(false)
function formatJson(v) {
  if (typeof v === 'string') return v
  try { return JSON.stringify(v ?? '', null, 2) } catch (_) { return String(v ?? '') }
}
if (fieldType.value === 'json') jsonText.value = formatJson(val.value)
function commitJson() {
  jsonEditing.value = false
  try { store.cfg[key.value] = JSON.parse(jsonText.value || 'null') } catch (_) { store.cfg[key.value] = jsonText.value }
}
watch(val, v => {
  if (fieldType.value === 'json' && !jsonEditing.value) jsonText.value = formatJson(v)
})

const umo = computed(() => umoSplit(val.value))
function setAdapter(v) {
  const g = umo.value.group
  store.cfg[key.value] = g ? (v + ':GroupMessage:' + g) : ''
}
function setGroup(e) {
  const g = e.target.value.trim()
  store.cfg[key.value] = g ? (umo.value.adapter + ':GroupMessage:' + g) : ''
}
</script>

<template>
  <div class="f field-row">
    <div class="field-label">
      <span>{{ lbl(key) }}</span>
      <small v-if="hint">{{ hint }}</small>
    </div>
    <div class="field-control">
      <template v-if="fieldType === 'select'">
        <select v-model="val">
          <option v-for="[v, l] in SELECTS[key]" :key="v" :value="v">{{ l }}</option>
        </select>
      </template>
      <template v-else-if="fieldType === 'bool'">
        <label class="switch">
          <input type="checkbox" v-model="val">
          <span class="switch-track"><span class="switch-thumb"></span></span>
          <span class="switch-text">{{ val ? '已开启' : '已关闭' }}</span>
        </label>
      </template>
      <template v-else-if="fieldType === 'int'">
        <input type="number" v-model.number="val" class="num-input">
      </template>
      <template v-else-if="fieldType === 'umo'">
        <div class="umo-field">
          <select v-if="umos.length" :value="val" @change="pickUmo($event)">
            <option value="">— 选择已记录会话 —</option>
            <option v-for="u in umos" :key="u.umo" :value="u.umo">{{ u.display_name || u.umo }}</option>
          </select>
          <div class="umo-row">
            <select :value="umo.adapter" @change="setAdapter($event.target.value)">
              <option v-for="[v, l] in SELECTS.qq_adapter_id" :key="v" :value="v">{{ l }}</option>
            </select>
            <input :value="umo.group" placeholder="群号（手输兜底）" @input="setGroup($event)">
          </div>
        </div>
      </template>
      <template v-else-if="fieldType === 'json'">
        <textarea
          :value="jsonText"
          rows="4"
          spellcheck="false"
          @input="jsonText = $event.target.value; jsonEditing = true"
          @change="commitJson"
        ></textarea>
      </template>
      <template v-else-if="fieldType === 'chips'">
        <div class="chips">
          <span v-for="it in items" :key="it" class="chip">{{ it }}<button type="button" @click="delItem(it)">×</button></span>
          <span class="add">
            <input v-model="addInput" placeholder="添加 UID" @keydown.enter="addItem">
            <button type="button" class="mini" @click="addItem">添加</button>
          </span>
        </div>
      </template>
      <template v-else-if="key === 'douyin_cookies' || key === 'douyin_keys' || key === 'douyin_web_protect'">
        <textarea v-model="val" rows="2" spellcheck="false" :placeholder="hint || ''"></textarea>
      </template>
      <template v-else>
        <input type="text" v-model="val">
      </template>
    </div>
  </div>
</template>

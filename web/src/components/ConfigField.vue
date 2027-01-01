<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { store, SELECTS, UMO_KEYS, CHIP_KEYS, lbl, umoSplit, apiGet, toast } from '../composables/store.js'

const props = defineProps({ field: { type: String, required: true } })
const key = computed(() => props.field)
const schema = computed(() => store.schema[key.value] || {})
const hint = computed(() => schema.value.hint || '')

const fieldType = computed(() => {
  if (SELECTS[key.value]) return 'select'
  if (UMO_KEYS.includes(key.value)) return 'umo'
  if (CHIP_KEYS.includes(key.value)) return 'chips'
  if (schema.value.type === 'bool' || typeof store.cfg[key.value] === 'boolean') return 'bool'
  if (schema.value.type === 'int' || typeof store.cfg[key.value] === 'number') return 'int'
  return 'text'
})

const val = computed({
  get: () => store.cfg[key.value],
  set: v => { store.cfg[key.value] = v }
})

const umos = ref([])
async function loadUmOs() {
  try {
    const d = await apiGet('umos')
    umos.value = (d && d.umos) || []
  } catch (_) { umos.value = [] }
}
function pickUmo(e) {
  const v = e.target.value
  if (v) store.cfg[key.value] = v
}
onMounted(() => { if (fieldType.value === 'umo') loadUmOs() })

const items = computed(() => String(val.value || '').split(',').map(s => s.trim()).filter(Boolean))
const addInput = ref('')
function addItem() {
  const v = addInput.value.trim()
  if (!v) return
  if (items.value.includes(v)) { toast('已经在名单里了'); return }
  store.cfg[key.value] = items.value.concat(v).join(',')
  addInput.value = ''
}
function delItem(v) { store.cfg[key.value] = items.value.filter(x => x !== v).join(',') }

const umo = computed(() => umoSplit(val.value))
function setAdapter(v) {
  const g = umo.value.group
  store.cfg[key.value] = g ? (v + ':GroupMessage:' + g) : ''
}
function setGroup(e) {
  const g = e.target.value.trim()
  store.cfg[key.value] = g ? (umo.value.adapter + ':GroupMessage:' + g) : ''
}

watch(key, () => { addInput.value = '' })
</script>

<template>
  <div class="field-row">
    <div class="field-text">
      <strong>{{ lbl(key) }}</strong>
      <small v-if="hint">{{ hint }}</small>
    </div>
    <div class="field-ctrl">
      <template v-if="fieldType === 'select'">
        <select v-model="val" class="select">
          <option v-for="[v, l] in SELECTS[key]" :key="v" :value="v">{{ l }}</option>
        </select>
      </template>
      <template v-else-if="fieldType === 'bool'">
        <label class="switch">
          <input type="checkbox" v-model="val">
          <span class="switch-track"><span class="switch-thumb"></span></span>
          <span class="muted">{{ val ? '已开启' : '已关闭' }}</span>
        </label>
      </template>
      <template v-else-if="fieldType === 'int'">
        <input v-model.number="val" type="number" class="input">
      </template>
      <template v-else-if="fieldType === 'umo'">
        <div class="col">
          <select v-if="umos.length" class="select" :value="val" @change="pickUmo($event)">
            <option value="">— 选择已记录的会话 —</option>
            <option v-for="u in umos" :key="u" :value="u">{{ u }}</option>
          </select>
          <div class="row">
            <select class="select" :value="umo.adapter" @change="setAdapter($event.target.value)">
              <option v-for="[v, l] in SELECTS.qq_adapter_id" :key="v" :value="v">{{ l }}</option>
            </select>
            <input class="input" :value="umo.group" placeholder="群号" @input="setGroup($event)">
          </div>
        </div>
      </template>
      <template v-else-if="fieldType === 'chips'">
        <div class="chips">
          <span v-for="it in items" :key="it" class="chip-item">{{ it }}<button type="button" @click="delItem(it)">×</button></span>
          <span class="row">
            <input v-model="addInput" class="input" style="width:110px" placeholder="添加用户" @keydown.enter="addItem">
            <button type="button" class="btn sm" @click="addItem">添加</button>
          </span>
        </div>
      </template>
      <template v-else>
        <input v-model="val" type="text" class="input">
      </template>
    </div>
  </div>
</template>

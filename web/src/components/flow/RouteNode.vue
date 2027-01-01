<script setup>
import { computed } from 'vue'
import { Handle, Position } from '@vue-flow/core'
import { ROUTE_TYPES } from '../../composables/store.js'

const props = defineProps({ data: { type: Object, required: true } })
const d = props.data
const i = d.index
const r = d.route
const types = computed(() => (r.match && r.match.types) || [])

function toggleType(v) {
  if (!r.match) r.match = { types: [], senders_include: [], groups_include: [] }
  const t = r.match.types
  const k = t.indexOf(v)
  if (k >= 0) t.splice(k, 1); else t.push(v)
}
</script>

<template>
  <div class="route-card">
    <template v-if="d.readonly">
      <div class="rc-head rc-head-ro">
        <span class="rc-name">{{ r.name || ('路由 ' + (i + 1)) }}</span>
        <span class="rc-idx">#{{ i + 1 }}</span>
      </div>
      <div class="rc-ro-types">
        <span v-if="!types.length" class="rc-ro-tag">全部类型</span>
        <span v-for="[v, l] in ROUTE_TYPES.filter(x => types.includes(x[0]))" :key="v" class="rc-ro-tag on">{{ l }}</span>
      </div>
      <div class="rc-ro-meta">
        <span>来源 {{ ((r.match && r.match.senders_include) || []).length + ((r.match && r.match.groups_include) || []).length }}</span>
        <span>目标 {{ (Array.isArray(r.targets) ? r.targets.length : (r.target ? 1 : 0)) }}</span>
      </div>
    </template>
    <template v-else>
    <div class="rc-head">
      <input :value="r.name" placeholder="路由名称" class="nodrag" @input="r.name = $event.target.value || ('route' + (i+1))">
      <span class="rc-btns">
        <button v-if="d.addTC && (!r.tgt_cards || !Object.keys(r.tgt_cards).length)" class="nodrag" title="添加模板卡并归属该路由（模板卡替换发送）" @click="d.addTC(r)">模板卡</button>
        <button title="上移" class="nodrag" @click="d.move(r, -1)">↑</button>
        <button title="下移" class="nodrag" @click="d.move(r, 1)">↓</button>
        <button class="danger nodrag" title="删除" @click="d.del(r)">×</button>
      </span>
    </div>
    <div class="rc-row"><span>类型</span><div class="type-chips">
      <span v-for="[v, l] in ROUTE_TYPES" :key="v" class="tc nodrag" :class="{ on: types.includes(v) }" @click="toggleType(v)">{{ l }}</span>
    </div></div>
    <div class="rc-sub">连接来源桩(左)与目标桩(右)</div>
    </template>
    <Handle type="target" :position="Position.Left" title="接收来源连接（从来源卡右桩拖来）" />
    <Handle type="source" :position="Position.Right" title="拖到目标卡左侧连接桩（连向目标）" />
  </div>
</template>

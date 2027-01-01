<script setup>
import { computed, onMounted } from 'vue'
import { Handle, Position } from '@vue-flow/core'
import { store } from '../../composables/store.js'
import { loadGroups, loadPlatforms, loadUmOs } from '../../composables/actions.js'

const props = defineProps({ data: { type: Object, required: true } })
const t = props.data.target
const advanced = props.data.advanced
const ad = computed(() => t.adapter || 'aiocqhttp')
const kind = computed(() => (t.kind === 'private' ? 'private' : (t.kind === 'qq_group' ? 'group' : (t.kind || 'group'))))
const umo = computed(() => ad.value + ':' + (kind.value === 'private' ? 'PrivateMessage' : 'GroupMessage') + ':' + (t.value || ''))
const count = computed(() => store.routes.filter(r => r.target === umo.value || (Array.isArray(r.targets) && r.targets.includes(umo.value))).length)
const ro = computed(() => !!props.data.readonly)
const platformName = computed(() => {
  const p = selPlatform.value
  return p ? (p.name || p.type || ad.value) : ad.value
})
const selPlatform = computed(() => store.platforms.find(p => p.id === ad.value) || null)
const isOfficial = computed(() => (selPlatform.value ? selPlatform.value.type === 'qq_official' : ad.value === 'qq_official'))

function setAdapter(e) {
  const v = e.target.value
  if (isOfficial.value && kind.value === 'private') props.data.update(t, { adapter: v, kind: 'group' })
  else props.data.update(t, { adapter: v })
  if (!store.platforms.length && !store.platformsLoading) loadPlatforms()
  if (v && kind.value !== 'private') loadGroups(v)
}
function setKind(e) {
  props.data.update(t, { kind: e.target.value })
  if (e.target.value !== 'private' && (!store.groups.length || store.groupsPlatform !== ad.value) && !store.groupsLoading) loadGroups(ad.value)
}
function setValue(e) { props.data.update(t, { value: e.target.value }) }
function setGroup(e) { props.data.update(t, { group: e.target.value }) }
function onGroupFocus() { if (!store.groups.length && !store.groupsLoading) loadGroups(ad.value) }
// 已记录会话 UMO 下拉：一次写回 平台实例/目标类型/群号 三字段
const curUmo = computed(() => umos.value.find(u => u.umo === umo.value)?.umo || '')
const umos = computed(() => store.umos || [])
function pickUmo(e) {
  const v = e.target.value
  if (!v) return
  const [adapter, msgType, id] = v.split(':')
  props.data.update(t, { adapter, kind: msgType === 'PrivateMessage' ? 'private' : 'group', value: id })
}
onMounted(() => { if (!store.umos.length) loadUmOs() })
</script>

<template>
  <div class="target-card">
    <template v-if="ro">
      <div class="tc-head">目标{{ advanced ? '（高级）' : '' }}</div>
      <div class="rc-ro-line"><span class="rc-k">平台</span><span class="rc-v">{{ platformName }}</span></div>
      <template v-if="advanced">
        <div class="rc-ro-line"><span class="rc-k">群号</span><span class="rc-v">{{ t.group || '未填写' }}</span></div>
      </template>
      <template v-else>
        <div class="rc-ro-line"><span class="rc-k">类型</span><span class="rc-v">{{ kind === 'private' ? '私聊' : '群聊' }}</span></div>
        <div class="rc-ro-line"><span class="rc-k">{{ kind === 'private' ? 'OpenID' : '群号' }}</span><span class="rc-v">{{ t.value || '未填写' }}</span></div>
      </template>
      <div class="tc-sub">{{ count }} 条路由指向</div>
    </template>
    <template v-else>
    <div class="tc-head">目标{{ advanced ? '（高级）' : '' }}
      <span class="rc-btns" style="float:right"><button class="danger nodrag" title="删除目标" @click="data.del(t)">×</button></span>
    </div>
    <div class="rc-row"><span>平台实例</span>
      <select :value="ad" class="nodrag" @change="setAdapter($event)">
        <option v-if="!store.platforms.length" value="aiocqhttp">OneBot（未检测到实例）</option>
        <option v-else-if="!store.platforms.find(p => p.id === ad)" :value="ad">{{ ad }}（已失效）</option>
        <option v-for="p in store.platforms" :key="p.id" :value="p.id">{{ p.name || p.type || p.id }}{{ p.type && p.type !== p.name ? '（' + p.type + '）' : '' }}</option>
      </select>
      <button class="mini nodrag" title="刷新平台实例" @click="loadPlatforms()">↻</button>
    </div>
    <template v-if="advanced">
      <div class="rc-row"><span>群号</span>
        <template v-if="store.groups.length">
          <select :value="t.group" class="nodrag" @focus="onGroupFocus" @change="setGroup($event)">
            <option value="">选择群…</option>
            <option v-for="g in store.groups" :key="g.group_id" :value="g.group_id">{{ g.group_name || ('群 ' + g.group_id) }}（{{ g.group_id }}）</option>
          </select>
          <button class="mini nodrag" title="刷新群列表" @click="loadGroups(ad)">↻</button>
        </template>
        <input v-else :value="t.group" placeholder="群号（无群列表，手动输入）" class="nodrag" @change="setGroup($event)">
      </div>
    </template>
    <template v-else>
      <div class="rc-row"><span>目标类型</span>
        <select :value="kind" class="nodrag" @change="setKind($event)">
          <option value="group">群聊</option>
          <option value="private" :disabled="isOfficial">私聊</option>
        </select>
      </div>
      <div class="rc-row" v-if="umos.length"><span>会话</span>
        <select :value="curUmo" class="nodrag" @change="pickUmo($event)">
          <option value="">选择已记录会话…</option>
          <option v-for="u in umos" :key="u.umo" :value="u.umo">{{ u.display_name || u.umo }}</option>
        </select>
      </div>
      <div class="rc-row"><span>{{ kind === 'private' ? 'OpenID' : '群号' }}</span>
        <template v-if="kind === 'group' && store.groups.length">
          <select :value="t.value" class="nodrag" @focus="onGroupFocus" @change="setValue($event)">
            <option value="">选择群…</option>
            <option v-for="g in store.groups" :key="g.group_id" :value="g.group_id">{{ g.group_name || ('群 ' + g.group_id) }}（{{ g.group_id }}）</option>
          </select>
          <button class="mini nodrag" title="刷新群列表" @click="loadGroups(ad)">↻</button>
        </template>
        <input v-else :value="t.value"
          :placeholder="kind === 'private' ? 'OpenID' : (store.groupsDetail || '群号（无群列表，手动输入）')"
          class="nodrag" @change="setValue($event)">
      </div>
    </template>
    <div class="tc-sub">{{ count }} 条路由指向</div>
    </template>
    <Handle type="target" :position="Position.Left" title="接收路由连接（从路由卡右桩拖来）" />
  </div>
</template>

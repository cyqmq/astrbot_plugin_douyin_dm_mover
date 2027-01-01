<script setup>
import { computed } from 'vue'
import { store, NAV_GROUPS, ICONS, RECEIVER_STATES } from '../composables/store.js'

const PRIMARY = [
  ['overview', '总览'],
  ['receiver', '接收'],
  ['routes', '路由'],
  ['cards_test', '卡片']
]
const recvSt = computed(() => RECEIVER_STATES[store.receiver?.state] || RECEIVER_STATES.idle)
function go(key) {
  store.tab = key
  store.moreOpen = false
}
</script>

<template>
  <nav class="mobile-nav">
    <button
      v-for="[key, label] in PRIMARY"
      :key="key"
      class="mnav-item"
      :class="{ active: store.tab === key }"
      type="button"
      @click="go(key)"
    >
      <span class="mnav-ic-wrap">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS[key]"/></svg>
        <span v-if="key === 'receiver'" class="mnav-dot" :class="'dot-' + recvSt[0]"></span>
      </span>
      <span>{{ label }}</span>
    </button>
    <button class="mnav-item" :class="{ active: store.moreOpen }" type="button" @click="store.moreOpen = true">
      <span class="mnav-ic-wrap">
        <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path :d="ICONS.more"/></svg>
      </span>
      <span>更多</span>
    </button>
  </nav>

  <div v-if="store.moreOpen" class="sheet-mask" @click.self="store.moreOpen = false">
    <div class="sheet">
      <div class="sheet-head">
        <span>全部功能</span>
        <button class="icon-btn" type="button" @click="store.moreOpen = false">
          <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path :d="ICONS.close"/></svg>
        </button>
      </div>
      <div class="sheet-body">
        <div v-for="group in NAV_GROUPS" :key="group.label" class="sheet-group">
          <div class="nav-group-label">{{ group.label }}</div>
          <div class="sheet-grid">
            <button
              v-for="[key, label] in group.items"
              :key="key"
              class="sheet-item"
              :class="{ active: store.tab === key }"
              type="button"
              @click="go(key)"
            >
              <svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="ICONS[key]"/></svg>
              <span>{{ label }}</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { store } from '../../composables/store.js'
import TopologyFlow from '../flow/TopologyFlow.vue'

const targetCount = computed(() => (store.advancedTargets ? store.customTargets.length : store.simpleTargets.length))
const routeCount = computed(() => store.routes.length)
const boundRoutes = computed(() => store.routes.filter(r => (r.targets && r.targets.length) || r.target).length)
</script>

<template>
  <section class="page-stack routes-page">
    <div class="stat-strip">
      <div class="strip-item">
        <span class="muted">路由</span>
        <strong>{{ routeCount }}</strong>
        <small>{{ boundRoutes }} 条已绑定目标</small>
      </div>
      <div class="strip-item">
        <span class="muted">来源</span>
        <strong>{{ store.customSources.length }}</strong>
        <small>好友 / 群聊来源卡</small>
      </div>
      <div class="strip-item">
        <span class="muted">模板卡</span>
        <strong>{{ store.templateCards.length }}</strong>
        <small>连接级替换发送</small>
      </div>
      <div class="strip-item">
        <span class="muted">目标</span>
        <strong>{{ targetCount }}</strong>
        <small>{{ store.advancedTargets ? '高级目标卡' : '简单目标卡' }}</small>
      </div>
    </div>

    <div class="panel panel-flush routes-panel">
      <TopologyFlow />
    </div>
  </section>
</template>

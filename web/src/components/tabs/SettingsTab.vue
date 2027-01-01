<script setup>
import { computed } from 'vue'
import ConfigTab from './ConfigTab.vue'
import { store, applyTheme } from '../../composables/store.js'
import { saveConfig } from '../../composables/actions.js'

const isDark = computed(() => store.theme === 'dark')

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
  <section class="page-stack">
    <div class="panel settings-extra">
      <div class="panel-head">
        <div class="panel-title"><span class="panel-dot"></span><h2>外观与高级</h2></div>
        <span class="muted">仅保存在本机浏览器 / 插件配置</span>
      </div>
      <div class="settings-grid">
        <div class="setting-item">
          <div class="setting-text">
            <strong>界面主题</strong>
            <span class="muted">浅色清爽，深色适合长时间值守</span>
          </div>
          <div class="segmented">
            <button type="button" :class="{ on: !isDark }" @click="applyTheme('light')">浅色</button>
            <button type="button" :class="{ on: isDark }" @click="applyTheme('dark')">深色</button>
          </div>
        </div>
        <div class="setting-item">
          <div class="setting-text">
            <strong>目标群卡片（高级）</strong>
            <span class="muted">开启后路由页目标列使用「适配器 + 群号」高级卡片；默认仅需 QQ群 / 私聊 两种目标。</span>
          </div>
          <label class="switch">
            <input type="checkbox" :checked="store.advancedTargets" @change="toggleAdv($event)">
            <span class="switch-track"><span class="switch-thumb"></span></span>
          </label>
        </div>
        <div class="setting-item">
          <div class="setting-text">
            <strong>全局浮动调试日志</strong>
            <span class="muted">右下角悬浮日志球，可拖动、展开后每 3 秒拉取运行日志。</span>
          </div>
          <label class="switch">
            <input type="checkbox" :checked="store.floatLog.enabled" @change="toggleFloat($event)">
            <span class="switch-track"><span class="switch-thumb"></span></span>
          </label>
        </div>
      </div>
    </div>

    <ConfigTab mode="settings" />
  </section>
</template>

import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

// 2.0 界面：打包产物输出到插件静态目录 views/status/（AstrBot 插件页面直接服务该目录）
export default defineConfig({
  plugins: [vue()],
  base: './',
  build: {
    outDir: resolve(__dirname, '../views/status'),
    emptyOutDir: true,
    chunkSizeWarningLimit: 1500,
  },
})

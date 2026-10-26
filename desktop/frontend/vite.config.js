import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [vue()],
  build: {
    // 产物输出到 desktop/frontend_dist（提交入库：无 Node 环境也能跑软件）
    outDir: '../frontend_dist',
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    proxy: {
      // 前端开发服务器把 API 转发到桌面版后端
      '/api': 'http://127.0.0.1:8790',
      '/health': 'http://127.0.0.1:8790',
      '/open': 'http://127.0.0.1:8790',
      '/file': 'http://127.0.0.1:8790',
      '/jimg': 'http://127.0.0.1:8790',
      '/static': 'http://127.0.0.1:8790',
    },
  },
})

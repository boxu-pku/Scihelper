import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'
import { readdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    vue(),
    {
      name: 'offline-pdf-resources',
      apply: 'build',
      buildStart() {
        const source = fileURLToPath(new URL('./node_modules/pdfjs-dist/', import.meta.url))
        const emit = name => this.emitFile({
          type: 'asset', fileName: 'pdfjs/' + name, source: readFileSync(resolve(source, name)),
        })
        for (const dir of ['cmaps', 'standard_fonts', 'iccs', 'wasm', 'web/images']) {
          for (const name of readdirSync(resolve(source, dir))) emit(dir + '/' + name)
        }
        emit('LICENSE')
      },
    },
  ],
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
      '/manual': 'http://127.0.0.1:8790',
    },
  },
})

import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { Agent } from 'node:http';

const apiTarget = process.env.RESEARCHAPP_API_URL ?? 'http://127.0.0.1:8001';
const localApiAgent = new Agent({
  keepAlive: true,
  keepAliveMsecs: 1_000,
  maxSockets: 64,
  maxFreeSockets: 16,
  scheduling: 'lifo'
});

function localApiProxy() {
  return {
    target: apiTarget,
    changeOrigin: true,
    agent: localApiAgent,
    proxyTimeout: 120_000,
    timeout: 125_000
  };
}

export default defineConfig({
  base: '/rn/',   // 2026-11-02 文献库同源嵌入：静态资产与路由全部挂 /rn/ 前缀（主程序 8790 反向代理）
  plugins: [react()],
  resolve: {
    dedupe: ['react', 'react-dom']
  },
  optimizeDeps: {
    entries: ['src/main.tsx']
  },
  server: {
    port: 5173,
    watch: {
      ignored: [
        '**/build/**',
        '**/release/**',
        '**/test-results/**',
        '**/data/user/**'
      ]
    },
    proxy: {
      '/api': localApiProxy(),
      '/data': localApiProxy()
    }
  },
  build: {
    outDir: 'dist',
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('/node_modules/@tiptap/')) return 'tiptap-vendor';
          if (id.includes('/node_modules/prosemirror-')) return 'prosemirror-vendor';
          if (id.includes('/node_modules/katex/')) return 'math-vendor';
          if (id.includes('/node_modules/lowlight/') || id.includes('/node_modules/highlight.js/')) return 'code-vendor';
          if (id.includes('/node_modules/marked/')) return 'markdown-utils-vendor';
          if (id.includes('/node_modules/@codemirror/') || id.includes('/node_modules/@uiw/react-codemirror/')) return 'codemirror-vendor';
          if (id.includes('/node_modules/react-markdown/') || id.includes('/node_modules/remark-') || id.includes('/node_modules/rehype-')) return 'markdown-editor-vendor';
          if (id.includes('/node_modules/@tanstack/')) return 'query-vendor';
          if (id.includes('/node_modules/react-router')) return 'router-vendor';
          if (id.includes('/node_modules/lucide-react/')) return 'icons-vendor';
          if (id.includes('/node_modules/react/') || id.includes('/node_modules/react-dom/')) return 'react-vendor';
          return undefined;
        }
      }
    }
  }
});

import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 后端地址。改成别的端口就调这里，或者用 CUT_BACKEND 环境变量。
const BACKEND = process.env.CUT_BACKEND ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    // 开发时把接口请求转给后端，前端就不用操心跨域
    proxy: {
      '/api': { target: BACKEND, changeOrigin: true },
    },
  },
})

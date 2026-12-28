import { defineConfig } from 'vite'

export default defineConfig({
  server: {
    proxy: {
      '/api': { target: process.env.VITE_API_PROXY || 'http://127.0.0.1:18080', changeOrigin: false },
    },
  },
})

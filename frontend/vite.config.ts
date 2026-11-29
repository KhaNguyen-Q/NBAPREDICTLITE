import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // Single bind so localhost and 127.0.0.1 hit the same Vite (avoids dual-process /api 404s).
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      // Avoid CORS during local smoke: browser → Vite → FastAPI
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})

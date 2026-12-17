import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [
    react(),
    {
      name: 'show-v2-local-url',
      configureServer(server) {
        const printUrls = server.printUrls
        server.printUrls = () => {
          const urls = server.resolvedUrls
          if (!urls) return printUrls()

          const local = urls.local
          try {
            urls.local = local.map(url => new URL('/v2', url).href)
            printUrls()
          } finally {
            urls.local = local
          }
        }
      },
    },
  ],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})
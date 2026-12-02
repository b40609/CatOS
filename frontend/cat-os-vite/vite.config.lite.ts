import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import path from 'path';

// Standalone CatOS Lite build config: zero imports from full CatOS Pro pages or localIntegration.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  build: {
    outDir: 'dist-lite',
    emptyOutDir: true,
    rollupOptions: {
      input: path.resolve(__dirname, 'lite.html'),
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined;
          if (id.includes('recharts') || id.includes('d3-') || id.includes('victory-vendor')) {
            return 'lite-vendor-charts';
          }
          if (id.includes('lucide-react')) return 'lite-vendor-icons';
          if (id.includes('/react/') || id.includes('\\react\\') || id.includes('react-dom')) {
            return 'lite-vendor-react';
          }
          return undefined;
        },
      },
    },
  },
  server: {
    port: 8891,
    host: '127.0.0.1',
    strictPort: true,
    open: '/lite.html',
    proxy: {
      '/api/lite': {
        target: 'http://127.0.0.1:8780',
        changeOrigin: false,
      },
    },
  },
});

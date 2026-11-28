import { defineConfig } from 'vite';

export default defineConfig({
  server: {
    port: 5173,
    proxy: {
      '/worker-api': {
        target: 'http://127.0.0.1:5050',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/worker-api/, ''),
        configure: (proxy) => {
          proxy.on('error', (err, req, res) => {
            if (res.headersSent) return;
            const isHealth = req.url?.includes('/api/health');
            res.writeHead(isHealth ? 200 : 503, { 'Content-Type': 'application/json' });
            res.end(
              JSON.stringify({
                ok: false,
                workerOnline: false,
                error: 'Local Python worker is not running. Start it with "npm run dev:all" or switch to Browser Studio mode.',
              })
            );
          });
        },
      },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
});

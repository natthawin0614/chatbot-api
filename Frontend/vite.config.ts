import { defineConfig, loadEnv } from 'vite';
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '');
  const target = env.API_PROXY_TARGET || 'http://127.0.0.1:8000';
  return { server: { proxy: { '/api': target, '/media': target, '/static': target } } };
});

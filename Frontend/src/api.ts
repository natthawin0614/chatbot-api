const base = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');
export const api = (path: string) => base + path;

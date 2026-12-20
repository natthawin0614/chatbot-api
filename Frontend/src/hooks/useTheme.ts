// โหมดสว่าง/มืด: จำค่าที่เลือกไว้ในเครื่อง ถ้ายังไม่เคยเลือกให้ตามการตั้งค่าของระบบ
import { useEffect, useState } from 'react';

export type Theme = 'light' | 'dark';
const KEY = 'iote_theme';

function initial(): Theme {
  try {
    const saved = localStorage.getItem(KEY);
    if (saved === 'light' || saved === 'dark') return saved;
  } catch { /* เบราว์เซอร์ปิด storage */ }
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(initial);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem(KEY, theme); } catch { /* ignore */ }
  }, [theme]);
  return [theme, () => setTheme(t => (t === 'dark' ? 'light' : 'dark'))];
}

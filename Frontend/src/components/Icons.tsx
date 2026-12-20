// ไอคอนทั้งหมดเป็น SVG ในโค้ด — ไม่ต้องโหลดไฟล์รูปเพิ่ม
// WifiMark = สัญลักษณ์ไวไฟสีส้มไล่เฉด จากแบบ Figma (Light/Dark ใช้สีเดียวกัน)
import { useId } from 'react';

export function WifiMark({ size = 40 }: { size?: number }) {
  const id = useId();
  return (
    <svg width={size} height={size * 0.55} viewBox="0 0 120 66" aria-hidden="true">
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#F13B0B" />
          <stop offset=".52" stopColor="#F45C30" />
          <stop offset="1" stopColor="#F69A26" />
        </linearGradient>
      </defs>
      <g fill="none" stroke={`url(#${id})`} strokeWidth="10" strokeLinecap="round">
        <path d="M8 26a74 74 0 0 1 104 0" />
        <path d="M26 42a48 48 0 0 1 68 0" />
        <path d="M44 56a22 22 0 0 1 32 0" />
      </g>
      <circle cx="60" cy="62" r="4" fill={`url(#${id})`} />
    </svg>
  );
}

const base = { width: 22, height: 22, viewBox: '0 0 24 24', 'aria-hidden': true } as const;

export const GearIcon = () => (
  <svg {...base} fill="currentColor">
    <path d="M19.4 13a7.7 7.7 0 0 0 0-2l2.1-1.6-2-3.5-2.5 1a7.6 7.6 0 0 0-1.7-1L15 3.3h-4l-.4 2.6a7.6 7.6 0 0 0-1.7 1l-2.5-1-2 3.5L6.6 11a7.7 7.7 0 0 0 0 2l-2.1 1.6 2 3.5 2.5-1a7.6 7.6 0 0 0 1.7 1l.4 2.6h4l.4-2.6a7.6 7.6 0 0 0 1.7-1l2.5 1 2-3.5ZM13 15.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7Z" transform="translate(-1 0)" />
  </svg>
);

export const SendIcon = () => (
  <svg {...base} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round">
    <path d="M3 3.5 21 12 3 20.5 6 12Z" />
    <path d="M6 12h15" strokeLinecap="round" />
  </svg>
);

export const StopIcon = () => (
  <svg {...base} fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2" /></svg>
);

export const MoonIcon = () => (
  <svg {...base} fill="currentColor"><path d="M12.3 3a9 9 0 1 0 8.7 11.3A7 7 0 0 1 12.3 3Z" /></svg>
);

export const HelpIcon = () => (
  <svg {...base} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
    <circle cx="12" cy="12" r="9" />
    <path d="M3 12h18M12 3c2.5 2.6 3.7 5.6 3.7 9s-1.2 6.4-3.7 9c-2.5-2.6-3.7-5.6-3.7-9S9.5 5.6 12 3Z" />
  </svg>
);

export const ResetIcon = () => (
  <svg {...base} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d="M4 12a8 8 0 1 0 2.4-5.7L4 8.6" />
    <path d="M4 4v4.6h4.6" />
  </svg>
);

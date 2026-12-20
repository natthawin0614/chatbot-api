// เมนูตั้งค่า (Figma: "Mobile (Start)" แบบมีปุ่ม Dark mode / วิธีใช้)
// ปุ่ม "บัญชี" ในแบบยังไม่ใส่ เพราะระบบยังไม่มีการล็อกอิน
import { useEffect, useRef, useState } from 'react';
import type { Theme } from '../hooks/useTheme';
import { GearIcon, HelpIcon, MoonIcon, ResetIcon } from './Icons';

export default function SettingsMenu({ theme, toggleTheme, canReset, reset }: {
  theme: Theme; toggleTheme: () => void; canReset: boolean; reset: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [help, setHelp] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (e instanceof KeyboardEvent ? e.key === 'Escape' : !box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close); };
  }, [open]);

  return (
    <div className="settings" ref={box}>
      <button className="icon-btn gear" aria-label="ตั้งค่า" aria-expanded={open} onClick={() => setOpen(o => !o)}><GearIcon /></button>
      {open && (
        <div className="menu" role="menu">
          <button className="menu-item" role="menuitemcheckbox" aria-checked={theme === 'dark'} onClick={toggleTheme}>
            <MoonIcon /><span>Dark mode</span><span className={'switch' + (theme === 'dark' ? ' on' : '')} />
          </button>
          <button className="menu-item" role="menuitem" aria-expanded={help} onClick={() => setHelp(h => !h)}>
            <HelpIcon /><span>วิธีใช้</span>
          </button>
          {help && (
            <div className="menu-help">
              ถามเรื่องหลักสูตร รายวิชา หน่วยกิต การรับสมัคร ค่าเทอม หรืออาจารย์ได้เลย
              พิมพ์รหัสวิชา 8 หลักก็ได้ ทุกคำตอบมีแหล่งอ้างอิงกำกับ
              ถ้าไม่มีข้อมูล ระบบจะบอกตรง ๆ ไม่เดา
            </div>
          )}
          <button className="menu-item" role="menuitem" disabled={!canReset} onClick={() => { reset(); setOpen(false); }}>
            <ResetIcon /><span>เริ่มบทสนทนาใหม่</span>
          </button>
        </div>
      )}
    </div>
  );
}

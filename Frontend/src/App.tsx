// หน้าแชตตามแบบ Figma "AI Chatbot UI" (หน้าเริ่ม / หน้าแชต / เมนูตั้งค่า / โหมดมืด)
// ยังไม่ถาม → หน้าเริ่ม (โลโก้ + คำถามแนะนำ) · ถามแล้ว → หน้าแชต
import { useEffect, useState } from 'react';
import { api } from './api';
import { useChatStream } from './hooks/useChatStream';
import { useTheme } from './hooks/useTheme';
import ChatWindow from './components/Chatbotwindow';
import ChatInput from './components/ChatInput';
import StartScreen from './components/StartScreen';
import SettingsMenu from './components/SettingsMenu';
import { WifiMark } from './components/Icons';

export default function App() {
  const chat = useChatStream();
  const [theme, toggleTheme] = useTheme();
  const [health, setHealth] = useState('กำลังเชื่อมต่อ…');
  const [online, setOnline] = useState(false);

  useEffect(() => {
    const c = new AbortController();
    fetch(api('/api/health'), { signal: c.signal })
      .then(async r => { if (!r.ok) throw Error(); return r.json(); })
      .then(d => { setOnline(!!d.ok); setHealth(d.ok ? 'พร้อมใช้งาน' : 'ระบบยังไม่พร้อม'); })
      .catch(() => { if (!c.signal.aborted) setHealth('เชื่อมต่อเซิร์ฟเวอร์ไม่ได้'); });
    return () => c.abort();
  }, []);

  const started = chat.messages.length > 0;

  return (
    <div className="app">
      <div className="glow" aria-hidden="true"><span className="glow-soft" /><span className="glow-strong" /></div>

      <header className="topbar">
        {started && (
          <div className="brand">
            <WifiMark size={36} />
            <div><h1>NongAuanIoT</h1><p>ผู้ช่วย AI ภาควิชา IoTE · สจล.</p></div>
          </div>
        )}
        <div className="topbar-right">
          {started && (
            <>
              <span className="status"><span className={'status-dot' + (online ? ' on' : '')} />{health}</span>
              <button className="pill-btn" disabled={chat.busy} onClick={chat.reset}>เริ่มใหม่</button>
            </>
          )}
          <SettingsMenu theme={theme} toggleTheme={toggleTheme} canReset={started && !chat.busy} reset={chat.reset} />
        </div>
      </header>

      <main className="main">
        {started
          ? <ChatWindow messages={chat.messages} busy={chat.busy} onChoice={chat.ask} />
          : <StartScreen busy={chat.busy} ask={chat.ask} online={online} health={health} />}
      </main>

      <footer className="composer">
        <ChatInput busy={chat.busy} send={chat.ask} stop={chat.stop} />
      </footer>
    </div>
  );
}

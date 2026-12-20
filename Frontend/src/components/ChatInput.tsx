// ช่องพิมพ์ (Figma: component "Chat/Input") — Enter ส่ง, Shift+Enter ขึ้นบรรทัดใหม่
import { useLayoutEffect, useRef, useState } from 'react';
import { SendIcon, StopIcon } from './Icons';

export default function ChatInput({ busy, send, stop }: { busy: boolean; send: (text: string) => void; stop: () => void }) {
  const [text, setText] = useState('');
  const input = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 140) + 'px';
    el.style.overflowY = el.scrollHeight > 140 ? 'auto' : 'hidden';
  }, [text]);
  const submit = () => { if (!busy && text.trim()) { send(text); setText(''); } };
  return (
    <div className="input">
      <textarea
        ref={input} rows={1} maxLength={1000} value={text} aria-label="คำถาม"
        placeholder="พิมพ์คำถามของคุณที่นี่..."
        onChange={e => setText(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }}
      />
      {busy
        ? <button className="icon-btn stop" onClick={stop} title="หยุด" aria-label="หยุด"><StopIcon /></button>
        : <button className="icon-btn send" onClick={submit} disabled={!text.trim()} title="ส่ง" aria-label="ส่ง"><SendIcon /></button>}
    </div>
  );
}

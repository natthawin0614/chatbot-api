import { useLayoutEffect, useRef, useState } from 'react';
export default function ChatInput({busy,send,stop}:{busy:boolean;send:(text:string)=>void;stop:()=>void}) {
  const [text,setText]=useState('');
  const input = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = 'auto';
    const height = el.scrollHeight + el.offsetHeight - el.clientHeight;
    el.style.height = Math.min(height, 140) + 'px';
    el.style.overflowY = height > 140 ? 'auto' : 'hidden';
  }, [text]);
  const submit=()=>{if(!busy&&text.trim()){send(text);setText('')}};
  return <div className="chat-input-wrap"><div className="input-row"><textarea ref={input} className="input-box" style={{overflowY:'hidden'}} aria-label="คำถาม" rows={1} maxLength={1000} value={text} placeholder="พิมพ์คำถามของคุณที่นี่..." onChange={e=>setText(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();submit()}}}/>{busy?<button className="stop-btn" style={{display:'grid'}} onClick={stop} title="หยุด" aria-label="หยุด">■</button>:<button className="send-btn" onClick={submit} title="ส่ง" aria-label="ส่ง">➤</button>}</div></div>;
}

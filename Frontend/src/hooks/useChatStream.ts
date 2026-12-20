import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import type { Message } from '../types/chat';
// crypto.randomUUID มีเฉพาะ https/localhost — เปิดผ่าน http://IP-ในวง-LAN แล้วจะ throw จนแชตค้าง
let seq = 0;
const newId = () => (typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : `m${Date.now()}-${seq++}`);
const message = (role: Message['role'], text: string): Message => ({id: newId(), role, text, time: new Date().toLocaleTimeString('th-TH',{hour:'2-digit',minute:'2-digit'})});
// ข้อความต้อนรับย้ายไปเป็นหน้าเริ่ม (StartScreen) — ห้องแชตเริ่มว่าง
export function useChatStream() {
  const [messages,setMessages] = useState<Message[]>([]);
  const [busy,setBusy] = useState(false);
  const control = useRef<AbortController | null>(null);
  const sid = useRef<string | null>(null);
  useEffect(() => { try {sid.current=localStorage.getItem('iote_sid')} catch {} return () => control.current?.abort(); },[]);
  const update = (id:string, patch:Partial<Message>) => setMessages(ms=>ms.map(m=>m.id===id?{...m,...patch}:m));
  async function ask(text:string, choiceId?:string) {
    text=text.trim(); if(!text || control.current) return;
    const bot=message('bot',''); const userMsg=message('user',text);
    const controller=new AbortController(); control.current=controller; setBusy(true); let answer=''; let ended=false; let doneEvent=false;
    setMessages(ms=>[...ms.map(m=>m.id===choiceId?{...m,used:true}:m),userMsg,bot]);
    try {
      const res=await fetch(api('/api/ask/stream'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:text,session_id:sid.current}),signal:controller.signal});
      if(!res.ok || !res.body) {
        // เช่น 400 "คำถามยาวเกินไป" — แสดงข้อความภาษาไทยจากเซิร์ฟเวอร์แทนเลขสถานะ
        let detail:unknown=''; try {detail=(await res.json()).detail} catch {}
        throw new Error(typeof detail==='string' && detail ? detail : 'เซิร์ฟเวอร์ตอบ '+res.status);
      }
      const reader=res.body.getReader(); const decoder=new TextDecoder(); let buffer='';
      const consume=(frame:string) => {
        const data=frame.split(/\r?\n/).filter(l=>l.startsWith('data:')).map(l=>l.slice(5).trimStart()).join('\n');
        if(!data) return;
        const ev=JSON.parse(data);
        switch(ev.type) {
          case 'session': sid.current=ev.session_id; try {localStorage.setItem('iote_sid',ev.session_id)} catch {} break;
          case 'status': update(bot.id,{status:ev.text}); break;
          case 'meta': update(bot.id,{route:ev.route,program_filter:ev.program_filter,state_filled:ev.state_filled}); break;
          case 'delta': answer+=ev.text; update(bot.id,{text:answer,status:undefined}); break;
          case 'reset': answer=''; update(bot.id,{text:'',status:'เซิร์ฟเวอร์ AI ไม่ว่าง กำลังเขียนคำตอบใหม่...'}); break; // โมเดลหลักล้มกลางคำตอบ ตัวสำรองเขียนใหม่
          case 'clarify': update(bot.id,{options:ev.options}); break;
          case 'done': doneEvent=true; update(bot.id,{sources:ev.sources,images:ev.images,timing:ev.timing,status:undefined}); break;
          case 'error': answer+='\n\n'+ev.text; update(bot.id,{text:answer,status:undefined}); break;
          case 'end': ended=true; break;
        }
      };
      try {
        while(true) {
          const part=await reader.read(); buffer+=decoder.decode(part.value,{stream:!part.done});
          let split;
          while((split=/\r?\n\r?\n/.exec(buffer))) {consume(buffer.slice(0,split.index)); buffer=buffer.slice(split.index+split[0].length)}
          if(part.done) {if(buffer.trim()) consume(buffer); break}
        }
      } finally {reader.releaseLock()}
      if(!ended && !doneEvent) throw new Error('การเชื่อมต่อขาดก่อนตอบเสร็จ');
    } catch(error) {
      answer+='\n\n'+(controller.signal.aborted?'_(หยุดโดยผู้ใช้)_':'ขออภัยครับ '+(error instanceof Error?error.message:String(error)));
      update(bot.id,{text:answer,status:undefined});
    } finally {control.current=null; setBusy(false)}
  }
  async function reset() {
    if(control.current) return; setBusy(true);
    try {
      if(sid.current) {const r=await fetch(api('/api/reset'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:'',session_id:sid.current})}); if(!r.ok) throw new Error('ล้างบทสนทนาไม่สำเร็จ')}
      sid.current=null; try {localStorage.removeItem('iote_sid')} catch {} setMessages([]);
    } catch {setMessages(ms=>[...ms,message('bot','ล้างบทสนทนาไม่สำเร็จ กรุณาลองใหม่')])}
    finally {setBusy(false)}
  }
  return {messages,busy,ask,reset,stop:()=>control.current?.abort()};
}

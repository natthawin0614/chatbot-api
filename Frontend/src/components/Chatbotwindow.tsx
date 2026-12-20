import { useEffect,useRef } from 'react';
import type { Message } from '../types/chat';
import MessageBubble from './MassageBubble';
export default function ChatWindow({messages,busy,onChoice}:{messages:Message[];busy:boolean;onChoice:(text:string,id:string)=>void}) {
  const box=useRef<HTMLDivElement>(null);
  useEffect(()=>{if(box.current)box.current.scrollTop=box.current.scrollHeight},[messages]);
  return <div ref={box} className="chat-messages" role="log" aria-live="polite">{messages.map(m=><MessageBubble key={m.id} message={m} busy={busy} onChoice={onChoice}/>)}</div>;
}

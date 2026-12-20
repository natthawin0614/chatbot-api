import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { api } from '../api';
import type { Message } from '../types/chat';
import SourceList from './SourceList';
export default function MessageBubble({message:m,busy,onChoice}:{message:Message;busy:boolean;onChoice:(text:string,id:string)=>void}) {
  return <div className={'msg-row '+m.role}><div className="msg-avatar">{m.role==='bot'?<img src={api('/static/mascot.png')} alt="bot" width="24" height="24"/>:'คุณ'}</div><div style={{minWidth:0}}>
    <div className="msg-bubble">{m.role==='user'?m.text:<Markdown remarkPlugins={[remarkGfm]}>{m.text}</Markdown>}
    {!m.text && <div className="status-line">{m.status || 'กำลังอ่านคำถาม…'}</div>}
    {!!m.options?.length && <div className="clarify-opts">{m.options.map(o=><button className="clarify-opt" key={o} disabled={busy||m.used} onClick={()=>onChoice(o,m.id)}>{o}</button>)}</div>}
    {!!m.images?.length && <div className="imgs">{m.images.filter(im=>im.url?.startsWith('/media/')).map((im,i)=><figure key={i}><img src={api(im.url)} alt={im.caption} loading="lazy"/><figcaption>{im.caption}</figcaption></figure>)}</div>}
    {m.timing && <div className="meta"><span className={'tag r-'+m.route}>{m.route}</span><span>{Object.values(m.timing).reduce((a,b)=>a+b,0).toFixed(1)} วินาที</span><span>{m.program_filter?.join(', ')}</span>{!!m.state_filled?.length && <span>จำจากบทสนทนา: {m.state_filled.join(', ')}</span>}</div>}
    <SourceList sources={m.sources}/></div><div className="msg-time">{m.time}</div></div></div>;
}

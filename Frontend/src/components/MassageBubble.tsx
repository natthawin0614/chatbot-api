// ข้อความหนึ่งก้อน (Figma: component "Chat/User bubble" และ "Chat/Bot message")
import { Children, Fragment, type ReactNode } from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { api } from '../api';
import type { Message } from '../types/chat';
import SourceList from './SourceList';
import { WifiMark } from './Icons';

// Gemini ชอบใส่ <br> ในช่องตาราง (ตาราง Markdown ขึ้นบรรทัดใหม่ในช่องไม่ได้)
// react-markdown ไม่แปลง HTML ดิบ (กันโค้ดแปลกจากคำตอบ) → เปลี่ยน <br> เป็นตัวคั่นพิเศษ
// แล้วค่อยแตกเป็น <br/> ตอนแสดง — HTML แท็กอื่นยังแสดงเป็นตัวหนังสือเหมือนเดิม
const BR = '\uE000';
const withBreaks = (children: ReactNode): ReactNode =>
  Children.map(children, c => typeof c === 'string' && c.includes(BR)
    ? c.split(BR).map((part, i) => <Fragment key={i}>{i > 0 && <br />}{part}</Fragment>)
    : c);
const mdComponents: Components = Object.fromEntries(
  (['td', 'th', 'p', 'li'] as const).map(tag => [tag, ({ node: _n, children, ...props }: any) => {
    const Tag = tag;
    return <Tag {...props}>{withBreaks(children)}</Tag>;
  }]));
const prepare = (text: string) => text.replace(/<br\s*\/?>/gi, BR);

export default function MessageBubble({ message: m, busy, onChoice }: {
  message: Message; busy: boolean; onChoice: (text: string, id: string) => void;
}) {
  if (m.role === 'user') {
    return <div className="msg user"><div className="bubble-user">{m.text}</div></div>;
  }
  const total = m.timing ? Object.values(m.timing).reduce((a, b) => a + b, 0) : 0;
  return (
    <div className="msg bot">
      <div className="bot-head"><span className="avatar"><WifiMark size={18} /></span>NongAuanIoT</div>
      <div className="bubble-bot">
        {m.text
          ? <div className="md"><Markdown remarkPlugins={[remarkGfm]} components={mdComponents}>{prepare(m.text)}</Markdown></div>
          : <div className="status-line">{m.status || 'กำลังอ่านคำถาม…'}<span className="dots"><i /><i /><i /></span></div>}
        {!!m.images?.length && (
          <div className="imgs">
            {m.images.filter(im => im.url?.startsWith('/media/')).map((im, i) => (
              <figure key={i}><img src={api(im.url)} alt={im.caption} loading="lazy" /><figcaption>{im.caption}</figcaption></figure>
            ))}
          </div>
        )}
      </div>
      {!!m.options?.length && (
        <div className="options">
          {m.options.map(o => (
            <button className="option" key={o} disabled={busy || m.used} onClick={() => onChoice(o, m.id)}>{o}</button>
          ))}
        </div>
      )}
      {m.timing && (
        <div className="meta">
          {m.route && <span className="route">{m.route}</span>}
          <span>{total.toFixed(1)} วินาที</span>
          {!!m.program_filter?.length && <span>{m.program_filter.join(', ')}</span>}
          {!!m.state_filled?.length && <span>จำจากบทสนทนา: {m.state_filled.join(', ')}</span>}
        </div>
      )}
      <SourceList sources={m.sources} />
    </div>
  );
}

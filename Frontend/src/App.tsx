import { useEffect,useState } from 'react';
import { api } from './api';
import { useChatStream } from './hooks/useChatStream';
import ChatWindow from './components/Chatbotwindow';
import ChatInput from './components/ChatInput';
const chips=[['📚','เทอม 1/1 หลักสูตร 2569 เรียนอะไรบ้าง'],['🔎','01236611 คือวิชาอะไร'],['💼','จบไปทำงานอะไรได้บ้าง'],['🎓','หลักสูตรควบ 2 ปริญญาต่างจากปกติยังไง'],['🗺️','อยากดูแผนการเรียนตลอด 4 ปี'],['📧','อีเมลอาจารย์ปิติเขต']];
const quick=['หลักสูตร 2569 กี่หน่วยกิต','TCAS ปีนี้รับรอบไหน','ภาควิชาอยู่ที่ไหน','ป.โท ต้องทำวิทยานิพนธ์ไหม'];
export default function App() {
  const chat=useChatStream(); const [health,setHealth]=useState('กำลังเชื่อมต่อ…'); const [online,setOnline]=useState(false);
  useEffect(()=>{const c=new AbortController();fetch(api('/api/health'),{signal:c.signal}).then(async r=>{if(!r.ok)throw Error();return r.json()}).then(d=>{setOnline(!!d.ok);setHealth(d.ok?'พร้อมใช้งาน · '+d.counts.courses+' วิชา · '+d.counts.people+' อาจารย์':'ระบบยังไม่พร้อม')}).catch(()=>{if(!c.signal.aborted)setHealth('เชื่อมต่อเซิร์ฟเวอร์ไม่ได้')});return()=>c.abort()},[]);
  return <><div className="bg">{[1,2,3,4,5].map(i=><div key={i} className={'ring ring-'+i}/>)}</div><div className="layout">
    <aside className="panel-left"><div className="brand-logo-wrap"><div className="brand-logo"><img src={api('/static/mascot.png')} alt="IoTE" width="46" height="46"/></div><div className="brand-title"><h1>NongAuanIoT</h1><p>KMITL IoT &amp; Information Engineering</p></div></div>
    <div className="info-card"><div className="info-card-title">เกี่ยวกับ NongAuanIoT</div><p>ผมคือ AI ประจำภาควิชา IoTE KMITL ตอบเรื่องหลักสูตร รายวิชา การรับสมัคร และข้อมูลอาจารย์ โดยอ้างอิงจากเอกสารหลักสูตรและเว็บภาควิชาจริงครับ</p></div>
    <div><div className="quick-chips-label">คำถามที่พบบ่อย</div><div className="quick-chips">{chips.map(([icon,q])=><button key={q} className="quick-chip" disabled={chat.busy} onClick={()=>chat.ask(q)}>{icon}　{q}</button>)}</div></div>
    <div className="foot"><span className="status-dot" style={{background:online?'#22c55e':'#8896b3'}}/><span className="status-text">{health}</span></div></aside>
    <section className="chat-panel"><div className="chat-header"><div className="header-avatar"><img src={api('/static/mascot.png')} alt="bot" width="32" height="32"/></div><div className="header-info"><h2>NongAuanIoT — IoTE AI</h2><p>วิศวกรรมระบบไอโอทีและสารสนเทศ · สจล.</p></div><div className="header-online">{online?'Online':'กำลังเชื่อมต่อ'}</div><button className="hdr-btn" disabled={chat.busy} onClick={chat.reset}>เริ่มใหม่</button></div>
    <ChatWindow messages={chat.messages} busy={chat.busy} onChoice={chat.ask}/>
    <div className="quick-bar">{quick.map(q=><button key={q} className="qbtn" disabled={chat.busy} onClick={()=>chat.ask(q)}>{q}</button>)}</div>
    <ChatInput busy={chat.busy} send={chat.ask} stop={chat.stop}/></section></div></>;
}

// หน้าเริ่ม (Figma: "Chat Bot UI" / "Mobile (Start)") — โลโก้ + คำถามแนะนำ 3 หมวด
import { WifiMark } from './Icons';

// โลโก้ภาควิชา: ถ้ามีไฟล์ src/assets/iote-logo.(svg|png) จะแสดงใต้สัญลักษณ์ไวไฟ
// (export จาก Figma ชิ้น "KMITL Logo" แล้ววางไฟล์ไว้ — ไม่มีไฟล์ก็ยัง build ได้)
const logoFiles = import.meta.glob('../assets/iote-logo.{svg,png}', { eager: true, query: '?url', import: 'default' });
const logoUrl = Object.values(logoFiles)[0] as string | undefined;

// ปุ่มแสดงชื่อหมวด แต่ส่งคำถามจริงที่ระบบตอบได้ดี
const SUGGESTIONS: [label: string, question: string][] = [
  ['การเรียนและหลักสูตร', 'แผนการเรียนตลอด 4 ปีของหลักสูตร 2569 เป็นยังไง'],
  ['การรับสมัครและเกณฑ์', 'TCAS ปีนี้รับรอบไหนบ้าง'],
  ['ค่าใช้จ่ายและทุน', 'ค่าเทอมเท่าไหร่'],
];

export default function StartScreen({ busy, ask, online, health }: {
  busy: boolean; ask: (q: string) => void; online: boolean; health: string;
}) {
  return (
    <section className="start">
      <div className="hero">
        <WifiMark size={190} />
        {logoUrl
          ? <img className="hero-logo" src={logoUrl} alt="IoT System & Information Engineering KMITL" />
          : <p className="hero-name">NongAuanIoT<span>IoT System &amp; Information Engineering · KMITL</span></p>}
        <h2>Ask our AI anything</h2>
      </div>
      <div className="suggestions">
        <p className="suggestions-label">Suggestions on what to ask Our AI</p>
        <div className="suggestion-row">
          {SUGGESTIONS.map(([label, q]) => (
            <button key={label} className="suggestion" disabled={busy} title={q} onClick={() => ask(q)}>{label}</button>
          ))}
        </div>
        {!online && <p className="start-status">{health}</p>}
      </div>
    </section>
  );
}

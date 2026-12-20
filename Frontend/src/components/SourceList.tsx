import type { Source } from '../types/chat';
export default function SourceList({sources=[]}:{sources?:Source[]}) {
  return sources.length ? <div className="srcs">แหล่งอ้างอิง:{sources.slice(0,4).map((s,i)=><div key={i}>· {/^(https?):\/\//.test(s.where)?<a href={s.where} target="_blank" rel="noopener noreferrer">{s.where}</a>:s.where}{s.verified?' ✓':''}</div>)}</div>:null;
}

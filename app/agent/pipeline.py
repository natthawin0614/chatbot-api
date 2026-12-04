"""
ท่อตอบคำถามฉบับเต็ม — มี router นำทาง (เฟส 3)

ต่างจาก app/gen/answer.py ซึ่งเป็น baseline ที่บังคับทุกคำถามวิ่งเส้น VECTOR
ไฟล์นั้นเก็บไว้เพื่อวัดเทียบว่า router ช่วยจริงแค่ไหน ไม่ใช่แค่เชื่อว่าช่วย

    คำถาม → router → ┬ NO_RETRIEVAL : ตอบเลย ไม่ค้นอะไร
                     ├ SQL          : query ตาราง คำตอบตายตัว ไม่มีทางมั่ว
                     ├ VECTOR       : ค้นผสม → จัดอันดับใหม่ → เรียบเรียง
                     ├ MULTI        : แตกเป็นหลายคำถาม ค้นแยก แล้วสังเคราะห์
                     └ LIVE_WEB     : ข้อมูลเปลี่ยนทุกปี บอกช่องทางที่เชื่อถือได้แทนการเดา

ใช้: python -m app.agent.pipeline "คำถาม"
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "store" / "iote.db"

ADMISSION_LINKS = (
    "https://www.iote.kmitl.ac.th/admission/ · https://new.reg.kmitl.ac.th · https://mytcas.com")

SMALLTALK = (
    "สวัสดีครับ ผมเป็นผู้ช่วยตอบคำถามของภาควิชาวิศวกรรมไอโอทีและสารสนเทศ สจล.\n\n"
    "ถามได้เลยครับ เช่น\n"
    "  • หลักสูตรเรียนอะไรบ้าง กี่หน่วยกิต\n"
    "  • วิชา 01236611 คือวิชาอะไร\n"
    "  • จบไปทำงานอะไรได้\n"
    "  • อาจารย์ในภาควิชามีใครบ้าง\n"
    "  • หลักสูตรควบ 2 ปริญญาต่างจากปกติยังไง")


# ── แปลงผล SQL เป็นข้อความให้ LLM อ่าน ──────────────────────────────
# ค่าพิเศษของ entities.semester แปลว่าขอแผนการเรียนทุกภาคเรียน
FULL_PLAN = "ALL"


def _semester_block(pid: str, sem: str, info: dict, want: str | None) -> str:
    """
    รายวิชาของภาคเรียนเดียวเป็นข้อความ

    ถ้าเทอมนั้นมีหลายแผนการเรียน ต้องแยกรายงานทีละแผน
    ไม่งั้นจะได้ตัวเลขที่รวมสองแผนเข้าด้วยกัน ซึ่งไม่มีนักศึกษาคนไหนเรียนแบบนั้น
    แต่ถ้าทุกวิชาในเทอมเป็นของทุกแผน (plan ว่าง) ให้แสดงครั้งเดียว ไม่ต้องซ้ำทีละแผน
    """
    from app.retrieve.sql_lookup import semester_plan

    if want:
        wanted_plans = [want]
    else:
        everything = semester_plan(pid, sem, None)
        split = any(c.get("plan") for c in everything["courses"])
        wanted_plans = (info["plans"] or [None]) if split else [None]

    blocks = []
    for pl in wanted_plans:
        key = None if pl is None else pl.split(":")[-1].strip()
        plan = semester_plan(pid, sem, key)
        if not plan["courses"]:
            continue
        lines = [f"    {c['code']} {c['name_en'] or c['name_th']} {c['credits']} หน่วยกิต"
                 + (f" [เลือก 1 ใน {c['choice_group']}]" if c["choice_group"] else "")
                 for c in plan["courses"]]
        label = f"แผน {key}" if key else "ทุกแผน"
        blocks.append(f"  {label} — รวม {plan['credits']} หน่วยกิต"
                      + (" (วิชาในกลุ่มตัวเลือกนับครั้งเดียว เพราะเลือกเรียนอย่างใดอย่างหนึ่ง)"
                         if plan["choice_groups"] else "")
                      + "\n" + "\n".join(lines))
    if not blocks:
        return ""
    return f"ภาคเรียน {sem}\n" + "\n\n".join(blocks)


def sql_context(analysis: dict) -> tuple[str, list[dict], list[dict]]:
    """คืน (ข้อความบริบท, แหล่งอ้างอิง, รูปที่จะแนบ)"""
    from app.retrieve.sql_lookup import find_course, find_person, program_info

    ent = analysis.get("entities") or {}
    progs = analysis.get("program_filter") or []
    parts: list[str] = []
    sources: list[dict] = []
    images: list[dict] = []

    for code in (ent.get("course_codes") or [])[:5]:
        for r in find_course(code):
            parts.append(
                f"วิชา {r['code']} · {r['name_en'] or r['name_th']}"
                + (f" ({r['name_th']})" if r['name_th'] and r['name_en'] else "")
                + f" · {r['credits']} หน่วยกิต"
                + (f" · หน่วยกิต(บรรยาย-ปฏิบัติ-ศึกษาเอง) {r['lec_lab_self']}" if r['lec_lab_self'] else "")
                + f" · ภาคเรียน {r['semester'] or 'ไม่ระบุ'}"
                + (f" · หมวด {r['category']}" if r['category'] else "")
                + f" · หลักสูตร {r['program_name']}")
            sources.append({"where": f"ตารางรายวิชา · {r['program_name']}",
                            "detail": f"{r['source_file']} หน้า {r['source_page']}",
                            "verified": bool(r["verified"])})

    for name in (ent.get("person_names") or [])[:3]:
        for p in find_person(name):
            bits = [f"{p['name_th']} ({p['name_en']})", f"ตำแหน่ง {p['title']}"]
            if p["email"]:
                bits.append(f"อีเมล {p['email']}")
            if p["expertise"]:
                bits.append("ความเชี่ยวชาญ: " + ", ".join(p["expertise"][:5]))
            if p["education"]:
                bits.append("ประวัติการศึกษา: " + " / ".join(p["education"][:3]))
            parts.append(" · ".join(bits))
            sources.append({"where": "ทะเบียนอาจารย์ (เว็บภาควิชา)", "detail": p["id"]})
            if p.get("photo"):
                images.append({"path": p["photo"], "caption": p["name_th"]})

    sem = ent.get("semester")
    for pid in progs[:3]:
        info = program_info(pid)
        if not info:
            continue
        if sem == FULL_PLAN:
            # ขอแผนการเรียนทั้งหลักสูตร: ไล่ทุกภาคเรียนที่มีในทะเบียน
            sem_blocks = [b for s in info["semesters"]
                          if (b := _semester_block(pid, s, info, ent.get("plan")))]
            if sem_blocks:
                parts.append(
                    f"{info['name']} · แผนการเรียนตลอดหลักสูตร"
                    + (f" · หน่วยกิตรวมตลอดหลักสูตร (ตัวเลขทางการ) {info['total_credits']}"
                       if info["total_credits"] else "")
                    + "\n\n" + "\n\n".join(sem_blocks))
                sources.append({"where": f"ตารางรายวิชา · {info['name']} ทุกภาคเรียน",
                                "detail": info["source"], "verified": bool(info["verified"])})
        elif sem:
            block = _semester_block(pid, sem, info, ent.get("plan"))
            if block:
                parts.append(f"{info['name']}\n{block}")
                sources.append({"where": f"ตารางรายวิชา · {info['name']} เทอม {sem}",
                                "detail": info["source"], "verified": bool(info["verified"])})
        else:
            parts.append(
                f"{info['name']} · หน่วยกิตรวมตลอดหลักสูตร {info['total_credits'] or 'ไม่ระบุ'}"
                + (f" · แผนการเรียน: {', '.join(info['plans'])}" if info["plans"] else "")
                + f" · มีรายวิชาในระบบ {info['n_courses']} วิชา"
                + f" · ภาคเรียน: {', '.join(info['semesters'])}")
            sources.append({"where": f"ทะเบียนหลักสูตร · {info['name']}",
                            "detail": info["source"], "verified": bool(info["verified"])})
        if analysis.get("needs_image") and info.get("curriculum_map"):
            images.append({"path": info["curriculum_map"]["path"],
                           "caption": info["curriculum_map"]["caption"]})

    return "\n\n".join(parts), sources, images


def vector_context(query: str, program_id: str | None, top_k: int = 5,
                   use_rerank: bool = True) -> tuple[str, list[dict], str]:
    from app.retrieve.hybrid import search

    hits = search(query, top_k=12, program_id=program_id)
    note = "ไม่ได้จัดอันดับใหม่"
    if use_rerank and hits:
        from app.retrieve.rerank import rerank
        hits, note = rerank(query, hits, top_k=top_k)
    else:
        hits = hits[:top_k]
    text = "\n\n---\n\n".join(
        f"แหล่ง: {h.get('url') or h.get('source_label')}\n{h['content']}" for h in hits)
    sources = [{"where": h.get("url") or h.get("source_label"),
                "detail": h.get("program_id") or h.get("doc_type")} for h in hits]
    return text, sources, note


def generate(query: str, context: str, extra_rule: str = "") -> tuple[str, str]:
    import os
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return "", "ไม่พบ GEMINI_API_KEY"
    model = os.getenv("GEMINI_MODEL_ANSWER", "gemini-3.5-flash-lite")

    from google import genai
    from google.genai import types
    system = (
        "คุณคือผู้ช่วยของภาควิชาวิศวกรรมไอโอทีและสารสนเทศ สจล. "
        "ผู้ถามส่วนใหญ่เป็นนักเรียน ม.ปลาย ที่กำลังเลือกที่เรียน\n"
        "กฎ:\n"
        "1. ใช้ข้อมูลจากบริบทที่ให้เท่านั้น ห้ามเติมความรู้ของคุณเอง\n"
        "2. ไม่มีข้อมูลให้บอกตรง ๆ ว่าไม่มี แล้วแนะนำติดต่อ iote@kmitl.ac.th ห้ามเดา\n"
        "3. ตัวเลขทุกตัวต้องมาจากบริบท ถ้าบริบทบอกว่าวิชาในกลุ่มตัวเลือกนับครั้งเดียว "
        "ห้ามบวกซ้ำ\n"
        "4. ตอบภาษาไทย กระชับ เป็นกันเอง ไม่ต้องเกริ่นนำ ถ้ามีหลายรายการใช้ตาราง Markdown\n"
        + extra_rule)
    try:
        cfg = types.GenerateContentConfig(
            system_instruction=system, temperature=0.2, max_output_tokens=2048,
            automatic_function_calling={"disable": True})
        # ต้องเก็บ client ไว้ในตัวแปร ถ้าเรียกต่อท้ายในบรรทัดเดียว
        # object จะถูกเก็บกวาดและปิดการเชื่อมต่อก่อน request จะเสร็จ
        client = genai.Client(api_key=key)
        resp = client.models.generate_content(
            model=model, contents=f"บริบท:\n\n{context}\n\n---\n\nคำถาม: {query}", config=cfg)
        u = getattr(resp, "usage_metadata", None)
        note = model + (f" · token {getattr(u,'prompt_token_count',0):,}"
                        f"→{getattr(u,'candidates_token_count',0):,}" if u else "")
        return (resp.text or "").strip(), note
    except Exception as exc:  # noqa: BLE001
        return "", f"เรียกโมเดลไม่สำเร็จ: {str(exc).splitlines()[0][:100]}"



def ask(query: str, history: list[dict] | None = None, use_rerank: bool = True,
        state=None) -> dict:
    from app.router.analyzer import analyze

    t0 = time.time()
    a = analyze(query, history or (state.history() if state else None))
    if state is not None:
        # เติมสิ่งที่คำถามไม่ได้ระบุจากบริบทที่กำลังคุยกันอยู่ แล้วค่อยจดจำค่าใหม่
        a = state.fill_gaps(a)
        state.remember(a)
    t_route = time.time() - t0
    route = a["route"]
    q = a.get("standalone_query") or query
    prog = (a.get("program_filter") or [None])[0]

    result = {"query": query, "standalone_query": q, "route": route,
              "intent": a.get("intent"), "program_filter": a.get("program_filter"),
              "images": [], "sources": [], "notes": [f"router: {a.get('decided_by')}"]
              + ([f"เติมจากบริบท: {', '.join(a['state_filled'])}"] if a.get("state_filled") else []),
              "timing": {"route": t_route, "retrieve": 0.0, "generate": 0.0}}

    t1 = time.time()
    if route == "NO_RETRIEVAL":
        result["timing"]["retrieve"] = time.time() - t1
        result["text"] = SMALLTALK
        result["notes"].append("ตอบทันที ไม่ค้นข้อมูล ไม่เรียกโมเดลตอบ")
        return result

    if route == "LIVE_WEB":
        ctx, srcs, _ = vector_context(q, prog, top_k=3, use_rerank=False)
        result["timing"]["retrieve"] = time.time() - t1
        result["sources"] = srcs
        result["text"] = (
            "ข้อมูลรอบรับสมัครและจำนวนรับเปลี่ยนทุกปี ระบบยังไม่ได้ต่อกับข้อมูลสด "
            "จึงยืนยันตัวเลขปีล่าสุดให้ไม่ได้ครับ\n\n"
            f"เช็กข้อมูลล่าสุดได้ที่ {ADMISSION_LINKS}")
        if ctx:
            extra, note = generate(q, ctx,
                                   "5. ข้อมูลนี้อาจไม่ใช่ปีล่าสุด ให้เตือนผู้ถามด้วยทุกครั้ง")
            if extra:
                result["text"] += "\n\n— ข้อมูลที่มีในระบบ (อาจไม่ใช่ปีล่าสุด) —\n" + extra
                result["notes"].append(note)
        result["notes"].append("เส้น LIVE_WEB ยังไม่ได้ต่อข้อมูลสด (แผนเฟส 4)")
        return result

    if route == "SQL":
        ctx, srcs, imgs = sql_context(a)
        result["timing"]["retrieve"] = time.time() - t1
        if not ctx:
            # ทะเบียนไม่มีข้อมูล ให้ถอยไปค้นข้อความแทนการตอบว่าไม่รู้
            ctx, srcs, note = vector_context(q, prog, use_rerank=use_rerank)
            result["notes"].append(f"SQL ไม่พบข้อมูล → ถอยไปเส้น VECTOR · {note}")
        result["sources"], result["images"] = srcs, imgs

    elif route == "MULTI":
        subs = a.get("sub_queries") or [q]
        blocks, srcs = [], []
        for s in subs[:4]:
            c, sr, _ = vector_context(s, None, top_k=4, use_rerank=use_rerank)
            if c:
                blocks.append(f"### เกี่ยวกับ: {s}\n{c}")
                srcs.extend(sr)
        ctx = "\n\n".join(blocks)
        result["timing"]["retrieve"] = time.time() - t1
        result["sources"] = srcs
        result["notes"].append(f"แตกเป็น {len(subs)} คำถามย่อย")

    else:   # VECTOR
        ctx, srcs, note = vector_context(q, prog, use_rerank=use_rerank)
        result["timing"]["retrieve"] = time.time() - t1
        result["sources"], _ = srcs, None
        result["notes"].append(note)

    if not ctx.strip():
        result["text"] = ("ไม่มีข้อมูลส่วนนี้ในระบบครับ "
                          "ลองติดต่อภาควิชาที่ iote@kmitl.ac.th ดูนะครับ")
        return result

    t2 = time.time()
    extra = ("5. ถ้าเป็นการเทียบหลายหลักสูตร ให้สรุปเป็นตารางเทียบกัน"
             if route == "MULTI" else "")
    text, note = generate(q, ctx, extra)
    result["timing"]["generate"] = time.time() - t2
    result["text"] = text or "(โมเดลไม่ได้ตอบกลับ)"
    result["notes"].append(note)
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--no-rerank", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    r = ask(args.query, use_rerank=not args.no_rerank)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return

    print("\n" + "═" * 72)
    print(f"ถาม: {r['query']}")
    if r["standalone_query"] != r["query"]:
        print(f"เขียนใหม่: {r['standalone_query']}")
    print(f"เส้นทาง: {r['route']} · intent {r['intent']} · หลักสูตร {r['program_filter'] or '-'}")
    print("═" * 72)
    print(f"\n{r['text']}\n")
    if r["images"]:
        print("รูปที่แนบ:")
        for im in r["images"]:
            print(f"  🖼  {im['caption']} — {im['path']}")
    if r["sources"]:
        print("\nแหล่งอ้างอิง:")
        for i, s in enumerate(r["sources"][:6], 1):
            mark = " ✓ยืนยันแล้ว" if s.get("verified") else ""
            print(f"  [{i}] {s['where']}{mark}")
    t = r["timing"]
    print(f"\nเวลา: router {t['route']:.2f} · ค้น {t['retrieve']:.2f} · "
          f"ตอบ {t['generate']:.2f} · รวม {sum(t.values()):.2f} วิ")
    for n in r["notes"]:
        if n:
            print(f"หมายเหตุ: {n}")


if __name__ == "__main__":
    main()

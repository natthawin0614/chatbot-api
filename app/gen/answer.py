"""
ตอบคำถามแบบครบวงจร — baseline ของเฟส 2 (ยังไม่มี router)

เส้นทางเดียว: ค้นแบบผสม → จัดอันดับใหม่ → ให้ LLM เรียบเรียงคำตอบพร้อมอ้างอิง
ตั้งใจให้ยังไม่มี router เพื่อเก็บตัวเลข baseline ไว้เทียบกับเฟส 3
จะได้พิสูจน์ได้ว่า router ช่วยจริงแค่ไหน ไม่ใช่แค่เชื่อว่าช่วย

กฎสำคัญของ prompt: ห้ามตอบเกิน context และถ้าไม่มีข้อมูลให้บอกตรง ๆ
เพราะกลุ่มผู้ใช้คือน้อง ม.ปลาย ที่จะเอาข้อมูลไปตัดสินใจเลือกที่เรียน
ตอบมั่วเสียหายกว่าตอบว่าไม่รู้

ใช้: python -m app.gen.answer "คำถาม" [--program iot_bachelor_2569] [--no-rerank]
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]

SYSTEM = """คุณคือผู้ช่วยตอบคำถามของภาควิชาวิศวกรรมไอโอทีและสารสนเทศ สจล. (KMITL)
ผู้ถามส่วนใหญ่เป็นนักเรียน ม.ปลาย ที่กำลังเลือกที่เรียน และนักศึกษาปัจจุบัน

กฎที่ห้ามฝ่าฝืน:
1. ใช้ข้อมูลจาก "เอกสารอ้างอิง" ด้านล่างเท่านั้น ห้ามเติมความรู้ทั่วไปของคุณเอง
2. ถ้าเอกสารไม่มีคำตอบ ให้บอกตรง ๆ ว่า "ไม่มีข้อมูลส่วนนี้ในระบบครับ"
   แล้วแนะนำให้ติดต่อภาควิชาที่ iote@kmitl.ac.th — ห้ามเดา
3. ทุกข้อมูลที่เป็นตัวเลข (หน่วยกิต ค่าเทอม จำนวนรับ) ต้องมาจากเอกสารเท่านั้น
   ถ้าเอกสารระบุไม่ชัด ให้บอกว่าไม่ชัดเจน
4. อ้างอิงแหล่งที่มาท้ายประโยคที่ใช้ข้อมูลนั้น ด้วยรูปแบบ [1] [2] ตามหมายเลขเอกสาร
5. ถ้าเอกสารมีตาราง ให้แสดงเป็นตาราง Markdown
6. ตอบภาษาไทย น้ำเสียงเป็นกันเองแต่ไม่เล่นเกินไป กระชับ ไม่ต้องเกริ่นนำ"""


def build_context(hits: list[dict]) -> str:
    parts = []
    for i, h in enumerate(hits, 1):
        where = h.get("url") or h.get("source_label") or "ไม่ทราบแหล่ง"
        parts.append(f"[{i}] แหล่ง: {where}\n{h['content']}")
    return "\n\n---\n\n".join(parts)


def generate(query: str, hits: list[dict], model: str | None = None) -> tuple[str, str]:
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return "", "ไม่พบ GEMINI_API_KEY"
    model = model or os.getenv("GEMINI_MODEL_ANSWER", "gemini-3.5-flash-lite")

    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key)
    cfg = types.GenerateContentConfig(
        system_instruction=SYSTEM, temperature=0.2, max_output_tokens=2048,
        automatic_function_calling={"disable": True},
    )
    prompt = f"เอกสารอ้างอิง:\n\n{build_context(hits)}\n\n---\n\nคำถาม: {query}"
    try:
        resp = client.models.generate_content(model=model, contents=prompt, config=cfg)
        usage = getattr(resp, "usage_metadata", None)
        note = model
        if usage:
            note += (f" · token {getattr(usage, 'prompt_token_count', 0):,}"
                     f"→{getattr(usage, 'candidates_token_count', 0):,}")
        return (resp.text or "").strip(), note
    except Exception as exc:  # noqa: BLE001
        return "", f"เรียกโมเดลไม่สำเร็จ: {str(exc).splitlines()[0][:120]}"


def answer(query: str, program_id: str | None = None, use_rerank: bool = True,
           pool: int = 12, top_k: int = 5) -> dict:
    from app.retrieve.hybrid import search

    t0 = time.time()
    hits = search(query, top_k=pool, program_id=program_id)
    t_search = time.time() - t0

    note_rank = "ไม่ได้จัดอันดับใหม่"
    t_rank = 0.0
    if use_rerank and hits:
        from app.retrieve.rerank import rerank
        t1 = time.time()
        hits, note_rank = rerank(query, hits, top_k=top_k)
        t_rank = time.time() - t1
    else:
        hits = hits[:top_k]

    if not hits:
        return {"query": query, "text": "ไม่มีข้อมูลส่วนนี้ในระบบครับ ลองติดต่อภาควิชาที่ iote@kmitl.ac.th ดูนะครับ",
                "sources": [], "timing": {"search": t_search, "rerank": t_rank, "generate": 0.0},
                "notes": [note_rank, "ไม่มีเอกสารเข้าเกณฑ์"]}

    t2 = time.time()
    text, note_gen = generate(query, hits)
    t_gen = time.time() - t2

    return {
        "query": query,
        "text": text or "(โมเดลไม่ได้ตอบกลับ)",
        "sources": [{"n": i, "where": h.get("url") or h.get("source_label"),
                     "program_id": h.get("program_id"), "score": h.get("score")}
                    for i, h in enumerate(hits, 1)],
        "timing": {"search": t_search, "rerank": t_rank, "generate": t_gen},
        "notes": [note_rank, note_gen],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--program")
    ap.add_argument("--no-rerank", action="store_true")
    ap.add_argument("--top", type=int, default=5)
    args = ap.parse_args()

    r = answer(args.query, args.program, not args.no_rerank, top_k=args.top)

    print("\n" + "═" * 72)
    print(f"ถาม: {r['query']}")
    print("═" * 72)
    print(f"\n{r['text']}\n")
    print("─" * 72)
    print("แหล่งอ้างอิง:")
    for s in r["sources"]:
        print(f"  [{s['n']}] {s['where']}")
    t = r["timing"]
    print(f"\nเวลา: ค้น {t['search']:.2f} วิ · จัดอันดับ {t['rerank']:.2f} วิ · "
          f"เขียนคำตอบ {t['generate']:.2f} วิ · รวม {sum(t.values()):.2f} วิ")
    for n in r["notes"]:
        if n:
            print(f"หมายเหตุ: {n}")


if __name__ == "__main__":
    main()

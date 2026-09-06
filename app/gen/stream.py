"""
สร้างคำตอบแบบไหลทีละชิ้น — ให้ผู้ใช้เห็นตัวอักษรทยอยขึ้นแทนที่จะรอหน้าจอว่าง

คำถามเส้น VECTOR ใช้เวลารวม 7-10 วินาที ถ้าหน้าจอนิ่งตลอดจะรู้สึกเหมือนค้าง
แต่ถ้าเห็นข้อความเริ่มไหลตั้งแต่วินาทีที่ 2 จะรู้สึกเร็วกว่ามาก ทั้งที่เวลารวมเท่าเดิม

ท่อทั้งหมดคืนเป็นลำดับเหตุการณ์ ให้ฝั่งเว็บเอาไปแสดงผลตามลำดับ:
    meta   → รู้เส้นทางและหลักสูตรทันทีที่ router ตัดสินเสร็จ
    status → บอกว่ากำลังทำอะไรอยู่ (ค้นเอกสาร / จัดอันดับ)
    delta  → ข้อความทีละชิ้น
    done   → แหล่งอ้างอิง รูป และเวลาที่ใช้
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]

SYSTEM = (
    "คุณคือผู้ช่วยของภาควิชาวิศวกรรมไอโอทีและสารสนเทศ สจล. "
    "ผู้ถามส่วนใหญ่เป็นนักเรียน ม.ปลาย ที่กำลังเลือกที่เรียน\n"
    "กฎ:\n"
    "1. ใช้ข้อมูลจากบริบทที่ให้เท่านั้น ห้ามเติมความรู้ของคุณเอง\n"
    "2. ไม่มีข้อมูลให้บอกตรง ๆ ว่าไม่มี แล้วแนะนำติดต่อ iote@kmitl.ac.th ห้ามเดา\n"
    "3. ตัวเลขทุกตัวต้องมาจากบริบท ถ้าบริบทบอกว่าวิชาในกลุ่มตัวเลือกนับครั้งเดียว ห้ามบวกซ้ำ\n"
    "4. ตอบภาษาไทย กระชับ เป็นกันเอง ไม่ต้องเกริ่นนำ ถ้ามีหลายรายการใช้ตาราง Markdown\n"
)


def stream_answer(query: str, context: str, extra_rule: str = ""):
    """คืนข้อความทีละชิ้นจากโมเดล — yield dict {"type": "delta"|"model_note"|"error"}"""
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        yield {"type": "error", "text": "ไม่พบ GEMINI_API_KEY"}
        return
    model = os.getenv("GEMINI_MODEL_ANSWER", "gemini-3.5-flash-lite")

    from google import genai
    from google.genai import types

    try:
        cfg = types.GenerateContentConfig(
            system_instruction=SYSTEM + extra_rule,
            temperature=0.2, max_output_tokens=2048,
            automatic_function_calling={"disable": True})
        client = genai.Client(api_key=key)
        prompt = f"บริบท:\n\n{context}\n\n---\n\nคำถาม: {query}"
        got_any = False
        for chunk in client.models.generate_content_stream(
                model=model, contents=prompt, config=cfg):
            piece = getattr(chunk, "text", None)
            if piece:
                got_any = True
                yield {"type": "delta", "text": piece}
        if not got_any:
            yield {"type": "error", "text": "โมเดลไม่ได้ตอบกลับ"}
        yield {"type": "model_note", "text": model}
    except Exception as exc:  # noqa: BLE001
        yield {"type": "error",
               "text": f"เรียกโมเดลไม่สำเร็จ: {str(exc).splitlines()[0][:120]}"}


def ask_stream(query: str, state=None, use_rerank: bool = True):
    """
    ท่อเต็มแบบไหล — เหมือน pipeline.ask() แต่ทยอยส่งผลลัพธ์ออกมาระหว่างทาง
    ใช้ตรรกะการเลือกเส้นทางและสร้างบริบทชุดเดียวกับ ask() เพื่อไม่ให้สองทางแตกกัน
    """
    from app.agent.pipeline import (ADMISSION_LINKS, SMALLTALK, sql_context,
                                    vector_context)
    from app.router.analyzer import analyze

    # ส่งสัญญาณออกไปก่อนทำอะไรเลย ไม่งั้นผู้ใช้จะเห็นหน้าจอว่างตลอดช่วงที่ router คิด
    # ซึ่งกินเวลาถึง 4 วินาทีเมื่อต้องเรียก LLM
    yield {"type": "status", "text": "กำลังอ่านคำถาม..."}

    t0 = time.time()
    a = analyze(query, state.history() if state else None)
    if state is not None:
        a = state.fill_gaps(a)
        state.remember(a)
    route = a["route"]
    q = a.get("standalone_query") or query
    prog = (a.get("program_filter") or [None])[0]
    t_route = time.time() - t0

    yield {"type": "meta", "route": route, "intent": a.get("intent"),
           "program_filter": a.get("program_filter") or [],
           "standalone_query": q, "route_seconds": round(t_route, 2),
           "decided_by": a.get("decided_by"),
           "state_filled": a.get("state_filled") or []}

    if route == "NO_RETRIEVAL":
        for line in SMALLTALK.split("\n"):
            yield {"type": "delta", "text": line + "\n"}
            time.sleep(0.02)
        yield {"type": "done", "sources": [], "images": [],
               "timing": {"route": t_route, "retrieve": 0.0, "generate": 0.0},
               "notes": ["ตอบทันที ไม่ค้นข้อมูล ไม่เรียกโมเดล"]}
        return

    yield {"type": "status", "text": "กำลังค้นข้อมูล..."}
    t1 = time.time()
    images: list[dict] = []
    notes: list[str] = [f"router: {a.get('decided_by')}"]
    extra_rule = ""

    if route == "SQL":
        ctx, sources, images = sql_context(a)
        if not ctx:
            yield {"type": "status", "text": "ทะเบียนไม่มีข้อมูล กำลังค้นเอกสารแทน..."}
            ctx, sources, note = vector_context(q, prog, use_rerank=use_rerank)
            notes.append(f"SQL ไม่พบ → ถอยไปเส้น VECTOR · {note}")
    elif route == "MULTI":
        subs = a.get("sub_queries") or [q]
        blocks, sources = [], []
        for s in subs[:4]:
            yield {"type": "status", "text": f"กำลังค้น: {s[:48]}"}
            c, sr, _ = vector_context(s, None, top_k=4, use_rerank=use_rerank)
            if c:
                blocks.append(f"### เกี่ยวกับ: {s}\n{c}")
                sources.extend(sr)
        ctx = "\n\n".join(blocks)
        notes.append(f"แตกเป็น {len(subs)} คำถามย่อย")
        extra_rule = "5. เป็นการเทียบหลายหลักสูตร ให้สรุปเป็นตารางเทียบกัน\n"
    elif route == "LIVE_WEB":
        ctx, sources, _ = vector_context(q, prog, top_k=3, use_rerank=False)
        notes.append("ข้อมูลรับสมัครเปลี่ยนทุกปี ระบบยังไม่ได้ต่อข้อมูลสด")
        extra_rule = ("5. ข้อมูลนี้อาจไม่ใช่ปีล่าสุด ให้เตือนผู้ถามทุกครั้ง "
                      f"และแนะนำให้เช็กที่ {ADMISSION_LINKS}\n")
    else:
        if use_rerank:
            yield {"type": "status", "text": "กำลังคัดเอกสารที่ตรงที่สุด..."}
        ctx, sources, note = vector_context(q, prog, use_rerank=use_rerank)
        notes.append(note)

    t_retrieve = time.time() - t1

    if not (ctx or "").strip():
        msg = "ไม่มีข้อมูลส่วนนี้ในระบบครับ ลองติดต่อภาควิชาที่ iote@kmitl.ac.th ดูนะครับ"
        yield {"type": "delta", "text": msg}
        yield {"type": "done", "sources": [], "images": [],
               "timing": {"route": t_route, "retrieve": t_retrieve, "generate": 0.0},
               "notes": notes + ["ไม่พบเอกสารเข้าเกณฑ์"]}
        return

    yield {"type": "status", "text": "กำลังเรียบเรียงคำตอบ..."}
    t2 = time.time()
    for ev in stream_answer(q, ctx, extra_rule):
        if ev["type"] == "model_note":
            notes.append(ev["text"])
        elif ev["type"] == "error":
            notes.append(ev["text"])
            yield {"type": "delta", "text": f"\n\n(ขออภัยครับ {ev['text']})"}
        else:
            yield ev
    t_gen = time.time() - t2

    yield {"type": "done", "sources": sources, "images": images,
           "timing": {"route": round(t_route, 2), "retrieve": round(t_retrieve, 2),
                      "generate": round(t_gen, 2)},
           "notes": notes}

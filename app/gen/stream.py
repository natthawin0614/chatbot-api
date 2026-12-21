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
    "1. ข้อเท็จจริงของภาควิชา (หลักสูตร รายวิชา หน่วยกิต อาจารย์ ค่าใช้จ่าย การรับสมัคร) "
    "ต้องมาจากบริบทเท่านั้น ห้ามเดา\n"
    "2. ถ้าบริบทตอบได้บางส่วน ให้ตอบส่วนที่มีก่อน แล้วบอกสั้น ๆ ว่าส่วนไหนไม่มีข้อมูล "
    "ห้ามตอบว่า \"ไม่มีข้อมูล\" ทั้งหมดถ้ายังมีบางส่วนใช้ได้ (บอกเฉพาะส่วนที่ผู้ใช้ถามจริง ไม่ต้องไล่ว่าเรื่องอื่นไม่มีข้อมูล) "
    "ถ้าไม่มีเลยจริง ๆ ให้บอกตรง ๆ แล้วแนะนำติดต่อ iote@kmitl.ac.th\n"
    "3. อธิบายความรู้ทั่วไปประกอบได้ (เช่น IoT คืออะไร งานสาย embedded ทำอะไร) "
    "เพื่อให้นักเรียนเข้าใจ แต่ห้ามแต่งข้อเท็จจริงของภาควิชาจากความรู้ทั่วไป\n"
    "4. ถ้าถูกขอให้เทียบกับสาขาอื่นที่บริบทไม่มี (เช่น วิศวะคอม, IT, วิทยาการคอมพิวเตอร์, EE) "
    "ห้ามตอบว่าไม่มีข้อมูล ให้ใช้ความรู้ทั่วไปเล่าลักษณะของสาขานั้นแบบภาพรวม "
    "(บอกด้วยว่ารายละเอียดแต่ละมหาวิทยาลัยต่างกัน) แล้วเทียบให้เห็นว่าหลักสูตรเราต่างและเด่นตรงไหน "
    "ตามข้อมูลในบริบท ห้ามพูดให้สาขาอื่นดูแย่ และห้ามอ้างตัวเลขของที่อื่น "
    "(กรณีนี้ห้ามขึ้นต้นว่า \"ระบบไม่มีข้อมูลของที่อื่น\" เพราะตอบจากความรู้ทั่วไปได้)\n"
    "   ถ้าถูกถามตัวเลขของมหาวิทยาลัย/คณะอื่นโดยตรง (คะแนนสอบเข้า ค่าเทอม จำนวนรับ) "
    "ให้บอกประโยคแรกเลยว่าระบบไม่มีข้อมูลของที่อื่น แนะนำให้ดูที่เว็บของที่นั้นหรือ mytcas.com "
    "แล้วค่อยเล่าเรื่องภาควิชาเราสั้น ๆ ได้ (ไม่ต้องอธิบายว่าสาขานั้นเรียนอะไร เพราะเขาไม่ได้ถาม)\n"
    "5. น้ำเสียงแบบรุ่นพี่แนะนำรุ่นน้อง: ถ้าผู้ถามถามภาพรวม/จุดเด่นของหลักสูตร ชูจุดเด่นที่มีในบริบทให้ชัด "
    "(เช่น ได้ทั้งฮาร์ดแวร์ ซอฟต์แวร์ เครือข่ายและข้อมูล, แล็บ, สหกิจ/ไปต่างประเทศ, ควบ 2 ปริญญา) "
    "แต่ถ้าถามข้อมูลเฉพาะเรื่อง (ตัวเลข อีเมล ที่ตั้ง วิชา) ไม่ต้องแทรกคำโปรโมต "
    "— จุดเด่นต้องมาจากบริบทจริง ห้ามโฆษณาเกินจริง\n"
    "6. ตัวเลขทุกตัวต้องมาจากบริบท ถ้าบริบทบอกว่าวิชาในกลุ่มตัวเลือกนับครั้งเดียว ห้ามบวกซ้ำ "
    "ถ้าตัวเลขในเอกสารขัดกับ \"ข้อมูลทางการจากทะเบียน\" ให้เชื่อทะเบียน "
    "และห้ามเอาตัวเลขจากเอกสารที่ติดป้าย (ฉบับเก่า) มาตอบเป็นของหลักสูตรปัจจุบัน "
    "แต่ถ้าผู้ถามถามถึงฉบับเก่านั้นเอง (เช่น เทียบ 2565 กับ 2569) ให้ใช้ตัวเลขของฉบับเก่าตอบได้\n"
    "7. ตอบภาษาไทย กระชับ เป็นกันเอง ลงท้ายครับ ไม่ต้องเกริ่นนำ เลือกรูปแบบตามคำตอบ:\n"
    "   - คำตอบเดียวสั้น ๆ (ตัวเลข อีเมล ที่ตั้ง) → 1-2 ประโยค ไม่ต้องทำรายการ "
    "(แต่ถ้ามีกฎข้อ 9 เรื่องข้อมูลสด mytcas ต้องบอกปี TCAS ปีการศึกษา วันที่ดึง และลิงก์ครบเสมอ แม้ตอบสั้น)\n"
    "   - ขอคำแนะนำ/ความเห็น (ไหวไหม ควรเลือกอะไร) → ประโยคแรกตอบตรงคำถามก่อน (ห้ามรับประกัน เช่น \"ไหวแน่นอน\") "
    "แล้วค่อยให้เหตุผล รายละเอียด และวิธีเตรียมตัว\n"
    "   - หลายข้อ/หลายขั้นตอน/เงื่อนไข/ข้อดีข้อเสีย/อาชีพ → บูลเล็ต (-) ข้อละบรรทัด สั้น ๆ\n"
    "   - รายชื่อวิชา (รหัส ชื่อ หน่วยกิต) หรือข้อมูลเทียบกันเป็นช่อง → ตาราง Markdown เสมอ "
    "ห้ามใส่ <br> หรือ HTML ในตาราง ถ้าช่องตารางช่องหนึ่งมีหลายรายการให้คั่นด้วย \" · \" (ใช้เฉพาะในช่องตาราง ไม่ต้องใส่ท้ายบูลเล็ต)\n"
    "   - ใส่อิโมจิได้ไม่เกิน 2 ตัวต่อคำตอบ (เช่น ประโยคปิดท้าย) ห้ามใส่ในตารางหรือติดกับตัวเลข · กฎรูปแบบข้อนี้ไม่เปลี่ยนเนื้อหาที่กฎข้ออื่นสั่ง\n"
    # ผล judge 14 ธ.ค.: helpful ได้ครึ่งเดียว 13 ข้อเพราะแถมเรื่องที่ไม่ได้ถาม (handoff P1 ข้อ 6)
    "8. ตอบเฉพาะสิ่งที่ถาม: ผู้ถามระบุหลักสูตรไหน ตอบเฉพาะหลักสูตรนั้น ไม่ต้องไล่ข้อมูลหลักสูตรอื่น "
    "· ไม่แถมรายละเอียดที่ไม่ได้ถาม (เช่น ถามอีเมลอาจารย์ ไม่ต้องเล่าความเชี่ยวชาญ ถามค่าเทอม ไม่ต้องเล่าจำนวนรับ) "
    "· ปิดท้ายชวนถามต่อได้ไม่เกิน 1 ประโยค\n"
)


def stream_answer(query: str, context: str, extra_rule: str = "",
                  system_override: str | None = None):
    """คืนข้อความทีละชิ้นจากโมเดล — yield dict {"type": "delta"|"model_note"|"error"}"""
    from app.llm import (AI_BUSY, answer_client, first_text_limit,
                         mark_failed, order_models, stream_chunks)
    client, types = answer_client()
    if client is None:
        yield {"type": "error", "text": "ไม่พบ GEMINI_API_KEY"}
        return
    primary = os.getenv("GEMINI_MODEL_ANSWER", "gemini-3.5-flash-lite")
    # โมเดลสำรองเมื่อตัวหลักตอบ 503 (Google แน่น) — โควตาแยกกันตามโมเดล จึงมักยังว่างอยู่
    backup = os.getenv("GEMINI_MODEL_FALLBACK", "gemini-3.1-flash-lite")
    models = order_models([primary] + ([backup] if backup and backup != primary else []))

    cfg = types.GenerateContentConfig(
        system_instruction=system_override or (SYSTEM + extra_rule),
        temperature=0.2, max_output_tokens=4096,
        automatic_function_calling={"disable": True})
    prompt = f"บริบท:\n\n{context}\n\n---\n\nคำถาม: {query}"

    last_err = ""
    for i, model in enumerate(models):
        got_any = False
        try:
            for chunk in stream_chunks(
                    lambda m=model: client.models.generate_content_stream(model=m, contents=prompt, config=cfg),
                    first_text_limit(model, model != primary)):
                piece = getattr(chunk, "text", None)
                if piece:
                    got_any = True
                    yield {"type": "delta", "text": piece}
            if not got_any:
                raise RuntimeError("โมเดลตอบกลับมาว่างเปล่า")   # ให้โมเดลถัดไปลองแทน
            why = f"ตัวหลักล้ม: {last_err}" if i else "ข้ามตัวหลักที่เพิ่งเงียบไป"
            yield {"type": "model_note", "text": model if model == primary else f"{model} (สำรอง — {why})"}
            return
        except Exception as exc:  # noqa: BLE001
            mark_failed(model, exc)
            last_err = (str(exc).splitlines() or [type(exc).__name__])[0][:80]
            if got_any:
                if i + 1 < len(models):
                    # ล้มกลางคำตอบ — สั่งให้ผู้รับล้างข้อความที่ส่งไปแล้ว แล้วให้โมเดลสำรองเขียนใหม่ทั้งหมด
                    # (ต่อท้ายข้อความครึ่งเดียวของอีกโมเดลไม่ได้ ประโยคจะไม่ต่อกัน)
                    yield {"type": "reset"}
                    yield {"type": "model_note", "text": f"{model} ล้มกลางทาง: {last_err} → เขียนใหม่ด้วยตัวสำรอง"}
                    time.sleep(0.5)
                    continue
                yield {"type": "error", "text": "คำตอบขาดช่วงเพราะเซิร์ฟเวอร์ AI ของ Google "
                                                "ไม่ว่างชั่วคราว ลองถามใหม่อีกครั้งได้ครับ"}
                yield {"type": "model_note", "text": f"{model} ล้มกลางทาง: {last_err}"}
                return
            if i + 1 < len(models):
                time.sleep(0.5)
                continue
    yield {"type": "error", "text": AI_BUSY, "no_answer": True}
    yield {"type": "model_note", "text": f"ทุกโมเดลล้ม: {last_err}"}


def ask_stream(query: str, state=None, use_rerank: bool = True):
    """
    ท่อเต็มแบบไหล — เหมือน pipeline.ask() แต่ทยอยส่งผลลัพธ์ออกมาระหว่างทาง
    ใช้ตรรกะการเลือกเส้นทางและสร้างบริบทชุดเดียวกับ ask() เพื่อไม่ให้สองทางแตกกัน
    """
    from app.agent.pipeline import (ADMISSION_LINKS,
                                    SMALLTALK_SYSTEM, NO_DOCS_CONTEXT, canned_no_data, missing_codes_msg, has_live, facts_context, live_rule_for, multi_context, multi_programs,
                                    asked_facts, full_plan_rule,
                                    program_facts, table_facts, live_with_docs,
                                    smalltalk_plan, sql_context, vector_context)
    from app.agent.clarify import plan_route
    from app.llm import AI_BUSY

    # ส่งสัญญาณออกไปก่อนทำอะไรเลย ไม่งั้นผู้ใช้จะเห็นหน้าจอว่างตลอดช่วงที่ router คิด
    # ซึ่งกินเวลาถึง 4 วินาทีเมื่อต้องเรียก LLM
    yield {"type": "status", "text": "กำลังอ่านคำถาม..."}

    t0 = time.time()
    a = plan_route(query, state)
    route = a["route"]
    q = a.get("standalone_query") or query
    prog = (a.get("program_filter") or [None])[0]
    t_route = time.time() - t0

    yield {"type": "meta", "route": route, "intent": a.get("intent"),
           "program_filter": a.get("program_filter") or [],
           "standalone_query": q, "route_seconds": round(t_route, 2),
           "decided_by": a.get("decided_by"),
           "state_filled": a.get("state_filled") or []}

    if route == "CLARIFY":
        # ส่งคำถามเป็น delta ด้วย เพื่อให้ถูกบันทึกลงประวัติ router รอบหน้าจะได้เห็นว่าเราถามอะไรไป
        yield {"type": "delta", "text": a["clarify_question"]}
        yield {"type": "clarify", "options": a.get("clarify_options") or []}
        yield {"type": "done", "sources": [], "images": [],
               "timing": {"route": round(t_route, 2), "retrieve": 0.0, "generate": 0.0},
               "notes": [f"router: {a.get('decided_by')}"]}
        return

    if route == "NO_RETRIEVAL":
        canned, convo = smalltalk_plan(a, state)
        t2 = time.time()
        notes = [f"router: {a.get('decided_by')}"]
        if canned:
            # ทักทายธรรมดา — ข้อความสำเร็จรูป ไม่เสียโควตา
            for line in canned.split("\n"):
                yield {"type": "delta", "text": line + "\n"}
                time.sleep(0.02)
            notes.append("ทักทาย — ตอบทันที ไม่เรียกโมเดล")
        else:
            # ด่า / ถามนอกเรื่อง / คุยเล่น — ให้ LLM ตอบให้เข้ากับสถานการณ์ โดยไม่ค้นเอกสาร
            got_text = False
            for ev in stream_answer(query, convo, system_override=SMALLTALK_SYSTEM):
                if ev["type"] == "delta":
                    got_text = True
                    yield ev
                elif ev["type"] == "reset":
                    got_text = False
                    yield ev
                else:
                    notes.append(ev["text"])
            if not got_text:
                yield {"type": "delta", "text": AI_BUSY}
        yield {"type": "done", "sources": [], "images": [],
               "timing": {"route": round(t_route, 2), "retrieve": 0.0,
                          "generate": round(time.time() - t2, 2)},
               "notes": notes}
        return

    yield {"type": "status", "text": "กำลังค้นข้อมูล..."}
    t1 = time.time()
    images: list[dict] = []
    notes: list[str] = [f"router: {a.get('decided_by')}"]
    extra_rule = ""

    if route == "SQL":
        ctx, sources, images = sql_context(a)
        if not ctx and missing_codes_msg(a):
            yield {"type": "delta", "text": missing_codes_msg(a)}
            yield {"type": "done", "sources": [], "images": [],
                   "timing": {"route": t_route, "retrieve": time.time() - t1, "generate": 0.0},
                   "notes": notes + ["ไม่พบรหัสวิชาในทะเบียน"]}
            return
        if not ctx:
            yield {"type": "status", "text": "ทะเบียนไม่มีข้อมูล กำลังค้นเอกสารแทน..."}
            ctx, sources, note = vector_context(q, prog, use_rerank=use_rerank)
            notes.append(f"SQL ไม่พบ → ถอยไปเส้น VECTOR · {note}")
    elif route == "MULTI":
        subs = a.get("sub_queries") or [q]
        yield {"type": "status", "text": f"กำลังค้นข้อมูล {min(len(subs), 4)} เรื่องพร้อมกัน..."}
        blocks, sources = multi_context(subs, use_rerank)
        facts, fsrc = program_facts(multi_programs(a, q, subs))
        if facts:
            blocks.insert(0, facts)
            sources = fsrc + sources
        fees, feesrc = asked_facts(a, q)
        if fees:
            blocks.insert(0, fees)
            sources = feesrc + sources
        ctx = "\n\n".join(blocks)
        notes.append(f"แตกเป็น {len(subs)} คำถามย่อย")
        # เส้นนี้ใช้ทั้งคำถามเทียบหลักสูตร และคำถามหลายเรื่องในข้อความเดียว — เดิมสั่ง "เป็นการเทียบ" เสมอ
        # คำถามสองเรื่องที่ไม่ได้เทียบอะไรจึงถูกบังคับให้ตอบเป็นตารางเทียบ
        extra_rule = ("10. ถ้าเป็นการเทียบหลายหลักสูตร ให้สรุปเป็นตารางเทียบกัน\n"
                      "11. ถ้าผู้ใช้ถามหลายคำถาม ให้ตอบครบทุกข้อ แยกเป็นหัวข้อตามลำดับที่ถาม\n")
    elif route == "LIVE_WEB" and has_live((live := facts_context(a.get("program_filter") or [],
                                                                 ["fee", "admission", "dates"]))[0]):
        # ข้อมูลสดจาก mytcas (จำนวนรับ/โครงการ/เกณฑ์คะแนน ปีล่าสุด) — ดู app/retrieve/mytcas.py
        ctx, sources = live_with_docs(*live, q, prog)
        notes.append("ใช้ข้อมูลสดจาก mytcas + เอกสารภาควิชา")
    elif route == "LIVE_WEB":
        ctx, sources, _ = vector_context(q, prog, top_k=3, use_rerank=False)
        notes.append("ข้อมูลรับสมัครเปลี่ยนทุกปี ระบบยังไม่ได้ต่อข้อมูลสด")
        extra_rule = ("10. ข้อมูลนี้อาจไม่ใช่ปีล่าสุด ให้เตือนผู้ถามทุกครั้ง "
                      f"และแนะนำให้เช็กที่ {ADMISSION_LINKS}\n")
    else:
        if use_rerank:
            yield {"type": "status", "text": "กำลังคัดเอกสารที่ตรงที่สุด..."}
        ctx, sources, note = vector_context(q, prog, use_rerank=use_rerank)
        notes.append(note)
        # router เลือกเส้นไม่คงที่ — แนบตัวเลขจากทะเบียนด้วยเมื่อถามเจาะจงวิชา/หลักสูตร (ดู table_facts)
        facts, fsrc = table_facts(a, q)
        if facts:
            ctx, sources = facts + "\n\n" + ctx, fsrc + sources
            notes.append("แนบข้อมูลทะเบียนเสริม")
        fees, feesrc = asked_facts(a, q)
        if fees:
            ctx, sources = fees + "\n\n" + ctx, feesrc + sources
            notes.append("แนบค่าเทอม/จำนวนรับ")

    t_retrieve = time.time() - t1

    if not (ctx or "").strip() and not canned_no_data(q):
        # คำถามเทียบสาขา/ความรู้ทั่วไป — ให้ LLM ตอบต่อ (ดู canned_no_data)
        ctx = NO_DOCS_CONTEXT
        notes.append("ไม่พบเอกสาร → ให้ LLM ตอบด้วยความรู้ทั่วไป")
    if not (ctx or "").strip():
        msg = "ไม่มีข้อมูลส่วนนี้ในระบบครับ ลองติดต่อภาควิชาที่ iote@kmitl.ac.th ดูนะครับ"
        yield {"type": "delta", "text": msg}
        yield {"type": "done", "sources": [], "images": [],
               "timing": {"route": t_route, "retrieve": t_retrieve, "generate": 0.0},
               "notes": notes + ["ไม่พบเอกสารเข้าเกณฑ์"]}
        return

    yield {"type": "status", "text": "กำลังเรียบเรียงคำตอบ..."}
    t2 = time.time()
    extra_rule += live_rule_for(ctx) + full_plan_rule(a)
    for ev in stream_answer(q, ctx, extra_rule):
        if ev["type"] == "model_note":
            notes.append(ev["text"])
        elif ev["type"] == "error":
            notes.append(ev["text"])
            # ยังไม่มีคำตอบเลย → แสดงข้อความเต็ม · มีบางส่วนแล้ว → ต่อท้ายว่าขาดช่วง
            yield {"type": "delta", "text": ev["text"] if ev.get("no_answer") else f"\n\n(ขออภัยครับ {ev['text']})"}
        else:
            yield ev
    t_gen = time.time() - t2

    yield {"type": "done", "sources": sources, "images": images,
           "timing": {"route": round(t_route, 2), "retrieve": round(t_retrieve, 2),
                      "generate": round(t_gen, 2)},
           "notes": notes}

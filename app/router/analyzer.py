"""
วิเคราะห์คำถามด้วย LLM แล้วเลือกเส้นทาง — แทนที่ตัวจำแนก intent แบบเดิม

ระบบเดิมแยกงานนี้เป็น 3 ชิ้นที่ต่างคนต่างทำ:
  1. classify_intent()  เทียบ cosine กับตัวอย่าง 15 ประโยค แล้วตัดที่ 0.67 (เลขที่จูนด้วยมือ)
  2. _detect_scope()    ใช้ keyword list ซึ่งรองรับแค่ 2 หลักสูตร ทั้งที่ตอนนี้มี 6
  3. เขียนคำถามใหม่     ไม่มีเลย ทำให้ถามต่อว่า "แล้วอีกหลักสูตรล่ะ" พังทันที

ที่นี่ยุบเป็นการเรียก Flash-Lite ครั้งเดียวที่บังคับ JSON schema
ได้ทั้งเส้นทาง หลักสูตรที่เกี่ยว เอนทิตี และคำถามที่เขียนใหม่ให้อ่านรู้เรื่องเดี่ยว ๆ
ราคาราว 0.004 บาทต่อคำถาม

ใช้ทดสอบ: python -m app.router.analyzer "คำถาม"
"""
from __future__ import annotations

import json
import re
import os
import sqlite3
import sys
import time
from functools import lru_cache
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "store" / "iote.db"
MAX_HISTORY = 3      # ยาวกว่านี้คุณภาพการเขียนคำถามใหม่จะแย่ลง ไม่ใช่ดีขึ้น

ROUTES = ["NO_RETRIEVAL", "SQL", "VECTOR", "MULTI", "LIVE_WEB", "CLARIFY"]
INTENTS = ["course", "program", "admission", "people", "facility", "career", "smalltalk"]

SCHEMA = {
    "type": "object",
    "properties": {
        "standalone_query": {"type": "string"},
        "route": {"type": "string", "enum": ROUTES},
        "intent": {"type": "string", "enum": INTENTS},
        "program_filter": {"type": "array", "items": {"type": "string"}},
        "entities": {
            "type": "object",
            "properties": {
                "course_codes": {"type": "array", "items": {"type": "string"}},
                "course_names": {"type": "array", "items": {"type": "string"},
                                 "description": "ชื่อวิชาที่คำถามเอ่ยถึง ถ้าไม่มีรหัสวิชา"},
                "person_names": {"type": "array", "items": {"type": "string"}},
                "semester": {"type": "string"},
                "plan": {"type": "string", "description": "PROJECT หรือ CO-OP ถ้าคำถามระบุแผนการเรียน"},
            },
        },
        "needs_image": {"type": "boolean"},
        "sub_queries": {"type": "array", "items": {"type": "string"}},
        "clarify_question": {"type": "string"},
        "clarify_options": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "number"},
        # ไม่ขอ "reason" แล้ว — ไม่มีโค้ดไหนใช้ แต่ทำให้โมเดลเขียนยาวขึ้นราว 40%
    },
    "required": ["standalone_query", "route", "intent", "program_filter", "confidence"],
}

INSTRUCTION = """คุณคือตัวจัดเส้นทางคำถามของแชตบอตภาควิชาวิศวกรรมไอโอทีและสารสนเทศ สจล.
หน้าที่คุณคือ "เลือกวิธีหาคำตอบ" ไม่ใช่ตอบคำถาม

เส้นทางที่เลือกได้:
- NO_RETRIEVAL : ทักทาย ขอบคุณ ถามว่าบอตคือใคร คำหยาบ/ด่า ชวนคุยเล่น
                 และคำถามนอกขอบเขตที่เอกสารภาควิชาไม่มีทางตอบได้ (เช่น เรื่องส่วนตัว ผมกี่เส้น)
                 (ถ้าขอดูรูป/หน้าตาอาจารย์ ไม่ใช่นอกขอบเขต เพราะระบบมีรูปอาจารย์ — ให้ไป SQL)
                 — ไม่ต้องค้นอะไร
- SQL          : ถามข้อมูลที่อยู่ในทะเบียน เช่น รหัสวิชา ชื่อวิชา หน่วยกิต วิชาในภาคเรียนหนึ่ง
                 อีเมล/ตำแหน่ง/ความเชี่ยวชาญของอาจารย์ หน่วยกิตรวมของหลักสูตร
                 รายชื่ออาจารย์ทั้งหมด (intent=people และ person_names ว่าง)
                 ถามถึงอาจารย์คนใดคนหนึ่ง รวมถึงขอดูรูป/หน้าตา (intent=people, needs_image=true)
                 ถามวิชาด้วยชื่อแทนรหัส เช่น "วิชา IoT Lab เรียนเทอมไหน" → ใส่ entities.course_names
- VECTOR       : ถามเนื้อความบรรยาย เช่น จุดเด่นหลักสูตร จบไปทำงานอะไร ปรัชญา คุณสมบัติผู้สมัคร
- MULTI        : ต้องเทียบหลายหลักสูตร หรือมีหลายคำถามในประโยคเดียว — ให้แตกเป็น sub_queries
                 คำถามเชิงเทียบ ("ต่างกันยังไง" "ต่างจาก...ยังไง" "อันไหนดีกว่า" "เทียบ") ต้องเป็น MULTI เสมอ
                 และต้องมี sub_queries อย่างน้อยหนึ่งข้อต่อแต่ละฝั่งที่เทียบ
                 ถ้าพูดถึงหลักสูตร "ปกติ" ให้หมายถึง ป.ตรี วิศวกรรมระบบไอโอทีและสารสนเทศ 2569
                 ตัวอย่าง "หลักสูตรควบ 2 ปริญญาต่างจากปกติยังไง" → sub_queries =
                 ["โครงสร้างหลักสูตร หน่วยกิต และจุดเด่นของหลักสูตรควบ 2 ปริญญา ไอโอที+ฟิสิกส์",
                  "โครงสร้างหลักสูตร หน่วยกิต และจุดเด่นของหลักสูตรวิศวกรรมระบบไอโอทีและสารสนเทศ 2569"]
- LIVE_WEB     : ข้อมูลที่เปลี่ยนทุกปีและไม่อยู่ในเอกสารเรา เช่น รอบ TCAS ปีนี้ จำนวนรับปีนี้
- CLARIFY      : ถามกลับ ใช้เฉพาะเมื่อคำถามกำกวมจนถ้าเดาแล้วมีโอกาสตอบผิดสูง
                 และประวัติการสนทนาก็ช่วยตัดสินไม่ได้ เช่น ถามหน่วยกิต/วิชาในเทอมแต่ไม่บอกหลักสูตร
                 หรือชื่ออาจารย์ที่ตรงได้หลายคน
                 ให้ใส่ clarify_question (ถามสั้น ๆ เป็นกันเอง) และ clarify_options 2-5 ข้อ ข้อละไม่กี่คำ
                 ห้ามใช้กับคำถามกว้างที่ตอบรวมได้ เช่น "จบไปทำงานอะไร" "ภาควิชาอยู่ที่ไหน"
                 "ต้องฝึกงานไหม" "เลขไม่เก่งเรียนไหวไหม" "เงินเดือนเท่าไหร่"
                 ห้ามถามเรื่องรูปแบบเทอม: "1/2" หรือ "เทอม 1/2" หมายถึง ปี 1 ภาคเรียนที่ 2 เสมอ
                 บอตเป็นผู้ชาย ลงท้ายด้วย "ครับ" เท่านั้น

หลักสูตรที่มีในระบบ (ใส่รหัสนี้ใน program_filter ถ้าคำถามเจาะจง ถ้าไม่เจาะจงให้เป็น []):
{programs}

กฎการเขียน standalone_query:
- ถ้าคำถามอ้างถึงบทสนทนาก่อนหน้า เช่น "แล้วอีกหลักสูตรล่ะ" "ของปี 2 ล่ะ" "อันนั้นกี่หน่วยกิต"
  ให้เขียนใหม่ให้สมบูรณ์ในตัวเอง โดยเติมสิ่งที่อ้างถึงจากประวัติการสนทนา
- ถ้าคำถามสมบูรณ์อยู่แล้ว ให้คัดลอกมาตรง ๆ ห้ามแต่งเติม
  การเขียนใหม่ทุกครั้งโดยไม่จำเป็นจะทำให้คำถามที่ดีอยู่แล้วเพี้ยน

ถ้าขอดูแผนการเรียนทั้งหลักสูตร (ตลอด 4 ปี / ทุกเทอม / วิชาทั้งหมดที่ต้องเรียน)
ให้เลือก SQL และใส่ entities.semester = "ALL" — ทะเบียนมีรายวิชาครบทุกภาคเรียน
ห้ามเลือก VECTOR เพราะเอกสารบรรยายไม่มีตารางรายวิชาครบทุกเทอม

ถ้าคำถามเอ่ยถึงแผนการเรียน (แผนโปรเจกต์ / แผนสหกิจ-ต่างประเทศ) ให้ใส่ entities.plan
เป็น "PROJECT" หรือ "CO-OP" — สำคัญมากเพราะสองแผนมีหน่วยกิตคนละแบบ

อาจารย์และบุคลากรที่มีในทะเบียน (ชื่อ · ตำแหน่ง):
{people}
- entities.person_names ต้องเป็นชื่อจากรายการนี้เท่านั้น (ไม่ต้องใส่คำนำหน้า เช่น "พิกุลแก้ว ตังติสานนท์")
  ผู้ใช้มักพิมพ์ผิด/พิมพ์แค่ชื่อต้น/ภาษาพูด เช่น "อ.พิกุนแก้ว" "อาจารย์ปิติเขด" ให้แก้เป็นชื่อในรายการที่ใกล้ที่สุด
- ถ้าถามตามตำแหน่ง ("หัวหน้าภาค" "ประธานหลักสูตร") ให้ดูจากตำแหน่งในรายการ แล้วใส่ชื่อคนนั้น
  (หัวหน้าภาคฟิสิกส์ไม่ใช่หัวหน้าภาคนี้)
- ถ้าชื่อที่พิมพ์ใกล้หลายคนพอ ๆ กัน ให้เลือก CLARIFY พร้อมตัวเลือกเป็นชื่อเต็ม
- ถ้าไม่ใกล้ใครเลย ให้ person_names ว่าง ห้ามเดาคนที่ไม่ใกล้

needs_image = true เมื่อการตอบด้วยรูปจะดีกว่าข้อความ เช่น ถามแผนการเรียนตลอดหลักสูตร
หรือถามถึงอาจารย์คนหนึ่งโดยเฉพาะ"""


@lru_cache(maxsize=1)
def program_list() -> str:
    if not DB_PATH.exists():
        return "(ยังไม่มีฐานข้อมูล)"
    con = sqlite3.connect(DB_PATH)
    try:
        rows = con.execute("SELECT program_id, name, total_credits FROM programs ORDER BY program_id").fetchall()
    finally:
        con.close()
    return "\n".join(
        f"  - {pid} : {name}" + (f" ({cr} หน่วยกิต)" if cr else "")
        for pid, name, cr in rows)


@lru_cache(maxsize=1)
def program_ids() -> frozenset[str]:
    """รหัสหลักสูตรที่มีจริงในทะเบียน — ใช้กรองรหัสที่ LLM แต่งขึ้นเอง"""
    if not DB_PATH.exists():
        return frozenset()
    con = sqlite3.connect(DB_PATH)
    try:
        return frozenset(r[0] for r in con.execute("SELECT program_id FROM programs"))
    finally:
        con.close()


@lru_cache(maxsize=1)
def people_list() -> str:
    """
    รายชื่อในทะเบียนให้ router ดู (entity linking) — เดิม router ไม่รู้ว่าทะเบียนมีใครบ้าง
    ผู้ใช้พิมพ์ชื่อผิดนิดเดียว ("พิกุนแก้ว") ก็ส่งชื่อผิดไปค้น SQL แล้วไม่เจอ
    ~50 บรรทัด ราว 1,500 token คงที่ทุกครั้ง (Gemini แคช system prompt ที่ซ้ำให้เอง)
    """
    if not DB_PATH.exists():
        return "(ยังไม่มีฐานข้อมูล)"
    con = sqlite3.connect(DB_PATH)
    try:
        rows = con.execute("SELECT name_th, title FROM people ORDER BY name_th").fetchall()
    finally:
        con.close()
    strip = re.compile(r"^((นางสาว|น\.ส|ศ|รศ|ผศ|อ|ดร|นาย|นาง)\.?\s*)+")
    return "\n".join(f"  - {strip.sub('', n or '').strip()}" + (f" · {t}" if t else "")
                     for n, t in rows)


def _client():
    from app.llm import fast_client
    return fast_client()


def analyze(query: str, history: list[dict] | None = None,
            model: str | None = None) -> dict:
    """
    history: [{"role": "user"|"assistant", "text": "..."}] เรียงเก่า→ใหม่
    คืน dict ตาม SCHEMA เสมอ ถ้าเรียก LLM ไม่ได้จะถอยไปเส้น VECTOR ซึ่งปลอดภัยที่สุด
    """
    from app.router.fastpath import route as fast_route

    # คำถามที่อ้างถึงบทสนทนาก่อนหน้าต้องให้ LLM เขียนใหม่ ใช้กฎตัดสินเองไม่ได้
    # แต่ถ้าคำถามสมบูรณ์ในตัวเอง ก็ใช้ fast path ได้แม้จะอยู่กลางบทสนทนา
    # "ละ" ต้องไม่ใช่ส่วนของ "และ" — ไม่งั้นชื่อ "วิศวกรรมคอมพิวเตอร์และไอโอที" ถูกนับว่าอ้างประวัติ
    # แล้วหลุดจาก fast path ไปให้ LLM ตัดสิน (ถามหน่วยกิตหลักสูตรต่อเนื่องเลยไปเส้นค้นข้อความ)
    context_dependent = bool(re.search(
        r"(แล้ว|ล่ะ|(?<!แ)ละ|อันนั้น|อันนี้|ตัวนั้น|เมื่อกี้|ข้างบน|ที่บอก|อีกอัน|ของนั้น)", query))
    quick = fast_route(query)
    if quick and not (history and context_dependent):
        quick.setdefault("sub_queries", [])
        quick.setdefault("reason", quick.get("decided_by", ""))
        return quick

    client, types = _client()
    if client is None:
        return {"standalone_query": query, "route": "VECTOR", "intent": "program",
                "program_filter": [], "entities": {}, "needs_image": False,
                "sub_queries": [], "confidence": 0.3,
                "decided_by": "ไม่มี API key — ถอยไปเส้น VECTOR"}

    model_override = model
    model = model or os.getenv("GEMINI_MODEL_ROUTER", "gemini-3.5-flash-lite")
    convo = ""
    if history:
        recent = history[-MAX_HISTORY * 2:]
        convo = "ประวัติการสนทนาล่าสุด:\n" + "\n".join(
            f"  {'ผู้ใช้' if h['role'] == 'user' else 'บอต'}: {h['text'][:200]}" for h in recent) + "\n\n"

    cfg = types.GenerateContentConfig(
        system_instruction=INSTRUCTION.format(programs=program_list(), people=people_list()),
        temperature=0.0, max_output_tokens=600,
        response_mime_type="application/json", response_schema=SCHEMA,
        automatic_function_calling={"disable": True},
    )
    # แนบวิชาที่ความหมายใกล้คำถาม (ค้นบนเครื่อง ~0.15 วิ) — ใส่ใน contents ไม่ใช่ system prompt
    # เพื่อให้ system prompt คงที่ทุกครั้ง Gemini จะได้แคชไว้
    from app.retrieve.course_match import router_hint
    contents = f"{convo}{router_hint(query)}คำถามล่าสุด: {query}"
    try:
        if model_override:
            resp = client.models.generate_content(model=model, contents=contents, config=cfg)
        else:
            # ติดโควตา (429) หรือ Google แน่น (503) → เปลี่ยนไปโมเดลสำรองทันที ไม่ต้องรอแล้วลองซ้ำ
            from app.llm import generate_fast
            resp, model = generate_fast(contents, cfg)
        data = json.loads(resp.text)
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        return {"standalone_query": query, "route": "VECTOR", "intent": "program",
                "program_filter": [], "entities": {}, "needs_image": False,
                "sub_queries": [], "confidence": 0.3,
                "decided_by": f"router ล้มเหลว ({msg.splitlines()[0][:60]}) — ถอยไป VECTOR"}

    # LLM อาจแต่งรหัสหลักสูตรที่ไม่มีจริง (หรือถูกผู้ใช้หลอกให้ใส่ข้อความแปลก ๆ) — เก็บเฉพาะรหัสในทะเบียน
    known = program_ids()
    if known:
        data["program_filter"] = [p for p in data.get("program_filter") or [] if p in known]
    data.setdefault("entities", {})
    data.setdefault("sub_queries", [])
    data.setdefault("needs_image", False)
    data["decided_by"] = f"llm:{model}"
    return data


def main() -> None:
    if len(sys.argv) < 2:
        tests = [
            "จบไปทำงานอะไรได้บ้าง",
            "หลักสูตร 2569 กับหลักสูตรควบ 2 ปริญญา ต่างกันยังไง",
            "TCAS ปีนี้เปิดรอบไหนบ้าง",
            "อยากดูแผนการเรียนตลอด 4 ปี",
            "ป.โท ต้องทำวิทยานิพนธ์ไหม",
        ]
    else:
        tests = [sys.argv[1]]

    for q in tests:
        r = analyze(q)
        print(f"\n❓ {q}")
        print(f"   เส้นทาง : {r['route']}  ·  intent: {r['intent']}  ·  มั่นใจ {r['confidence']}")
        print(f"   หลักสูตร: {r['program_filter'] or '(ไม่เจาะจง)'}")
        if r["standalone_query"] != q:
            print(f"   เขียนใหม่: {r['standalone_query']}")
        if r.get("sub_queries"):
            for s in r["sub_queries"]:
                print(f"     ↳ {s}")
        if r.get("needs_image"):
            print("   ต้องส่งรูปประกอบ")
        print(f"   ตัดสินโดย: {r['decided_by']}")


if __name__ == "__main__":
    main()

"""
ตัดสินเส้นทาง + จำบริบท + ถามกลับ — จุดเดียวที่ทั้ง ask() และ ask_stream() เรียกใช้

ไม่ระบุหลักสูตร (แก้ 13 ธ.ค. 2569):
  เดิมถามกลับทุกครั้งว่า "หลักสูตรไหน" แต่ผู้ใช้หลักคือนักเรียน ม.ปลาย ที่ยังไม่รู้ว่ามีกี่หลักสูตร
  และข้อความถามกลับยังใช้ของเรื่องอาชีพกับทุกคำถาม (ถามฝึกงานก็ได้ "อาชีพของหลักสูตรไหน")
  ตอนนี้จึงตอบเลย:
  * ข้อมูลทะเบียน (หน่วยกิต วิชาในเทอม) → ใช้หลักสูตรปกติ ป.ตรี IoT 2569 แล้วบอกในคำตอบว่ามีหลักสูตรอื่นด้วย
  * อาชีพ/เรื่องบรรยาย → ค้นภาพรวมทุกหลักสูตร (เอกสารบรรยายไม่มีของ 2569 ถ้ากรองจะไม่เจออะไร)

ยังถามกลับเมื่อ router (LLM) เห็นว่ากำกวมเรื่องอื่น เช่น ชื่ออาจารย์ที่ตรงได้หลายคน
ไม่ถามกลับซ้ำสองครั้งติด — ถ้าถามไปแล้วผู้ใช้ยังตอบไม่ชัด ให้ตอบเท่าที่ทำได้ดีกว่าถามวนไม่จบ
"""
from __future__ import annotations

import copy
import re

# ไม่ระบุหลักสูตร = หลักสูตรปกติที่เปิดรับอยู่ (ตรงกับที่ router ตีความคำว่า "หลักสูตรปกติ")
DEFAULT_PROGRAM = "iot_bachelor_2569"

NEEDS_PROGRAM_INTENTS = {"course", "program"}

# คำถามที่ต้องตอบด้วยข้อมูลจริง — ห้ามไปเส้น NO_RETRIEVAL ซึ่งตอบโดยไม่ค้นอะไรเลย
FACT_RE = re.compile(
    r"(ค่าเทอม|ค่าธรรมเนียม|ค่าใช้จ่าย|ค่าเรียน|บาท|ทุน|หน่วยกิต|หลักสูตร|วิชา|รับสมัคร|รับกี่คน|"
    r"จำนวนรับ|คะแนน|GPAX|เกรด|TCAS|portfolio|โควตา|สอบ|เงินเดือน|ฝึกงาน|สหกิจ|ภาคอินเตอร์|"
    r"นานาชาติ|สาขา|ภาควิชา|แนะนำ|international|tuition|fee)", re.IGNORECASE)

QUESTIONS = {
    "career": "อยากทราบเรื่องอาชีพของหลักสูตรไหนครับ แต่ละหลักสูตรจบไปทำงานต่างกันพอสมควร",
    None: "อยากทราบของหลักสูตรไหนครับ แต่ละหลักสูตรรายวิชาและหน่วยกิตไม่เหมือนกัน",
}


def _needs_program(a: dict) -> bool:
    """
    คำถามนี้ไม่ได้บอกหลักสูตร ทั้งที่คำตอบขึ้นกับหลักสูตร (เดิมถามกลับ ตอนนี้เลือกให้เอง)
      * ข้อมูลทะเบียน (หน่วยกิต วิชาในเทอม ผังหลักสูตร) — ตัวเลขต่างกันจริงทุกหลักสูตร
      * อาชีพ — router มักเลือก CLARIFY เองกับคำถามแบบนี้
    ไม่นับถ้ามีรหัสหรือชื่อวิชา เพราะวิชาบอกหลักสูตรอยู่แล้ว
    """
    ent = a.get("entities") or {}
    if a.get("program_filter") or ent.get("course_codes") or ent.get("course_names"):
        return False
    if a.get("route") in ("SQL", "CLARIFY") and a.get("intent") in NEEDS_PROGRAM_INTENTS:
        return True
    if a.get("intent") != "career" or a.get("route") not in ("VECTOR", "CLARIFY"):
        return False
    # "จบไปทำงานอะไร ทับกับวิศวะคอมไหม" — เป็นคำถามเชิงเทียบสาขา ตอบภาพรวมได้เลย ถามกลับแล้วจะดูแปลก
    from app.router.fastpath import COMPARE_RE
    return not COMPARE_RE.search(a.get("standalone_query") or "")


def _use_default_program(a: dict) -> dict:
    """ไม่ถามกลับ — เลือกหลักสูตรให้เองแล้วตอบต่อ"""
    out = copy.deepcopy(a)
    ent = out.get("entities") or {}
    out.pop("clarify_question", None)
    out.pop("clarify_options", None)
    if a.get("intent") == "career":
        # อาชีพตอบภาพรวมได้ และเอกสารบรรยายไม่มีของ 2569 ถ้ากรองหลักสูตรจะไม่เจออะไรเลย
        out.update({"route": "VECTOR", "program_filter": []})
        out["decided_by"] = (a.get("decided_by") or "") + " → ไม่ระบุหลักสูตร: ตอบภาพรวม"
        return out
    route = "SQL" if (a.get("route") == "SQL" or ent.get("semester")
                      or a.get("intent") == "program") else "VECTOR"
    out.update({"route": route,
                "program_filter": [DEFAULT_PROGRAM] if route == "SQL" else [],
                "default_program": route == "SQL"})
    out["decided_by"] = (a.get("decided_by") or "") + (
        f" → ไม่ระบุหลักสูตร: ใช้ {DEFAULT_PROGRAM}" if route == "SQL" else " → ไม่ระบุหลักสูตร: ตอบภาพรวม")
    return out


def plan_route(query: str, state=None, history: list[dict] | None = None) -> dict:
    from app.router.analyzer import analyze

    # ── 1. ผู้ใช้กำลังตอบคำถามที่เราถามกลับไป ─────────────────────────
    # router อ่านประวัติ (ซึ่งมีคำถามกลับอยู่แล้ว) แล้วตีความเอง แค่ล้างสถานะที่ค้างไว้
    if state is not None and getattr(state, "pending_clarify", None):
        state.pending_clarify = None

    # ── 2. ตัดสินเส้นทางตามปกติ แล้วเติมจากบริบท ──────────────────────
    a = analyze(query, history or (state.history() if state else None))
    if state is not None:
        a = state.fill_gaps(a)
        state.remember(a)

    # ── 2.1 กันแต่งตัวเลข: เส้น NO_RETRIEVAL ตอบโดยไม่ค้นอะไร ───────────
    # ถ้าคำถามแตะเรื่องเงิน/จำนวนรับ/หลักสูตร ต้องค้นก่อนเสมอ
    # (เคยเจอ "หลักสูตรอินเตอร์ค่าเทอมเท่าไหร่" → router ส่งมาเส้นนี้ แล้ว LLM แต่ง "75,000 บาท")
    if a.get("route") == "NO_RETRIEVAL" and not (a.get("decided_by") or "").startswith(
            "fastpath:ทักทาย") and FACT_RE.search(query):
        a["route"] = "VECTOR"
        a["decided_by"] = (a.get("decided_by") or "") + " → ถามข้อมูลจริง ต้องค้นก่อน (ห้ามตอบลอย ๆ)"

    just_asked = bool(getattr(state, "last_was_clarify", False))

    # ── 3. ควรถามกลับไหม ────────────────────────────────────────────
    if _needs_program(a):
        # ไม่ระบุหลักสูตร — ตอบเลย ไม่ถามกลับ (เหตุผลอยู่ต้นไฟล์)
        a = _use_default_program(a)

    elif a.get("route") == "CLARIFY":
        if just_asked or not a.get("clarify_question"):
            # ถามไปแล้วรอบหนึ่ง หรือ LLM ไม่ได้บอกว่าจะถามอะไร — ตอบเท่าที่ทำได้แทน
            a["route"] = "VECTOR"
            a["decided_by"] = (a.get("decided_by") or "") + " · ข้ามการถามกลับ (ถามไปแล้ว)"
        elif state is not None:
            opts = [o for o in (a.get("clarify_options") or []) if o][:5]
            a["clarify_options"] = opts
            # ตัวเลือกจาก LLM ไม่มีคำถามเดิมพักไว้ ให้ router อ่านประวัติแล้วตีความเอง
            state.pending_clarify = {"analysis": None, "options": {o: None for o in opts}}

    if state is not None:
        state.last_was_clarify = a.get("route") == "CLARIFY"
    return a

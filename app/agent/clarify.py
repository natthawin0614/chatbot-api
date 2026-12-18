"""
ตัดสินเส้นทาง + จำบริบท + ถามกลับ — จุดเดียวที่ทั้ง ask() และ ask_stream() เรียกใช้

ถามกลับเมื่อไหร่ (ตัดสินใหม่ 14 ธ.ค. 2569 ตาม reports/router_review_2026-12-14.md ข้อ 0):
  * ถามกลับ: คำถามตัวเลขจากทะเบียน (หน่วยกิต วิชาในเทอม ผังหลักสูตร — intent course/program)
    ที่ไม่บอกหลักสูตร และบทสนทนาก็ไม่เคยพูดถึง เพราะแต่ละหลักสูตรตัวเลขต่างกันจริง เดาผิดคือตอบผิด
  * ไม่ถามกลับ ตอบภาพรวมเลย:
      - คำถามบรรยาย เช่น อาชีพ ฝึกงาน เรียนไหวไหม เงินเดือน
        (เดิมเลือกข้อความถามกลับตาม intent แล้ว router ให้ intent=career กับคำถามฝึกงาน
         เลยได้ "อยากทราบเรื่องอาชีพของหลักสูตรไหน" กับทุกเรื่อง — R5)
      - intent facts (ค่าเทอม จำนวนรับ ติดต่อ) — ตารางเล็ก แสดงทุกหลักสูตรได้อยู่แล้ว
  * router (LLM) เลือก CLARIFY เอง: ยอมเฉพาะเรื่องอาจารย์ (ชื่อที่ตรงได้หลายคน)
    เรื่องอื่นเปลี่ยนเป็นตอบภาพรวม

ไม่ถามกลับซ้ำสองครั้งติด — ถ้าถามไปแล้วผู้ใช้ยังตอบไม่ชัด ให้ตอบเท่าที่ทำได้ดีกว่าถามวนไม่จบ
เมื่อผู้ใช้กดตัวเลือก ระบบเอาคำถามเดิมที่พักไว้มาตอบต่อ โดยไม่ต้องส่งให้ LLM ตีความใหม่
"""
from __future__ import annotations

import copy
import re

# ตัวเลือกหลักสูตรที่จะเสนอเวลาถามกลับ — เฉพาะหลักสูตรที่เปิดรับอยู่
# หลักสูตรเก่า (2565, 2566) ยังถามได้โดยพิมพ์ปีตรง ๆ
PROGRAM_CHOICES: list[tuple[str, str]] = [
    ("ป.ตรี วิศวกรรม IoT (2569)", "iot_bachelor_2569"),
    ("ควบ 2 ปริญญา IoT + ฟิสิกส์ (2569)", "dual_degree_2569"),
    ("ต่อเนื่อง คอมพิวเตอร์และไอโอที (2569)", "cs_iot_cont_2569"),
    ("ป.โท/ป.เอก AIoT (2568)", "grad_aiot_2568"),
]

# ตัวเลือกสุดท้าย: ไม่อยากเลือก อยากเห็นรวม ๆ — กันผู้ใช้ที่ยังไม่รู้ว่าจะเรียนหลักสูตรไหน
ALL_PROGRAMS = "ดูภาพรวมทุกหลักสูตร"
ALL_MARK = "*"

NEEDS_PROGRAM_INTENTS = {"course", "program"}

# ถามกลับเฉพาะเรื่องตัวเลขจากทะเบียน จึงมีข้อความเดียว
CLARIFY_QUESTION = "อยากทราบของหลักสูตรไหนครับ แต่ละหลักสูตรรายวิชาและหน่วยกิตไม่เหมือนกัน"

# คำถามที่ต้องตอบด้วยข้อมูลจริง — ห้ามไปเส้น NO_RETRIEVAL ซึ่งตอบโดยไม่ค้นอะไรเลย
FACT_RE = re.compile(
    r"(ค่าเทอม|ค่าธรรมเนียม|ค่าใช้จ่าย|ค่าเรียน|บาท|ทุน|หน่วยกิต|หลักสูตร|วิชา|รับสมัคร|รับกี่คน|"
    r"จำนวนรับ|คะแนน|GPAX|เกรด|TCAS|portfolio|โควตา|สอบ|เงินเดือน|ฝึกงาน|สหกิจ|ภาคอินเตอร์|"
    r"นานาชาติ|สาขา|ภาควิชา|แนะนำ|international|tuition|fee)", re.IGNORECASE)


def _options() -> dict[str, str]:
    return dict(PROGRAM_CHOICES) | {ALL_PROGRAMS: ALL_MARK}


def _needs_program(a: dict) -> bool:
    """
    ต้องถามหลักสูตรก่อนไหม — เฉพาะคำถามตัวเลขจากทะเบียน (intent course/program)
    ไม่ถามถ้ามีรหัสหรือชื่อวิชา เพราะวิชาบอกหลักสูตรอยู่แล้ว
    """
    ent = a.get("entities") or {}
    if a.get("program_filter") or ent.get("course_codes") or ent.get("course_names"):
        return False
    return a.get("route") in ("SQL", "CLARIFY") and a.get("intent") in NEEDS_PROGRAM_INTENTS


def _clarify_program(a: dict) -> dict:
    out = copy.deepcopy(a)
    out.update({
        "route": "CLARIFY",
        "clarify_question": CLARIFY_QUESTION,
        "clarify_options": list(_options()),
        "decided_by": (a.get("decided_by") or "") + " → ถามกลับ: ไม่ระบุหลักสูตร",
    })
    return out


def _answer_overview(a: dict, why: str) -> dict:
    """ไม่ถามกลับ — ค้นข้อความแบบไม่กรองหลักสูตรแล้วตอบภาพรวม"""
    out = copy.deepcopy(a)
    out.pop("clarify_question", None)
    out.pop("clarify_options", None)
    out.update({"route": "VECTOR", "program_filter": []})
    out["decided_by"] = (a.get("decided_by") or "") + f" → {why}: ตอบภาพรวม"
    return out


def _park(state, a: dict, query: str, route: str) -> None:
    """
    พักคำถามไว้รอผู้ใช้เลือกหลักสูตร
    ใช้ข้อความต้นฉบับของผู้ใช้ ไม่ใช่ที่ LLM เขียนใหม่ — เพราะตอนที่ LLM ตัดสินใจถามกลับ
    มันมักเดาเติมหลักสูตรลงไปในคำถามเอง (เช่นเติม "2565") ซึ่งจะขัดกับตัวเลือกที่ผู้ใช้กด
    """
    if state is None:
        return
    parked = {k: v for k, v in a.items() if k not in ("clarify_question", "clarify_options")}
    parked.update({"route": route, "standalone_query": query})
    state.pending_clarify = {"analysis": parked, "options": _options()}


def _match_option(query: str, options: dict[str, str | None]) -> str | None:
    """ผู้ใช้กดปุ่ม (ข้อความตรงเป๊ะ) หรือพิมพ์ส่วนหนึ่งของตัวเลือกที่ชี้ได้ตัวเดียว"""
    q = query.strip()
    if q in options:
        return q
    if len(q) > 40:
        return None
    norm = lambda s: re.sub(r"\s+", "", s).lower()  # noqa: E731
    hits = [label for label in options if norm(q) and norm(q) in norm(label)]
    return hits[0] if len(hits) == 1 else None


def plan_route(query: str, state=None, history: list[dict] | None = None) -> dict:
    from app.router.analyzer import analyze

    # ── 1. ผู้ใช้กำลังตอบคำถามที่เราถามกลับไป ─────────────────────────
    pending = getattr(state, "pending_clarify", None) if state is not None else None
    if pending:
        label = _match_option(query, pending["options"])
        state.pending_clarify = None
        if label and pending.get("analysis") and pending["options"].get(label):
            a = copy.deepcopy(pending["analysis"])
            pid = pending["options"][label]
            if pid == ALL_MARK:
                # ภาพรวม: เส้น SQL ต้องรู้รายชื่อหลักสูตรถึงจะดึงตัวเลขได้ / เส้นค้นข้อความไม่ต้องกรอง
                a["program_filter"] = ([p for _, p in PROGRAM_CHOICES]
                                       if a.get("route") == "SQL" else [])
                a["standalone_query"] = f"{a.get('standalone_query') or ''} — สรุปแยกตามหลักสูตร"
            else:
                a["program_filter"] = [pid]
                a["standalone_query"] = f"{a.get('standalone_query') or ''} — หลักสูตร {label}"
            a["decided_by"] = f"ตอบคำถามกลับ: {label}"
            state.last_was_clarify = False
            state.remember(a)
            return a
        # ไม่ตรงตัวเลือก — ปล่อยให้ router อ่านประวัติแล้วตีความเอง (ประวัติมีคำถามกลับอยู่แล้ว)

    # ── 2. ตัดสินเส้นทางตามปกติ แล้วเติมจากบริบท ──────────────────────
    a = analyze(query, history or (state.history() if state else None))
    if state is not None:
        a = state.fill_gaps(a)
        state.remember(a)
    # คำถามบรรยายที่ยังไม่รู้หลักสูตร (แม้ดูจากบทสนทนาแล้ว) — ใช้ค่าเริ่มต้นที่ router เสนอ แทนการถามกลับ
    # ใส่หลัง remember() เพื่อไม่ให้จำว่าผู้ใช้เลือกหลักสูตรนี้แล้ว
    if not a.get("program_filter") and a.get("default_programs"):
        a["program_filter"] = list(a["default_programs"])

    # ── 2.1 กันแต่งตัวเลข: เส้น NO_RETRIEVAL ตอบโดยไม่ค้นอะไร ───────────
    # ถ้าคำถามแตะเรื่องเงิน/จำนวนรับ/หลักสูตร ต้องค้นก่อนเสมอ
    # (เคยเจอ "หลักสูตรอินเตอร์ค่าเทอมเท่าไหร่" → router ส่งมาเส้นนี้ แล้ว LLM แต่ง "75,000 บาท")
    if a.get("route") == "NO_RETRIEVAL" and not (a.get("decided_by") or "").startswith(
            "fastpath:ทักทาย") and FACT_RE.search(query):
        a["route"] = "VECTOR"
        a["decided_by"] = (a.get("decided_by") or "") + " → ถามข้อมูลจริง ต้องค้นก่อน (ห้ามตอบลอย ๆ)"

    just_asked = bool(getattr(state, "last_was_clarify", False))

    # ── 3. ควรถามกลับไหม ────────────────────────────────────────────
    if _needs_program(a) and not just_asked:
        # ถามเรื่องหลักสูตรด้วยชุดตัวเลือกมาตรฐานเสมอ ไม่ว่ากฎหรือ LLM จะเป็นคนตัดสิน
        # ตัวเลือกเหมือนกันทุกครั้ง และกดแล้วตอบต่อได้ทันทีโดยไม่ต้องให้ LLM ตีความใหม่
        ent = a.get("entities") or {}
        parked_route = "SQL" if (a.get("route") == "SQL" or ent.get("semester")
                                 or a.get("intent") == "program") else "VECTOR"
        a = _clarify_program(a)
        _park(state, a, query, parked_route)

    elif a.get("route") == "CLARIFY":
        if just_asked or not a.get("clarify_question"):
            # ถามไปแล้วรอบหนึ่ง หรือ LLM ไม่ได้บอกว่าจะถามอะไร — ตอบเท่าที่ทำได้แทน
            a = _answer_overview(a, "ข้ามการถามกลับ (ถามไปแล้ว)")
        elif a.get("intent") != "people":
            # LLM ถามกลับกับคำถามบรรยาย (อาชีพ ฝึกงาน เรียนไหวไหม) — ตอบภาพรวมดีกว่า
            a = _answer_overview(a, "ไม่ถามกลับเรื่องบรรยาย")
        elif state is not None:
            opts = [o for o in (a.get("clarify_options") or []) if o][:5]
            a["clarify_options"] = opts
            # ตัวเลือกจาก LLM ไม่มีคำถามเดิมพักไว้ ให้ router อ่านประวัติแล้วตีความเอง
            state.pending_clarify = {"analysis": None, "options": {o: None for o in opts}}

    if state is not None:
        state.last_was_clarify = a.get("route") == "CLARIFY"
    return a

"""
ตัดสินเส้นทางด้วยกฎง่าย ๆ ก่อนเรียก LLM — ประหยัดทั้งเวลาและโควตา

คำถามจำนวนไม่น้อยตัดสินได้ทันทีโดยไม่ต้องให้โมเดลคิด:
  * มีรหัสวิชา 8 หลัก → ไปเส้น SQL แน่นอน ไม่มีทางเป็นอย่างอื่น
  * ทักทายหรือถามว่าคุณคือใคร → ไม่ต้องค้นอะไรเลย
  * ถามชื่ออาจารย์ที่มีในทะเบียน → ไปเส้น SQL

ที่เหลือค่อยส่งให้ตัววิเคราะห์ด้วย LLM
ประมาณว่าราว 15-20% ของคำถามจริงจบได้ที่ชั้นนี้ โดยใช้เวลาไม่ถึง 5 มิลลิวินาที
"""
from __future__ import annotations

import re
import sqlite3
import sys
from functools import lru_cache
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "store" / "iote.db"

COURSE_CODE_RE = re.compile(r"(?<!\d)(\d{8})(?!\d)")
SEMESTER_RE = re.compile(r"(?:ปี\s*)?(\d)\s*[/]\s*(\d)|เทอม\s*(\d)\s*ปี\s*(\d)")

GREETING_RE = re.compile(
    r"^\s*(สวัสดี|หวัดดี|ดีครับ|ดีค่ะ|hello|hi|hey|ขอบคุณ|thank|บาย|bye|"
    r"คุณคือใคร|เธอคือใคร|คุณชื่ออะไร|ทำอะไรได้บ้าง|ช่วยอะไรได้)\b",
    re.IGNORECASE)

# คำที่บอกว่าต้องดึงข้อมูลสดจากภายนอก เพราะเปลี่ยนทุกปีและไม่ได้อยู่ในเอกสารเรา
LIVE_RE = re.compile(r"(tcas\s*\d*|ปีนี้|ปี\s*25\d\d|รอบ\s*[1-4]|ล่าสุด|เปิดรับเมื่อไหร่|ปิดรับ)",
                     re.IGNORECASE)

# คำที่บอกว่าอยากดูทุกภาคเรียน ไม่ใช่เทอมเดียว
FULL_PLAN_RE = re.compile(
    r"(ตลอด|ทั้งหมด|ทั้งหลักสูตร|ทุกเทอม|ทุกภาค|ทุกปี|ทุกชั้นปี|ครบ\s*[4๔]\s*ปี|[4๔]\s*ปี|สี่ปี|ผังหลักสูตร)")

# แผนการเรียนเป็นทางเลือกที่แยกกันชัดเจน ถ้าไม่จับจะรวมหน่วยกิตของทั้งสองแผนเข้าด้วยกัน
PLAN_HINTS = {
    "CO-OP": ["co-op", "coop", "สหกิจ", "ฝึกงานต่างประเทศ", "ไปต่างประเทศ", "abroad", "แผน 2", "plan 2"],
    "PROJECT": ["project", "โปรเจกต์", "โปรเจ็ค", "ปริญญานิพนธ์", "แผน 1", "plan 1"],
}

PROGRAM_HINTS = {
    "iot_bachelor_2569": ["2569", "หลักสูตรใหม่", "ปัจจุบัน"],
    "iot_bachelor_2565": ["2565"],
    "dual_degree_2569": ["สองปริญญา", "2 ปริญญา", "ควบ", "dual", "ฟิสิกส์"],
    "dual_degree_2566": ["2566"],
    "cs_iot_cont_2569": ["ต่อเนื่อง", "คอมพิวเตอร์และไอโอที"],
    "grad_aiot_2568": ["ป.โท", "ปริญญาโท", "ป.เอก", "ปริญญาเอก", "ปร.ด", "วศ.ม", "ดุษฎี", "มหาบัณฑิต"],
}


@lru_cache(maxsize=1)
def known_person_names() -> tuple[str, ...]:
    """ชื่ออาจารย์ในทะเบียน ตัดคำนำหน้าออกแล้ว ใช้จับว่าคำถามเอ่ยถึงใคร"""
    if not DB_PATH.exists():
        return ()
    con = sqlite3.connect(DB_PATH)
    try:
        rows = con.execute("SELECT name_th FROM people").fetchall()
    finally:
        con.close()
    names = []
    for (n,) in rows:
        core = re.sub(r"^(ศ|รศ|ผศ|อ|ดร|นาย|นาง|นางสาว|น\.ส)\.?\s*", "", n or "")
        core = re.sub(r"^(ดร)\.?\s*", "", core).strip()
        first = core.split()[0] if core.split() else ""
        if len(first) >= 3:
            names.append(first)
    return tuple(sorted(set(names), key=len, reverse=True))


def detect_program(text: str) -> list[str]:
    low = text.lower()
    return [pid for pid, hints in PROGRAM_HINTS.items()
            if any(h.lower() in low for h in hints)]


def detect_plan(text: str) -> str | None:
    low = text.lower()
    for plan, hints in PLAN_HINTS.items():
        if any(h in low for h in hints):
            return plan
    return None


def detect_semester(text: str) -> str | None:
    m = SEMESTER_RE.search(text)
    if not m:
        return None
    if m.group(1):
        return f"{m.group(1)}/{m.group(2)}"
    return f"{m.group(4)}/{m.group(3)}"


def route(query: str) -> dict | None:
    """คืน dict เส้นทางถ้าตัดสินได้ทันที ไม่งั้นคืน None ให้ไปต่อที่ LLM"""
    q = query.strip()
    if not q:
        return None

    if GREETING_RE.match(q) and len(q) < 60:
        return {"route": "NO_RETRIEVAL", "intent": "smalltalk", "standalone_query": q,
                "entities": {}, "program_filter": [], "needs_image": False,
                "confidence": 0.95, "decided_by": "fastpath:ทักทาย"}

    codes = COURSE_CODE_RE.findall(q)
    if codes:
        return {"route": "SQL", "intent": "course", "standalone_query": q,
                "entities": {"course_codes": codes, "person_names": [],
                             "semester": detect_semester(q), "plan": detect_plan(q)},
                "program_filter": detect_program(q), "needs_image": False,
                "confidence": 0.99, "decided_by": "fastpath:พบรหัสวิชา 8 หลัก"}

    # ขอแผนการเรียนทั้งหลักสูตร + ระบุหลักสูตร = ดึงทุกภาคเรียนจากตาราง พร้อมรูปผังหลักสูตร
    # ต้องเช็กก่อน LIVE_RE เพราะ "หลักสูตร 2569 ตลอด 4 ปี" มีคำว่า "ปี" กับเลขปีปนอยู่
    progs = detect_program(q)
    if progs and not detect_semester(q) and FULL_PLAN_RE.search(q) \
            and re.search(r"(เรียน|วิชา|หน่วยกิต|ผัง)", q):
        return {"route": "SQL", "intent": "course", "standalone_query": q,
                "entities": {"course_codes": [], "person_names": [], "semester": "ALL",
                             "plan": detect_plan(q)},
                "program_filter": progs, "needs_image": True,
                "confidence": 0.9,
                "decided_by": f"fastpath:แผนการเรียนทั้งหลักสูตร {progs[0]}"}

    if LIVE_RE.search(q):
        return None      # เรื่องรับสมัครเปลี่ยนทุกปี ให้ LLM ตัดสินว่าต้องดึงสดไหม

    # ระบุทั้งภาคเรียนและหลักสูตร = query ตารางได้ตรง ๆ ไม่ต้องตีความอะไรเพิ่ม
    sem = detect_semester(q)
    progs = detect_program(q)
    if sem and progs and re.search(r"(เรียน|วิชา|หน่วยกิต|ลงทะเบียน|ตาราง)", q):
        return {"route": "SQL", "intent": "course", "standalone_query": q,
                "entities": {"course_codes": [], "person_names": [], "semester": sem,
                             "plan": detect_plan(q)},
                "program_filter": progs, "needs_image": False,
                "confidence": 0.92,
                "decided_by": f"fastpath:ระบุเทอม {sem} + หลักสูตร {progs[0]}"}

    hit = [n for n in known_person_names() if n in q]
    if hit and re.search(r"(อีเมล|email|ติดต่อ|เบอร์|สอน|วิจัย|เชี่ยวชาญ|เป็นใคร|ตำแหน่ง)", q):
        return {"route": "SQL", "intent": "people", "standalone_query": q,
                "entities": {"course_codes": [], "person_names": hit[:3],
                             "semester": None},
                "program_filter": [], "needs_image": True,
                "confidence": 0.9, "decided_by": f"fastpath:พบชื่ออาจารย์ '{hit[0]}'"}

    return None


def main() -> None:
    tests = [
        "สวัสดีครับ",
        "01236611 คือวิชาอะไร",
        "อีเมลอาจารย์ปิติเขต",
        "เทอม 3/1 หลักสูตร 2569 เรียนอะไรบ้าง",
        "จบไปทำงานอะไรได้บ้าง",
        "TCAS ปีนี้เปิดรอบไหนบ้าง",
        "หลักสูตรควบ 2 ปริญญาต่างจากปกติยังไง",
        "อยากดูแผนการเรียนตลอด 4 ปี หลักสูตร 2 ปริญญา",
        "หลักสูตร 2569 เรียนวิชาอะไรบ้างทั้งหมด",
    ]
    print(f"{'คำถาม':<44}{'เส้นทาง':<16}เหตุผล")
    print("─" * 96)
    for t in tests:
        r = route(t)
        if r:
            print(f"{t:<44}{r['route']:<16}{r['decided_by']}")
        else:
            print(f"{t:<44}{'(ส่งต่อ LLM)':<16}ตัดสินด้วยกฎไม่ได้")


if __name__ == "__main__":
    main()

"""
ตัดสินเส้นทางด้วยกฎง่าย ๆ ก่อนเรียก LLM — ประหยัดทั้งเวลาและโควตา

ตั้งแต่ 20 ธ.ค. 2569 กฎ "ตัดสินเอง" เหลือ 3 แบบที่ผิดไม่ได้ด้วยโครงสร้างคำถาม (ดู route())
  * ทักทายล้วน ๆ · รหัสวิชา 8 หลักที่มีจริง · ระบุทั้งเทอมและหลักสูตร
กฎจับคำอื่น ๆ ไม่ได้ลบ แต่ใช้ 2 ทาง:
  * rule_hints()   — ส่งสิ่งที่จับคำเจอให้ Gemini เป็นคำใบ้ (Gemini ตัดสินจากความหมายเอง)
  * legacy_route() — กฎชุดเต็มแบบเดิม ใช้เฉพาะตอนเรียก Gemini ไม่ได้
ทดสอบกรณีที่กฎเคยพลาด: python -m eval.test_router_rules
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
# "1/2" · "เทอม 2 ปี 1" · "ปี 1 เทอม 2" / "ปี 1 ภาคเรียนที่ 2" (แบบหลังเดิมจับไม่ได้ → ไปรอ LLM แล้วหาเทอมไม่เจอ)
SEMESTER_RE = re.compile(r"(?:ปี\s*)?(\d)\s*[/]\s*(\d)|เทอม\s*(\d)\s*ปี\s*(\d)"
                         r"|ปี(?:ที่)?\s*(\d)\s*(?:เทอม|ภาค(?:เรียน|การศึกษา)?)\s*(?:ที่)?\s*(\d)")

# ภาษาไทยไม่มีเว้นวรรค ใช้ \b ไม่ได้ — "ขอบคุณครับ" ไม่มีขอบคำระหว่าง ณ กับ ค
# จึงใช้ \b เฉพาะคำภาษาอังกฤษ (ไม่งั้น "hi" จะไปจับ "history")
GREETING_RE = re.compile(
    r"^\s*(?:(สวัสดี|หวัดดี|ดีครับ|ดีค่ะ|ดีจ้า|ขอบคุณ|ขอบใจ|บาย|"
    r"คุณคือใคร|เธอคือใคร|คุณชื่ออะไร|ทำอะไรได้บ้าง|ช่วยอะไรได้)"
    r"|(hello|hi|hey|thanks?|bye)\b)",
    re.IGNORECASE)

# คำที่บอกว่าต้องดึงข้อมูลสดจากภายนอก เพราะเปลี่ยนทุกปีและไม่ได้อยู่ในเอกสารเรา
# (เดิมมี "ปี 25xx" ด้วย ทำให้ "หลักสูตรปี 2569 กี่หน่วยกิต" ต้องไปรอ LLM — ปีของหลักสูตรไม่ใช่ข้อมูลสด)
LIVE_RE = re.compile(r"(tcas\s*\d*|ปีนี้|รอบ\s*[1-4]|ล่าสุด|เปิดรับเมื่อไหร่|ปิดรับ|รับกี่คน)",
                     re.IGNORECASE)

COMPARE_RE = re.compile(r"(ต่างกัน|ต่างจาก|แตกต่าง|เทียบ|ดีกว่า|ทับกับ|ทับซ้อน|ซ้ำกับ|เหมือนกับ|คล้าย|วิศวะ\s*คอม|วิศวกรรมคอม|\bIT\b|\bCS\b|วิทยาการคอม|ไอที|หรือ.{0,20}ดี|\bvs\b)", re.IGNORECASE)

# ถามรายชื่ออาจารย์ทั้งหมด ไม่ได้เจาะจงคนใดคนหนึ่ง — ต้องดึงทั้งทะเบียน ไม่ใช่ค้นตามชื่อ
# รวมคำที่พิมพ์ผิดบ่อย ("อาจาร์", "อาจารร์") ไว้ด้วย
PEOPLE_LIST_RE = re.compile(
    r"(อาจาร[ย์]*|อาจาร์|ผู้สอน|บุคลากร|staff|lecturer|professor).{0,40}?"
    r"(ใครบ้าง|มีใคร|กี่คน|ทั้งหมด|รายชื่อ|ทุกคน)"
    r"|(รายชื่อ|ทำเนียบ).{0,10}?(อาจาร|บุคลากร)"
    # ขอดูรูปแบบไม่ระบุชื่อ / ถามหัวหน้าภาค-ประธานหลักสูตร — เดิมไปรอ LLM แล้วตอบว่า "ไม่มีรูป"
    r"|(รูป|หน้าตา|ภาพ).{0,8}?(อาจาร|บุคลากร)"
    r"|หัวหน้าภาค|ประธานหลักสูตร|รองหัวหน้า",
    re.IGNORECASE)

# ขอดูภาพผังหลักสูตร / แผนการเรียนทั้งหลักสูตร (ไม่ใช่ถามวิชาเทอมใดเทอมหนึ่ง)
# คำที่บอกว่าอยากดูทุกภาคเรียน ไม่ใช่เทอมเดียว (จาก branch claude/full-curriculum-plan)
FULL_PLAN_RE = re.compile(
    r"(ตลอด(หลักสูตร|\s*[4๔]\s*ปี)|วิชาทั้งหมด|ทั้งหมดที่ต้องเรียน|ทั้งหลักสูตร|ทุกเทอม|ทุกภาค|ทุกชั้นปี"
    r"|ครบ\s*[4๔]\s*ปี|สี่ปี|อะไรบ้างทั้งหมด)")

WANTS_MAP_RE = re.compile(
    r"(ผังหลักสูตร|ผังการเรียน|ขอดู.{0,12}(แผน|ผัง|หลักสูตร)|"
    r"แผนการเรียน.{0,6}(ตลอด|ทั้งหมด|ทั้งหลักสูตร|4\s*ปี|สี่ปี)|รูป.{0,4}(หลักสูตร|แผนการเรียน))")

# ถามหน่วยกิตรวมทั้งหลักสูตร หรือเรียนกี่ปี
TOTAL_CREDITS_RE = re.compile(r"(กี่หน่วยกิต|หน่วยกิตรวม|หน่วยกิตทั้งหมด|เรียนกี่ปี)")

# ถามเรื่องอาชีพหลังจบ — แต่ละหลักสูตรต่างกัน (เช่น ควบ 2 ปริญญามีสายฟิสิกส์ด้วย)
# ถามเรื่อง "แผน" ของหลักสูตร (วิชาต่างกันตามแผน อยู่ในทะเบียน) — ไม่รวม "สหกิจไปกี่เดือน" ที่ต้องค้นเอกสาร
PLAN_RE = re.compile(r"(แผน\s*(สหกิจ|co-?op|โครงงาน|โปรเจ|[12])|แผนการเรียน.{0,15}(ต่าง|เลือก|มีกี่|มีอะไร)"
                     r"|(สหกิจ|co-?op|โปรเจ\S*|โครงงาน).{0,20}(ต่างกัน|ต่างจาก|เลือก|หรือ))",
                     re.IGNORECASE)
# "วิชา IoT Lab ..." / "วิชาแคลคูลัส 1 ..." — ชื่อวิชาต่อจากคำว่าวิชา
COURSE_NAME_RE = re.compile(
    r"วิชา\s*([A-Za-z][A-Za-z0-9&\- ]{1,50}?|[ก-๙]+(?:\s*\d)?)\s*(?=$|[ก-๙?]|กี่|เรียน|คือ|มี)")

# ข้อเท็จจริงสั้น ๆ ที่มีตาราง program_facts ตอบได้ตรง ๆ — เดิมไปค้นเอกสารแล้วตัวเลขปนกัน
# (ค่าเทอม 25,000 ของ ป.ตรีปกติ ปนกับ 40,000 ของสองปริญญา และ 72,500 ค่าใช้จ่ายต่อหัวของ ป.เอก)
FACT_TOPIC_RES = {
    "fee": re.compile(r"(ค่าเทอม|ค่าธรรมเนียม|ค่าเรียน|ค่าใช้จ่าย|เสียเงิน|กี่บาท|แพง|ถูกกว่า.{0,10}(บาท|เทอม)|tuition|\bfee)",
                      re.IGNORECASE),
    "admission": re.compile(r"(รับกี่คน|จำนวนรับ|รับทั้งหมด|รับสมัครกี่|เกณฑ์คะแนน|สัดส่วนคะแนน|ใช้คะแนน"
                            r"|ค่าน้ำหนัก|ใช้คะแนนอะไร|สมัครที่ไหน|สมัครยังไง|สมัครได้ที่"
                            # ข้อมูลรับสมัครรายปี → ตอบด้วยข้อมูลสดจาก mytcas (app/retrieve/mytcas.py)
                            r"|tcas|mytcas|portfolio|พอร์ต|โควตา|quota|รอบ\s*[1-4]|รอบไหน|กี่รอบ|เปิดรับ|รับสมัคร"
                            r"|โครงการรับ|รอบ\s*admission|สมัครยังไง)", re.IGNORECASE),
    # วันเปิด-ปิดรับ/ค่าสมัคร/ประกาศ → ระบบรับสมัคร สจล. (app/retrieve/kmitl_admission.py)
    # แยกจาก admission เพราะบล็อกนี้ยาว (~16 โครงการ) ถามจำนวนรับ/คะแนนไม่ต้องแนบ
    "dates": re.compile(r"(หมดเขต|ปิดรับ|เปิดรับ.{0,10}(วัน|เมื่อ|ถึง|ช่วง|ตอนไหน|อยู่|บ้าง|ไหม|มั้ย)|ค่าสมัคร|กำหนดการ"
                        r"|วันสุดท้าย.{0,12}สมัคร|ประกาศรับสมัคร|ยังสมัครได้|สมัครยังไง|สมัครที่ไหน|สมัครได้ที่"
                        r"|สมัคร.{0,15}(ถึงวัน|ถึงเมื่อ|ทันไหม|ทันมั้ย|ทันมั๊ย|ทันอยู่|ทันป่าว|วันไหน|เมื่อไหร่|เมื่อไร|ช่วงไหน|ได้ถึง))",
                        re.IGNORECASE),
    # "เรียนกี่ปี ได้ปริญญาอะไร" — ตารางเล็ก แสดงทุกหลักสูตรได้ (เดิมรวมกับหน่วยกิตรวมแล้วถามกลับ)
    "duration": re.compile(r"((เรียน|ใช้เวลา|หลักสูตร|จบใน|จบภายใน)\S{0,12}?\s*กี่ปี|(ได้|จบ).{0,12}ปริญญาอะไร|ได้วุฒิอะไร)"),
    "contact": re.compile(r"(อยู่ที่ไหน|อยู่ตรงไหน|อยู่ตึก|ตึกไหน|อาคารไหน|ชั้นไหน|ที่ตั้ง|ติดต่อ(?!สื่อสาร)|(?<!ไซ)เบอร์|โทรศัพท์|โทรหา|โทรไป|โทรถาม"
                          r"|อีเมลภาค|อีเมลของภาค|ไลน์|\bline\b|เฟซ|facebook|เพจ)", re.IGNORECASE),
}


def fact_topics(q: str) -> list[str]:
    topics = [t for t, rx in FACT_TOPIC_RES.items() if rx.search(q)]
    # ถามหน่วยกิตด้วย → ให้เส้นทะเบียนหลักสูตรตอบ (ตาราง facts ไม่มีหน่วยกิตของ ป.ตรีปกติ/สองปริญญา)
    if "duration" in topics and "หน่วยกิต" in q:
        topics.remove("duration")
    return topics


# หลายคำถามในประโยคเดียว เช่น "IoT เรียนเกี่ยวกับอะไร แล้วจบไปทำงานอะไรได้บ้าง"
# เดิมกฎอาชีพจับคำว่า "จบไป" แล้วส่ง VECTOR ตอบแค่ครึ่งเดียว → กฎไม่มั่นใจ ให้ LLM แตกเป็น MULTI
_QWORD = r"(?:อะไร|ไหม|มั้ย|มั๊ย|ยังไง|อย่างไร|เท่าไร|เท่าไหร่|กี่|ที่ไหน|ไหน|บ้าง|หรือเปล่า|รึเปล่า|หรือไม่|ได้ไหม|\?)"
_JOIN = r"(?:\?|แล้วก็|แล้ว|และ|ส่วน|อีกอย่าง|นอกจากนี้|กับอีกเรื่อง)"
_POLITE_TAIL = r"(?:\s*(?:ครับ|คับ|ค่ะ|คะ|นะ|จ้า|บ้าง|ได้|ด้วย))*"
_MULTI_SPLIT_RE = re.compile(_QWORD + _POLITE_TAIL + r"\s*" + _JOIN + r"\s*")
_QWORD_RE = re.compile(_QWORD)


def multi_question(q: str) -> bool:
    """True ถ้ามี 2 คำถามขึ้นไปที่ถามคนละเรื่อง — ยกเว้นถามตัวเลขในตารางล้วน ๆ
    ("ค่าเทอมเท่าไร แล้วรับกี่คน") ซึ่งเส้นข้อเท็จจริงตอบครบอยู่แล้ว"""
    m = _MULTI_SPLIT_RE.search(q)
    if not m:
        return False
    first, rest = q[:m.end()], q[m.end():]
    if not rest.strip() or not _QWORD_RE.search(rest):
        return False
    return not (fact_topics(first) and fact_topics(rest))


# "งานอะไร" เฉย ๆ กว้างเกิน จับ "ฝึกงานอะไรบ้าง" "ปี 3 ต้องทำงานอะไร" "โปรเจกต์ทำงานอะไรได้" ไปเส้นอาชีพ (R6)
CAREER_RE = re.compile(r"(จบไป|จบแล้ว|อาชีพ|(?<!ฝึก)ทำงานอะไร|ทำงานที่ไหน|สายงาน|ตำแหน่งงาน|หางาน)")
# คำที่บอกว่าเป็นเรื่องระหว่างเรียน ไม่ใช่อาชีพหลังจบ
NOT_CAREER_RE = re.compile(r"(ฝึกงาน|สหกิจ|ปี\s*\d|เทอม|ภาคเรียน|โปรเจกต์|โครงงาน|ระหว่างเรียน)")

# แผนการเรียนเป็นทางเลือกที่แยกกันชัดเจน ถ้าไม่จับจะรวมหน่วยกิตของทั้งสองแผนเข้าด้วยกัน
PLAN_HINTS = {
    "CO-OP": ["co-op", "coop", "สหกิจ", "ฝึกงานต่างประเทศ", "ไปต่างประเทศ", "abroad", "แผน 2", "plan 2"],
    "PROJECT": ["project", "โปรเจกต์", "โปรเจ็ค", "ปริญญานิพนธ์", "แผน 1", "plan 1"],
}

# หลักสูตรระบุด้วย "ตระกูล" + "ปี" — เดิมให้ปีเป็นคำใบ้ของ ป.ตรีปกติ
# ทำให้ "ควบ 2 ปริญญา 2569" ได้ ป.ตรีปกติมาเป็นอันดับแรก แล้วตอบผิดหลักสูตร
PROGRAM_FAMILIES = {
    "dual": ["สองปริญญา", "2 ปริญญา", "ควบ", "dual", "ฟิสิกส์"],
    "cont": ["ต่อเนื่อง", "คอมพิวเตอร์และไอโอที"],
    "grad": ["ป.โท", "ปริญญาโท", "ป.เอก", "ปริญญาเอก", "ปร.ด", "วศ.ม", "ดุษฎี", "มหาบัณฑิต"],
    # "ไอโอทีปกติ" / "หลักสูตรไอโอทีปกติ" เดิมไม่ตรง "หลักสูตรปกติ" เลยหาหลักสูตรไม่เจอ
    "bachelor": ["หลักสูตรปกติ", "ป.ตรีปกติ", "หลักสูตรใหม่", "ปัจจุบัน", "ไอโอทีปกติ", "iotปกติ", "ภาคปกติ"],
}
PROGRAM_BY_YEAR = {   # (ตระกูล, ปี) → program_id
    ("bachelor", "2569"): "iot_bachelor_2569", ("bachelor", "2565"): "iot_bachelor_2565",
    ("dual", "2569"): "dual_degree_2569", ("dual", "2566"): "dual_degree_2566",
    ("cont", "2569"): "cs_iot_cont_2569", ("grad", "2568"): "grad_aiot_2568",
}
LATEST = {"bachelor": "iot_bachelor_2569", "dual": "dual_degree_2569",
          "cont": "cs_iot_cont_2569", "grad": "grad_aiot_2568"}
# เผื่อโค้ดอื่นอ้างถึงชื่อเดิม (README บอกให้แก้ที่นี่เวลาเพิ่มหลักสูตร)
PROGRAM_HINTS = PROGRAM_FAMILIES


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
        # "นางสาว" ต้องมาก่อน "นาง" ไม่งั้นจับแค่ "นาง" แล้วเหลือ "สาวสายสุดา..." เป็นชื่อ
        core = re.sub(r"^(นางสาว|น\.ส|ศ|รศ|ผศ|อ|ดร|นาย|นาง)\.?\s*", "", n or "")
        core = re.sub(r"^(ดร)\.?\s*", "", core).strip()
        first = core.split()[0] if core.split() else ""
        if len(first) >= 3:
            names.append(first)
    return tuple(sorted(set(names), key=len, reverse=True))


def detect_program(text: str) -> list[str]:
    """
    หาว่าคำถามพูดถึงหลักสูตรไหน
      "ควบ 2 ปริญญา"      → ตระกูล dual ไม่บอกปี → ฉบับล่าสุด dual_degree_2569
      "ควบ 2566"          → dual + ปี 2566       → dual_degree_2566
      "หลักสูตร 2569"      → บอกแค่ปี             → ป.ตรีปกติของปีนั้น
      "2566"              → ปีที่ ป.ตรีปกติไม่มี    → หลักสูตรใดก็ได้ที่ใช้ปีนั้น
    """
    low = text.lower()
    fams = [f for f, hints in PROGRAM_FAMILIES.items() if any(h.lower() in low for h in hints)]
    years = [y for y in re.findall(r"25[5-7]\d", text)]
    out: list[str] = []
    if fams:
        for f in fams:
            pid = next((PROGRAM_BY_YEAR[(f, y)] for y in years if (f, y) in PROGRAM_BY_YEAR),
                       LATEST[f])
            out.append(pid)
    else:
        for y in years:
            pid = PROGRAM_BY_YEAR.get(("bachelor", y)) or next(
                (p for (f, yy), p in PROGRAM_BY_YEAR.items() if yy == y), None)
            if pid:
                out.append(pid)
    return list(dict.fromkeys(out))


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
    if m.group(5):
        return f"{m.group(5)}/{m.group(6)}"
    return f"{m.group(4)}/{m.group(3)}"


_POLITE_RE = re.compile(
    r"(ครับผม|ครับ|คับ|ค่ะ|คะ|ค่า|จ้า|จ้ะ|นะ|น้า|เลย|ด้วย|หน่อย|พี่|น้อง|บอท|บอต|ทุกคน|มาก|"
    r"ไว้คุยกันใหม่|ไว้คุยใหม่|แล้วเจอกัน|"
    r"there|everyone|bot|[\s!?.,~😊🙏👋]+)", re.IGNORECASE)


def _after_greeting(q: str) -> str:
    """ข้อความที่เหลือหลังตัดคำทักทายและคำลงท้ายออก — ว่างแปลว่าทักทายอย่างเดียว"""
    m = GREETING_RE.match(q)
    rest = q[m.end():] if m else q
    return _POLITE_RE.sub("", rest).strip()


@lru_cache(maxsize=1)
def known_course_codes() -> frozenset[str]:
    """รหัสวิชาที่มีจริงในทะเบียน — เลข 8 หลักอื่น (เบอร์โทร รหัสนักศึกษา) ไม่ใช่รหัสวิชา"""
    if not DB_PATH.exists():
        return frozenset()
    con = sqlite3.connect(DB_PATH)
    try:
        return frozenset(r[0] for r in con.execute("SELECT DISTINCT code FROM courses") if r[0])
    finally:
        con.close()


NOT_COURSE_CODE_RE = re.compile(r"เบอร์|โทร|มือถือ|รหัสนักศึกษา|รหัส\s*นศ|เลขบัตร|บัญชี")


def course_codes_in(q: str) -> list[str]:
    """
    เลข 8 หลักที่ถือว่าเป็นรหัสวิชา: มีในทะเบียน หรือหน้าตาเป็นรหัสวิชา สจล. (ขึ้นต้น 01)
    แม้ไม่มีในทะเบียน — ถามวิชาที่ไม่มีจริง ("01236999") ต้องได้คำตอบว่าไม่พบ ไม่ใช่ถูกถามกลับว่าหลักสูตรไหน
    (eval T01 พังรอบ 20 ธ.ค. เพราะตัดรหัสที่ไม่มีในทะเบียนทิ้งหมด)
    เบอร์โทรไทยไม่มี 8 หลัก ส่วนรหัสนักศึกษาขึ้นต้นด้วยปี (6x) จึงไม่ชนกัน
    """
    if NOT_COURSE_CODE_RE.search(q):
        known = known_course_codes()
        return [c for c in COURSE_CODE_RE.findall(q) if c in known]
    known = known_course_codes()
    return [c for c in COURSE_CODE_RE.findall(q) if not known or c in known or c.startswith("01")]


def route(query: str) -> dict | None:
    """
    กฎที่ "ตัดสินเอง" — เหลือเฉพาะ 3 แบบที่ผิดไม่ได้ด้วยโครงสร้างของคำถาม (ตัดสินใหม่ 20 ธ.ค. 2569)
      1. ทักทายล้วน ๆ ไม่มีคำถามต่อท้าย
      2. มีรหัสวิชา 8 หลักที่มีจริงในทะเบียน
      3. ระบุทั้งภาคเรียน + หลักสูตร + คำว่าเรียน/วิชา
    กฎจับคำอื่น ๆ (ค่าเทอม อาชีพ ชื่ออาจารย์ ฯลฯ) เคยตัดสินผิดเพราะภาษาไทยไม่มีเว้นวรรค
    เช่น "line follower robot" → ตอบเบอร์ติดต่อ, "ประธานนักศึกษา" → ประวัติอาจารย์ชื่อประธาน
    ตอนนี้กฎพวกนั้นเป็นแค่ "คำใบ้" ให้ Gemini (rule_hints) และเป็นตัวสำรองตอน Gemini ล่ม (legacy_route)
    คืน None = ให้ Gemini ตัดสิน
    """
    q = query.strip()
    if not q:
        return None

    if GREETING_RE.match(q) and len(q) < 30 and not COURSE_CODE_RE.search(q) \
            and not _after_greeting(q):
        return {"route": "NO_RETRIEVAL", "intent": "smalltalk", "standalone_query": q,
                "entities": {}, "program_filter": [], "needs_image": False,
                "confidence": 0.95, "decided_by": "fastpath:ทักทาย"}

    # สองคำถามในประโยคเดียว → ให้ Gemini แตกเป็นคำถามย่อย แม้มีรหัสวิชาก็ตาม
    if multi_question(q):
        return None

    codes = course_codes_in(q)
    if codes:
        return {"route": "SQL", "intent": "course", "standalone_query": q,
                "entities": {"course_codes": codes, "person_names": [],
                             "semester": detect_semester(q), "plan": detect_plan(q)},
                "program_filter": detect_program(q), "needs_image": False,
                "confidence": 0.99, "decided_by": "fastpath:พบรหัสวิชา 8 หลัก"}

    sem = detect_semester(q)
    progs = detect_program(q)
    if sem and progs and re.search(r"(เรียน|วิชา|หน่วยกิต|ลงทะเบียน|ตาราง)", q) \
            and not fact_topics(q) and not CAREER_RE.search(q):
        return {"route": "SQL", "intent": "course", "standalone_query": q,
                "entities": {"course_codes": [], "person_names": [], "semester": sem,
                             "plan": detect_plan(q)},
                "program_filter": progs, "needs_image": False,
                "confidence": 0.92,
                "decided_by": f"fastpath:ระบุเทอม {sem} + หลักสูตร {progs[0]}"}
    return None


def rule_hints(query: str) -> str:
    """
    สิ่งที่กฎจับคำเจอ ส่งให้ Gemini เป็นข้อมูลประกอบ — ไม่ใช่คำสั่ง
    บอกชัดว่าอาจผิด เพราะกฎพวกนี้ดูแค่คำ ไม่ดูความหมาย
    """
    q = query.strip()
    bits = []
    topics = fact_topics(q)
    if topics:
        names = {"fee": "ค่าเทอม/ค่าใช้จ่าย", "admission": "การรับสมัคร/จำนวนรับ/คะแนน",
                 "dates": "วันรับสมัคร", "duration": "ระยะเวลาเรียน/ปริญญา", "contact": "ที่ตั้ง/ช่องทางติดต่อ"}
        bits.append("พบคำที่อาจเกี่ยวกับ: " + ", ".join(names[t] for t in topics)
                    + f" (fact_topics ที่เป็นไปได้: {', '.join(topics)})")
    q_names = re.sub(r"ประธาน(หลักสูตร|สาขา)", "", q)
    hit = [n for n in known_person_names() if n in q_names]
    if hit:
        bits.append("พบคำที่ตรงกับชื่ออาจารย์: " + ", ".join(hit[:3])
                    + " (บางชื่อเป็นคำทั่วไปด้วย เช่น ประธาน สาหร่าย — ดูว่าผู้ใช้หมายถึงอาจารย์จริงไหม)")
    progs = detect_program(q)
    if progs:
        bits.append("หลักสูตรที่อาจหมายถึง: " + ", ".join(progs))
    sem = detect_semester(q)
    if sem:
        bits.append(f"ภาคเรียนที่อาจหมายถึง: {sem} (ปี/เทอม)")
    unknown = [c for c in COURSE_CODE_RE.findall(q) if c not in course_codes_in(q)]
    if unknown:
        bits.append(f"เลข 8 หลัก {', '.join(unknown)} ไม่ใช่รหัสวิชาในทะเบียน (อาจเป็นเบอร์โทร/รหัสนักศึกษา)")
    if not bits:
        return ""
    return ("คำใบ้จากการจับคำอัตโนมัติ (อาจผิด — ตัดสินจากความหมายของทั้งประโยคเอง "
            "ถ้าคำนั้นไม่ได้หมายถึงเรื่องดังกล่าวให้ไม่ต้องสนใจ):\n"
            + "\n".join(f"  - {b}" for b in bits) + "\n\n")


def legacy_route(query: str) -> dict | None:
    """
    กฎชุดเต็มแบบเดิม — ใช้เฉพาะตอนเรียก Gemini ไม่ได้ (ไม่มี key / โควตาหมด / ล่ม)
    ผิดบ้างแต่ยังดีกว่าส่งทุกคำถามไปค้นเอกสารอย่างเดียว
    """
    q = query.strip()
    if not q:
        return None

    # ทักทายสั้น ๆ เท่านั้น — "สวัสดีครับ วิชา 01236611 กี่หน่วยกิต" ต้องไปตอบคำถาม ไม่ใช่ทักกลับ
    # ต้องไม่มีอะไรเหลือหลังตัดคำทักทาย — "สวัสดี แนะนำสาขานี้หน่อย" สั้นไม่ถึง 30 ตัวอักษร
    # แต่มีคำขอจริงต่อท้าย เดิมได้ข้อความแนะนำตัวสำเร็จรูปกลับไปโดยไม่ตอบเรื่องที่ขอ
    if GREETING_RE.match(q) and len(q) < 30 and not COURSE_CODE_RE.search(q) \
            and not _after_greeting(q):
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

    # สองคำถามคนละเรื่องในประโยคเดียว → กฎไม่มั่นใจ ให้ LLM ตัดสิน (ส่วนใหญ่ได้ MULTI แตกเป็นคำถามย่อย)
    if multi_question(q):
        return None

    # ค่าเทอม / จำนวนรับ / เกณฑ์คะแนน / ที่ตั้ง-ติดต่อ → ตาราง program_facts (ต้องมาก่อน LIVE_RE
    # ซึ่งจับ "รับกี่คน" แล้วส่งให้ LLM เดา) · ถามชื่ออาจารย์ เช่น "ติดต่ออาจารย์ปิติเขต" ไม่นับ
    topics = fact_topics(q)
    # ถามเทียบ ("สองปริญญาแพงกว่าปกติมั้ย") → แสดงทุกหลักสูตร และห้ามเติมหลักสูตรจากบทสนทนาก่อนหน้า
    # แต่ "และ/กับ" ที่แค่เชื่อมสองหัวข้อ ("ค่าเทอมและจำนวนรับของสองปริญญา") ไม่ใช่การเทียบ
    # → เทียบเมื่อเจอ 2 หลักสูตรขึ้นไป หรือเจอหลักสูตรเดียวแต่มีคำเรียกอีกฝั่ง ("ไอโอทีกับสองปริญญา")
    # ไม่เจอหลักสูตรเลย → ไม่ถือว่าเทียบ ให้ state เติมหลักสูตรที่คุยค้างอยู่ได้ (ถามต่อเนื่อง)
    named = detect_program(q)
    compare = bool(COMPARE_RE.search(q) or "กว่า" in q or len(named) >= 2
                   or (re.search(r"กับ|และ", q) and len(named) == 1
                       and re.search(r"ไอโอที|\biot\b|ปกติ|ป\.ตรี|ต่อเนื่อง|ป\.โท|ป\.เอก", q, re.IGNORECASE)))
    if topics and not any(n in q for n in known_person_names()) and not re.search(r"อาจารย์|อ\.", q):
        return {"route": "SQL", "intent": "facts", "standalone_query": q,
                "entities": {"course_codes": [], "person_names": [], "semester": None,
                             "fact_topics": topics},
                "program_filter": [] if compare else named, "all_programs": compare,
                "needs_image": False,
                "confidence": 0.9, "decided_by": f"fastpath:ข้อเท็จจริง ({', '.join(topics)})"}

    if LIVE_RE.search(q):
        return None      # เรื่องรับสมัครเปลี่ยนทุกปี ให้ LLM ตัดสินว่าต้องดึงสดไหม

    # ตัดชื่อหลักสูตรต่อเนื่อง "วิศวกรรมคอมพิวเตอร์และไอโอที" ออกก่อนเช็ก ไม่งั้นคำว่า "วิศวกรรมคอม"
    # ในชื่อหลักสูตรทำให้ถูกนับเป็นคำถามเทียบสาขา แล้วหลุดจากเส้น SQL (ถามกี่หน่วยกิตเลยหาไม่เจอ)
    q_cmp = re.sub(r"วิศวกรรมคอมพิวเตอร์และไอโอที|คอมพิวเตอร์และไอโอที", "", q)
    if COMPARE_RE.search(q_cmp) and not PLAN_RE.search(q):   # เทียบแผนในหลักสูตรเดียว ทะเบียนตอบได้
        return None      # คำถามเชิงเทียบต้องให้ LLM แตกเป็นคำถามย่อย (เส้น MULTI)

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

    # "ประธานหลักสูตร" ไม่ใช่ชื่อคน (แต่มีอาจารย์ชื่อ ประธาน บุรณศิริ) — ตัดออกก่อนหาชื่อ
    q_names = re.sub(r"ประธาน(หลักสูตร|สาขา)", "", q)
    hit = [n for n in known_person_names() if n in q_names]
    if not hit and PEOPLE_LIST_RE.search(q):
        return {"route": "SQL", "intent": "people", "standalone_query": q,
                "entities": {"course_codes": [], "person_names": [], "semester": None},
                "program_filter": [], "needs_image": False,
                "confidence": 0.9, "decided_by": "fastpath:ถามรายชื่ออาจารย์ทั้งหมด"}

    # เอ่ยชื่ออาจารย์ในทะเบียน = ถามเรื่องคนนั้น ไม่ว่าจะถามอีเมล หน้าตา หรือ "รู้จักไหม"
    # เดิมต้องมีคำอย่าง "อีเมล/เชี่ยวชาญ" ด้วย ทำให้ "หน้าตาเป็นไง" หลุดไปให้ LLM แล้วถูกปฏิเสธ
    if hit:
        return {"route": "SQL", "intent": "people", "standalone_query": q,
                "entities": {"course_codes": [], "person_names": hit[:3],
                             "semester": None},
                "program_filter": [], "needs_image": True,
                "confidence": 0.9, "decided_by": f"fastpath:พบชื่ออาจารย์ '{hit[0]}'"}

    # ── คำถามที่เจอบ่อยแต่เดิมต้องรอ LLM 3-9 วิ ──────────────────────
    # ถ้าไม่ระบุหลักสูตร program_filter จะว่าง แล้วระบบถามกลับเอง (clarify.py)
    plan = detect_plan(q)
    m = COURSE_NAME_RE.search(q)
    if m and not codes:
        from app.retrieve.sql_lookup import find_course_by_name
        cname = m.group(1).strip()
        if find_course_by_name(cname, limit=1):   # ยืนยันว่ามีวิชานี้จริงก่อน ไม่งั้นให้ LLM ตีความ
            return {"route": "SQL", "intent": "course", "standalone_query": q,
                    "entities": {"course_codes": [], "course_names": [cname],
                                 "person_names": [], "semester": None},
                    "program_filter": progs, "needs_image": False,
                    "confidence": 0.85, "decided_by": f"fastpath:ชื่อวิชา '{cname}'"}

    if PLAN_RE.search(q):
        return {"route": "SQL", "intent": "program", "standalone_query": q,
                "entities": {"course_codes": [], "person_names": [], "semester": None,
                             "plan": None},
                "program_filter": progs, "needs_image": False,
                # ถามความต่าง/เลือกได้ไหม (ไม่ใช่ตัวเลข) และไม่รู้หลักสูตร → ใช้สองหลักสูตรที่มีแผนให้เลือก
                # ไม่ถามกลับ ตามนโยบาย "คำถามบรรยายตอบภาพรวมเลย" (ดู clarify.py)
                "default_programs": [] if re.search(r"หน่วยกิต|วิชา|เทอม", q)
                else [LATEST["bachelor"], LATEST["dual"]],
                "confidence": 0.85, "decided_by": "fastpath:ถามแผนการเรียน"}

    # ขอแผนการเรียนทั้งหลักสูตร ("ตลอด 4 ปี", "วิชาทั้งหมด") → ทุกภาคเรียนจากตาราง (semester "ALL")
    # ไม่ระบุหลักสูตรก็ส่งไปถามกลับตามปกติ (intent course)
    if not sem and FULL_PLAN_RE.search(q) and re.search(r"(เรียน|วิชา|ผัง)", q):
        return {"route": "SQL", "intent": "course", "standalone_query": q,
                "entities": {"course_codes": [], "person_names": [], "semester": "ALL",
                             "plan": plan},
                "program_filter": progs, "needs_image": True,
                "confidence": 0.9, "decided_by": "fastpath:แผนการเรียนทั้งหลักสูตร"}

    if WANTS_MAP_RE.search(q):
        return {"route": "SQL", "intent": "program", "standalone_query": q,
                "entities": {"course_codes": [], "person_names": [], "semester": None,
                             "plan": plan},
                "program_filter": progs, "needs_image": True,
                "confidence": 0.9, "decided_by": "fastpath:ขอดูผังหลักสูตร"}

    if TOTAL_CREDITS_RE.search(q) and not sem:
        return {"route": "SQL", "intent": "program", "standalone_query": q,
                "entities": {"course_codes": [], "person_names": [], "semester": None,
                             "plan": plan},
                "program_filter": progs, "needs_image": False,
                "confidence": 0.9, "decided_by": "fastpath:ถามหน่วยกิตรวม"}

    # มีคำว่าจบ (จบไป/จบแล้ว) = ถามอาชีพแน่ ยกเว้น "โปรเจกต์จบ/โครงงานจบ" ซึ่งเป็นเรื่องระหว่างเรียน
    after_grad = re.search(r"(?<!โปรเจกต์)(?<!โปรเจค)(?<!โครงงาน)จบ", q)
    if CAREER_RE.search(q) and not (NOT_CAREER_RE.search(q) and not after_grad):
        return {"route": "VECTOR", "intent": "career", "standalone_query": q,
                "entities": {}, "program_filter": progs, "needs_image": False,
                "confidence": 0.85, "decided_by": "fastpath:ถามเรื่องอาชีพ"}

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

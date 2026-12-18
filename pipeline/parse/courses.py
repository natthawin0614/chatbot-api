"""
รวมรายวิชาจากทุกแหล่ง → ตารางเดียวที่ query ได้

แหล่งข้อมูล 3 แบบ ต้องอ่านคนละวิธี:
  1. ตาราง Markdown จาก Tier 1  (ดึงจาก text layer — เชื่อถือได้ 100%)
  2. ตาราง HTML จาก Tier 2      (VLM อ่านจากภาพสแกน)
  3. JSON แผนการเรียน 3 ภาพ     (VLM อ่าน layout + สี)

ทำไมต้องเป็นตาราง: "01236611 คือวิชาอะไร" "เทอม 3/1 เรียนกี่หน่วยกิต"
คือการค้นทะเบียนกับการบวกเลข ไม่ใช่การค้นความหมาย
ตอบด้วย SQL ได้คำตอบเดิมทุกครั้งและบวกเลขไม่ผิด ต่างจากการหวังให้ LLM รวมเองจาก context

ใช้: python -m pipeline.parse.courses
ผล : store/courses.json
"""
from __future__ import annotations

import io
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

from bs4 import BeautifulSoup

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
TIER01 = ROOT / "store" / "extracted_tier01.json"
TIER2 = ROOT / "store" / "extracted_tier2.json"
OUT_PATH = ROOT / "store" / "courses.json"
PROG_PATH = ROOT / "store" / "programs.json"

# แต่ละไฟล์ต้นทางคือคนละหลักสูตร ต้องแยกให้ขาด ไม่งั้นตอบข้ามหลักสูตรกัน
PROGRAMS = {
    "ข้อมูลสรุป-หลักสูตรIoT-2565": ("iot_bachelor_2565", "วศ.บ. วิศวกรรมระบบไอโอทีและสารสนเทศ (2565)"),
    "ปร.ด. เอไอโอที":              ("grad_aiot_2568", "ปร.ด./วศ.ม. เอไอโอทีและสารสนเทศ (2568)"),
    "โครงการหลักสูตรควบ":          ("dual_degree_2566", "หลักสูตรควบ 2 ปริญญา IoT + ฟิสิกส์อุตสาหกรรม (2566)"),
    "หลักสูตรรวมไอโอที1ปริ":        ("iot_bachelor_2569", "วศ.บ. วิศวกรรมระบบไอโอทีและสารสนเทศ (2569)"),
    "หลักสูตรรวมไอโอที2ปริ":        ("dual_degree_2569", "หลักสูตรควบ 2 ปริญญา (2569)"),
    "คอมและไอโอทีต่อเนื่อง":        ("cs_iot_cont_2569", "วศ.บ. วิศวกรรมคอมพิวเตอร์และไอโอที ต่อเนื่อง (2569)"),
    "มคอ2-ปป2569":                 ("iot_bachelor_2569", "วศ.บ. วิศวกรรมระบบไอโอทีและสารสนเทศ (2569)"),
}

CODE_RE = re.compile(r"^\s*(\d{8})\s*$")
CODE_ANY_RE = re.compile(r"(?<!\d)(\d{8})(?!\d)")
CREDIT_RE = re.compile(r"(\d+)\s*\(\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)\s*\)")
CREDIT_PLAIN_RE = re.compile(r"^\s*(\d+)\s*$")
SEMESTER_RE = re.compile(r"ปีที่\s*(\d)\s*ภาค(?:การศึกษา|เรียน)ที่\s*(\d)")
LATIN_START_RE = re.compile(r"[A-Z][A-Z0-9 &.,'\-/()]{3,}$")


def program_of(source_file: str) -> tuple[str, str]:
    for hint, (pid, name) in PROGRAMS.items():
        if hint in source_file:
            return pid, name
    return "unknown", source_file


def norm_semester(value: str | None) -> str | None:
    """
    ทำให้รูปแบบภาคเรียนเป็นแบบเดียวกันทั้งระบบ

    VLM คืนมาหลายแบบ — "SEM 1/1", "1/1", "SEM 3/3" — ถ้าไม่ทำให้ตรงกัน
    คำถาม "เทอม 3/1 เรียนอะไร" จะหาไม่เจอในบางหลักสูตร
    """
    if not value:
        return None
    v = unicodedata.normalize("NFC", str(value)).strip()
    v = re.sub(r"^(SEM|SEMESTER|เทอม|ภาคเรียนที่)\s*", "", v, flags=re.IGNORECASE).strip()
    m = re.match(r"^(\d)\s*[/\-]\s*(\d)$", v)
    return f"{m.group(1)}/{m.group(2)}" if m else (v or None)


THAI_RE = re.compile(r"[฀-๿]")


def split_name(raw: str) -> tuple[str, str]:
    """
    แยกชื่อไทยกับอังกฤษที่เขียนติดกัน เช่น 'แคลคูลัส 1 CALCULUS 1'

    ต้องเช็คก่อนว่ามีอักษรไทยไหม ไม่งั้นชื่ออังกฤษล้วนอย่าง 'MICRO EMBED'
    จะโดนหั่นเป็น ไทย='MICRO' อังกฤษ='EMBED' แล้วชื่อวิชาหายไปครึ่งหนึ่ง
    """
    text = " ".join(unicodedata.normalize("NFC", raw).split())
    if not text:
        return "", ""
    if not THAI_RE.search(text):          # ไม่มีอักษรไทยเลย = เป็นชื่ออังกฤษทั้งก้อน
        return "", text
    m = re.search(r"\s([A-Z][A-Z0-9 &.,'\-/()]{3,})$", text)
    if m:
        return text[: m.start()].strip(), m.group(1).strip()
    return text, ""


def parse_credits(cell: str) -> tuple[int | None, str | None]:
    m = CREDIT_RE.search(cell)
    if m:
        return int(m.group(1)), f"{m.group(2)}-{m.group(3)}-{m.group(4)}"
    m = CREDIT_PLAIN_RE.match(cell.strip())
    return (int(m.group(1)), None) if m else (None, None)


def row_to_course(cells: list[str]) -> dict | None:
    """แถวตารางหนึ่งแถว → เรคคอร์ดวิชา ถ้าหารหัส 8 หลักไม่เจอถือว่าไม่ใช่แถววิชา"""
    code = None
    code_idx = -1
    for i, c in enumerate(cells):
        m = CODE_RE.match(c)
        if m:
            code, code_idx = m.group(1), i
            break
    if code is None:
        return None

    rest = cells[code_idx + 1:]
    credits = lls = None
    name_cell = ""
    for c in rest:
        cr, l = parse_credits(c)
        if cr is not None and CREDIT_RE.search(c):
            credits, lls = cr, l
        elif len(c.strip()) > 3 and not name_cell:
            name_cell = c
    if credits is None:
        for c in rest:
            cr, l = parse_credits(c)
            if cr is not None:
                credits, lls = cr, l
                break

    name_th, name_en = split_name(name_cell)
    return {"code": code, "name_th": name_th, "name_en": name_en,
            "credits": credits, "lec_lab_self": lls}


def md_rows(text: str) -> list[list[str]]:
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|") or set(line) <= set("|- :"):
            continue
        rows.append([c.strip() for c in line.strip("|").split("|")])
    return rows


def html_rows(html: str) -> list[list[str]]:
    rows = []
    for tr in BeautifulSoup(html, "html.parser").find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"], recursive=False)]
        if cells:
            rows.append(cells)
    return rows


def from_tables(pages: list[dict], reader) -> list[dict]:
    out = []
    for page in pages:
        pid, pname = program_of(page["source_file"])
        sem = None
        m = SEMESTER_RE.search(page["content"])
        if m:
            sem = f"{m.group(1)}/{m.group(2)}"
        for cells in reader(page["content"]):
            rec = row_to_course(cells)
            if not rec:
                continue
            rec.update({
                "program_id": pid, "program_name": pname,
                "semester": sem, "category": None, "plan": None,
                "source_file": page["source_file"],
                "source_page": page.get("printed_page") or page["page_number"],
                "origin": page["tier"],
            })
            out.append(rec)
    return out


GROUP_RE = re.compile(r"^(กลุ่มวิชา|หมวดวิชา|วิชา(?:บังคับ|เลือก))")


def text_courses(text: str) -> list[dict]:
    """
    ดึงรายวิชาจากหน้าที่ไม่ได้เป็นตาราง

    เอกสารหลักสูตรจำนวนมากพิมพ์รายวิชาเป็นบล็อกเรียงลงมา ไม่ได้ตีตาราง:
        01006012 / การเขียนโปรแกรมคอมพิวเตอร์ / 3 (2-2-5) / COMPUTER PROGRAMMING
    ถ้าอ่านแต่ตาราง จะพลาดวิชาไปเกินครึ่งของบางเล่ม

    กันอ่านมั่ว: ยอมรับเฉพาะรหัสที่มีรูปแบบหน่วยกิต n(n-n-n) ตามมาใกล้ ๆ
    ไม่งั้นเลข 8 หลักอื่นในเอกสาร เช่น เลขที่หนังสือ จะกลายเป็นวิชาไปด้วย
    """
    lines = [l.strip() for l in text.splitlines()]
    out: list[dict] = []
    group: str | None = None

    for i, line in enumerate(lines):
        if GROUP_RE.match(line):
            group = line
            continue
        m = CODE_RE.match(line)
        if not m:
            continue

        name_th = name_en = ""
        credits = lls = None
        for nxt in (x for x in lines[i + 1: i + 12] if x):
            if CODE_RE.match(nxt):
                break
            cm = CREDIT_RE.search(nxt)
            if cm and credits is None:
                credits = int(cm.group(1))
                lls = f"{cm.group(2)}-{cm.group(3)}-{cm.group(4)}"
            elif LATIN_START_RE.match(nxt) and not name_en:
                name_en = nxt
            elif not name_th and not cm:
                name_th = nxt

        if credits is None:          # ไม่มีหน่วยกิตกำกับ = ไม่ใช่รายวิชา
            continue
        out.append({"code": m.group(1), "name_th": name_th, "name_en": name_en,
                    "credits": credits, "lec_lab_self": lls, "category": group})
    return out


def from_text_pages(pages: list[dict]) -> list[dict]:
    out = []
    for page in pages:
        pid, pname = program_of(page["source_file"])
        sem = None
        m = SEMESTER_RE.search(page["content"])
        if m:
            sem = f"{m.group(1)}/{m.group(2)}"
        for rec in text_courses(page["content"]):
            rec.update({
                "program_id": pid, "program_name": pname,
                "semester": sem, "plan": None,
                "source_file": page["source_file"],
                "source_page": page.get("printed_page") or page["page_number"],
                "origin": page["tier"] + "_text",
            })
            out.append(rec)
    return out


PROGRAM_META: dict[str, dict] = {}


def from_curriculum(pages: list[dict]) -> list[dict]:
    out = []
    for page in pages:
        # ภาพแผนการเรียนจงใจมีวิชาเลือกซ้ำกันหลายช่อง เช่น ELECTIVE 0123xxxx สามตัว
        # หมายความว่า "ต้องเลือกเรียน 3 ตัว" ไม่ใช่ข้อมูลซ้ำ จึงนับลำดับช่องไว้กันถูกยุบรวม
        slot_count: Counter = Counter()
        pid, pname = program_of(page["source_file"])
        try:
            data = json.loads(page["content"])
        except json.JSONDecodeError:
            print(f"   ⚠️  อ่าน JSON ไม่ได้: {page['source_file']}")
            continue
        # หน่วยกิตรวมที่หลักสูตรประกาศไว้ ต้องเก็บแยก ห้ามให้บอตบวกเอาเองจากรายวิชา
        # เพราะ PLAN 1 กับ PLAN 2 เป็นทางเลือก เรียนแค่แผนเดียว บวกทุกแถวจะเกินจริง
        PROGRAM_META[pid] = {
            "program_id": pid,
            "program_name": data.get("program") or pname,
            "total_credits": data.get("total_credits"),
            "plans": data.get("plans") or [],
            "source_file": page["source_file"],
        }
        for c in data.get("courses", []):
            name_th, name_en = split_name(str(c.get("name", "")))
            code = str(c.get("code", "")).strip()
            sem_key = norm_semester(c.get("semester"))
            slot_count[(sem_key, code)] += 1
            out.append({
                "slot": slot_count[(sem_key, code)],
                "code": code,
                "name_th": name_th, "name_en": name_en,
                "credits": c.get("credits"), "lec_lab_self": None,
                "program_id": pid,
                "program_name": data.get("program") or pname,
                "semester": sem_key,
                "category": c.get("category"), "plan": c.get("plan"),
                "source_file": page["source_file"], "source_page": 1,
                "origin": "curriculum_json",
            })
    return out


def dedupe(rows: list[dict]) -> tuple[list[dict], int]:
    """
    วิชาเดียวกันในหลักสูตรเดียวกันอาจโผล่หลายหน้า — รวมเป็นแถวเดียว
    เก็บแถวที่ข้อมูลครบที่สุดไว้ แล้วเติมช่องที่ขาดจากแถวอื่น
    (วิชารหัสเดียวกันแต่คนละหลักสูตร ถือเป็นคนละแถว เพราะหน่วยกิต/เทอมอาจต่างกัน)
    """
    best: dict[tuple, dict] = {}
    dropped = 0
    for r in rows:
        # วิชาเลือกใช้รหัสสมมติซ้ำกัน เช่น 0123xxxx โผล่ได้หลายตัวในเทอมเดียว
        # ถ้ายุบตามรหัสอย่างเดียวจะกลืนวิชาเลือกหายไป ต้องเอาชื่อมาช่วยแยกด้วย
        is_placeholder = not r["code"].isdigit()
        name_part = (r.get("name_en") or r.get("name_th") or "").upper() if is_placeholder else ""
        key = (r["program_id"], r["code"], r["semester"], name_part, r.get("slot"), r.get("plan"))
        cur = best.get(key)
        if cur is None:
            best[key] = r
            continue
        dropped += 1
        score = lambda x: sum(1 for f in ("name_th", "name_en", "credits", "lec_lab_self", "category") if x.get(f))
        keep, other = (r, cur) if score(r) > score(cur) else (cur, r)
        for f in ("name_th", "name_en", "credits", "lec_lab_self", "category", "plan"):
            if not keep.get(f) and other.get(f):
                keep[f] = other[f]
        best[key] = keep
    return list(best.values()), dropped


def main() -> None:
    for p in (TIER01, TIER2):
        if not p.exists():
            raise SystemExit(f"ยังไม่มี {p.name} — รันขั้นสกัดข้อมูลให้ครบก่อน")

    t01 = json.loads(TIER01.read_text(encoding="utf-8"))["pages"]
    t2 = json.loads(TIER2.read_text(encoding="utf-8"))["pages"]

    rows: list[dict] = []
    rows += from_tables([p for p in t01 if p.get("n_tables")], md_rows)
    n_md = len(rows)
    rows += from_tables([p for p in t2 if p["kind"] == "page_markdown" and "<table" in p["content"]], html_rows)
    n_html = len(rows) - n_md
    rows += from_curriculum([p for p in t2 if p["kind"] == "curriculum_json"])
    n_json = len(rows) - n_md - n_html
    # หน้าที่ไม่ได้เป็นตาราง — รายวิชาพิมพ์เรียงลงมาเฉย ๆ
    rows += from_text_pages([p for p in t01 if not p.get("n_tables")])
    rows += from_text_pages([p for p in t2 if p["kind"] == "page_markdown" and "<table" not in p["content"]])
    n_text = len(rows) - n_md - n_html - n_json

    courses, dropped = dedupe(rows)
    courses.sort(key=lambda c: (c["program_id"], c["semester"] or "9/9", c["code"]))
    for i, c in enumerate(courses, 1):
        c["id"] = f"c{i:04d}"

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with io.open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump({"count": len(courses), "courses": courses}, f, ensure_ascii=False, indent=2)

    with io.open(PROG_PATH, "w", encoding="utf-8") as f:
        json.dump({"count": len(PROGRAM_META), "programs": list(PROGRAM_META.values())},
                  f, ensure_ascii=False, indent=2)

    print("\n" + "═" * 62)
    print(f"อ่านแถววิชาได้ {len(rows)} แถว  (ตาราง Markdown {n_md} · ตาราง HTML {n_html} · "
          f"แผนการเรียน {n_json} · ข้อความล้วน {n_text})")
    print(f"รวมแถวซ้ำ {dropped} แถว → เหลือ {len(courses)} วิชา")
    print("═" * 62)

    print("\nแยกตามหลักสูตร:")
    for pid, n in Counter(c["program_id"] for c in courses).most_common():
        name = next((c["program_name"] for c in courses if c["program_id"] == pid), pid)
        print(f"   {n:>4}  {pid:<20} {name[:44]}")

    have = lambda f: sum(1 for c in courses if c.get(f))
    print(f"\nความครบของข้อมูล (จาก {len(courses)} วิชา):")
    for f, label in (("name_th", "ชื่อไทย"), ("name_en", "ชื่ออังกฤษ"),
                     ("credits", "หน่วยกิต"), ("lec_lab_self", "บรรยาย-ปฏิบัติ-ศึกษาเอง"),
                     ("semester", "ภาคเรียน"), ("category", "หมวดวิชา")):
        n = have(f)
        print(f"   {label:<26} {n:>4}/{len(courses)}  {'█' * int(24 * n / max(len(courses), 1))}")

    sem = Counter(c["semester"] for c in courses if c["semester"])
    print(f"\nภาคเรียนที่พบ: {', '.join(sorted(sem))}")
    if PROGRAM_META:
        print("\nหน่วยกิตรวมที่หลักสูตรประกาศไว้ — ใช้ตอบแทนการบวกเอง:")
        for m in PROGRAM_META.values():
            plans = f" · {' / '.join(m['plans'])}" if m["plans"] else ""
            print(f"   {m['program_id']:<20} {m['total_credits']} หน่วยกิต{plans}")
        print("   (บวกทุกแถวเองจะเกินจริง เพราะแต่ละแผนเป็นทางเลือก ไม่ได้เรียนทั้งคู่)")

    print(f"\nบันทึกที่ {OUT_PATH.relative_to(ROOT)} และ {PROG_PATH.name}")


if __name__ == "__main__":
    main()

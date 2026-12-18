"""
ตอบคำถามที่เป็นการค้นทะเบียน — ไม่ผ่านการค้นด้วยความหมาย ไม่ผ่าน LLM

คำถามอย่าง "01236611 คือวิชาอะไร" "เทอม 3/1 เรียนกี่หน่วยกิต" "อีเมลอาจารย์X"
คือการ query ตาราง คำตอบตายตัว เร็วกว่า 20 เท่า และไม่มีทางแต่งเรื่องขึ้นมาเอง

ใช้ทดสอบ: python -m app.retrieve.sql_lookup course 01236611
          python -m app.retrieve.sql_lookup semester iot_bachelor_2569 3/1
          python -m app.retrieve.sql_lookup person ปิติเขต
          python -m app.retrieve.sql_lookup program iot_bachelor_2569
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "store" / "iote.db"


def _con() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def find_course(code: str) -> list[dict]:
    """หาวิชาจากรหัส — รหัสเดียวอาจอยู่หลายหลักสูตร คืนทุกแถวให้ผู้เรียกเลือกเอง"""
    with _con() as con:
        rows = con.execute("""
            SELECT c.*, p.name AS program_name
            FROM courses c LEFT JOIN programs p USING(program_id)
            WHERE c.code = ? ORDER BY c.verified DESC, c.program_id""", (code,)).fetchall()
    return [dict(r) for r in rows]


_NAME_STOP = {"AND", "THE", "FOR", "WITH", "TO", "OF", "IN", "ON", "A",
              "วิชา", "รายวิชา", "เรียน", "เทอม"}
# ทะเบียนเก็บชื่อวิชาปนกันสองแบบ: ย่อจากผังหลักสูตร ("INTRO IOT") และเต็มจากเอกสาร
# ("INTRODUCTION TO INTERNET OF THINGS") — ขยายคำที่เจอบ่อยให้จับได้ทั้งสองแบบ
_NAME_ALIASES = {"INTERNET OF THINGS": "IOT", "INTRODUCTION": "INTRO",
                 "LABORATORY": "LAB", "ARTIFICIAL INTELLIGENCE": "AI",
                 # หลักสูตร 2569 มีแต่ชื่ออังกฤษ ถามเป็นไทยจึงต้องแปลงคำที่เจอบ่อย
                 "แคลคูลัส": "CALCULUS", "ฟิสิกส์": "PHYSICS PHYS", "คณิตศาสตร์": "MATH",
                 "ภาษาอังกฤษ": "ENGLISH ENG", "โปรแกรมมิ่ง": "PROGRAMMING PROG",
                 "การเขียนโปรแกรม": "PROGRAMMING PROG", "สหกิจ": "CO-OP COOP",
                 "โครงงาน": "PROJECT", "ไอโอที": "IOT", "วงจร": "CIRCUIT CIRCUITS",
                 "ไฟฟ้า": "ELECTRICAL ELEC", "ดิจิทัล": "DIGITAL", "เครือข่าย": "NETWORK NETWORKS",
                 "ฐานข้อมูล": "DATABASE", "ความปลอดภัย": "SECURITY", "ไร้สาย": "WIRELESS",
                 # เพิ่ม 13 ธ.ค. 2569 — คำที่นักเรียนใช้ถาม แต่เดิมหาวิชา 2569 ไม่เจอ
                 # (ถาม "วิชาไซเบอร์" / "มีวิชา AI ไหม" แล้วบอตตอบว่าไม่มี ทั้งที่มี CYB SECU, AIOT)
                 "ไซเบอร์": "CYBER", "ปัญญาประดิษฐ์": "AI", "เอไอ": "AI", "คลาวด์": "CLOUD",
                 "ฝึกงาน": "TRAINING", "ฝังตัว": "EMBEDDED", "ไมโครคอนโทรลเลอร์": "MICROCONTROLLER",
                 "เซนเซอร์": "SENSOR", "โครงสร้างข้อมูล": "DATA STRUCTURE", "อัลกอริทึม": "ALGORITHM",
                 "ความน่าจะเป็น": "PROBABILITY", "สถิติ": "STATISTICS", "แอปพลิเคชัน": "APPLICATION",
                 "มือถือ": "MOBILE", "โมบาย": "MOBILE", "ระบบปฏิบัติการ": "OPERATING",
                 "สัมมนา": "SEMINAR", "อุตสาหกรรม": "INDUSTRIAL", "ต่างประเทศ": "ABROAD OVERSEAS",
                 "เขียนแบบ": "DRAWING", "เว็บ": "WEB", "แมชชีนเลิร์นนิง": "AI",
                 "MACHINE LEARNING": "AI"}

# ชื่อวิชาหลักสูตร 2569 เป็นตัวย่อจากผังหลักสูตร ("CYB SECU", "AIOT") ไม่มีชื่อไทยหรือชื่อเต็ม
# ขยายตัวย่อในชื่อวิชาให้เป็นคำเต็มก่อนเทียบ คำค้นแบบเต็ม/แปลจากไทยจึงตรงได้
_ABBR_EXPAND = {"CYB": "CYBER", "SECU": "SECURITY", "AIOT": "AI IOT ARTIFICIAL INTELLIGENCE OF THINGS", "IIOT": "INDUSTRIAL IOT",
                "DATACOM": "DATA COMMUNICATION", "PROG": "PROGRAMMING", "STRUCT": "STRUCTURE",
                "ST": "STRUCTURE", "ALGO": "ALGORITHM", "MICRO": "MICROCONTROLLER",
                "EMBED": "EMBEDDED", "MOB": "MOBILE", "APP": "APPLICATION", "DEV": "DEVELOPMENT",
                "OS": "OPERATING SYSTEM", "ORG": "ORGANIZATION", "SEN": "SENSOR",
                "PHYS": "PHYSICS", "STAT": "STATISTICS", "PROB": "PROBABILITY",
                "DISCR": "DISCRETE", "MATH": "MATHEMATICS", "CIR": "CIRCUIT", "CIRCT": "CIRCUIT",
                "TRNG": "TRAINING", "STDY": "STUDY", "ABRD": "ABROAD", "OVRSEA": "OVERSEAS",
                "IND": "INDUSTRIAL", "NETWRK": "NETWORK", "NET": "NETWORK", "ANA": "ANALYSIS",
                "ANAL": "ANALYSIS", "PRINC": "PRINCIPLES", "PLC": "PROGRAMMABLE LOGIC CONTROLLER",
                "OOP": "OBJECT ORIENTED PROGRAMMING", "SYS": "SYSTEM", "DIGI": "DIGITAL",
                "SEMICON": "SEMICONDUCTOR", "EMAG": "ELECTROMAGNETIC", "MODER": "MODERN",
                "OPT": "OPTICS", "TR": "TRANSDUCER", "DE": "DESIGN"}


def expand_abbr(name_en: str | None) -> str:
    """
    ชื่อวิชาแบบขยายตัวย่อ ใช้แสดงให้ LLM อ่าน — คืน "" ถ้าไม่มีอะไรให้ขยาย
    เช่น "CYB SECU" → "CYBER SECURITY" · "AIOT" → "ARTIFICIAL INTELLIGENCE OF THINGS"
    (เคยเจอ: ส่ง "AIOT" ไปให้ LLM แล้วมันตอบว่าหลักสูตรไม่มีวิชา AI)
    """
    words = re.split(r"[\s,()/&-]+", (name_en or "").upper())
    out, changed = [], False
    for w in words:
        full = _ABBR_EXPAND.get(w)
        if full:
            changed = True
            # AIOT ขยายไว้หลายแบบเพื่อการค้น — แสดงแค่ชื่อเต็มอันเดียวพอ
            out.append("ARTIFICIAL INTELLIGENCE OF THINGS (AI + IoT)" if w == "AIOT" else full)
        elif w:
            out.append(w)
    return " ".join(out) if changed else ""


def find_course_by_name(name: str, limit: int = 8) -> list[dict]:
    """
    หาวิชาจากชื่อ (ไทยหรืออังกฤษ ย่อหรือเต็ม) — ให้คะแนนตามจำนวนคำที่ตรง
    ต้องตรงอย่างน้อยครึ่งหนึ่งของคำค้น กันชื่อที่บังเอิญมีคำว่า "SYSTEM" เหมือนกันมาปน
    """
    split = lambda s: [w for w in re.split(r"[\s,()/-]+", s)  # noqa: E731
                       if (len(w) >= 2 or w.isdigit()) and w not in _NAME_STOP]
    q = name.upper()
    original = split(q)
    for full, short in _NAME_ALIASES.items():
        if full in q:
            q += " " + short
    words = split(q)
    if not words:
        return []
    with _con() as con:
        rows = [dict(r) for r in con.execute("""
            SELECT c.*, p.name AS program_name
            FROM courses c LEFT JOIN programs p USING(program_id)""")]
    # เกณฑ์คิดจากคำที่ผู้ใช้พิมพ์จริง ไม่นับคำย่อที่เติมเข้าไป ไม่งั้นชื่อย่อจะไม่ผ่านเกณฑ์
    need = max(1, (len(set(original)) + 1) // 2)
    scored = []
    for r in rows:
        en = (r['name_en'] or '').upper()
        en += " " + " ".join(_ABBR_EXPAND.get(w, "") for w in re.split(r"[\s,()/&-]+", en))
        hay = f" {en} {r['name_th'] or ''} "
        hay_words = set(re.split(r"[\s,()/&-]+", hay))
        # คำภาษาอังกฤษต้องตรงทั้งคำ ("AI" ไม่ตรง "AIR") ภาษาไทยไม่มีเว้นวรรคจึงใช้ substring
        # AIOT ถูกขยายเป็น "AI IOT" ข้างบน ถาม "วิชา AI" จึงเจอวิชา AIoT — ตั้งใจ เพราะเป็นวิชา AI จริง
        score = sum(1 for w in set(words)
                    if (w in hay_words if w.isascii() else w in hay))
        if score >= need:
            scored.append((score, r))
    scored.sort(key=lambda x: (-x[0], -(x[1]["verified"] or 0), x[1]["program_id"] or ""))
    out, seen = [], set()
    for _, r in scored:   # ทะเบียนมีแถวซ้ำ (รหัส+หลักสูตรเดียวกันจากหลายแหล่ง) เก็บแถวแรกพอ
        key = (r["code"], r["program_id"])
        if key not in seen:
            seen.add(key)
            out.append(r)
        if len(out) >= limit:
            break
    return out


def plan_courses(program_id: str) -> dict[str, list[dict]]:
    """วิชาที่ต่างกันตามแผนการเรียน (เช่น แผนโครงงาน vs สหกิจ) แยกตามแผน"""
    with _con() as con:
        rows = [dict(r) for r in con.execute("""
            SELECT plan, semester, code, name_en, name_th, credits, choice_group
            FROM courses WHERE program_id = ? AND plan IS NOT NULL AND plan != ''
            ORDER BY plan, semester""", (program_id,))]
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["plan"], []).append(r)
    return out


def semester_plan(program_id: str, semester: str, plan: str | None = None) -> dict:
    """
    รายวิชาของภาคเรียนหนึ่ง พร้อมหน่วยกิตที่ถูกต้อง

    สำคัญ: วิชาที่อยู่ choice_group เดียวกันคือทางเลือก เรียนแค่ตัวเดียว
    ถ้าบวกหน่วยกิตทุกแถวจะได้ตัวเลขเกินจริง เช่น เทอม 4/1 แผน CO-OP
    มี CO-OP / STDY ABRD / OVRSEA TRNG อย่างละ 6 หน่วยกิต แต่เรียนจริงแค่ 6 ไม่ใช่ 18
    """
    sql = "SELECT * FROM courses WHERE program_id = ? AND semester = ?"
    params: list = [program_id, semester]
    if plan:
        sql += " AND (plan LIKE ? OR plan IS NULL)"
        params.append(f"%{plan}%")
    with _con() as con:
        rows = [dict(r) for r in con.execute(sql + " ORDER BY plan, code", params)]

    credits = 0
    seen_groups: set[str] = set()
    for r in rows:
        g = r.get("choice_group")
        if g:
            if g in seen_groups:
                continue          # นับกลุ่มตัวเลือกเพียงครั้งเดียว
            seen_groups.add(g)
        credits += r.get("credits") or 0

    return {
        "program_id": program_id, "semester": semester, "plan": plan,
        "courses": rows, "n_rows": len(rows),
        "credits": credits,
        "choice_groups": sorted(seen_groups),
    }


def program_info(program_id: str) -> dict | None:
    with _con() as con:
        row = con.execute("SELECT * FROM programs WHERE program_id = ?", (program_id,)).fetchone()
        if not row:
            return None
        info = dict(row)
        info["plans"] = json.loads(info["plans"] or "[]")
        info["n_courses"] = con.execute(
            "SELECT count(*) FROM courses WHERE program_id = ?", (program_id,)).fetchone()[0]
        info["semesters"] = [r[0] for r in con.execute(
            "SELECT DISTINCT semester FROM courses WHERE program_id = ? AND semester IS NOT NULL "
            "ORDER BY semester", (program_id,))]
        asset = con.execute(
            "SELECT path, caption FROM assets WHERE program_id = ? AND kind='curriculum_map'",
            (program_id,)).fetchone()
        info["curriculum_map"] = dict(asset) if asset else None
    return info


def find_person(name: str) -> list[dict]:
    """
    ค้นอาจารย์จากชื่อบางส่วน ไทยหรืออังกฤษก็ได้ พร้อมรูปสำหรับส่งกลับ

    ลองชื่อเต็มก่อน ถ้าไม่เจอค่อยตัดคำนำหน้าแล้วใช้แค่ชื่อต้น — router มักส่งมาทั้ง
    "ผศ. ดร. สุธีรา พันธ์ธีรานุรักษ์" ที่เว้นวรรคหรือสะกดนามสกุลไม่ตรงทะเบียนเป๊ะ
    """
    core = re.sub(r"^((นางสาว|น\.ส|ศ|รศ|ผศ|อ|ดร|นาย|นาง|อาจารย์|Asst|Assoc|Prof|Dr)\.?\s*)+",
                  "", name.strip(), flags=re.IGNORECASE)
    tries = [name.strip()] + ([core.split()[0]] if core.split() else [])
    rows = []
    with _con() as con:
        for t in tries:
            if len(t) < 2:
                continue
            like = f"%{t}%"
            rows = con.execute("""
                SELECT p.*, a.path AS photo_path, a.caption AS photo_caption
                FROM people p LEFT JOIN assets a ON a.person_id = p.id
                WHERE p.name_th LIKE ? OR p.name_en LIKE ?
                ORDER BY p.name_th""", (like, like)).fetchall()
            if rows:
                break
        if not rows and core.split():
            # สะกดผิดเล็กน้อย ("พิกุนแก้ว" "ปิติเขด") — LIKE ต้องตรงทุกตัวอักษรจึงไม่เจอ
            # เทียบความคล้ายกับชื่อต้นและนามสกุลทุกคน รับเฉพาะที่ใกล้มาก (0.8) และชนะอันดับสองชัดเจน
            import difflib
            want = core.split()[0]
            scored = []
            for pid, nth in con.execute("SELECT id, name_th FROM people"):
                parts = re.sub(r"^((นางสาว|น\.ส|ศ|รศ|ผศ|อ|ดร|นาย|นาง)\.?\s*)+", "", nth or "").split()
                best = max((difflib.SequenceMatcher(None, want, p).ratio() for p in parts), default=0)
                scored.append((best, pid))
            scored.sort(reverse=True)
            if scored and scored[0][0] >= 0.8 and (len(scored) < 2 or scored[0][0] - scored[1][0] >= 0.1):
                rows = con.execute("""
                    SELECT p.*, a.path AS photo_path, a.caption AS photo_caption
                    FROM people p LEFT JOIN assets a ON a.person_id = p.id
                    WHERE p.id = ?""", (scored[0][1],)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        for f in ("education", "expertise", "research"):
            d[f] = json.loads(d[f] or "[]")
        out.append(d)
    return out


def people_by_dept(dept: str) -> list[dict]:
    with _con() as con:
        rows = con.execute(
            "SELECT name_th, name_en, title, email, photo FROM people WHERE dept = ? ORDER BY name_th",
            (dept,)).fetchall()
    return [dict(r) for r in rows]


def all_people() -> list[dict]:
    """ทะเบียนอาจารย์และบุคลากรทั้งหมด เรียงตามสังกัด แล้วตามชื่อ"""
    with _con() as con:
        rows = con.execute(
            "SELECT name_th, name_en, title, email, dept, expertise, photo FROM people "
            "ORDER BY COALESCE(dept, 'zz'), name_th").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["expertise"] = json.loads(d["expertise"] or "[]")
        out.append(d)
    return out


# วันที่ของข้อมูลในตาราง program_facts (store/program_facts.json) — เว็บภาควิชาเก็บมาเมื่อ 6 ก.ย. 2569
# ถ้าเก็บเว็บใหม่/แก้ตาราง ให้แก้บรรทัดนี้ด้วย บอตใช้บอกผู้ถามว่าข้อมูลเป็นของวันไหน
FACTS_AS_OF = "ข้อมูลเว็บภาควิชาเก็บเมื่อ 6 ก.ย. 2569 · ตรวจทานเมื่อ 14 ธ.ค. 2569"

FACT_TOPICS = {
    # หัวข้อที่ผู้ใช้ถาม → คำในคอลัมน์ key ของ program_facts
    "fee":       ("ค่าธรรมเนียม",),
    "admission": ("จำนวนรับ", "เกณฑ์คะแนน", "เปิดรับ", "ช่องทางสมัคร", "ผู้มีสิทธิ์สมัคร"),
    "dates":     ("เปิดรับ", "ช่องทางสมัคร"),   # วันรับสมัครจริงมาจาก app/retrieve/kmitl_admission.py
    "contact":   ("ที่ตั้ง", "โทรศัพท์", "อีเมล", "LINE", "Facebook", "เว็บไซต์"),
    "duration":  ("ระยะเวลา", "ชื่อปริญญา"),
}


def _fact_family(pid: str) -> str:
    """iot_bachelor_2565 → iot_bachelor (ข้อเท็จจริงเก็บไว้ที่ฉบับล่าสุดของแต่ละตระกูล)"""
    return re.sub(r"_\d{4}$", "", pid or "")


def program_facts(program_ids: list[str] | None = None, topics: list[str] | None = None) -> list[dict]:
    """
    ข้อเท็จจริงสั้น ๆ ที่ตรวจแล้ว (ค่าเทอม จำนวนรับ เกณฑ์คะแนน ที่ตั้ง ช่องทางติดต่อ ระยะเวลา)
    program_ids ว่าง = ทุกหลักสูตร · topics ว่าง = ทุกหัวข้อ · ข้อมูลระดับภาควิชาใช้ program_id = 'dept'
    """
    con = _con()
    try:
        rows = [dict(r) for r in con.execute(
            "SELECT f.program_id, f.key, f.value, f.note, f.source, p.name AS program_name "
            "FROM program_facts f LEFT JOIN programs p ON p.program_id = f.program_id "
            "ORDER BY f.rowid")]
    except sqlite3.OperationalError as e:      # ฐานข้อมูลเก่าที่ยังไม่มีตาราง program_facts
        if "no such table" not in str(e):
            raise
        return []
    finally:
        con.close()
    fams = {_fact_family(p) for p in (program_ids or [])}
    keys = [k for t in (topics or []) for k in FACT_TOPICS.get(t, ())]
    out = []
    for r in rows:
        if r["program_id"] != "dept" and fams and _fact_family(r["program_id"]) not in fams:
            continue
        if r["program_id"] == "dept" and topics and not {"contact", "admission", "dates"} & set(topics):
            continue
        if keys and not any(k in r["key"] for k in keys):
            continue
        out.append(r)
    return out


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd, *rest = sys.argv[1:]
    if cmd == "course":
        _print(find_course(rest[0]))
    elif cmd == "semester":
        r = semester_plan(rest[0], rest[1], rest[2] if len(rest) > 2 else None)
        print(f"\n{r['program_id']} เทอม {r['semester']}"
              f"{' แผน ' + r['plan'] if r['plan'] else ''}")
        print(f"  {r['n_rows']} แถว · รวม {r['credits']} หน่วยกิต")
        if r["choice_groups"]:
            print(f"  มีกลุ่มตัวเลือก: {r['choice_groups']} (นับครั้งเดียวต่อกลุ่ม)")
        for c in r["courses"]:
            tag = f"  [{c['choice_group']}]" if c["choice_group"] else ""
            print(f"    {c['code']:<10} {(c['name_en'] or c['name_th'] or '')[:32]:<34} "
                  f"{c['credits']}{tag}")
    elif cmd == "person":
        for p in find_person(rest[0]):
            print(f"\n{p['name_th']}  ({p['name_en']})")
            print(f"  ตำแหน่ง : {p['title']}")
            print(f"  อีเมล   : {p['email']}")
            print(f"  สังกัด  : {p['dept']}")
            print(f"  รูป     : {p['photo'] or '(ไม่มี)'}")
            if p["expertise"]:
                print(f"  เชี่ยวชาญ: {', '.join(p['expertise'][:4])}")
    elif cmd == "program":
        _print(program_info(rest[0]))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()

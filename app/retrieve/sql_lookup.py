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
    """ค้นอาจารย์จากชื่อบางส่วน ไทยหรืออังกฤษก็ได้ พร้อมรูปสำหรับส่งกลับ"""
    like = f"%{name}%"
    with _con() as con:
        rows = con.execute("""
            SELECT p.*, a.path AS photo_path, a.caption AS photo_caption
            FROM people p LEFT JOIN assets a ON a.person_id = p.id
            WHERE p.name_th LIKE ? OR p.name_en LIKE ?
            ORDER BY p.name_th""", (like, like)).fetchall()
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

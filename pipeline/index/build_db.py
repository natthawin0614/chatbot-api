"""
รวมข้อมูลทุกชั้นลง SQLite ไฟล์เดียว (store/iote.db)

ทำไมไฟล์เดียว: ตารางรายวิชา ทะเบียนอาจารย์ chunk ข้อความ และดัชนีค้นคำ
อยู่ด้วยกันหมด ไม่ต้องรันเซิร์ฟเวอร์ ไม่ต้องติดตั้งอะไรเพิ่ม
รุ่นน้องที่รับช่วงต่อ clone มาแล้วรันคำสั่งเดียวก็ได้ฐานข้อมูลครบ

การค้นคำ: ใช้ FTS5 tokenizer แบบ trigram
ภาษาไทยไม่มีเว้นวรรค tokenizer มาตรฐาน (unicode61) จึงค้นคำกลางประโยคไม่เจอเลย
แต่ trigram ตัดเป็นชุดสามอักขระ ทำให้ค้นคำไทยได้โดยไม่ต้องตัดคำก่อน
ทดสอบแล้ว: unicode61 หา "ไอโอที" ใน "วิศวกรรมไอโอทีและสารสนเทศ" ไม่เจอ · trigram เจอ

ใช้: python -m pipeline.index.build_db
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "store"
DB_PATH = STORE / "iote.db"

SCHEMA = """
PRAGMA journal_mode = WAL;

DROP TABLE IF EXISTS programs;
CREATE TABLE programs (
    program_id     TEXT PRIMARY KEY,
    name           TEXT,
    total_credits  INTEGER,
    plans          TEXT,      -- JSON array
    source         TEXT,
    verified       INTEGER DEFAULT 0
);

DROP TABLE IF EXISTS courses;
CREATE TABLE courses (
    id            TEXT PRIMARY KEY,
    code          TEXT,
    name_th       TEXT,
    name_en       TEXT,
    credits       INTEGER,
    lec_lab_self  TEXT,
    category      TEXT,
    program_id    TEXT,
    semester      TEXT,
    plan          TEXT,
    slot          INTEGER,
    choice_group  TEXT,       -- วิชาที่ choice_group เดียวกัน = เลือกเรียนอย่างใดอย่างหนึ่ง
    source_file   TEXT,
    source_page   INTEGER,
    origin        TEXT,
    verified      INTEGER DEFAULT 0,
    note          TEXT
);
CREATE INDEX idx_courses_code    ON courses(code);
CREATE INDEX idx_courses_program ON courses(program_id, semester);

DROP TABLE IF EXISTS people;
CREATE TABLE people (
    id         TEXT PRIMARY KEY,
    name_th    TEXT,
    name_en    TEXT,
    title      TEXT,
    email      TEXT,
    dept       TEXT,
    photo      TEXT,
    education  TEXT,   -- JSON array
    expertise  TEXT,
    research   TEXT
);
CREATE INDEX idx_people_dept ON people(dept);

DROP TABLE IF EXISTS chunks;
CREATE TABLE chunks (
    id           TEXT PRIMARY KEY,
    doc_type     TEXT,
    program_id   TEXT,
    source_label TEXT,
    source_file  TEXT,
    page_number  INTEGER,
    printed_page INTEGER,
    url          TEXT,
    extraction   TEXT,
    has_table    INTEGER,
    n_chars      INTEGER,
    content      TEXT,
    embed_text   TEXT,
    context      TEXT      -- บริบทนำหน้า (Contextual Retrieval) จาก store/chunk_context.json
);
CREATE INDEX idx_chunks_program ON chunks(program_id);
CREATE INDEX idx_chunks_type    ON chunks(doc_type);

DROP TABLE IF EXISTS assets;
CREATE TABLE assets (
    id         TEXT PRIMARY KEY,
    kind       TEXT,      -- person_photo | curriculum_map
    path       TEXT,
    caption    TEXT,
    person_id  TEXT,
    program_id TEXT
);

DROP TABLE IF EXISTS program_facts;
CREATE TABLE program_facts (
    program_id TEXT,      -- dept = ข้อมูลระดับภาควิชา
    key        TEXT,
    value      TEXT,      -- NULL = ไม่มีข้อมูล ให้บอตบอกตรง ๆ
    note       TEXT,
    source     TEXT
);
CREATE INDEX idx_facts_program ON program_facts(program_id);

DROP TABLE IF EXISTS chunks_fts;
CREATE VIRTUAL TABLE chunks_fts USING fts5(
    content, id UNINDEXED, tokenize='trigram'
);
"""


def load(name: str) -> dict:
    p = STORE / name
    if not p.exists():
        raise SystemExit(f"ไม่พบ {p.name} — ยังรันขั้นตอนก่อนหน้าไม่ครบ")
    return json.loads(p.read_text(encoding="utf-8"))


def verified_courses() -> dict[str, list[dict]]:
    """
    คำอ่านภาพที่ยืนยันแล้ว ใช้แทนผล VLM สำหรับหลักสูตรที่ตรวจซ้ำเรียบร้อย
    เฉพาะหลักสูตรที่มี courses จริงและระบุความเชื่อมั่นสูงเท่านั้น
    """
    p = STORE / "curriculum_verified.json"
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    return {prog["program_id"]: prog for prog in data["programs"] if prog.get("courses")}


def main() -> None:
    courses = load("courses.json")["courses"]
    programs = load("programs.json")["programs"]
    people = load("people.json")["people"]
    chunks = load("chunks.json")["chunks"]
    verified = verified_courses()

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)

    # ── หลักสูตร ───────────────────────────────────────────────────
    prog_rows = {p["program_id"]: {
        "program_id": p["program_id"], "name": p["program_name"],
        "total_credits": p.get("total_credits"),
        "plans": json.dumps(p.get("plans") or [], ensure_ascii=False),
        "source": p.get("source_file"), "verified": 0,
    } for p in programs}
    for pid, v in verified.items():
        prog_rows[pid] = {
            "program_id": pid, "name": v.get("title_th"),
            "total_credits": v.get("total_credits"),
            "plans": json.dumps(v.get("plans") or [], ensure_ascii=False),
            "source": v.get("source_image"), "verified": 1,
        }
    for c in courses:                       # เผื่อหลักสูตรที่ไม่มีในภาพ
        prog_rows.setdefault(c["program_id"], {
            "program_id": c["program_id"], "name": c["program_name"],
            "total_credits": None, "plans": "[]",
            "source": c["source_file"], "verified": 0,
        })
    con.executemany(
        "INSERT INTO programs VALUES (:program_id,:name,:total_credits,:plans,:source,:verified)",
        list(prog_rows.values()))

    # ── รายวิชา — หลักสูตรที่ยืนยันแล้วใช้คำอ่านภาพแทนผล VLM ────────
    rows, replaced = [], []
    for pid, prog in verified.items():
        replaced.append(pid)
        for i, c in enumerate(prog["courses"], 1):
            rows.append({
                "id": f"{pid}-v{i:03d}", "code": c["code"],
                "name_th": "", "name_en": c["name"],
                "credits": c.get("credits"), "lec_lab_self": None,
                "category": c.get("category"), "program_id": pid,
                "semester": c.get("semester"), "plan": c.get("plan"),
                "slot": c.get("slot"), "choice_group": c.get("choice_group"),
                "source_file": prog["source_image"], "source_page": 1,
                "origin": "verified_image_read", "verified": 1,
                "note": c.get("note") or c.get("needs_human_check"),
            })
    for c in courses:
        if c["program_id"] in replaced:
            continue
        rows.append({
            "id": c["id"], "code": c["code"], "name_th": c.get("name_th"),
            "name_en": c.get("name_en"), "credits": c.get("credits"),
            "lec_lab_self": c.get("lec_lab_self"), "category": c.get("category"),
            "program_id": c["program_id"], "semester": c.get("semester"),
            "plan": c.get("plan"), "slot": c.get("slot"), "choice_group": None,
            "source_file": c.get("source_file"), "source_page": c.get("source_page"),
            "origin": c.get("origin"), "verified": 0, "note": None,
        })
    con.executemany("""INSERT INTO courses VALUES
        (:id,:code,:name_th,:name_en,:credits,:lec_lab_self,:category,:program_id,
         :semester,:plan,:slot,:choice_group,:source_file,:source_page,:origin,:verified,:note)""", rows)

    # ── อาจารย์ ────────────────────────────────────────────────────
    con.executemany("""INSERT INTO people VALUES
        (:id,:name_th,:name_en,:title,:email,:dept,:photo,:education,:expertise,:research)""",
        [{**p,
          "education": json.dumps(p["education"], ensure_ascii=False),
          "expertise": json.dumps(p["expertise"], ensure_ascii=False),
          "research": json.dumps(p["research"], ensure_ascii=False)} for p in people])

    # ── chunk ข้อความ + ดัชนีค้นคำ ─────────────────────────────────
    con.executemany("""INSERT INTO chunks VALUES
        (:id,:doc_type,:program_id,:source_label,:source_file,:page_number,:printed_page,
         :url,:extraction,:has_table,:n_chars,:content,:embed_text,:context)""",
        [{**c, "has_table": int(c["has_table"]), "context": c.get("context"),
          "program_id": c.get("program_id"), "url": c.get("url"),
          "page_number": c.get("page_number"), "printed_page": c.get("printed_page")}
         for c in chunks])
    # ดัชนีคำรวมบริบทด้วย (contextual BM25) — เช่น ค้น "ค่าเทอม ป.ตรี" จะไม่ไปเจอระเบียบ ป.เอก ก่อน
    # เพราะบริบทของชิ้นนั้นบอกว่าเป็น "ข้อบังคับบัณฑิตศึกษา" ไม่ใช่ "ค่าเทอม ป.ตรี"
    con.executemany("INSERT INTO chunks_fts(content, id) VALUES (?,?)",
                    [(f"{c.get('context') or ''}\n{c['content']}", c["id"]) for c in chunks])

    # ── ข้อเท็จจริงสั้น ๆ ที่ต้องแม่น (ค่าเทอม จำนวนรับ ที่ตั้ง ...) ───────
    facts_file = STORE / "program_facts.json"
    if facts_file.exists():
        facts = json.loads(facts_file.read_text(encoding="utf-8"))["facts"]
        con.executemany("INSERT INTO program_facts VALUES (:program_id,:key,:value,:note,:source)",
                        [{"note": None, **f} for f in facts])
        print(f"   ข้อเท็จจริงหลักสูตร: {len(facts)} รายการ")

    # ── รูปที่บอตส่งกลับได้ ────────────────────────────────────────
    assets = []
    for p in people:
        if p.get("photo"):
            dept = "วิศวกรรม" if p["dept"] == "engineering" else "ฟิสิกส์อุตสาหกรรม"
            assets.append({
                "id": f"a-{p['id']}", "kind": "person_photo", "path": p["photo"],
                "caption": f"{p['name_th']} · {p.get('title') or 'อาจารย์'} · ภาควิชา{dept}",
                "person_id": p["id"], "program_id": None,
            })
    for prog in programs:
        assets.append({
            "id": f"a-map-{prog['program_id']}", "kind": "curriculum_map",
            "path": f"data source/{prog['source_file']}",
            "caption": f"แผนการเรียนตลอดหลักสูตร {prog['program_name']}",
            "person_id": None, "program_id": prog["program_id"],
        })
    con.executemany("INSERT INTO assets VALUES (:id,:kind,:path,:caption,:person_id,:program_id)", assets)

    con.commit()
    con.execute("VACUUM")

    print("\n" + "═" * 60)
    print(f"สร้างฐานข้อมูลแล้ว: {DB_PATH.relative_to(ROOT)}  ({DB_PATH.stat().st_size/1024/1024:.1f} MB)")
    print("═" * 60)
    for t in ("programs", "courses", "people", "chunks", "assets"):
        n = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        print(f"   {t:<12} {n:>6} แถว")
    nv = con.execute("SELECT count(*) FROM courses WHERE verified=1").fetchone()[0]
    print(f"\n   รายวิชาที่ยืนยันจากการอ่านภาพซ้ำ: {nv}")
    if replaced:
        print(f"   หลักสูตรที่ใช้คำอ่านภาพแทนผล VLM: {', '.join(replaced)}")
    con.close()


if __name__ == "__main__":
    main()

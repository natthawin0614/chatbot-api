"""
ตัดข้อความบรรยายเป็น chunk สำหรับค้นด้วยความหมาย (ชั้นที่ 3)

หลักการที่ต่างจากระบบเดิม:
  * ตัดตามหัวข้อและย่อหน้า ไม่ใช่ตามจำนวนตัวอักษรตายตัว
    ระบบเดิมตัดทุก 600 ตัวอักษร ทำให้ตารางขาดกลางและหัวตารางหลุดจากข้อมูล
  * ตารางไม่ตัด ต่อให้ยาวแค่ไหน — ตารางครึ่งใบไม่มีประโยชน์
  * แนบบริบทต้นทางไว้บนหัว chunk ก่อน embed
    เพราะตารางเปล่า ๆ ไม่มีคำว่า "หลักสูตรควบ" อยู่ในตัว ค้นด้วยความหมายจะไม่เจอ

ใช้: python -m pipeline.index.chunker
ผล : store/chunks.json
"""
from __future__ import annotations

import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "store"
OUT_PATH = STORE / "chunks.json"

TARGET = 900          # ขนาด chunk ที่ต้องการ (ตัวอักษร)
MAX_CHARS = 1800      # เกินนี้ถึงจะยอมตัดกลางย่อหน้า
MIN_CHARS = 80        # สั้นกว่านี้ไม่มีสาระพอจะ index

HEADING_RE = re.compile(r"^(#{1,4})\s+(.+)$")
TABLE_START_RE = re.compile(r"^\s*(\||<table)", re.IGNORECASE)
TABLE_END_RE = re.compile(r"</table>", re.IGNORECASE)

PROGRAMS = {
    "ข้อมูลสรุป-หลักสูตรIoT-2565": ("iot_bachelor_2565", "หลักสูตร IoT ตรี ปรับปรุง 2565"),
    "ปร.ด. เอไอโอที": ("grad_aiot_2568", "หลักสูตร ป.โท/ป.เอก เอไอโอทีและสารสนเทศ 2568"),
    "โครงการหลักสูตรควบ": ("dual_degree_2566", "หลักสูตรควบ 2 ปริญญา IoT + ฟิสิกส์ 2566"),
    "มคอ2-ปป2569": ("iot_bachelor_2569", "หลักสูตร IoT ตรี ปรับปรุง 2569 (ฉบับปัจจุบัน)"),
    "หลักสูตรรวมไอโอที1ปริ": ("iot_bachelor_2569", "หลักสูตร IoT ตรี ปรับปรุง 2569"),
    "หลักสูตรรวมไอโอที2ปริ": ("dual_degree_2569", "หลักสูตรควบ 2 ปริญญา 2569"),
    "คอมและไอโอทีต่อเนื่อง": ("cs_iot_cont_2569", "หลักสูตรคอมพิวเตอร์และไอโอที ต่อเนื่อง 2569"),
}


def program_of(name: str) -> tuple[str | None, str | None]:
    for hint, (pid, label) in PROGRAMS.items():
        if hint in name:
            return pid, label
    return None, None


def split_blocks(text: str) -> list[str]:
    """
    แบ่งข้อความเป็นบล็อก โดยถือว่าตารางหนึ่งใบคือบล็อกเดียวห้ามแยก
    และหัวข้อเป็นจุดเริ่มบล็อกใหม่เสมอ
    """
    blocks: list[str] = []
    buf: list[str] = []
    in_html_table = False

    def flush() -> None:
        if buf:
            joined = "\n".join(buf).strip()
            if joined:
                blocks.append(joined)
            buf.clear()

    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]

        if in_html_table:
            buf.append(line)
            if TABLE_END_RE.search(line):
                in_html_table = False
                flush()
            i += 1
            continue

        if "<table" in line.lower():
            flush()
            buf.append(line)
            in_html_table = not TABLE_END_RE.search(line)
            if not in_html_table:
                flush()
            i += 1
            continue

        if line.strip().startswith("|"):
            flush()
            while i < len(lines) and lines[i].strip().startswith("|"):
                buf.append(lines[i])
                i += 1
            flush()
            continue

        if HEADING_RE.match(line):
            flush()
            buf.append(line)
            i += 1
            continue

        if not line.strip():
            flush()
            i += 1
            continue

        buf.append(line)
        i += 1

    flush()
    return blocks


def pack(blocks: list[str]) -> list[str]:
    """รวมบล็อกเล็ก ๆ ให้ได้ขนาดพอเหมาะ แต่ไม่รวมข้ามตาราง"""
    out: list[str] = []
    cur: list[str] = []
    size = 0

    for b in blocks:
        is_table = TABLE_START_RE.match(b) or "<table" in b.lower()
        if is_table:
            if cur:
                out.append("\n\n".join(cur))
                cur, size = [], 0
            out.append(b)            # ตารางอยู่เดี่ยว ๆ เสมอ
            continue
        if size + len(b) > TARGET and cur:
            out.append("\n\n".join(cur))
            cur, size = [], 0
        cur.append(b)
        size += len(b) + 2

    if cur:
        out.append("\n\n".join(cur))

    # บล็อกเดี่ยวที่ยาวเกินไป (ย่อหน้ายาวมาก) ค่อยหั่นตามประโยค
    final: list[str] = []
    for c in out:
        if len(c) <= MAX_CHARS:
            final.append(c)
            continue
        parts, buf = [], ""
        for sent in re.split(r"(?<=[.!?。ฯ])\s+|\n", c):
            if len(buf) + len(sent) > TARGET and buf:
                parts.append(buf.strip())
                buf = ""
            buf += sent + " "
        if buf.strip():
            parts.append(buf.strip())
        final.extend(parts)
    return final


_CONTEXT: dict | None = None


def context_for(meta: dict) -> str | None:
    """
    บริบทของ chunk จาก store/chunk_context.json (Contextual Retrieval)
    PDF: "<บริบทเอกสาร> — <บริบทช่วงหน้า>" · เว็บ: บริบทของหน้านั้น
    """
    global _CONTEXT
    if _CONTEXT is None:
        p = STORE / "chunk_context.json"
        _CONTEXT = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    if meta.get("doc_type") == "website":
        from urllib.parse import unquote
        return (_CONTEXT.get("web") or {}).get(unquote(meta.get("source_file") or ""))
    doc = (_CONTEXT.get("pdf") or {}).get(meta.get("source_file") or "")
    if not doc:
        return None
    pg = meta.get("page_number") or 0
    part = next((r[2] for r in doc.get("ranges", []) if r[0] <= pg <= r[1]), None)
    return f"{doc['doc']} — {part}" if part else doc["doc"]


def make_chunks(text: str, meta: dict) -> list[dict]:
    header_bits = [b for b in (meta.get("program_label"), meta.get("source_label")) if b]
    context = context_for(meta)
    if context:
        header_bits.append(f"บริบท: {context}")
    header = "\n".join(header_bits)
    out = []
    for body in pack(split_blocks(text)):
        if len(body) < MIN_CHARS:
            continue
        has_table = bool(TABLE_START_RE.match(body) or "<table" in body.lower())
        out.append({
            **meta,
            # ข้อความที่จะเอาไป embed มีบริบทนำหน้า ส่วน body คือของจริงที่เอาไปให้ LLM อ่าน
            "embed_text": f"{header}\n{body}" if header else body,
            "content": body,
            "context": context,
            "n_chars": len(body),
            "has_table": has_table,
        })
    return out


def load(name: str) -> dict | None:
    p = STORE / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def main() -> None:
    chunks: list[dict] = []

    for fname, tier_label in (("extracted_tier01.json", "text_layer"),
                              ("extracted_tier2.json", "vlm_ocr")):
        data = load(fname)
        if not data:
            continue
        for page in data["pages"]:
            if page.get("kind") == "curriculum_json":
                continue            # เป็นข้อมูลมีโครงสร้างแล้ว อยู่ในตาราง courses
            pid, label = program_of(page["source_file"])
            printed = page.get("printed_page")
            src = f"{page['source_file']} หน้า {printed or page['page_number']}"
            chunks += make_chunks(page["content"], {
                "doc_type": "curriculum_doc",
                "program_id": pid,
                "program_label": label,
                "source_label": src,
                "source_file": page["source_file"],
                "page_number": page["page_number"],
                "printed_page": printed,
                "url": None,
                "extraction": tier_label,
            })

    web = load("web_pages.json")
    if web:
        for page in web["pages"]:
            if len(page["text"]) < MIN_CHARS:
                continue
            chunks += make_chunks(page["text"], {
                "doc_type": "website",
                "program_id": None,
                "program_label": None,
                "source_label": f"เว็บภาควิชา: {page['title']}",
                "source_file": page["slug"],
                "page_number": None,
                "printed_page": None,
                "url": page["url"],
                "extraction": "web",
            })

    for i, c in enumerate(chunks, 1):
        c["id"] = f"ch{i:05d}"

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with io.open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump({"count": len(chunks), "chunks": chunks}, f, ensure_ascii=False, indent=2)

    total = sum(c["n_chars"] for c in chunks)
    sizes = sorted(c["n_chars"] for c in chunks)
    print("\n" + "═" * 60)
    print(f"ตัดได้ {len(chunks)} chunk · รวม {total:,} ตัวอักษร")
    print(f"ขนาด: กลาง {sizes[len(sizes)//2]} · สั้นสุด {sizes[0]} · ยาวสุด {sizes[-1]}")
    print("═" * 60)
    print("\nแยกตามชนิดเอกสาร:")
    for k, n in Counter(c["doc_type"] for c in chunks).most_common():
        print(f"   {k:<18} {n:>5}")
    print("\nแยกตามหลักสูตร:")
    for k, n in Counter(c["program_id"] or "ไม่ระบุ (เว็บ/ทั่วไป)" for c in chunks).most_common():
        print(f"   {k:<26} {n:>5}")
    print(f"\nchunk ที่เป็นตาราง: {sum(1 for c in chunks if c['has_table'])}")
    # เอกสาร/หน้าเว็บใหม่ที่ยังไม่ได้เขียนบริบทใน store/chunk_context.json (ดู DATA_UPDATE.md ข้อ 5)
    no_ctx = [c for c in chunks if not c.get("context")]
    print(f"chunk ที่ไม่มีบริบท: {len(no_ctx)}" + ("" if not no_ctx else " ⚠️ ต้องเพิ่มใน store/chunk_context.json · "
          + ", ".join(sorted({c.get('source_label') or c.get('url') or '?' for c in no_ctx})[:5])))
    print(f"บันทึกที่ {OUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

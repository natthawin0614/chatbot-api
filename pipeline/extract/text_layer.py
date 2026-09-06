"""
สกัดเนื้อหา Tier 0 (text layer) และ Tier 1 (ตารางมีเส้น) — ไม่เสียเงิน ไม่ต้องมี API key

จุดสำคัญที่ต่างจากวิธีทั่วไป:
  * ตาราง ห้ามใช้ find_tables().extract() เพราะทำสระ/วรรณยุกต์ไทยหลุดลำดับ
    (ชื่อวิชา → ชื่อวชิ า) ต้องเอาแค่ bbox ของช่องแล้วดึงด้วย get_text(clip=...)
  * ตัดหัวกระดาษ/ท้ายกระดาษที่ซ้ำทุกหน้าออก ไม่งั้นไปกวน chunk ตอน embed
  * เก็บทั้งเลขหน้า PDF และเลขหน้าที่พิมพ์บนเอกสาร เพราะสองอย่างนี้ไม่ตรงกัน

ใช้: python -m pipeline.extract.text_layer
ผล : store/extracted_tier01.json
"""
from __future__ import annotations

import io
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

import fitz

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data source"
TRIAGE_PATH = ROOT / "reports" / "triage.json"
OUT_PATH = ROOT / "store" / "extracted_tier01.json"

HEADER_FOOTER_MIN_RATIO = 0.30  # บรรทัดที่โผล่เกิน 30% ของหน้า = หัว/ท้ายกระดาษ
MIN_CELL_CHARS = 0


def clean_text(text: str) -> str:
    """รวบช่องว่าง ตัดบรรทัดว่างซ้ำ และ normalize ให้สระไทยประกอบตัวถูก"""
    text = unicodedata.normalize("NFC", text)
    lines = []
    for line in text.splitlines():
        line = re.sub(r"[ \t ]+", " ", line).strip()
        lines.append(line)
    out, blank = [], 0
    for line in lines:
        if line:
            out.append(line)
            blank = 0
        else:
            blank += 1
            if blank == 1 and out:
                out.append("")
    return "\n".join(out).strip()


def find_boilerplate(pages_text: list[str]) -> set[str]:
    """
    หาบรรทัดที่ซ้ำแทบทุกหน้า = หัวกระดาษ/ท้ายกระดาษ
    เช่น 'ปร.ด. (เอไอโอทีและสารสนเทศ) ภาควิชาวิศวกรรมคอมพิวเตอร์ ...' และ 'มคอ.2'
    ถ้าไม่ตัดออก มันจะไปอยู่ในทุก chunk แล้วทำให้ผลค้นหาเพี้ยน
    """
    if len(pages_text) < 5:
        return set()
    counter: Counter[str] = Counter()
    for text in pages_text:
        head_tail = text.splitlines()[:3] + text.splitlines()[-3:]
        for line in {l.strip() for l in head_tail if l.strip()}:
            if 3 <= len(line) <= 120 and not line.isdigit():
                counter[line] += 1
    threshold = len(pages_text) * HEADER_FOOTER_MIN_RATIO
    return {line for line, n in counter.items() if n >= threshold}


def strip_boilerplate(text: str, boilerplate: set[str]) -> str:
    kept = [l for l in text.splitlines() if l.strip() not in boilerplate]
    return "\n".join(kept).strip()


def cell_text(page: fitz.Page, cell) -> str:
    """
    ดึงข้อความในช่องตารางด้วย clip — เส้นทางนี้ให้ภาษาไทยถูกต้อง
    ต่างจาก table.extract() ที่สระจะหลุดลำดับ
    """
    if cell is None:
        return ""
    raw = page.get_text("text", clip=fitz.Rect(cell))
    return " ".join(unicodedata.normalize("NFC", raw).split())


def table_to_markdown(page: fitz.Page, table) -> str:
    rows: list[list[str]] = []
    for row in table.rows:
        cells = [cell_text(page, c) for c in row.cells]
        if any(c for c in cells):
            rows.append(cells)
    if len(rows) < 2:
        return ""

    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]

    def fmt(cells: list[str]) -> str:
        safe = [c.replace("|", "\\|") or " " for c in cells]
        return "| " + " | ".join(safe) + " |"

    head = fmt(rows[0])
    sep = "| " + " | ".join(["---"] * width) + " |"
    body = "\n".join(fmt(r) for r in rows[1:])
    return f"{head}\n{sep}\n{body}"


def text_outside_tables(page: fitz.Page, tables) -> str:
    """ข้อความบนหน้าที่อยู่นอกกรอบตาราง เช่น หัวข้อ 'ปีที่ 1 ภาคการศึกษาที่ 1'"""
    boxes = [fitz.Rect(t.bbox) for t in tables]
    keep = []
    for block in page.get_text("blocks"):
        rect = fitz.Rect(block[:4])
        content = block[4]
        if not content.strip():
            continue
        inside = any(rect.intersects(b) and rect.get_area() > 0
                     and (rect & b).get_area() / rect.get_area() > 0.5 for b in boxes)
        if not inside:
            keep.append((rect.y0, content))
    keep.sort(key=lambda t: t[0])
    return clean_text("\n".join(c for _, c in keep))


def extract_document(pdf_name: str, verdicts: list[dict]) -> list[dict]:
    path = DATA_DIR / pdf_name
    records: list[dict] = []
    wanted = {v["page_number"]: v for v in verdicts if v["tier"] in ("TIER0_TEXT", "TIER1_TABLE")}
    if not wanted:
        return records

    with fitz.open(path) as doc:
        raw_pages = {n: clean_text(doc[n - 1].get_text("text")) for n in wanted}
        boilerplate = find_boilerplate(list(raw_pages.values()))

        n_tables = 0
        for page_no, verdict in sorted(wanted.items()):
            page = doc[page_no - 1]
            body = strip_boilerplate(raw_pages[page_no], boilerplate)
            tables_md: list[str] = []

            if verdict["tier"] == "TIER1_TABLE":
                found = page.find_tables()
                if found.tables:
                    tables_md = [md for md in (table_to_markdown(page, t) for t in found.tables) if md]
                    n_tables += len(tables_md)
                    outside = strip_boilerplate(text_outside_tables(page, found.tables), boilerplate)
                    body = "\n\n".join(p for p in [outside] + tables_md if p.strip())

            if not body.strip():
                continue

            records.append({
                "source_file": pdf_name,
                "page_number": page_no,
                "printed_page": verdict.get("printed_page"),
                "tier": verdict["tier"],
                "n_tables": len(tables_md),
                "content": body,
            })

    print(f"   ✅ {len(records)} หน้า · ตาราง {n_tables} ตาราง · ตัดหัว/ท้ายกระดาษ {len(boilerplate)} รูปแบบ")
    return records


def main() -> None:
    if not TRIAGE_PATH.exists():
        raise SystemExit("ยังไม่มี reports/triage.json — รัน python -m pipeline.extract.triage ก่อน")

    triage = json.loads(TRIAGE_PATH.read_text(encoding="utf-8"))
    by_file: dict[str, list[dict]] = {}
    for page in triage["pages"]:
        by_file.setdefault(page["source_file"], []).append(page)

    all_records: list[dict] = []
    for name, verdicts in by_file.items():
        if not name.lower().endswith(".pdf"):
            continue
        free = [v for v in verdicts if v["tier"] in ("TIER0_TEXT", "TIER1_TABLE")]
        if not free:
            print(f"\n📄 {name}\n   (ไม่มีหน้า Tier 0/1 — ทั้งเล่มต้องใช้ VLM)")
            continue
        print(f"\n📄 {name}")
        all_records.extend(extract_document(name, verdicts))

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with io.open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump({"count": len(all_records), "pages": all_records}, f,
                  ensure_ascii=False, indent=2)

    chars = sum(len(r["content"]) for r in all_records)
    tables = sum(r["n_tables"] for r in all_records)
    print("\n" + "═" * 58)
    print(f"สกัดฟรีได้ {len(all_records)} หน้า · {chars:,} ตัวอักษร · {tables} ตาราง")
    print(f"บันทึกที่ {OUT_PATH.relative_to(ROOT)}")
    print("═" * 58)


if __name__ == "__main__":
    main()

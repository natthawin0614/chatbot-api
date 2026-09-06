"""
ตรวจและซ่อมผล OCR ของ Tier 2 — ด่านสุดท้ายก่อนข้อมูลเข้าฐาน

ทำ 3 อย่าง:
  1. ซ่อมตาราง HTML ที่จำนวนคอลัมน์ไม่ตรงกัน
     (VLM นับ colspan ผิดเป็นประจำ สั่งใน prompt แล้วก็ยังผิด ต้องแก้ด้วยโค้ด)
  2. เทียบรหัสวิชาที่ VLM อ่านได้ กับทะเบียนรหัสจริงที่ได้จาก Tier 0/1 ซึ่งเชื่อถือได้ 100%
     รหัสไหนไม่มีในทะเบียน = น่าสงสัย ให้คนตรวจ
  3. หาตำแหน่งที่ VLM บอกเองว่าอ่านไม่ออก ([?]) เพื่อให้คนไปดูต้นฉบับ

ใช้: python -m pipeline.extract.verify          ตรวจอย่างเดียว
     python -m pipeline.extract.verify --fix    ซ่อมตารางแล้วเขียนกลับ
ผล : reports/verify.json
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

from bs4 import BeautifulSoup

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
TIER01_PATH = ROOT / "store" / "extracted_tier01.json"
TIER2_PATH = ROOT / "store" / "extracted_tier2.json"
REPORT_PATH = ROOT / "reports" / "verify.json"

COURSE_CODE_RE = re.compile(r"(?<!\d)(\d{8})(?!\d)")
CREDIT_RE = re.compile(r"\d\s*\(\s*\d+\s*-\s*\d+\s*-\s*\d+\s*\)")
UNSURE_RE = re.compile(r"\[\?\]")


def row_width(row) -> int:
    return sum(int(c.get("colspan", 1) or 1) for c in row.find_all(["td", "th"], recursive=False))


def repair_table(soup, table) -> list[str]:
    """
    ทำให้ทุกแถวกว้างเท่ากัน โดยยึดแถวที่กว้างที่สุดเป็นความจริง
    (แถวเนื้อหามักถูก แถวหัวตารางมักผิด เพราะ VLM คำนวณ colspan พลาด)
    """
    rows = table.find_all("tr")
    if not rows:
        return []
    widths = [row_width(r) for r in rows]
    target = max(widths)
    notes: list[str] = []

    for row, width in zip(rows, widths):
        if width == target or width == 0:
            continue
        cells = row.find_all(["td", "th"], recursive=False)
        # กรณีปกติ: หัวตารางแบ่งเป็นกลุ่มเท่า ๆ กัน แต่ใส่ colspan น้อยไป
        if target % len(cells) == 0:
            share = target // len(cells)
            for cell in cells:
                if share == 1:
                    del cell["colspan"]
                else:
                    cell["colspan"] = str(share)
            notes.append(f"แถวกว้าง {width} → {target} (ปรับ colspan เป็น {share} ต่อช่อง)")
        else:
            # แบ่งไม่ลงตัว เติมช่องว่างท้ายแถวให้ครบ
            for _ in range(target - width):
                row.append(soup.new_tag("td"))
            notes.append(f"แถวกว้าง {width} → {target} (เติมช่องว่าง {target - width} ช่อง)")
    return notes


def build_registry() -> set[str]:
    """ทะเบียนรหัสวิชาจาก Tier 0/1 — มาจาก text layer ตรง ๆ จึงไม่มีโอกาสผิด"""
    if not TIER01_PATH.exists():
        return set()
    data = json.loads(TIER01_PATH.read_text(encoding="utf-8"))
    text = "\n".join(p["content"] for p in data["pages"])
    return set(COURSE_CODE_RE.findall(text))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix", action="store_true", help="เขียนตารางที่ซ่อมแล้วกลับลงไฟล์")
    args = ap.parse_args()

    if not TIER2_PATH.exists():
        raise SystemExit("ยังไม่มี store/extracted_tier2.json — รัน vlm_ocr ก่อน")

    registry = build_registry()
    data = json.loads(TIER2_PATH.read_text(encoding="utf-8"))
    pages = data["pages"]

    fixed_pages = 0
    fix_notes: list[dict] = []
    unknown_codes: Counter[str] = Counter()
    unsure_pages: list[str] = []
    n_tables = n_credits = 0

    for rec in pages:
        content = rec["content"]
        label = f"{rec['source_file']} หน้า {rec['page_number']}"

        if UNSURE_RE.search(content):
            unsure_pages.append(f"{label} ({len(UNSURE_RE.findall(content))} จุด)")

        for code in COURSE_CODE_RE.findall(content):
            if registry and code not in registry:
                unknown_codes[code] += 1
        n_credits += len(CREDIT_RE.findall(content))

        if "<table" not in content:
            continue
        soup = BeautifulSoup(content, "html.parser")
        tables = soup.find_all("table")
        n_tables += len(tables)
        notes: list[str] = []
        for table in tables:
            notes.extend(repair_table(soup, table))
        if notes:
            fixed_pages += 1
            fix_notes.append({"page": label, "fixes": notes})
            if args.fix:
                rec["content"] = str(soup)

    print("\n" + "═" * 60)
    print(f"ตรวจ {len(pages)} หน้า · {n_tables} ตาราง · {n_credits} จุดหน่วยกิต")
    print("═" * 60)

    print(f"\n📐 ตารางที่คอลัมน์ไม่ตรงกัน: {fixed_pages} หน้า")
    for item in fix_notes[:8]:
        print(f"   · {item['page']}")
        for note in item["fixes"][:2]:
            print(f"       {note}")
    if len(fix_notes) > 8:
        print(f"   ... และอีก {len(fix_notes) - 8} หน้า")

    print(f"\n🔢 ทะเบียนรหัสวิชาอ้างอิงจาก Tier 0/1: {len(registry)} รหัส")
    if unknown_codes:
        print(f"   รหัสที่ VLM อ่านได้แต่ไม่มีในทะเบียน: {len(unknown_codes)} รหัส")
        for code, n in unknown_codes.most_common(12):
            print(f"       {code}  (พบ {n} ครั้ง)")
        print("   → อาจเป็นวิชาของหลักสูตรที่ยังไม่ได้สกัด หรือ VLM อ่านเลขผิด ควรสุ่มตรวจ")
    else:
        print("   ✅ รหัสวิชาทุกตัวตรงกับทะเบียน")

    if unsure_pages:
        print(f"\n❓ หน้าที่ VLM บอกเองว่าอ่านไม่ออก: {len(unsure_pages)}")
        for p in unsure_pages[:8]:
            print(f"       {p}")
    else:
        print("\n❓ ไม่มีจุดที่ VLM บอกว่าอ่านไม่ออก")

    if args.fix and fixed_pages:
        with io.open(TIER2_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"\n✅ ซ่อมตารางใน {fixed_pages} หน้าแล้ว เขียนกลับ {TIER2_PATH.name}")
    elif fixed_pages:
        print("\n💡 รันซ้ำด้วย --fix เพื่อซ่อมตารางเหล่านี้")

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with io.open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump({
            "pages_checked": len(pages),
            "tables": n_tables,
            "pages_with_table_fixes": fixed_pages,
            "table_fixes": fix_notes,
            "registry_size": len(registry),
            "unknown_codes": dict(unknown_codes),
            "pages_with_unsure_marks": unsure_pages,
        }, f, ensure_ascii=False, indent=2)
    print(f"บันทึกรายงานที่ {REPORT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

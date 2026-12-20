"""
Triage รายหน้า — ตัดสินว่าแต่ละหน้าของ PDF ควรสกัดด้วยวิธีไหน
รันได้โดยไม่ต้องมี API key และไม่มีค่าใช้จ่ายใด ๆ

Tier 0  TEXT      มี text layer ที่ใช้ได้ → ดึงตรง ฟรี แม่นยำ 100%
Tier 1  TABLE     มีเส้นตารางแบบ vector → ลองดึงตารางตรงก่อน
Tier 2  VLM       สแกน / encoding พัง / หน้าเป็นภาพ → ต้องส่งให้ Gemini อ่าน

ใช้: python -m pipeline.extract.triage
ผล : reports/triage.json + สรุปบนจอพร้อมค่าใช้จ่ายที่ประเมินไว้
"""
from __future__ import annotations

import io
import json
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

import fitz  # PyMuPDF

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data source"
REPORT_PATH = ROOT / "reports" / "triage.json"

# ── เกณฑ์ตัดสิน ────────────────────────────────────────────────────────────
MIN_CHARS = 50          # น้อยกว่านี้ถือว่าไม่มี text layer
GOOD_CHARS = 200        # มากกว่านี้ถือว่า text layer สมบูรณ์พอ
MIN_VALID_RATIO = 0.80  # สัดส่วนอักขระที่อ่านออกขั้นต่ำ (กัน encoding พัง)
IMAGE_COVER_EMBED = 0.30  # ภาพคลุมเกินนี้ + ข้อความน้อย = สแกนฝังใน PDF ดิจิทัล
MIN_TABLE_LINES = 6     # เส้นแนวนอน+ตั้ง ขั้นต่ำที่นับว่าเป็นตาราง

# ── ประเมินค่าใช้จ่าย Gemini 2.5 Flash (USD ต่อ 1M token) ──────────────────
PRICE_IN = 0.30
PRICE_OUT = 2.50
TOK_IN_PER_PAGE = 1_550   # ภาพหน้า A4 ~1,300 + prompt ~250
TOK_OUT_PER_PAGE = 1_500  # ผลลัพธ์ไทย+ตาราง (ไทยกิน token มากกว่าอังกฤษ)
USD_TO_THB = 35.0


@dataclass
class PageVerdict:
    source_file: str
    page_number: int
    tier: str
    reason: str
    chars: int
    valid_ratio: float
    image_cover: float
    table_lines: int
    printed_page: int | None


def char_quality(text: str) -> float:
    """
    สัดส่วนอักขระที่ 'อ่านออก' — ใช้จับ PDF ที่ ToUnicode พัง
    ซึ่งจะ extract ออกมาเป็นสัญลักษณ์มั่ว ๆ ที่ดูเหมือนมีข้อความแต่ใช้ไม่ได้
    """
    text = text.strip()
    if not text:
        return 0.0
    good = 0
    for ch in text:
        if ch.isspace():
            good += 1
            continue
        cat = unicodedata.category(ch)
        if cat.startswith(("L", "N", "P", "Z")) or cat == "Mn":
            good += 1
    return good / len(text)


def thai_or_latin_ratio(text: str) -> float:
    """สัดส่วนอักขระไทย/ละติน/ตัวเลข ในตัวอักษรที่ไม่ใช่ช่องว่าง"""
    body = [c for c in text if not c.isspace()]
    if not body:
        return 0.0
    hits = sum(
        1
        for c in body
        if "฀" <= c <= "๿" or c.isascii() and (c.isalnum() or c in "()-./,:%")
    )
    return hits / len(body)


PRINTED_PAGE_RE = re.compile(r"(?<!\d)(\d{1,3})(?!\d)")


def printed_page_number(page: fitz.Page) -> int | None:
    """
    เลขหน้าที่ 'พิมพ์อยู่บนเอกสาร' ซึ่งมักไม่ตรงกับลำดับหน้าใน PDF
    (เช่น PDF หน้า 60 = หน้า 58 ตามที่พิมพ์) ต้องใช้เลขนี้ตอนอ้างอิงให้ผู้ใช้
    ไม่งั้นน้องเปิดตามไปจะไม่เจอ
    """
    rect = page.rect
    margin = rect.height * 0.12
    zones = [
        fitz.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + margin),   # หัวกระดาษ
        fitz.Rect(rect.x0, rect.y1 - margin, rect.x1, rect.y1),   # ท้ายกระดาษ
    ]
    for zone in zones:
        text = page.get_text("text", clip=zone)
        lines = [ln.strip() for ln in text.splitlines()]
        # เลขหน้าแบบมีขีด "-16-" (มคอ.2 ปป.69) ชัดเจนที่สุด — หาก่อน
        # ไม่งั้นไปเจอเลขหน่วยกิต "3" ที่อยู่บรรทัดเดี่ยวในตารางก่อน แล้วอ้างผิดว่า "หน้า 3"
        for line in lines:
            m = re.fullmatch(r"-\s*(\d{1,3})\s*-", line)
            if m:
                return int(m.group(1))
        for line in lines:
            if not line or len(line) > 12:
                continue
            hits = PRINTED_PAGE_RE.findall(line)
            if len(hits) == 1 and hits[0] == line:
                return int(hits[0])
    return None


def image_coverage(page: fitz.Page) -> float:
    """สัดส่วนพื้นที่หน้าที่ถูกภาพ raster ปกคลุม"""
    rect = page.rect
    page_area = rect.width * rect.height
    if page_area <= 0:
        return 0.0
    covered = 0.0
    for info in page.get_image_info():
        bbox = fitz.Rect(info["bbox"])
        covered += abs(bbox.width * bbox.height)
    return min(covered / page_area, 1.0)


def table_line_count(page: fitz.Page) -> int:
    """นับเส้นตรงแนวนอน/แนวตั้งที่วาดเป็น vector — ใช้เดาว่ามีตารางที่มีเส้น"""
    h = v = 0
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":  # line
                p1, p2 = item[1], item[2]
                dx, dy = abs(p1.x - p2.x), abs(p1.y - p2.y)
                if dy < 1.5 and dx > 40:
                    h += 1
                elif dx < 1.5 and dy > 40:
                    v += 1
            elif item[0] == "re":  # rectangle ที่แบนมาก = เส้น
                r = item[1]
                if r.height < 2.5 and r.width > 40:
                    h += 1
                elif r.width < 2.5 and r.height > 40:
                    v += 1
    return h + v if (h >= 2 and v >= 2) else 0


def judge(page: fitz.Page, source: str, page_no: int) -> PageVerdict:
    text = page.get_text("text") or ""
    chars = len(text.strip())
    quality = char_quality(text)
    script = thai_or_latin_ratio(text)
    valid = min(quality, script) if chars else 0.0
    cover = image_coverage(page)
    lines = table_line_count(page)
    printed = printed_page_number(page)

    def verdict(tier: str, reason: str) -> PageVerdict:
        return PageVerdict(source, page_no, tier, reason, chars,
                           round(valid, 3), round(cover, 3), lines, printed)

    if chars < MIN_CHARS:
        return verdict("TIER2_VLM", "ไม่มี text layer (หน้าสแกนทั้งเล่ม)")
    if valid < MIN_VALID_RATIO:
        return verdict("TIER2_VLM", f"text layer อ่านไม่ออก valid={valid:.2f}")
    # หน้าที่มีแต่หัวกระดาษ/เลขหน้าเป็นข้อความ ส่วนเนื้อหาจริงเป็นภาพสแกนที่ฝังไว้
    if cover >= IMAGE_COVER_EMBED and chars < GOOD_CHARS:
        return verdict("TIER2_VLM", f"สแกนฝังใน PDF ดิจิทัล (ภาพคลุม {cover:.0%} ข้อความ {chars} ตัว)")
    if lines >= MIN_TABLE_LINES:
        return verdict("TIER1_TABLE", f"ตารางมีเส้น {lines} เส้น + text layer สะอาด")
    if chars < GOOD_CHARS:
        return verdict("TIER2_VLM", f"text layer บางเกินไป ({chars} ตัวอักษร)")
    return verdict("TIER0_TEXT", f"text layer ใช้ได้ ({chars} ตัวอักษร)")


# เอกสารเล่มหนาที่ใช้แค่บางส่วน: ส่วนของชื่อไฟล์ → ช่วงหน้า (ลำดับหน้าใน PDF) ที่จะเก็บ
# หน้าอื่นได้ tier SKIP — ไม่สกัด ไม่ส่ง VLM ไม่เข้า index
# เหตุผล: มคอ.2 ปป.69 มี 351 หน้า ส่วนใหญ่เป็นข้อบังคับสถาบัน/ประกาศวิชาศึกษาทั่วไป (สแกน)/ผลงานอาจารย์
# ถ้าเก็บทั้งเล่ม เอกสารเล่มนี้จะท่วมผลค้นหา (เคยเกิดกับเอกสาร ป.โท/เอก ที่กิน 52% ของ chunk)
PAGE_SELECT: dict[str, list[tuple[int, int]]] = {
    "มคอ2-ปป2569": [
        (3, 11),    # หมวด 1 ข้อมูลหลักสูตร + อาชีพที่ทำได้ (6-9) · หมวด 2 ปรัชญา/วัตถุประสงค์/PLO
        (14, 16),   # ผลลัพธ์รายชั้นปี · ระบบการศึกษา · ปัญหานักศึกษาแรกเข้า (ข้าม 17 งบค่าใช้จ่ายต่อหัว — เคยถูกตอบเป็นค่าเทอม)
        (18, 34),   # โครงสร้างหลักสูตร รายวิชาทุกกลุ่ม แผนการศึกษาทุกเทอม
        (41, 49),   # การเรียนรู้/ประเมินผล · สหกิจ/ฝึกงาน · อาจารย์ประจำหลักสูตร
        (51, 52),   # เกณฑ์การสำเร็จการศึกษา
        (274, 310), # ภาคผนวก จ คำอธิบายรายวิชา
        (324, 325), # เหตุผลการปรับปรุงหลักสูตร (ข้ามตารางเทียบรหัสเก่า-ใหม่ ซึ่งมีรหัสที่เลิกใช้แล้ว)
    ],
}


def selected(source: str, page_no: int) -> bool:
    for hint, ranges in PAGE_SELECT.items():
        if hint in source:
            return any(a <= page_no <= b for a, b in ranges)
    return True


def run() -> list[PageVerdict]:
    if not DATA_DIR.exists():
        raise SystemExit(f"ไม่พบโฟลเดอร์: {DATA_DIR}")

    verdicts: list[PageVerdict] = []

    pdfs = sorted(DATA_DIR.glob("*.pdf"))
    for pdf_path in pdfs:
        print(f"\n📄 {pdf_path.name}")
        with fitz.open(pdf_path) as doc:
            for i, page in enumerate(doc, start=1):
                v = judge(page, pdf_path.name, i) if selected(pdf_path.name, i) else \
                    PageVerdict(pdf_path.name, i, "SKIP", "ไม่ได้เลือกไว้ใน PAGE_SELECT", 0, 0.0, 0.0, 0, None)
                verdicts.append(v)
            counts: dict[str, int] = {}
            for v in verdicts:
                if v.source_file == pdf_path.name:
                    counts[v.tier] = counts.get(v.tier, 0) + 1
            total = sum(counts.values())
            detail = "  ".join(f"{k.split('_')[0]}:{n}" for k, n in sorted(counts.items()))
            print(f"   {total} หน้า → {detail}")

    # ภาพแผนการเรียน เข้า Tier 2 เสมอ (กล่องสี ไม่มี text layer ให้ดึง)
    images = sorted(p for p in DATA_DIR.glob("*") if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"})
    for img in images:
        verdicts.append(PageVerdict(img.name, 1, "TIER2_VLM",
                                    "ภาพแผนการเรียน ต้องอ่าน layout+สี", 0, 0.0, 1.0, 0, None))
    if images:
        print(f"\n🖼  ภาพแผนการเรียน {len(images)} ไฟล์ → TIER2 ทั้งหมด")

    return verdicts


def summarise(verdicts: list[PageVerdict]) -> None:
    counts: dict[str, int] = {}
    for v in verdicts:
        counts[v.tier] = counts.get(v.tier, 0) + 1
    total = len(verdicts)
    vlm = counts.get("TIER2_VLM", 0)

    print("\n" + "═" * 62)
    print("สรุปผล TRIAGE".center(56))
    print("═" * 62)
    labels = {
        "TIER0_TEXT": "Tier 0  ดึง text layer ตรง        ฟรี",
        "TIER1_TABLE": "Tier 1  ดึงตารางจากเส้น vector    ฟรี",
        "TIER2_VLM": "Tier 2  ส่งให้ Gemini อ่าน        เสียเงิน",
    }
    for tier in ("TIER0_TEXT", "TIER1_TABLE", "TIER2_VLM"):
        n = counts.get(tier, 0)
        pct = n / total * 100 if total else 0
        bar = "█" * int(pct / 2.5)
        print(f"{labels[tier]}  {n:>4} หน้า ({pct:4.1f}%)  {bar}")
    print("─" * 62)
    print(f"รวมทั้งหมด {total} หน้า · ต้องใช้ VLM {vlm} หน้า")

    cost_in = vlm * TOK_IN_PER_PAGE / 1_000_000 * PRICE_IN
    cost_out = vlm * TOK_OUT_PER_PAGE / 1_000_000 * PRICE_OUT
    usd = cost_in + cost_out
    print("\n💰 ค่าใช้จ่ายที่ประเมินไว้ (Gemini 2.5 Flash)")
    print(f"   input  {vlm * TOK_IN_PER_PAGE:>9,} token → ${cost_in:.3f}")
    print(f"   output {vlm * TOK_OUT_PER_PAGE:>9,} token → ${cost_out:.3f}")
    print(f"   รวมต่อการรัน 1 รอบ = ${usd:.2f}  ≈ {usd * USD_TO_THB:.0f} บาท")
    print(f"   เผื่อจูน prompt 3 รอบ = ${usd * 3:.2f}  ≈ {usd * 3 * USD_TO_THB:.0f} บาท")
    print("═" * 62)


def main() -> None:
    verdicts = run()
    summarise(verdicts)

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "total_units": len(verdicts),
        "thresholds": {
            "MIN_CHARS": MIN_CHARS, "GOOD_CHARS": GOOD_CHARS,
            "MIN_VALID_RATIO": MIN_VALID_RATIO,
            "IMAGE_COVER_EMBED": IMAGE_COVER_EMBED,
            "MIN_TABLE_LINES": MIN_TABLE_LINES,
        },
        "pages": [asdict(v) for v in verdicts],
    }
    with io.open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"\n✅ บันทึกผลละเอียดที่ {REPORT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

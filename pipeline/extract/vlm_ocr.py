"""
อ่านหน้า Tier 2 ด้วย Gemini — หน้าสแกนและภาพแผนการเรียน

ออกแบบให้ทำงานได้บน free tier:
  * ทำงานต่อจากที่ค้างได้ — บันทึกทุกหน้าที่อ่านเสร็จทันที ชนโควตาแล้วรันคำสั่งเดิมซ้ำได้เลย
  * หน่วงจังหวะเอง ไม่ยิงรัวจนชน RPM
  * เจอ 429 แล้วถอยแบบทวีคูณ ไม่ใช่ยิงซ้ำทันที
  * รายงาน token ที่ใช้จริง เพื่อคำนวณค่าใช้จ่ายจากของจริงไม่ใช่การเดา

ใช้:
    python -m pipeline.extract.vlm_ocr --limit 3      # ทดลอง 3 หน้าก่อน
    python -m pipeline.extract.vlm_ocr --images-only  # เฉพาะภาพแผนการเรียน
    python -m pipeline.extract.vlm_ocr                # ทั้งหมดที่ยังไม่ได้ทำ
    python -m pipeline.extract.vlm_ocr --redo         # ล้างของเดิมแล้วทำใหม่

ผล: store/extracted_tier2.json  (commit ขึ้น git ได้ จะได้ไม่ต้องจ่ายซ้ำ)
"""
from __future__ import annotations

import argparse
import io
import json
import os
import random
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import fitz

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data source"
TRIAGE_PATH = ROOT / "reports" / "triage.json"
OUT_PATH = ROOT / "store" / "extracted_tier2.json"

RENDER_DPI = 200          # พอสำหรับอ่านภาษาไทย สูงกว่านี้เปลือง token โดยไม่ได้ความแม่นเพิ่ม
MAX_OUTPUT_TOKENS = 8192
DEFAULT_RPM = 8           # หน่วงไว้ก่อน ปรับขึ้นได้ถ้ารู้โควตาแน่นอน
MAX_RETRIES = 5
QUOTA_STREAK_LIMIT = 3    # ชนโควตาติดกันกี่หน้าถึงจะยอมหยุด

# ราคาต่อ 1M token (USD) ถึง 31 ธ.ค. 2026 — คิดตามรุ่นที่ใช้จริง ไม่ใช่ค่าตายตัว
PRICING = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.30, 2.50),
    "gemini-3.6-flash":      (0.75, 3.75),
    "gemini-3.8-flash":      (0.75, 3.75),
    "gemini-3.5-flash":      (1.50, 9.00),
}
DEFAULT_PRICE = (0.75, 3.75)


def price_of(model: str) -> tuple[float, float]:
    return PRICING.get(model, DEFAULT_PRICE)
USD_TO_THB = 35.0

PROMPT_PAGE = """คุณกำลังถอดความหน้าเอกสารหลักสูตรของมหาวิทยาลัย จากภาพสแกน

กฎ:
1. ถอดข้อความทั้งหมดที่เห็น เรียงตามลำดับการอ่านจริง เป็น Markdown
2. **ห้ามแปลภาษาเด็ดขาด** — ข้อความไทยถอดเป็นไทย อังกฤษถอดเป็นอังกฤษ ตามที่ปรากฏในภาพ
   นี่คือการคัดลอก ไม่ใช่การสรุปหรือเรียบเรียงใหม่
3. **หัวข้อที่อยู่เหนือหรือใต้ตารางต้องถอดมาด้วยเสมอ** เช่น "ปีที่ 4 ภาคเรียนที่ 2"
   ถ้าขาดบรรทัดนี้ไป ตารางจะกลายเป็นข้อมูลลอย ๆ ที่ไม่รู้ว่าเป็นของเทอมไหน
4. ตารางให้ทำเป็น Markdown table ถ้ามีการรวมช่องจนใช้ Markdown ไม่ได้ ให้ใช้ <table> HTML
   (ไม่ต้องกังวลเรื่องนับ colspan ให้เป๊ะ มีตัวตรวจซ่อมให้ทีหลังแล้ว)
5. รหัสวิชาเป็นตัวเลข 8 หลัก และหน่วยกิตอยู่ในรูป 3(3-0-6) — คัดลอกให้ตรงเป๊ะทุกตัว
   ถ้าตัวเลขตัวไหนอ่านไม่ชัด ให้เขียน [?] แทนตำแหน่งนั้น ห้ามเดา
6. หัวกระดาษ ท้ายกระดาษ และเลขหน้า ไม่ต้องถอด
7. ตอบเป็นเนื้อหาที่ถอดได้อย่างเดียว ห้ามมีคำอธิบายหรือคำนำใด ๆ"""

PROMPT_CURRICULUM = """ภาพนี้คือแผนการเรียนตลอดหลักสูตร จัดเป็นคอลัมน์ตามภาคการศึกษา
แต่ละวิชาเป็นกล่องสี โดย**สีของกล่องบอกหมวดวิชา** ให้อ่านคำอธิบายสีที่มุมล่างของภาพ
(เช่น MATH-SC / MAJOR / GEN-ED / FREE) แล้วแปลงสีเป็นค่า category

ถ้ามีแถบแบ่งแผนการเรียน เช่น PLAN 1: PROJECT กับ PLAN 2: CO-OP/ABROAD
ให้ระบุว่าวิชานั้นอยู่แผนไหนในฟิลด์ plan ถ้าเป็นวิชาที่เรียนทุกแผนให้ใส่ null

คัดลอกรหัสวิชาให้ตรงทุกหลัก ถ้าเป็น xxxxxx หรืออ่านไม่ออกให้ใส่ตามที่เห็น

**ห้ามแปลภาษาเด็ดขาด** — ฟิลด์ program ต้องเป็นข้อความตามที่เขียนบนภาพเป๊ะ ๆ
ถ้าหัวภาพเขียนว่า "วศ.บ.วิศวกรรมระบบไอโอทีและสารสนเทศ (ฉบับปรับปรุง พ.ศ. 2569)"
ก็ต้องได้แบบนั้น ห้ามแปลเป็น B.Eng. เอง ชื่อวิชาก็เช่นกัน

ตอบเป็น JSON ตาม schema เท่านั้น"""

CURRICULUM_SCHEMA = {
    "type": "object",
    "properties": {
        "program": {"type": "string"},
        "total_credits": {"type": "integer"},
        "plans": {"type": "array", "items": {"type": "string"}},
        "courses": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "name": {"type": "string"},
                    "credits": {"type": "integer"},
                    "semester": {"type": "string"},
                    "category": {"type": "string"},
                    "plan": {"type": "string", "nullable": True},
                },
                "required": ["code", "name", "credits", "semester", "category"],
            },
        },
    },
    "required": ["program", "courses"],
}


class DailyQuotaExhausted(Exception):
    """ชนโควตารายวัน — รอเป็นชั่วโมง ไม่ใช่เป็นวินาที ต้องหยุดแล้วค่อยมาใหม่"""


def is_quota_error(msg: str) -> bool:
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg


def is_daily_quota(msg: str) -> bool:
    """
    แยกโควตารายวัน (ต้องรอถึงเที่ยงคืนแปซิฟิก) ออกจากโควตาต่อนาที (รอไม่กี่วินาที)
    ดูจากชื่อ metric ที่ Google ส่งมา หรือ retryDelay ที่ยาวผิดปกติ
    """
    low = msg.lower()
    if any(k in low for k in ("perday", "per_day", "requests per day", "daily")):
        return True
    m = re.search(r"retrydelay['\"\s:]+(\d+)s", low)
    return bool(m and int(m.group(1)) > 300)


def quota_limit_from(msg: str) -> int | None:
    """อ่านเพดานโควตาที่ Google บอกมาในข้อความ error เช่น quotaValue: '20'"""
    for pat in (r"'quotaValue':\s*'(\d+)'", r"limit:\s*(\d+)"):
        m = re.search(pat, msg)
        if m:
            return int(m.group(1))
    return None


def next_reset_text() -> str:
    """โควตารายวันของ Gemini รีเซ็ตเที่ยงคืนเวลาแปซิฟิก — แปลงเป็นเวลาไทยให้อ่านง่าย"""
    try:
        from zoneinfo import ZoneInfo
        pt = datetime.now(ZoneInfo("America/Los_Angeles"))
        nxt = (pt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        th = nxt.astimezone(ZoneInfo("Asia/Bangkok"))
        hours = (nxt - pt).total_seconds() / 3600
        return f"{th.strftime('%d/%m เวลา %H:%M น.')} (อีกประมาณ {hours:.1f} ชั่วโมง)"
    except Exception:  # noqa: BLE001
        return "เที่ยงคืนเวลาแปซิฟิก = ราวบ่าย 2 โมงเวลาไทย"


def load_done() -> dict[str, dict]:
    if not OUT_PATH.exists():
        return {}
    data = json.loads(OUT_PATH.read_text(encoding="utf-8"))
    return {f"{r['source_file']}#{r['page_number']}": r for r in data.get("pages", [])}


def save(done: dict[str, dict]) -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    pages = sorted(done.values(), key=lambda r: (r["source_file"], r["page_number"]))
    tmp = OUT_PATH.with_suffix(".tmp")
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump({"count": len(pages), "pages": pages}, f, ensure_ascii=False, indent=2)
    tmp.replace(OUT_PATH)


def render_page(pdf_name: str, page_no: int) -> bytes:
    with fitz.open(DATA_DIR / pdf_name) as doc:
        pix = doc[page_no - 1].get_pixmap(dpi=RENDER_DPI)
        return pix.tobytes("png")


def build_config(types, is_curriculum: bool):
    kwargs = {
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "temperature": 0.0,
        "media_resolution": types.MediaResolution.MEDIA_RESOLUTION_HIGH,
        "automatic_function_calling": {"disable": True},
    }
    # ถอดความไม่ต้องคิดเยอะ ลด thinking ลงเพื่อประหยัด output token
    try:
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW)
    except Exception:  # noqa: BLE001
        pass
    if is_curriculum:
        kwargs["response_mime_type"] = "application/json"
        kwargs["response_schema"] = CURRICULUM_SCHEMA
    return types.GenerateContentConfig(**kwargs)


def call_gemini(client, types, model: str, image: bytes, mime: str, is_curriculum: bool):
    """เรียก Gemini พร้อมถอยแบบทวีคูณเมื่อชนโควตาหรือเซิร์ฟเวอร์มีปัญหา"""
    part = types.Part.from_bytes(data=image, mime_type=mime)
    prompt = PROMPT_CURRICULUM if is_curriculum else PROMPT_PAGE
    config = build_config(types, is_curriculum)

    for attempt in range(MAX_RETRIES):
        try:
            return client.models.generate_content(
                model=model, contents=[part, prompt], config=config
            )
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if is_quota_error(msg) and is_daily_quota(msg):
                raise DailyQuotaExhausted(msg) from exc
            fatal = ("API_KEY_INVALID" in msg or "PERMISSION_DENIED" in msg
                     or "NOT_FOUND" in msg)
            if fatal or attempt == MAX_RETRIES - 1:
                raise
            wait = min(60, 2 ** attempt * 5) + random.uniform(0, 3)
            reason = "ชนโควตา" if ("429" in msg or "RESOURCE_EXHAUSTED" in msg) else "ผิดพลาดชั่วคราว"
            print(f"      ⏳ {reason} รอ {wait:.0f} วิแล้วลองใหม่ ({attempt + 1}/{MAX_RETRIES})")
            time.sleep(wait)
    raise RuntimeError("unreachable")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, help="ทำแค่ N หน้า สำหรับทดลอง")
    ap.add_argument("--images-only", action="store_true", help="เฉพาะภาพแผนการเรียน")
    ap.add_argument("--file", help="ทำเฉพาะไฟล์ที่ชื่อมีข้อความนี้")
    ap.add_argument("--pages", help="เจาะจงเลขหน้า คั่นด้วยจุลภาค เช่น 18,19")
    ap.add_argument("--spread", action="store_true",
                    help="ใช้กับ --limit: สุ่มกระจายทุกไฟล์แทนที่จะเรียงจากหน้าแรก")
    ap.add_argument("--rpm", type=int, default=DEFAULT_RPM, help=f"จำกัด request ต่อนาที (ค่าเริ่ม {DEFAULT_RPM})")
    ap.add_argument("--redo", action="store_true", help="ล้างผลเดิมแล้วทำใหม่ทั้งหมด")
    ap.add_argument("--model", help="เลือกโมเดลเอง แทนค่าใน .env (โควตาแยกกันตามโมเดล)")
    ap.add_argument("--out", help="เขียนผลไปไฟล์อื่น ใช้ตอนเทียบคุณภาพระหว่างโมเดล")
    args = ap.parse_args()

    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise SystemExit("ไม่พบ GEMINI_API_KEY — รัน python -m pipeline.check_setup ก่อน")
    model = args.model or os.getenv("GEMINI_MODEL_OCR", "gemini-3.6-flash")
    global OUT_PATH
    if args.out:
        OUT_PATH = ROOT / args.out

    from google import genai
    from google.genai import types
    client = genai.Client(api_key=key)

    triage = json.loads(TRIAGE_PATH.read_text(encoding="utf-8"))
    targets = [p for p in triage["pages"] if p["tier"] == "TIER2_VLM"]
    if args.images_only:
        targets = [p for p in targets if not p["source_file"].lower().endswith(".pdf")]
    if args.file:
        targets = [p for p in targets if args.file in p["source_file"]]
    if args.pages:
        want = {int(x) for x in args.pages.split(",") if x.strip().isdigit()}
        targets = [p for p in targets if p["page_number"] in want]

    done = load_done()
    # ตัดสิน todo ก่อน แล้วค่อยล้างของเดิม — ไม่งั้น --redo คู่กับ --limit
    # จะลบผลของหน้าที่ไม่ได้ทำใหม่ทิ้งไปด้วย
    todo = list(targets) if args.redo else [
        p for p in targets if f"{p['source_file']}#{p['page_number']}" not in done
    ]
    if args.limit:
        if args.spread:
            # หยิบสลับไฟล์ทีละหน้า เพื่อให้ตัวอย่างครอบคลุมทุกเอกสาร
            buckets: dict[str, list[dict]] = {}
            for p in todo:
                buckets.setdefault(p["source_file"], []).append(p)
            mixed, order = [], list(buckets)
            while any(buckets[k] for k in order):
                for k in order:
                    if buckets[k]:
                        mixed.append(buckets[k].pop(len(buckets[k]) // 2))
            todo = mixed
        else:
            # เอาภาพแผนการเรียนขึ้นก่อน เพราะเป็นตัวที่เสี่ยงพลาดที่สุด
            todo.sort(key=lambda p: p["source_file"].lower().endswith(".pdf"))
        todo = todo[: args.limit]

    print(f"\n🤖 โมเดล {model} · เป้าหมาย {len(targets)} หน้า · ทำแล้ว {len(done)} · จะทำรอบนี้ {len(todo)}")
    if not todo:
        print("   ไม่มีอะไรต้องทำ — ครบแล้ว")
        return

    interval = 60.0 / max(args.rpm, 1)
    tok_in = tok_out = 0
    failed: list[str] = []
    quota_streak = 0
    stopped_by_quota = False
    started = time.time()

    for i, page in enumerate(todo, 1):
        name, page_no = page["source_file"], page["page_number"]
        is_pdf = name.lower().endswith(".pdf")
        is_curriculum = not is_pdf
        label = f"{name[:34]}{'…' if len(name) > 34 else ''} หน้า {page_no}"
        print(f"   [{i:>3}/{len(todo)}] {label}")

        try:
            if is_pdf:
                image, mime = render_page(name, page_no), "image/png"
            else:
                path = DATA_DIR / name
                image = path.read_bytes()
                mime = "image/webp" if path.suffix.lower() == ".webp" else "image/jpeg"

            resp = call_gemini(client, types, model, image, mime, is_curriculum)
            text = (resp.text or "").strip()
            if not text:
                raise ValueError("โมเดลตอบกลับว่าง")

            usage = getattr(resp, "usage_metadata", None)
            pin = getattr(usage, "prompt_token_count", 0) or 0
            pout = (getattr(usage, "candidates_token_count", 0) or 0) + \
                   (getattr(usage, "thoughts_token_count", 0) or 0)
            tok_in += pin
            tok_out += pout

            done[f"{name}#{page_no}"] = {
                "source_file": name,
                "page_number": page_no,
                "printed_page": page.get("printed_page"),
                "tier": "TIER2_VLM",
                "kind": "curriculum_json" if is_curriculum else "page_markdown",
                "content": text,
                "tokens_in": pin,
                "tokens_out": pout,
                "model": model,
            }
            save(done)
            print(f"          ✅ {len(text):,} ตัวอักษร · token {pin:,}→{pout:,}")

        except DailyQuotaExhausted as exc:
            stopped_by_quota = True
            quota = quota_limit_from(str(exc))
            remain = len(targets) - len(done)
            print("\n" + "─" * 60)
            print("🛑 ใช้โควตาฟรีของวันนี้หมดแล้ว หยุดตรงนี้ก่อน")
            if quota:
                days = -(-remain // quota)  # ปัดขึ้น
                print(f"   โควตา free tier ของ {model} = {quota} ครั้ง/วัน")
                print(f"   เหลืออีก {remain} หน้า → ถ้าใช้ free tier ต่อ ต้องทำอีกราว {days} วัน")
            print(f"   ทำสำเร็จแล้ว {len(done)} หน้า · บันทึกครบทุกหน้า ไม่มีอะไรหาย")
            print(f"   โควตารีเซ็ต {next_reset_text()}")
            print("\n   เลือกได้ 2 ทาง:")
            print("     1) รอถึงเวลารีเซ็ตแล้วรันคำสั่งเดิมซ้ำ — ฟรี แต่ต้องทำหลายวัน")
            print("        python -m pipeline.extract.vlm_ocr")
            print("     2) เปิด billing ที่ aistudio.google.com/billing แล้วรันรวดเดียวจบ")
            pi, po = price_of(model)
            per_page = (1400 * pi + 900 * po) / 1e6
            print(f"        ค่าใช้จ่ายส่วนที่เหลือประมาณ {remain * per_page * USD_TO_THB:.0f} บาท")
            print("─" * 60)
            break

        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            print(f"          ❌ {msg.splitlines()[0][:120]}")
            failed.append(label)

            if is_quota_error(msg):
                quota_streak += 1
                # ชนโควตาติดกันหลายหน้า = ไม่ใช่จังหวะชั่วคราวแล้ว หยุดดีกว่าไล่ยิงเปล่า
                if quota_streak >= QUOTA_STREAK_LIMIT:
                    stopped_by_quota = True
                    print("\n" + "─" * 60)
                    print(f"🛑 ชนโควตาติดกัน {quota_streak} หน้า — น่าจะหมดโควตาของวันนี้แล้ว")
                    print(f"   ทำสำเร็จไปแล้ว {len(done)} หน้า บันทึกครบ ไม่มีอะไรหาย")
                    print(f"   ลองใหม่หลัง {next_reset_text()}")
                    print("       python -m pipeline.extract.vlm_ocr")
                    print("─" * 60)
                    break
            else:
                quota_streak = 0

            if "API_KEY_INVALID" in msg or "NOT_FOUND" in msg:
                print("\n   หยุดก่อน — ปัญหาที่คีย์หรือชื่อโมเดล ไม่ใช่เรื่องชั่วคราว")
                break

        else:
            quota_streak = 0

        if i < len(todo):
            time.sleep(interval)

    p_in, p_out = price_of(model)
    usd = tok_in / 1e6 * p_in + tok_out / 1e6 * p_out
    mins = (time.time() - started) / 60
    print("\n" + "═" * 60)
    print(f"เสร็จ {len(done)}/{len(targets)} หน้า · ใช้เวลา {mins:.1f} นาที")
    print(f"token รอบนี้ {tok_in:,} เข้า / {tok_out:,} ออก")
    print(f"ค่าใช้จ่ายจริงรอบนี้ ${usd:.3f} ≈ {usd * USD_TO_THB:.2f} บาท (0 บาทถ้าอยู่ใน free tier)")
    if done and len(done) < len(targets):
        remain = len(targets) - len(done)
        avg = usd / max(len(todo) - len(failed), 1)
        print(f"เหลืออีก {remain} หน้า ≈ {avg * remain * USD_TO_THB:.2f} บาท — รันคำสั่งเดิมซ้ำได้เลย ทำต่อจากที่ค้าง")
    if failed:
        print(f"\n⚠️  ล้มเหลว {len(failed)} หน้า (รันซ้ำจะลองใหม่ให้เอง):")
        for f in failed[:10]:
            print(f"     · {f}")
    print(f"บันทึกที่ {OUT_PATH.relative_to(ROOT)}")
    print("═" * 60)


if __name__ == "__main__":
    main()

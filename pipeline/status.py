"""
ดูสถานะท่อข้อมูลทั้งหมด — รันได้ตลอดเวลา ไม่กระทบงานที่กำลังทำอยู่ ไม่ใช้โควตา API

ใช้: python -m pipeline.status          ดูครั้งเดียว
     python -m pipeline.status --watch  ดูแบบอัปเดตทุก 10 วินาที (Ctrl+C เพื่อออก)
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
TRIAGE = ROOT / "reports" / "triage.json"
TIER01 = ROOT / "store" / "extracted_tier01.json"
TIER2 = ROOT / "store" / "extracted_tier2.json"


def load(path: Path) -> dict | None:
    """อ่านไฟล์แบบทนต่อการที่อีกโปรเซสกำลังเขียนอยู่"""
    if not path.exists():
        return None
    for _ in range(3):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, PermissionError):
            time.sleep(0.3)
    return None


def bar(done: int, total: int, width: int = 32) -> str:
    if total <= 0:
        return "─" * width
    filled = int(width * done / total)
    return "█" * filled + "░" * (width - filled)


def ocr_running() -> bool:
    """ดูว่ามีโปรเซส python ที่รัน vlm_ocr อยู่ไหม"""
    try:
        out = subprocess.run(
            ["wmic", "process", "where", "name='python.exe'", "get", "commandline"],
            capture_output=True, text=True, timeout=10,
        ).stdout
        return "vlm_ocr" in out
    except Exception:  # noqa: BLE001
        return False


def show() -> bool:
    """แสดงสถานะ คืนค่า True ถ้ายังมีงานค้างอยู่"""
    print(f"\n📊 สถานะท่อข้อมูล  ({datetime.now().strftime('%H:%M:%S')})")
    print("═" * 58)

    triage = load(TRIAGE)
    if not triage:
        print("❌ ยังไม่ได้ triage — รัน: python -m pipeline.extract.triage")
        return False

    tiers = Counter(p["tier"] for p in triage["pages"])
    free_target = tiers["TIER0_TEXT"] + tiers["TIER1_TABLE"]
    vlm_target = tiers["TIER2_VLM"]

    t01 = load(TIER01)
    n01 = t01["count"] if t01 else 0
    print(f"Tier 0+1  ดึงฟรี   {bar(n01, free_target)}  {n01}/{free_target}")

    t2 = load(TIER2)
    n2 = t2["count"] if t2 else 0
    print(f"Tier 2    ใช้ VLM  {bar(n2, vlm_target)}  {n2}/{vlm_target}")

    if t2 and t2["pages"]:
        models = Counter(p.get("model", "?") for p in t2["pages"])
        print("\nโมเดลที่ใช้:")
        for name, n in models.most_common():
            print(f"   {name:<26} {n:>3} หน้า")
        if len(models) > 1:
            print("   ⚠️  มีมากกว่าหนึ่งโมเดล — ถ้าอยากให้ชุดข้อมูลเป็นเนื้อเดียวกัน")
            print("       ให้รัน --redo ด้วยโมเดลเดียวทั้งหมด")

        tok_in = sum(p.get("tokens_in", 0) for p in t2["pages"])
        tok_out = sum(p.get("tokens_out", 0) for p in t2["pages"])
        print(f"\ntoken สะสม: {tok_in:,} เข้า / {tok_out:,} ออก")

    running = ocr_running()
    remain = vlm_target - n2
    print()
    if running:
        print(f"🟢 กำลังทำงานอยู่ — เหลืออีก {remain} หน้า")
        print("   (ปิดหน้าต่างนี้ได้ งานไม่หยุด · ผลบันทึกทีละหน้าอยู่แล้ว)")
    elif remain > 0:
        print(f"🟡 ไม่มีโปรเซสทำงานอยู่ · เหลืออีก {remain} หน้า")
        print("   รันต่อ: python -m pipeline.extract.vlm_ocr --model gemini-3.5-flash-lite --rpm 15")
    else:
        print("✅ สกัดข้อมูลครบทุกหน้าแล้ว")
        print("   ขั้นต่อไป: python -m pipeline.extract.verify --fix")
    print("═" * 58)
    return running or remain > 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--watch", action="store_true", help="อัปเดตทุก 10 วินาที")
    args = ap.parse_args()

    if not args.watch:
        show()
        return
    try:
        while True:
            has_work = show()
            if not has_work:
                break
            time.sleep(10)
    except KeyboardInterrupt:
        print("\nหยุดดูแล้ว (งานเบื้องหลังยังทำงานต่อ)")


if __name__ == "__main__":
    main()

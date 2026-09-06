"""
ดึงเนื้อหาเว็บภาควิชา iote.kmitl.ac.th

วิธี: ใช้ WordPress REST API หา "รายการหน้าทั้งหมด" (แม่นและครบกว่าการเดา URL เอง)
      แล้วดึง HTML ที่ render แล้วของแต่ละหน้ามาอ่านเนื้อหา

ทำไมต้องสองขั้น: เว็บนี้ใช้ Elementor ซึ่งเก็บเนื้อหาไว้ใน postmeta
ฟิลด์ content.rendered ของ API เลยได้ข้อความไม่ครบ (หน้าอาจารย์หายอีเมลกับประวัติทั้งหมด)
ต้องดึงหน้าจริงมาอ่านถึงจะได้ครบ

ใช้: python -m pipeline.parse.web_wp
ผล : store/web_pages.json  (ข้อความหน้า + เนื้อหา popup แยกกัน)
"""
from __future__ import annotations

import io
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
OUT_PATH = ROOT / "store" / "web_pages.json"

BASE = "https://www.iote.kmitl.ac.th"
API = f"{BASE}/wp-json/wp/v2"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; IoTE-Chatbot/1.0; +KMITL research)"}
DELAY = 0.8          # เว้นจังหวะ ไม่ถล่มเซิร์ฟเวอร์ภาควิชา
TIMEOUT = 30

# ส่วนของหน้าที่ไม่ใช่เนื้อหา ตัดทิ้งก่อนอ่าน
DROP_TAGS = ["script", "style", "noscript", "svg", "iframe", "form"]
DROP_SELECTORS = [
    "header", "footer", "nav", "aside",
    ".elementor-location-header", ".elementor-location-footer",
    "#site-navigation", ".menu", ".breadcrumb", ".screen-reader-text",
]


def extract(html: str) -> tuple[str, list[str]]:
    """
    คืน (ข้อความของหน้า, รายการเนื้อหา popup)

    เว็บนี้ใช้ปลั๊กอิน Popup Maker เก็บ "การ์ดรายละเอียดอาจารย์" ไว้ใน popup
    ซึ่ง WordPress ฝังไว้ในทุกหน้าของเว็บ ไม่ใช่เฉพาะหน้าที่ใช้จริง
    ถ้าไม่แยกออก ทุกหน้าจะมีข้อความซ้ำกัน 22,000 ตัวอักษร แล้วการค้นหาจะพังหมด
    จึงดึงออกมาเก็บแยก — เป็นขยะสำหรับหน้าทั่วไป แต่เป็นข้อมูลชั้นดีของหน้าอาจารย์
    """
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(DROP_TAGS):
        tag.decompose()

    popups: list[str] = []
    for node in soup.select(".pum-container, .pum-overlay"):
        txt = node.get_text("\n", strip=True)
        txt = re.sub(r"\n?(X|Read More)\n?", "\n", txt).strip()
        if len(txt) > 40:
            popups.append(unicodedata.normalize("NFC", txt))
        node.decompose()

    for sel in DROP_SELECTORS:
        for node in soup.select(sel):
            node.decompose()

    # .page-content คือกล่องเนื้อหาจริงของธีมนี้ — เจาะจงกว่า main/body มาก
    main = (soup.select_one(".page-content")
            or soup.select_one("main")
            or soup.select_one("article")
            or soup.body
            or soup)

    text = main.get_text("\n", strip=True)
    text = unicodedata.normalize("NFC", text)
    lines, seen_blank = [], False
    for line in text.splitlines():
        line = re.sub(r"[ \t ]+", " ", line).strip()
        if line:
            lines.append(line)
            seen_blank = False
        elif not seen_blank and lines:
            lines.append("")
            seen_blank = True
    return "\n".join(lines).strip(), popups


def list_pages(client: httpx.Client) -> list[dict]:
    """ถามรายการหน้าทั้งหมดจาก REST API — ครบกว่าการ hardcode URL ไว้เอง"""
    items: list[dict] = []
    for kind in ("pages", "posts"):
        page = 1
        while True:
            r = client.get(f"{API}/{kind}", params={
                "per_page": 100, "page": page,
                "_fields": "id,slug,link,title,modified,type",
            })
            if r.status_code != 200:
                break
            batch = r.json()
            if not batch:
                break
            items.extend(batch)
            if len(batch) < 100:
                break
            page += 1
            time.sleep(DELAY)
    return items


def main() -> None:
    records: list[dict] = []
    skipped: list[str] = []
    # popup ถูกฝังเหมือนกันทุกหน้า เก็บชุดเดียวพอ ไม่งั้นไฟล์บวม 25 เท่า
    all_popups: list[str] = []
    popup_seen: set[str] = set()

    with httpx.Client(headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
        print("📋 ขอรายการหน้าจาก WordPress REST API...")
        listing = list_pages(client)
        print(f"   พบ {len(listing)} รายการ\n")

        for i, item in enumerate(listing, 1):
            url = item["link"]
            title = BeautifulSoup(item["title"]["rendered"], "html.parser").get_text(strip=True)
            label = f"{title[:40]:<42}"
            try:
                resp = client.get(url)
                if resp.status_code != 200:
                    print(f"   [{i:>2}/{len(listing)}] {label} ❌ HTTP {resp.status_code}")
                    skipped.append(f"{title} ({resp.status_code})")
                    continue
                resp.encoding = "utf-8"
                text, popups = extract(resp.text)
            except Exception as exc:  # noqa: BLE001
                print(f"   [{i:>2}/{len(listing)}] {label} ❌ {str(exc)[:50]}")
                skipped.append(f"{title} ({exc})")
                continue

            if len(text) < 60 and not popups:
                print(f"   [{i:>2}/{len(listing)}] {label} ⏭  ว่าง ({len(text)} ตัวอักษร) ข้าม")
                skipped.append(f"{title} (ว่าง)")
                continue

            records.append({
                "id": item["id"],
                "type": item.get("type", "page"),
                "slug": item["slug"],
                "url": url,
                "title": title,
                "modified": item.get("modified"),
                "text": text,
                "n_popups": len(popups),
            })
            for t in popups:
                if t not in popup_seen:
                    popup_seen.add(t)
                    all_popups.append(t)
            pop_note = f" + popup {len(popups)}" if popups else ""
            print(f"   [{i:>2}/{len(listing)}] {label} ✅ {len(text):>6,} ตัวอักษร{pop_note}")
            time.sleep(DELAY)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with io.open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump({"count": len(records), "popups_count": len(all_popups),
                   "popups": all_popups, "pages": records}, f, ensure_ascii=False, indent=2)

    chars = sum(len(r["text"]) for r in records)
    size_mb = OUT_PATH.stat().st_size / 1024 / 1024
    print("\n" + "═" * 60)
    print(f"ดึงได้ {len(records)} หน้า · {chars:,} ตัวอักษร · ไฟล์ {size_mb:.1f} MB")
    if skipped:
        print(f"ข้าม {len(skipped)} หน้า (ว่างหรือเข้าไม่ได้):")
        for s in skipped[:8]:
            print(f"   · {s}")
    print(f"บันทึกที่ {OUT_PATH.relative_to(ROOT)}")
    print("═" * 60)


if __name__ == "__main__":
    main()

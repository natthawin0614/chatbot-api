"""
ข้อมูลรับสมัครสดจากระบบรับสมัครของ สจล. (admission.reg.kmitl.ac.th) — เฉพาะหลักสูตรไอโอที

mytcas บอกจำนวนรับ/สัดส่วนคะแนน แต่ไม่บอก "วันเปิด-ปิดรับสมัคร ค่าสมัคร และประกาศ PDF ของแต่ละโครงการ"
ซึ่งระบบรับสมัครของสถาบันมีครบ (รวมโครงการรับตรงที่ไม่ผ่าน TCAS เช่น ปวส. ต่อเนื่อง)

ที่มา: GET https://admission.reg.kmitl.ac.th/api/?function=get-view&table=CONFIG_CURRICULUM
  (API ที่หน้าเว็บรับสมัครใช้เอง ไม่ต้องล็อกอิน แต่ไม่ใช่ API ทางการ เปลี่ยนรูปแบบเมื่อไหร่ก็ได้ → FormatChanged)
ดึงวันละครั้ง (KMITL_ADMISSION_TTL_HOURS, ค่าเริ่ม 24) — ข้อมูลเปลี่ยนไม่บ่อย แต่ "เปิดอยู่/ปิดแล้ว/เหลือกี่วัน"
คำนวณใหม่ทุกครั้งที่ตอบจากวันที่วันนี้ ไม่ใช่วันที่ดึง

ใช้: python -m app.retrieve.kmitl_admission            ดึงใหม่ + พิมพ์สรุป
     python -m app.retrieve.kmitl_admission --context  พิมพ์บล็อกที่ส่งให้ LLM
     python -m app.retrieve.kmitl_admission --selftest ทดสอบด้วยข้อมูลจำลอง ไม่ต่อเน็ต
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = os.getenv("KMITL_ADMISSION_API", "https://admission.reg.kmitl.ac.th/api/")
SITE = "https://admission.reg.kmitl.ac.th"
CACHE = Path(os.getenv("KMITL_ADMISSION_CACHE", str(ROOT / "store" / "kmitl_admission_cache.json")))
TTL = int(float(os.getenv("KMITL_ADMISSION_TTL_HOURS", "24")) * 3600)
TIMEOUT = 15                     # ทั้งสถาบัน ~2 MB
TH = timezone(timedelta(hours=7))
MARK = "ข้อมูลวันรับสมัครสดจากระบบรับสมัคร สจล."   # pipeline ใช้หาว่าบริบทมีบล็อกนี้ไหม
SOON_DAYS = 14                   # ปิดภายในกี่วันถึงเตือนว่า "ใกล้ปิด"
NEEDED = ("YEAR", "ROUND_NAME_TH", "PROJECT_NAME_TH", "CURRICULUM_FULL_NAME_TH",
          "START_APPLICATION_DATE", "END_APPLICATION_DATE")
THAI_MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
FAMILY_NAMES = {
    "iot_bachelor": "วศ.บ. วิศวกรรมไอโอทีและสารสนเทศ (หลักสูตรปกติ)",
    "dual_degree": "สองปริญญา ฟิสิกส์อุตสาหกรรม + วิศวกรรมไอโอที (คณะวิทยาศาสตร์)",
    "cs_iot_cont": "วศ.บ. วิศวกรรมคอมพิวเตอร์และไอโอที (ต่อเนื่อง จาก ปวส.)",
    "grad_aiot": "ป.โท/ป.เอก เอไอโอทีและสารสนเทศ",
}

_lock = threading.Lock()
_refreshing = threading.Event()
_mem: dict | None = None


class FormatChanged(RuntimeError):
    """JSON ของระบบรับสมัครไม่ใช่รูปแบบที่โค้ดนี้รู้จัก"""


def thai_date(d: str | date | None) -> str:
    if not d:
        return "ไม่ระบุ"
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return f"{d.day} {THAI_MONTHS[d.month - 1]} {d.year + 543}"


def family_of(curriculum_th: str) -> str | None:
    """ชื่อหลักสูตรภาษาไทย → ตระกูลหลักสูตรในระบบเรา (None = ไม่ใช่ไอโอที)
    กรองด้วยชื่อไทยเท่านั้น — ชื่ออังกฤษ "BIOTECHNOLOGY" มีคำว่า IOT อยู่ข้างใน"""
    n = curriculum_th or ""
    if "ไอโอที" not in n:
        return None
    if "สองปริญญา" in n:
        return "dual_degree"
    if "ต่อเนื่อง" in n:
        return "cs_iot_cont"
    if "มหาบัณฑิต" in n or "ดุษฎีบัณฑิต" in n:
        return "grad_aiot"
    return "iot_bachelor"


# ── ดึงข้อมูล ──────────────────────────────────────────────────────────
def _get_rows(since: date) -> list:
    qs = urllib.parse.urlencode([
        ("function", "get-view"), ("table", "CONFIG_CURRICULUM"),
        ("where[]", json.dumps({"ENABLED": 1})),
        ("where[]", json.dumps({"END_APPLICATION_DATE": [">=", since.isoformat()]})),
    ])
    req = urllib.request.Request(f"{API}?{qs}", headers={"User-Agent": "Mozilla/5.0 (IoTE chatbot)"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8"))


def parse(rows) -> dict:
    """แถวดิบทั้งสถาบัน → โครงการของหลักสูตรไอโอที ปีรับสมัครล่าสุด"""
    if not isinstance(rows, list):
        raise FormatChanged(f"คาดว่าได้ list แต่ได้ {type(rows).__name__}")
    if rows and not all(k in rows[0] for k in NEEDED):
        raise FormatChanged(f"ไม่มีช่อง {[k for k in NEEDED if k not in rows[0]]} (keys={sorted(rows[0])[:10]})")
    iot = [r for r in rows if family_of(r.get("CURRICULUM_FULL_NAME_TH"))]
    years = [int(r["YEAR"]) for r in iot if str(r.get("YEAR") or "").isdigit()]
    year = max(years) if years else None
    projects = []
    for r in iot:
        if year and str(r.get("YEAR")) != str(year):
            continue
        try:
            start, end = (date.fromisoformat(str(r[k])[:10]).isoformat()
                          for k in ("START_APPLICATION_DATE", "END_APPLICATION_DATE"))
        except (TypeError, ValueError) as e:
            raise FormatChanged(f"วันที่อ่านไม่ออก: {r.get('START_APPLICATION_DATE')!r} / {r.get('END_APPLICATION_DATE')!r}") from e
        fee = str(r.get("APPLICATION_FEE") or "").strip()
        projects.append({
            "family": family_of(r["CURRICULUM_FULL_NAME_TH"]),
            "round": (r.get("ROUND_NAME_TH") or "").strip(),
            "project": (r.get("PROJECT_NAME_TH") or "").strip(),
            "curriculum": r["CURRICULUM_FULL_NAME_TH"].strip(),
            "faculty": (r.get("FACULTY_NAME_TH") or "").strip(),
            "start": start, "end": end,
            "fee": int(fee) if fee.isdigit() else None,
            "pdf": (r.get("URL") or "").strip() or None,       # บางแถวมีช่องว่างนำหน้า
            # เพดานกว้างพอไม่ตัดหมายเหตุกลางประโยค (เดิม 200 — แบบเดียวกับคุณสมบัติ mytcas ที่ถูกตัดกลางคำ)
            "remark": " ".join((r.get("REMARK") or "").split())[:800] or None,
        })
    projects.sort(key=lambda p: (p["family"], p["end"], p["project"]))
    return {"year": year, "projects": projects}


def fetch() -> dict:
    today = datetime.now(TH).date()
    # ย้อนหลัง 1 ปี เพื่อให้เห็นโครงการที่ปิดไปแล้วของปีนี้ด้วย (ตอบได้ว่า "ปิดไปแล้วเมื่อ...")
    data = parse(_get_rows(today - timedelta(days=365)))
    return {"fetched_at": datetime.now(TH).isoformat(timespec="seconds"),
            "source": SITE, **data}


def refresh() -> dict | None:
    global _mem
    try:
        data = fetch()
    except Exception as e:                        # noqa: BLE001 — เน็ตล่ม/รูปแบบเปลี่ยน ใช้ของเดิม
        kind = "format_changed" if isinstance(e, FormatChanged) else "fetch_failed"
        print(f"[kmitl-admission] {kind}: {e}", file=sys.stderr, flush=True)
        with _lock:
            if _mem is not None:
                _mem["last_error"] = {"at": datetime.now(TH).isoformat(timespec="seconds"),
                                      "kind": kind, "error": str(e)[:200]}
        return None
    print(f"[kmitl-admission] ดึงสำเร็จ {data['fetched_at']} · ปี {data['year']} · "
          f"{len(data['projects'])} โครงการของหลักสูตรไอโอที", file=sys.stderr, flush=True)
    with _lock:
        _mem = data
        try:
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(CACHE)
        except OSError as e:
            print(f"[kmitl-admission] เขียนแคชไม่ได้: {e}", file=sys.stderr)
    return data


def _age(data: dict) -> float:
    return time.time() - datetime.fromisoformat(data["fetched_at"]).timestamp()


def _failed_recently(data: dict) -> bool:
    at = (data.get("last_error") or {}).get("at")
    return bool(at) and time.time() - datetime.fromisoformat(at).timestamp() < 3600


def _refresh_bg() -> None:
    if _refreshing.is_set():
        return
    _refreshing.set()

    def run():
        try:
            refresh()
        finally:
            _refreshing.clear()
    threading.Thread(target=run, daemon=True, name="kmitl-admission-refresh").start()


def get() -> dict | None:
    """ข้อมูลล่าสุด — เก่าเกิน TTL สั่งดึงใหม่เบื้องหลังแล้วคืนของเดิมไปก่อน"""
    global _mem
    with _lock:
        if _mem is None and CACHE.exists():
            try:
                _mem = json.loads(CACHE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _mem = None
        data = _mem
    if data is None:
        return refresh()
    if _age(data) > TTL and not _failed_recently(data):
        _refresh_bg()
    return data


def status() -> dict:
    """สำหรับ /api/health"""
    with _lock:
        data = _mem
    if data is None:
        return {"ok": False, "fetched_at": None, "note": "ยังไม่มีข้อมูล"}
    out = {"ok": _age(data) <= TTL * 3, "fetched_at": data.get("fetched_at"),
           "age_hours": round(_age(data) / 3600, 1), "year": data.get("year"),
           "projects": len(data.get("projects") or [])}
    if data.get("last_error"):
        out["last_error"] = data["last_error"]
    return out


# ── บล็อกบริบทให้ LLM ──────────────────────────────────────────────────
def state_of(p: dict, today: date) -> str:
    """สถานะ ณ วันที่ตอบ — คำนวณที่นี่ ไม่ให้ LLM เทียบวันที่เอง (LLM ไม่รู้ว่าวันนี้วันอะไร)"""
    start, end = date.fromisoformat(p["start"]), date.fromisoformat(p["end"])
    if today > end:
        return f"ปิดรับสมัครแล้ว (ปิดเมื่อ {thai_date(end)})"
    if today < start:
        return f"ยังไม่เปิด จะเปิด {thai_date(start)} (อีก {(start - today).days} วัน)"
    left = (end - today).days
    if left == 0:
        return "เปิดรับอยู่ วันนี้เป็นวันสุดท้าย"
    return f"เปิดรับอยู่ เหลืออีก {left} วัน" + (" (ใกล้ปิดแล้ว)" if left <= SOON_DAYS else "")


def live_context(families: list[str] | None = None, today: date | None = None) -> tuple[str, list[dict]]:
    """
    families: ตระกูลหลักสูตร (iot_bachelor, dual_degree, cs_iot_cont, grad_aiot) ว่าง = ทุกหลักสูตรไอโอที
    คืน ("", []) ถ้าไม่มีข้อมูลเลย
    """
    data = get()
    if not data:
        return "", []
    today = today or datetime.now(TH).date()
    fams = families or list(FAMILY_NAMES)
    projects = [p for p in data.get("projects") or [] if p["family"] in fams]
    stale = _age(data) > TTL * 3
    head = [
        f"### {MARK} (admission.reg.kmitl.ac.th)",
        f"ปีที่รับสมัคร: เข้าศึกษาปีการศึกษา {data.get('year') or 'ไม่ระบุ'} · วันนี้คือ {thai_date(today)} "
        f"· ดึงข้อมูลเมื่อ {thai_date(data['fetched_at'][:10])}",
        "กฎการตอบ: บอกสถานะตามที่เขียนในวงเล็บ [ ] ตรง ๆ (เปิดอยู่/ปิดแล้ว/ยังไม่เปิด/เหลือกี่วัน) ห้ามคำนวณวันเอง "
        "· บอกวันเปิด-ปิดรับสมัครและค่าสมัคร · ให้ลิงก์ประกาศ PDF ของโครงการที่ตอบ "
        f"และลิงก์ระบบรับสมัคร {SITE} · บอกว่าข้อมูลดึงเมื่อวันไหน",
    ]
    if stale:
        head.append(f"หมายเหตุที่ต้องบอกผู้ถาม: ตอนนี้เชื่อมต่อระบบรับสมัคร สจล. ไม่ได้ ข้อมูลนี้ดึงไว้เมื่อ "
                    f"{thai_date(data['fetched_at'][:10])} อาจไม่ใช่ล่าสุด")
    if not projects:
        head.append("ไม่พบโครงการรับสมัครของหลักสูตรที่ถามในปีนี้ในระบบรับสมัคร สจล. — บอกผู้ถามตรง ๆ "
                    f"และแนะนำให้ติดตามประกาศที่ {SITE} และ https://www.iote.kmitl.ac.th/admission/")
        return "\n".join(head), [{"where": "ระบบรับสมัคร สจล.", "detail": SITE, "url": SITE, "verified": True}]
    if not any(today <= date.fromisoformat(p["end"]) for p in projects):
        head.append("ขณะนี้ทุกโครงการด้านล่างปิดรับสมัครแล้ว — ประโยคแรกต้องบอกว่าตอนนี้ไม่มีโครงการที่เปิดรับ")
    parts = ["\n".join(head)]
    for fam in fams:
        ps = [p for p in projects if p["family"] == fam]
        if not ps:
            continue
        lines = [FAMILY_NAMES.get(fam, fam)]
        for p in ps:
            fee = "ไม่ระบุ" if p["fee"] is None else ("ไม่เสียค่าสมัคร" if p["fee"] == 0 else f"ค่าสมัคร {p['fee']:,} บาท")
            line = (f"  - {p['project']} · รอบ {p['round']} · สมัคร {thai_date(p['start'])} – {thai_date(p['end'])} "
                    f"[{state_of(p, today)}] · {fee}")
            if p["pdf"]:
                line += f" · ประกาศ: {p['pdf']}"
            if p["remark"]:
                line += f" · หมายเหตุ: {p['remark']}"
            lines.append(line)
        parts.append("\n".join(lines))
    srcs = [{"where": f"ระบบรับสมัคร สจล. ปีการศึกษา {data.get('year')}",
             "detail": f"{SITE} (ดึงเมื่อ {thai_date(data['fetched_at'][:10])})",
             "url": SITE, "verified": True}]
    return "\n\n".join(parts), srcs


def start_background_refresh() -> None:
    try:
        if get() is None:
            print("[kmitl-admission] ยังไม่มีข้อมูล (ดึงไม่สำเร็จ) — จะลองใหม่เมื่อมีคนถาม", file=sys.stderr)
    except Exception as e:                        # noqa: BLE001
        print(f"[kmitl-admission] {e}", file=sys.stderr)


def _selftest() -> None:
    """ข้อมูลจำลอง ไม่ต่อเน็ต"""
    def row(year, cur, start, end, fee="300", url=" https://x/a.pdf", name="โครงการทดสอบ"):
        return {"YEAR": year, "ROUND_NAME_TH": "Portfolio", "PROJECT_NAME_TH": name,
                "CURRICULUM_FULL_NAME_TH": cur, "START_APPLICATION_DATE": start,
                "END_APPLICATION_DATE": end, "APPLICATION_FEE": fee, "URL": url}
    iot = "วิศวกรรมศาสตรบัณฑิต สาขาวิชาวิศวกรรมไอโอทีและสารสนเทศ"
    dual = "วิทยาศาสตรบัณฑิต สาขาวิชาฟิสิกส์อุตสาหกรรมและวิศวกรรมระบบไอโอทีและสารสนเทศ (สองปริญญา)"
    rows = [
        row("2570", iot, "2026-11-09", "2027-01-28", name="เปิดอยู่"),
        row("2570", dual, "2026-09-01", "2026-10-30", name="ปิดแล้ว"),
        row("2570", iot, "2027-03-01", "2027-03-15", fee="0", name="ยังไม่เปิด"),
        row("2569", iot, "2025-11-01", "2026-01-28", name="ปีเก่า"),
        row("2570", "วิทยาศาสตรบัณฑิต สาขาวิชาเทคโนโลยีชีวภาพอุตสาหกรรม", "2026-11-09", "2027-01-28", name="ชีวะ"),
    ]
    d = parse(rows)
    names = {p["project"] for p in d["projects"]}
    assert d["year"] == 2570 and names == {"เปิดอยู่", "ปิดแล้ว", "ยังไม่เปิด"}, names   # ไม่มีปีเก่า/ชีวะ
    assert all(p["pdf"] == "https://x/a.pdf" for p in d["projects"])                    # ตัดช่องว่างนำหน้า
    today = date(2026, 12, 18)
    by = {p["project"]: state_of(p, today) for p in d["projects"]}
    assert by["เปิดอยู่"].startswith("เปิดรับอยู่ เหลืออีก 41 วัน"), by
    assert by["ปิดแล้ว"].startswith("ปิดรับสมัครแล้ว"), by
    assert by["ยังไม่เปิด"].startswith("ยังไม่เปิด"), by
    assert state_of({"start": "2027-01-01", "end": "2027-01-28"}, date(2027, 1, 28)).endswith("วันสุดท้าย")
    assert "ใกล้ปิด" in state_of({"start": "2027-01-01", "end": "2027-01-28"}, date(2027, 1, 20))
    try:
        parse([{"foo": 1}])
        raise AssertionError("ควร raise FormatChanged")
    except FormatChanged:
        pass
    global _mem
    old = _mem
    try:
        _mem = {"fetched_at": datetime.now(TH).isoformat(timespec="seconds"), **d}
        text = live_context(["iot_bachelor"], today)[0]
        assert "- เปิดอยู่ ·" in text and "- ปิดแล้ว ·" not in text and "ไม่เสียค่าสมัคร" in text, text
        text = live_context(None, date(2027, 6, 1))[0]
        assert "ไม่มีโครงการที่เปิดรับ" in text, text
        text = live_context(["grad_aiot"], today)[0]
        assert "ไม่พบโครงการ" in text, text
    finally:
        _mem = old
    print("selftest ผ่าน: กรองเฉพาะไอโอที (ไม่ติดไบโอเทค) · เลือกปีล่าสุด · สถานะเปิด/ปิด/ยังไม่เปิด/เหลือกี่วัน "
          "· ทุกโครงการปิดแล้วบอกตรง ๆ · ไม่มีโครงการบอกตรง ๆ · จับรูปแบบเปลี่ยนได้")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if "--selftest" in sys.argv:
        _selftest()
        sys.exit(0)
    if "--context" in sys.argv:
        print(live_context()[0])
        sys.exit(0)
    d = refresh()
    if not d:
        sys.exit(1)
    print(f"ปีการศึกษา {d['year']} · {len(d['projects'])} โครงการ")
    for p in d["projects"]:
        print(f"  {p['family']:13s} {p['start']} → {p['end']}  {p['fee']}  {p['project']}")
    print(f"บันทึกที่ {CACHE}")

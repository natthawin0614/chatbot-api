"""
ข้อมูลรับสมัครสดจาก mytcas (ระบบกลางของ ทปอ.) — จำนวนรับแต่ละรอบ โครงการ เกณฑ์คะแนน ค่าเทอม

ทำไมต้องดึงสด: จำนวนรับเปลี่ยนทุกปี (เว็บภาคเขียน Portfolio 35 บ้าง 75 บ้าง แต่ TCAS70 จริงคือ 80)
ที่มา: ไฟล์ JSON สาธารณะที่หน้า course.mytcas.com ใช้แสดงผลเอง
    <BASE>/courses.json            ข้อมูลหลักสูตรทั้งประเทศ (ชื่อ ค่าเทอม)
    <BASE>/rounds/<program_id>.json  โครงการแต่ละรอบของหลักสูตรนั้น
⚠️ ไม่ใช่ API ที่ประกาศเป็นทางการ ถ้า mytcas เปลี่ยนรูปแบบ ดึงไม่ได้ → ใช้ค่าล่าสุดที่เคยดึงได้ พร้อมบอกวันที่

ความสดของข้อมูล:
  * เก็บผลไว้ใน store/mytcas_cache.json (ข้ามการรีสตาร์ทได้)
  * อายุเกิน MYTCAS_TTL_MINUTES (ค่าเริ่มต้น 60 นาที) → ดึงใหม่เบื้องหลัง ผู้ใช้ไม่ต้องรอ
  * ยังไม่เคยมีข้อมูลเลย → ดึงทันที (รอ ~1-3 วิครั้งแรกครั้งเดียว)
  * ทุกคำตอบต้องบอก: ปี TCAS / ปีการศึกษา / วันเวลาที่ดึง / วันที่มหาวิทยาลัยแก้ข้อมูลล่าสุด

ใช้เดี่ยว ๆ:
    python -m app.retrieve.mytcas            ดึงใหม่แล้วพิมพ์สรุป
    python -m app.retrieve.mytcas --context  พิมพ์บล็อกที่จะส่งให้ LLM
    python -m app.retrieve.mytcas --selftest ทดสอบ parser ด้วยข้อมูลจำลอง (TCAS ปีใหม่, รับร่วมกัน, รูปแบบเปลี่ยน)
"""
from __future__ import annotations

import gzip
import json
import os
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = os.getenv("MYTCAS_BASE", "https://my-tcas.s3.ap-southeast-1.amazonaws.com/mytcas")
CACHE = Path(os.getenv("MYTCAS_CACHE", str(ROOT / "store" / "mytcas_cache.json")))
TTL = int(os.getenv("MYTCAS_TTL_MINUTES", "60")) * 60
TIMEOUT = 8
TH = timezone(timedelta(hours=7))

# ตระกูลหลักสูตรในระบบเรา → รหัสหลักสูตรใน mytcas
# (หลักสูตรต่อเนื่องรับตรงจาก ปวส. และ ป.โท/เอก ไม่ได้รับผ่าน TCAS จึงไม่มีใน mytcas)
PROGRAMS = {
    "iot_bachelor": "10160101302601A",
    "dual_degree": "10160105212701F",
}
ROUND_NAMES = {"1": "Portfolio", "2": "Quota", "3": "Admission", "4": "Direct Admission"}
SCORE_NAMES = {
    "gpax": "GPAX", "tgat": "TGAT", "tgat1": "TGAT1 ภาษาอังกฤษ", "tgat2": "TGAT2 การคิดอย่างมีเหตุผล",
    "tgat3": "TGAT3 สมรรถนะการทำงาน", "tpat1": "TPAT1 กสพท", "tpat2": "TPAT2 ศิลปกรรม",
    "tpat3": "TPAT3 วิทยาศาสตร์ เทคโนโลยี วิศวกรรมศาสตร์", "tpat4": "TPAT4 สถาปัตยกรรม",
    "tpat5": "TPAT5 ครุศาสตร์", "a_lv_61": "A-Level คณิตศาสตร์ประยุกต์ 1",
    "a_lv_62": "A-Level คณิตศาสตร์ประยุกต์ 2", "a_lv_63": "A-Level วิทยาศาสตร์ประยุกต์",
    "a_lv_64": "A-Level ฟิสิกส์", "a_lv_65": "A-Level เคมี", "a_lv_66": "A-Level ชีววิทยา",
    "a_lv_70": "A-Level สังคมศึกษา", "a_lv_81": "A-Level ภาษาไทย", "a_lv_82": "A-Level ภาษาอังกฤษ",
}
THAI_MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]

_lock = threading.Lock()
_refreshing = threading.Event()
_mem: dict | None = None


# ── วันที่แบบไทย ──────────────────────────────────────────────────────
def thai_date(iso: str | None, with_time: bool = False) -> str:
    """'2026-11-06T08:00:47Z' → '6 พ.ย. 2569' (เวลาไทย)"""
    if not iso:
        return "ไม่ระบุ"
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(TH)
    s = f"{dt.day} {THAI_MONTHS[dt.month - 1]} {dt.year + 543}"
    return s + (f" เวลา {dt:%H:%M} น." if with_time else "")


# ── ดึงข้อมูล ──────────────────────────────────────────────────────────
def _get_json(url: str):
    req = urllib.request.Request(f"{url}?ts={int(time.time() * 1000):x}",
                                 headers={"User-Agent": "Mozilla/5.0 (IoTE chatbot)",
                                          "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        raw = r.read()
    if raw[:2] == b"\x1f\x8b":            # S3 เก็บบางไฟล์แบบ gzip
        raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8"))


def _round_total(entries: list[dict]) -> int:
    """โครงการที่ "รับร่วมกัน" (join_id เดียวกัน) ใช้ที่นั่งชุดเดียว นับครั้งเดียว — ตรงกับยอดบนหน้า mytcas"""
    groups: dict[str, int] = {}
    total = 0
    for e in entries:
        n = int(e.get("receive_student_number") or 0)
        if e.get("join_id"):
            groups[e["join_id"]] = max(groups.get(e["join_id"], 0), n)
        else:
            total += n
    return total + sum(groups.values())


class FormatChanged(RuntimeError):
    """JSON ของ mytcas ไม่ใช่รูปแบบที่โค้ดนี้รู้จัก — ไม่ใช่ API ทางการ เปลี่ยนเมื่อไหร่ก็ได้"""


def _parse_program(meta: dict, rounds: list[dict]) -> dict:
    # ปี TCAS ล่าสุดเลือกเองจาก type "<รอบ>_<ปีการศึกษา>" — TCAS71 ขึ้นเมื่อไหร่ระบบใช้ปีใหม่ทันที ไม่ต้องแก้โค้ด
    # (ทดสอบด้วยข้อมูลจำลอง: python -m app.retrieve.mytcas --selftest)
    if not isinstance(rounds, list):
        raise FormatChanged(f"rounds/{meta.get('program_id')}.json ไม่ใช่ list (ได้ {type(rounds).__name__})")
    years = []
    for r in rounds:
        t = str(r.get("type") or "")
        if "_" in t and t.split("_")[1].isdigit():
            years.append(int(t.split("_")[1]))
    if rounds and not years:
        raise FormatChanged(f"ไม่พบปี TCAS ในช่อง type ของ rounds/{meta.get('program_id')}.json "
                            f"(ตัวอย่าง type={rounds[0].get('type')!r}, keys={sorted(rounds[0])[:8]})")
    missing = [k for k in ("receive_student_number",) if rounds and k not in rounds[0]]
    if missing:
        raise FormatChanged(f"ไม่มีช่อง {missing} ใน rounds/{meta.get('program_id')}.json")
    if not meta.get("cost"):
        print(f"[mytcas] คำเตือน: หลักสูตร {meta.get('program_id')} ไม่มีช่อง cost (ค่าเทอม)", file=sys.stderr)
    year = max(years) if years else None
    out_rounds = []
    for rid, rname in ROUND_NAMES.items():
        entries = [r for r in rounds if r.get("type") == f"{rid}_{year}"]
        if not entries:
            out_rounds.append({"round": int(rid), "name": rname, "total": None, "projects": []})
            continue
        joined = {e["join_id"] for e in entries if e.get("join_id")
                  and sum(1 for x in entries if x.get("join_id") == e["join_id"]) > 1}
        out_rounds.append({
            "round": int(rid), "name": rname, "total": _round_total(entries),
            "updated_at": max((e.get("updated_at") or "") for e in entries) or None,
            "projects": [{
                "name": (e.get("project_name_th") or rname).strip(),
                "seats": e.get("receive_student_number"),
                "shared": e.get("join_id") in joined,
                "scores": {SCORE_NAMES.get(k, k): v for k, v in (e.get("scores") or {}).items()},
                "condition": (e.get("condition") or "").strip(),
                "interview": e.get("interview_date"),
            } for e in entries],
        })
    return {
        "mytcas_id": meta["program_id"],
        "name": f"{meta.get('program_name_th')} ({meta.get('program_type_name_th')})",
        "cost": meta.get("cost"),
        "academic_year": year,
        "tcas": (year - 2500) if year else None,
        "url": f"https://course.mytcas.com/programs/{meta['program_id']}",
        "rounds": out_rounds,
    }


def fetch() -> dict:
    """ดึงใหม่จาก mytcas ทั้งหมด (ล้มที่หลักสูตรไหนก็ล้มทั้งชุด — กันข้อมูลครึ่ง ๆ กลาง ๆ)"""
    courses = _get_json(f"{BASE}/courses.json")
    by_id = {c.get("program_id"): c for c in courses}
    progs = {}
    for fam, pid in PROGRAMS.items():
        if pid not in by_id:
            raise RuntimeError(f"ไม่พบหลักสูตร {pid} ใน mytcas (รหัสเปลี่ยน?)")
        progs[fam] = _parse_program(by_id[pid], _get_json(f"{BASE}/rounds/{pid}.json"))
    return {"fetched_at": datetime.now(TH).isoformat(timespec="seconds"),
            "source": "mytcas.com (ทปอ.)", "programs": progs}


def refresh() -> dict | None:
    """ดึงใหม่แล้วเก็บลงแคช คืนข้อมูลใหม่ หรือ None ถ้าดึงไม่สำเร็จ"""
    global _mem
    try:
        data = fetch()
    except Exception as e:                        # noqa: BLE001 — เน็ตล่ม/รูปแบบเปลี่ยน ใช้ของเดิม
        kind = "รูปแบบข้อมูล mytcas เปลี่ยน — ต้องแก้ app/retrieve/mytcas.py" if isinstance(e, FormatChanged) \
            else "ดึงไม่สำเร็จ (เน็ต/เซิร์ฟเวอร์)"
        print(f"[mytcas] {kind}: {e}", file=sys.stderr, flush=True)
        with _lock:
            if _mem is not None:
                _mem["last_error"] = {"at": datetime.now(TH).isoformat(timespec="seconds"),
                                      "kind": "format_changed" if isinstance(e, FormatChanged) else "fetch_failed",
                                      "error": str(e)[:200]}
        return None
    summary = " · ".join(f"{f} TCAS{p['tcas']} ค่าเทอม {p['cost']} รอบ1-4 "
                         + "/".join(str(r["total"]) if r["total"] is not None else "-" for r in p["rounds"])
                         for f, p in data["programs"].items())
    print(f"[mytcas] ดึงสำเร็จ {data['fetched_at']} · {summary}", file=sys.stderr, flush=True)
    with _lock:
        _mem = data
        try:
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(CACHE)
        except OSError as e:                      # ดิสก์อ่านอย่างเดียว ก็ยังใช้ในหน่วยความจำได้
            print(f"[mytcas] เขียนแคชไม่ได้: {e}", file=sys.stderr)
    return data


def _age(data: dict) -> float:
    return time.time() - datetime.fromisoformat(data["fetched_at"]).timestamp()


def _refresh_bg() -> None:
    if _refreshing.is_set():
        return
    _refreshing.set()

    def run():
        try:
            refresh()
        finally:
            _refreshing.clear()
    threading.Thread(target=run, daemon=True, name="mytcas-refresh").start()


def get() -> dict | None:
    """ข้อมูลล่าสุด — เก่าเกิน TTL จะสั่งดึงใหม่เบื้องหลังแล้วคืนของเดิมไปก่อน"""
    global _mem
    with _lock:
        if _mem is None and CACHE.exists():
            try:
                _mem = json.loads(CACHE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _mem = None
        data = _mem
    if data is None:
        return refresh()                          # ยังไม่เคยมีเลย ต้องรอดึงครั้งแรก
    if _age(data) > TTL * 3 and not _failed_recently(data) and not _refreshing.is_set():
        # ไม่มีคนถามนาน (เช่น ข้ามคืน) — รอดึงใหม่ 1-3 วิ ดีกว่าตอบข้อมูลเก่าแล้วเตือนว่า "ดึงไม่สำเร็จ" ทั้งที่ยังไม่ได้ลอง
        # เพิ่งดึงพลาดไป → ไม่ต้องให้ผู้ใช้รอ timeout ซ้ำทุกคำถาม
        return refresh() or data
    if _age(data) > TTL:
        _refresh_bg()
    return data


def _failed_recently(data: dict) -> bool:
    at = (data.get("last_error") or {}).get("at")
    return bool(at) and time.time() - datetime.fromisoformat(at).timestamp() < TTL


def status() -> dict:
    """สถานะสำหรับ /api/health — ใช้เฝ้าดูว่า mytcas ยังดึงได้ไหม (JSON ที่ใช้ไม่ใช่ API ทางการ)"""
    with _lock:
        data = _mem
    if data is None:
        return {"ok": False, "fetched_at": None, "note": "ยังไม่มีข้อมูล"}
    out = {"ok": _age(data) <= TTL * 3, "fetched_at": data.get("fetched_at"),
           "age_minutes": round(_age(data) / 60, 1),
           "tcas": sorted({p.get("tcas") for p in data["programs"].values()})}
    if data.get("last_error"):
        out["last_error"] = data["last_error"]
    return out


# ── บล็อกบริบทให้ LLM ──────────────────────────────────────────────────
def live_context(families: list[str] | None = None) -> tuple[str, list[dict]]:
    """
    families: ตระกูลหลักสูตร (iot_bachelor, dual_degree) ว่าง = ทุกหลักสูตรที่มีใน mytcas
    คืน ("", []) ถ้าไม่มีข้อมูลเลย หรือถามแต่หลักสูตรที่ไม่ได้รับผ่าน TCAS
    """
    data = get()
    if not data:
        return "", []
    fams = [f for f in (families or PROGRAMS) if f in data["programs"]]
    if not fams:
        return "", []
    stale = _age(data) > TTL * 3
    first = data["programs"][fams[0]]
    updated = max((r.get("updated_at") or "" for f in fams for r in data["programs"][f]["rounds"]), default="")
    head = [
        "### ข้อมูลรับสมัครสดจาก mytcas (ระบบกลางของ ทปอ.)",
        f"ปีรับสมัคร: TCAS{first['tcas']} = เข้าเรียนปีการศึกษา {first['academic_year']}",
        f"ดึงข้อมูลเมื่อ: {thai_date(data['fetched_at'], with_time=True)}"
        + (f" · มหาวิทยาลัยแก้ข้อมูลใน mytcas ล่าสุด: {thai_date(updated)}" if updated else ""),
        f"กฎการตอบ: ประโยคแรกต้องบอกว่าเป็นข้อมูล TCAS{first['tcas']} (ปีการศึกษา {first['academic_year']}) "
        f"จาก mytcas ดึงเมื่อ {thai_date(data['fetched_at'])} และปิดท้ายด้วยลิงก์หลักสูตรใน mytcas "
        "ให้ผู้ถามเช็กล่าสุดเอง · ข้อมูลนี้ใหม่กว่าเอกสาร/เว็บภาควิชา ถ้าตัวเลขขัดกันให้ใช้ชุดนี้ "
        "· โครงการที่ 'รับร่วมกัน' แชร์ที่นั่งชุดเดียว ยอดรวมของรอบจึงน้อยกว่าผลบวกรายโครงการ",
    ]
    if stale:
        # เขียนเป็นประโยคที่ผู้ใช้อ่านได้ — LLM (โดยเฉพาะตัวสำรอง) คัดลอกบรรทัดนี้ไปทั้งประโยค
        head.append(f"หมายเหตุที่ต้องบอกผู้ถาม: ตอนนี้เชื่อมต่อ mytcas ไม่ได้ ข้อมูลนี้ดึงไว้เมื่อ "
                    f"{thai_date(data['fetched_at'])} อาจไม่ใช่ล่าสุด")
    parts = ["\n".join(head)]
    for f in fams:
        p = data["programs"][f]
        lines = [f"{p['name']} · ค่าเทอม {p['cost'] or 'ไม่ระบุ'} · {p['url']}"]
        for r in p["rounds"]:
            if r["total"] is None:
                lines.append(f"  รอบ {r['round']} {r['name']}: ยังไม่มีข้อมูลการรับสมัครใน mytcas")
                continue
            lines.append(f"  รอบ {r['round']} {r['name']}: รับรวม {r['total']} คน")
            for pj in r["projects"]:
                line = f"    - {pj['name']}: {pj['seats']} คน" + (" (รับร่วมกัน)" if pj["shared"] else "")
                if pj["scores"]:
                    line += " · สัดส่วนคะแนน " + " · ".join(f"{k} {v}%" for k, v in pj["scores"].items())
                if r["round"] >= 3 and pj["condition"]:
                    # เดิมตัด 220 ตัวอักษร — คุณสมบัติรอบ 3 ของ 2 ปริญญายาว 237 ถูกตัดกลางคำ "A-Level Ma"
                    # (ชื่อวิชา A-Level ที่ต้องใช้หายไป) · เพดาน 800 กันแค่ข้อความผิดปกติยาวมาก
                    line += f" · คุณสมบัติ: {pj['condition'][:800]}"
                lines.append(line)
        parts.append("\n".join(lines))
    srcs = [{"where": f"mytcas TCAS{data['programs'][f]['tcas']} · {data['programs'][f]['name']}",
             "detail": f"{data['programs'][f]['url']} (ดึงเมื่อ {thai_date(data['fetched_at'], True)})",
             "url": data["programs"][f]["url"], "verified": True} for f in fams]
    return "\n\n".join(parts), srcs


def start_background_refresh() -> None:
    """เรียกตอนเซิร์ฟเวอร์สตาร์ท: โหลดแคช และดึงใหม่เบื้องหลังถ้าเก่า"""
    try:
        if get() is None:
            print("[mytcas] ยังไม่มีข้อมูล (ดึงไม่สำเร็จ) — จะลองใหม่เมื่อมีคนถาม", file=sys.stderr)
    except Exception as e:                        # noqa: BLE001 — สตาร์ทเซิร์ฟเวอร์ต่อได้แม้ mytcas ล่ม
        print(f"[mytcas] {e}", file=sys.stderr)


def _selftest() -> None:
    """
    ทดสอบด้วยข้อมูลจำลอง ไม่ต่อเน็ต — ใช้เช็กก่อน/หลัง TCAS ปีใหม่ขึ้น หรือหลังแก้ parser
      1. มีทั้ง TCAS70 และ TCAS71 → ต้องเลือก 71 เอง
      2. รอบที่ยังไม่ประกาศ → total None
      3. "รับร่วมกัน" (join_id เดียวกัน) นับครั้งเดียว
      4. รูปแบบเปลี่ยน (ไม่มีปีใน type) → FormatChanged
    """
    meta = {"program_id": "X", "program_name_th": "ทดสอบ", "program_type_name_th": "ปกติ", "cost": "25,000"}
    rounds = [
        {"type": "1_2570", "receive_student_number": 80, "project_name_th": "เก่า"},
        {"type": "1_2571", "receive_student_number": 30, "join_id": "j1", "project_name_th": "A"},
        {"type": "1_2571", "receive_student_number": 30, "join_id": "j1", "project_name_th": "B"},
        {"type": "1_2571", "receive_student_number": 10, "project_name_th": "C"},
        {"type": "2_2571", "receive_student_number": 15, "project_name_th": "โควตา"},
    ]
    p = _parse_program(meta, rounds)
    assert p["academic_year"] == 2571 and p["tcas"] == 71, p["tcas"]
    r1, r2, r3 = p["rounds"][0], p["rounds"][1], p["rounds"][2]
    assert r1["total"] == 40, r1["total"]            # 30 (รับร่วมกัน A/B) + 10
    assert r2["total"] == 15 and r3["total"] is None
    try:
        _parse_program(meta, [{"round": 1, "seats": 5}])
        raise AssertionError("ควร raise FormatChanged")
    except FormatChanged:
        pass
    # 5. แคชเก่า: ต่อเน็ตได้ → ดึงใหม่ ไม่เตือน · ต่อไม่ได้ → ใช้ของเดิม + เตือน และไม่ลองซ้ำทุกคำถาม
    global _mem, refresh
    real_refresh, old_at = refresh, (datetime.now(TH) - timedelta(seconds=TTL * 4)).isoformat(timespec="seconds")
    calls = []

    def fake(ok: bool):
        def run():
            global _mem
            calls.append(ok)
            if ok:
                _mem = {"fetched_at": datetime.now(TH).isoformat(timespec="seconds"), "programs": {"iot_bachelor": p}}
                return _mem
            _mem["last_error"] = {"at": datetime.now(TH).isoformat(timespec="seconds")}
            return None
        return run
    try:
        for ok in (True, False):
            _mem, refresh = {"fetched_at": old_at, "programs": {"iot_bachelor": p}}, fake(ok)
            text = live_context()[0]
            assert ("เชื่อมต่อ mytcas ไม่ได้" in text) is (not ok), ok
            if not ok:
                n = len(calls)
                assert _failed_recently(_mem)
                _refreshing.set()                 # กันเธรดเบื้องหลังระหว่างทดสอบ
                live_context()
                assert len(calls) == n, "ต่อไม่ได้แล้วไม่ควรให้ผู้ใช้รอดึงซ้ำ"
    finally:
        _refreshing.clear()
        refresh, _mem = real_refresh, None
    print("selftest ผ่าน: เลือก TCAS71 เอง · รอบที่ยังไม่ประกาศ = None · รับร่วมกันนับครั้งเดียว · จับรูปแบบเปลี่ยนได้ · แคชเก่าดึงใหม่ก่อนตอบ")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if "--selftest" in sys.argv:
        _selftest()
        sys.exit(0)
    if "--context" in sys.argv:
        print(live_context()[0])
    else:
        d = refresh()
        if not d:
            sys.exit(1)
        for fam, p in d["programs"].items():
            print(f"{fam}: TCAS{p['tcas']} · {p['name']} · {p['cost']}")
            for r in p["rounds"]:
                print(f"   รอบ {r['round']} {r['name']}: {r['total']}")
        print(f"บันทึกที่ {CACHE}")

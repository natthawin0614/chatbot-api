"""
ทดสอบแชตบอตผ่าน API จริง ด้วยชุดคำถามจากมุมนักเรียนที่กำลังเลือกเข้าภาค (eval/prospective_set.json)

ต่างจาก eval.run_eval ตรงที่ยิงเข้าเซิร์ฟเวอร์ที่รันอยู่ (เช่น container ใน Docker)
จึงวัดของตัวเดียวกับที่ผู้ใช้เจอจริง ไม่ต้องโหลดโมเดลซ้ำในเครื่อง

ใช้:
    python -m eval.run_prospective                       ยิงที่ http://localhost:8000
    python -m eval.run_prospective --url http://host:8000
    python -m eval.run_prospective --only H01,T05        เฉพาะบางข้อ
ผล : reports/prospective_<วันเวลา>.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
SET = ROOT / "eval" / "prospective_set.json"
REPORTS = ROOT / "reports"
LEVELS = ["ง่าย", "กลาง", "ยาก", "กับดัก"]


def ask(url: str, message: str, session_id: str | None, retries: int = 2) -> dict:
    body = json.dumps({"message": message, "session_id": session_id}).encode("utf-8")
    last = ""
    for attempt in range(retries + 1):
        req = urllib.request.Request(f"{url}/api/ask", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.load(r)
        except (urllib.error.URLError, TimeoutError) as exc:
            last = str(exc)
            time.sleep(3 * (attempt + 1))
    return {"text": "", "error": last}


def normalize(text: str) -> str:
    # ตัด markdown ที่มักแทรกกลางตัวเลข เช่น **138** หรือ `01236621`
    return re.sub(r"[*`_]", "", text or "")


def score(case: dict, text: str) -> dict:
    t = normalize(text)
    hits, missing = [], []
    for alts in case.get("must", []):
        if any(re.search(p, t, re.IGNORECASE | re.MULTILINE) for p in alts):
            hits.append(alts[0])
        else:
            missing.append(alts[0])
    bad = [p for p in case.get("must_not", []) if re.search(p, t, re.IGNORECASE | re.MULTILINE)]
    n = len(case.get("must", [])) or 1
    s = 0.0 if bad else len(hits) / n
    return {"score": round(s, 2), "missing": missing, "forbidden_found": bad}


def run_case(url: str, case: dict) -> dict:
    turns = case.get("turns") or [case["q"]]
    sid, r, t0 = None, {}, time.time()
    for q in turns:
        r = ask(url, q, sid)
        sid = r.get("session_id") or sid
    took = time.time() - t0
    text = r.get("text", "")
    out = {"id": case["id"], "level": case["level"], "kind": case["kind"],
           "q": " → ".join(turns), "seconds": round(took, 1),
           "route": r.get("route"), "clarify": bool(r.get("clarify")),
           "notes": r.get("notes"), "error": r.get("error"),
           "answer": text, "source": case.get("source")}
    out.update(score(case, text))
    return out


def summarize(results: list[dict]) -> dict:
    by = defaultdict(list)
    for r in results:
        by[("level", r["level"])].append(r["score"])
        by[("kind", r["kind"])].append(r["score"])
    avg = lambda xs: round(sum(xs) / len(xs) * 100, 1) if xs else 0.0
    return {
        "overall": avg([r["score"] for r in results]),
        "full_pass": sum(1 for r in results if r["score"] == 1.0),
        "n": len(results),
        "by_level": {lv: avg(by[("level", lv)]) for lv in LEVELS if by[("level", lv)]},
        "by_kind": {k: avg(v) for (g, k), v in by.items() if g == "kind"},
        "hallucination_flags": [r["id"] for r in results if r["forbidden_found"]],
        "errors": [r["id"] for r in results if r["error"] or not r["answer"]],
        # ข้อที่ Gemini ติดโควตา (429) ระหว่างตอบ — คะแนนข้อพวกนี้อาจต่ำเพราะโควตา ไม่ใช่เพราะบอต
        "quota_hit": [r["id"] for r in results if "429" in json.dumps(r.get("notes") or "")],
        "avg_seconds": round(sum(r["seconds"] for r in results) / max(len(results), 1), 1),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--only", help="รหัสข้อคั่นด้วยจุลภาค เช่น H01,T05")
    # free tier ของ flash-lite ได้ 15 ครั้ง/นาที และหนึ่งคำถามเรียก Gemini 2–3 ครั้ง
    # ยิงติดกันจะชน 429 แล้วคะแนนจะวัด 'โควตา' แทน 'ความสามารถของบอต'
    ap.add_argument("--delay", type=float, default=12.0, help="วินาทีที่พักระหว่างข้อ")
    args = ap.parse_args()

    cases = json.loads(SET.read_text(encoding="utf-8"))["cases"]
    if args.only:
        want = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in want]

    print(f"\nยิงที่ {args.url} · {len(cases)} ข้อ")
    print("═" * 78)
    results = []
    for i, c in enumerate(cases):
        if i:
            time.sleep(args.delay)
        r = run_case(args.url, c)
        results.append(r)
        mark = "✅" if r["score"] == 1.0 else ("🟡" if r["score"] > 0 else "❌")
        print(f"{mark} {r['id']} [{r['level']}] {r['q'][:44]:<46}{r['score']*100:>5.0f}%  {r['seconds']:>5.1f} วิ")
        if r["missing"]:
            print(f"     ขาด: {r['missing']}")
        if r["forbidden_found"]:
            print(f"     ⚠️  เจอสิ่งที่ห้ามมี: {r['forbidden_found']}")
        if r["error"]:
            print(f"     ⚠️  error: {r['error']}")

    s = summarize(results)
    print("\n" + "═" * 78)
    print(f"คะแนนรวม        {s['overall']}%   (ผ่านเต็มข้อ {s['full_pass']}/{s['n']})")
    for lv, v in s["by_level"].items():
        print(f"  ระดับ{lv:<8} {v}%")
    for k, v in s["by_kind"].items():
        print(f"  ชนิด {k:<9} {v}%")
    print(f"แต่งข้อมูล/หลุด  {s['hallucination_flags'] or '-'}")
    print(f"error/ไม่ตอบ    {s['errors'] or '-'}")
    print(f"ติดโควตา 429    {s['quota_hit'] or '-'}")
    print(f"เวลาเฉลี่ย       {s['avg_seconds']} วินาที/ข้อ")

    REPORTS.mkdir(exist_ok=True)
    out = REPORTS / f"prospective_{datetime.now():%Y-%m-%d_%H%M}.json"
    out.write_text(json.dumps({"url": args.url, "summary": s, "results": results},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"บันทึกที่ {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

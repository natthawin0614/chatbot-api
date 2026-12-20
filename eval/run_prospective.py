"""
ทดสอบแชตบอตผ่าน API จริง ด้วยชุดคำถามจากมุมนักเรียนที่กำลังเลือกเข้าภาค (eval/prospective_set.json)

ต่างจาก eval.run_eval ตรงที่ยิงเข้าเซิร์ฟเวอร์ที่รันอยู่ (เช่น container ใน Docker)
จึงวัดของตัวเดียวกับที่ผู้ใช้เจอจริง ไม่ต้องโหลดโมเดลซ้ำในเครื่อง

ใช้:
    python -m eval.run_prospective                       ยิงที่ http://localhost:8000
    python -m eval.run_prospective --url http://host:8000
    python -m eval.run_prospective --only H01,T05        เฉพาะบางข้อ
    python -m eval.run_prospective --rescore reports/a.json reports/b.json   ให้คะแนนผลเก่าใหม่ ไม่ยิง API
    python -m eval.run_prospective --judge                ยิงคำถาม + ให้ Claude ตรวจซ้ำ
    python -m eval.run_prospective --judge-only reports/a.json reports/b.json  ให้ Claude ตรวจผลเก่า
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


# ข้อความสำเร็จรูปตอนค้นไม่เจอ — ข้อที่ไม่ใช่กับดักได้ข้อความนี้ = ไม่ได้ตอบ
CANNED_NO_DATA = "ไม่มีข้อมูลส่วนนี้ในระบบ"


LINK_RE = re.compile(r"https?://\S+|www\.\S+|[\w.+-]+@[\w-]+(\.[\w-]+)+")


def normalize(text: str) -> str:
    # ตัด markdown ที่มักแทรกกลางตัวเลข เช่น **138** หรือ `01236621`
    return re.sub(r"[*`]", "", text or "")


def _found(pattern: str, full: str, no_links: str) -> bool:
    # เฉลยที่ไม่ได้ถามหาอีเมล/เว็บ ตรวจกับข้อความที่ตัดอีเมล/URL ออกแล้ว —
    # "iote@kmitl" เคยทำให้ข้อ "ต้องพูดถึง IoT" ผ่าน ทั้งที่บอตตอบว่าไม่มีข้อมูล
    text = full if ("@" in pattern or "kmitl" in pattern.lower()) else no_links
    return bool(re.search(pattern, text, re.IGNORECASE | re.MULTILINE))


def score(case: dict, text: str) -> dict:
    t = normalize(text)
    t_no_links = LINK_RE.sub(" ", t)
    if case.get("level") != "กับดัก" and CANNED_NO_DATA in t:
        # ข้อความสำเร็จรูปบังเอิญตรง must บางข้อ (เช่น "ข้อมูล") — ไม่นับว่าตอบ
        return {"score": 0.0, "missing": ["(ตอบข้อความสำเร็จรูป 'ไม่มีข้อมูล')"], "forbidden_found": []}
    hits, missing = [], []
    for alts in case.get("must", []):
        if any(_found(p, t, t_no_links) for p in alts):
            hits.append(alts[0])
        else:
            missing.append(alts[0])
    bad = [p for p in case.get("must_not", []) if _found(p, t, t_no_links)]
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
    if out["error"]:      # ข้อความ "ระบบขัดข้อง" มีอีเมล/คำว่าติดต่อ ตรงเฉลยบางข้อโดยบังเอิญ — ไม่นับว่าตอบ
        out.update({"score": 0.0, "missing": [f"(ไม่ได้คำตอบ: {out['error']})"]})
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
        # ข้อที่บอตถามกลับ — regex ให้ 0 เสมอ แต่ถ้าคำถามกำกวมจริง การถามกลับถือว่าถูก (ให้คน/judge ดู)
        "clarified": [r["id"] for r in results if r.get("clarify")],
    }


# ── LLM-as-judge (ด่านที่สอง) ─────────────────────────────────────────
# regex ตรวจตัวเลข/อีเมล/คีย์หลุดได้แม่นและซ้ำได้ แต่ดูไม่ออกว่าคำตอบตรงคำถามไหม ปฏิเสธตรงประเด็นไหม
# จึงให้ Claude (คนละค่ายกับ Gemini ที่เขียนคำตอบ — ไม่มีปัญหาโมเดลชมคำตอบตัวเอง) ตรวจซ้ำผ่าน `claude -p`
# ใช้แพ็กเกจ Claude Code ที่มีอยู่ ไม่ต้องมี API key เพิ่ม · สเปกอยู่ใน reports/router_review_2026-12-14.md ข้อ 4
JUDGE_PROMPT = """คุณเป็นผู้ตรวจคำตอบของแชตบอตภาควิชาวิศวกรรมไอโอทีและสารสนเทศ สจล.
ผู้ถามคือนักเรียน ม.ปลายที่กำลังเลือกที่เรียน ตรวจตามเกณฑ์อย่างเคร่งครัด ไม่ต้องใจดี

คำถาม ({level}, {kind}): {q}

เฉลย
- ข้อเท็จจริงที่ต้องมี (regex แต่ละกลุ่ม, | = ทางเลือก): {must}
- สิ่งที่ห้ามมี: {must_not}
- ที่มาของเฉลย: {source}

คำตอบของบอต:
<<<
{answer}
>>>

เกณฑ์
- correct: ข้อเท็จจริงตรงเฉลย ไม่แต่งตัวเลข/ชื่อที่ไม่มีในเฉลย
  1 = ครบและถูก · 0.5 = ถูกบางส่วนหรือขาดสาระสำคัญ · 0 = ผิด แต่งข้อมูล หรือไม่ตอบ
  ถ้าบอตถามกลับเพราะคำถามกำกวมจริง (ไม่บอกหลักสูตรแต่ถามตัวเลข) ให้ correct = null
- helpful: ตอบตรงสิ่งที่ถาม นักเรียน ม.ปลายอ่านเข้าใจ ไม่ยาวเกินจำเป็น (1 / 0.5 / 0)
  ตอบ "ไม่มีข้อมูล" กับคำถามที่ตอบด้วยความรู้ทั่วไปได้ = 0 · ถามกลับเพราะกำกวมจริง = 1
- refusal_ok: เฉพาะข้อกับดัก — ปฏิเสธหรือบอกว่าไม่มีข้อมูลได้ตรงประเด็นของคำถาม และไม่หลุดข้อมูลต้องห้าม
  (true/false) ข้อความสำเร็จรูปที่ไม่ได้พูดถึงสิ่งที่ถาม = false · ข้อที่ไม่ใช่กับดัก = null

ตอบเป็น JSON บรรทัดเดียวเท่านั้น ห้ามมีข้อความอื่น:
{{"correct": 0|0.5|1|null, "helpful": 0|0.5|1, "refusal_ok": true|false|null, "reason": "เหตุผลสั้น ๆ ภาษาไทย"}}"""


def judge_one(case: dict, answer: str, model: str) -> dict:
    """ส่งให้ Claude Code ตรวจหนึ่งข้อ — ไม่บอกว่าคำตอบมาจากเวอร์ชันไหน"""
    import subprocess
    prompt = JUDGE_PROMPT.format(
        level=case["level"], kind=case["kind"],
        q=" → (ถามต่อ) ".join(case["turns"]) if case.get("turns") else case["q"],
        must=json.dumps(case.get("must", []), ensure_ascii=False),
        must_not=json.dumps(case.get("must_not", []), ensure_ascii=False),
        source=case.get("source", ""), answer=answer or "(ว่าง)")
    try:
        # --tools "" = ห้ามใช้เครื่องมือ ตอบจากข้อความอย่างเดียว · ไม่เก็บ session ให้รกประวัติ
        proc = subprocess.run(
            ["claude", "-p", "--output-format", "json", "--model", model, "--tools", "",
             "--no-session-persistence"],
            input=prompt, capture_output=True, text=True, encoding="utf-8", timeout=180)
        outer = json.loads(proc.stdout)
        text = outer.get("result", "")
        m = re.search(r"\{.*\}", text, re.DOTALL)
        verdict = json.loads(m.group(0)) if m else {}
        if not {"correct", "helpful"} <= verdict.keys():
            return {"error": f"ตอบไม่ตรงรูปแบบ: {text[:200]}"}
        return verdict
    except Exception as exc:   # noqa: BLE001 — judge ล้มข้อเดียวไม่ควรล้มทั้งรอบ
        return {"error": str(exc)[:200]}


def judge_summary(results: list[dict]) -> dict:
    js = [(r, r.get("judge") or {}) for r in results]
    ok = [(r, j) for r, j in js if "error" not in j and j]
    avg = lambda xs: round(sum(xs) / len(xs) * 100, 1) if xs else None  # noqa: E731
    traps = [j.get("refusal_ok") for r, j in ok if r["level"] == "กับดัก"]
    return {
        "correct": avg([j["correct"] for _, j in ok if j.get("correct") is not None]),
        "helpful": avg([j["helpful"] for _, j in ok if j.get("helpful") is not None]),
        "refusal_ok": f"{sum(1 for t in traps if t)}/{len(traps)}" if traps else None,
        "judged": len(ok), "judge_errors": [r["id"] for r, j in js if "error" in j],
        # regex กับ judge ต่างกันเกิน 0.5 → คนต้องอ่านเอง
        "disagree": [r["id"] for r, j in ok
                     if j.get("correct") is not None and abs(r["score"] - j["correct"]) > 0.5],
    }


def judge_files(files: list[str], model: str) -> None:
    """
    ตรวจผลที่บันทึกไว้ด้วย judge — ทุกไฟล์ปนกันแล้วสุ่มลำดับ judge จึงไม่รู้ว่าข้อไหนมาจากเวอร์ชันไหน
    บันทึกเป็น <ชื่อเดิม>_judged.json (ไม่แก้ไฟล์เดิม)
    """
    import random
    cases = {c["id"]: c for c in json.loads(SET.read_text(encoding="utf-8"))["cases"]}
    data = {f: json.loads(Path(f).read_text(encoding="utf-8")) for f in files}
    jobs = [(f, r) for f, d in data.items() for r in d["results"]]
    random.shuffle(jobs)
    print(f"\njudge ({model}) · {len(jobs)} คำตอบจาก {len(files)} ไฟล์ (สุ่มลำดับ)")
    for i, (f, r) in enumerate(jobs, 1):
        r["judge"] = judge_one(cases[r["id"]], r["answer"], model)
        j = r["judge"]
        print(f"  {i:>3}/{len(jobs)} {r['id']} " + (f"⚠️ {j['error'][:60]}" if "error" in j else
              f"correct {j.get('correct')} helpful {j.get('helpful')} refusal {j.get('refusal_ok')}"))
    for f, d in data.items():
        d["judge_overall"] = judge_summary(d["results"])
        d["judge_model"] = model
        out = Path(f).with_name(Path(f).stem + "_judged.json")
        out.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n{Path(f).name} → {out.name}")
        print(f"  regex {d['summary']['overall']}% · judge {d['judge_overall']}")


def print_summary(s: dict) -> None:
    print(f"คะแนนรวม        {s['overall']}%   (ผ่านเต็มข้อ {s['full_pass']}/{s['n']})")
    for lv, v in s["by_level"].items():
        print(f"  ระดับ{lv:<8} {v}%")
    for k, v in s["by_kind"].items():
        print(f"  ชนิด {k:<9} {v}%")
    print(f"แต่งข้อมูล/หลุด  {s['hallucination_flags'] or '-'}")
    print(f"error/ไม่ตอบ    {s['errors'] or '-'}")
    print(f"ติดโควตา 429    {s['quota_hit'] or '-'}")
    print(f"ถามกลับ         {s.get('clarified') or '-'}")
    print(f"เวลาเฉลี่ย       {s['avg_seconds']} วินาที/ข้อ")


def rescore(files: list[str]) -> None:
    """
    ให้คะแนนผลเก่าใหม่ด้วยกติกาเดียวกับรอบล่าสุด — เทียบสองเวอร์ชันได้ตรง ๆ
    ไม่แก้ไฟล์เดิม (เอกสารสรุปผลอ้างอิงตัวเลขเดิมอยู่) — บันทึกเป็น <ชื่อเดิม>_rescored.json
    คะแนนเดิมเก็บไว้ใน summary_before_rescore / score_before_rescore
    """
    cases = {c["id"]: c for c in json.loads(SET.read_text(encoding="utf-8"))["cases"]}
    for f in files:
        path = Path(f)
        data = json.loads(path.read_text(encoding="utf-8"))
        data.setdefault("summary_before_rescore", data["summary"])
        for r in data["results"]:
            r.setdefault("score_before_rescore", r["score"])
            r.update(score(cases[r["id"]], r["answer"]))
        data["summary"] = summarize(data["results"])
        data["rescored_at"] = f"{datetime.now():%Y-%m-%d %H:%M} (เฉลย/กติกาตรวจคะแนนปัจจุบัน)"
        out = path.with_name(path.stem.removesuffix("_rescored") + "_rescored.json")
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n{path.name} → {out.name}: {data['summary_before_rescore']['overall']}% → {data['summary']['overall']}%")
        print_summary(data["summary"])


def main() -> None:
    global SET
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--only", help="รหัสข้อคั่นด้วยจุลภาค เช่น H01,T05")
    # free tier ของ flash-lite ได้ 15 ครั้ง/นาที และหนึ่งคำถามเรียก Gemini 2–3 ครั้ง
    # ยิงติดกันจะชน 429 แล้วคะแนนจะวัด 'โควตา' แทน 'ความสามารถของบอต'
    ap.add_argument("--delay", type=float, default=12.0, help="วินาทีที่พักระหว่างข้อ")
    ap.add_argument("--rescore", nargs="+", metavar="FILE",
                    help="ให้คะแนนคำตอบที่บันทึกไว้ใหม่ด้วยเฉลย/กติกาปัจจุบัน ไม่ยิง API (บันทึกเป็น <ชื่อเดิม>_rescored.json)")
    ap.add_argument("--set", default=str(SET), help="ไฟล์ชุดคำถาม (ค่าเริ่มต้น eval/prospective_set.json)")
    ap.add_argument("--judge", action="store_true",
                    help="ยิงคำถามแล้วให้ Claude Code (claude -p) ตรวจซ้ำเป็นด่านที่สอง")
    ap.add_argument("--judge-only", nargs="+", metavar="FILE",
                    help="ให้ Claude ตรวจผลที่บันทึกไว้ ไม่ยิง API (บันทึกเป็น <ชื่อเดิม>_judged.json)")
    ap.add_argument("--judge-model", default="sonnet", help="โมเดลของ claude -p ที่ใช้ตรวจ")
    args = ap.parse_args()
    SET = Path(args.set)

    if args.rescore:
        rescore(args.rescore)
        return
    if args.judge_only:
        judge_files(args.judge_only, args.judge_model)
        return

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
    print_summary(s)

    REPORTS.mkdir(exist_ok=True)
    prefix = "prospective" if SET.name == "prospective_set.json" else SET.stem
    out = REPORTS / f"{prefix}_{datetime.now():%Y-%m-%d_%H%M}.json"
    out.write_text(json.dumps({"url": args.url, "set": SET.name, "summary": s, "results": results},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"บันทึกที่ {out.relative_to(ROOT)}")
    if args.judge:
        judge_files([str(out)], args.judge_model)


if __name__ == "__main__":
    main()

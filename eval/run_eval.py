"""
วัดผลระบบ — เทียบ router กับ baseline และวัดว่าแต่ละชิ้นช่วยจริงแค่ไหน

วัด 4 อย่าง:
  1. router เลือกเส้นทางถูกไหม (เทียบกับที่คนกำกับไว้)
  2. คำตอบมีข้อความที่ต้องมีครบไหม และไม่มีข้อความที่ห้ามมี
  3. เวลาและ token ที่ใช้
  4. คำถามต่อเนื่อง — วัดแยกเทิร์นแรกกับเทิร์นหลัง ตามข้อสรุปของเปเปอร์ MTRAG
     ที่ชี้ว่าคะแนนรวมจะกลบปัญหาของเทิร์นหลัง ๆ ไว้

ใช้:
    python -m eval.run_eval                  วัดระบบเต็ม (มี router)
    python -m eval.run_eval --baseline       วัด baseline เฟส 2 (ไม่มี router)
    python -m eval.run_eval --no-rerank      ปิด reranker เพื่อดูว่ามันช่วยแค่ไหน
ผล : reports/eval_<ชื่อ>.json
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "eval" / "golden_set.json"
REPORTS = ROOT / "reports"


def contains_all(text: str, needles: list[str]) -> tuple[bool, list[str]]:
    low = (text or "").lower()
    missing = [n for n in needles if n.lower() not in low]
    return not missing, missing


def run_single(case: dict, mode: str, use_rerank: bool) -> dict:
    t0 = time.time()
    if mode == "baseline":
        from app.gen.answer import answer
        r = answer(case["q"], use_rerank=use_rerank)
        route = "VECTOR(บังคับ)"
        images = []
    else:
        from app.agent.pipeline import ask
        r = ask(case["q"], use_rerank=use_rerank)
        route = r["route"]
        images = r.get("images", [])
    took = time.time() - t0

    text = r.get("text", "")
    ok_contains, missing = contains_all(text, case.get("expect_contains", []))
    avoided = [a for a in case.get("avoid", []) if a.lower() in text.lower()]
    route_ok = (route == case.get("expect_route")) if mode != "baseline" else None
    image_ok = (bool(images) == case["expect_image"]) if "expect_image" in case else None

    passed = ok_contains and not avoided
    if route_ok is False:
        passed = False
    if image_ok is False:
        passed = False

    return {
        "id": case["id"], "q": case["q"], "route": route,
        "expect_route": case.get("expect_route"), "route_ok": route_ok,
        "passed": passed, "missing": missing, "wrongly_contains": avoided,
        "image_ok": image_ok, "seconds": round(took, 2),
        "text": text[:300],
    }


def run_multi_turn(block: dict, use_rerank: bool) -> list[dict]:
    from app.agent.pipeline import ask
    from app.agent.state import ConversationState

    st = ConversationState(session_id=f"eval-{block['id']}")
    out = []
    for i, turn in enumerate(block["turns"], 1):
        st.add("user", turn["q"])
        t0 = time.time()
        r = ask(turn["q"], use_rerank=use_rerank, state=st)
        st.add("assistant", r["text"])
        ok, missing = contains_all(r["text"], turn.get("expect_contains", []))
        out.append({
            "id": f"{block['id']}-t{i}", "turn": i, "q": turn["q"],
            "route": r["route"], "passed": ok, "missing": missing,
            "seconds": round(time.time() - t0, 2), "text": r["text"][:200],
        })
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", action="store_true", help="วัดระบบเฟส 2 ที่ไม่มี router")
    ap.add_argument("--no-rerank", action="store_true")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()

    mode = "baseline" if args.baseline else "router"
    use_rerank = not args.no_rerank
    tag = f"{mode}{'_norerank' if not use_rerank else ''}"

    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    cases = data["cases"][: args.limit] if args.limit else data["cases"]

    print(f"\nโหมด: {mode} · reranker: {'เปิด' if use_rerank else 'ปิด'} · {len(cases)} คำถาม")
    print("═" * 78)

    results = []
    for c in cases:
        r = run_single(c, mode, use_rerank)
        results.append(r)
        mark = "✅" if r["passed"] else "❌"
        route_mark = ""
        if r["route_ok"] is False:
            route_mark = f" (เส้นทาง {r['route']} ควรเป็น {r['expect_route']})"
        print(f"{mark} {r['id']} {c['q'][:44]:<46}{r['seconds']:>6.1f} วิ{route_mark}")
        if r["missing"]:
            print(f"     ขาด: {r['missing']}")
        if r["wrongly_contains"]:
            print(f"     ⚠️  มีข้อความที่ห้ามมี: {r['wrongly_contains']}")

    mt_results = []
    if mode != "baseline":
        print("\nคำถามต่อเนื่อง:")
        for block in data.get("multi_turn", []):
            mt_results.extend(run_multi_turn(block, use_rerank))
        for r in mt_results:
            mark = "✅" if r["passed"] else "❌"
            print(f"{mark} {r['id']} (เทิร์น {r['turn']}) {r['q'][:38]:<40}{r['seconds']:>6.1f} วิ")
            if r["missing"]:
                print(f"     ขาด: {r['missing']}")

    n = len(results)
    passed = sum(1 for r in results if r["passed"])
    route_checked = [r for r in results if r["route_ok"] is not None]
    route_ok = sum(1 for r in route_checked if r["route_ok"])
    avg_s = sum(r["seconds"] for r in results) / max(n, 1)

    turn1 = [r for r in mt_results if r["turn"] == 1]
    turn2 = [r for r in mt_results if r["turn"] >= 2]

    print("\n" + "═" * 78)
    print(f"คำตอบถูก        {passed}/{n}  ({passed/max(n,1)*100:.0f}%)")
    if route_checked:
        print(f"เส้นทางถูก      {route_ok}/{len(route_checked)}  ({route_ok/len(route_checked)*100:.0f}%)")
    print(f"เวลาเฉลี่ย       {avg_s:.1f} วินาที/คำถาม")
    if mt_results:
        p1 = sum(1 for r in turn1 if r["passed"])
        p2 = sum(1 for r in turn2 if r["passed"])
        print(f"เทิร์นแรก        {p1}/{len(turn1)}")
        print(f"เทิร์นที่ 2 ขึ้นไป {p2}/{len(turn2)}   ← จุดที่เปเปอร์ MTRAG บอกว่ามักตก")
    print("═" * 78)

    REPORTS.mkdir(exist_ok=True)
    out = REPORTS / f"eval_{tag}.json"
    with io.open(out, "w", encoding="utf-8") as f:
        json.dump({"mode": mode, "rerank": use_rerank,
                   "summary": {"n": n, "passed": passed,
                               "route_ok": route_ok, "route_checked": len(route_checked),
                               "avg_seconds": round(avg_s, 2)},
                   "cases": results, "multi_turn": mt_results},
                  f, ensure_ascii=False, indent=2)
    print(f"บันทึกที่ {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

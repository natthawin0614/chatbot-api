"""
เทสว่าคีย์และ AI ของ Techsure (Qwen) ใช้งานได้ — ยิงตรง ไม่ผ่านตัวบอต

ใช้: ใส่คีย์ใน .env (หรือ .env.techsure) แล้วรัน  python -m eval.test_techsure
ส่งคำขอรวม 8 ครั้ง ใช้คำสั่ง (prompt) และ JSON schema ชุดเดียวกับบอตจริง
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".env.techsure"

CONTEXT = ("[ข้อมูลหลักสูตร] วศ.บ. วิศวกรรมระบบไอโอทีและสารสนเทศ (ฉบับปรับปรุง พ.ศ. 2569)\n"
           "- หน่วยกิตรวมตลอดหลักสูตร: 138\n- ค่าเทอม: 25,000 บาทต่อภาคการศึกษา\n- ระยะเวลาเรียน: 4 ปี (8 ภาคการศึกษา)")
ROUTER_CASES = [("หลักสูตรไอโอที 2569 เรียนกี่หน่วยกิต", {"SQL"}),
                ("เรียนจบไอโอทีไปเป็นอะไรได้บ้าง", {"VECTOR"}),
                ("สวัสดีครับ", {"NO_RETRIEVAL"})]


def read_env() -> dict:
    """อ่านจาก .env แล้วทับด้วย .env.techsure (ถ้ามี) — ลำดับเดียวกับ app/llm.py"""
    out = {"TECHSURE_BASE_URL": "https://ai.techsure.xyz/portal-api/api/v1/openai", "TECHSURE_MODEL": "qwen36-35b-a3b"}
    for f in (ROOT / ".env", ENV):
        if f.exists():
            for line in f.read_text(encoding="utf-8-sig").splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1)
                    if v.strip():
                        out[k.strip()] = v.strip().strip("\"'")
    return out


def call(cfg: dict, path: str, body: dict | None = None):
    # Cloudflare ของเขาบล็อก User-Agent ของไลบรารี Python จึงต้องตั้งเอง
    req = urllib.request.Request(
        cfg["TECHSURE_BASE_URL"].rstrip("/") + path,
        data=json.dumps(body, ensure_ascii=False).encode() if body else None,
        headers={"Authorization": f"Bearer {cfg['TECHSURE_API_KEY']}",
                 "Content-Type": "application/json", "User-Agent": "chatbot-test/1.0"})
    return urllib.request.urlopen(req, timeout=120)


def chat(cfg: dict, messages: list, **extra) -> str:
    # reasoning_effort=none คือปิดการคิดก่อนตอบ — บอตต้องตอบเร็ว
    body = {"model": cfg["TECHSURE_MODEL"], "messages": messages, "reasoning_effort": "none", **extra}
    with call(cfg, "/chat/completions", body) as r:
        return json.load(r)["choices"][0]["message"].get("content") or ""


def explain(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        why = {401: "คีย์ผิดหรือถูกยกเลิก", 403: "ถูก Cloudflare บล็อก", 404: "ชื่อโมเดลไม่ตรง",
               429: "โควตาเต็มหรือยิงพร้อมกันเกินไป", 503: "โมเดลไม่พร้อมชั่วคราว"}.get(exc.code, "")
        return f"HTTP {exc.code} {why} · {exc.read().decode('utf-8', 'replace')[:250]}"
    return f"{type(exc).__name__}: {str(exc)[:250]}"


def main() -> int:
    cfg = read_env()
    key = cfg.get("TECHSURE_API_KEY", "")
    if not key:
        sys.exit("ยังไม่ได้ใส่คีย์ — เปิดไฟล์ .env (หรือ .env.techsure) แล้ววางคีย์หลัง TECHSURE_API_KEY=")
    if not (key.startswith("tsk_") and key.isascii()):
        sys.exit("คีย์ดูไม่ถูกต้อง — ต้องขึ้นต้นด้วย tsk_ และไม่มีภาษาไทย")

    from app.gen.stream import SYSTEM
    from app.router.analyzer import INSTRUCTION, SCHEMA, people_list, program_list

    results: list[bool] = []

    def run(name: str, fn) -> bool:
        t = time.time()
        try:
            ok, detail = fn()
        except Exception as exc:  # noqa: BLE001 — เทสข้อหนึ่งล้มต้องไปต่อข้ออื่นได้
            ok, detail = False, explain(exc)
        results.append(ok)
        print(f"\n{'✅ ผ่าน' if ok else '❌ ไม่ผ่าน'} · {name} · {time.time() - t:.1f} วินาที\n   {detail}", flush=True)
        return ok

    def rag(q):
        return [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"บริบท:\n\n{CONTEXT}\n\n---\n\nคำถาม: {q}"}]

    def hello():
        a = chat(cfg, [{"role": "user", "content": "สวัสดี ตอบสั้น ๆ"}], max_tokens=200)
        return bool(a.strip()), a

    def models():
        with call(cfg, "/models") as r:
            data = json.load(r)["data"]
        return any(m["id"] == cfg["TECHSURE_MODEL"] for m in data), " | ".join(
            f"{m['id']} (รุ่นจริง {m.get('engine')}, รับได้ {m.get('context_window')} token)" for m in data)

    def compute():
        a = chat(cfg, rag("เรียนครบ 4 ปี ค่าเทอมรวมเท่าไหร่"), temperature=0.2, max_tokens=1000)
        return "200,000" in a or "200000" in a, a

    def no_data():
        a = chat(cfg, rag("ภาคมีทุนการศึกษาให้ไหม ทุนละเท่าไหร่"), temperature=0.2, max_tokens=1000)
        return "ไม่มี" in a or "ไม่พบ" in a, a

    def stream():
        body = {"model": cfg["TECHSURE_MODEL"], "messages": rag("สรุปหลักสูตรนี้ให้หน่อย"), "stream": True,
                "reasoning_effort": "none", "temperature": 0.2, "max_tokens": 1000}
        t, first, text = time.time(), None, ""
        with call(cfg, "/chat/completions", body) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:") or line.endswith("[DONE]"):
                    continue
                choices = json.loads(line[5:]).get("choices") or []
                piece = (choices[0].get("delta", {}).get("content") or "") if choices else ""
                if piece:
                    first = first or time.time() - t
                    text += piece
        return bool(text), f"ตัวอักษรแรกขึ้นใน {first or 0:.1f} วินาที\n   {text}"

    def router(q, want):
        def go():
            raw = chat(cfg, [{"role": "system", "content": INSTRUCTION.format(programs=program_list(), people=people_list())},
                             {"role": "user", "content": f"คำถามล่าสุด: {q}"}],
                       temperature=0, max_tokens=600,
                       response_format={"type": "json_schema", "json_schema": {"name": "route", "schema": SCHEMA}})
            try:
                d = json.loads(raw)
            except ValueError:
                return False, f"ไม่ได้ JSON ที่อ่านได้: {raw[:250]}"
            missing = [k for k in SCHEMA["required"] if k not in d]
            return d.get("route") in want and not missing, (
                f"เลือก {d.get('route')} (ควรเป็น {'/'.join(want)})" + (f" · ขาดช่อง {missing}" if missing else ""))
        return go

    print(f"กำลังทดสอบ {cfg['TECHSURE_MODEL']}")
    if not run("เชื่อมต่อและตอบภาษาไทย", hello):
        print("\nเชื่อมต่อไม่ได้ จึงหยุดแค่นี้")
        return 1
    run("รายชื่อโมเดล", models)
    run("คำนวณจากข้อมูลที่ให้ (ค่าเทอม 4 ปี)", compute)
    run("ไม่มีข้อมูลต้องไม่แต่ง (ทุน)", no_data)
    run("ทยอยแสดงคำตอบ", stream)
    for q, want in ROUTER_CASES:
        run(f"เลือกเส้นทาง: {q}", router(q, want))
    print(f"\nสรุป: ผ่าน {sum(results)}/{len(results)} ข้อ")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

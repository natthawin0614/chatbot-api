"""
ทดสอบตอน AI ล่มแบบต่าง ๆ ด้วยเซิร์ฟเวอร์จำลองในเครื่อง — ไม่ต่อเน็ต ไม่ใช้โควตา จบใน ~20 วินาที

ใช้: python -m eval.test_outage
(ย่อเพดานเวลาลง 10 เท่า: ของจริง 10 / 5 / 8 วิ → ในนี้ 1.0 / 0.5 / 0.8 วิ)
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout.reconfigure(encoding="utf-8")

PLAN: list[str] = []        # พฤติกรรมของการเรียกแบบสตรีมแต่ละครั้ง (ครั้งสุดท้ายใช้ซ้ำไปเรื่อย ๆ)
CALLS: list[dict] = []
ROUTER = {"how": "503"}


class FakeAI(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def fail(self, code: int, retry_after: str | None = None):
        self.send_response(code)
        if retry_after:
            self.send_header("Retry-After", retry_after)
        self.end_headers()
        self.wfile.write(b'{"error": "x"}')

    def say(self, text=None, finish=None):
        ev = {"choices": [{"delta": {"content": text} if text else {}, "finish_reason": finish}]}
        self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
        self.wfile.flush()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        CALLS.append(body)
        try:
            self.handle_stream() if body.get("stream") else self.handle_router()
        except OSError:
            pass                # ฝั่งบอตเลิกรอไปแล้ว

    def handle_router(self):
        how = ROUTER["how"]
        if how == "503":
            return self.fail(503)
        self.send_response(200)
        self.end_headers()
        content = '{"a": 1}' if how == "ok" else "ไม่ใช่ json"
        self.wfile.write(json.dumps({"choices": [{"message": {"content": content}}]}).encode())

    def handle_stream(self):
        how = PLAN.pop(0) if len(PLAN) > 1 else PLAN[0]
        codes = {"503": (503, None), "401": (401, None), "429พร้อมกัน": (429, "0.2"), "429หมดวัน": (429, "3600")}
        if how in codes:
            return self.fail(*codes[how])
        self.send_response(200)
        self.end_headers()
        if how == "ok":
            self.say("ตอบ")
            self.say("ได้")
            self.say(finish="stop")
        elif how == "silent":   # ส่งแต่ heartbeat ไม่มีข้อความ
            for _ in range(15):
                self.wfile.write(b": ping\n\n")
                self.wfile.flush()
                time.sleep(0.2)
        elif how == "empty":
            self.say(finish="stop")
        elif how == "จีนปน":
            self.say("ต้องรับ")
            self.say("荷载")
            self.say("เยอะ")
            self.say(finish="stop")
        elif how == "cut":      # สายหลุดกลางคำตอบ
            self.say("ครึ่งเดียว")
        elif how == "stall":
            self.say("ครึ่งเดียว")
            time.sleep(3)
        elif how == "slow":     # ช้าแต่ไหลตลอด 2.4 วิ (นานกว่าทุกเพดาน) ต้องไม่ถูกตัด
            for i in range(8):
                time.sleep(0.3)
                self.say(f"{i} ")
            self.say(finish="stop")


server = ThreadingHTTPServer(("127.0.0.1", 0), FakeAI)
threading.Thread(target=server.serve_forever, daemon=True).start()
os.environ.update(LLM_FIRST_TEXT_TIMEOUT="1.0", LLM_RETRY_FIRST_TEXT_TIMEOUT="0.5", LLM_GAP_TIMEOUT="0.8",
                  TECHSURE_API_KEY="tsk_test", TECHSURE_MODEL="fake",
                  TECHSURE_BASE_URL=f"http://127.0.0.1:{server.server_port}")

import app.llm as llm  # noqa: E402
from app.agent import pipeline  # noqa: E402
from app.gen.stream import ask_stream, stream_answer  # noqa: E402

FAILED: list[str] = []


def setup(*plan: str, keep: bool = False) -> None:
    PLAN[:] = plan
    CALLS.clear()
    if not keep:
        llm._silent_at = float("-inf")


def collect(events) -> tuple[str, float, list[dict]]:
    t0, text, evs = time.time(), "", []
    for ev in events:
        evs.append(ev)
        if ev["type"] == "delta":
            text += ev["text"]
        elif ev["type"] == "reset":
            text = ""
    return text, time.time() - t0, evs


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("✅ " if ok else "❌ ") + name + (f" · {detail}" if detail else ""))
    if not ok:
        FAILED.append(name)


def main() -> None:
    for name, plan, want, limit, calls in [
        ("ปกติ", ("ok",), "ตอบได้", 0.5, 1),
        ("เงียบ → ลองซ้ำ", ("silent", "ok"), "ตอบได้", 2.0, 2),
        ("503 → ลองซ้ำ", ("503", "ok"), "ตอบได้", 1.0, 2),
        ("ยิงพร้อมกันเกิน (429) → รอแล้วลองซ้ำ", ("429พร้อมกัน", "ok"), "ตอบได้", 1.0, 2),
        ("ตอบว่าง → ลองซ้ำ", ("empty", "ok"), "ตอบได้", 1.0, 2),
        ("สายหลุดกลางคำตอบ → เขียนใหม่", ("cut", "ok"), "ตอบได้", 1.0, 2),
        ("ค้างกลางคำตอบ → เขียนใหม่", ("stall", "ok"), "ตอบได้", 2.0, 2),
        ("ช้าแต่ไหลตลอด → ไม่ตัด", ("slow",), "0 1 2 3 4 5 6 7 ", 3.5, 1),
        ("มีภาษาจีนปน → เขียนใหม่", ("จีนปน", "ok"), "ตอบได้", 1.0, 2),
        ("จีนปนทั้งสองรอบ → ตัดคำนั้นทิ้ง", ("จีนปน",), "ต้องรับเยอะ", 1.0, 2),
        ("เงียบตลอด → เลิกรอ", ("silent",), "", 2.5, 2),
        ("โควตาหมดวัน → ไม่ลองซ้ำ", ("429หมดวัน",), "", 0.5, 1),
        ("คีย์ผิด → ไม่ลองซ้ำ", ("401",), "", 0.5, 1),
    ]:
        setup(*plan)
        text, secs, evs = collect(stream_answer("q", "ctx"))
        ok = text == want and secs < limit and len(CALLS) == calls
        if not want:
            ok = ok and any(e.get("no_answer") and e["text"] == llm.AI_BUSY for e in evs)
        check(name, ok, f"{secs:.1f} วิ · เรียก {len(CALLS)} ครั้ง · {text[:30]!r}")

    setup("silent")
    collect(stream_answer("q", "ctx"))
    setup("silent", keep=True)
    _, secs, _ = collect(stream_answer("q", "ctx"))
    check("ยังล่มต่อเนื่อง → คำถามถัดไปเลิกรอเร็วขึ้น", secs < 1.8, f"{secs:.1f} วิ")

    setup("ok")
    ROUTER["how"] = "ok"
    check("router อ่าน JSON ได้", llm.generate_json("s", "u", {}, 10) == {"a": 1})
    for how, calls in (("503", 2), ("bad", 1)):
        ROUTER["how"] = how
        CALLS.clear()
        try:
            llm.generate_json("s", "u", {}, 10)
            check(f"router {how} ต้องโยน error", False)
        except Exception:  # noqa: BLE001
            check(f"router {how} → โยนให้ใช้กฎสำรอง", len(CALLS) == calls, f"เรียก {len(CALLS)} ครั้ง")

    # ทั้งท่อ: ค่าเทอม (fastpath) และคุยเล่น (router ล่มด้วย) ต้องได้ข้อความเดียวกันทั้ง API และเว็บ
    ROUTER["how"] = "503"
    for q in ("ภาควิชาอยู่ตึกไหน", "แมวกับหมาอันไหนน่ารักกว่า"):
        setup("503")
        r = pipeline.ask(q)
        check(f"API บอกให้ลองใหม่ + ตั้ง error: {q}", r["text"] == llm.AI_BUSY and r.get("error") == "ai_unavailable")
        setup("503")
        text, _, evs = collect(ask_stream(q))
        check(f"เว็บได้ข้อความเดียวกัน: {q}", text == llm.AI_BUSY and evs[-1]["type"] == "done")

    print("\nผ่านทั้งหมด" if not FAILED else f"\nไม่ผ่าน: {FAILED}")
    sys.exit(bool(FAILED))


if __name__ == "__main__":
    main()

"""
ทดสอบตอน Gemini ล่มแบบต่าง ๆ ด้วย client จำลอง — ไม่ต่อเน็ต ไม่ใช้โควตา จบใน ~15 วินาที

ใช้: python -m eval.test_outage
(ย่อเพดานเวลาลง 10 เท่า: ของจริง 10 / 8 / 8 วิ → ในนี้ 1.0 / 0.8 / 0.8 วิ)
"""
from __future__ import annotations

import os
import sys
import time
from types import SimpleNamespace as NS

os.environ.update(GEMINI_FIRST_TEXT_TIMEOUT="1.0", GEMINI_BACKUP_FIRST_TEXT_TIMEOUT="0.8", GEMINI_GAP_TIMEOUT="0.8",
                  GEMINI_RETRY_FIRST_TEXT_TIMEOUT="0.5",
                  GEMINI_MODEL_ANSWER="main", GEMINI_MODEL_ROUTER="main", GEMINI_MODEL_FALLBACK="backup")

import app.llm as llm  # noqa: E402
from app.agent import pipeline  # noqa: E402
from app.gen.stream import ask_stream, stream_answer  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
CALLS: list[str] = []
PLAN: dict[str, str] = {}


def fake_stream(model, **_):
    CALLS.append(model)
    how = PLAN[model]
    if how == "ok":
        yield from (NS(text=t) for t in (model, " ตอบ"))
    elif how == "silent":
        time.sleep(30)
    elif how == "ssl":
        raise OSError("[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred")
    elif how == "503":
        raise RuntimeError("503 UNAVAILABLE")
    elif how == "empty":
        yield NS(text=None)
    elif how == "stall":
        yield NS(text="ครึ่งเดียว")
        time.sleep(30)
    elif how == "slow":                 # ช้าแต่ไหลตลอด 2.4 วิ (นานกว่าทุกเพดาน) ต้องไม่ถูกตัด
        for i in range(8):
            time.sleep(0.3)
            yield NS(text=f"{i} ")


def no_router(**_):
    raise OSError("[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred")


client = NS(models=NS(generate_content_stream=fake_stream, generate_content=no_router))
types = NS(GenerateContentConfig=lambda **k: k)
llm.answer_client = llm.fast_client = lambda: (client, types)


def setup(main: str, backup: str, keep: bool = False) -> None:
    PLAN.update(main=main, backup=backup)
    CALLS.clear()
    if not keep:
        llm._silent_at.clear()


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


FAILED: list[str] = []


def main() -> None:
    for name, plan, want, limit in [
        ("ปกติ → ตัวหลัก", ("ok", "ok"), "main ตอบ", 0.5),
        ("ตัวหลักเงียบ → ตัวสำรอง", ("silent", "ok"), "backup ตอบ", 2.0),
        ("ตัวหลักต่อไม่ติด → ตัวสำรอง", ("ssl", "ok"), "backup ตอบ", 1.0),
        ("ตัวหลักตอบว่าง → ตัวสำรอง", ("empty", "ok"), "backup ตอบ", 1.0),
        ("ตัวหลักค้างกลางคำตอบ → เขียนใหม่", ("stall", "ok"), "backup ตอบ", 2.0),
        ("ช้าแต่ไหลตลอด → ไม่ตัด", ("slow", "ok"), "0 1 2 3 4 5 6 7 ", 3.5),
        ("เงียบทั้งคู่ → เลิกรอ", ("silent", "silent"), "", 2.8),
    ]:
        setup(*plan)
        text, secs, evs = collect(stream_answer("q", "ctx"))
        ok = text == want and secs < limit
        if not want:
            ok = ok and any(e.get("no_answer") and e["text"] == llm.AI_BUSY for e in evs)
        check(name, ok, f"{secs:.1f} วิ · {text[:30]!r}")

    setup("silent", "ok")
    collect(stream_answer("q", "ctx"))
    setup("silent", "ok", keep=True)
    _, secs, _ = collect(stream_answer("q", "ctx"))
    check("คำถามถัดไปไม่ต้องรอตัวที่เพิ่งเงียบ", CALLS == ["backup"] and secs < 0.5, f"{secs:.1f} วิ")

    setup("silent", "silent")
    collect(stream_answer("q", "ctx"))
    setup("silent", "silent", keep=True)
    _, secs, _ = collect(stream_answer("q", "ctx"))
    check("ยังล่มต่อเนื่อง → คำถามถัดไปเลิกรอเร็วขึ้น", secs < 1.8, f"{secs:.1f} วิ")

    setup("503", "ok")
    collect(stream_answer("q", "ctx"))
    setup("ok", "ok", keep=True)
    text, _, _ = collect(stream_answer("q", "ctx"))
    check("503 (ตอบเร็ว) ไม่ทำให้ข้ามตัวหลัก", text == "main ตอบ")

    # ทั้งท่อ: ค่าเทอม (fastpath) และคุยเล่น (router ล่มด้วย) ต้องได้ข้อความเดียวกันทั้ง API และเว็บ
    for q in ("ภาควิชาอยู่ตึกไหน", "แมวกับหมาอันไหนน่ารักกว่า"):
        setup("ssl", "ssl")
        r = pipeline.ask(q)
        check(f"API บอกให้ลองใหม่ + ตั้ง error: {q}", r["text"] == llm.AI_BUSY and r.get("error") == "ai_unavailable")
        setup("ssl", "ssl")
        text, _, evs = collect(ask_stream(q))
        check(f"เว็บได้ข้อความเดียวกัน: {q}", text == llm.AI_BUSY and evs[-1]["type"] == "done")

    print("\nผ่านทั้งหมด" if not FAILED else f"\nไม่ผ่าน: {FAILED}")
    sys.exit(bool(FAILED))


if __name__ == "__main__":
    main()

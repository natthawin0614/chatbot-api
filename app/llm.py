"""
จุดเดียวที่เรียก AI — ใช้ร่วมกันทั้ง router, reranker และตัวเขียนคำตอบ

ใช้ API ของ AI Techsure (โมเดล Qwen, รูปแบบ OpenAI chat completions) ผ่าน requests ตรง ๆ
คู่มือ: https://ai.techsure.xyz/portal/docs/developer.html
รุ่นที่ใช้ Gemini อยู่ใน git ก่อน commit ที่เปลี่ยนไฟล์นี้ (main ณ 21 ธ.ค. 2569 = 9c001c6)

timeout แยกตามงาน:
  * router / reranker ต้องเร็ว — ช้าผิดปกติให้ตัดทิ้งแล้วใช้ทางสำรอง ดีกว่าให้ผู้ใช้รอ
  * ตัวเขียนคำตอบจำกัด "เวลาที่เงียบ" ไม่ใช่เวลารวม — คำตอบยาวเขียนได้เต็มที่ตราบใดที่ยังไหลออกมา
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
from functools import lru_cache
from pathlib import Path

import requests      # ใน Docker มากับ google-genai — ถ้าถอดตัวนั้นออกต้องใส่ requests ใน requirements-serve.txt

ROOT = Path(__file__).resolve().parents[1]

try:
    from dotenv import load_dotenv
    # ไฟล์แรกชนะ — .env.techsure (ถ้ามี) เก็บเฉพาะคีย์ AI, .env เก็บค่าอื่นทั้งหมด
    load_dotenv(ROOT / ".env.techsure")
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

DEFAULT_BASE_URL = "https://ai.techsure.xyz/portal-api/api/v1/openai"
DEFAULT_MODEL = "qwen36-35b-a3b"

FAST_TIMEOUT_S = float(os.getenv("LLM_FAST_TIMEOUT", "10"))
# รอตัวอักษรแรกของคำตอบได้นานแค่ไหน — ปกติ ~1 วิ
FIRST_TEXT_S = float(os.getenv("LLM_FIRST_TEXT_TIMEOUT", "10"))
# ลองซ้ำ หรือเพิ่งเงียบไป (ใน SKIP_S วิ) ให้โอกาสสั้นลง — น่าจะยังล่มอยู่
RETRY_FIRST_TEXT_S = float(os.getenv("LLM_RETRY_FIRST_TEXT_TIMEOUT", "5"))
# เงียบกลางคำตอบได้นานแค่ไหน
GAP_S = float(os.getenv("LLM_GAP_TIMEOUT", "8"))
SKIP_S = 30

# ข้อความเมื่อเขียนคำตอบไม่ได้เลย — ใช้ที่เดียวกันทั้งเว็บและ API
AI_BUSY = ("ขอโทษครับ ตอนนี้ระบบ AI ขัดข้องชั่วคราว ยังตอบคำถามนี้ไม่ได้ ลองถามใหม่อีกครั้งในอีกสักครู่นะครับ\n\n"
           "ถ้ารีบ ติดต่อภาควิชาได้ที่ iote@kmitl.ac.th หรือ LINE @iotekmitl")
NO_KEY = "ไม่พบ TECHSURE_API_KEY"


class LLMError(RuntimeError):
    """API ตอบกลับเป็น error — retry_after คือวินาทีที่เขาบอกให้รอ (None = ไม่ได้บอก)"""

    def __init__(self, status: int, msg: str, retry_after: float | None = None):
        super().__init__(f"{status} {msg}".strip())
        self.status, self.retry_after = status, retry_after


class LLMSilent(TimeoutError):
    """AI ไม่ส่งอะไรมาเลยนานเกินกำหนด"""


def has_key() -> bool:
    return bool(os.getenv("TECHSURE_API_KEY"))


def model_name() -> str:
    return os.getenv("TECHSURE_MODEL") or DEFAULT_MODEL


@lru_cache(maxsize=1)
def _session() -> requests.Session:
    """ใช้ session เดียวตลอด — เก็บการเชื่อมต่อ HTTPS ไว้ เรียกครั้งถัดไปไม่ต้องต่อใหม่"""
    s = requests.Session()
    # Cloudflare หน้าเซิร์ฟเวอร์เขาบล็อก User-Agent ของไลบรารีบางตัว จึงตั้งชื่อเอง
    s.headers["User-Agent"] = "nongauaniot/1.0"
    adapter = requests.adapters.HTTPAdapter(pool_maxsize=20)
    s.mount("https://", adapter)
    return s


def _post(system: str, user: str, timeout, **extra) -> requests.Response:
    if not has_key():
        raise LLMError(0, NO_KEY)
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": user}]
    r = _session().post(
        (os.getenv("TECHSURE_BASE_URL") or DEFAULT_BASE_URL).rstrip("/") + "/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['TECHSURE_API_KEY']}"},
        # ปิดการคิดก่อนตอบ — เปิดไว้จะช้าหลายวินาที และ token อาจหมดก่อนได้คำตอบ
        json={"model": model_name(), "messages": messages, "reasoning_effort": "none", **extra},
        timeout=timeout, stream=bool(extra.get("stream")))
    if r.status_code != 200:
        try:
            wait = float(r.headers.get("Retry-After", ""))
        except ValueError:
            wait = None
        body = r.content.decode("utf-8", "replace")
        r.close()
        raise LLMError(r.status_code, " ".join(body.split())[:200], wait)
    return r


def generate(system: str, user: str, *, max_tokens: int, temperature: float = 0.0,
             timeout: float = FAST_TIMEOUT_S, **extra) -> str:
    """เรียกครั้งเดียวได้ข้อความทั้งก้อน · โยน exception ถ้าล้ม"""
    r = _post(system, user, (5, timeout), max_tokens=max_tokens, temperature=temperature, **extra)
    return r.json()["choices"][0]["message"].get("content") or ""


def generate_json(system: str, user: str, schema: dict, max_tokens: int) -> dict:
    """
    งานสั้นที่ต้องได้ JSON ตาม schema (router / reranker)
    แน่นชั่วคราวลองซ้ำหนึ่งครั้ง · ล้มอีกโยน exception ให้ผู้เรียกถอยไปทางสำรองของตัวเอง
    """
    fmt = {"type": "json_schema", "json_schema": {"name": "result", "schema": schema}}
    for last in (False, True):
        try:
            return json.loads(generate(system, user, max_tokens=max_tokens, response_format=fmt))
        except Exception as exc:  # noqa: BLE001
            mark_failed(exc)
            if last or not worth_retry(exc):
                raise
            time.sleep(retry_delay(exc))
    raise AssertionError("unreachable")


def stream_text(system: str, user: str, *, max_tokens: int, temperature: float):
    """คืนข้อความทีละชิ้น · สตรีมขาดก่อนจบจะโยน exception (ไม่ปล่อยให้คำตอบครึ่งเดียวดูเหมือนจบแล้ว)"""
    with _post(system, user, (5, 60), max_tokens=max_tokens, temperature=temperature, stream=True) as r:
        # ค่าเริ่มต้นของ iter_lines รอให้ครบ 512 ไบต์ก่อนค่อยส่งต่อ คำตอบจะขึ้นช้าเป็นก้อน ๆ
        for raw in r.iter_lines(chunk_size=None if getattr(r.raw, "chunked", False) else 1):
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue                       # บรรทัดว่าง / heartbeat
            data = line[5:].strip()
            if data == "[DONE]":
                return
            ev = json.loads(data)
            if ev.get("error"):
                raise LLMError(502, str(ev["error"])[:200])
            choice = (ev.get("choices") or [{}])[0]
            piece = (choice.get("delta") or {}).get("content")
            if piece:
                yield piece
            if choice.get("finish_reason"):
                return
    raise ConnectionError("disconnected: สตรีมจบก่อนได้คำตอบครบ")


def stream_chunks(start, first_s: float, gap_s: float = GAP_S):
    """
    อ่านสตรีมจาก start() โดยไม่ยอมเงียบนานเกินกำหนด — เกินแล้วโยน LLMSilent
    ใช้เธรดเพราะเซิร์ฟเวอร์ส่ง heartbeat ระหว่างเงียบ timeout ของ requests จึงจับไม่ได้
    """
    q: queue.Queue = queue.Queue()
    stop = threading.Event()

    def pump():
        try:
            for chunk in start():
                if stop.is_set():
                    return
                q.put(("chunk", chunk))
            q.put(("end", None))
        except Exception as exc:  # noqa: BLE001 — ส่งต่อไปโยนในเธรดของผู้เรียก
            q.put(("error", exc))

    threading.Thread(target=pump, daemon=True, name="llm-stream").start()
    wait = first_s
    try:
        while True:
            try:
                kind, val = q.get(timeout=wait)
            except queue.Empty:
                raise LLMSilent(f"ไม่มีข้อความจาก AI ใน {wait:g} วิ") from None
            if kind == "end":
                return
            if kind == "error":
                raise val
            wait = gap_s
            yield val
    finally:
        stop.set()


# เวลาที่ AI เงียบ/ต่อไม่ติดครั้งล่าสุด — คำถามถัด ๆ ไปจะได้ไม่ต้องรอเต็มเวลาซ้ำ
# ไม่นับ 429/503 เพราะตอบกลับทันทีอยู่แล้ว ไม่ทำให้รอ
_silent_at = float("-inf")


def is_silent(exc: Exception) -> bool:
    if isinstance(exc, LLMError):
        return False
    if isinstance(exc, TimeoutError):
        return True
    msg = f"{type(exc).__name__} {exc}".lower()
    return any(k in msg for k in ("timed out", "timeout", "deadline", "ssl", "connect", "disconnected"))


def mark_failed(exc: Exception) -> None:
    global _silent_at
    if is_silent(exc):
        _silent_at = time.monotonic()


def recently_silent() -> bool:
    return time.monotonic() - _silent_at < SKIP_S


def first_text_limit(is_retry: bool) -> float:
    return min(FIRST_TEXT_S, RETRY_FIRST_TEXT_S) if is_retry or recently_silent() else FIRST_TEXT_S


def worth_retry(exc: Exception) -> bool:
    """
    429 มีสองแบบ: ยิงพร้อมกันเกิน (รอ ~2 วิแล้วลองใหม่ได้) กับโควตาวัน/เดือนเต็ม (ลองกี่ครั้งก็ไม่ได้)
    แยกด้วยเวลาที่เขาบอกให้รอ
    """
    if isinstance(exc, LLMError):
        if exc.status == 429:
            return exc.retry_after is not None and exc.retry_after <= 3
        return exc.status >= 500
    return False


def retry_delay(exc: Exception) -> float:
    return (getattr(exc, "retry_after", None) or 0.5) if worth_retry(exc) else 0.5

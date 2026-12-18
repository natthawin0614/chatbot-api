"""
จุดเดียวที่สร้าง client ของ Gemini — ใช้ร่วมกันทั้ง router, reranker และตัวเขียนคำตอบ

ทำไมต้องใช้ร่วม:
  * เดิมสร้าง client ใหม่ทุกครั้งที่เรียก = เปิดการเชื่อมต่อ HTTPS ใหม่ทุกครั้ง (เสีย TLS handshake)
    client ที่ใช้ซ้ำจะเก็บการเชื่อมต่อไว้ (keep-alive) เรียกครั้งถัดไปเร็วขึ้น
  * client ที่สร้างแล้วไม่เก็บไว้ในตัวแปร จะถูกเก็บกวาดและปิดการเชื่อมต่อก่อน request เสร็จ
    การเก็บไว้ที่ระดับโมดูลกันปัญหานี้ไปในตัว

timeout แยกตามงาน:
  * router / reranker ต้องเร็ว — ถ้า Google ช้าผิดปกติ ตัดทิ้งแล้วใช้ทางสำรอง ดีกว่าให้ผู้ใช้รอ 30 วิ
  * ตัวเขียนคำตอบจำกัด "เวลาที่เงียบ" ไม่ใช่เวลารวม — คำตอบยาวเขียนได้เต็มที่ตราบใดที่ยังไหลออกมา
    (เดิมไม่จำกัดเลย: วัด 18 ธ.ค. 2569 มีข้อที่รอ 190 วิ และตอน Google ล่มรอ 30 วิต่อโมเดล)
"""
from __future__ import annotations

import os
import queue
import threading
import time
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

FAST_TIMEOUT_S = float(os.getenv("GEMINI_FAST_TIMEOUT", "10"))
# รอตัวอักษรแรกของคำตอบได้นานแค่ไหน — ปกติ 1-4 วิ (วัด 10 ครั้ง 18 ธ.ค. 2569) นานกว่านี้ถือว่าล่ม
FIRST_TEXT_S = float(os.getenv("GEMINI_FIRST_TEXT_TIMEOUT", "10"))
BACKUP_FIRST_TEXT_S = float(os.getenv("GEMINI_BACKUP_FIRST_TEXT_TIMEOUT", "8"))
# โมเดลที่เพิ่งเงียบไป (ใน SKIP_S วิ) ให้โอกาสสั้นลง — น่าจะยังล่มอยู่
RETRY_FIRST_TEXT_S = float(os.getenv("GEMINI_RETRY_FIRST_TEXT_TIMEOUT", "5"))
# เงียบกลางคำตอบได้นานแค่ไหน — ปกติไม่เกิน 1.6 วิ
GAP_S = float(os.getenv("GEMINI_GAP_TIMEOUT", "8"))

# ข้อความเมื่อเขียนคำตอบไม่ได้เลย — ใช้ที่เดียวกันทั้งเว็บและ API
AI_BUSY = ("ขอโทษครับ ตอนนี้ระบบ AI ขัดข้องชั่วคราว ยังตอบคำถามนี้ไม่ได้ ลองถามใหม่อีกครั้งในอีกสักครู่นะครับ\n\n"
           "ถ้ารีบ ติดต่อภาควิชาได้ที่ iote@kmitl.ac.th หรือ LINE @iotekmitl")


@lru_cache(maxsize=4)
def get_client(timeout_s: float | None = None):
    """คืน (client, types) หรือ (None, None) ถ้าไม่มี API key / ไม่ได้ติดตั้ง SDK"""
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return None, None
    try:
        from google import genai
        from google.genai import types
    except ImportError:
        return None, None
    opts = types.HttpOptions(timeout=int(timeout_s * 1000)) if timeout_s else None
    return genai.Client(api_key=key, http_options=opts), types


def fast_client():
    """สำหรับงานสั้นที่ต้องการคำตอบเร็ว (router, reranker)"""
    return get_client(FAST_TIMEOUT_S)


def answer_client():
    """
    สำหรับเขียนคำตอบ — เวลาที่ผู้ใช้รอคุมด้วย stream_chunks() ข้างล่าง
    120 วิ ตรงนี้แค่กันเธรดที่ถูกทิ้งค้างตลอดไป
    """
    return get_client(120)


class GeminiSilent(TimeoutError):
    """Gemini ไม่ส่งอะไรมาเลยนานเกินกำหนด"""


def stream_chunks(start, first_s: float, gap_s: float = GAP_S):
    """
    อ่านสตรีมจาก start() โดยไม่ยอมเงียบนานเกินกำหนด — เกินแล้วโยน GeminiSilent ให้ผู้เรียกเปลี่ยนโมเดล
    ใช้เธรดแทน timeout ของ SDK เพราะค่านั้นถูกส่งไปเป็นเส้นตายของทั้งคำตอบ คำตอบยาวจะโดนตัดกลางทาง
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

    threading.Thread(target=pump, daemon=True, name="gemini-stream").start()
    wait = first_s
    try:
        while True:
            try:
                kind, val = q.get(timeout=wait)
            except queue.Empty:
                raise GeminiSilent(f"ไม่มีข้อความจาก Gemini ใน {wait:g} วิ") from None
            if kind == "end":
                return
            if kind == "error":
                raise val
            wait = gap_s
            yield val
    finally:
        stop.set()


# โมเดลที่เพิ่งเงียบ/ต่อไม่ติด — ลองตัวอื่นก่อนช่วงสั้น ๆ ไม่ให้ทุกคำถามต้องรอจนหมดเวลาซ้ำ
# ไม่นับ 429/503 เพราะตอบกลับทันทีอยู่แล้ว ไม่ทำให้รอ
SKIP_S = 30
_silent_at: dict[str, float] = {}


def is_silent(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    msg = f"{type(exc).__name__} {exc}".lower()
    return any(k in msg for k in ("timed out", "timeout", "deadline", "ssl", "connect", "disconnected"))


def mark_failed(model: str, exc: Exception) -> None:
    if is_silent(exc):
        _silent_at[model] = time.monotonic()


def recently_silent(model: str) -> bool:
    return time.monotonic() - _silent_at.get(model, float("-inf")) < SKIP_S


def first_text_limit(model: str, is_backup: bool) -> float:
    limit = BACKUP_FIRST_TEXT_S if is_backup else FIRST_TEXT_S
    return min(limit, RETRY_FIRST_TEXT_S) if recently_silent(model) else limit


def order_models(models: list[str]) -> list[str]:
    """ตัวที่เพิ่งเงียบไปอยู่ท้ายแถว (ลำดับเดิมถ้าปกติทุกตัว หรือเงียบทุกตัว)"""
    return sorted(models, key=recently_silent)


def is_overloaded(exc: Exception) -> bool:
    """
    429 = โควตารายนาทีเต็ม (free tier flash-lite ได้ 15 ครั้ง/นาที ใช้ร่วมกันทั้ง router
          reranker และตัวเขียนคำตอบ — คนใช้พร้อมกัน 3-4 คนก็ชนแล้ว)
    503 = เซิร์ฟเวอร์ Google แน่นชั่วคราว
    ทั้งสองแบบแก้ได้ด้วยการเปลี่ยนไปใช้โมเดลอื่น เพราะโควตาแยกกันตามโมเดล
    """
    msg = str(exc)
    return any(s in msg for s in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE"))


def fast_models() -> list[str]:
    """ลำดับโมเดลสำหรับ router / reranker: ตัวหลัก แล้วตัวสำรอง"""
    primary = os.getenv("GEMINI_MODEL_ROUTER", "gemini-3.5-flash-lite")
    backup = os.getenv("GEMINI_MODEL_FALLBACK", "gemini-3.1-flash-lite")
    return order_models([primary] + ([backup] if backup and backup != primary else []))


def generate_fast(contents: str, cfg) -> tuple[object, str]:
    """
    เรียกโมเดลงานสั้น (router / reranker) — ถ้าตัวหลักติดโควตาหรือแน่น เปลี่ยนไปตัวสำรองทันที
    คืน (response, ชื่อโมเดลที่ตอบ) · โยน exception ต่อถ้าล้มทุกตัว ให้ผู้เรียกถอยไปทางสำรองของตัวเอง
    """
    client, _ = fast_client()
    if client is None:
        raise RuntimeError("ไม่พบ GEMINI_API_KEY")
    models = fast_models()
    for i, model in enumerate(models):
        try:
            return client.models.generate_content(model=model, contents=contents, config=cfg), model
        except Exception as exc:  # noqa: BLE001
            mark_failed(model, exc)
            if i + 1 < len(models) and is_overloaded(exc):
                continue
            raise
    raise RuntimeError("ไม่มีโมเดลให้เรียก")

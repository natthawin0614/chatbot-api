"""
จุดเดียวที่สร้าง client ของ Gemini — ใช้ร่วมกันทั้ง router, reranker และตัวเขียนคำตอบ

ทำไมต้องใช้ร่วม:
  * เดิมสร้าง client ใหม่ทุกครั้งที่เรียก = เปิดการเชื่อมต่อ HTTPS ใหม่ทุกครั้ง (เสีย TLS handshake)
    client ที่ใช้ซ้ำจะเก็บการเชื่อมต่อไว้ (keep-alive) เรียกครั้งถัดไปเร็วขึ้น
  * client ที่สร้างแล้วไม่เก็บไว้ในตัวแปร จะถูกเก็บกวาดและปิดการเชื่อมต่อก่อน request เสร็จ
    การเก็บไว้ที่ระดับโมดูลกันปัญหานี้ไปในตัว

timeout แยกตามงาน:
  * router / reranker ต้องเร็ว — ถ้า Google ช้าผิดปกติ ตัดทิ้งแล้วใช้ทางสำรอง ดีกว่าให้ผู้ใช้รอ 30 วิ
  * ตัวเขียนคำตอบไม่ตั้ง timeout เพราะคำตอบยาวใช้เวลาจริง และไหลออกจอระหว่างรออยู่แล้ว
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

FAST_TIMEOUT_S = float(os.getenv("GEMINI_FAST_TIMEOUT", "10"))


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
    """สำหรับเขียนคำตอบ — ไม่จำกัดเวลา"""
    return get_client(None)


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
    return [primary] + ([backup] if backup and backup != primary else [])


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
            if i + 1 < len(models) and is_overloaded(exc):
                continue
            raise
    raise RuntimeError("ไม่มีโมเดลให้เรียก")

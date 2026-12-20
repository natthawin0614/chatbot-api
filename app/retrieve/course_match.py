"""
หาวิชาจาก "ความหมาย" ของคำที่ผู้ใช้พิมพ์ — ใช้เมื่อชื่อที่พิมพ์ไม่ตรงชื่อวิชาจริงสักตัวอักษร

ปัญหาที่แก้: นักเรียน ม.ปลาย ไม่รู้ชื่อวิชาจริง พิมพ์ "วิชาเขียนโค้ด" แต่ทะเบียนเขียน "COMPUTER PROGRAMMING"
การเทียบคำ (find_course_by_name) จึงไม่เจอ แล้วบอตตอบว่า "ไม่มีข้อมูลรายวิชา" ทั้งที่มี

วิธี: แปลงชื่อวิชาทุกตัว (~300 ชื่อไม่ซ้ำ) เป็นเวกเตอร์ด้วยโมเดลเดียวกับที่ค้นเอกสาร (e5)
แล้วหาชื่อที่ cosine ใกล้คำถามที่สุด — ค้นบนเครื่อง ไม่เรียก API ใช้เวลาราว 20-60 มิลลิวินาที

ใช้ 2 ที่:
  1. router (analyzer.py) — แนบ "วิชาที่น่าจะหมายถึง" 5 ชื่อให้ LLM เลือกใส่ entities.course_names
  2. sql_context — router ส่งชื่อวิชามาแต่เทียบคำไม่เจอ → ใช้ชื่อที่ความหมายใกล้ที่สุดแทน

เวกเตอร์ชื่อวิชาเก็บไว้ที่ store/course_names.npz (สร้างเองครั้งแรก ~5-15 วิ แล้วใช้ซ้ำ
สร้างใหม่อัตโนมัติเมื่อรายชื่อวิชาในฐานข้อมูลเปลี่ยน — ไม่ต้องรันอะไรเพิ่มตอนอัปเดตข้อมูล)

ทดสอบ: python -m app.retrieve.course_match "วิชาเขียนโค้ด"
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import sys
import threading
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "store" / "iote.db"
CACHE = ROOT / "store" / "course_names.npz"

# ต่ำกว่านี้ถือว่าไม่ใกล้วิชาไหนจริง (e5 ให้คะแนนช่วงแคบ ~0.75-0.9 — วัดจากชุดคำถามภาษาพูด)
MIN_SCORE = 0.82

# คำที่บอกว่าคำถามอาจพูดถึงวิชา — ไม่ตรงก็ไม่ต้องเสียเวลาแปลงคำถาม
COURSE_HINT_RE = re.compile(r"(วิชา|คอร์ส|course|แล็บ|lab|เรียน.{0,12}(อะไร|ไหม|มั้ย|ด้วย|เกี่ยว)|สอน)",
                            re.IGNORECASE)

_lock = threading.Lock()
_names: list[str] = []          # ชื่อที่จะส่งให้ router / ใช้ค้น find_course_by_name ต่อ
_labels: list[str] = []         # ชื่อพร้อมคำอธิบาย สำหรับแสดงให้ LLM
_vecs: np.ndarray | None = None


def _catalog() -> list[tuple[str, str]]:
    """(ชื่อสำหรับค้นต่อ, ข้อความที่ใช้แปลงเป็นเวกเตอร์) — ชื่อซ้ำข้ามหลักสูตรรวมเป็นอันเดียว"""
    from app.retrieve.sql_lookup import expand_abbr
    con = sqlite3.connect(DB_PATH)
    try:
        rows = con.execute("SELECT DISTINCT name_en, name_th FROM courses").fetchall()
    finally:
        con.close()
    seen: dict[str, str] = {}
    for en, th in rows:
        en = (en or "").strip()
        th = re.sub(r"\s*\(.*$", "", (th or "").strip())     # ตัดวงเล็บหมายเหตุยาว ๆ ออก
        key = en or th
        if not key or len(key) < 3:
            continue
        full = expand_abbr(en) if en else ""
        text = " / ".join(x for x in (en, full, th) if x)
        # เก็บข้อความที่ยาวที่สุด (มีชื่อไทยด้วย) ไว้ต่อชื่อ
        if len(text) > len(seen.get(key, "")):
            seen[key] = text
    return sorted(seen.items())


def _load() -> None:
    global _names, _labels, _vecs
    if _vecs is not None:
        return
    with _lock:
        if _vecs is not None:
            return
        from app.retrieve import hybrid
        hybrid._load()
        cat = _catalog()
        texts = [t for _, t in cat]
        sig = hashlib.sha1(("\n".join(texts) + hybrid._model_name).encode("utf-8")).hexdigest()
        vecs = None
        if CACHE.exists():
            try:
                d = np.load(CACHE, allow_pickle=False)
                if str(d["sig"][0]) == sig:
                    vecs = d["vectors"]
            except Exception:  # noqa: BLE001 — ไฟล์เสีย สร้างใหม่
                vecs = None
        if vecs is None:
            prefix = "passage: " if "e5" in hybrid._model_name.lower() else ""
            vecs = hybrid._model.encode([prefix + t for t in texts], normalize_embeddings=True,
                                        convert_to_numpy=True, batch_size=64).astype(np.float32)
            try:
                np.savez(CACHE, vectors=vecs, sig=np.array([sig]))
            except OSError:
                pass   # เขียนไม่ได้ (เช่นโฟลเดอร์อ่านอย่างเดียว) ก็ใช้ในหน่วยความจำไป
        _names = [n for n, _ in cat]
        _labels = texts
        _vecs = vecs


def warm() -> None:
    """เรียกตอนสตาร์ทเซิร์ฟเวอร์ คำถามแรกจะได้ไม่ต้องรอสร้างเวกเตอร์"""
    try:
        _load()
    except Exception as exc:  # noqa: BLE001
        print(f"course_match: โหลดไม่สำเร็จ ({exc}) — ใช้การเทียบคำอย่างเดียว")


def candidates(text: str, k: int = 5, min_score: float = MIN_SCORE) -> list[tuple[str, str, float]]:
    """[(ชื่อสำหรับค้น, ป้ายแสดง, คะแนน)] เรียงจากใกล้สุด — ว่างถ้าไม่มีอะไรใกล้พอ"""
    if not text or not text.strip():
        return []
    try:
        _load()
    except Exception:  # noqa: BLE001 — ไม่มีฐานข้อมูล/โมเดล ไม่ให้ทั้งคำถามล้ม
        return []
    from app.retrieve.hybrid import embed_query
    scores = _vecs @ embed_query(text)
    idx = np.argsort(-scores)[:k]
    return [(_names[i], _labels[i], float(scores[i])) for i in idx if scores[i] >= min_score]


def router_hint(query: str) -> str:
    """ข้อความแนบให้ router — ว่างถ้าคำถามไม่น่าเกี่ยวกับวิชา หรือไม่มีวิชาไหนใกล้พอ"""
    if not COURSE_HINT_RE.search(query):
        return ""
    cands = candidates(query)
    if not cands:
        return ""
    return ("วิชาในทะเบียนที่ความหมายใกล้คำถามนี้ (ค้นอัตโนมัติ อาจไม่เกี่ยวก็ได้):\n"
            + "\n".join(f"  - {label}" for _, label, _ in cands)
            + "\nถ้าผู้ใช้หมายถึงวิชาเหล่านี้ ให้ใส่ชื่อภาษาอังกฤษ (ส่วนแรกก่อน /) ใน entities.course_names "
              "และเลือกเส้น SQL · ถ้าไม่เกี่ยว ให้ไม่ต้องสนใจรายการนี้\n\n")


def main() -> None:
    import time
    qs = sys.argv[1:] or ["วิชาเขียนโค้ด", "วิชาวงจรไฟฟ้า", "ทำหุ่นยนต์", "วิชาเกี่ยวกับ AI",
                          "เรียนเน็ตเวิร์ก", "วิชาความปลอดภัยไซเบอร์", "วิชาคณิต", "ฟิสิกส์",
                          "วิชาทำแอปมือถือ", "เรียนทำเว็บไหม", "ฐานข้อมูล", "ค่าเทอมเท่าไหร่"]
    t = time.time()
    _load()
    print(f"โหลด {len(_names)} ชื่อวิชา {time.time() - t:.1f} วิ\n")
    for q in qs:
        t = time.time()
        c = candidates(q, min_score=0.0)
        print(f"{q}  ({(time.time() - t) * 1000:.0f} ms)")
        for _, label, s in c:
            print(f"   {s:.3f} {'✓' if s >= MIN_SCORE else ' '} {label[:80]}")


if __name__ == "__main__":
    main()

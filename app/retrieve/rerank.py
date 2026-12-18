"""
จัดอันดับผลค้นหาใหม่ด้วย LLM — ขั้นที่ให้ผลตอบแทนสูงสุดต่อบรรทัดโค้ด

ทำไมต้องมี: การค้นหาคืนผลมา 20 ชิ้นโดยดูแค่ความคล้าย แต่ "คล้าย" ไม่เท่ากับ "ตอบคำถามได้"
ตัวที่อันดับ 4-5 มักไม่เกี่ยวและไปกวนคำตอบของ LLM ให้เพี้ยน

ทำไมใช้ API ไม่ใช่โมเดลโลคอล: เครื่องที่พัฒนามี RAM ว่างราว 2.9 GB
ตัว embedder กินไปแล้ว 1.2 GB ถ้าโหลด BGE-reranker อีก 1.1 GB จะเสี่ยงเต็ม
ส่วน Flash-Lite มีโควตาฟรี 500 ครั้ง/วัน ซึ่งเกินพอสำหรับพัฒนาและเดโม

ถ้าเรียก API ไม่ได้ จะคืนอันดับเดิมแทนการล้ม — ระบบยังตอบได้ แค่คุณภาพลดลง
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
SNIPPET = 700          # ตัดเนื้อหาให้สั้นก่อนส่ง ประหยัด token โดยยังพอตัดสินได้
DEFAULT_MODEL = "gemini-3.5-flash-lite"

PROMPT = """คุณกำลังช่วยคัดเอกสารเพื่อตอบคำถามของนักเรียนที่สนใจเข้าเรียนสาขาวิศวกรรมไอโอที

คำถาม: {query}

ด้านล่างคือเอกสารที่ค้นมาได้ ให้จัดอันดับใหม่ตามว่า "ใช้ตอบคำถามนี้ได้จริงแค่ไหน"
ไม่ใช่ตามความคล้ายของคำ เอกสารที่พูดถึงหัวข้อเดียวกันแต่ไม่มีคำตอบ ให้อันดับต่ำ

{docs}

ตอบเป็น JSON: {{"ranking": [ลำดับ index จากดีที่สุดไปแย่ที่สุด]}}
ใส่เฉพาะ index ของเอกสารที่เกี่ยวข้องจริง ถ้าไม่มีอันไหนตอบได้เลยให้ ranking เป็น []"""

# ไม่ขอเหตุผลจากโมเดลแล้ว — ไม่มีใครใช้ แต่เพิ่ม token ขาออกเกือบเท่าตัว = ช้าลง
SCHEMA = {
    "type": "object",
    "properties": {
        "ranking": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["ranking"],
}


def _client():
    from app.llm import fast_client
    return fast_client()


def rerank(query: str, hits: list[dict], top_k: int = 5,
           model: str | None = None) -> tuple[list[dict], str]:
    """คืน (ผลที่จัดอันดับใหม่, บันทึกว่าจัดด้วยวิธีไหน)"""
    if len(hits) <= 1:
        return hits[:top_k], "ข้ามการจัดอันดับ (ผลน้อยเกินไป)"

    client, types = _client()
    if client is None:
        return hits[:top_k], "ไม่มี API key — ใช้อันดับเดิมจาก RRF"

    # Gemini เพิ่งเงียบไปในคำถามนี้ (router รอจนหมดเวลา) — ข้ามขั้นนี้ เก็บเวลาไว้ให้ตัวเขียนคำตอบ
    from app.llm import recently_silent
    if recently_silent(os.getenv("GEMINI_MODEL_ROUTER", DEFAULT_MODEL)):
        return hits[:top_k], "ข้ามการจัดอันดับ (Gemini เพิ่งขัดข้อง) — ใช้อันดับเดิม"

    model = model or os.getenv("GEMINI_MODEL_ROUTER", DEFAULT_MODEL)
    docs = "\n\n".join(
        f"[{i}] แหล่ง: {h.get('source_label') or h.get('url')}\n"
        f"{' '.join(h['content'].split())[:SNIPPET]}"
        for i, h in enumerate(hits))

    try:
        cfg = types.GenerateContentConfig(
            temperature=0.0, max_output_tokens=1024,
            response_mime_type="application/json", response_schema=SCHEMA,
            automatic_function_calling={"disable": True},
        )
        contents = PROMPT.format(query=query, docs=docs)
        if model != os.getenv("GEMINI_MODEL_ROUTER", DEFAULT_MODEL):
            resp = client.models.generate_content(model=model, contents=contents, config=cfg)
        else:
            # ติดโควตาหรือ Google แน่น → เปลี่ยนไปโมเดลสำรองทันที
            from app.llm import generate_fast
            resp, model = generate_fast(contents, cfg)
        data = json.loads(resp.text)
    except Exception as exc:  # noqa: BLE001
        return hits[:top_k], f"จัดอันดับใหม่ไม่สำเร็จ ({str(exc).splitlines()[0][:60]}) — ใช้อันดับเดิม"

    order = [i for i in data.get("ranking", []) if isinstance(i, int) and 0 <= i < len(hits)]
    if not order:
        return [], "โมเดลตัดสินว่าไม่มีเอกสารที่ตอบคำถามได้"

    seen, ranked = set(), []
    for i in order:
        if i not in seen:
            seen.add(i)
            rec = dict(hits[i])
            rec["rerank_position"] = len(ranked) + 1
            ranked.append(rec)

    return ranked[:top_k], f"จัดอันดับใหม่ด้วย {model}"


def main() -> None:
    if len(sys.argv) < 2:
        print('ใช้: python -m app.retrieve.rerank "คำถาม"')
        return
    from app.retrieve.hybrid import search

    query = sys.argv[1]
    hits = search(query, top_k=12)
    print(f"\nคำถาม: {query}")
    print(f"ค้นมาได้ {len(hits)} ชิ้น กำลังจัดอันดับใหม่...")
    ranked, note = rerank(query, hits, top_k=5)
    print(f"→ {note}\n")
    print("═" * 70)
    for h in ranked:
        print(f"\n[{h['rerank_position']}] {h.get('source_label') or h.get('url')}")
        print(f"    {' '.join(h['content'].split())[:200]}...")
    if not ranked:
        print("ไม่มีเอกสารที่ตอบคำถามนี้ได้ — ควรตอบว่าไม่มีข้อมูล")


if __name__ == "__main__":
    main()

"""
ค้นหาแบบผสม — ความหมาย + คำตรงตัว แล้วรวมผลด้วย RRF

ทำไมต้องสองขา:
  * ค้นด้วยความหมาย (dense) เก่งคำถามอย่าง "จบไปทำงานอะไร" ที่ไม่มีคำตรงกันในเอกสาร
    แต่จับ "01236611" ไม่ได้เลย เพราะรหัสวิชาไม่มีความหมายเชิงภาษา
  * ค้นคำตรงตัว (FTS5 trigram) จับรหัสวิชาและชื่อเฉพาะได้แม่น
    และเลือก trigram เพราะภาษาไทยไม่มีเว้นวรรค tokenizer ปกติจึงค้นคำกลางประโยคไม่เจอ

รวมผลด้วย Reciprocal Rank Fusion: score = Σ 1/(k + อันดับ)
ข้อดีคือไม่ต้องจูนน้ำหนักระหว่างสองขา ซึ่งเป็นงานที่จูนยากและพังง่ายเวลาข้อมูลเปลี่ยน

ใช้ทดสอบ: python -m app.retrieve.hybrid "คำถาม" [--program iot_bachelor_2569]
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "store" / "iote.db"
EMB_PATH = ROOT / "store" / "embeddings.npz"

RRF_K = 60          # ค่ามาตรฐานของ RRF ไม่ต้องจูน
POOL = 20           # ดึงจากแต่ละขาเท่านี้ก่อนรวมผล
MIN_TRIGRAM = 3     # FTS5 trigram ต้องการคำค้นยาวอย่างน้อย 3 อักขระ

_model = None
_vectors: np.ndarray | None = None
_ids: list[str] = []
_model_name = ""


_load_lock = threading.Lock()


def _load() -> None:
    global _model, _vectors, _ids, _model_name
    if _model is not None:
        return
    # MULTI ค้นหลายเธรดพร้อมกัน ถ้ายังไม่โหลด ทุกเธรดจะแย่งกันโหลดโมเดล 1 GB ซ้ำ
    with _load_lock:
        if _model is not None:
            return
        _load_unlocked()


def _load_unlocked() -> None:
    global _model, _vectors, _ids, _model_name
    if not EMB_PATH.exists():
        raise SystemExit("ยังไม่มี store/embeddings.npz — รัน python -m pipeline.index.embed ก่อน")
    data = np.load(EMB_PATH, allow_pickle=False)
    _vectors = data["vectors"]
    _ids = list(data["ids"])
    _model_name = str(data["model"][0])

    from sentence_transformers import SentenceTransformer
    _model = SentenceTransformer(_model_name, device="cpu")


@lru_cache(maxsize=256)
def embed_query(text: str) -> np.ndarray:
    # แคชไว้: คำถามเดียวกันถูกแปลงซ้ำ 2 รอบ (router หาวิชาที่ใกล้ + ค้นเอกสาร) รอบละ ~0.15 วิบน CPU
    # ห้ามแก้ค่าในอาร์เรย์ที่ได้ไป เพราะเป็นตัวเดียวกับที่เก็บในแคช
    _load()
    # e5 ถูกเทรนมาให้เติมคำนำหน้าคนละแบบระหว่างคำถามกับเนื้อหา ถ้าไม่เติมคุณภาพตก
    if "e5" in _model_name.lower():
        text = "query: " + text
    v = _model.encode([text], normalize_embeddings=True, convert_to_numpy=True)
    return v.astype(np.float32)[0]


def dense_search(query: str, pool: int = POOL) -> list[tuple[str, float]]:
    _load()
    q = embed_query(query)
    scores = _vectors @ q                       # เวกเตอร์ normalize แล้ว dot = cosine
    idx = np.argsort(-scores)[:pool]
    return [(_ids[i], float(scores[i])) for i in idx]


def fts_terms(query: str) -> list[str]:
    """
    เตรียมคำค้นสำหรับ FTS5 — ตัดอักขระที่เป็นไวยากรณ์ของ MATCH ออกกันพัง
    รหัสวิชากับคำภาษาอังกฤษแยกเป็นคำได้ ส่วนภาษาไทยส่งเป็นก้อนให้ trigram จัดการ
    """
    cleaned = re.sub(r'["*()^:{}\[\]-]', " ", query)
    terms: list[str] = []
    for tok in cleaned.split():
        tok = tok.strip()
        if len(tok) >= MIN_TRIGRAM:
            terms.append(tok)
    return terms[:8]


def lexical_search(con: sqlite3.Connection, query: str, pool: int = POOL) -> list[tuple[str, float]]:
    terms = fts_terms(query)
    if not terms:
        return []
    expr = " OR ".join(f'"{t}"' for t in terms)
    try:
        rows = con.execute(
            "SELECT id, bm25(chunks_fts) AS s FROM chunks_fts "
            "WHERE chunks_fts MATCH ? ORDER BY s LIMIT ?", (expr, pool)).fetchall()
    except sqlite3.OperationalError:
        return []
    return [(r[0], -float(r[1])) for r in rows]   # bm25 ยิ่งติดลบยิ่งดี กลับเครื่องหมายให้อ่านง่าย


def rrf(*ranked_lists: list[tuple[str, float]], k: int = RRF_K) -> dict[str, float]:
    fused: dict[str, float] = {}
    for lst in ranked_lists:
        for rank, (doc_id, _) in enumerate(lst, 1):
            fused[doc_id] = fused.get(doc_id, 0.0) + 1.0 / (k + rank)
    return fused


# หลักสูตร 2569 มีแต่ตารางรายวิชา ไม่มีเอกสารบรรยาย (chunks ไม่มีชิ้นไหนผูกกับ 2569)
# กรองแค่ 2569 จึงเหลือแต่หน้าเว็บทั่วไป เอกสารอาชีพ/ฝึกงานของ ป.ตรีหายหมด (R2 ในรายงานรีวิว)
# → ค้นรวมฉบับก่อนหน้าของหลักสูตรเดียวกันด้วย
DOC_FALLBACK = {
    "iot_bachelor_2569": ["iot_bachelor_2565"],
    "dual_degree_2569": ["dual_degree_2566"],
}


def search(query: str, top_k: int = 5, program_id: str | None = None,
           doc_type: str | None = None) -> list[dict]:
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        # กรองหลักสูตรทำหลังดึงผล ถ้าดึงแค่ 20 แล้วกรอง อาจเหลือไม่กี่ชิ้นเพราะ 20 อันดับแรก
        # เป็นของหลักสูตรอื่นหมด จึงดึงเผื่อมากขึ้นเมื่อมีตัวกรอง (เวกเตอร์มีแค่ 760 ชิ้น ไม่ช้า)
        pool = POOL * 4 if (program_id or doc_type) else POOL
        dense = dense_search(query, pool)
        lexical = lexical_search(con, query, pool)
        fused = rrf(dense, lexical)
        if not fused:
            return []

        ids = list(fused)
        marks = ",".join("?" * len(ids))
        sql = f"SELECT * FROM chunks WHERE id IN ({marks})"
        params: list = list(ids)
        if program_id:
            # กรองก่อนจัดอันดับ กันเอกสารหลักสูตรอื่นมาปน
            pids = [program_id] + DOC_FALLBACK.get(program_id, [])
            sql += f" AND (program_id IN ({','.join('?' * len(pids))}) OR program_id IS NULL)"
            params.extend(pids)
        if doc_type:
            sql += " AND doc_type = ?"
            params.append(doc_type)

        rows = {r["id"]: dict(r) for r in con.execute(sql, params)}
        d_rank = {i: r for r, (i, _) in enumerate(dense, 1)}
        l_rank = {i: r for r, (i, _) in enumerate(lexical, 1)}

        out = []
        for doc_id in sorted(rows, key=lambda i: -fused[i])[:top_k]:
            rec = rows[doc_id]
            rec["score"] = round(fused[doc_id], 5)
            rec["dense_rank"] = d_rank.get(doc_id)
            rec["lexical_rank"] = l_rank.get(doc_id)
            out.append(rec)
        return out
    finally:
        con.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--program")
    ap.add_argument("--doc-type")
    args = ap.parse_args()

    hits = search(args.query, args.top, args.program, args.doc_type)
    print(f"\nคำถาม: {args.query}")
    print("═" * 70)
    if not hits:
        print("ไม่พบผลลัพธ์")
        return
    for i, h in enumerate(hits, 1):
        where = h["url"] or h["source_label"]
        rank_note = f"dense#{h['dense_rank'] or '-'} lex#{h['lexical_rank'] or '-'}"
        print(f"\n[{i}] score {h['score']:.4f}  ({rank_note})")
        print(f"    {where}")
        body = " ".join(h["content"].split())
        print(f"    {body[:220]}...")


if __name__ == "__main__":
    main()

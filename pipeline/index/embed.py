"""
แปลง chunk เป็นเวกเตอร์ด้วยโมเดลโลคอล — ไม่ใช้โควตา API

รองรับการสลับโมเดล เพราะเครื่องที่ RAM น้อยอาจโหลด BGE-M3 ไม่ไหว
    --model BAAI/bge-m3                    1024 มิติ · ~2.3 GB · คุณภาพไทยดีสุด
    --model intfloat/multilingual-e5-base   768 มิติ · ~1.1 GB · ทางเลือกเมื่อ RAM จำกัด
    --model intfloat/multilingual-e5-small  384 มิติ · ~0.5 GB · ทางเลือกสุดท้าย

ใช้:
    python -m pipeline.index.embed --test        ลอง 20 chunk วัดเวลาและหน่วยความจำก่อน
    python -m pipeline.index.embed               ทำทั้งหมด
ผล : store/embeddings.npz  (เวกเตอร์ + id เรียงตรงกัน)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "store"
CHUNKS = STORE / "chunks.json"
OUT_PATH = STORE / "embeddings.npz"

DEFAULT_MODEL = "BAAI/bge-m3"
# e5 ต้องเติมคำนำหน้าถึงจะได้คุณภาพตามที่โมเดลออกแบบไว้ ส่วน bge-m3 ไม่ต้อง
E5_PASSAGE_PREFIX = "passage: "


def mem_gb() -> float:
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1e9
    except Exception:  # noqa: BLE001
        return -1.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--test", action="store_true", help="ลองแค่ 20 chunk เพื่อวัดก่อน")
    ap.add_argument("--batch", type=int, default=8)
    args = ap.parse_args()

    if not CHUNKS.exists():
        raise SystemExit("ยังไม่มี store/chunks.json — รัน python -m pipeline.index.chunker ก่อน")

    chunks = json.loads(CHUNKS.read_text(encoding="utf-8"))["chunks"]
    if args.test:
        chunks = chunks[:20]

    texts = [c["embed_text"] for c in chunks]
    if "e5" in args.model.lower():
        texts = [E5_PASSAGE_PREFIX + t for t in texts]

    print(f"\nโมเดล: {args.model}")
    print(f"chunk ที่จะทำ: {len(texts)}  (batch {args.batch})")
    print(f"หน่วยความจำก่อนโหลดโมเดล: {mem_gb():.2f} GB")

    from sentence_transformers import SentenceTransformer
    t0 = time.time()
    try:
        model = SentenceTransformer(args.model, device="cpu")
    except Exception as exc:  # noqa: BLE001
        print(f"\n❌ โหลดโมเดลไม่สำเร็จ: {str(exc)[:200]}")
        print("   ถ้าเป็นเพราะหน่วยความจำไม่พอ ลองรุ่นเล็กลง:")
        print("   python -m pipeline.index.embed --model intfloat/multilingual-e5-base")
        raise SystemExit(1)

    load_s = time.time() - t0
    print(f"โหลดโมเดลเสร็จใน {load_s:.0f} วินาที · หน่วยความจำตอนนี้ {mem_gb():.2f} GB")

    t0 = time.time()
    vecs = model.encode(
        texts, batch_size=args.batch, normalize_embeddings=True,
        show_progress_bar=True, convert_to_numpy=True,
    ).astype(np.float32)
    took = time.time() - t0

    per = took / max(len(texts), 1)
    print(f"\nembed เสร็จใน {took:.0f} วินาที ({per:.2f} วิ/chunk) · มิติ {vecs.shape[1]}")
    print(f"หน่วยความจำสูงสุดที่ใช้: {mem_gb():.2f} GB")

    if args.test:
        total = json.loads(CHUNKS.read_text(encoding="utf-8"))["count"]
        print(f"\nประเมินของจริง {total} chunk ≈ {per * total / 60:.1f} นาที")
        print("ถ้ารับได้ ให้รันคำสั่งเดิมโดยไม่ใส่ --test")
        return

    np.savez_compressed(
        OUT_PATH,
        vectors=vecs,
        ids=np.array([c["id"] for c in chunks]),
        model=np.array([args.model]),
    )
    print(f"\nบันทึกที่ {OUT_PATH.relative_to(ROOT)} "
          f"({OUT_PATH.stat().st_size/1024/1024:.1f} MB)")


if __name__ == "__main__":
    main()

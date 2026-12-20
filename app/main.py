"""
เซิร์ฟเวอร์เดโม — FastAPI + หน้าเว็บแชต

จุดสำคัญ:
  * โหลดโมเดล embedding ครั้งเดียวตอนสตาร์ท ไม่ใช่ทุกคำถาม
    ตอนทดสอบผ่าน command line เสียเวลาโหลด ~10 วินาทีทุกครั้ง ที่นี่เหลือ ~0.3 วินาที
  * เก็บสถานะบทสนทนาแยกตามห้อง ทำให้ถามต่อเนื่องได้
  * เสิร์ฟรูปอาจารย์และแผนการเรียนจาก data source/ ให้บอตแนบกลับได้

ใช้: python -m app.main   แล้วเปิด http://localhost:8000
"""
from __future__ import annotations

import os
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data source"
WEB_DIR = ROOT / "app" / "web"
FRONTEND_DIR = ROOT / "Frontend" / "dist"

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """โหลดโมเดลและดัชนีตอนสตาร์ท ผู้ใช้คนแรกจะได้ไม่ต้องรอ
    (ใช้ lifespan แทน @app.on_event("startup") ที่ FastAPI เลิกแนะนำแล้ว)"""
    print("กำลังโหลดโมเดลค้นหา...")
    from app.retrieve.hybrid import _load
    _load()
    # เวกเตอร์ชื่อวิชา (ครั้งแรกหลัง build ใหม่ใช้ ~10-20 วิ แล้วเก็บแคชที่ store/course_names.npz)
    from app.retrieve.course_match import warm
    warm()
    # สร้าง client ของ Gemini ไว้ก่อน คำถามแรกจะได้ไม่เสียเวลาเปิดการเชื่อมต่อ
    from app.llm import answer_client, fast_client
    fast_client()
    answer_client()
    # ข้อมูลรับสมัครสดจาก mytcas — ดึงเบื้องหลัง ไม่ให้เซิร์ฟเวอร์รอ (mytcas ล่มก็ยังสตาร์ทได้)
    import threading
    from app.retrieve.mytcas import start_background_refresh
    threading.Thread(target=start_background_refresh, daemon=True).start()
    # วันเปิด-ปิดรับสมัคร/ค่าสมัคร จากระบบรับสมัคร สจล. — ดึงวันละครั้ง
    from app.retrieve.kmitl_admission import start_background_refresh as admission_refresh
    threading.Thread(target=admission_refresh, daemon=True).start()
    print("พร้อมใช้งานที่ http://localhost:%s" % os.getenv("PORT", "8000"))
    yield


app = FastAPI(title="IoTE Chatbot", lifespan=lifespan,
              description="API แชตบอตภาควิชา IoTE สจล. — ดูวิธีเรียกใน DEPLOY.md หรือ /docs")

# ให้เว็บหน้าบ้านที่อยู่คนละโดเมนเรียก API ได้ (เช่น เพื่อนทำหน้าเว็บแยกด้วย React)
# ตั้งใน .env: ALLOWED_ORIGINS=https://a.com,https://b.com  หรือ * ให้ทุกที่เรียกได้
_origins = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
if _origins:
    from fastapi.middleware.cors import CORSMiddleware
    app.add_middleware(CORSMiddleware, allow_origins=_origins,
                       allow_methods=["GET", "POST"], allow_headers=["*"])


class AskIn(BaseModel):
    message: str
    session_id: str | None = None


# คำถามจริงยาวไม่เกินไม่กี่ร้อยตัวอักษร — กันคนวางข้อความยาวเป็นหน้า ๆ จนเปลือง token/โควตา Gemini
MAX_MESSAGE_CHARS = int(os.getenv("MAX_MESSAGE_CHARS", "1000"))


def read_input(body: AskIn) -> tuple[str, str]:
    """ตรวจข้อความและห้องสนทนาก่อนส่งเข้าระบบ — คืน (ข้อความ, session_id)"""
    text = (body.message or "").strip()
    if not text:
        raise HTTPException(400, "ข้อความว่าง")
    if len(text) > MAX_MESSAGE_CHARS:
        raise HTTPException(400, f"คำถามยาวเกินไป (สูงสุด {MAX_MESSAGE_CHARS} ตัวอักษร)")
    sid = (body.session_id or "")[:64] or uuid.uuid4().hex[:12]
    return text, sid


@app.post("/api/ask")
def api_ask(body: AskIn) -> dict:
    from app.agent.pipeline import ask
    from app.agent.state import STORE

    text, sid = read_input(body)
    state = STORE.get(sid)

    state.add("user", text)
    result = ask(text, use_rerank=True, state=state)
    state.add("assistant", result["text"])

    for img in result.get("images", []):
        img["url"] = "/media/" + img["path"].replace("data source/", "", 1)

    result["session_id"] = sid
    result["state"] = state.snapshot()
    return result


@app.post("/api/ask/stream")
def api_ask_stream(body: AskIn):
    """
    ส่งคำตอบแบบ Server-Sent Events

    แต่ละบรรทัดเป็น JSON หนึ่งก้อน ฝั่งเว็บอ่านแล้วต่อข้อความไปเรื่อย ๆ
    ใช้ SSE แทน WebSocket เพราะทิศทางเดียวก็พอ และผ่าน proxy ได้ง่ายกว่า
    """
    import json as _json

    from fastapi.responses import StreamingResponse

    from app.agent.state import STORE
    from app.gen.stream import ask_stream

    text, sid = read_input(body)
    state = STORE.get(sid)
    state.add("user", text)

    def events():
        yield f"data: {_json.dumps({'type': 'session', 'session_id': sid}, ensure_ascii=False)}\n\n"
        answer_parts: list[str] = []
        try:
            for ev in ask_stream(text, state=state, use_rerank=True):
                if ev["type"] == "delta":
                    answer_parts.append(ev["text"])
                elif ev["type"] == "reset":
                    answer_parts.clear()  # โมเดลล้มกลางทาง กำลังเขียนใหม่ — ไม่จำข้อความครึ่งเดียวลงประวัติ
                if ev["type"] == "done":
                    for img in ev.get("images", []):
                        img["url"] = "/media/" + img["path"].replace("data source/", "", 1)
                    ev["state"] = state.snapshot()
                yield f"data: {_json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as exc:  # noqa: BLE001
            yield ("data: " + _json.dumps(
                {"type": "error", "text": str(exc)[:200]}, ensure_ascii=False) + "\n\n")
        finally:
            state.add("assistant", "".join(answer_parts))
            yield "data: {\"type\": \"end\"}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


@app.post("/api/reset")
def api_reset(body: AskIn) -> dict:
    from app.agent.state import STORE
    if body.session_id:
        STORE.reset(body.session_id)
    return {"ok": True}


@app.get("/api/health")
def health() -> dict:
    import sqlite3
    from app.agent.state import STORE
    db = ROOT / "store" / "iote.db"
    from app.retrieve.mytcas import status as mytcas_status
    from app.retrieve.kmitl_admission import status as admission_status
    out = {"ok": db.exists(), "sessions": STORE.stats(), "mytcas": mytcas_status(),
           "kmitl_admission": admission_status()}
    if db.exists():
        con = sqlite3.connect(db)
        try:
            out["counts"] = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                             for t in ("programs", "courses", "people", "chunks")}
        finally:
            con.close()
    return out


@app.get("/media/{path:path}")
def media(path: str) -> FileResponse:
    """เสิร์ฟรูปจาก data source/ — กันการไต่ path ออกนอกโฟลเดอร์"""
    target = (DATA_DIR / path).resolve()
    if not str(target).startswith(str(DATA_DIR.resolve())) or not target.is_file():
        raise HTTPException(404, "ไม่พบไฟล์")
    return FileResponse(target)


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    """
    ห้ามเบราว์เซอร์ cache หน้านี้ — ตอนพัฒนาแก้ index.html บ่อย
    ถ้าปล่อยให้ cache ผู้ใช้จะเห็นหน้าเก่าค้างอยู่แล้วนึกว่าระบบพัง
    """
    page = FRONTEND_DIR / "index.html"
    if not page.exists():
        return HTMLResponse("<h1>Frontend not built</h1><p>Run npm ci and npm run build in Frontend.</p>", status_code=503)
    return HTMLResponse(page.read_text(encoding="utf-8"), headers={
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "Pragma": "no-cache",
    })


if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets", check_dir=False), name="frontend-assets")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"),
                port=int(os.getenv("PORT", "8000")), log_level="info")

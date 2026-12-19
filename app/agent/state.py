"""
สถานะบทสนทนา — ชั้นที่สองของการรับมือคำถามต่อเนื่อง

เปเปอร์ MTRAG ชี้ว่าแม้ RAG ที่แข็งก็ยังแย่ลงในเทิร์นหลัง ๆ
การให้ LLM เขียนคำถามใหม่อย่างเดียวยังไม่พอ เพราะมันต้องเดาจากข้อความล้วน ๆ
จึงเก็บ "สิ่งที่กำลังคุยอยู่" ไว้เป็นตัวแปรชัดเจนควบคู่กันไป

ผลคือถามว่า "แล้วเทอม 2 ล่ะ" ระบบรู้ทันทีว่ายังอยู่หลักสูตรเดิม แผนเดิม
โดยไม่ต้องหวังว่าการเขียนคำถามใหม่จะถูกทุกครั้ง และเวลามีปัญหาก็ไล่ดูได้ว่าสถานะเพี้ยนตรงไหน
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field


MAX_TURNS = 12          # เก็บประวัติเท่าที่จำเป็น ยาวกว่านี้ไม่ได้ช่วยและเปลือง token
SESSION_TTL = 60 * 60   # ห้องที่เงียบเกินหนึ่งชั่วโมงถือว่าจบบทสนทนา


@dataclass
class ConversationState:
    session_id: str
    turns: list[dict] = field(default_factory=list)      # {"role","text"}
    active_program: str | None = None
    active_plan: str | None = None
    active_semester: str | None = None
    active_person: str | None = None
    # ถามกลับ: คำถามเดิมที่พักไว้รอผู้ใช้เลือก + ตัวเลือก {ข้อความปุ่ม: program_id}
    pending_clarify: dict | None = None
    last_was_clarify: bool = False
    last_seen: float = field(default_factory=time.time)

    def history(self) -> list[dict]:
        return self.turns[-MAX_TURNS:]

    def add(self, role: str, text: str) -> None:
        self.turns.append({"role": role, "text": text})
        # ใช้แค่ MAX_TURNS ล่าสุด — ตัดของเก่าทิ้ง ห้องที่คุยยาว ๆ จะได้ไม่กิน RAM ขึ้นเรื่อย ๆ
        if len(self.turns) > MAX_TURNS * 2:
            del self.turns[:-MAX_TURNS]
        self.last_seen = time.time()

    def remember(self, analysis: dict) -> None:
        """
        อัปเดตสถานะจากผลวิเคราะห์คำถาม — เก็บเฉพาะค่าที่ระบุมาจริง
        ถ้าเทิร์นนี้ไม่ได้พูดถึงหลักสูตร ให้คงของเดิมไว้ ไม่ใช่ล้างทิ้ง
        """
        progs = analysis.get("program_filter") or []
        if progs:
            self.active_program = progs[0]
        ent = analysis.get("entities") or {}
        if ent.get("plan"):
            self.active_plan = ent["plan"]
        if ent.get("semester"):
            self.active_semester = ent["semester"]
        names = ent.get("person_names") or []
        if names:
            self.active_person = names[0]
        self.last_seen = time.time()

    def fill_gaps(self, analysis: dict) -> dict:
        """
        เติมค่าที่คำถามใหม่ไม่ได้ระบุ จากสิ่งที่กำลังคุยกันอยู่
        เช่น "เทอม 2 ล่ะ" ไม่ได้บอกหลักสูตร แต่เทิร์นก่อนคุยเรื่อง 2569 อยู่
        """
        ent = analysis.setdefault("entities", {})
        used: list[str] = []

        from app.router.fastpath import PEOPLE_LIST_RE
        is_people = analysis.get("intent") == "people"
        asks_roster = bool(PEOPLE_LIST_RE.search(analysis.get("standalone_query") or ""))

        # อาจารย์ไม่ได้ผูกกับหลักสูตรใดหลักสูตรหนึ่งในทะเบียน ถ้าเติมหลักสูตรเก่าเข้ามา
        # จะได้ข้อมูลหลักสูตรแทนข้อมูลอาจารย์
        # all_programs = คำถามเทียบหลักสูตร ต้องเห็นทุกฝั่ง ห้ามเหลือแค่หลักสูตรที่คุยค้างอยู่
        if not analysis.get("program_filter") and self.active_program and not is_people \
                and not analysis.get("all_programs"):
            analysis["program_filter"] = [self.active_program]
            used.append(f"หลักสูตร {self.active_program}")
        if not ent.get("plan") and self.active_plan and ent.get("semester"):
            ent["plan"] = self.active_plan
            used.append(f"แผน {self.active_plan}")
        # "มีใครบ้าง" คือถามทั้งภาค ไม่ใช่ถามต่อเรื่องอาจารย์คนล่าสุด
        if not ent.get("person_names") and self.active_person and is_people \
                and not asks_roster:
            ent["person_names"] = [self.active_person]
            used.append(f"อาจารย์ {self.active_person}")

        if used:
            analysis["state_filled"] = used
        return analysis

    def snapshot(self) -> dict:
        return {"session_id": self.session_id, "turns": len(self.turns),
                "active_program": self.active_program, "active_plan": self.active_plan,
                "active_semester": self.active_semester, "active_person": self.active_person}


class SessionStore:
    """เก็บสถานะในหน่วยความจำ พอสำหรับเดโมและเซิร์ฟเวอร์ตัวเดียว"""

    def __init__(self) -> None:
        self._rooms: dict[str, ConversationState] = {}
        # FastAPI รันแต่ละคำขอในเธรดแยก — ไล่ลบห้องเก่าขณะที่อีกเธรดเพิ่มห้องใหม่
        # จะล้มด้วย "dictionary changed size during iteration" จึงต้องล็อก
        self._lock = threading.Lock()

    def get(self, session_id: str) -> ConversationState:
        with self._lock:
            self._sweep()
            room = self._rooms.get(session_id)
            if room is None:
                room = ConversationState(session_id=session_id)
                self._rooms[session_id] = room
            return room

    def reset(self, session_id: str) -> None:
        with self._lock:
            self._rooms.pop(session_id, None)

    def _sweep(self) -> None:
        now = time.time()
        dead = [k for k, v in self._rooms.items() if now - v.last_seen > SESSION_TTL]
        for k in dead:
            self._rooms.pop(k, None)

    def stats(self) -> dict:
        with self._lock:
            rooms = list(self._rooms.values())
        return {"sessions": len(rooms), "turns_total": sum(len(r.turns) for r in rooms)}


STORE = SessionStore()

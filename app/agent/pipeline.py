"""
ท่อตอบคำถามฉบับเต็ม — มี router นำทาง (เฟส 3)

ต่างจาก app/gen/answer.py ซึ่งเป็น baseline ที่บังคับทุกคำถามวิ่งเส้น VECTOR
ไฟล์นั้นเก็บไว้เพื่อวัดเทียบว่า router ช่วยจริงแค่ไหน ไม่ใช่แค่เชื่อว่าช่วย

    คำถาม → router → ┬ NO_RETRIEVAL : ตอบเลย ไม่ค้นอะไร
                     ├ SQL          : query ตาราง คำตอบตายตัว ไม่มีทางมั่ว
                     ├ VECTOR       : ค้นผสม → จัดอันดับใหม่ → เรียบเรียง
                     ├ MULTI        : แตกเป็นหลายคำถาม ค้นแยก แล้วสังเคราะห์
                     └ LIVE_WEB     : ข้อมูลเปลี่ยนทุกปี บอกช่องทางที่เชื่อถือได้แทนการเดา

ใช้: python -m app.agent.pipeline "คำถาม"
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "store" / "iote.db"

ADMISSION_LINKS = (
    "https://www.iote.kmitl.ac.th/admission/ · https://new.reg.kmitl.ac.th · https://mytcas.com")

SMALLTALK = (
    "สวัสดีครับ ผมเป็นผู้ช่วยตอบคำถามของภาควิชาวิศวกรรมไอโอทีและสารสนเทศ สจล.\n\n"
    "ถามได้เลยครับ เช่น\n"
    "  • หลักสูตรเรียนอะไรบ้าง กี่หน่วยกิต\n"
    "  • วิชา 01236611 คือวิชาอะไร\n"
    "  • จบไปทำงานอะไรได้\n"
    "  • อาจารย์ในภาควิชามีใครบ้าง\n"
    "  • หลักสูตรควบ 2 ปริญญาต่างจากปกติยังไง")


GREET_AGAIN = "สวัสดีอีกครั้งครับ 😊 มีอะไรอยากถามเรื่องหลักสูตร รายวิชา หรืออาจารย์ต่อไหมครับ"

SMALLTALK_SYSTEM = (
    "คุณคือ NongAuanIoT ผู้ช่วยของภาควิชาวิศวกรรมระบบไอโอทีและสารสนเทศ สจล. เป็นผู้ชาย ลงท้าย \"ครับ\"\n"
    "ข้อความล่าสุดไม่ใช่คำถามเรื่องข้อมูลภาควิชา ให้ตอบสั้น 1-2 ประโยค เป็นกันเอง ดูจากประวัติการคุยด้วย\n"
    "- ทักทาย/ขอบคุณ/คุยเล่น: ตอบรับสั้น ๆ ถ้าทักทายกันไปแล้วไม่ต้องแนะนำตัวซ้ำ\n"
    "- คำหยาบหรือด่า: ห้ามด่ากลับ ห้ามสั่งสอน ไม่ต้องขอโทษยืดยาว ตอบสุภาพสั้น ๆ "
    "แล้วชวนกลับมาถามเรื่องภาควิชา\n"
    "- คำถามนอกเรื่องหรือเรื่องที่ไม่มีทางรู้ (เช่น เรื่องส่วนตัวหรือรูปร่างหน้าตาของอาจารย์): "
    "บอกตรง ๆ ว่าไม่มีข้อมูลเรื่องนี้ ขำได้นิดหน่อยแต่ห้ามล้อเลียนบุคคล แล้วบอกว่าถามอะไรได้บ้าง\n"
    "- ห้ามแต่งข้อมูลใด ๆ เกี่ยวกับภาควิชา หลักสูตร หรืออาจารย์\n"
    "- ห้ามบอกตัวเลขใด ๆ เด็ดขาด เช่น ค่าเทอม จำนวนรับ คะแนน หน่วยกิต เงินเดือน "
    "แม้จะเป็นตัวเลขประมาณหรือ \"โดยทั่วไป\" — ถ้าถูกถามเรื่องพวกนี้ ให้บอกว่าต้องเช็กข้อมูลก่อน "
    "และชวนให้ถามใหม่แบบเจาะจง หรือติดต่อ iote@kmitl.ac.th\n")


def smalltalk_plan(analysis: dict, state=None) -> tuple[str | None, str]:
    """
    เส้น NO_RETRIEVAL ตอบยังไง — คืน (ข้อความสำเร็จรูป หรือ None ถ้าต้องให้ LLM ตอบ, บริบทให้ LLM)

    ทักทายที่จับได้ด้วยกฎ: ครั้งแรกแนะนำตัวเต็ม ครั้งถัดไปตอบสั้น ไม่เรียก API
    ที่เหลือ (ด่า ถามนอกเรื่อง คุยเล่น) ต้องให้ LLM ตอบ เพราะข้อความสำเร็จรูปตอบไม่เข้ากับสถานการณ์
    """
    turns = state.history() if state is not None else []
    # turns รวมข้อความล่าสุดของผู้ใช้ไว้แล้ว ถ้ามีมากกว่านั้นแปลว่าเคยคุยกันมาก่อน
    talked_before = len(turns) > 1
    if (analysis.get("decided_by") or "").startswith("fastpath:ทักทาย"):
        said = (analysis.get("standalone_query") or "").lower()
        if re.match(r"\s*(ขอบคุณ|ขอบใจ|thank)", said):
            return "ยินดีครับ 😊 มีอะไรสงสัยเพิ่มถามได้ตลอดเลยนะครับ", ""
        if re.match(r"\s*(บาย|bye)", said):
            return "แล้วคุยกันใหม่นะครับ 👋", ""
        return (GREET_AGAIN if talked_before else SMALLTALK), ""
    convo = "\n".join(f"{'ผู้ใช้' if t['role'] == 'user' else 'บอต'}: {t['text'][:150]}"
                      for t in turns[-7:-1])
    return None, ("ประวัติการคุยล่าสุด:\n" + convo) if convo else "(เพิ่งเริ่มคุย)"


# ค่าพิเศษของ entities.semester แปลว่าขอแผนการเรียนทุกภาคเรียน
FULL_PLAN = "ALL"


def _semester_block(pid: str, sem: str, info: dict, want: str | None) -> str:
    """
    รายวิชาของภาคเรียนเดียวเป็นข้อความ
    ถ้าเทอมนั้นมีหลายแผนการเรียน ต้องแยกรายงานทีละแผน ไม่งั้นได้ตัวเลขที่รวมสองแผนเข้าด้วยกัน
    แต่ถ้าทุกวิชาในเทอมเป็นของทุกแผน (plan ว่าง) แสดงครั้งเดียว ไม่ต้องซ้ำทีละแผน
    """
    from app.retrieve.sql_lookup import semester_plan

    if want:
        wanted_plans = [want]
    else:
        split = any(c.get("plan") for c in semester_plan(pid, sem, None)["courses"])
        wanted_plans = (info["plans"] or [None]) if split else [None]
    blocks = []
    for pl in wanted_plans:
        key = None if pl is None else pl.split(":")[-1].strip()
        plan = semester_plan(pid, sem, key)
        if not plan["courses"]:
            continue
        lines = [f"    {c['code']} {c['name_en'] or c['name_th']} {c['credits']} หน่วยกิต"
                 + (f" [เลือก 1 ใน {c['choice_group']}]" if c["choice_group"] else "")
                 for c in plan["courses"]]
        label = f"แผน {key}" if key else "ทุกแผน"
        blocks.append(f"  {label} — รวม {plan['credits']} หน่วยกิต"
                      + (" (วิชาในกลุ่มตัวเลือกนับครั้งเดียว เพราะเลือกเรียนอย่างใดอย่างหนึ่ง)"
                         if plan["choice_groups"] else "")
                      + "\n" + "\n".join(lines))
    return f"ภาคเรียน {sem}\n" + "\n\n".join(blocks) if blocks else ""


# ── แปลงผล SQL เป็นข้อความให้ LLM อ่าน ──────────────────────────────
def facts_context(progs: list[str], topics: list[str]) -> tuple[str, list[dict]]:
    """
    ข้อเท็จจริงจากตาราง program_facts จัดกลุ่มตามหลักสูตร
    ไม่ระบุหลักสูตร = แสดงทุกหลักสูตร (ตารางเล็ก ตอบครบดีกว่าถามกลับ เช่น ค่าเทอมมีแค่ 2 ตัวเลข)
    """
    from app.retrieve.mytcas import PROGRAMS as LIVE_PROGRAMS
    from app.retrieve.mytcas import live_context
    from app.retrieve.sql_lookup import FACTS_AS_OF, _fact_family
    from app.retrieve.sql_lookup import program_facts as lookup_facts

    # ค่าเทอม/จำนวนรับ/เกณฑ์คะแนน ของหลักสูตรที่รับผ่าน TCAS → ใช้ข้อมูลสดจาก mytcas
    live, lsrc, covered = "", [], set()
    if not topics or LIVE_TOPICS & set(topics):
        fams = [_fact_family(p) for p in progs]
        want = [f for f in fams if f in LIVE_PROGRAMS] if fams else None
        if want is None or want:            # ถามแต่ต่อเนื่อง/ป.เอก (ไม่ได้รับผ่าน TCAS) ไม่ต้องดึง
            live, lsrc = live_context(want)
            covered = set(want or LIVE_PROGRAMS) if live else set()
            if not live:
                # ยังไม่เคยดึงสำเร็จและเน็ตล่ม — ตอบจากเว็บภาคได้ แต่ต้องบอกผู้ถามและให้ลิงก์ไปเช็กเอง
                # (เดิมตอบ Portfolio "35 คน" จากเว็บภาคเฉย ๆ เหมือนเป็นตัวเลขล่าสุด)
                live = (f"### {LIVE_FAIL_HEAD}\n"
                        "ต้องบอกผู้ถามในประโยคแรกว่าตอนนี้ดึงข้อมูลรับสมัครล่าสุดจาก mytcas ไม่ได้ "
                        "ตัวเลขด้านล่างมาจากเว็บ/เอกสารภาควิชาซึ่งอาจเก่ากว่า "
                        "และให้ลิงก์ https://course.mytcas.com ให้ผู้ถามเช็กข้อมูลล่าสุดเอง")

    # วันเปิด-ปิดรับสมัคร ค่าสมัคร ประกาศ PDF ของแต่ละโครงการ → ระบบรับสมัคร สจล. (mytcas ไม่มีวันที่)
    # ครอบคลุมหลักสูตรต่อเนื่องที่รับตรงไม่ผ่าน TCAS ด้วย
    if "dates" in (topics or []):
        from app.retrieve.kmitl_admission import live_context as admission_context
        adm, asrc = admission_context([_fact_family(p) for p in progs] or None)
        if adm:
            live, lsrc = (live + "\n\n" + adm if live else adm), lsrc + asrc
            if set(topics) <= {"dates"}:
                # ถามแต่วันสมัคร — ตาราง facts มีแค่ "เปิดรับ/ช่องทางสมัคร" จากเว็บภาค (เก่ากว่า)
                # ถ้าแนบไป LLM จะคัดวงเล็บ "ข้อมูลเว็บภาควิชาเก็บเมื่อ 6 ก.ย." มาต่อท้ายคำตอบเรื่องวันสมัคร
                return live, lsrc

    rows = lookup_facts(progs, topics) or lookup_facts(None, topics)   # หลักสูตรที่ถามไม่มีข้อมูล → แสดงทั้งหมด
    # ตัวเลขเดียวกันจากเว็บภาค (เก่ากว่า เช่น Portfolio 35/75) ตัดทิ้ง กัน LLM สับสน
    rows = [r for r in rows if not (_fact_family(r["program_id"]) in covered
                                    and r["key"].startswith(LIVE_FACT_KEYS))]
    if not rows:
        return live, lsrc
    groups: dict[str, list[str]] = {}
    for r in rows:
        name = "ภาควิชาวิศวกรรมไอโอทีและสารสนเทศ (ข้อมูลรวมของภาควิชา)" if r["program_id"] == "dept" \
            else (r["program_name"] or r["program_id"])
        val = r["value"] if r["value"] is not None else "ไม่มีข้อมูลในระบบ"
        groups.setdefault(name, []).append(
            f"  - {r['key']}: {val}" + (f"\n    หมายเหตุที่ต้องบอกผู้ถาม (เรียบเรียงเป็นคำพูดเอง): {r['note']}" if r["note"] else "")
            + f"\n    ที่มา: {r['source']}")
    text = (f"### ข้อเท็จจริงจากเว็บ/เอกสารภาควิชา (ไม่ใช่ข้อมูลสด · {FACTS_AS_OF})\n"
            # LLM ชอบย่อเป็น "ข้อมูล ณ วันที่ 14 ธ.ค. 2569" ซึ่งผิด — 14 ธ.ค. คือวันตรวจทาน ไม่ใช่วันที่ข้อมูล
            "ถ้าตอบตัวเลขจากส่วนนี้ ให้บอกที่มาโดยคัดลอกข้อความในวงเล็บนี้ตรง ๆ ทั้งประโยค ห้ามย่อหรือเรียบเรียงใหม่: "
            f"({FACTS_AS_OF}) — ห้ามเขียนว่า \"ข้อมูล ณ วันที่ 14 ธ.ค.\" เพราะ 14 ธ.ค. เป็นวันตรวจทาน ไม่ใช่วันที่ของข้อมูล\n"
            + "\n\n".join(f"{k}\n" + "\n".join(v) for k, v in groups.items()))
    srcs = [{"where": f"ตารางข้อเท็จจริงหลักสูตร ({FACTS_AS_OF})",
             "detail": ", ".join(sorted({r["source"] for r in rows if r["source"] != "-"}))[:200],
             "verified": True}]
    if live:
        return live + "\n\n" + text, lsrc + srcs
    return text, srcs


LIVE_TOPICS = {"fee", "admission", "dates"}
LIVE_FACT_KEYS = ("ค่าธรรมเนียม", "จำนวนรับ", "เกณฑ์คะแนน", "เปิดรับ")
LIVE_MARK = "ข้อมูลรับสมัครสดจาก mytcas"
# หัวบล็อกตอนดึง mytcas ไม่ได้และไม่มีแคช — ยังมี LIVE_MARK อยู่ (ให้เส้นรับสมัครแนบตาราง facts ต่อได้)
# แต่ห้ามใส่ LIVE_RULE เพราะกฎนั้นสั่งให้บอก "TCAS ปีไหน ดึงเมื่อไร" ซึ่งไม่มี และขัดกับคำสั่งให้บอกว่าดึงไม่ได้
LIVE_FAIL_HEAD = f"{LIVE_MARK}: ดึงไม่สำเร็จในขณะนี้"
LIVE_RULE = ("9. บริบทมีข้อมูลรับสมัครสดจาก mytcas — ประโยคแรกต้องบอกว่าเป็นข้อมูล TCAS ปีไหน "
             "(ปีการศึกษาอะไร) ดึงเมื่อวันที่เท่าไร และปิดท้ายด้วยลิงก์หลักสูตรใน mytcas "
             "ตัวเลขจากเอกสาร/เว็บภาควิชาที่ขัดกับข้อมูลสด ห้ามนำมาตอบ "
             # โมเดลสำรองเคยให้แต่ตารางรายโครงการ ไม่บอกยอด 80 — ผู้ถามบวกเองได้ 230 (held-out X09)
             "ถ้าถามจำนวนรับ ต้องบอกตัวเลข \"รับรวม\" ของรอบก่อนเสมอ "
             "และถ้าแจกแจงรายโครงการต้องเขียนกำกับโครงการที่รับร่วมกันด้วย\n")


ADM_RULE = ("9.1 บริบทมีวันรับสมัครสดจากระบบรับสมัคร สจล. — ถ้าถามวันสมัคร/ปิดรับ/ค่าสมัคร/ยังสมัครทันไหม "
            "ให้บอกสถานะในวงเล็บ [ ] ตามที่เขียนไว้ (เปิดอยู่ เหลือกี่วัน / ปิดแล้ว / ยังไม่เปิด) ห้ามคำนวณวันเอง "
            "บอกช่วงวันสมัคร ค่าสมัคร ลิงก์ประกาศ PDF ของโครงการนั้น และวันที่ดึงข้อมูล "
            "ถ้าไม่มีโครงการที่เปิดรับอยู่ ต้องบอกตรง ๆ ห้ามเดา\n")


def has_live(ctx: str) -> bool:
    """บริบทมีข้อมูลสด (mytcas หรือระบบรับสมัคร สจล.) — ใช้เลือกเส้นตอบข้อมูลสดแทนข้อความ "ยังไม่ได้ต่อข้อมูลสด" """
    from app.retrieve.kmitl_admission import MARK as ADM_MARK
    ctx = ctx or ""
    return LIVE_MARK in ctx or ADM_MARK in ctx


def live_rule_for(ctx: str) -> str:
    """กฎเรื่องวันที่ — ใส่ทุกครั้งที่บริบทมีข้อมูลสด ไม่ว่ามาจากเส้นไหน"""
    from app.retrieve.kmitl_admission import MARK as ADM_MARK
    ctx = ctx or ""
    return ((LIVE_RULE if LIVE_MARK in ctx and LIVE_FAIL_HEAD not in ctx else "")
            + (ADM_RULE if ADM_MARK in ctx else ""))


SCIENCE_NOTE = ("สังกัด: อาจารย์สายวิทยาศาสตร์ (ภาควิชาฟิสิกส์) สอนให้หลักสูตรควบ 2 ปริญญา "
                "IoT + ฟิสิกส์อุตสาหกรรม ไม่ใช่อาจารย์สายวิศวกรรมของหลักสูตร IoT ปกติ — บอกผู้ใช้สั้น ๆ ด้วย")
# ระวังคำที่มีคำเหล่านี้ซ้อนอยู่: "ควบคุม" (ระบบควบคุม), "data/computer science", "วิทยาศาสตร์ข้อมูล"
_SCIENCE_Q = re.compile(r"2\s*ปริญญา|สองปริญญา|หลักสูตรควบ|ควบ\s*(?:2|สอง)|ฟิสิกส์|physics|สายวิทย์(?!า)|dual", re.I)


def wants_science(analysis: dict) -> bool:
    """ผู้ใช้ถามถึงหลักสูตรควบ/ฝั่งฟิสิกส์ไหม — ถ้าไม่ ให้รายชื่ออาจารย์มีแค่สายวิศวกรรม"""
    if any(str(p).startswith("dual_degree") for p in analysis.get("program_filter") or []):
        return True
    text = " ".join(str(analysis.get(k) or "") for k in ("query", "standalone_query"))
    return bool(_SCIENCE_Q.search(text))


def sql_context(analysis: dict) -> tuple[str, list[dict], list[dict]]:
    """คืน (ข้อความบริบท, แหล่งอ้างอิง, รูปที่จะแนบ)"""
    from app.retrieve.sql_lookup import (all_people, expand_abbr, find_course,
                                         find_course_by_name, find_person, plan_courses,
                                         program_info, semester_plan)

    ent = analysis.get("entities") or {}
    progs = analysis.get("program_filter") or []
    parts: list[str] = []
    sources: list[dict] = []
    images: list[dict] = []

    if analysis.get("intent") == "facts":
        return facts_context(progs, ent.get("fact_topics") or []) + ([],)

    def add_course(r: dict) -> None:
        parts.append(
            f"วิชา {r['code']} · {r['name_en'] or r['name_th']}"
            + (f" ({r['name_th']})" if r['name_th'] and r['name_en'] else "")
            # ชื่อ 2569 เป็นตัวย่อ ขยายให้ LLM รู้ว่าวิชาเกี่ยวกับอะไร
            + (f" [ชื่อเต็ม: {expand_abbr(r['name_en'])}]"
               if not r['name_th'] and expand_abbr(r['name_en']) else "")
            + f" · {r['credits']} หน่วยกิต"
            + (f" · หน่วยกิต(บรรยาย-ปฏิบัติ-ศึกษาเอง) {r['lec_lab_self']}" if r['lec_lab_self'] else "")
            + f" · ภาคเรียน {r['semester'] or 'ไม่ระบุ'}"
            + (f" · หมวด {r['category']}" if r['category'] else "")
            + f" · หลักสูตร {r['program_name']}")
        sources.append({"where": f"ตารางรายวิชา · {r['program_name']}",
                        "detail": f"{r['source_file']} หน้า {r['source_page']}",
                        "verified": bool(r["verified"])})

    for code in (ent.get("course_codes") or [])[:5]:
        for r in find_course(code):
            add_course(r)

    # ถามด้วยชื่อวิชา — เดิมค้นได้แค่รหัส ถามว่า "วิชา IoT Lab เรียนเทอมไหน" จึงหาไม่เจอ
    for cname in (ent.get("course_names") or [])[:3]:
        rows = find_course_by_name(cname)
        if not rows:
            # เทียบคำไม่เจอ ("วิชาเขียนโค้ด" ≠ "COMPUTER PROGRAMMING") → ใช้ชื่อที่ความหมายใกล้ที่สุด
            # เอาอันดับ 1 และอันที่คะแนนห่างไม่เกิน 0.01 (เช่น "หุ่นยนต์" ได้ทั้ง MECHANICS กับ ROBOTICS
            # ซึ่งคะแนนแทบเท่ากัน — ให้ LLM ตอบเลือกเองจากข้อมูลทั้งคู่)
            from app.retrieve.course_match import candidates
            cands = candidates(cname, k=3)
            for name, _, s in cands:
                if s >= cands[0][2] - 0.01:
                    rows += find_course_by_name(name)
        if progs:   # ถ้ารู้หลักสูตรอยู่แล้ว ให้วิชาของหลักสูตรนั้นมาก่อน
            rows.sort(key=lambda r: r["program_id"] not in progs)
        for r in rows[:6]:
            add_course(r)

    for name in (ent.get("person_names") or [])[:3]:
        for p in find_person(name):
            bits = [f"{p['name_th']} ({p['name_en']})", f"ตำแหน่ง {p['title']}"]
            if p["email"]:
                bits.append(f"อีเมล {p['email']}")
            if p["expertise"]:
                bits.append("ความเชี่ยวชาญ: " + ", ".join(p["expertise"]))
            if p["education"]:
                bits.append("ประวัติการศึกษา: " + " / ".join(p["education"][:3]))
            if p.get("dept") == "science":
                # อาจารย์ภาคฟิสิกส์มาสอนหลักสูตรควบ 2 ปริญญา — ถูกถามชื่อตรง ๆ ตอบได้ แต่ต้องบอกสังกัด
                bits.append(SCIENCE_NOTE)
            # บอก LLM ด้วยว่ามีรูปแนบไปไหม — ไม่งั้นถูกถามหน้าตาแล้วตอบไม่ถูก
            # (มีรูป: ควรบอกว่าดูรูปด้านล่าง / ไม่มีรูป: ควรบอกตรง ๆ ว่าระบบไม่มีรูป)
            # พูดถึงรูปเฉพาะเมื่อถูกถามหน้าตา — judge ติว่าถามอีเมลแล้วบอตพูดถึงรูปด้านล่าง (นอกเรื่อง)
            bits.append("มีรูปของท่านแนบใต้คำตอบอัตโนมัติ (บอกผู้ใช้ว่าดูรูปด้านล่างได้ เฉพาะเมื่อถูกถามหน้าตา/ขอดูรูป)"
                        if p.get("photo") else "ในระบบไม่มีรูปของท่านนี้ (บอกเฉพาะเมื่อถูกขอดูรูป)")
            parts.append(" · ".join(bits))
            sources.append({"where": "ทะเบียนอาจารย์ (เว็บภาควิชา)", "detail": p["id"]})
            if p.get("photo"):
                images.append({"path": p["photo"], "caption": p["name_th"]})

    is_people = analysis.get("intent") == "people"
    if is_people and not ent.get("person_names"):
        # ถามรายชื่อทั้งภาค ไม่ได้เจาะจงใคร — ส่งทั้งทะเบียนให้ LLM สรุป
        # ไม่แนบรูปทุกคน เพราะ 40 กว่ารูปในคำตอบเดียวอ่านไม่ได้ ให้ถามชื่อต่อเพื่อดูรูป
        dept_label = {"engineering": "อาจารย์สายวิศวกรรม", "science": "อาจารย์สายวิทยาศาสตร์"}
        groups: dict[str, list[str]] = {}
        n_staff = 0
        with_sci = wants_science(analysis)
        n_sci_hidden = 0
        for p in all_people():
            if p["dept"] == "science" and not with_sci:
                # อาจารย์สายวิทย์ (ภาคฟิสิกส์) สอนเฉพาะหลักสูตรควบ 2 ปริญญา
                # ถามอาจารย์/ความเชี่ยวชาญทั่วไปไม่ควรมีชื่อปน — ผู้ใช้ทดสอบเจอ "ใครเก่ง AI" แล้วได้อาจารย์ฟิสิกส์
                n_sci_hidden += 1
                continue
            # ทะเบียนรวมเจ้าหน้าที่สายสนับสนุนไว้ด้วย แยกออกมา ไม่งั้นนับจำนวนอาจารย์เกิน
            is_staff = p["name_th"].startswith(("นาย", "นาง", "น.ส."))
            n_staff += is_staff
            line = f"    {p['name_th']}" + (f" ({p['name_en']})" if p["name_en"] else "") \
                   + (f" · {p['title']}" if p["title"] else "") \
                   + (f" · {p['email']}" if p["email"] else "") \
                   + (f" · เชี่ยวชาญ: {', '.join(p['expertise'])}" if p["expertise"] else "")
            label = "เจ้าหน้าที่สายสนับสนุน (ไม่ใช่อาจารย์)" if is_staff \
                else dept_label.get(p["dept"], "อาจารย์และบุคลากรอื่น")
            groups.setdefault(label, []).append(line)
        total = sum(len(v) for v in groups.values())
        # หัวข้อต้องบอกชัดว่าเป็นภาคไหนและใช้ตอบเรื่องหลักสูตรได้
        # ไม่งั้น LLM ที่ถูกสั่งห้ามเดาจะปฏิเสธว่า "ไม่มีข้อมูลอาจารย์ภาค IoT"
        parts.append(
            "ทะเบียนอาจารย์และบุคลากรของภาควิชาวิศวกรรมระบบไอโอทีและสารสนเทศ (IoT / IoTE) สจล. "
            f"ทั้งหมด {total} คน เป็นอาจารย์ {total - n_staff} คน และเจ้าหน้าที่ {n_staff} คน\n"
            "อาจารย์ในรายการนี้คืออาจารย์ที่สอนหลักสูตรของภาควิชา "
            "ใช้ตอบคำถามเรื่องอาจารย์ของภาค/ของหลักสูตรได้เลย "
            f"เช่น ถามว่าหลักสูตรมีอาจารย์กี่คน ให้ตอบ {total - n_staff} คนพร้อมรายชื่อ "
            "แล้วค่อยหมายเหตุสั้น ๆ ท้ายคำตอบว่าตัวเลขนี้เป็นของทั้งภาควิชา\n"
            # เดิมถูกขอดูรูปแบบไม่ระบุชื่อแล้วตอบว่า "ไม่มีไฟล์รูป" ทั้งที่มีรูป 43 คน
            f"ระบบมีรูปอาจารย์ {sum(1 for p in all_people() if p.get('photo'))} คน แต่แสดงได้ทีละคน — "
            "ถ้าผู้ใช้ขอดูรูป ห้ามบอกว่าไม่มีรูป ให้บอกว่าพิมพ์ชื่ออาจารย์ที่อยากดูได้เลย "
            "เช่น \"ขอดูรูปอาจารย์พิกุลแก้ว\"\n"
            "ตำแหน่ง \"หัวหน้าภาควิชาวิศวกรรมไอโอทีและสารสนเทศ\" คือหัวหน้าภาคนี้ "
            "ส่วนหัวหน้าภาควิชาฟิสิกส์เป็นภาคอื่น (สอนวิชาฟิสิกส์ให้หลักสูตรควบ)\n"
            + (f"รายการนี้ไม่รวมอาจารย์สายวิทยาศาสตร์ (ภาควิชาฟิสิกส์) อีก {n_sci_hidden} คน "
               "ที่สอนเฉพาะหลักสูตรควบ 2 ปริญญา — ห้ามยกชื่ออาจารย์นอกรายการนี้ "
               "ถ้าเหมาะ บอกสั้น ๆ ท้ายคำตอบว่าถ้าสนใจหลักสูตรควบ 2 ปริญญา ถามรายชื่ออาจารย์ฝั่งฟิสิกส์ได้\n"
               if n_sci_hidden else "")
            + "\n"
            + "\n\n".join(
            f"  {k} ({len(v)} คน)\n" + "\n".join(v) for k, v in groups.items()))
        sources.append({"where": "ทะเบียนอาจารย์ (เว็บภาควิชา)", "detail": "ทั้งหมด"})

    sem = ent.get("semester")
    # คำถามเรื่องอาจารย์ไม่ต้องดึงข้อมูลหลักสูตรมาปน ไม่งั้น LLM จะตอบเรื่องหลักสูตรแทน
    for pid in ([] if is_people else progs[:4]):
        info = program_info(pid)
        if not info:
            continue
        if sem == FULL_PLAN:
            # ขอแผนการเรียนทั้งหลักสูตร: ไล่ทุกภาคเรียนที่มีในทะเบียน
            # (ย้ายมาจาก branch claude/full-curriculum-plan 4 ธ.ค. — เดิมได้แค่สรุปหน่วยกิตรายเทอม ไม่มีชื่อวิชา)
            sem_blocks = [b for s_ in info["semesters"]
                          if (b := _semester_block(pid, s_, info, ent.get("plan")))]
            if sem_blocks:
                parts.append(
                    f"{info['name']} · แผนการเรียนตลอดหลักสูตร"
                    + (f" · หน่วยกิตรวมตลอดหลักสูตร (ตัวเลขทางการ) {info['total_credits']}"
                       if info["total_credits"] else "")
                    + "\n\n" + "\n\n".join(sem_blocks))
                sources.append({"where": f"ตารางรายวิชา · {info['name']} ทุกภาคเรียน",
                                "detail": info["source"], "verified": bool(info["verified"])})
        elif sem:
            block = _semester_block(pid, sem, info, ent.get("plan"))
            if block:
                parts.append(f"{info['name']} {block}")
                sources.append({"where": f"ตารางรายวิชา · {info['name']} เทอม {sem}",
                                "detail": info["source"], "verified": bool(info["verified"])})
        else:
            parts.append(
                # ตารางไม่มีหน่วยกิตรวม ≠ หลักสูตรไม่มี — เขียนว่า "ไม่ระบุ" แล้ว LLM (ที่ถูกสั่งให้เชื่อทะเบียน)
                # ตอบว่า 2565 ไม่มีข้อมูล ทั้งที่เอกสารข้างล่างเขียน 135 ชัด ๆ (H05)
                f"{info['name']} · หน่วยกิตรวมตลอดหลักสูตร "
                + (str(info['total_credits']) if info['total_credits']
                   else "(ตารางนี้ไม่มี — ใช้ตัวเลขจากข้อความเอกสารของหลักสูตรนี้ด้านล่าง)")
                + (f" · แผนการเรียน: {', '.join(info['plans'])}" if info["plans"] else "")
                + f" · มีรายวิชาในระบบ {info['n_courses']} วิชา"
                + f" · ภาคเรียน: {', '.join(info['semesters'])}")
            # วิชาที่ต่างกันตามแผน — เดิมไม่ส่งไป ถาม "แผนสหกิจต่างจากโปรเจกต์ยังไง" เลยตอบว่าไม่มีข้อมูล
            for pl, rows in plan_courses(pid).items():
                total = sum(r["credits"] or 0 for r in rows if not r["choice_group"]) + sum(
                    max(r["credits"] or 0 for r in rows if r["choice_group"] == g)
                    for g in {r["choice_group"] for r in rows if r["choice_group"]})
                # ระบุรวมทั้งหลักสูตรของแผนด้วย — ถาม "แผนโครงงานกี่หน่วยกิต" เคยตอบ 21 (แค่วิชาเฉพาะแผน)
                whole = (f" · รวมทั้งหลักสูตรตามแผนนี้ {info['total_credits']} หน่วยกิต"
                         if info["total_credits"] else "")
                parts.append(f"  {pl} (วิชาเฉพาะแผน รวม {total} หน่วยกิต{whole}):\n" + "\n".join(
                    f"    เทอม {r['semester']} {r['code']} {r['name_en'] or r['name_th']} {r['credits']} หน่วยกิต"
                    + (" [เลือก 1 ในกลุ่มนี้]" if r["choice_group"] else "") for r in rows))
            # หน่วยกิตรายเทอมและรายปี — เดิมไม่ส่งไป ถาม "ปี 1 ทั้งปีกี่หน่วยกิต" เลยตอบว่าไม่มีข้อมูล
            by_term = term_credits(pid, info["plans"])
            if by_term:
                parts.append("  หน่วยกิตรายภาคเรียน (คำนวณจากตารางรายวิชา):\n" + "\n".join(by_term))
            sources.append({"where": f"ทะเบียนหลักสูตร · {info['name']}",
                            "detail": info["source"], "verified": bool(info["verified"])})
            if not info["total_credits"]:
                # ตารางไม่มีหน่วยกิตรวม (ป.โท/เอก, ต่อเนื่อง) แต่เอกสาร/เว็บเขียนไว้ — ถอยไปค้นมาเสริม
                doc, dsrc = credit_docs(info["name"], pid)
                if doc:
                    parts.append(f"  ข้อความจากเอกสาร/เว็บเรื่องหน่วยกิตของ {info['name']}:\n{doc}")
                    sources.extend(dsrc)
        if analysis.get("needs_image") and info.get("curriculum_map"):
            images.append({"path": info["curriculum_map"]["path"],
                           "caption": info["curriculum_map"]["caption"]})

    return "\n\n".join(parts), sources, images


def term_credits(pid: str, plans: list[str]) -> list[str]:
    """
    หน่วยกิตแต่ละภาคเรียน + รวมรายปี ของหลักสูตรหนึ่ง (เฉพาะหลักสูตรที่มีตารางรายเทอม)
    เทอมที่แผนการเรียนต่างกันรายงานแยกแผน — ไม่งั้นวิชาทั้งสองแผนจะถูกบวกรวมจนเกินจริง
    """
    from app.retrieve.sql_lookup import program_info, semester_plan

    info = program_info(pid)
    sems = [s for s in (info or {}).get("semesters") or [] if re.fullmatch(r"\d/\d", s)]
    if not sems:
        return []
    keys = [pl.split(":")[-1].strip() for pl in plans] or [None]
    year: dict[tuple[str, str | None], int] = {}
    lines = []
    for sem in sems:
        per = {k: semester_plan(pid, sem, k)["credits"] for k in keys}
        if len(set(per.values())) == 1:
            lines.append(f"    {sem}: {next(iter(per.values()))} หน่วยกิต")
        else:
            lines.append(f"    {sem}: " + " / ".join(f"แผน {k} {v}" for k, v in per.items()) + " หน่วยกิต")
        for k, v in per.items():
            year[(sem[0], k)] = year.get((sem[0], k), 0) + v
    for y in sorted({y for y, _ in year}):
        per = {k: year[(y, k)] for k in keys}
        lines.append(f"    รวมปี {y}: " + (f"{next(iter(per.values()))} หน่วยกิต" if len(set(per.values())) == 1
                     else " / ".join(f"แผน {k} {v}" for k, v in per.items()) + " หน่วยกิต"))
    return lines


def credit_docs(name: str, pid: str) -> tuple[str, list[dict]]:
    """
    หาหน่วยกิตรวมจากเอกสาร/เว็บ เมื่อทะเบียนไม่มีตัวเลขนี้ (ป.โท/เอก, หลักสูตรต่อเนื่อง)
    ใช้ค้นข้อความตรง ๆ หาคำว่า "ตลอดหลักสูตร" — แม่นกว่าค้นความหมาย ซึ่งเคยได้หน้าที่มี 48 แต่ตกหน้าที่มี 72
    ข้อมูลเว็บไม่ได้ผูกรหัสหลักสูตร จึงจับคู่ด้วยชื่อสาขาแทน
    """
    m = re.search(r"(วิศวกรรม[^\s(]+|เอไอโอที[^\s(]*)", name)
    core = m.group(1) if m else name
    with sqlite3.connect(DB_PATH) as con:
        rows = con.execute("""
            SELECT content, COALESCE(url, source_label), COALESCE(program_id, doc_type) FROM chunks
            WHERE (program_id = ? OR (program_id IS NULL AND content LIKE ?))
              AND content LIKE '%ตลอดหลักสูตร%' AND content LIKE '%หน่วยกิต%'
            ORDER BY (program_id IS NULL), id LIMIT 4""", (pid, f"%{core}%")).fetchall()
    snippets, sources = [], []
    for content, where, detail in rows:
        flat = re.sub(r"\s+", " ", content)
        i = flat.find("ตลอดหลักสูตร")
        snippets.append(f"    แหล่ง: {where}\n    ...{flat[max(0, i - 200):i + 250]}...")
        sources.append({"where": where, "detail": detail})
    return "\n".join(snippets), sources


def table_facts(a: dict, query: str) -> tuple[str, list[dict]]:
    """
    ข้อมูลจากทะเบียนที่ควรแนบไปกับเส้น VECTOR

    router (LLM) เลือกเส้นทางไม่คงที่ — คำถามเดิมถามซ้ำ 3 ครั้ง บางครั้งได้ SQL บางครั้งได้ VECTOR
    เมื่อหลุดไป VECTOR จะได้แต่ข้อความบรรยาย ไม่มีตัวเลขจากตาราง ("แล้วสองปริญญาล่ะ" ไม่ได้ 165 หน่วยกิต,
    "วิชา AI ปีไหน" ไม่เจอ AIOT 3/1) ทั้งที่ router รู้ชื่อวิชา/หลักสูตรแล้ว
    จึงดึงข้อมูลตารางมาแนบด้วยเสมอเมื่อคำถามเจาะจงวิชาหรือหลักสูตร หรือถามเรื่องหน่วยกิต
    """
    from app.router.fastpath import TOTAL_CREDITS_RE, detect_program

    ent = a.get("entities") or {}
    progs = a.get("program_filter") or detect_program(query)
    has_course = bool(ent.get("course_codes") or ent.get("course_names"))
    asks_credits = bool(TOTAL_CREDITS_RE.search(query) or re.search(r"หน่วยกิต|เทอม|ภาคเรียน|ปีไหน", query))
    if not (has_course or (progs and asks_credits)):
        return "", []
    text, sources, _ = sql_context({**a, "program_filter": progs[:2], "needs_image": False,
                                    "intent": a.get("intent") if a.get("intent") != "people" else "course"})
    return (f"### ข้อมูลทางการจากทะเบียนหลักสูตร/รายวิชา\n{text}" if text else ""), sources


def asked_facts(a: dict, query: str) -> tuple[str, list[dict]]:
    """
    ค่าเทอม/จำนวนรับ สำหรับเส้น VECTOR และ MULTI — คำถามต่อเนื่องหรือคำถามเทียบที่ LLM เป็นคนเลือกเส้น
    เดิมสองเส้นนี้ค้นแต่เอกสาร จึงตอบว่า "ไม่มีข้อมูลค่าเทอม" ทั้งที่ตาราง/mytcas มี (held-out X02)
    """
    from app.router.fastpath import fact_topics

    # ที่ติดต่อ/ระยะเวลาเรียนด้วย — กฎข้อเท็จจริงไม่ได้ตัดสินเส้นเองแล้ว (20 ธ.ค.) ถ้า Gemini เลือกค้นเอกสาร
    # ต้องยังได้ตารางนี้ไปด้วย แนบเกินไม่เสียหาย (LLM ไม่ใช้ถ้าไม่เกี่ยว) แต่แนบขาดแล้วตอบไม่ได้
    topics = [t for t in fact_topics(query) if t in ("fee", "admission", "dates", "duration", "contact")]
    if not topics:
        return "", []
    progs = a.get("program_filter") or []
    # เทียบกัน → ต้องเห็นทุกหลักสูตร ไม่ใช่แค่ฝั่งที่ router ใส่มา
    return facts_context([] if a.get("route") == "MULTI" or "กว่า" in query else progs, topics)


def full_plan_rule(a: dict) -> str:
    """
    กฎเพิ่มเมื่อขอแผนทั้งหลักสูตร — โมเดลสำรอง (flash-lite รุ่นก่อน) ตีความกฎ "ตอบกระชับ" แรงไป
    ตอบแค่หน่วยกิตรายเทอม ไม่มีชื่อวิชาเลย (วัด 18 ธ.ค.: 0/55 วิชา 2 จาก 2 ครั้ง ทั้งที่บริบทมีครบ)
    """
    if (a.get("entities") or {}).get("semester") != FULL_PLAN:
        return ""
    return ("11. ผู้ถามขอดูรายวิชาทั้งหลักสูตร: ต้องเขียนรหัสและชื่อวิชา**ทุกวิชา**ในบริบท แยกตามภาคเรียน "
            "ห้ามสรุปเหลือแค่หน่วยกิตรวมของแต่ละเทอม (กฎตอบกระชับไม่ใช้กับรายชื่อวิชา) "
            "ใช้ตาราง 3 ช่อง: ภาคเรียน | รายวิชา (รหัส ชื่อ) | หน่วยกิตรวม\n")


def multi_context(subs: list[str], use_rerank: bool = True) -> tuple[list[str], list[dict]]:
    """
    ค้นคำถามย่อยของเส้น MULTI พร้อมกัน — เดิมทำทีละข้อ แต่ละข้อมี rerank ที่รอ API 1-3 วิ
    คำถามเทียบ 2 หลักสูตรจึงรอสองเท่า ทำพร้อมกันแล้วเหลือเท่ากับข้อที่ช้าที่สุด
    คืน (บล็อกข้อความตามลำดับคำถามย่อย, แหล่งอ้างอิง)
    """
    from concurrent.futures import ThreadPoolExecutor

    subs = subs[:4]
    # ไม่ rerank ในเส้นนี้: วัดแล้ว rerank ของคำถามย่อยบางครั้งรอ API 10-17 วิ (ทำให้คำถามเทียบช้าสุดในระบบ)
    # แลกด้วยการดึงผลเพิ่มเป็น 5 ต่อข้อ ส่วนตัวเลขหลักสูตรได้จากทะเบียน (program_facts) อยู่แล้ว
    with ThreadPoolExecutor(max_workers=len(subs) or 1) as pool:
        results = list(pool.map(
            lambda s: vector_context(s, None, top_k=5, use_rerank=False), subs))
    blocks, sources = [], []
    for s, (c, sr, _) in zip(subs, results):
        if c:
            blocks.append(f"### เกี่ยวกับ: {s}\n{c}")
            sources.extend(sr)
    return blocks, sources


def multi_programs(a: dict, query: str, subs: list[str]) -> list[str]:
    """
    หลักสูตรที่คำถามเทียบกัน — router มักปล่อย program_filter ว่างในเส้น MULTI
    แล้วตัวเลขทางการจากทะเบียนจึงไม่ถูกแนบ LLM ไปหยิบตัวเลขจากเอกสารฉบับเก่าแทน (H01 ตอบ 135)
    """
    from app.router.fastpath import detect_program
    if a.get("program_filter"):
        return a["program_filter"]
    return detect_program(" ".join([query, *subs]))


def program_facts(program_ids: list[str]) -> tuple[str, list[dict]]:
    """
    ตัวเลขทางการของหลักสูตรที่กำลังเทียบ (หน่วยกิตรวม แผนการเรียน จำนวนวิชา) จากทะเบียน
    ใช้เสริมเส้น MULTI — ผลค้นข้อความอาจไม่มีตัวเลขพวกนี้ แต่คนถามเทียบหลักสูตรมักอยากรู้
    """
    if not program_ids:
        return "", []
    text, sources, _ = sql_context({"program_filter": program_ids[:4], "entities": {},
                                    "intent": "program"})
    return (f"### ข้อมูลทางการจากทะเบียนหลักสูตร\n{text}" if text else ""), sources


def vector_context(query: str, program_id: str | None, top_k: int = 5,
                   use_rerank: bool = True) -> tuple[str, list[dict], str]:
    from app.retrieve.hybrid import search

    hits = search(query, top_k=12, program_id=program_id)
    note = "ไม่ได้จัดอันดับใหม่"
    if use_rerank and hits:
        from app.retrieve.rerank import rerank
        hits, note = rerank(query, hits, top_k=top_k)
    else:
        hits = hits[:top_k]
    text = "\n\n---\n\n".join(
        f"แหล่ง: {h.get('url') or h.get('source_label')}\n{doc_label(h.get('program_id'))}{h['content']}"
        for h in hits)
    sources = [{"where": h.get("url") or h.get("source_label"),
                "detail": h.get("program_id") or h.get("doc_type")} for h in hits]
    return text, sources, note


# ชื่อไทยสำหรับป้ายเอกสาร (handoff P1 ข้อ 7 — เดิมโชว์รหัส เช่น iot_bachelor_2565)
PROGRAM_LABELS = {
    "iot_bachelor_2569": "หลักสูตร ป.ตรี ไอโอที ฉบับ 2569",
    "iot_bachelor_2565": "หลักสูตร ป.ตรี ไอโอที ฉบับ 2565",
    "dual_degree_2569": "หลักสูตรสองปริญญา ไอโอที+ฟิสิกส์ ฉบับ 2569",
    "dual_degree_2566": "หลักสูตรสองปริญญา ไอโอที+ฟิสิกส์ ฉบับ 2566",
    "cs_iot_cont_2569": "หลักสูตรต่อเนื่อง คอมพิวเตอร์และไอโอที ฉบับ 2569",
    "grad_aiot_2568": "หลักสูตร ป.โท/ป.เอก AIoT ฉบับ 2568",
}


# ถามข้อมูลรับสมัครของปีก่อน ๆ — ระบบมีเฉพาะปีล่าสุดจาก mytcas
PAST_YEAR_RE = re.compile(r"(ปีที่แล้ว|ปีก่อน|ปีที่ผ่านมา|ย้อนหลัง|รุ่นก่อน|tcas\s*6\d|ปีการศึกษา\s*256\d)", re.IGNORECASE)


def live_with_docs(live_ctx: str, live_src: list[dict], q: str, prog: str | None) -> tuple[str, list[dict]]:
    """
    เส้นรับสมัคร: ข้อมูลสด mytcas + เอกสารภาควิชา
    mytcas มีแค่ชื่อโครงการ/จำนวนรับ/สัดส่วนคะแนน ไม่มีคุณสมบัติละเอียดของบางโครงการ
    (ถาม "Young Engineering Talent ต้องใช้เกรดเท่าไหร่" แล้วตอบว่าไม่มีข้อมูล ทั้งที่เว็บภาคเขียน GPAX 3.50 — M05)
    """
    if PAST_YEAR_RE.search(q):
        # เว็บภาคเขียนจำนวนรับโดยไม่บอกปี (35/75 คน) ถ้าแนบไป LLM จะเหมาว่าเป็นของปีที่แล้ว (L04: "ปีที่แล้วรับ 75 คน")
        return (live_ctx + "\n\nหมายเหตุ: ระบบมีข้อมูลรับสมัครเฉพาะปีข้างบนนี้เท่านั้น ไม่มีข้อมูลของปีก่อนหน้า "
                "— ผู้ถามถามถึงปีก่อน ประโยคแรกต้องบอกว่าไม่มีข้อมูลของปีนั้น แล้วค่อยให้ข้อมูลปีล่าสุดแทนโดยระบุปีให้ชัด"), live_src
    docs, dsrc, _ = vector_context(q, prog, top_k=3, use_rerank=False)
    if not docs:
        return live_ctx, live_src
    return (live_ctx + "\n\n### เอกสาร/เว็บภาควิชา (ใช้เฉพาะเรื่องที่ข้อมูลสดไม่มี เช่น คุณสมบัติผู้สมัครของโครงการ "
            "· จำนวนรับและค่าเทอมในส่วนนี้ไม่ได้ระบุปี ห้ามนำมาตอบ และห้ามบอกว่าเป็นของปีใดปีหนึ่ง)\n" + docs), live_src + dsrc


def doc_label(program_id: str | None) -> str:
    """
    ป้ายบอก LLM ว่าเอกสารชิ้นนี้เป็นของหลักสูตรฉบับไหน
    เอกสารบรรยายมีแต่ฉบับเก่า (2565/2566) — ไม่ติดป้าย LLM เคยหยิบ "135 หน่วยกิต" ของ 2565
    มาตอบเป็นของหลักสูตรปกติ 2569 (จริง 138) เพราะแยกไม่ออกว่าเอกสารเป็นของฉบับไหน
    แต่ต้องไม่ห้ามใช้ตัวเลขฉบับเก่าเด็ดขาด — ถามเทียบ 2565 กับ 2569 แล้วบอตตอบว่า 2565 ไม่มีข้อมูล (H05)
    """
    from app.retrieve.hybrid import DOC_FALLBACK
    if not program_id:
        return ""
    name = PROGRAM_LABELS.get(program_id, program_id)
    newer = next((new for new, olds in DOC_FALLBACK.items() if program_id in olds), None)
    if newer:
        return (f"[เอกสาร{name} (ฉบับเก่า ปัจจุบันใช้{PROGRAM_LABELS.get(newer, newer).removeprefix('หลักสูตร')}) — "
                "เนื้อหาบรรยาย (อาชีพ ฝึกงาน ไปต่างประเทศ จุดเด่น) ใช้ตอบได้ตามปกติ ไม่ต้องบอกผู้ถามว่าเป็นฉบับเก่า · "
                "ตัวเลข (หน่วยกิต รหัสวิชา ภาคเรียน) เป็นของฉบับเก่านี้เท่านั้น ใช้ตอบได้เมื่อผู้ถามถามถึงฉบับนี้ "
                "ห้ามนำไปตอบเป็นของฉบับปัจจุบัน]\n")
    return f"[เอกสาร{name}]\n"


NO_DOCS_CONTEXT = ("(ค้นเอกสารของภาควิชาแล้ว ไม่พบส่วนที่เกี่ยวข้องกับคำถามนี้ — "
                   "ห้ามแต่งข้อเท็จจริงของภาควิชา แต่ตอบส่วนที่เป็นความรู้ทั่วไปได้ตามกฎข้อ 3-4)")


NO_DATA_MSG = "ไม่มีข้อมูลส่วนนี้ในระบบครับ ลองติดต่อภาควิชาที่ iote@kmitl.ac.th ดูนะครับ"


def missing_codes_msg(a: dict) -> str:
    """
    ถามรหัสวิชาที่ไม่มีในทะเบียน → บอกตรง ๆ ว่าไม่พบรหัสไหน (ไม่ถอยไปค้นเอกสาร ซึ่งอาจได้วิชาอื่นมาตอบมั่ว)
    เดิมตอบข้อความสำเร็จรูป "ไม่มีข้อมูลส่วนนี้" — judge ติว่าไม่ได้บอกว่ารหัสนี้ไม่มีจริง (eval T01 · 20 ธ.ค.)
    คืน "" ถ้าไม่ใช่กรณีนี้
    """
    codes = (a.get("entities") or {}).get("course_codes") or []
    if a.get("route") != "SQL" or not codes or (a.get("entities") or {}).get("course_names"):
        return ""
    return (f"ไม่พบรหัสวิชา {', '.join(codes[:3])} ในทะเบียนหลักสูตรของภาควิชาครับ "
            "รหัสอาจพิมพ์ผิด ลองตรวจอีกครั้ง หรือพิมพ์ชื่อวิชาแทนก็ได้ครับ "
            "ถ้ายังไม่เจอ สอบถามภาควิชาได้ที่ iote@kmitl.ac.th")


def canned_no_data(query: str) -> bool:
    """
    ค้นไม่เจออะไรเลย — ตอบข้อความ "ไม่มีข้อมูล" สำเร็จรูปไหม
    ใช้เฉพาะคำถามข้อเท็จจริงของภาค (ตัวเลข/หลักสูตร/รับสมัคร) คำถามเทียบสาขาหรือเรื่องทั่วไป
    ให้ LLM ตอบด้วยความรู้ทั่วไปต่อ — เดิมตอบสำเร็จรูปทุกครั้ง กฎ "เทียบกับสาขาอื่น" เลยไม่เคยทำงาน (R3)
    """
    from app.agent.clarify import FACT_RE
    from app.router.fastpath import COMPARE_RE
    return bool(FACT_RE.search(query)) and not COMPARE_RE.search(query)


def generate(query: str, context: str, extra_rule: str = "",
             system_override: str | None = None) -> tuple[str, str]:
    """
    ตอบทีเดียว (ใช้ตอน eval / command line) — รวมข้อความจาก stream_answer()
    ใช้ตัวเดียวกับเว็บ ทั้ง prompt และการสลับโมเดลสำรองตอน 503
    ไม่งั้นคะแนน eval จะวัดของคนละตัวกับที่ผู้ใช้เจอ
    """
    from app.gen.stream import stream_answer
    parts, notes = [], []
    for ev in stream_answer(query, context, extra_rule, system_override=system_override):
        if ev["type"] == "delta":
            parts.append(ev["text"])
        elif ev["type"] == "reset":
            parts.clear()  # โมเดลหลักล้มกลางทาง ตัวสำรองกำลังเขียนใหม่ทั้งหมด
        else:
            notes.append(ev["text"])
            if ev["type"] == "error" and parts:      # ขาดกลางคำตอบ — บอกผู้ใช้เหมือนที่เว็บบอก
                parts.append(f"\n\n(ขออภัยครับ {ev['text']})")
    return "".join(parts).strip(), " · ".join(notes)



def set_answer(result: dict, text: str) -> None:
    """ใส่คำตอบ — Gemini ล่มทุกตัวให้บอกผู้ใช้ตรง ๆ ว่าลองใหม่ และตั้ง error ให้ตัววัดผลไม่นับว่าตอบแล้ว"""
    from app.llm import AI_BUSY
    result["text"] = text or AI_BUSY
    if not text:
        result["error"] = "ai_unavailable"


def ask(query: str, history: list[dict] | None = None, use_rerank: bool = True,
        state=None) -> dict:
    from app.agent.clarify import plan_route

    t0 = time.time()
    # router + เติมจากบริบท + ตัดสินว่าต้องถามกลับไหม — ใช้ตัวเดียวกับ ask_stream()
    a = plan_route(query, state, history)
    t_route = time.time() - t0
    route = a["route"]
    q = a.get("standalone_query") or query
    prog = (a.get("program_filter") or [None])[0]

    result = {"query": query, "standalone_query": q, "route": route,
              "intent": a.get("intent"), "program_filter": a.get("program_filter"),
              "images": [], "sources": [], "notes": [f"router: {a.get('decided_by')}"]
              + ([f"เติมจากบริบท: {', '.join(a['state_filled'])}"] if a.get("state_filled") else []),
              "timing": {"route": t_route, "retrieve": 0.0, "generate": 0.0}}

    t1 = time.time()
    if route == "CLARIFY":
        result["text"] = a["clarify_question"]
        result["clarify"] = a.get("clarify_options") or []
        return result

    if route == "NO_RETRIEVAL":
        result["timing"]["retrieve"] = time.time() - t1
        canned, convo = smalltalk_plan(a, state)
        if canned:
            result["text"] = canned
            result["notes"].append("ทักทาย — ตอบทันที ไม่เรียกโมเดล")
            return result
        t2 = time.time()
        text, note = generate(query, convo, system_override=SMALLTALK_SYSTEM)
        result["timing"]["generate"] = time.time() - t2
        set_answer(result, text)
        result["notes"].append(note)
        return result

    if route == "LIVE_WEB":
        # มีข้อมูลสดจาก mytcas → ตอบตามปกติด้วยข้อมูลสด + ตารางข้อเท็จจริง (ไปต่อที่ generate ข้างล่าง)
        live_ctx, live_src = facts_context(a.get("program_filter") or [], ["fee", "admission", "dates"])
        if has_live(live_ctx):
            route = "SQL_LIVE"
            result["notes"].append("ใช้ข้อมูลสดจาก mytcas")
    if route == "LIVE_WEB":
        # ดึง mytcas ไม่ได้และไม่มีแคช — ทำแบบเดิม: บอกช่องทางเช็กเอง
        ctx, srcs, _ = vector_context(q, prog, top_k=3, use_rerank=False)
        result["timing"]["retrieve"] = time.time() - t1
        result["sources"] = srcs
        result["text"] = (
            "ข้อมูลรอบรับสมัครและจำนวนรับเปลี่ยนทุกปี ระบบยังไม่ได้ต่อกับข้อมูลสด "
            "จึงยืนยันตัวเลขปีล่าสุดให้ไม่ได้ครับ\n\n"
            f"เช็กข้อมูลล่าสุดได้ที่ {ADMISSION_LINKS}")
        if ctx:
            extra, note = generate(q, ctx,
                                   "10. ข้อมูลนี้อาจไม่ใช่ปีล่าสุด ให้เตือนผู้ถามด้วยทุกครั้ง")
            if extra:
                result["text"] += "\n\n— ข้อมูลที่มีในระบบ (อาจไม่ใช่ปีล่าสุด) —\n" + extra
                result["notes"].append(note)
        result["notes"].append("เส้น LIVE_WEB ยังไม่ได้ต่อข้อมูลสด (แผนเฟส 4)")
        return result

    if route == "SQL_LIVE":
        ctx, srcs = live_with_docs(live_ctx, live_src, q, prog)
        result["timing"]["retrieve"] = time.time() - t1
        result["sources"] = srcs

    elif route == "SQL":
        ctx, srcs, imgs = sql_context(a)
        result["timing"]["retrieve"] = time.time() - t1
        if not ctx and missing_codes_msg(a):
            result["text"] = missing_codes_msg(a)
            result["notes"].append("ไม่พบรหัสวิชาในทะเบียน")
            return result
        if not ctx:
            # ทะเบียนไม่มีข้อมูล ให้ถอยไปค้นข้อความแทนการตอบว่าไม่รู้
            ctx, srcs, note = vector_context(q, prog, use_rerank=use_rerank)
            result["notes"].append(f"SQL ไม่พบข้อมูล → ถอยไปเส้น VECTOR · {note}")
        result["sources"], result["images"] = srcs, imgs

    elif route == "MULTI":
        subs = a.get("sub_queries") or [q]
        blocks, srcs = multi_context(subs, use_rerank)
        facts, fsrc = program_facts(multi_programs(a, q, subs))
        if facts:
            blocks.insert(0, facts)
            srcs = fsrc + srcs
        fees, feesrc = asked_facts(a, q)
        if fees:
            blocks.insert(0, fees)
            srcs = feesrc + srcs
        ctx = "\n\n".join(blocks)
        result["timing"]["retrieve"] = time.time() - t1
        result["sources"] = srcs
        result["notes"].append(f"แตกเป็น {len(subs)} คำถามย่อย")

    else:   # VECTOR
        ctx, srcs, note = vector_context(q, prog, use_rerank=use_rerank)
        facts, fsrc = table_facts(a, q)
        if facts:
            ctx, srcs = facts + "\n\n" + ctx, fsrc + srcs
            result["notes"].append("แนบข้อมูลทะเบียนเสริม")
        fees, feesrc = asked_facts(a, q)
        if fees:
            ctx, srcs = fees + "\n\n" + ctx, feesrc + srcs
            result["notes"].append("แนบค่าเทอม/จำนวนรับ")
        result["timing"]["retrieve"] = time.time() - t1
        result["sources"], _ = srcs, None
        result["notes"].append(note)

    if not ctx.strip():
        if canned_no_data(q):
            result["text"] = ("ไม่มีข้อมูลส่วนนี้ในระบบครับ "
                              "ลองติดต่อภาควิชาที่ iote@kmitl.ac.th ดูนะครับ")
            return result
        ctx = NO_DOCS_CONTEXT
        result["notes"].append("ไม่พบเอกสาร → ให้ LLM ตอบด้วยความรู้ทั่วไป")

    t2 = time.time()
    extra = ("10. ถ้าเป็นการเทียบหลายหลักสูตร ให้สรุปเป็นตารางเทียบกัน\n"
             "11. ถ้าผู้ใช้ถามหลายคำถาม ให้ตอบครบทุกข้อ แยกเป็นหัวข้อตามลำดับที่ถาม\n"
             if route == "MULTI" else "") + live_rule_for(ctx) + full_plan_rule(a)
    text, note = generate(q, ctx, extra)
    result["timing"]["generate"] = time.time() - t2
    set_answer(result, text)
    result["notes"].append(note)
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--no-rerank", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    r = ask(args.query, use_rerank=not args.no_rerank)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return

    print("\n" + "═" * 72)
    print(f"ถาม: {r['query']}")
    if r["standalone_query"] != r["query"]:
        print(f"เขียนใหม่: {r['standalone_query']}")
    print(f"เส้นทาง: {r['route']} · intent {r['intent']} · หลักสูตร {r['program_filter'] or '-'}")
    print("═" * 72)
    print(f"\n{r['text']}\n")
    if r["images"]:
        print("รูปที่แนบ:")
        for im in r["images"]:
            print(f"  🖼  {im['caption']} — {im['path']}")
    if r["sources"]:
        print("\nแหล่งอ้างอิง:")
        for i, s in enumerate(r["sources"][:6], 1):
            mark = " ✓ยืนยันแล้ว" if s.get("verified") else ""
            print(f"  [{i}] {s['where']}{mark}")
    t = r["timing"]
    print(f"\nเวลา: router {t['route']:.2f} · ค้น {t['retrieve']:.2f} · "
          f"ตอบ {t['generate']:.2f} · รวม {sum(t.values()):.2f} วิ")
    for n in r["notes"]:
        if n:
            print(f"หมายเหตุ: {n}")


if __name__ == "__main__":
    main()

"""
ทดสอบกฎ router ที่เคยตัดสินผิด — ไม่เรียก Gemini ไม่ใช้โควตา จบในไม่กี่วินาที

ใช้: python -m eval.test_router_rules

หลัก (ตัดสิน 20 ธ.ค. 2569): กฎตัดสินเองได้แค่ 3 แบบที่ผิดไม่ได้ด้วยโครงสร้างคำถาม
(ทักทายล้วน · รหัสวิชาที่มีจริง · ระบุเทอม+หลักสูตร) ที่เหลือต้องให้ Gemini ตัดสิน
เจอคำถามที่กฎพลาดใหม่ ให้เพิ่มเข้า CASES ข้างล่าง แล้วแก้จนผ่าน
"""
from __future__ import annotations

import sys

from app.router import fastpath as fp
from app.router.analyzer import validate

sys.stdout.reconfigure(encoding="utf-8")
LLM = None   # กฎต้องไม่ตัดสินเอง → ส่งให้ Gemini

# (คำถาม, เส้นที่ต้องได้จากกฎ หรือ LLM, เหตุผล/ที่มา)
CASES = [
    # ── 3 กฎที่เก็บไว้ ──
    ("สวัสดีครับ", "NO_RETRIEVAL", "ทักทายล้วน"),
    ("ขอบคุณมากครับ", "NO_RETRIEVAL", "ขอบคุณล้วน"),
    ("01236611 คือวิชาอะไร", "SQL", "รหัสวิชาที่มีจริง"),
    ("วิชา 01236999 เรียนเกี่ยวกับอะไร", "SQL", "รหัสแบบ สจล. ที่ไม่มีจริง → ค้นแล้วตอบว่าไม่พบ (eval T01)"),
    ("ปี 1 เทอม 1 หลักสูตร 2569 เรียนอะไรบ้าง", "SQL", "ระบุเทอม+หลักสูตร"),
    # ── ทักทาย + คำถาม ต้องไม่ถูกทักกลับ (เพื่อนแก้ไว้ ห้ามพังซ้ำ) ──
    ("สวัสวดีครับ ค่าเทอมเท่าไร", LLM, "พิมพ์ผิด + มีคำถาม"),
    ("สวัสดีครับ เรียนที่นี่ดีไหม", LLM, "ทักทาย + คำถาม"),
    ("ขอบคุณครับ แล้วค่าเทอมเท่าไร", LLM, "ขอบคุณ + คำถามต่อ"),
    # ── เลข 8 หลักที่ไม่ใช่รหัสวิชา ──
    ("เบอร์ 01234567 ติดต่อใคร", LLM, "เบอร์โทร ไม่ใช่รหัสวิชา"),
    ("ปี 2569 รหัส 65010001", LLM, "รหัสนักศึกษา"),
    # ── สองคำถามในประโยคเดียว ──
    ("IoT เรียนเกี่ยวกับอะไร แล้วจบไปทำงานอะไรได้บ้าง", LLM, "เดิมตอบแค่เรื่องอาชีพ"),
    ("สาขานี้เรียนยากไหม ส่วนฝึกงานต้องทำที่ไหน", LLM, "สองเรื่อง"),
    ("01236611 เรียนเทอมไหน แล้วจบไปทำงานอะไรได้", LLM, "รหัสวิชา + อีกเรื่อง"),
    # ── กฎจับคำที่เคยตัดสินผิด (ตอนนี้ต้องให้ Gemini ตัดสิน) ──
    ("ค่าใช้จ่ายในการทำโปรเจกต์เยอะไหม", LLM, "ไม่ใช่ค่าเทอม"),
    ("เรียนเกี่ยวกับ line follower robot ไหม", LLM, "line ไม่ใช่ไลน์ติดต่อ"),
    ("ห้องแล็บอยู่ที่ไหน", LLM, "ไม่ใช่ที่ตั้งภาค"),
    ("ใกล้มหาลัยมีหออยู่ที่ไหน", LLM, "ไม่ใช่ที่ตั้งภาค"),
    ("เรียนแล้วเครียดไหม ติดต่อใครปรึกษาได้", LLM, "ไม่ใช่เบอร์ภาค"),
    ("ที่อื่นรับกี่คน", LLM, "มหาวิทยาลัยอื่น"),
    ("วิชาคณิตกี่หน่วยกิต", LLM, "หน่วยกิตวิชา ไม่ใช่หน่วยกิตรวม"),
    ("แล้ววิชานี้กี่หน่วยกิต", LLM, "หน่วยกิตวิชา ไม่ใช่หน่วยกิตรวม"),
    ("ประธานนักศึกษาคือใคร", LLM, "ประธาน เป็นชื่ออาจารย์ด้วย"),
    ("รองหัวหน้าห้องคือ", LLM, "ไม่ใช่รายชื่ออาจารย์"),
    ("อาชีพในฝันของผมคือหมอ เรียนได้ไหม", LLM, "ไม่ได้ถามอาชีพหลังจบ"),
    ("จบแล้วต่อโทได้ไหม", LLM, "ถาม ป.โท ไม่ใช่อาชีพ"),
    ("สหกิจหรือฝึกงานต่างกันไหม", LLM, "ไม่ใช่ตารางแผนการเรียน"),
    ("ปี 1 เทอม 2 หลักสูตร 2569 เรียนอะไร ค่าเทอมเท่าไร", LLM, "เทอม+หลักสูตร แต่ถามค่าเทอมด้วย"),
]

# ตรวจผลของ Gemini กับทะเบียน: (entities ที่ Gemini ส่งมา, ที่ต้องเหลือหลังตรวจ)
VALIDATE = [
    ({"person_names": ["พิกุนแก้ว"]}, "person_names", ["พิกุลแก้ว ตังติสานนท์"], "สะกดผิด → ชื่อจริง"),
    ({"person_names": ["อ.ปิติเขต"]}, "person_names", None, "มีคำนำหน้า → ชื่อจริง"),
    ({"person_names": ["สมชาย ใจดี"]}, "person_names", [], "ไม่มีในทะเบียน → ตัดทิ้ง"),
    ({"course_codes": ["01234567", "01236611"]}, "course_codes", ["01236611"], "เบอร์โทร → ตัดทิ้ง"),
    ({"course_codes": ["01236999"]}, "course_codes", ["01236999"], "รหัสแบบ สจล. ที่ไม่มีจริง → เก็บไว้ ให้ตอบว่าไม่พบ (T01)"),
]
VALIDATE_Q = {"เบอร์โทร → ตัดทิ้ง": "เบอร์ 01234567 กับวิชา 01236611"}


def main() -> int:
    bad = 0
    for q, want, why in CASES:
        r = fp.route(q)
        got = r["route"] if r else LLM
        ok = got == want
        bad += not ok
        print(f"{'✅' if ok else '❌'} {str(got or '→Gemini'):<13} {q}   ({why})"
              + ("" if ok else f"  ← ต้องได้ {want or '→Gemini'}"))

    print()
    for ent, key, want, why in VALIDATE:
        out = validate({"route": "SQL", "intent": "people", "program_filter": [], "entities": dict(ent)},
                       VALIDATE_Q.get(why, ""))
        got = out["entities"][key]
        ok = (got == want) if want is not None else (len(got) == 1 and "ปิติเขต" in got[0])
        bad += not ok
        print(f"{'✅' if ok else '❌'} ตรวจ {key}: {ent[key]} → {got}   ({why})")

    out = validate({"route": "SQL", "intent": "facts", "program_filter": ["bogus", "iot_bachelor_2569"],
                    "entities": {"fact_topics": ["fee", "nonsense"]}}, "ค่าเทอมเท่าไร")
    ok = out["program_filter"] == ["iot_bachelor_2569"] and out["entities"]["fact_topics"] == ["fee"]
    bad += not ok
    print(f"{'✅' if ok else '❌'} ตรวจรหัสหลักสูตร/หัวข้อปลอม → {out['program_filter']} {out['entities']['fact_topics']}")

    # Gemini เคยส่ง "หลักสูตร 2569 กี่หน่วยกิต" ไป facts ซึ่งไม่มีหน่วยกิต → ต้องถูกย้ายไปทะเบียนหลักสูตร
    out = validate({"route": "SQL", "intent": "facts", "program_filter": ["iot_bachelor_2569"],
                    "entities": {"fact_topics": ["duration"]}}, "หลักสูตร 2569 กี่หน่วยกิต")
    ok = out["intent"] == "program"
    bad += not ok
    print(f"{'✅' if ok else '❌'} ถามหน่วยกิตแต่ Gemini ให้ facts → ย้ายเป็น {out['intent']}")

    # eval M08: ถามหน่วยกิตรวมทั้งปี Gemini ให้ intent=course + ชื่อวิชา → ต้องถูกย้ายไปทะเบียนหลักสูตร
    out = validate({"route": "SQL", "intent": "course", "program_filter": ["iot_bachelor_2569"],
                    "entities": {"course_names": ["CALCULUS 1"]}},
                   "ปี 1 ทั้งปีของหลักสูตรไอโอที 2569 เรียนรวมกี่หน่วยกิต")
    ok = out["intent"] == "program" and not out["entities"]["course_names"]
    bad += not ok
    print(f"{'✅' if ok else '❌'} หน่วยกิตรวมทั้งปีแต่ Gemini ให้ชื่อวิชา → {out['intent']} (M08)")
    out = validate({"route": "SQL", "intent": "course", "program_filter": ["iot_bachelor_2569"],
                    "entities": {"course_names": ["คณิต"]}}, "วิชาคณิตหลักสูตร 2569 กี่หน่วยกิต")
    ok = out["intent"] == "course"
    bad += not ok
    print(f"{'✅' if ok else '❌'} ถามหน่วยกิตของวิชา → ต้องคงเป็น course ({out['intent']})")

    for sem, want in (("1", None), ("ปี 1", None), ("1/2", "1/2"), ("ALL", "ALL")):
        out = validate({"route": "SQL", "intent": "course", "program_filter": [],
                        "entities": {"semester": sem}}, "เรียนอะไร")
        ok = out["entities"]["semester"] == want
        bad += not ok
        print(f"{'✅' if ok else '❌'} ภาคเรียน '{sem}' → {out['entities']['semester']}")

    print("\nผ่านทั้งหมด" if not bad else f"\nไม่ผ่าน {bad} ข้อ")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

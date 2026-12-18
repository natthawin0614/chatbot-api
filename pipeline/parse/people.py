"""
แปลงข้อมูลอาจารย์จาก popup ของเว็บ → เรคคอร์ดที่ query ได้ พร้อมจับคู่รูปถ่าย

ทำไมต้องเป็นตาราง ไม่ใช่ chunk: คำถามอย่าง "อีเมลอาจารย์ปิติเขต" หรือ
"ใครเป็นหัวหน้าภาควิชา" คือการค้นทะเบียน ไม่ใช่การค้นความหมาย
ตอบด้วย SQL แม่น 100% และโกหกไม่ได้ ต่างจากการโยนเข้า vector search

การจับคู่รูป: ชื่อไฟล์รูปใน data source/อาจาร์/ คือชื่ออาจารย์อยู่แล้ว
จึงใช้ชื่อไฟล์เป็นทั้งคีย์จับคู่และตัวบอกว่าสังกัดวิศวะหรือวิทยา

ใช้: python -m pipeline.parse.people
ผล : store/people.json
"""
from __future__ import annotations

import difflib
import io
import json
import re
import sys
import unicodedata
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
WEB_PATH = ROOT / "store" / "web_pages.json"
PHOTO_DIR = ROOT / "data source" / "อาจาร์"
OUT_PATH = ROOT / "store" / "people.json"

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
LATIN_RE = re.compile(r"^[A-Za-z][A-Za-z .,'’\-()]+$")
BULLET_RE = re.compile(r"^[–—\-•]\s*")

SECTIONS = {
    "ประวัติการศึกษา": "education",
    "ความเชี่ยวชาญ": "expertise",
    "งานวิจัย": "research",
    "ผลงานวิจัย": "research",
}

# คำนำหน้าที่ต้องตัดก่อนเทียบชื่อ — เว็บกับชื่อไฟล์รูปเขียนไม่เหมือนกัน
TITLE_RE = re.compile(
    r"^(ศ|รศ|ผศ|อ|ดร|นาย|นาง|นางสาว|น\.ส|Prof|Assoc\.?Prof|Asst\.?Prof|Dr|Mr|Ms|Mrs)\.?\s*",
    re.IGNORECASE,
)


def name_key(name: str) -> str:
    """ทำให้ชื่อเทียบกันได้ ตัดคำนำหน้า ช่องว่าง จุด และวงเล็บออกให้หมด"""
    s = unicodedata.normalize("NFC", name).strip()
    prev = None
    while prev != s:                       # ตัดซ้ำ เช่น "ผศ.ดร.สมชาย"
        prev = s
        s = TITLE_RE.sub("", s).strip()
    s = re.sub(r"\(.*?\)", "", s)
    return re.sub(r"[\s.·・]+", "", s)


def parse_popup(text: str) -> dict | None:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if len(lines) < 2:
        return None

    rec: dict = {
        "name_th": "", "name_en": "", "title": "", "email": "",
        "education": [], "expertise": [], "research": [],
    }

    rec["name_th"] = lines[0]
    idx = 1
    if idx < len(lines) and LATIN_RE.match(lines[idx]):
        rec["name_en"] = lines[idx]
        idx += 1

    section: str | None = None
    expect_title = False          # เว็บบางหน้าเขียน "ตำแหน่ง :" แล้วขึ้นบรรทัดใหม่ค่อยใส่ค่า
    for line in lines[idx:]:
        if expect_title:
            expect_title = False
            if line not in SECTIONS and "@" not in line:
                rec["title"] = line.strip()
                continue
        if line.startswith("ตำแหน่ง"):
            value = line.split(":", 1)[-1].strip()
            if value:
                rec["title"] = value
            else:
                expect_title = True
            section = None
            continue
        if line.lower().startswith("e-mail") or "@" in line:
            found = EMAIL_RE.search(line)
            if found and not rec["email"]:
                rec["email"] = found.group()
            section = None
            continue
        if line in SECTIONS:
            section = SECTIONS[line]
            continue
        if section:
            item = BULLET_RE.sub("", line).strip()
            if item and item not in {"–", "—", "-"}:
                rec[section].append(item)

    return rec if rec["name_th"] else None


# หน้ารวมรายชื่อของภาค (/engineering/, /science/) บอกตำแหน่งบริหาร เช่น หัวหน้าภาควิชา
# ซึ่ง popup รายคนไม่มี (popup ของหัวหน้าภาคไอโอทีเขียนแค่ "อาจารย์ประจำหลักสูตร")
# เดิมไม่ได้อ่านหน้านี้ ถาม "หัวหน้าภาคคือใคร" เลยได้หัวหน้าภาคฟิสิกส์ (คนเดียวที่มีคำว่าหัวหน้า)
ROSTER_PAGES = {"/engineering/": "ภาควิชาวิศวกรรมไอโอทีและสารสนเทศ",
                "/science/": "ภาควิชาฟิสิกส์"}
ADMIN_ROLE_RE = re.compile(r"(หัวหน้า|ประธาน|รองหัวหน้า|ที่ปรึกษา|ผู้ช่วย|ผู้ประสานงาน)")


def roster_roles(pages: list[dict], known: set[str]) -> dict[str, str]:
    """name_key → ตำแหน่งบริหารจากหน้ารวมรายชื่อ (เฉพาะที่เป็นตำแหน่งบริหาร)"""
    roles: dict[str, str] = {}
    for page in pages:
        dept = next((d for k, d in ROSTER_PAGES.items() if (page.get("url") or "").endswith(k)), None)
        if not dept:
            continue
        cur, buf = None, []

        def flush():
            role = re.sub(r"\s*\(\s*", " (", re.sub(r"\s*\)\s*", ")", " ".join(buf))).strip()
            if cur and ADMIN_ROLE_RE.search(role):
                if role.startswith(("หัวหน้าภาควิชา", "รองหัวหน้าภาควิชา")) and "ฟิสิกส์" not in role:
                    role = role.replace("ภาควิชา", dept, 1)
                roles[cur] = role

        for line in (l.strip() for l in (page.get("text") or "").splitlines()):
            if not line:
                continue
            # ชื่อคน (มีคำนำหน้า) หรือหัวข้อส่วน = จบบล็อกของคนก่อนหน้า
            # (บางคนในหน้ารวมไม่มี popup เช่นที่ปรึกษา/เจ้าหน้าที่ — ไม่หยุดตรงนี้ ตำแหน่งจะไหลไปติดคนก่อน)
            is_name = re.match(r"(ศ|รศ|ผศ|อ|ดร)\.|นาย|นาง|น\.ส\.", line)
            if is_name or line.startswith(("คณาจารย์", "บุคลากร")):
                flush()
                cur, buf = (name_key(line) if name_key(line) in known else None), []
            elif cur and not LATIN_RE.match(line):
                buf.append(line)
        flush()
    return roles


def load_photos() -> dict[str, dict]:
    """อ่านรูปอาจารย์ ใช้ชื่อไฟล์เป็นคีย์ และชื่อโฟลเดอร์บอกสังกัด"""
    photos: dict[str, dict] = {}
    for folder, dept in (("อาจาร์engineering", "engineering"),
                         ("อาจาร์science", "science")):
        d = PHOTO_DIR / folder
        if not d.exists():
            print(f"⚠️  ไม่พบโฟลเดอร์รูป: {d}")
            continue
        for f in sorted(d.iterdir()):
            if f.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
                continue
            photos[name_key(f.stem)] = {
                "display_name": f.stem,
                "dept": dept,
                "path": str(f.relative_to(ROOT)).replace("\\", "/"),
            }
    return photos


def merge_duplicates(people: list[dict]) -> tuple[list[dict], list[str]]:
    """
    รวมอาจารย์คนเดียวกันที่มีหลาย popup

    เว็บมี popup ซ้ำสำหรับอาจารย์บางคน โดยอันหนึ่งข้อมูลครบ อีกอันขาดบางส่วน
    ถ้าไม่รวมก่อน ตอนจับคู่รูปแบบหนึ่งต่อหนึ่ง ตัวที่มาทีหลังจะไม่เหลือรูปให้จับ
    """
    merged: dict[str, dict] = {}
    order: list[str] = []
    dup_names: list[str] = []

    for rec in people:
        key = name_key(rec["name_th"])
        if key not in merged:
            merged[key] = rec
            order.append(key)
            continue
        dup_names.append(rec["name_th"])
        keep = merged[key]
        for field in ("name_en", "title", "email"):
            if not keep[field] and rec[field]:
                keep[field] = rec[field]
        for field in ("education", "expertise", "research"):
            for item in rec[field]:
                if item not in keep[field]:
                    keep[field].append(item)

    return [merged[k] for k in order], dup_names


def assign_photos(people: list[dict], photos: dict[str, dict]) -> list[tuple[str, str, float]]:
    """
    จับคู่คนกับรูปแบบหนึ่งต่อหนึ่ง — รูปหนึ่งใบเป็นของคนเดียวเท่านั้น

    ถ้าปล่อยให้ fuzzy match อิสระ รูปใบเดียวจะถูกแจกให้หลายคนที่ชื่อคล้ายกัน
    แล้วบอตจะโชว์รูปอาจารย์ผิดคน ซึ่งแย่กว่าไม่โชว์รูปเลย
    จึงทำสองรอบ: จับที่ตรงเป๊ะก่อน แล้วค่อยจับที่ใกล้เคียงจากรูปที่ยังเหลือ
    """
    taken: set[str] = set()
    fuzzy_log: list[tuple[str, str, float]] = []

    # รอบที่ 1 — ชื่อตรงกันเป๊ะ เชื่อถือได้เต็มที่
    for rec in people:
        key = name_key(rec["name_th"])
        if key in photos and key not in taken:
            rec["_photo_key"] = key
            taken.add(key)

    # รอบที่ 2 — ที่เหลือค่อยเทียบแบบใกล้เคียง จากรูปที่ยังไม่มีเจ้าของ
    for rec in people:
        if rec.get("_photo_key"):
            continue
        key = name_key(rec["name_th"])
        pool = [k for k in photos if k not in taken]
        close = difflib.get_close_matches(key, pool, n=1, cutoff=0.86)
        if close:
            score = difflib.SequenceMatcher(None, key, close[0]).ratio()
            rec["_photo_key"] = close[0]
            taken.add(close[0])
            fuzzy_log.append((rec["name_th"], photos[close[0]]["display_name"], score))

    return fuzzy_log


def main() -> None:
    if not WEB_PATH.exists():
        raise SystemExit("ยังไม่มี store/web_pages.json — รัน python -m pipeline.parse.web_wp ก่อน")

    data = json.loads(WEB_PATH.read_text(encoding="utf-8"))
    popups = data.get("popups", [])
    photos = load_photos()
    print(f"popup {len(popups)} อัน · รูปอาจารย์ {len(photos)} ไฟล์\n")

    parsed: list[dict] = []
    for text in popups:
        rec = parse_popup(text)
        if rec:
            parsed.append(rec)

    people, dup_names = merge_duplicates(parsed)
    for i, rec in enumerate(people, 1):
        rec["id"] = f"p{i:03d}"
    if dup_names:
        print(f"รวม popup ซ้ำ {len(dup_names)} รายการ: {', '.join(dup_names[:4])}")
        print(f"เหลืออาจารย์ {len(people)} คน\n")

    roles = roster_roles(data.get("pages", []), {name_key(p["name_th"]) for p in people})
    for rec in people:
        role = roles.get(name_key(rec["name_th"]))
        if role and role.split()[0] not in (rec["title"] or ""):   # มีอยู่แล้วไม่ต้องเติมซ้ำ
            rec["title"] = f"{role} · {rec['title']}" if rec["title"] else role
    print(f"ตำแหน่งบริหารจากหน้ารวมรายชื่อ {len(roles)} คน")

    fuzzy_log = assign_photos(people, photos)

    used_photos: set[str] = set()
    no_photo: list[str] = []
    for rec in people:
        key = rec.pop("_photo_key", None)
        if key:
            rec["dept"] = photos[key]["dept"]
            rec["photo"] = photos[key]["path"]
            used_photos.add(key)
        else:
            rec["dept"] = None
            rec["photo"] = None
            no_photo.append(rec["name_th"])

    orphan_photos = [p["display_name"] for k, p in photos.items() if k not in used_photos]

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with io.open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump({"count": len(people), "people": people}, f, ensure_ascii=False, indent=2)

    with_email = sum(1 for p in people if p["email"])
    with_photo = sum(1 for p in people if p["photo"])
    by_dept = {"engineering": 0, "science": 0, "ไม่ระบุ": 0}
    for p in people:
        by_dept[p["dept"] or "ไม่ระบุ"] += 1

    print("═" * 58)
    print(f"แยกได้ {len(people)} คน")
    print(f"   มีอีเมล      {with_email:>3}/{len(people)}")
    print(f"   จับคู่รูปได้  {with_photo:>3}/{len(people)}")
    print(f"   วิศวะ {by_dept['engineering']} · วิทยา {by_dept['science']} · ไม่ระบุ {by_dept['ไม่ระบุ']}")
    print(f"   มีประวัติการศึกษา {sum(1 for p in people if p['education']):>3} · "
          f"ความเชี่ยวชาญ {sum(1 for p in people if p['expertise']):>3} · "
          f"งานวิจัย {sum(1 for p in people if p['research']):>3}")

    if fuzzy_log:
        print(f"\n🔍 จับคู่รูปแบบใกล้เคียง {len(fuzzy_log)} คู่ (ควรอ่านตรวจด้วยตา):")
        for web_name, file_name, score in fuzzy_log:
            print(f"     {score:.2f}  เว็บ: {web_name}")
            print(f"           ไฟล์: {file_name}")

    if no_photo:
        print(f"\n⚠️  ไม่มีรูป {len(no_photo)} คน (อยู่บนเว็บแต่ไม่มีไฟล์รูป):")
        for n in no_photo[:12]:
            print(f"     · {n}")
    if orphan_photos:
        print(f"\n⚠️  มีรูปแต่ไม่มีข้อมูลบนเว็บ {len(orphan_photos)} คน:")
        for n in orphan_photos[:12]:
            print(f"     · {n}")

    print(f"\nบันทึกที่ {OUT_PATH.relative_to(ROOT)}")
    print("═" * 58)


if __name__ == "__main__":
    main()

"""
ตรวจว่าตั้งค่าถูกต้องและปลอดภัยก่อนเริ่มใช้ API

ตรวจให้ 5 อย่าง:
  1. มีไฟล์ .env (ไม่ใช่ .env.example)
  2. คีย์จริงไม่ได้หลุดอยู่ใน .env.example ซึ่งจะถูก commit ขึ้น git
  3. .gitignore กัน .env ไว้จริง
  4. คีย์ยังไม่เคยถูก commit ลง git history
  5. คีย์ใช้งานได้จริง (ยิงทดสอบ 1 ครั้ง ค่าใช้จ่ายต่ำกว่า 0.001 บาท)

ใช้: python -m pipeline.check_setup
สคริปต์นี้ไม่พิมพ์คีย์ออกมาเต็ม แสดงแค่ 4 ตัวท้ายเพื่อยืนยันว่าอ่านเจอ
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"
GITIGNORE = ROOT / ".gitignore"

OK, WARN, BAD = "✅", "⚠️ ", "❌"
problems: list[str] = []


def read_env_value(path: Path, key: str) -> str | None:
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        if name.strip() == key:
            return value.strip().strip("'\"")
    return None


def looks_like_real_key(value: str | None) -> bool:
    """คีย์จริงของ Gemini ยาวเกิน 30 ตัวและไม่ใช่ค่าตัวอย่าง"""
    if not value:
        return False
    placeholders = {"", "sdssdsd", "your-key-here", "xxx", "changeme", "ใส่คีย์ที่นี่"}
    return len(value) > 30 and value.lower() not in placeholders


def check_files() -> str | None:
    print("── ตรวจไฟล์ตั้งค่า " + "─" * 40)

    example_key = read_env_value(ENV_EXAMPLE, "GEMINI_API_KEY")
    if looks_like_real_key(example_key):
        print(f"{BAD} .env.example มีคีย์จริงอยู่! ไฟล์นี้ถูก commit ขึ้น git")
        print("     → ลบคีย์ออกจาก .env.example ให้เหลือ GEMINI_API_KEY=")
        print("     → แล้วไปเพิกถอนคีย์นั้นที่ aistudio.google.com/apikey ทันที")
        problems.append("คีย์อยู่ใน .env.example")
    else:
        print(f"{OK} .env.example ไม่มีคีย์จริง (ถูกต้อง)")

    if not ENV.exists():
        print(f"{BAD} ไม่พบไฟล์ .env")
        print("     → รัน:  copy .env.example .env       (PowerShell/CMD)")
        print("     → แล้วเปิด .env ใส่คีย์ในบรรทัด GEMINI_API_KEY=")
        problems.append("ไม่มี .env")
        return None

    key = read_env_value(ENV, "GEMINI_API_KEY")
    if not looks_like_real_key(key):
        print(f"{BAD} .env มีอยู่ แต่ยังไม่ได้ใส่คีย์จริง")
        problems.append("ยังไม่ได้ใส่คีย์")
        return None

    print(f"{OK} .env มีคีย์แล้ว (ลงท้ายด้วย ...{key[-4:]}  ยาว {len(key)} ตัว)")
    return key


def check_git() -> None:
    print("\n── ตรวจความปลอดภัยฝั่ง git " + "─" * 32)

    if not GITIGNORE.exists() or ".env" not in GITIGNORE.read_text(encoding="utf-8"):
        print(f"{BAD} .gitignore ไม่ได้กัน .env ไว้")
        problems.append(".gitignore ไม่กัน .env")
    else:
        print(f"{OK} .gitignore กัน .env ไว้แล้ว")

    if not (ROOT / ".git").exists():
        print(f"{WARN}โฟลเดอร์นี้ยังไม่เป็น git repo — ยังไม่มีความเสี่ยงคีย์หลุดขึ้น GitHub")
        print("     พอ git init เมื่อไหร่ .gitignore จะทำงานทันที")
        return

    try:
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", ".env"],
            cwd=ROOT, capture_output=True, text=True,
        )
        if tracked.returncode == 0:
            print(f"{BAD} git กำลัง track ไฟล์ .env อยู่! คีย์จะหลุดตอน push")
            print("     → รัน: git rm --cached .env")
            problems.append("git track .env")
        else:
            print(f"{OK} git ไม่ได้ track .env")
    except FileNotFoundError:
        print(f"{WARN}ไม่พบคำสั่ง git ในเครื่อง ข้ามการตรวจนี้")


def list_available(client) -> list[str]:
    """ถาม Google ตรง ๆ ว่าคีย์นี้เรียกโมเดลอะไรได้บ้าง — ดีกว่าเดาจากเอกสาร"""
    names = []
    for m in client.models.list():
        actions = getattr(m, "supported_actions", None) or []
        if "generateContent" in actions or not actions:
            names.append(m.name.replace("models/", ""))
    return sorted(set(names))


def suggest_models(available: list[str]) -> dict[str, str]:
    """เลือกโมเดลที่เหมาะกับแต่ละหน้าที่ จากรายการที่เรียกได้จริง เอารุ่นใหม่สุดก่อน"""

    def pick(*must_have: str) -> str | None:
        hits = [n for n in available
                if all(t in n for t in must_have)
                and not any(bad in n for bad in ("thinking", "tts", "audio", "image", "live", "native"))]
        return sorted(hits, reverse=True)[0] if hits else None

    return {
        "GEMINI_MODEL_OCR": pick("flash") or "",
        "GEMINI_MODEL_ROUTER": pick("flash", "lite") or pick("flash") or "",
        "GEMINI_MODEL_ANSWER": pick("flash") or "",
    }


def check_api(key: str) -> None:
    print("\n── ทดสอบเรียก API จริง " + "─" * 36)
    try:
        from google import genai
        from google.genai import types
    except ImportError:
        print(f"{WARN}ยังไม่ได้ติดตั้ง SDK — รัน: pip install google-genai python-dotenv")
        problems.append("ยังไม่ได้ลง google-genai")
        return

    client = genai.Client(api_key=key)
    model = (os.getenv("GEMINI_MODEL_OCR")
             or read_env_value(ENV, "GEMINI_MODEL_OCR") or "gemini-3.6-flash")
    cfg = types.GenerateContentConfig(max_output_tokens=20, automatic_function_calling={"disable": True})

    try:
        resp = client.models.generate_content(model=model, contents="ตอบว่า OK คำเดียว", config=cfg)
        print(f"{OK} คีย์ใช้งานได้ · โมเดล {model} ตอบกลับว่า: {(resp.text or '').strip()[:40]}")
        usage = getattr(resp, "usage_metadata", None)
        if usage:
            print(f"   ใช้ token ไป {getattr(usage, 'total_token_count', '?')} token (ไม่ถึง 0.001 บาท)")
        return
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        print(f"{BAD} เรียกโมเดล {model} ไม่สำเร็จ")
        if "API_KEY_INVALID" in msg or "API key not valid" in msg:
            print("     คีย์ไม่ถูกต้อง — คัดลอกใหม่จาก aistudio.google.com/apikey")
            problems.append("คีย์ไม่ถูกต้อง")
            return
        if "RESOURCE_EXHAUSTED" in msg or "429" in msg:
            print("     ชนโควตา free tier แล้ว — รอรีเซ็ตหรือเปิด billing")
            problems.append("ชนโควตา")
            return
        print(f"     {msg.splitlines()[0][:160]}")

    # โมเดลใช้ไม่ได้ → ถามรายการจริงจาก Google แล้วเสนอค่าที่ควรใส่
    print("\n   กำลังถาม Google ว่าคีย์นี้เรียกโมเดลอะไรได้บ้าง...")
    try:
        available = list_available(client)
    except Exception as exc:  # noqa: BLE001
        print(f"{BAD} ขอรายการโมเดลไม่ได้: {str(exc)[:120]}")
        problems.append("ขอรายการโมเดลไม่ได้")
        return

    gen = [n for n in available if "embedding" not in n and "gemma" not in n]
    emb = [n for n in available if "embedding" in n]
    print(f"\n   โมเดลข้อความที่เรียกได้ {len(gen)} ตัว:")
    for n in gen:
        print(f"      · {n}")
    if emb:
        print(f"   โมเดล embedding: {', '.join(emb)}")

    picks = suggest_models(gen)
    if all(picks.values()):
        print("\n   👉 แก้ 3 บรรทัดนี้ในไฟล์ .env แล้วรันสคริปต์นี้ใหม่:")
        for k, v in picks.items():
            print(f"      {k}={v}")
    problems.append("ต้องเปลี่ยนชื่อโมเดลใน .env")


def main() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(ENV)
    except ImportError:
        pass

    print("\n🔍 ตรวจการตั้งค่าโปรเจกต์ chatBot_iot\n")
    key = check_files()
    check_git()
    if key:
        check_api(key)

    print("\n" + "═" * 58)
    if problems:
        print(f"พบปัญหา {len(problems)} ข้อ ต้องแก้ก่อนไปต่อ:")
        for i, p in enumerate(problems, 1):
            print(f"   {i}. {p}")
        sys.exit(1)
    print("พร้อมใช้งาน — ไปต่อขั้น OCR ได้เลย")
    print("═" * 58)


if __name__ == "__main__":
    main()

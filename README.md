# NongAuanIoT — แชตบอตหลักสูตรภาควิชา IoTE, KMITL

ผู้ช่วยตอบคำถามเรื่องหลักสูตร รายวิชา การรับสมัคร และอาจารย์
ของภาควิชาวิศวกรรมระบบไอโอทีและสารสนเทศ สถาบันเทคโนโลยีพระจอมเกล้าเจ้าคุณทหารลาดกระบัง

ข้อมูลมาจากเอกสารหลักสูตรจริง 256 หน้า เว็บภาควิชา 43 หน้า และภาพผังหลักสูตร 3 ภาพ
ทุกคำตอบมีแหล่งอ้างอิงกำกับ ถ้าไม่มีข้อมูลระบบจะบอกตรง ๆ แทนการเดา

> 📐 อยากเข้าใจว่าโค้ดแต่ละไฟล์ทำอะไร → อ่าน [ARCHITECTURE.md](ARCHITECTURE.md)

---

## ผลวัดจริง

| ระบบ | ตอบถูก | เลือกเส้นทางถูก | เวลาเฉลี่ย |
|---|---|---|---|
| baseline (ไม่มี router) | 7/20 (35%) | — | 3.1 วิ |
| มี router · ปิด reranker | 14/20 (70%) | 17/20 | 2.7 วิ |
| **มี router + reranker** | **18/20 (90%)** | **19/20 (95%)** | 7.0 วิ |

คำถามต่อเนื่อง: เทิร์นที่ 2 ขึ้นไปตอบถูก 2/2 (ไม่ตกในเทิร์นหลัง)

---

## เริ่มใช้งานใน 5 ขั้น

### 1. ติดตั้ง

```bash
pip install -r requirements.txt
```

### 2. ขอ API key จาก Google

1. เข้า <https://aistudio.google.com/apikey> → **Create API key**
2. คัดลอกไฟล์ตั้งค่า แล้วใส่คีย์

```bash
copy .env.example .env      # Windows
notepad .env
```

ใส่คีย์ในบรรทัด `GEMINI_API_KEY=` (ไม่ต้องใส่เครื่องหมายคำพูด)

> ⚠️ `.env` เป็นไฟล์ข้อความธรรมดา **ไม่ได้เข้ารหัส** สิ่งที่ปกป้องคีย์คือ `.gitignore`
> ที่กันไม่ให้ไฟล์นี้ขึ้น git เท่านั้น เวลาส่งโปรเจกต์ให้คนอื่นให้ส่ง `.env.example` (ที่ว่างเปล่า)

### 3. ตรวจว่าตั้งค่าถูก

```bash
python -m pipeline.check_setup
```

สคริปต์นี้ตรวจให้ 5 อย่าง: มีไฟล์ `.env` · คีย์ไม่หลุดอยู่ใน `.env.example` · `.gitignore`
กัน `.env` แล้ว · git ไม่ได้ track `.env` · และคีย์เรียก API ได้จริง
**ไม่พิมพ์คีย์ออกมา** แสดงแค่ 4 ตัวท้าย

### 4. สร้างฐานข้อมูล

ผล OCR อยู่ใน git แล้ว ไม่ต้องเสียเงินรันซ้ำ แค่ประกอบร่าง:

```bash
python -m pipeline.index.chunker     # ตัดข้อความเป็น chunk       (~5 วินาที)
python -m pipeline.index.embed       # แปลงเป็นเวกเตอร์          (~6 นาที)
python -m pipeline.index.build_db    # รวมลง SQLite ไฟล์เดียว    (~5 วินาที)
```

ครั้งแรกจะดาวน์โหลดโมเดล embedding ~1.1 GB อัตโนมัติ

### 5. เปิดเซิร์ฟเวอร์

```bash
python -m app.main
```

รอ 30–40 วินาที (โหลดโมเดลครั้งเดียว) แล้วเปิด <http://localhost:8000>

---

## เปลี่ยนโมเดล Gemini

แก้ที่ `.env` **ไม่ต้องแตะโค้ด** แล้วรีสตาร์ตเซิร์ฟเวอร์

```ini
GEMINI_MODEL_OCR=gemini-3.5-flash-lite      # อ่านภาพ/หน้าสแกน  (ใช้ตอนรัน OCR เท่านั้น)
GEMINI_MODEL_ROUTER=gemini-3.5-flash-lite   # วิเคราะห์คำถาม + จัดอันดับเอกสาร
GEMINI_MODEL_ANSWER=gemini-3.5-flash-lite   # เขียนคำตอบ
```

### ⚠️ ระวังโควตา — สำคัญมาก

โควตา free tier **แยกกันตามโมเดล** และต่างกันมาก:

| โมเดล | RPM | RPD (ต่อวัน) | เหมาะกับ |
|---|---|---|---|
| `gemini-3.5-flash-lite` | 15 | **500** | ✅ ใช้ได้จริงทุกงาน |
| `gemini-3.1-flash-lite` | 15 | **500** | ✅ ทางเลือกสำรอง |
| `gemini-3.6-flash` | 5 | **20** | ❌ ตอบได้ ~10 คำถามก็หมดวัน |
| `gemini-3.8-flash` | 5 | 20 | ❌ เหมือนกัน |
| `gemini-2.5-flash` | 5 | 20 | ❌ และปิดรับผู้ใช้ใหม่แล้ว |

หนึ่งคำถามใช้ **2 เรียก** (router + ตอบ) ดังนั้น `flash-lite` = ถามได้ ~250 คำถาม/วันฟรี
ส่วน `3.6-flash` = ~10 คำถาม/วัน

> ตัวเลขนี้ดูของตัวเองได้ที่ <https://aistudio.google.com/rate-limit>
> เลือก project ให้ตรงกับคีย์ แล้วเปิดสวิตช์ **All models**

โควตารายวันรีเซ็ต **เที่ยงคืนเวลาแปซิฟิก = บ่าย 2 โมงเวลาไทย** (บ่าย 3 หลังต้นเดือน พ.ย.)

### เปลี่ยนโมเดล embedding

```ini
EMBED_MODEL=intfloat/multilingual-e5-base
```

| โมเดล | มิติ | RAM | หมายเหตุ |
|---|---|---|---|
| `intfloat/multilingual-e5-base` | 768 | ~1.2 GB | ✅ ที่ใช้อยู่ |
| `intfloat/multilingual-e5-small` | 384 | ~0.5 GB | เครื่อง RAM น้อย |
| `BAAI/bge-m3` | 1024 | ~2.5 GB | คุณภาพดีสุด แต่**ต้อง torch ≥ 2.6** |

**เปลี่ยนแล้วต้อง embed ใหม่** เพราะเวกเตอร์เดิมคนละโมเดลใช้ด้วยกันไม่ได้:

```bash
python -m pipeline.index.embed --model intfloat/multilingual-e5-small
```

---

## เปิด/ปิดส่วนต่าง ๆ

| อยากทำอะไร | คำสั่ง |
|---|---|
| ปิด reranker (เร็วขึ้น ~3 วิ แต่แม่นลง 20 จุด) | `python -m app.agent.pipeline "คำถาม" --no-rerank` |
| ทดสอบโดยไม่มี router (baseline) | `python -m app.gen.answer "คำถาม"` |
| ดูว่า router ตัดสินยังไงโดยไม่ตอบจริง | `python -m app.router.analyzer "คำถาม"` |
| ดูเฉพาะกฎ fast path (ไม่เรียก API เลย) | `python -m app.router.fastpath` |
| ค้นเอกสารดิบ ไม่ให้ LLM เรียบเรียง | `python -m app.retrieve.hybrid "คำถาม"` |
| ค้นทะเบียนตรง ๆ ไม่ผ่าน LLM | `python -m app.retrieve.sql_lookup course 01236611` |
| ดูผลเป็น JSON | `python -m app.agent.pipeline "คำถาม" --json` |

**ปิดการเรียก API ทั้งหมด** — ลบ `GEMINI_API_KEY` ออกจาก `.env`
ระบบจะถอยไปใช้เส้น VECTOR + คืนเอกสารดิบโดยไม่ล้ม (ใช้ debug ส่วนค้นหาได้)

---

## รันท่อข้อมูลใหม่ทั้งหมด

ทำเมื่อเอกสารต้นทางเปลี่ยน หรืออยากตรวจสอบซ้ำตั้งแต่ต้น

```bash
python -m pipeline.extract.triage        # ฟรี   ตัดสินว่าแต่ละหน้าสกัดยังไง
python -m pipeline.extract.text_layer    # ฟรี   ดึง 159 หน้าที่มี text layer
python -m pipeline.extract.vlm_ocr       # 💰    อ่าน 97 หน้าสแกนด้วย Gemini
python -m pipeline.extract.verify --fix  # ฟรี   ซ่อมตาราง + ตรวจรหัสวิชา
python -m pipeline.parse.web_wp          # ฟรี   ดึงเว็บภาควิชา 43 หน้า
python -m pipeline.parse.people          # ฟรี   แยกข้อมูลอาจารย์ 49 คน
python -m pipeline.parse.courses         # ฟรี   รวมรายวิชา 470 วิชา
python -m pipeline.index.chunker         # ฟรี
python -m pipeline.index.embed           # ฟรี   (โลคอล)
python -m pipeline.index.build_db        # ฟรี
```

**มีขั้นเดียวที่เสียเงินคือ `vlm_ocr`** ~10 บาท และผลถูก commit ไว้แล้ว
ปกติจึงไม่ต้องรันซ้ำ ถ้าจะรันจริงมันจะข้ามหน้าที่ทำแล้วให้เอง

ดูความคืบหน้าได้ตลอด (รันคู่ขนานได้ ไม่รบกวนงาน):
```bash
python -m pipeline.status
python -m pipeline.status --watch     # อัปเดตทุก 10 วินาที
```

---

## วัดผล

```bash
python -m eval.run_eval                  # ระบบเต็ม
python -m eval.run_eval --baseline       # ไม่มี router (เทียบ)
python -m eval.run_eval --no-rerank      # ปิด reranker (เทียบ)
```

ชุดคำถามอยู่ที่ `eval/golden_set.json` — เพิ่มข้อสอบได้เอง
ผลลัพธ์ออกที่ `reports/eval_*.json`

---

## แก้ปัญหาที่เจอบ่อย

| อาการ | สาเหตุและทางแก้ |
|---|---|
| `429 RESOURCE_EXHAUSTED` | โควตาหมด — เปลี่ยนเป็น `flash-lite` หรือรอบ่าย 2 โมง |
| `NOT_FOUND ... no longer available` | โมเดลถูกปิด — รัน `check_setup` มันจะลิสต์โมเดลที่ใช้ได้ให้ |
| `ยังไม่มี store/embeddings.npz` | ยังไม่ได้รัน `pipeline.index.embed` |
| โหลดโมเดลไม่ได้ (torch < 2.6) | ใช้ `multilingual-e5-base` แทน `bge-m3` |
| เซิร์ฟเวอร์ตอบช้ามากครั้งแรก | ปกติ — โหลดโมเดล 30–40 วิ ครั้งเดียวตอนสตาร์ท |
| ตอบว่าไม่มีข้อมูลทั้งที่ควรมี | ลอง `python -m app.retrieve.hybrid "คำถาม"` ดูว่าค้นเจอไหม แยกปัญหาว่าอยู่ที่ค้นหรือที่ตอบ |

---

## ข้อจำกัดที่ต้องรู้

1. **เส้น `LIVE_WEB` ยังไม่ได้ต่อข้อมูลสด** — คำถามเรื่องรอบ TCAS ปีล่าสุด ระบบจะบอกลิงก์ที่เชื่อถือได้แทนการเดา
2. **ผังหลักสูตรควบ 2 ปริญญามีตัวเลขขัดกันเอง** — ผลบวกหน่วยกิตบางเทอมไม่ตรงกับที่พิมพ์ไว้ท้ายคอลัมน์
   รายละเอียดอยู่ใน `store/curriculum_verified.json` ฟิลด์ `needs_human_check` ยังรอคนยืนยัน
3. **router ไม่เสถียร 100%** — ที่ temperature 0 ก็ยังเลือกเส้นทางต่างกันได้บ้าง (วัดได้ 95%)
4. **ข้อมูลอาจารย์เป็นข้อมูลบุคคลจริง** — ควรยืนยันกับภาควิชาก่อนเปิดใช้สาธารณะ

---

## ค่าใช้จ่าย

| รายการ | ครั้งเดียว | ต่อเดือน |
|---|---|---|
| OCR 97 หน้า (จ่ายไปแล้ว ผลอยู่ใน git) | ~10 บาท | — |
| Embedding + ค้นหา (โมเดลโลคอล) | 0 | 0 |
| ใช้งาน 100 คำถาม/วัน ด้วย flash-lite | — | **0 บาท** (อยู่ในโควตาฟรี) |
| ถ้าเกินโควตาฟรี | — | ~0.07 บาท/คำถาม |

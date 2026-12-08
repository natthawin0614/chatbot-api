# บันทึกการติดตั้งและแก้ไข — 7–8 ธ.ค. 2569

## สรุปสั้น
- ติดตั้งและรันแชตบอตได้ทั้ง 2 แบบ คือรันตรงบนเครื่อง (`.venv`) และรันผ่าน Docker
- ตอนนี้ตัวที่ใช้งานอยู่คือ **Docker** ที่ <http://localhost:8000> (container ชื่อ `nongauaniot`)
- แก้ไป 2 เรื่อง commit ไว้ใน branch `fix/docker-torch-stream-fallback` (commit `86e91c9`)
  **ยังไม่ได้ push ขึ้น GitHub**

---

## 1. สิ่งที่แก้ในโค้ด

### 1.1 Docker build ล้ม — torch เก่าเกินไป
- **อาการ:** `docker compose build` ล้มที่ขั้น embed ด้วย error `NameError: name 'nn' is not defined`
- **สาเหตุ:** `Dockerfile` ล็อก `torch==2.5.1` แต่ transformers 5.x ที่ pip ดึงมาตอนนี้ต้องใช้ torch ≥ 2.6
  ถ้า torch เก่ากว่านั้น transformers จะปิด PyTorch ทิ้งไปเลย
- **แก้:** เปลี่ยนเป็น `torch==2.15.0` ใน `Dockerfile` ซึ่งเป็นตัวเดียวกับที่รันผ่านในเครื่องแล้ว

### 1.2 คำตอบขาดกลางทาง "(ขออภัยครับ คำตอบขาดช่วงเพราะเซิร์ฟเวอร์ AI ของ Google ไม่ว่างชั่วคราว...)"
- **สาเหตุ:** Google ส่ง `503 UNAVAILABLE` มากลางคำตอบ เพราะโมเดล `gemini-3.5-flash-lite` มีคนใช้เยอะ
  โค้ดเดิมจะสลับไปใช้โมเดลสำรองได้เฉพาะเมื่อล้ม*ก่อน*ที่ตัวอักษรแรกจะขึ้นจอ
  ถ้าล้มหลังจากนั้นจะหยุดทันทีแล้วขึ้นข้อความขอโทษ
- **แก้:** เมื่อล้มกลางทาง ระบบจะส่งสัญญาณ `reset` แล้วให้โมเดลสำรอง (`gemini-3.1-flash-lite`)
  เขียนคำตอบใหม่ทั้งหมด หน้าเว็บจะล้างข้อความครึ่งเดียวทิ้ง และขึ้นว่า "เซิร์ฟเวอร์ AI ไม่ว่าง กำลังเขียนคำตอบใหม่..."
  ข้อความขอโทษจะเหลือเฉพาะกรณีที่ล้มทั้งสองโมเดล
- **ไฟล์ที่แก้:**
  - `app/gen/stream.py`: ส่ง `reset` แล้วไปใช้โมเดลสำรองต่อ
  - `app/web/index.html`: รับ `reset` แล้วล้างข้อความบนจอ
  - `app/main.py`: ไม่บันทึกข้อความครึ่งเดียวลงประวัติแชต
  - `app/agent/pipeline.py`: ตัวรวมคำตอบของ `/api/ask` และตอนวัดผลก็ล้างข้อความเมื่อได้ `reset`
- **ทดสอบ:** จำลองด้วย client ปลอม 3 กรณี (ตัวหลักล้ม / ล้มทั้งคู่ / ปกติ) ผ่านทุกกรณี
  ส่วนกรณีที่ Google ล้มกลางทางจริงบนหน้าเว็บยังไม่ได้เห็น เพราะสั่งให้เกิดเองไม่ได้

---

## 2. การตั้งค่าเครื่อง (ไม่ได้อยู่ใน git)
- สร้าง `.env` จาก `.env.example` แล้วใส่ `GEMINI_API_KEY` เอง ไฟล์นี้ไม่ขึ้น git เพราะ `.gitignore` กันไว้
- ติดตั้งแพ็กเกจจาก `requirements.txt` ลงใน `.venv` ซึ่งเป็น Python 3.11 และมี torch 2.15.0 แบบ CPU อยู่แล้ว
- สร้างฐานข้อมูลในเครื่องแล้ว ได้แก่ `store/chunks.json`, `store/embeddings.npz`, `store/iote.db`
- **Docker Desktop:** ตอนติดตั้งตั้งค่ามาเป็นตัวรันแบบ **Docker VMM** ซึ่งพัง
  (ขึ้น `read-only file system` และค้างที่ Starting the Docker Engine)
  แก้โดยเปลี่ยนเป็น **WSL 2** ที่ Settings → General → Virtual Machine Manager
- เทอร์มินัลที่เปิดไว้ก่อนติดตั้ง Docker จะหาคำสั่ง `docker` ไม่เจอ ให้เปิดเทอร์มินัลใหม่
  (ตัวโปรแกรมอยู่ที่ `C:\Users\ROG\AppData\Local\Programs\DockerDesktop\resources\bin`)

---

## 3. ผลวัด 20 คำถาม (`python -m eval.run_eval`)
วัดจากตัวที่รันในเครื่อง (embedding `bge-m3`) ผลละเอียดอยู่ที่ `reports/eval_router_2026-12-08.json`

| | README | ครั้งนี้ |
|---|---|---|
| ตอบถูก | 18/20 | **17/20 (85%)** |
| เลือกเส้นทางถูก | 19/20 | 17/20 |
| เวลาเฉลี่ย | 7.0 วิ | 5.8 วิ |
| คำถามต่อเนื่อง (เทิร์น 2+) | 2/2 | 2/2 |

ข้อที่ไม่ผ่าน:
- **q11, q17:** บอตถามกลับว่า "หลักสูตรไหนครับ" ซึ่งเป็นการทำงานของระบบถามกลับที่เพิ่มมาใหม่
  แต่ชุดคำถามทดสอบยังคาดหวังให้ตอบตรง ๆ ควรแก้ที่ชุดทดสอบมากกว่าตัวบอต
- **q20** ("หลักสูตรคอมพิวเตอร์และไอโอทีต่อเนื่อง เรียนกี่ปี"): router เลือกเส้นทาง SQL
  แล้วตอบมาแค่ชื่อหลักสูตร ไม่บอกว่าเรียนกี่ปี ข้อนี้เป็นจุดอ่อนจริงของบอต

---

## 4. ข้อสังเกตที่ยังไม่ได้แก้
- **ตัวรันในเครื่องกับ Docker ใช้โมเดล embedding คนละตัว:** `pipeline/index/embed.py` ตั้งค่าเริ่มต้นเป็น `BAAI/bge-m3`
  และไม่ได้อ่าน `EMBED_MODEL` จาก `.env` ส่วน Docker ใช้ `intfloat/multilingual-e5-base` ตามที่ README เขียน
  ผลค้นหาของสองแบบจึงอาจต่างกันเล็กน้อย
- **router ช้า:** บางครั้งรอ Google จนหมดเวลา (`504 DEADLINE_EXCEEDED`) ประมาณ 10 วินาที
  แล้วถอยไปค้นแบบ VECTOR คำตอบยังออกมาได้ แต่ข้อนั้นจะช้า
- `reports/eval_router_2026-12-08.json` และไฟล์ note นี้ยังไม่ได้ commit

---

## 5. คำสั่งที่ใช้บ่อย (รันในโฟลเดอร์โปรเจกต์)

```powershell
cd "C:\Users\ROG\Downloads\teachable\2_teachable\classify\chatbot-api"
```

| อยากทำอะไร | คำสั่ง |
|---|---|
| เปิดผ่าน Docker (build ใหม่ถ้าโค้ดเปลี่ยน) | `docker compose up -d --build` |
| ปิด Docker | `docker compose down` |
| ดู log ของ Docker | `docker compose logs -f` |
| รันตรงบนเครื่อง (ต้องปิด Docker ก่อน เพราะใช้พอร์ต 8000 เหมือนกัน) | `.\.venv\Scripts\python.exe -m app.main` |
| วัดผล 20 คำถาม | `.\.venv\Scripts\python.exe -m eval.run_eval` |
| ตรวจคีย์และการตั้งค่า | `.\.venv\Scripts\python.exe -m pipeline.check_setup` |
| ส่งขึ้น GitHub (ยังไม่ได้ทำ) | `git push -u origin fix/docker-torch-stream-fallback` |

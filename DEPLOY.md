# Deploy NongAuanIoT ขึ้นเซิร์ฟเวอร์ด้วย Docker

## สิ่งที่ต้องมี
- เครื่องที่มี Docker + Docker Compose (Linux, Windows หรือ Mac ก็ได้)
- RAM อย่างน้อย **2 GB** (โมเดลค้นหาใช้ประมาณ 1.2 GB) และพื้นที่ดิสก์ประมาณ **4 GB**
- API key ของ AI Techsure (`tsk_…`) สร้างที่ https://ai.techsure.xyz/portal/
- ไม่ต้องใช้ GPU

## ขั้นตอน (ครั้งแรก)
```bash
git clone https://github.com/natthawin0614/chatbot-api.git
cd chatbot-api

cp .env.example .env
nano .env                 # ใส่ TECHSURE_API_KEY=... (ค่าอื่นใช้ค่าเริ่มต้นได้)

docker compose up -d --build
```
- build ครั้งแรกใช้เวลาประมาณ **8–12 นาที** เพราะต้องสร้างดัชนีค้นหาจากเอกสารใน repo ขั้นตอนนี้ไม่เสียโควตา API
- เมื่อ build เสร็จ เปิด `http://<IP เซิร์ฟเวอร์>:8000` ได้เลย

เช็กว่าระบบพร้อม:
```bash
curl http://localhost:8000/api/health
# {"ok": true, "counts": {"programs": .., "courses": 470, "people": 49, "chunks": ..}}
docker compose logs -f    # ดู log
```

## อัปเดตเมื่อมีโค้ดใหม่
```bash
git pull
docker compose up -d --build
```
- ถ้าแก้แค่ไฟล์ใน `app/` จะ build เสร็จในไม่กี่วินาที เพราะ Docker ใช้ดัชนีเดิมที่ cache ไว้
- ถ้าแก้ข้อมูลใน `store/` หรือ `data source/` ระบบจะสร้างดัชนีใหม่ทั้งหมด

## ตั้งค่าที่ใช้บ่อย (ใน `.env`)
| ตัวแปร | ความหมาย |
|---|---|
| `TECHSURE_API_KEY` | **จำเป็น** |
| `TECHSURE_BASE_URL` / `TECHSURE_MODEL` | ที่อยู่ API และชื่อโมเดล (ปกติไม่ต้องแก้) |
| `ALLOWED_ORIGINS` | ใส่โดเมนของเว็บหน้าบ้านที่จะเรียก API ข้ามโดเมน เช่น `https://my-web.com` ถ้าใช้หน้าเว็บที่มากับระบบไม่ต้องตั้ง |
| `PUBLISH_PORT` | พอร์ตที่เปิดบนเครื่องเซิร์ฟเวอร์ (ค่าเริ่มต้น 8000) |

> ⚠️ ห้าม commit ไฟล์ `.env` ขึ้น git และห้ามส่งไฟล์นี้ในแชตสาธารณะ เพราะมี API key อยู่
> ถ้าเปิดให้คนนอกใช้ ควรวางเซิร์ฟเวอร์ไว้หลัง reverse proxy ที่มี HTTPS (เช่น Caddy หรือ Nginx) และคอยดูโควตาที่ https://aistudio.google.com/rate-limit
> ถ้าใช้ Nginx ต้องปิด `proxy_buffering` ไม่งั้นคำตอบจะไม่ทยอยขึ้นทีละคำ

### ตัวอย่าง Caddy (ได้ HTTPS อัตโนมัติ)
```
chat.example.com {
    reverse_proxy localhost:8000
}
```

---

# API

เอกสารแบบกดลองเรียกได้อยู่ที่ `http://<host>:8000/docs` (Swagger)

ทุกคำขอส่งเป็น JSON และไม่ต้องใช้ token
บทสนทนาจะต่อเนื่องได้ถ้าส่ง `session_id` เดิมกลับมาทุกครั้ง ถ้าไม่ส่ง ระบบจะสร้างห้องใหม่ให้
ความจำของแต่ละห้องเก็บใน RAM และหายเมื่อรีสตาร์ต หรือเมื่อห้องเงียบเกิน 1 ชั่วโมง

## `POST /api/ask` — ถามแล้วรอรับคำตอบทีเดียว
```bash
curl -X POST http://localhost:8000/api/ask \
  -H "Content-Type: application/json" \
  -d '{"message": "หลักสูตร 2569 กี่หน่วยกิต", "session_id": null}'
```
ตัวอย่างคำตอบ (ตัดมาบางส่วน):
```json
{
  "text": "หลักสูตร วศ.บ.วิศวกรรมระบบไอโอทีและสารสนเทศ (2569) มีหน่วยกิตรวม 138 หน่วยกิตครับ",
  "route": "SQL",
  "sources": [{"where": "ทะเบียนหลักสูตร · ...", "detail": "..."}],
  "images": [{"url": "/media/....jpg", "caption": "..."}],
  "session_id": "a1b2c3d4e5f6",
  "state": {"active_program": "iot_bachelor_2569", "turns": 2}
}
```
- `images[].url` เป็น path แบบสัมพัทธ์ ให้ต่อหน้าด้วย host เช่น `http://host:8000/media/...`
- ถ้าบอตถามกลับ (`route` = `"CLARIFY"`) จะมีฟิลด์ `clarify` เพิ่มมา เป็นรายการตัวเลือก เช่น `["ป.ตรี วิศวกรรม IoT (2569)", ..., "ดูภาพรวมทุกหลักสูตร"]` ให้ทำเป็นปุ่ม แล้วส่งข้อความของปุ่มที่ผู้ใช้กดกลับมาเป็น `message` พร้อม `session_id` เดิม

## `POST /api/ask/stream` — ทยอยรับคำตอบทีละคำ (Server-Sent Events)
body เหมือน `/api/ask` ทุกอย่าง แต่จะได้คำตอบกลับมาเป็นบรรทัด `data: {...}` ทีละบรรทัด แต่ละบรรทัดมีฟิลด์ `type` บอกชนิด:

| type | ความหมาย |
|---|---|
| `session` | `session_id` ของห้องนี้ (ส่งมาเป็นอันดับแรก) |
| `status` | สถานะระหว่างทำงาน เช่น กำลังค้น |
| `meta` | เส้นทางที่ router เลือก |
| `delta` | ข้อความคำตอบทีละชิ้น ให้เอาไปต่อกัน |
| `clarify` | บอตถามกลับ พร้อม `options` ให้ทำเป็นปุ่ม |
| `done` | จบคำตอบ พร้อม `sources`, `images`, `state` |
| `error` | เกิดข้อผิดพลาด |
| `end` | ปิดการเชื่อมต่อ |

ตัวอย่างเรียกจาก JavaScript:
```js
const res = await fetch("http://host:8000/api/ask/stream", {
  method: "POST",
  headers: {"Content-Type": "application/json"},
  body: JSON.stringify({message: "จบไปทำงานอะไร", session_id: sid}),
});
const reader = res.body.getReader();
const dec = new TextDecoder();
let buf = "";
while (true) {
  const {value, done} = await reader.read();
  if (done) break;
  buf += dec.decode(value, {stream: true});
  const lines = buf.split("\n\n"); buf = lines.pop();
  for (const line of lines) {
    const ev = JSON.parse(line.replace(/^data: /, ""));
    if (ev.type === "session") sid = ev.session_id;
    if (ev.type === "delta") answer += ev.text;
  }
}
```

## `POST /api/reset` — ล้างความจำของห้อง
```json
{"message": "", "session_id": "a1b2c3d4e5f6"}
```

## `GET /api/health` — เช็กว่าระบบพร้อมหรือไม่
ใช้ทำ health check หรือ monitoring ได้

## `GET /media/{path}` — รูปอาจารย์และแผนการเรียน

# ── NongAuanIoT — แชตบอตภาควิชา IoTE สจล. ─────────────────────────
# build ครั้งแรก ~8-12 นาที (ส่วนใหญ่คือแปลงเอกสารเป็นเวกเตอร์บน CPU)
# build ครั้งถัดไปถ้าแก้แค่โค้ดใน app/ จะเร็วมาก เพราะชั้นดัชนีถูก cache ไว้
FROM node:22-bookworm-slim AS frontend
WORKDIR /frontend
COPY Frontend/package.json Frontend/package-lock.json ./
RUN npm ci
COPY Frontend/ ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/.hf \
    HOST=0.0.0.0 \
    PORT=8000

WORKDIR /app

# 1) torch แบบ CPU ก่อน — ถ้าปล่อยให้ sentence-transformers ดึงเอง จะได้รุ่น CUDA ใหญ่หลาย GB
#    ต้อง >= 2.6 เพราะ transformers รุ่นใหม่ปิด PyTorch ทิ้งถ้าเก่ากว่านั้น (build จะล้มที่ขั้น embed)
RUN pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu

COPY requirements-serve.txt .
RUN pip install -r requirements-serve.txt

# 2) สร้างดัชนีค้นหาตอน build (ไม่ต้องใช้ API key)
#    คัดลอกเฉพาะสิ่งที่ใช้สร้างดัชนี แก้โค้ด app/ ทีหลังจะได้ไม่ต้อง embed ใหม่
ARG EMBED_MODEL=intfloat/multilingual-e5-base
COPY pipeline/ pipeline/
COPY store/ store/
COPY ["data source/", "data source/"]
RUN python -m pipeline.index.chunker \
 && python -m pipeline.index.embed --model ${EMBED_MODEL} \
 && python -m pipeline.index.build_db

# 3) โค้ดเซิร์ฟเวอร์
COPY app/ app/
# เวกเตอร์ชื่อวิชา (ค้นวิชาตามความหมาย) — สร้างตอน build เซิร์ฟเวอร์จะได้ไม่ต้องสร้างตอนสตาร์ท
RUN python -m app.retrieve.course_match "วิชาเขียนโค้ด"
COPY --from=frontend /frontend/dist/ /app/Frontend/dist/

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/api/health', timeout=4)"

# รัน 1 process เท่านั้น: ความจำของบทสนทนาเก็บใน RAM ถ้าแยกหลาย worker แต่ละตัวจะจำไม่ตรงกัน
CMD ["python", "-m", "app.main"]

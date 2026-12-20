# NongAuanIoT frontend

React + TypeScript + Vite frontend (เดิมย้ายมาจาก app/web/index.html · หน้าตาปัจจุบันตามแบบ Figma "AI Chatbot UI").

Run npm install then npm run dev. FastAPI must run on port 8000.
To connect to the Pi, create .env.local with API_PROXY_TARGET=http://PI-IP:8000.
Development proxies /api, /media and /static to that backend.

Run npm run build to create dist/. Serve that directory with your static host.
Production must route /api, /media and /static to FastAPI, or set
VITE_API_BASE_URL before building and configure ALLOWED_ORIGINS on FastAPI
for the frontend origin. Never put Gemini keys or Tunnel tokens in VITE variables.
FastAPI now serves Frontend/dist/index.html at / and bundles at /assets.
The old app/web/index.html has been removed; app/web/ is still mounted at /static (mascot.png).
For local production-style use: npm ci, npm run build, then run python -m app.main from the repository root.
Docker builds React in a Node stage and copies only dist into the Python image.
After transferring these changes to the Pi, run docker compose up -d --build.
Keep the existing Pi .env and cloudflared service configuration when updating.

The streaming hook handles session, status, meta, delta, clarify, done, error,
and end events. Markdown tables use react-markdown and remark-gfm; raw HTML
is not executed. Conversation state remains on the backend.

## หน้าตา (ตามแบบ Figma "AI Chatbot UI")
- หน้าเริ่ม (`StartScreen`) → พอถามคำแรกเปลี่ยนเป็นหน้าแชต (`Chatbotwindow`)
- เมนูฟันเฟือง (`SettingsMenu`): Dark mode · วิธีใช้ · เริ่มบทสนทนาใหม่
- สีทั้งหมดอยู่ใน `src/style.css` บนสุด (ตรงกับตัวแปร Figma "NongAuan Theme" ชุด Light/… และ Dark/…)
  โหมดมืดสลับด้วย `data-theme="dark"` บน `<html>` และจำค่าที่เลือกไว้ใน localStorage (`iote_theme`)
- โลโก้ภาควิชา: export ชิ้น "KMITL Logo" จาก Figma เป็น `src/assets/iote-logo.svg` (หรือ .png)
  แล้ว build ใหม่ จะขึ้นในหน้าเริ่มเอง — ถ้าไม่มีไฟล์จะแสดงชื่อ NongAuanIoT แทน

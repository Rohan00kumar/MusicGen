# AutoTune AI Studio

**Zero-cost, autonomous AI music generation and YouTube publishing system.**

AutoTune AI Studio automates daily YouTube trend research, original music concept & lyrics planning, music generation (**Suno AI free-tier adapter → local MIT-licensed ACE-Step 1.5 fallback**), audio analysis & loudness normalization, **16:9 cinematic poster generation** (**FLUX.1 Schnell / SDXL via local ComfyUI**), OCR/quality validation, **1080p MP4 video rendering** (**FFmpeg**), thumbnail generation (**Pillow**), YouTube SEO metadata, rights & policy gating, private YouTube uploads with synthetic-content disclosure, human approval, scheduling, Telegram alerts, and analytics feedback.

> **Primary Rule:** `ZERO_COST_MODE=true` and `ALLOW_PAID_APIS=false` are enforced by the dedicated `CostGuardService` before every provider call.

---

## Architecture

```text
Daily Schedule Trigger (07:00 AM IST / n8n or built-in scheduler)
        |
        v
YouTube Trend Research (YouTube Data API v3, cached)
        |
        v
Gemini Flash Content Planning & Lyrics (google-genai free tier, Pydantic JSON)
        |
        v
Suno AI Free Adapter -> Authorized export check -> ACE-Step 1.5 Local Fallback (MIT)
        |
        v
Audio Quality Analysis & -14 LUFS Normalization (Librosa / NumPy WAV + FFmpeg)
        |
        v
Gemini Poster Planning -> ComfyUI (FLUX.1 Schnell Apache 2.0 / SDXL) -> Image QA & OCR
        |
        v
FFmpeg 1080p Video Rendering (5 Templates: Cinematic, Visualizer, Lo-fi, Dark Fantasy, Lyrics)
        |
        v
Pillow 1280×720 Thumbnail Generation + Gemini SEO + Rights & Policy Gate
        |
        v
YouTube Data API v3 Private Upload (containsSyntheticMedia=true, duplicate hash guard)
        |
        v
Human Approval / Scheduled Publish (18:00 IST) -> Analytics Loop (22:00 IST) -> Telegram
```

---

## Verified Free-Tier & Licensing Notes

| Component | License / Tier | Verified Limitation / Policy |
|---|---|---|
| **Google Gemini (`google-genai`)** | Free tier via Google AI Studio | Flash models (`gemini-2.5-flash`, `gemini-2.0-flash`) free with RPM/RPD rate limits. Pro models blocked by `CostGuard`. |
| **Suno AI** | Free tier | **No public self-serve consumer API.** Free-tier tracks are **non-commercial only** and exports are metered. AutoTune AI Studio never sends cookies to third-party downloaders and never bypasses DRM. Automatically falls back to **ACE-Step 1.5**. |
| **ACE-Step 1.5** | **MIT License** (commercial use allowed) | Official repo: `https://github.com/ACE-Step/ACE-Step-1.5`. Runs REST API (`POST /release_task`, `POST /query_result`). Hardware: `<4 GB VRAM` aggressive offload, `8–12 GB` recommended, `12–24+ GB` for XL 4B. |
| **FLUX.1-schnell (ComfyUI)** | **Apache 2.0** (commercial use allowed) | 4-step fast generation via `http://127.0.0.1:8188/prompt`. **SDXL Base 1.0** (Open RAIL++-M) configured as fallback. |
| **YouTube Data API v3** | Free Google Cloud project | Default 10,000 units/day general pool; `videos.insert` costs **1 unit** in a separate 100/day upload bucket. Supports `status.containsSyntheticMedia = true`. |
| **FFmpeg / Pillow / OpenCV / Librosa** | Open Source | Local zero-cost media processing. |
| **Self-hosted n8n** | Sustainable Use License | Local automation via Docker Compose (`http://localhost:5678`). |

> **Cost transparency:** Subscription cost = **₹0 / \$0**. Local electricity, internet, and your existing PC/GPU hardware are separate from API/subscription billing.

---

## Hardware Inspection (This Machine)

Detected during setup:
- **OS:** Windows 11/10 build 26300 (64-bit)
- **CPU:** 8 logical cores
- **RAM:** 7.33 GB total (< 12 GB recommended for local diffusion/music models)
- **GPU:** No NVIDIA CUDA GPU detected (`nvidia-smi` unavailable)
- **Free Disk (D:):** ~33.7 GB free
- **FFmpeg:** Not currently installed on PATH — install via `winget install Gyan.FFmpeg` or `pip install imageio-ffmpeg`.

**Recommended workflow on this hardware:**
1. Run the FastAPI backend, React dashboard, SQLite DB, n8n, Trend Research, Gemini Planning, and dry-run/FFmpeg rendering locally (all lightweight).
2. For production AI music/posters: point `ACE_STEP_API_URL` and `COMFYUI_API_URL` to a self-hosted GPU workstation on your LAN, **or** import authorized audio/artwork manually via **Music Library → Import Authorized Audio**.
3. Do **not** download multi-GB FLUX/ACE-Step weights onto this 7.3 GB CPU-only machine without confirming available RAM/disk.

---

## Project Structure

```text
├── frontend/          # React 18 + Vite + Tailwind CSS dark-mode dashboard (8 pages)
├── backend/
│   ├── app/
│   │   ├── api/       # FastAPI REST endpoints
│   │   ├── models/    # SQLAlchemy 2.0 ORM (14 tables)
│   │   ├── providers/ # Gemini, Suno, ACE-Step 1.5, ComfyUI, YouTube Data API v3
│   │   ├── schemas/   # Strict Pydantic v2 validation schemas
│   │   ├── services/  # CostGuard, TrendResearch, AudioImport, Analyzer, Poster, Video, Thumbnail, SEO, License, Analytics, Telegram
│   │   ├── workflows/ # Persistent 15-state PipelineOrchestrator
│   │   └── workers/   # Asia/Kolkata DailyScheduler
│   ├── alembic/       # Database migrations
│   └── tests/         # Pytest unit & integration tests
├── n8n/               # Importable workflows: daily_pipeline.json, analytics_pipeline.json, error_handler.json
├── prompts/           # Editable Gemini prompt templates
├── outputs/           # Generated music, posters, videos, thumbnails
├── database/          # SQLite DB & Fernet encryption key (gitignored)
├── scripts/           # setup_windows.ps1, setup_linux.sh, start.ps1, start.sh
└── docker-compose.yml # Backend, Frontend, and self-hosted n8n
```

---

## Quick Start (Windows PowerShell)

### 1. Setup
```powershell
.\scripts\setup_windows.ps1
```
Or manually:
```powershell
Copy-Item .env.example .env
python -m pip install -r backend\requirements.txt
cd backend; python -m alembic upgrade head; cd ..
cd frontend; npm install; cd ..
```

### 2. Install FFmpeg (required for MP4 rendering & loudness normalization)
```powershell
winget install Gyan.FFmpeg
```
*(Restart your terminal afterwards so `ffmpeg` and `ffprobe` are on PATH.)*

### 3. Start Backend & Dashboard
```powershell
.\scripts\start.ps1
```
Or manually in two terminals:
```powershell
# Terminal 1 — FastAPI Backend
cd backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2 — React Dashboard
cd frontend
npm run dev
```

Open:
- **Dashboard:** http://localhost:5173
- **API Docs (Swagger):** http://127.0.0.1:8000/docs
- **Health Check:** http://127.0.0.1:8000/api/health

### 4. Optional: Self-Hosted n8n (Docker Compose)
```powershell
docker compose up -d n8n
```
Open http://localhost:5678 and import the 3 workflows from `n8n/`:
- `daily_pipeline.json` (07:00 AM IST)
- `analytics_pipeline.json` (10:00 PM IST)
- `error_handler.json` (Telegram alerts)

---

## Quick Start (Linux)
```bash
chmod +x scripts/setup_linux.sh scripts/start.sh
./scripts/setup_linux.sh
./scripts/start.sh
```

---

## Manual Authorization Setup

1. **Google Gemini Free Tier:** Create a free key at Google AI Studio and paste it into `GEMINI_API_KEY` (via **Settings** UI or `.env`).
2. **YouTube Data API v3 & OAuth 2.0:**
   - Enable **YouTube Data API v3** and **YouTube Analytics API** in Google Cloud Console (free).
   - Create an **OAuth 2.0 Web Application Client** with redirect URI: `http://127.0.0.1:8000/api/youtube/oauth/callback`.
   - Save `YOUTUBE_API_KEY`, `YOUTUBE_CLIENT_ID`, and `YOUTUBE_CLIENT_SECRET` in **Settings** (encrypted at rest via Fernet).
   - Click **Connect YouTube OAuth** in **Publishing Studio**.
3. **Telegram Notifications (Optional, Free):** Create a bot via `@BotFather`, get your chat ID, and save `TELEGRAM_BOT_TOKEN` & `TELEGRAM_CHAT_ID` in **Settings**.
4. **ACE-Step 1.5 (Optional Local Music Server):**
   ```bash
   git clone https://github.com/ACE-Step/ACE-Step-1.5.git
   cd ACE-Step-1.5 && uv sync && uv run acestep-api
   ```
5. **ComfyUI (Optional Local Poster Server):** Start ComfyUI on `http://127.0.0.1:8188` with `flux1-schnell-fp8.safetensors` (Apache 2.0) in `models/unet/`, `clip_l.safetensors` + `t5xxl_fp8_e4m3fn.safetensors` in `models/clip/`, and `ae.safetensors` in `models/vae/`.

> **Important:** Vercel may optionally host `frontend/` only. Never run FFmpeg, ComfyUI, or ACE-Step on serverless functions.

---

## Running Tests

```powershell
# Backend tests (Pytest)
python -m pytest backend/tests/test_autotune.py -v

# Frontend tests & production build (Vitest + Vite)
cd frontend
npm test
npm run build
```

---

## Troubleshooting

- **`FFmpeg binary not found`:** Install FFmpeg (`winget install Gyan.FFmpeg` / `sudo apt install ffmpeg`) or `pip install imageio-ffmpeg`, or set `FFMPEG_PATH` in `.env`.
- **`ACE-Step unavailable` / `WAITING_FOR_AUDIO`:** Either start the ACE-Step 1.5 API server (`ACE_STEP_API_URL`) or import an authorized MP3/WAV file in **Music Library**.
- **`ComfyUI unavailable`:** Start ComfyUI on port `8188`, or toggle **Dry-run mode** to test pipeline flow with clearly labeled fixture posters.
- **`CostGuard blocked provider`:** Expected behavior whenever a paid provider, non-Flash model, or exhausted daily quota is detected. Check `/api/cost-guard` or **Overview**.
- **YouTube private-upload restriction:** Unverified Google Cloud projects keep API uploads private until audited. Human approval is enabled by default (`AUTO_PUBLISH=false`).

# JARVIS — Personal AI Calling Assistant (India: Tamil, English & Tanglish)

JARVIS is a production-oriented personal AI calling assistant built with **FastAPI**, **SQLAlchemy** (SQLite locally, PostgreSQL/Supabase ready), **Groq LLM**, **APScheduler**, **LiveKit Agents**, configurable **STT/TTS** (Sarvam AI / Deepgram / ElevenLabs / Cartesia), and **Exotel** for outbound mobile phone calls in India.

> **Important:** Local development uses `TELEPHONY_PROVIDER=mock` by default. Normal mobile phone calls will **not** be placed until you configure your Exotel India account, complete KYC/DLT/ExoML setup, set `TELEPHONY_PROVIDER=exotel`, and explicitly enable `call_consent_enabled` in settings.

---

## Project Structure

```text
jarvis/
├── backend/          # FastAPI app, config, auth, schemas, API routers
├── database/         # SQLAlchemy models & SQLite/PostgreSQL session layer
├── services/         # Groq AI brain, IST timezone utils, guardrails, APScheduler, LiveKit voice agent
├── integrations/     # Exotel + Mock telephony, STT/TTS factories, permission-controlled tools
├── frontend/         # Responsive web dashboard
├── tests/            # Automated pytest suite
├── .env.example      # Environment variable template (never commit .env)
├── requirements.txt
└── README.md
```

---

## Quick Start (Local Development)

1. **Create a virtual environment and install dependencies:**
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. **Configure environment variables:**
   ```bash
   cp .env.example .env
   ```
   Edit `.env` and set `JARVIS_API_TOKEN` and `API_SECRET_KEY` (and `GROQ_API_KEY` if you have one; a deterministic fallback NLU works locally when `GROQ_API_KEY` is empty).

3. **Run automated tests:**
   ```bash
   pytest -v
   ```

4. **Start the FastAPI server & dashboard:**
   ```bash
   uvicorn backend.app:app --host 0.0.0.0 --port 8000 --reload
   ```
   Open `http://localhost:8000` in your browser and enter your `JARVIS_API_TOKEN` in the top-right **Connect** bar.

---

## Required API Keys, Accounts & Approximate Costs

| Service | Purpose | Account / Setup | Typical Cost |
| :--- | :--- | :--- | :--- |
| **Groq** | Fast LLM (`llama-3.3-70b-versatile`) for Tamil/English/Tanglish NLU & dialogue | [console.groq.com](https://console.groq.com) (`GROQ_API_KEY`) | Free tier available; pay-as-you-go per million tokens (~$0.59–$0.79/1M tokens) |
| **Exotel (India)** | Outbound PSTN mobile calls in India + ExoML/Voicebot | [exotel.com](https://exotel.com) (Indian business/individual KYC + ExoPhone virtual number + `EXOTEL_*` keys) | Monthly ExoPhone rental + per-minute Indian PSTN call charges |
| **LiveKit** | Real-time voice room, VAD, barge-in/interruptions, SIP bridge | [cloud.livekit.io](https://cloud.livekit.io) or self-hosted (`LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`) | Free developer tier on LiveKit Cloud; usage-based beyond quota |
| **Sarvam AI** *(recommended for Tamil/Tanglish)* | Indian-accented Tamil & English STT (`saaras`) + TTS (`bulbul`) | [sarvam.ai](https://www.sarvam.ai) (`SARVAM_API_KEY`) | Free starter credits; pay-per-minute/character |
| **Deepgram / ElevenLabs / Cartesia** *(optional)* | Alternative STT/TTS providers | Provider dashboards | Free tier / usage-based |
| **Supabase / PostgreSQL** *(production DB)* | Managed PostgreSQL | [supabase.com](https://supabase.com) (`DATABASE_URL`) | Free tier available |

---

## Migrating from SQLite to PostgreSQL / Supabase

1. Uncomment `psycopg2-binary` in `requirements.txt` and install it:
   ```bash
   pip install psycopg2-binary
   ```
2. Update `DATABASE_URL` in `.env`:
   ```env
   DATABASE_URL=postgresql+psycopg2://postgres:YOUR_PASSWORD@db.YOUR_PROJECT.supabase.co:5432/postgres?sslmode=require
   ```
3. Restart the FastAPI app — `init_db()` creates all tables automatically in PostgreSQL, and APScheduler's `SQLAlchemyJobStore` persists scheduled jobs in PostgreSQL.

---

## Deploying Exotel + LiveKit for Real Mobile Calls

1. Host the FastAPI backend on a public HTTPS domain (e.g. Render, Railway, Fly.io, or a VPS with Nginx/Caddy) and set `PUBLIC_BASE_URL=https://your-domain.com`.
2. In **Exotel Dashboard**:
   - Complete KYC and purchase an **ExoPhone** (Indian virtual number).
   - Create an **App / ExoML Flow** pointing to `https://your-domain.com/api/webhooks/exotel/exoml` (or Exotel Voicebot/SIP trunk connected to LiveKit SIP).
   - Copy `EXOTEL_API_KEY`, `EXOTEL_API_TOKEN`, `EXOTEL_ACCOUNT_SID`, `EXOTEL_CALLER_ID`, and `EXOTEL_APP_ID` into `.env`.
3. Set `TELEPHONY_PROVIDER=exotel` in `.env`.
4. Start the LiveKit voice worker alongside the FastAPI server.
5. In the JARVIS dashboard **Settings & Consent** tab, enter your `+91...` mobile number and explicitly check **Enable Outbound Call Consent**.

# 🚀 KOYEB DEPLOYMENT & PRODUCTION RUNBOOK

> **VIP REACTION & CHATBOT (Anshika Engine)**  
> **Author & Creator:** [Amrit Raj (@Villanns)](https://t.me/Villanns)  
> **Instagram:** [@ex_amrit](https://instagram.com/ex_amrit) | **Snapchat:** [@ex_amrit](https://snapchat.com/add/ex_amrit)  
> **Support:** [@amrit_feel](https://t.me/amrit_feel) | **Updates:** [@privatethink](https://t.me/privatethink)

---

## 1. Quick One-Click Deployment (Recommended)

Click the deployment badge below to launch directly onto Koyeb:

[![Deploy to Koyeb](https://www.koyeb.com/static/images/deploy/button.svg)](https://app.koyeb.com/deploy?type=git&repository=github.com/amritraj78/chatbot&branch=main&name=chatbot)

---

## 2. Manual Step-by-Step GitHub Setup

### Step 1: Fork or Push Repository
Fork this repository or push your clone to your own GitHub account:
```bash
git remote set-url origin https://github.com/YOUR_USERNAME/chatbot.git
git push -u origin main
```

### Step 2: Create a Koyeb Web Service
1. Log in to your [Koyeb Console](https://app.koyeb.com/).
2. Click **Create Service** -> Select **GitHub**.
3. Choose your repository: `chatbot`.
4. Choose the branch: `main`.
5. Choose Service Type: **Web Service**.

### Step 3: Configure Build & Runtime
- **Builder:** Select **Dockerfile**.
  - The repository's optimized `Dockerfile` sets up a lightweight non-root Python runtime with Kurigram, pre-compiles source files, and exposes port `8000` with built-in `/health` checks.
- **Instance Size:** `Free` (Nano) or `Standard` (Micro / 512MB RAM).
- **Regions:** Select nearest region (e.g., `fra` Frankfurt or `was` Washington).

### Step 4: Environment Variables Configuration
In the **Environment variables** section, add the following key-value pairs:

| Variable | Required | Description | Example / Recommendation |
| :--- | :--- | :--- | :--- |
| `BOT_TOKEN` | **YES** | Telegram Bot Token from [@BotFather](https://t.me/BotFather) | `123456789:ABCdefGhIJKlm...` |
| `OWNER_ID` | **YES** | Numeric ID of Bot Owner | `123456789` |
| `API_ID` | Recommended | Telegram API ID from [my.telegram.org](https://my.telegram.org) | `12345678` |
| `API_HASH` | Recommended | Telegram API Hash from [my.telegram.org](https://my.telegram.org) | `0123456789abcdef...` |
| `PORT` | Optional | Web server port (platform-injected on Render/Koyeb; leave unset) | Platform-injected (local default `8000`) |
| `KOYEB_PUBLIC_URL`| Optional | Koyeb public service URL for keep-alive ping & WebApp | `https://vip-reaction-bot-xyz.koyeb.app` |
| `GROQ_API_KEY` | Optional | Groq API Key (`openai/gpt-oss-20b`, `openai/gpt-oss-120b`, `qwen/qwen3.8-27b`) | From [Groq Console](https://console.groq.com) |
| `GEMINI_API_KEY` | Optional | Google Gemini API Key (`gemini-3.8-flash` / `3.5-flash-lite` / `3.1-flash-lite`) | From [Google AI Studio](https://aistudio.google.com) |
| `NVIDIA_API_KEY` | Optional | NVIDIA NIM API Key (`google/gemma-3-12b-it` / `nemotron-3.5-lightning`) | From [NVIDIA Build](https://build.nvidia.com) |
| `MONGO_URL` | Optional | MongoDB Atlas URI (or comma-separated primary list) | Leave blank for built-in In-Memory + SQLite + Telegram DB |
| `MONGO_URLS` / `MONGO_URL_1..7` | Optional | Multi-cluster MongoDB Atlas pool (`user_id % N` sharding) | Spreads user graphs & histories across multiple free 512MB clusters |
| `DATABASE_GROUP` | Optional | Group ID for backup stream | `-1001234567890` |
| `DATABASE_CHANNEL`| Optional| Channel username for backup stream | `your_backup_channel` |
| `OWNER_USERNAME` | Optional | Owner Telegram handle | `Villanns` |
| `INSTAGRAM` | Optional | Owner Instagram handle | `ex_amrit` |
| `SNAPCHAT` | Optional | Owner Snapchat handle | `ex_amrit` |

### Step 5: Configure Health Check (Critical for Koyeb Zero-Downtime)
Under **Health checks**:
- **Protocol:** `HTTP`
- **Path:** `/health`
- **Port:** Platform-injected `$PORT` (local fallback `8000`)
- **Interval:** `60s`
- **Timeout:** `5s`
- **Unhealthy threshold:** `3`
- **Healthy threshold:** `1`

Click **Deploy**! Koyeb will build the Docker container and start your bot within 60 seconds.

---

## 3. Local & Termux Quick Start

For Termux (Android) or Linux VPS:
```bash
# Clone and enter repo
git clone https://github.com/amritraj78/chatbot
cd chatbot

# Setup environment
cp .env.example .env
nano .env   # Enter your BOT_TOKEN and OWNER_ID

# Verify everything before launch
bash scripts/manage.sh check
bash scripts/manage.sh test

# Launch daemon
bash start
```

---

## 4. Verification & Diagnostics

Once deployed:
1. Open your browser and navigate to `https://<your-koyeb-app>.koyeb.app/health`.
   - Response: `{"status": "healthy"}`
2. Open Telegram and send `/start` to your bot.
3. Send `/storage` from the owner account to inspect RAM usage, disk space, and process statistics.
4. Send `/help` to view all interactive commands and buttons.

## Health & Liveness Probes

- `GET /livez` — Lightweight liveness probe (always returns `200 OK` while the process event loop is alive; use for container/Koyeb liveness checks so transient DB degradation does not cause restart loops).
- `GET /health` — Full readiness/health probe (returns `200 OK` when healthy, `503 Service Unavailable` when MongoDB, Telegram DB, or unique-index invariants are degraded).

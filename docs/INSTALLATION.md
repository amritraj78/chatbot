# Installation & Deployment Guide

## Prerequisites
- Python 3.11+ (Docker image uses `python:3.12-slim` with non-root `appuser` uid `10001`).
- Telegram API credentials (`API_ID`, `API_HASH`, `BOT_TOKEN`).
- Optional: MongoDB Atlas URI (`MONGO_URL`) for multi-shard persistence, and at least one AI provider key (`GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENAI_API_KEY`) or local Ollama (`OLLAMA_BASE_URL`).

## Local Setup
```bash
git clone https://github.com/amritraj78/chatbot.git
cd chatbot
cp .env.example .env
pip install -r requirements.txt
python3 scripts/safe_check.py
python3 -m nexichat
```

## Koyeb 512 MB Deployment
- Uses `Dockerfile` (`MALLOC_ARENA_MAX=2`, `/health` `HEALTHCHECK`).
- Set all secrets in Koyeb Environment Variables—never commit `.env`.
- Monitor runtime health via `/health`, `/clonehealth`, `/dbhealth`, and `/api/admin/status`.

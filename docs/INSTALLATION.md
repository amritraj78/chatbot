# Installation Guide

## Prerequisites
- Python 3.10+ (tested with Python 3.12 on Linux / Termux / Docker)
- `pip` or Docker
- Optional: MongoDB Atlas URI and AI provider keys (works zero-config with SQLite + Telegram Cloud DB too)

## 1. Clone & Environment Setup
```bash
git clone https://github.com/amritraj78/chatbot.git
cd chatbot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 2. Configure Variables
```bash
cp .env.example .env
# Edit .env with BOT_TOKEN and OWNER_ID at minimum
```

## 3. Verify & Run
```bash
python3 -m compileall -q nexichat tests config.py
TESTING=1 python3 -m unittest discover -s tests -p "test_*.py" -q
bash start
```

## 4. Docker / Koyeb Deployment
See [DEPLOYMENT.md](DEPLOYMENT.md) for `Dockerfile`, health check (`/health` on port `8000`), and 512MB RAM deployment settings.

# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Student Friendly Guide)
================================================================================
Is file ka kya kaam hai?
  Ye pooray project ki Central Configuration file hai.
  Isme:
  1. Telegram API credentials (API_ID, API_HASH, BOT_TOKEN) load hote hain.
  2. Owner ID, Support Group aur Updates Channel set hote hain.
  3. Environment variables (.env file ya Koyeb Environment settings) se values
     fetch ki jaati hain.
================================================================================
"""

import os
from os import getenv

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    if os.path.exists(".env"):
        with open(".env", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                k, v = line.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and ((v[0] == v[-1] == '"') or (v[0] == v[-1] == "'")):
                    v = v[1:-1]
                elif " #" in v:
                    v = v.split(" #", 1)[0].strip()
                os.environ.setdefault(k.strip(), v)


def _safe_int(env_key: str, default: int) -> int:
    raw = getenv(env_key, "")
    try:
        return int(str(raw).strip()) if raw and str(raw).strip() else default
    except (ValueError, TypeError):
        return default


def _clean_env_handle(env_key: str, default: str) -> str:
    raw = getenv(env_key) or default
    s = str(raw).strip()
    for p in ("https://t.me/", "http://t.me/", "t.me/", "https://instagram.com/", "https://snapchat.com/add/"):
        if s.lower().startswith(p):
            s = s[len(p):]
    return s.lstrip("@").strip().strip("/") or default


API_ID = _safe_int("API_ID", 0)
# -------------------------------------------------------------
API_HASH = (getenv("API_HASH") or "").strip()
# --------------------------------------------------------------
BOT_TOKEN = (getenv("BOT_TOKEN") or "").strip() or None
MONGO_URL = (getenv("MONGO_URL") or "").strip() or None
RAW_OWNER_ID = (getenv("OWNER_ID") or "").strip()
OWNER_ID = _safe_int("OWNER_ID", 0)

SUPPORT_GRP = _clean_env_handle("SUPPORT_GRP", "amrit_feel")
UPDATE_CHNL = _clean_env_handle("UPDATE_CHNL", "privatethink")
DATABASE_GROUP = (getenv("DATABASE_GROUP") or "").strip()
DATABASE_CHANNEL = _clean_env_handle("DATABASE_CHANNEL", "")
DATABASE_CHAT = (getenv("DATABASE_CHAT") or "").strip()
OWNER_USERNAME = _clean_env_handle("OWNER_USERNAME", "Villanns")
INSTAGRAM = _clean_env_handle("INSTAGRAM", "ex_amrit")
SNAPCHAT = _clean_env_handle("SNAPCHAT", "ex_amrit")

# Multi-Provider AI API Keys with Automatic Failover
def _collect_env_keys(*env_names: str):
    keys = []
    for name in env_names:
        raw = (getenv(name) or "").strip()
        for k in raw.split(","):
            k = k.strip()
            if k and k not in keys:
                keys.append(k)
    return keys


GROQ_API_KEYS = _collect_env_keys("GROQ_API_KEYS", "GROQ_API_KEYS_EXTRA", "GROQ_API_KEY")
GROQ_API_KEY = GROQ_API_KEYS[0] if GROQ_API_KEYS else None

GEMINI_API_KEYS = _collect_env_keys("GEMINI_API_KEYS", "GEMINI_API_KEYS_EXTRA", "GEMINI_API_KEY")
GEMINI_API_KEY = GEMINI_API_KEYS[0] if GEMINI_API_KEYS else None

NVIDIA_API_KEY = (getenv("NVIDIA_API_KEY") or "").strip() or None
OPENROUTER_API_KEYS = _collect_env_keys("OPENROUTER_API_KEYS", "OPENROUTER_API_KEY")
OPENROUTER_API_KEY = OPENROUTER_API_KEYS[0] if OPENROUTER_API_KEYS else None
MISTRAL_API_KEYS = _collect_env_keys("MISTRAL_API_KEYS", "MISTRAL_API_KEY")
MISTRAL_API_KEY = MISTRAL_API_KEYS[0] if MISTRAL_API_KEYS else None
CEREBRAS_API_KEYS = _collect_env_keys("CEREBRAS_API_KEYS", "CEREBRAS_API_KEY")
CEREBRAS_API_KEY = CEREBRAS_API_KEYS[0] if CEREBRAS_API_KEYS else None


def _collect_cloudflare_accounts():
    """Parse multi-account Cloudflare Workers AI pairs and single-account fallback env vars."""
    accounts = []
    seen = set()
    single_acct = (getenv("CF_ACCOUNT_ID") or getenv("CLOUDFLARE_ACCOUNT_ID") or "").strip()
    for entry in _collect_env_keys("CLOUDFLARE_AI_ACCOUNTS", "CF_AI_ACCOUNTS", "CF_WORKERS_AI_TOKENS"):
        if ":" in entry:
            acct, tok = entry.split(":", 1)
            acct, tok = acct.strip(), tok.strip()
            if acct and tok and (acct, tok) not in seen:
                seen.add((acct, tok))
                accounts.append((acct, tok))
        elif single_acct and entry and (single_acct, entry) not in seen:
            seen.add((single_acct, entry))
            accounts.append((single_acct, entry))
    for tok in _collect_env_keys("CF_WORKERS_AI_TOKEN", "CLOUDFLARE_API_TOKEN"):
        if single_acct and tok and (single_acct, tok) not in seen:
            seen.add((single_acct, tok))
            accounts.append((single_acct, tok))
    return accounts


CLOUDFLARE_AI_ACCOUNTS = _collect_cloudflare_accounts()
CF_WORKERS_AI_TOKENS = [tok for _, tok in CLOUDFLARE_AI_ACCOUNTS]
CF_WORKERS_AI_TOKEN = CF_WORKERS_AI_TOKENS[0] if CF_WORKERS_AI_TOKENS else None
CLOUDFLARE_ACCOUNT_ID = (
    CLOUDFLARE_AI_ACCOUNTS[0][0]
    if CLOUDFLARE_AI_ACCOUNTS
    else ((getenv("CF_ACCOUNT_ID") or getenv("CLOUDFLARE_ACCOUNT_ID") or "").strip() or None)
)
CLOUDFLARE_AI_MODEL = (
    (getenv("CLOUDFLARE_AI_MODEL") or getenv("CF_WORKERS_AI_MODEL") or "@cf/meta/llama-3.3-70b-instruct-fp8-fast").strip()
    or "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
)
KOYEB_PUBLIC_URL = (getenv("KOYEB_PUBLIC_URL") or getenv("PING_URL") or "").strip() or None
STORAGE_THRESHOLD = max(50, min(99, _safe_int("STORAGE_THRESHOLD", 90)))

# Instagram AI Userbot Configuration
INSTAGRAM_BOT_ENABLED = (getenv("INSTAGRAM_BOT_ENABLED") or "False").strip().lower() in ("true", "1", "yes")
INSTAGRAM_USERNAME = (getenv("INSTAGRAM_USERNAME") or getenv("INSTAGRAM_USER") or "").strip() or None
INSTAGRAM_PASSWORD = (getenv("INSTAGRAM_PASSWORD") or getenv("INSTAGRAM_PASS") or "").strip() or None
INSTAGRAM_POLL_INTERVAL = max(5, _safe_int("INSTAGRAM_POLL_INTERVAL", 15))

# Security & Encryption Keys (required in production for clone vault & Telegram cloud DB integrity)
CLONE_SECRET_KEY = (getenv("CLONE_SECRET_KEY") or "").strip()
TG_DB_HMAC_KEY = (getenv("TG_DB_HMAC_KEY") or "").strip()
WEBAPP_ALLOWED_ORIGINS = [o.strip() for o in (getenv("WEBAPP_ALLOWED_ORIGINS") or "").split(",") if o.strip()]
TRUSTED_PROXY_IPS = [ip.strip() for ip in (getenv("TRUSTED_PROXY_IPS") or "").split(",") if ip.strip()]

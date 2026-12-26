# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  CORE PRE-FLIGHT DIAGNOSTIC & SELF-HEALING ENGINE
================================================================================
Is file ka kya kaam hai?
  Ye engine bot boot hone se pehle environment, credentials, database, aur
  network ports ko test karta hai.
================================================================================
"""

import asyncio
import os
import re
import socket
import logging
from collections import OrderedDict
from typing import Tuple, Optional, Dict, Any

logger = logging.getLogger(__name__)


def is_port_available(port: int, host: str = "0.0.0.0") -> bool:
    """Check if a TCP port is free to bind."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, port))
            return True
        except OSError:
            return False


def find_available_port(default_port: int = 8000) -> int:
    """Find an available port starting from default_port."""
    if is_port_available(default_port):
        return default_port
    for p in range(default_port + 1, default_port + 20):
        if is_port_available(p):
            logger.warning(f"Port {default_port} in use, dynamically switched to port {p}.")
            return p
    logger.error(f"No free TCP port found in range {default_port}-{default_port + 19}; keeping {default_port}.")
    return default_port


def validate_environment(config_mod: Any) -> Tuple[bool, Optional[str]]:
    """Validate all deployment variables and return (is_valid, error_report)."""
    bot_token = getattr(config_mod, "BOT_TOKEN", None)
    owner_id = getattr(config_mod, "OWNER_ID", None)
    raw_owner_id = getattr(config_mod, "RAW_OWNER_ID", None)
    api_id = getattr(config_mod, "API_ID", None)
    api_hash = getattr(config_mod, "API_HASH", None)

    # 1. BOT_TOKEN check (reject missing or .env.example placeholder)
    if not bot_token or not str(bot_token).strip() or "placeholder" in str(bot_token).lower():
        report = (
            "\n"
            "┌────────────────────────────────────────────────────────────────────────┐\n"
            "│ ❌ [DEPLOYMENT ERROR]: BOT_TOKEN is MISSING!                           │\n"
            "├────────────────────────────────────────────────────────────────────────┤\n"
            "│ 🔍 WHY IT HAPPENED:                                                    │\n"
            "│   The bot cannot connect to Telegram without an official Bot Token.    │\n"
            "│                                                                        │\n"
            "│ 🛠️ HOW TO FIX:                                                         │\n"
            "│   1. Open Telegram and search for @BotFather                           │\n"
            "│   2. Send /newbot (or /mybots) to get your real API Token              │\n"
            "│   3. Copy the token (e.g., 123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ)                │\n"
            "│   4. In Koyeb: Service Settings -> Environment Variables -> BOT_TOKEN  │\n"
            "│   5. Save and Redeploy.                                                │\n"
            "└────────────────────────────────────────────────────────────────────────┘\n"
        )
        return False, report

    # 2. BOT_TOKEN format check
    token_str = str(bot_token).strip()
    if not re.match(r"^\d+:[A-Za-z0-9_-]{30,}$", token_str):
        report = (
            "\n"
            "┌────────────────────────────────────────────────────────────────────────┐\n"
            "│ ⚠️ [DEPLOYMENT ERROR]: BOT_TOKEN FORMAT IS INVALID!                    │\n"
            "├────────────────────────────────────────────────────────────────────────┤\n"
            "│ 🔍 WHY IT HAPPENED:                                                    │\n"
            "│   Your BOT_TOKEN contains invalid characters, extra spaces, or is cut. │\n"
            "│                                                                        │\n"
            "│ 🛠️ HOW TO FIX:                                                         │\n"
            "│   Ensure there are no leading/trailing spaces or quotes around token.   │\n"
            "│   Correct format example: 123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ         │\n"
            "└────────────────────────────────────────────────────────────────────────┘\n"
        )
        return False, report

    # 3. OWNER_ID check (honors RAW_OWNER_ID when non-empty string was supplied)
    if isinstance(raw_owner_id, str) and raw_owner_id.strip():
        check_owner = raw_owner_id.strip()
    else:
        check_owner = owner_id

    try:
        parsed_owner = int(check_owner)
        if parsed_owner <= 0:
            raise ValueError("OWNER_ID must be positive")
    except (ValueError, TypeError):
        report = (
            "\n"
            "┌────────────────────────────────────────────────────────────────────────┐\n"
            "│ ⚠️ [DEPLOYMENT NOTICE]: OWNER_ID MUST BE A NUMERIC USER ID!            │\n"
            "├────────────────────────────────────────────────────────────────────────┤\n"
            "│ 🔍 WHY IT HAPPENED:                                                    │\n"
            "│   Telegram usernames (like @Villanns) cannot be used as numeric IDs.   │\n"
            "│                                                                        │\n"
            "│ 🛠️ HOW TO FIX:                                                         │\n"
            "│   Send /id to @Reactions_rebot or @userinfobot to get your numeric ID  │\n"
            "│   (e.g., 123456789). Then set OWNER_ID in environment variables.      │\n"
            "└────────────────────────────────────────────────────────────────────────┘\n"
        )
        return False, report

    # 4. API_ID / API_HASH check (fail closed — no hardcoded fallback credentials)
    try:
        parsed_api_id = int(api_id) if api_id is not None else 0
    except (ValueError, TypeError):
        parsed_api_id = 0
    api_hash_str = str(api_hash or "").strip()
    from config import is_env_true
    is_testing = is_env_true("TESTING")
    if parsed_api_id <= 0 or not api_hash_str:
        report = (
            "\n"
            "┌────────────────────────────────────────────────────────────────────────┐\n"
            "│ ❌ [DEPLOYMENT ERROR]: API_ID or API_HASH is MISSING!                  │\n"
            "├────────────────────────────────────────────────────────────────────────┤\n"
            "│ 🔍 WHY IT HAPPENED:                                                    │\n"
            "│   Hardcoded Telegram API credentials were removed for security.        │\n"
            "│                                                                        │\n"
            "│ 🛠️ HOW TO FIX:                                                         │\n"
            "│   1. Visit https://my.telegram.org -> API development tools            │\n"
            "│   2. Set both API_ID (positive integer) and API_HASH in your env vars  │\n"
            "│   3. Save and redeploy.                                                │\n"
            "└────────────────────────────────────────────────────────────────────────┘\n"
        )
        return False, report

    # 5. Refuse TESTING=1 when production BOT_TOKEN is present (N4-6, Rule 10)
    from nexichat.utils.crypto_vault import is_likely_real_bot_token
    if is_testing and is_likely_real_bot_token(token_str):
        return False, (
            "❌ [DEPLOYMENT ERROR]: TESTING=1 is set alongside a real production BOT_TOKEN! "
            "Unset TESTING in production immediately so MongoDB, SQLite, and vault encryption remain active."
        )

    # 6. Strict production-only checks (N4-5, N4-20, A37)
    if not is_testing:
        if not re.match(r"^[0-9a-fA-F]{32}$", api_hash_str):
            return False, (
                "❌ [DEPLOYMENT ERROR]: API_HASH format is invalid (expected 32 hex chars from my.telegram.org)."
            )
        if parsed_owner in (123456789, 100000001):
            return False, (
                "❌ [DEPLOYMENT ERROR]: OWNER_ID is still set to a sample placeholder. "
                "Set your real numeric Telegram user ID in OWNER_ID."
            )
        clone_key = str(getattr(config_mod, "CLONE_SECRET_KEY", "") or os.getenv("CLONE_SECRET_KEY") or "").strip()
        if len(clone_key) < 32:
            return False, (
                "❌ [DEPLOYMENT ERROR]: CLONE_SECRET_KEY must be set and at least 32 characters long in production (set CLONE_SECRET_KEY_LEGACY to your old short key during rotation)."
            )
        hmac_key = str(getattr(config_mod, "TG_DB_HMAC_KEY", "") or os.getenv("TG_DB_HMAC_KEY") or "").strip()
        if len(hmac_key) < 32:
            return False, (
                "❌ [DEPLOYMENT ERROR]: TG_DB_HMAC_KEY must be set and at least 32 characters long in production (set TG_DB_HMAC_KEY_LEGACY to your old short key during rotation)."
            )
        raw_port = (os.getenv("PORT") or "").strip()
        if raw_port:
            try:
                p_num = int(raw_port)
                if not (1 <= p_num <= 65535):
                    raise ValueError("port out of range")
            except ValueError:
                return False, f"❌ [DEPLOYMENT ERROR]: PORT must be an integer in 1..65535 (got {raw_port!r})."
        mongo_url = str(getattr(config_mod, "MONGO_URL", "") or os.getenv("MONGO_URL") or "").strip()
        if mongo_url and not mongo_url.startswith(("mongodb://", "mongodb+srv://")):
            return False, "❌ [DEPLOYMENT ERROR]: MONGO_URL must start with mongodb:// or mongodb+srv://."
        # Validate MONGO_URLS and MONGO_URL_2..15 schemes (N4-5)
        raw_mongo_urls = str(getattr(config_mod, "MONGO_URLS", "") or os.getenv("MONGO_URLS") or "").strip()
        all_mongo_present = bool(mongo_url)
        if raw_mongo_urls:
            for _part in re.split(r"[,\n;]+", raw_mongo_urls):
                _u = _part.strip()
                if not _u:
                    continue
                all_mongo_present = True
                if not _u.startswith(("mongodb://", "mongodb+srv://")):
                    return False, "❌ [DEPLOYMENT ERROR]: Every URI in MONGO_URLS must start with mongodb:// or mongodb+srv:// (N4-5)."
        for _idx in range(2, 16):
            _vname = f"MONGO_URL_{_idx}"
            _u = str(getattr(config_mod, _vname, "") or os.getenv(_vname) or "").strip()
            if _u:
                all_mongo_present = True
                if not _u.startswith(("mongodb://", "mongodb+srv://")):
                    return False, f"❌ [DEPLOYMENT ERROR]: {_vname} must start with mongodb:// or mongodb+srv:// (N4-5)."
        # Require at least one persistence target (Telegram DB or MongoDB) unless ALLOW_NO_TG_DB=1 (N4-5)
        _tg_db_target = any(
            str(getattr(config_mod, _k, "") or os.getenv(_k) or "").strip()
            for _k in ("DATABASE_GROUP", "DATABASE_CHANNEL", "DATABASE_CHAT", "DB_CHANNEL", "TG_DB_CHAT_ID")
        )
        _allow_no_tg_db = is_env_true("ALLOW_NO_TG_DB", default=False)
        if not _tg_db_target and not all_mongo_present and not _allow_no_tg_db:
            return False, (
                "❌ [DEPLOYMENT ERROR]: Neither DATABASE_GROUP/DATABASE_CHANNEL/DATABASE_CHAT nor MONGO_URL is configured. "
                "Set a persistence target or ALLOW_NO_TG_DB=1 to opt out explicitly (N4-5)."
            )
        if clone_key == hmac_key:
            return False, (
                "❌ [DEPLOYMENT ERROR]: CLONE_SECRET_KEY and TG_DB_HMAC_KEY must be distinct keys in production (S4-7)."
            )
        _placeholder_markers = ("placeholder", "changeme", "change-me", "change_me", "your_", "example", "dummy", "secret_key_here")
        for _kname, _kval in (("CLONE_SECRET_KEY", clone_key), ("TG_DB_HMAC_KEY", hmac_key)):
            _klow = _kval.lower()
            if any(m in _klow for m in _placeholder_markers) or len(set(_kval)) < 8:
                return False, (
                    f"❌ [DEPLOYMENT ERROR]: {_kname} appears to be a placeholder or low-entropy value; generate a strong random secret (S4-7)."
                )
        # Validate REACTIONS_* env vars loudly and fail fast on invalid config (A37 / N4-5)
        try:
            from nexichat.ai.reaction_policy import validate_reaction_env
            rx_errors = validate_reaction_env()
            if rx_errors:
                return False, f"❌ [DEPLOYMENT ERROR]: Invalid REACTIONS_* configuration: {'; '.join(rx_errors)} (N4-5)."
        except ImportError:
            pass

    return True, None


def explain_telegram_login_error(ex: Exception) -> str:
    """Provide student-friendly diagnostic and fix for Telegram login failures (Kurigram + Pyrogram)."""
    err_str = str(ex)
    err_upper = err_str.upper()
    err_cls = type(ex).__name__.upper()
    _is_401_auth = bool(re.search(r"\b401\b", err_upper)) and any(w in err_upper for w in ("UNAUTHORIZED", "AUTH", "TOKEN", "REVOKED", "SESSION"))
    if _is_401_auth or any(k in err_upper or k in err_cls for k in ("ACCESSTOKENINVALID", "ACCESS_TOKEN_INVALID", "ACCESS_TOKEN_EXPIRED", "UNAUTHORIZED")):
        return (
            "\n"
            "┌────────────────────────────────────────────────────────────────────────┐\n"
            "│ ❌ [TELEGRAM ERROR]: BOT_TOKEN HAS BEEN REVOKED OR IS INVALID!         │\n"
            "├────────────────────────────────────────────────────────────────────────┤\n"
            "│ 🔍 WHY IT HAPPENED:                                                    │\n"
            "│   Telegram BotFather rejected the token because it was revoked or typed│\n"
            "│   incorrectly.                                                         │\n"
            "│                                                                        │\n"
            "│ 🛠️ HOW TO FIX:                                                         │\n"
            "│   1. Open @BotFather on Telegram                                       │\n"
            "│   2. Select your bot via /mybots -> API Token                          │\n"
            "│   3. Click 'Revoke current token' if needed to get a fresh token.      │\n"
            "│   4. Update BOT_TOKEN in Koyeb / .env file and restart.                │\n"
            "└────────────────────────────────────────────────────────────────────────┘\n"
        )
    elif any(k in err_upper or k in err_cls for k in ("APIIDINVALID", "API_ID_INVALID")):
        return (
            "\n"
            "┌────────────────────────────────────────────────────────────────────────┐\n"
            "│ ❌ [TELEGRAM ERROR]: API_ID or API_HASH IS INVALID!                    │\n"
            "├────────────────────────────────────────────────────────────────────────┤\n"
            "│ 🔍 WHY IT HAPPENED:                                                    │\n"
            "│   Telegram rejected the API_ID/API_HASH app credentials.               │\n"
            "│                                                                        │\n"
            "│ 🛠️ HOW TO FIX:                                                         │\n"
            "│   Visit https://my.telegram.org -> API development tools to create or │\n"
            "│   verify your app API_ID and API_HASH.                                │\n"
            "└────────────────────────────────────────────────────────────────────────┘\n"
        )
    safe_ex = re.sub(r"\b\d{6,12}:[A-Za-z0-9_\-]{20,}\b", "[REDACTED_TOKEN]", err_str)
    safe_ex = re.sub(r"://[^:\s@]+:[^@\s]+@", "://[REDACTED]@", safe_ex)
    return f"Telegram Client startup notice: {type(ex).__name__}: {safe_ex[:240]}"


# Bounded LRU rate-limiting map to prevent spamming owner with duplicate error reports
_last_error_alerts: "OrderedDict[str, float]" = OrderedDict()
_MAX_ERROR_ALERT_KEYS = 200


async def report_exception_to_owner(client: Any, context: str, ex: Exception) -> bool:
    """Safely formats and sends a runtime error diagnostic alert to OWNER_ID."""
    import time
    from html import escape
    from datetime import datetime, timezone
    import config
    from nexichat.utils.tg_compat import redact_secrets, safe_send_message

    owner_id = getattr(config, "OWNER_ID", None)
    if not owner_id or not client:
        return False

    import re as _re
    raw_ctx = str(context or "").strip()
    norm_ctx = _re.sub(r"[0-9]{4,}", "#", raw_ctx)[:48]
    err_key = f"{norm_ctx}:{type(ex).__name__}"
    now = time.time()
    prev_ts = _last_error_alerts.get(err_key)
    if prev_ts is not None and (now - prev_ts) < 60:
        return False
    _fails = globals().setdefault("_last_error_fail_streaks", OrderedDict())
    _fcnt, _fts = _fails.get(err_key, (0, 0.0))
    if _fcnt >= 2 and (now - _fts) < 30.0:
        return False

    safe_detail = redact_secrets(str(ex))[:300]
    alert_text = (
        f"🚨 <b>VIP DIAGNOSTIC SENTINEL: RUNTIME ALERT</b> 🚨\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"✦ <b>Context:</b> <code>{escape(str(context))}</code>\n"
        f"✦ <b>Exception:</b> <code>{escape(type(ex).__name__)}</code>\n"
        f"✦ <b>Detail:</b> <code>{escape(safe_detail)}</code>\n"
        f"✦ <b>Timestamp:</b> <code>{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"<i>Self-healing active: Bot continued operations without crashing.</i>"
    )
    try:
        from pyrogram.enums import ParseMode
        pm = ParseMode.HTML if ParseMode is not None and not hasattr(ParseMode, "_mock_return_value") else None
        # Only pass real ParseMode enum values (skip MagicMock ParseMode in unit tests)
        if pm is not None and isinstance(getattr(pm, "value", None), str):
            sent = await asyncio.wait_for(
                safe_send_message(client, int(owner_id), alert_text, parse_mode=pm),
                timeout=8.0,
            )
        else:
            sent = await asyncio.wait_for(
                safe_send_message(client, int(owner_id), alert_text),
                timeout=8.0,
            )
        if not sent:
            _fails[err_key] = (_fcnt + 1, now)
            _fails.move_to_end(err_key)
            while len(_fails) > _MAX_ERROR_ALERT_KEYS:
                _fails.popitem(last=False)
            return False
        _fails.pop(err_key, None)
        _last_error_alerts[err_key] = now
        _last_error_alerts.move_to_end(err_key)
        while len(_last_error_alerts) > _MAX_ERROR_ALERT_KEYS:
            _last_error_alerts.popitem(last=False)
        return True
    except Exception as e:
        _fails[err_key] = (_fcnt + 1, now)
        _fails.move_to_end(err_key)
        while len(_fails) > _MAX_ERROR_ALERT_KEYS:
            _fails.popitem(last=False)
        logger.debug(f"Unable to send exception alert to owner {owner_id}: {e}")
        return False


def get_system_health_report() -> Dict[str, Any]:
    """Return lightweight health metrics for system status and monitoring."""
    import time
    from nexichat import boot

    ram_mb = 0.0
    try:
        import psutil
        proc = psutil.Process(os.getpid())
        rss = proc.memory_info().rss
        if isinstance(rss, (int, float)):
            ram_mb = round(rss / (1024 * 1024), 2)
        else:
            raise TypeError("non-numeric psutil rss")
    except Exception:
        try:
            if os.path.exists("/proc/self/status"):
                with open("/proc/self/status", "r", encoding="utf-8") as f:
                    for line in f:
                        if line.startswith("VmRSS:"):
                            _parts = line.split()
                            if len(_parts) >= 2:
                                ram_mb = round(int(_parts[1]) / 1024, 2)
                            break
        except Exception:
            pass

    uptime_sec = int(time.time() - boot)
    return {
        "ram_mb": ram_mb,
        "uptime": uptime_sec,
        "uptime_sec": uptime_sec,
        "pid": os.getpid(),
        "status": "healthy" if ram_mb < 450 else "high_memory",
    }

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
    if parsed_api_id <= 0 or not str(api_hash or "").strip():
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

    return True, None


def explain_telegram_login_error(ex: Exception) -> str:
    """Provide student-friendly diagnostic and fix for Telegram login failures (Kurigram + Pyrogram)."""
    err_str = str(ex)
    err_upper = err_str.upper()
    err_cls = type(ex).__name__.upper()
    if any(k in err_upper or k in err_cls for k in ("ACCESSTOKENINVALID", "ACCESS_TOKEN_INVALID", "ACCESS_TOKEN_EXPIRED", "401", "UNAUTHORIZED")):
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
    return f"Telegram Client startup notice: {ex}"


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

    err_key = f"{context}:{type(ex).__name__}"
    now = time.time()
    prev_ts = _last_error_alerts.get(err_key)
    if prev_ts is not None and (now - prev_ts) < 60:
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
            return False
        _last_error_alerts[err_key] = now
        _last_error_alerts.move_to_end(err_key)
        while len(_last_error_alerts) > _MAX_ERROR_ALERT_KEYS:
            _last_error_alerts.popitem(last=False)
        return True
    except Exception as e:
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

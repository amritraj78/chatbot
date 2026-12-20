# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  KOYEB 24/7 KEEP-ALIVE DAEMON & WEB HEALTH SERVER
================================================================================
Is file ka kya kaam hai?
  Koyeb Free Tier containers agar HTTP traffic na mile toh sleep mode me jaate
  hain. Lightweight Flask server PORT 8000 par /health & /webapp serve karta hai
  aur background me har ~95-120s par local + remote /health ping karta rehta hai.
================================================================================
"""

import os
import hmac
import hashlib
import time
import random
import asyncio
import logging
import threading
import json
import urllib.parse
import urllib.request
from typing import Any, Optional, Tuple
from datetime import datetime, timezone
from flask import Flask, jsonify, request, Response
from nexichat.core.webapp_html import WEBAPP_HTML
from nexichat.core.diagnostics import get_system_health_report
from nexichat.core.tg_compat import clean_handle

logger = logging.getLogger(__name__)

app = Flask("VIP_Reaction_HealthServer")
logging.getLogger("werkzeug").setLevel(logging.WARNING)

_main_event_loop = None
_chat_rate_limits = {}
_rate_limit_lock = threading.Lock()


def set_main_event_loop(loop):
    """Register the main bot asyncio loop so Flask routes can schedule async tasks safely."""
    global _main_event_loop
    _main_event_loop = loop


def _verify_telegram_webapp_user(init_data: str, bot_token: str) -> tuple:
    """
    Verify Telegram WebApp initData HMAC-SHA256 signature.
    Returns (verified_user_id, verified_first_name) or (None, None).
    """
    if not init_data or not bot_token:
        return None, None
    try:
        parsed = dict(urllib.parse.parse_qsl(init_data, strict_parsing=True))
        received_hash = parsed.pop("hash", None)
        if not received_hash:
            return None, None
        data_check_string = "\n".join(f"{k}={parsed[k]}" for k in sorted(parsed))
        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        calculated_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calculated_hash, received_hash):
            return None, None
        auth_date_raw = parsed.get("auth_date")
        if auth_date_raw is not None:
            try:
                if abs(time.time() - int(auth_date_raw)) > 86400:
                    return None, None
            except (TypeError, ValueError):
                return None, None
        user_raw = parsed.get("user")
        if user_raw:
            user_obj = json.loads(user_raw)
            uid = int(user_obj["id"])
            fname = str(user_obj.get("first_name") or "Friend")[:60]
            return uid, fname
    except Exception:
        pass
    return None, None


@app.route("/")
@app.route("/webapp")
def webapp():
    """Serve modern interactive Telegram Mini App with dynamic config links."""
    import config
    try:
        from nexichat import nexichat
        bot_uname = clean_handle(getattr(nexichat, "username", None), "anishikabot")
    except Exception:
        bot_uname = "anishikabot"

    support_grp = clean_handle(getattr(config, "SUPPORT_GRP", None), "amrit_feel")
    update_chnl = clean_handle(getattr(config, "UPDATE_CHNL", None), "privatethink")
    owner_uname = clean_handle(getattr(config, "OWNER_USERNAME", None), "Villanns")

    rendered = (
        WEBAPP_HTML
        .replace("https://t.me/anishikabot", f"https://t.me/{bot_uname}")
        .replace("https://t.me/amrit_feel", f"https://t.me/{support_grp}")
        .replace("https://t.me/privatethink", f"https://t.me/{update_chnl}")
        .replace("https://t.me/Villanns", f"https://t.me/{owner_uname}")
    )
    return Response(rendered, mimetype="text/html; charset=utf-8")


@app.route("/api/info")
def info():
    import config
    support_grp = clean_handle(getattr(config, "SUPPORT_GRP", None), "amrit_feel")
    return jsonify({
        "service": "VIP Reaction & AI Chatbot",
        "status": "online",
        "author": "Amrit Raj (@Villanns)",
        "telegram": f"https://t.me/{support_grp}",
    })


def _resolve_webapp_rate_key(req: Any, user_id: Any = None) -> str:
    """Resolve per-user or real-client X-Forwarded-For key so Koyeb proxy users stay isolated."""
    if user_id:
        return f"tg:{user_id}"
    headers = getattr(req, "headers", None) or {}
    fwd_for = str(headers.get("X-Forwarded-For") or "").split(",")[0].strip() if hasattr(headers, "get") else ""
    real_ip = fwd_for or (str(headers.get("X-Real-Ip") or "").strip() if hasattr(headers, "get") else "") or (getattr(req, "remote_addr", None) or "unknown")
    return f"ip:{real_ip}"


def _check_chat_rate_limit(req: Any, user_id: Any = None, *, limit: int = 20, window_s: float = 60.0) -> Tuple[bool, str]:
    """Thread-safe per-user / per-real-IP sliding window check for /api/chat."""
    rate_key = _resolve_webapp_rate_key(req, user_id)
    now = time.time()
    with _rate_limit_lock:
        recent = [ts for ts in _chat_rate_limits.get(rate_key, []) if (now - ts) < window_s]
        if len(recent) >= limit:
            return True, rate_key
        recent.append(now)
        _chat_rate_limits[rate_key] = recent
        if len(_chat_rate_limits) > 500:
            cutoff = now - window_s
            stale = [ip for ip, times in _chat_rate_limits.items() if not any(t > cutoff for t in times)]
            for ip in stale:
                _chat_rate_limits.pop(ip, None)
            if len(_chat_rate_limits) > 500:
                oldest_ip = next(iter(_chat_rate_limits))
                _chat_rate_limits.pop(oldest_ip, None)
    return False, rate_key


def _cors_preflight_response():
    resp = jsonify({"status": "ok"})
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    return resp


@app.route("/api/chat", methods=["POST", "OPTIONS"])
def api_chat():
    """Live AI Chat endpoint for the Telegram WebApp."""
    if request.method == "OPTIONS":
        return _cors_preflight_response()

    # Parse JSON & verify Telegram WebApp identity BEFORE rate-limiting so Koyeb proxy users don't share one bucket
    data = request.get_json(silent=True) or {}
    msg = str(data.get("message", "")).strip()[:500]
    user_name = str(data.get("user_name") or "Friend").strip()[:60] or "Friend"

    import config
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    verified_uid, verified_name = _verify_telegram_webapp_user(init_data, bot_token)
    user_id = verified_uid if verified_uid else None
    if verified_name:
        user_name = verified_name

    # Thread-safe per-user / per-real-IP rate limiting (max 20 requests per 60 seconds)
    is_limited, _rate_key = _check_chat_rate_limit(request, user_id, limit=20, window_s=60.0)
    if is_limited:
        resp = jsonify({
            "error": "Rate limit exceeded. Please wait a minute.",
            "reply": "thoda aaram se bhejo na ek min ruk jao 😅",
        })
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp, 429

    if not msg:
        resp = jsonify({"error": "Empty message"})
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp, 400

    try:
        from nexichat.modules.helpers.ai import generate_conversational_response
        import concurrent.futures

        if _main_event_loop and _main_event_loop.is_running():
            try:
                from nexichat import nexichat as main_bot
                client_arg = main_bot if main_bot and getattr(main_bot, "is_connected", False) else None
            except Exception:
                client_arg = None
            future = asyncio.run_coroutine_threadsafe(
                generate_conversational_response(msg, user_name=user_name, user_id=user_id, client=client_arg),
                _main_event_loop,
            )
            reply = future.result(timeout=25)
        else:
            def _get_reply():
                new_loop = asyncio.new_event_loop()
                try:
                    asyncio.set_event_loop(new_loop)
                    return new_loop.run_until_complete(
                        generate_conversational_response(msg, user_name=user_name, user_id=user_id)
                    )
                finally:
                    new_loop.close()

            executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            try:
                future = executor.submit(_get_reply)
                reply = future.result(timeout=25)
            finally:
                executor.shutdown(wait=False, cancel_futures=True)

        if reply == "":
            resp = jsonify({
                "error": "Strict API mode active: external AI quotas currently exhausted.",
                "reply": "abhi thoda busy hu thodi der baad text karo na 🌸",
            })
            resp.headers["Access-Control-Allow-Origin"] = "*"
            return resp, 503
        resp = jsonify({"reply": reply})
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp
    except Exception as e:
        logger.error(f"Mini App /api/chat error: {e}")
        resp = jsonify({"reply": "Hii! Thoda phone door rakha tha abhi dekha, aap kaise ho? 🌸"})
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp


def _is_verified_admin_uid(verified_uid: Optional[int]) -> bool:
    """Return True strictly when verified Telegram WebApp user matches OWNER_ID or active SUDOERS."""
    if not verified_uid or int(verified_uid) <= 0:
        return False
    try:
        import config
        owner_id = int(getattr(config, "OWNER_ID", 0) or 0)
        if owner_id and int(verified_uid) == owner_id:
            return True
    except Exception:
        pass
    try:
        from nexichat import SUDOERS
        if int(verified_uid) in SUDOERS:
            return True
    except Exception:
        pass
    return False


def _run_coro_sync(coro_factory: Any, timeout_s: float = 8.0) -> Any:
    """Run an async coroutine cleanly on the main loop (or isolated worker loop) from Flask threads."""
    if _main_event_loop and _main_event_loop.is_running():
        fut = asyncio.run_coroutine_threadsafe(coro_factory(), _main_event_loop)
        return fut.result(timeout=timeout_s)

    def _run_fresh():
        new_loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(new_loop)
            return new_loop.run_until_complete(coro_factory())
        finally:
            new_loop.close()

    try:
        asyncio.get_running_loop()
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            return ex.submit(_run_fresh).result(timeout=timeout_s)
    except RuntimeError:
        return _run_fresh()


def _build_webapp_profile_payload(init_data: str, bot_token: str) -> dict:
    """Resolve authenticated Telegram WebApp user's live friendship stage, topics & mood."""
    verified_uid, verified_name = _verify_telegram_webapp_user(init_data, bot_token)
    payload = {
        "authenticated": bool(verified_uid),
        "is_owner": _is_verified_admin_uid(verified_uid),
        "user_id": verified_uid,
        "name": verified_name or "Friend",
        "stage_key": "new",
        "stage_label": "✨ ɴᴇᴡ",
        "topics": ["general chat"],
        "mood": "normal",
        "interactions": 0,
    }
    if verified_uid:
        try:
            from nexichat.database.chatbot import get_profile_vibe_data
            payload.update(_run_coro_sync(lambda: get_profile_vibe_data(verified_uid)))
        except Exception as e:
            logger.debug(f"WebApp /api/profile fallback notice: {e}")
    return payload


@app.route("/api/profile", methods=["POST", "OPTIONS"])
def api_profile():
    """Return verified user's live Anshika friendship stage, topics & mood for Telegram WebApp."""
    if request.method == "OPTIONS":
        return _cors_preflight_response()

    import config
    data = request.get_json(silent=True) or {}
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    payload = _build_webapp_profile_payload(init_data, bot_token)

    resp = jsonify(payload)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp


def _build_webapp_history_payload(init_data: str, bot_token: str, *, limit: int = 24) -> dict:
    """Return verified user's synced 14-day Telegram/SQLite DM chat history for WebApp continuity."""
    verified_uid, _verified_name = _verify_telegram_webapp_user(init_data, bot_token)
    if not verified_uid:
        return {"authenticated": False, "messages": []}

    rows: list = []
    forget_ts = 0.0
    try:
        from nexichat.database.chatbot import _DM_FORGET_TIMESTAMPS, _scoped_key
        forget_ts = float(_DM_FORGET_TIMESTAMPS.get(_scoped_key(verified_uid, None), 0.0) or 0.0)
    except Exception:
        forget_ts = 0.0
    try:
        from nexichat.database.cold_store import query_cold_timeline
        rows = query_cold_timeline("dm", user_id=verified_uid, limit=limit, min_ts=forget_ts)
    except Exception:
        rows = []

    if not rows and _main_event_loop and _main_event_loop.is_running():
        try:
            from nexichat.database.chatbot import get_dm_history
            fut = asyncio.run_coroutine_threadsafe(
                get_dm_history(verified_uid, limit=limit),
                _main_event_loop,
            )
            rows = fut.result(timeout=8) or []
        except Exception:
            rows = []

    clean_msgs = []
    for r in rows[-limit:]:
        if not isinstance(r, dict):
            continue
        tx = str(r.get("text") or "").strip()
        if not tx:
            continue
        role = "user" if r.get("role") == "user" else "anshika"
        clean_msgs.append({"role": role, "text": tx[:500]})
    return {"authenticated": True, "messages": clean_msgs}


@app.route("/api/history", methods=["POST", "OPTIONS"])
def api_history():
    """Load verified user's 14-day Telegram/SQLite DM history into Telegram WebApp."""
    if request.method == "OPTIONS":
        return _cors_preflight_response()

    import config
    data = request.get_json(silent=True) or {}
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    payload = _build_webapp_history_payload(init_data, bot_token)

    resp = jsonify(payload)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp


def _build_webapp_forget_payload(init_data: str, bot_token: str) -> Tuple[dict, int]:
    """Verify Telegram WebApp user and reset their DM memory & 14-day timeline cleanly."""
    verified_uid, _ = _verify_telegram_webapp_user(init_data, bot_token)
    if not verified_uid:
        return (
            {
                "authenticated": False,
                "cleared": False,
                "error": "Telegram WebApp authentication required.",
            },
            401,
        )

    async def _do_clear():
        from nexichat.database.chatbot import clear_dm_history, clear_vivid_user_memory
        await clear_dm_history(verified_uid)
        await clear_vivid_user_memory(verified_uid)

    def _run_fresh_loop():
        new_loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(new_loop)
            return new_loop.run_until_complete(_do_clear())
        finally:
            new_loop.close()

    try:
        if _main_event_loop and _main_event_loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(_do_clear(), _main_event_loop)
            fut.result(timeout=8)
        else:
            try:
                asyncio.get_running_loop()
                has_running_loop = True
            except RuntimeError:
                has_running_loop = False
            if has_running_loop:
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    ex.submit(_run_fresh_loop).result(timeout=8)
            else:
                _run_fresh_loop()
    except Exception as e:
        logger.debug(f"WebApp /api/forget clear notice: {e}")

    return (
        {
            "authenticated": True,
            "cleared": True,
            "reply": "theek hai sab purani baatein bhool gayi nayi shuruat karte hain 🌸",
        },
        200,
    )


@app.route("/api/forget", methods=["POST", "OPTIONS"])
def api_forget():
    """Reset verified user's DM chat history and vivid memory from Telegram WebApp."""
    if request.method == "OPTIONS":
        return _cors_preflight_response()

    import config
    data = request.get_json(silent=True) or {}
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    payload, status_code = _build_webapp_forget_payload(init_data, bot_token)

    resp = jsonify(payload)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp, status_code


def _synthesize_webapp_tts_bytes(raw_text: str) -> Any:
    """Generate short natural Indian girl MP3 audio bytes via Aditi/Raveena TTS and clean disk immediately."""
    clean_t = " ".join(str(raw_text or "").replace("||", ", ").split())[:220].strip()
    if not clean_t:
        return None
    from nexichat.modules.helpers.media_gen import generate_voice_file
    voice_path = generate_voice_file(clean_t)
    if not voice_path or not os.path.exists(voice_path):
        return None
    try:
        with open(voice_path, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(voice_path)
        except OSError:
            pass


WEBAPP_TTS_ENABLED = False


def _build_webapp_tts_payload(
    raw_text: str,
    init_data: str,
    bot_token: str,
    req_obj: Any = None,
) -> Tuple[Optional[bytes], Optional[dict], int]:
    """Strict text-only mode: WebApp /api/tts voice synthesis is disabled (HTTP 410)."""
    if not WEBAPP_TTS_ENABLED:
        return None, {"error": "tts_disabled_text_only"}, 410
    verified_uid, _ = _verify_telegram_webapp_user(init_data, bot_token)
    limited, _ = _check_chat_rate_limit(req_obj, verified_uid, limit=25, window_s=60.0)
    if limited:
        return None, {"error": "rate_limited"}, 429

    audio_bytes = None
    try:
        audio_bytes = _synthesize_webapp_tts_bytes(raw_text)
    except Exception as e:
        logger.debug(f"WebApp /api/tts notice: {e}")
    if not audio_bytes:
        return None, {"error": "tts_unavailable"}, 503
    return audio_bytes, None, 200


@app.route("/api/tts", methods=["POST", "OPTIONS"])
def api_tts():
    """Synthesize natural Indian girl speech for Mini App Live Call mode."""
    if request.method == "OPTIONS":
        return _cors_preflight_response()

    import config
    data = request.get_json(silent=True) or {}
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    audio_bytes, err_payload, status_code = _build_webapp_tts_payload(
        str(data.get("text") or ""), init_data, bot_token, req_obj=request
    )
    if err_payload is not None or not audio_bytes:
        resp = jsonify(err_payload or {"error": "tts_unavailable"})
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp, status_code

    return Response(
        audio_bytes,
        mimetype="audio/mpeg",
        headers={
            "Access-Control-Allow-Origin": "*",
            "Cache-Control": "no-store",
        },
    )


def _build_webapp_admin_status_payload(init_data: str, bot_token: str) -> Tuple[dict, int]:
    """Return Owner/Sudo live DB Priority, RAM, FTS5 & Secretary Mode dashboard state (403 otherwise)."""
    verified_uid, _ = _verify_telegram_webapp_user(init_data, bot_token)
    if not _is_verified_admin_uid(verified_uid):
        return {"authenticated": bool(verified_uid), "authorized": False, "error": "Owner/Sudo access required."}, 403

    async def _collect():
        from nexichat.database.chatbot import (
            DATABASE_PRIORITY_ORDER,
            _business_connections,
            get_chatbot_mode,
            get_secretary_mode,
        )
        from nexichat.database.cold_store import is_fts5_enabled
        c_mode = await get_chatbot_mode()
        s_cfg = await get_secretary_mode(int(verified_uid))
        metrics = get_system_health_report()
        return {
            "authenticated": True,
            "authorized": True,
            "chatbot_mode": c_mode,
            "secretary_mode": s_cfg.get("mode", "anshika"),
            "secretary_custom": s_cfg.get("custom_prompt", ""),
            "db_priority": " -> ".join(DATABASE_PRIORITY_ORDER),
            "fts5_enabled": is_fts5_enabled(),
            "business_connections": len(_business_connections),
            "ram_mb": metrics.get("ram_mb", 0),
        }

    return _run_coro_sync(_collect), 200


def _build_webapp_admin_control_payload(data: dict, bot_token: str) -> Tuple[dict, int]:
    """Execute Owner/Sudo mode or Secretary Mode switch from Mini App Dashboard."""
    init_data = str((data or {}).get("init_data") or "")
    verified_uid, _ = _verify_telegram_webapp_user(init_data, bot_token)
    if not _is_verified_admin_uid(verified_uid):
        return {"authenticated": bool(verified_uid), "authorized": False, "error": "Owner/Sudo access required."}, 403

    action = str((data or {}).get("action") or "").strip().lower()
    value = str((data or {}).get("value") or "").strip()
    custom_text = str((data or {}).get("custom_prompt") or "").strip()

    async def _apply():
        from nexichat.database.chatbot import set_chatbot_mode, set_secretary_mode
        if action == "set_mode" and value.lower() in ("auto", "database", "api"):
            await set_chatbot_mode(value.lower())
            return {"ok": True, "chatbot_mode": value.lower()}
        if action == "set_secretary" and value.lower() in ("anshika", "assistant", "custom"):
            rec = await set_secretary_mode(int(verified_uid), value.lower(), custom_text)
            return {"ok": True, "secretary_mode": rec.get("mode")}
        if action == "resume_secretary":
            from nexichat.core.chat_flow import clear_business_owner_takeovers
            cnt = clear_business_owner_takeovers()
            return {"ok": True, "resumed": cnt}
        return {"ok": False, "error": "unsupported_action"}

    res = _run_coro_sync(_apply)
    return {"authorized": True, **res}, (200 if res.get("ok") else 400)


@app.route("/api/admin/status", methods=["POST", "OPTIONS"])
def api_admin_status():
    """HMAC-authenticated Owner/Sudo live status endpoint for Mini App dashboard."""
    if request.method == "OPTIONS":
        return _cors_preflight_response()
    import config
    data = request.get_json(silent=True) or {}
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    payload, code = _build_webapp_admin_status_payload(str(data.get("init_data") or ""), bot_token)
    resp = jsonify(payload)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp, code


@app.route("/api/admin/control", methods=["POST", "OPTIONS"])
def api_admin_control():
    """HMAC-authenticated Owner/Sudo control endpoint for Mini App dashboard."""
    if request.method == "OPTIONS":
        return _cors_preflight_response()
    import config
    data = request.get_json(silent=True) or {}
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    payload, code = _build_webapp_admin_control_payload(data, bot_token)
    resp = jsonify(payload)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp, code


@app.route("/health")
@app.route("/ping")
def health():
    bot_connected = False
    try:
        from nexichat import nexichat
        bot_connected = bool(getattr(nexichat, "is_connected", False))
    except Exception:
        pass
    try:
        metrics = get_system_health_report()
    except Exception:
        metrics = {"status": "healthy"}
    try:
        from nexichat.database.cold_store import is_fts5_enabled
        fts5_ok = is_fts5_enabled()
    except Exception:
        fts5_ok = False
    return jsonify({
        "status": "healthy",
        "bot_connected": bot_connected,
        "fts5_enabled": fts5_ok,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "hostname": os.environ.get("HOSTNAME", "localhost"),
        **metrics,
    })


def configure_telegram_menu_button(bot_token: str, public_url: str, text: str = "🌸 Anshika AI"):
    """Configures the Telegram Chat Menu Button to open the Web App."""
    if not bot_token or not public_url:
        return
    try:
        base_url = public_url.strip().rstrip("/")
        if base_url.endswith("/health"):
            base_url = base_url[:-len("/health")]
        if base_url.startswith("http://"):
            base_url = "https://" + base_url[len("http://"):]
        clean_url = base_url.rstrip("/") + "/webapp"
        api_url = f"https://api.telegram.org/bot{bot_token}/setChatMenuButton"
        payload = {
            "menu_button": {
                "type": "web_app",
                "text": text,
                "web_app": {
                    "url": clean_url
                }
            }
        }
        req = urllib.request.Request(
            api_url,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            data=json.dumps(payload).encode()
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            logger.info(f"Telegram Menu Button configured ({text} -> {clean_url}): {r.read().decode()}")
    except Exception as e:
        logger.debug(f"Failed to set Telegram menu button: {e}")


def start_flask_server(port: int = 8000):
    """Start the Flask web health server in a background daemon thread."""
    try:
        set_main_event_loop(asyncio.get_running_loop())
    except RuntimeError:
        pass

    def _run():
        try:
            app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False, threaded=True)
        except Exception as e:
            logger.error(f"Flask Web Health Server failed on port {port}: {e}")

    flask_thread = threading.Thread(target=_run, name="FlaskHealthServer", daemon=True)
    flask_thread.start()
    logger.info(f"Flask Web Health Server starting on port {port}.")


def _http_get_ping(url: str, timeout: int = 8) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "KoyebKeepAlive/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        pass


async def run_koyeb_keepalive(port: int, public_url: str = None):
    """Background keep-alive loop to prevent Koyeb free tier suspension across configured endpoints."""
    import config
    local_url = f"http://127.0.0.1:{port}/health"

    if not public_url:
        public_url = getattr(config, "KOYEB_PUBLIC_URL", None) or os.environ.get("KOYEB_PUBLIC_URL") or os.environ.get("PING_URL")

    extra_raw = os.environ.get("PING_URLS", "") or ""
    ping_targets = []
    for raw_u in [public_url, *extra_raw.split(",")]:
        clean_u = str(raw_u or "").strip().rstrip("/")
        if clean_u:
            target = clean_u if clean_u.endswith(("/health", "/ping")) else f"{clean_u}/ping"
            if target not in ping_targets:
                ping_targets.append(target)

    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN")
    if bot_token and public_url:
        await asyncio.to_thread(configure_telegram_menu_button, bot_token, public_url, "🌸 Anshika AI")

    fail_streak = 0
    while True:
        try:
            sleep_duration = 75 + random.randint(5, 30)
            await asyncio.sleep(sleep_duration)

            await asyncio.to_thread(_http_get_ping, local_url, 8)

            if ping_targets:
                for target in ping_targets:
                    await asyncio.to_thread(_http_get_ping, target, 12)
                logger.info(f"Koyeb 24/7 Keep-Alive Ping successful ({len(ping_targets)} target(s)).")
            else:
                logger.debug("Local keepalive ping successful (KOYEB_PUBLIC_URL unset).")
            fail_streak = 0
        except asyncio.CancelledError:
            break
        except Exception as e:
            fail_streak += 1
            if fail_streak in (1, 3) or fail_streak % 10 == 0:
                logger.warning(f"Koyeb Keep-Alive Ping notice (streak={fail_streak}): {e}")
            else:
                logger.debug(f"Keep-Alive notice: {e}")

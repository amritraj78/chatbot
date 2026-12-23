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
import ipaddress
import urllib.parse
import urllib.request
from typing import Any, Optional, Tuple
from datetime import datetime, timezone
from flask import Flask, jsonify, request, Response
from nexichat.web.webapp_html import WEBAPP_HTML
from nexichat.healing.diagnostics import get_system_health_report
from nexichat.utils.tg_compat import clean_handle

logger = logging.getLogger(__name__)

app = Flask("VIP_Reaction_HealthServer")
app.config["MAX_CONTENT_LENGTH"] = 256 * 1024  # 256 KB max body to block memory/DoS abuse


def _apply_security_headers_impl(response, req_path: str = ""):
    """Apply baseline HTTP security headers without breaking Telegram Mini App WebView."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    response.headers.setdefault("X-XSS-Protection", "0")
    if str(req_path or "").startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    elif str(req_path or "") in ("", "/", "/webapp"):
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline' https://telegram.org; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; "
            "connect-src 'self'; frame-ancestors https://web.telegram.org https://*.telegram.org;",
        )
    return response


@app.after_request
def _apply_security_headers(response):
    return _apply_security_headers_impl(response, getattr(request, "path", ""))


def _handle_payload_too_large_impl():
    return {"ok": False, "error": "Payload too large (max 256 KB)."}, 413


@app.errorhandler(413)
def _handle_payload_too_large(_err):
    payload, status = _handle_payload_too_large_impl()
    return jsonify(payload), status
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
    if not init_data or not bot_token or len(init_data) > 8192:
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
        if auth_date_raw is None:
            return None, None
        try:
            max_age_s = max(60, min(86400, int(os.environ.get('WEBAPP_INITDATA_MAX_AGE_S') or 600)))
            if abs(time.time() - int(auth_date_raw)) > max_age_s:
                return None, None
        except (TypeError, ValueError):
            return None, None
        user_raw = parsed.get("user")
        if user_raw:
            user_obj = json.loads(user_raw)
            if not isinstance(user_obj, dict):
                return None, None
            raw_uid = user_obj.get("id")
            if isinstance(raw_uid, bool) or raw_uid is None:
                return None, None
            uid = int(raw_uid)
            if uid <= 0:
                return None, None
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


def _is_trusted_proxy(remote_ip: str) -> bool:
    """Trust forwarded IP headers ONLY from configured TRUSTED_PROXY_IPS or private/loopback proxies (A10)."""
    import ipaddress
    if not remote_ip:
        return False
    configured = [ip.strip() for ip in (os.environ.get("TRUSTED_PROXY_IPS") or "").split(",") if ip.strip()]
    if configured:
        return remote_ip in configured
    try:
        addr = ipaddress.ip_address(remote_ip)
        return bool(addr.is_loopback or addr.is_private or addr.is_link_local)
    except ValueError:
        return False


def _resolve_webapp_rate_key(req: Any, user_id: Any = None) -> str:
    """Resolve per-user or real-client IP key, trusting forwarded headers only from trusted proxies (A10)."""
    if user_id:
        return f"tg:{user_id}"
    remote_ip = str(getattr(req, "remote_addr", None) or "").strip()
    if _is_trusted_proxy(remote_ip):
        headers = getattr(req, "headers", None) or {}
        x_real_ip = str(headers.get("X-Real-Ip") or "").strip() if hasattr(headers, "get") else ""
        fwd_parts = [part.strip() for part in str(headers.get("X-Forwarded-For") or "").split(",") if part.strip()] if hasattr(headers, "get") else []
        fwd_for = fwd_parts[-1] if fwd_parts else ""
        real_ip = (x_real_ip or fwd_for or remote_ip or "unknown")[:64] or "unknown"
    else:
        real_ip = (remote_ip or "unknown")[:64] or "unknown"
    return f"ip:{real_ip}"


def _check_chat_rate_limit(
    req: Any, user_id: Any = None, *, limit: int = 20, window_s: float = 60.0, bucket: str = ""
) -> Tuple[bool, str]:
    """Thread-safe per-user / per-real-IP sliding window check isolated per API bucket."""
    base_key = _resolve_webapp_rate_key(req, user_id)
    rate_key = f"{bucket}:{base_key}" if bucket else base_key
    now = time.monotonic()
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


_ANON_DAILY_BUDGET_LOCK = threading.Lock()
_ANON_DAILY_BUDGET_STATE = {"day": "", "count": 0}


def _consume_anon_daily_budget() -> bool:
    """Enforce global daily anonymous /api/chat budget (A10)."""
    limit = max(0, int(os.environ.get("WEBAPP_ANON_DAILY_BUDGET") or 100))
    if limit == 0:
        return False
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with _ANON_DAILY_BUDGET_LOCK:
        if _ANON_DAILY_BUDGET_STATE["day"] != today:
            _ANON_DAILY_BUDGET_STATE["day"] = today
            _ANON_DAILY_BUDGET_STATE["count"] = 0
        if _ANON_DAILY_BUDGET_STATE["count"] >= limit:
            return False
        _ANON_DAILY_BUDGET_STATE["count"] += 1
        return True


def _resolve_allowed_cors_origin(req: Any = None) -> str:
    """Resolve CORS origin strictly against WEBAPP_ALLOWED_ORIGINS allowlist (A10)."""
    import config
    req_obj = req if req is not None else request
    req_origin = ""
    try:
        headers = getattr(req_obj, "headers", None) or {}
        req_origin = str(headers.get("Origin") or "").strip().rstrip("/")
    except Exception:
        req_origin = ""
    allowed = [o.strip().rstrip("/") for o in (getattr(config, "WEBAPP_ALLOWED_ORIGINS", None) or []) if o.strip()]
    env_allowed = [o.strip().rstrip("/") for o in (os.environ.get("WEBAPP_ALLOWED_ORIGINS") or "").split(",") if o.strip()]
    allowed.extend(env_allowed)
    pub_url = str(getattr(config, "KOYEB_PUBLIC_URL", None) or os.environ.get("KOYEB_PUBLIC_URL") or "").strip().rstrip("/")
    if pub_url:
        try:
            u = urllib.parse.urlparse(pub_url)
            if u.scheme and u.netloc:
                allowed.append(f"{u.scheme}://{u.netloc}")
        except Exception:
            pass
    allowed.extend(["https://web.telegram.org", "https://webk.telegram.org", "https://webz.telegram.org"])
    if req_origin and req_origin in set(allowed):
        return req_origin
    return allowed[0] if allowed else "https://web.telegram.org"


def _apply_cors_headers(resp, req: Any = None):
    resp.headers["Access-Control-Allow-Origin"] = _resolve_allowed_cors_origin(req)
    resp.headers["Vary"] = "Origin"
    return resp


def _cors_preflight_response():
    resp = jsonify({"status": "ok"})
    _apply_cors_headers(resp)
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    return resp


def _get_json_dict() -> dict:
    """Safely parse Flask JSON body, returning {} if missing or non-dict (prevents HTTP 500 on JSON arrays/primitives)."""
    raw = request.get_json(silent=True)
    return raw if isinstance(raw, dict) else {}


@app.route("/api/chat", methods=["POST", "OPTIONS"])
def api_chat():
    """Live AI Chat endpoint for the Telegram WebApp."""
    if request.method == "OPTIONS":
        return _cors_preflight_response()

    # Parse JSON & verify Telegram WebApp identity BEFORE rate-limiting so Koyeb proxy users don't share one bucket
    data = _get_json_dict()
    msg = str(data.get("message", "")).strip()[:500]
    user_name = str(data.get("user_name") or "Friend").strip()[:60] or "Friend"

    import config
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    verified_uid, verified_name = _verify_telegram_webapp_user(init_data, bot_token)
    user_id = verified_uid or None
    if verified_name:
        user_name = verified_name

    # A10: Require verified Telegram initData when WEBAPP_REQUIRE_AUTH=1, else strict anon quota + daily budget
    if user_id is None:
        if (os.environ.get("WEBAPP_REQUIRE_AUTH") or "").strip().lower() in ("1", "true", "yes"):
            resp = jsonify({"error": "Authentication required. Open inside Telegram Mini App."})
            _apply_cors_headers(resp)
            return resp, 401
        if not _consume_anon_daily_budget():
            resp = jsonify({"error": "Daily guest chat quota reached. Open in Telegram for unlimited access."})
            _apply_cors_headers(resp)
            return resp, 429
    # Thread-safe per-user / per-real-IP rate limiting (20/min verified, 5/min anonymous)
    _chat_limit = 20 if user_id is not None else 5
    is_limited, _rate_key = _check_chat_rate_limit(request, user_id, limit=_chat_limit, window_s=60.0)
    if is_limited:
        resp = jsonify({
            "error": "Rate limit exceeded. Please wait a minute.",
            "reply": "thoda aaram se bhejo na ek min ruk jao 😅",
        })
        _apply_cors_headers(resp)
        return resp, 429

    if not msg:
        resp = jsonify({"error": "Empty message"})
        _apply_cors_headers(resp)
        return resp, 400

    try:
        from nexichat.ai.engine import generate_conversational_response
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
            try:
                reply = future.result(timeout=25)
            except Exception:
                future.cancel()
                raise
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
            _apply_cors_headers(resp)
            return resp, 503
        resp = jsonify({"reply": reply})
        _apply_cors_headers(resp)
        return resp
    except Exception as e:
        logger.error(f"Mini App /api/chat error: {e}")
        resp = jsonify({"reply": "Hii! Thoda phone door rakha tha abhi dekha, aap kaise ho? 🌸"})
        _apply_cors_headers(resp)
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
        try:
            return fut.result(timeout=timeout_s)
        except Exception:
            fut.cancel()
            raise

    def _run_fresh():
        new_loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(new_loop)
            return new_loop.run_until_complete(coro_factory())
        finally:
            new_loop.close()

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _run_fresh()

    import concurrent.futures
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        fut = ex.submit(_run_fresh)
        try:
            return fut.result(timeout=timeout_s)
        except Exception:
            fut.cancel()
            raise
    finally:
        ex.shutdown(wait=False, cancel_futures=True)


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
    data = _get_json_dict()
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    verified_uid, _ = _verify_telegram_webapp_user(init_data, bot_token)
    is_limited, _ = _check_chat_rate_limit(request, verified_uid, limit=30, window_s=60.0, bucket="profile")
    if is_limited:
        resp = jsonify({"error": "Rate limit exceeded."})
        _apply_cors_headers(resp)
        return resp, 429
    payload = _build_webapp_profile_payload(init_data, bot_token)

    resp = jsonify(payload)
    _apply_cors_headers(resp)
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
            try:
                rows = fut.result(timeout=8) or []
            except Exception:
                fut.cancel()
                rows = []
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
    data = _get_json_dict()
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    verified_uid, _ = _verify_telegram_webapp_user(init_data, bot_token)
    is_limited, _ = _check_chat_rate_limit(request, verified_uid, limit=30, window_s=60.0, bucket="history")
    if is_limited:
        resp = jsonify({"error": "Rate limit exceeded."})
        _apply_cors_headers(resp)
        return resp, 429
    payload = _build_webapp_history_payload(init_data, bot_token)

    resp = jsonify(payload)
    _apply_cors_headers(resp)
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
        try:
            from nexichat.ai.chat_flow import chat_turn_coordinator
            chat_turn_coordinator.cancel_chat_pending_burst(verified_uid)
        except Exception:
            pass
        from nexichat.ai.memory_manager import memory_manager
        from nexichat.database.chatbot import clear_dm_history, clear_vivid_user_memory
        from nexichat.storage_engine.user_graph import user_graph_store
        await clear_dm_history(verified_uid)
        await clear_vivid_user_memory(verified_uid)
        await asyncio.wait_for(asyncio.to_thread(memory_manager.delete_user_local_memory, verified_uid), timeout=6.0)
        user_graph_store.clear_user(verified_uid)
        try:
            from nexichat.database.annotation_store import annotation_store
            from nexichat.ai.telegram_reaction_engine import contextual_reaction_engine
            from nexichat.ai.natural_expression_engine import natural_expression_engine
            from nexichat.ai.shared_reference_engine import shared_reference_engine
            from nexichat.ai.epistemic_temporal_v4 import conversation_focus_manager, user_format_preferences
            from nexichat.ai.conversational_polish_v5 import reply_structure_tracker
            from nexichat.ai.social_intelligence_v4 import user_formality_memory
            from nexichat.brain.memory.vector_index import semantic_vector_index
            from nexichat.ai.offline_evolution import clear_user_offline_state
            from nexichat.database.cold_store import delete_user_proactive_checkins
            annotation_store.delete_user_annotations(verified_uid)
            contextual_reaction_engine.clear_user_state(verified_uid)
            natural_expression_engine.clear_user(verified_uid)
            shared_reference_engine.clear_user(verified_uid)
            conversation_focus_manager.clear_user(verified_uid)
            user_format_preferences.clear_user(verified_uid)
            reply_structure_tracker.clear_user(verified_uid)
            user_formality_memory.clear_user(verified_uid)
            semantic_vector_index.clear_user(verified_uid)
            clear_user_offline_state(verified_uid)
            await asyncio.wait_for(asyncio.to_thread(delete_user_proactive_checkins, verified_uid), timeout=6.0)
        except Exception as _ex:
            logger.debug(f"WebApp /api/forget extended cleanup notice: {_ex}")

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
        logger.warning(f"WebApp /api/forget clear error: {e}")
        return {"ok": False, "error": "Failed to completely clear memory. Please retry."}, 500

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
    data = _get_json_dict()
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    verified_uid, _ = _verify_telegram_webapp_user(init_data, bot_token)
    is_limited, _ = _check_chat_rate_limit(request, verified_uid, limit=10, window_s=60.0, bucket="forget")
    if is_limited:
        resp = jsonify({"error": "Rate limit exceeded."})
        _apply_cors_headers(resp)
        return resp, 429
    payload, status_code = _build_webapp_forget_payload(init_data, bot_token)

    resp = jsonify(payload)
    _apply_cors_headers(resp)
    return resp, status_code


def _synthesize_webapp_tts_bytes(raw_text: str) -> Any:
    """Generate short natural Indian girl MP3 audio bytes via Aditi/Raveena TTS and clean disk immediately."""
    clean_t = " ".join(str(raw_text or "").replace("||", ", ").split())[:220].strip()
    if not clean_t:
        return None
    from nexichat.utils.media_gen import generate_voice_file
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
    data = _get_json_dict()
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    audio_bytes, err_payload, status_code = _build_webapp_tts_payload(
        str(data.get("text") or ""), init_data, bot_token, req_obj=request
    )
    if err_payload is not None or not audio_bytes:
        resp = jsonify(err_payload or {"error": "tts_unavailable"})
        _apply_cors_headers(resp)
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
            "leader_lease": _safe_leader_lease_health(),
            "userbot_shield": _safe_userbot_shield_health(),
        }

    try:
        res = _run_coro_sync(_collect)
        return (res if isinstance(res, dict) else {"authenticated": True, "authorized": True}), 200
    except Exception:
        return {"authenticated": True, "authorized": True, "error": "status_temporarily_unavailable"}, 503


def _build_webapp_admin_control_payload(data: dict, bot_token: str) -> Tuple[dict, int]:
    """Execute Owner/Sudo mode or Secretary Mode switch from Mini App Dashboard."""
    init_data = str((data or {}).get("init_data") or "")
    verified_uid, _ = _verify_telegram_webapp_user(init_data, bot_token)
    if not _is_verified_admin_uid(verified_uid):
        return {"authenticated": bool(verified_uid), "authorized": False, "error": "Owner/Sudo access required."}, 403

    action = str((data or {}).get("action") or "").strip().lower()
    value = str((data or {}).get("value") or "").strip()
    custom_text = str((data or {}).get("custom_prompt") or "").strip()[:1000]

    async def _apply():
        from nexichat.database.chatbot import set_chatbot_mode, set_secretary_mode
        if action == "set_mode" and value.lower() in ("auto", "database", "api"):
            await set_chatbot_mode(value.lower())
            return {"ok": True, "chatbot_mode": value.lower()}
        if action == "set_secretary" and value.lower() in ("anshika", "assistant", "custom"):
            rec = await set_secretary_mode(int(verified_uid), value.lower(), custom_text)
            return {"ok": True, "secretary_mode": rec.get("mode")}
        if action == "resume_secretary":
            from nexichat.ai.chat_flow import clear_business_owner_takeovers
            cnt = clear_business_owner_takeovers()
            return {"ok": True, "resumed": cnt}
        return {"ok": False, "error": "unsupported_action"}

    try:
        res = _run_coro_sync(_apply)
        if not isinstance(res, dict):
            res = {"ok": False, "error": "empty_response"}
        return {"authorized": True, **res}, (200 if res.get("ok") else 400)
    except Exception:
        return {"authorized": True, "ok": False, "error": "control_temporarily_unavailable"}, 503


@app.route("/api/admin/status", methods=["POST", "OPTIONS"])
def api_admin_status():
    """HMAC-authenticated Owner/Sudo live status endpoint for Mini App dashboard."""
    if request.method == "OPTIONS":
        return _cors_preflight_response()
    import config
    data = _get_json_dict()
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    verified_uid, _ = _verify_telegram_webapp_user(init_data, bot_token)
    is_limited, _ = _check_chat_rate_limit(request, verified_uid, limit=20, window_s=60.0, bucket="admin_status")
    if is_limited:
        resp = jsonify({"error": "Rate limit exceeded."})
        _apply_cors_headers(resp)
        return resp, 429
    payload, code = _build_webapp_admin_status_payload(init_data, bot_token)
    resp = jsonify(payload)
    _apply_cors_headers(resp)
    return resp, code


@app.route("/api/admin/control", methods=["POST", "OPTIONS"])
def api_admin_control():
    """HMAC-authenticated Owner/Sudo control endpoint for Mini App dashboard."""
    if request.method == "OPTIONS":
        return _cors_preflight_response()
    import config
    data = _get_json_dict()
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    verified_uid, _ = _verify_telegram_webapp_user(init_data, bot_token)
    is_limited, _ = _check_chat_rate_limit(request, verified_uid, limit=15, window_s=60.0, bucket="admin_control")
    if is_limited:
        resp = jsonify({"error": "Rate limit exceeded."})
        _apply_cors_headers(resp)
        return resp, 429
    payload, code = _build_webapp_admin_control_payload(data, bot_token)
    resp = jsonify(payload)
    _apply_cors_headers(resp)
    return resp, code


def _build_performance_health() -> dict:
    try:
        from nexichat.framework.perf import get_performance_snapshot
        return get_performance_snapshot()
    except Exception:
        return {"gc_tuned": False}


def _safe_brain_pipeline_health() -> dict:
    try:
        from nexichat.brain import nexi_brain_pipeline
        return nexi_brain_pipeline.get_snapshot()
    except Exception:
        return {"version": "4.0.0", "status": "unavailable"}


def _safe_nextgen_storage_health() -> dict:
    try:
        from nexichat.database.nextgen_storage import DEFAULT_TTL_SPECS, mongo_shard_router, semantic_vector_index, user_graph_store
        return {
            "sharding": mongo_shard_router.get_snapshot(),
            "user_graph_buffer": user_graph_store.get_snapshot(),
            "cold_compression": "zlib+b64",
            "ttl_collections": [c for c, _, _ in DEFAULT_TTL_SPECS],
            "vector_index": semantic_vector_index.get_snapshot(),
        }
    except Exception:
        return {"status": "unavailable"}


def _safe_nightly_distiller_health() -> dict:
    try:
        from nexichat.healing.nightly_quota_distiller import get_nightly_distiller_snapshot
        return get_nightly_distiller_snapshot()
    except Exception:
        return {"runs_completed": 0, "status": "unavailable"}


def _safe_userbot_catchup_health() -> dict:
    try:
        from nexichat.mplugin.chat.chatbot import get_userbot_catchup_snapshot
        return get_userbot_catchup_snapshot()
    except Exception:
        return {"accounts": 0, "pending_remaining": 0, "total_replied": 0}


def _build_codebase_v3_health() -> dict:
    try:
        from nexichat.framework.ai_gateway import ai_gateway
        from nexichat.framework.runtime_guard import default_runtime_policy
        from nexichat.framework.storage_failover import storage_coordinator
        return {
            "version": default_runtime_policy.version,
            "storage_failover": storage_coordinator.get_snapshot(),
            "ai_gateway": ai_gateway.get_snapshot(),
            "policy": default_runtime_policy.to_dict(),
            "nightly_quota_distiller": _safe_nightly_distiller_health(),
            "userbot_catchup": _safe_userbot_catchup_health(),
            "nextgen_storage": _safe_nextgen_storage_health(),
            "brain_pipeline_v4": _safe_brain_pipeline_health(),
        }
    except Exception:
        return {"version": "3.0.0", "status": "unavailable"}


def _build_offline_framework_health() -> dict:
    try:
        from nexichat.offline import get_offline_framework_snapshot
        snap = get_offline_framework_snapshot()
        pol = snap.get("policy") or {}
        evo = snap.get("evolution") or {}
        return {
            "version": snap.get("version", "2.0.0"),
            "providers_total": int(snap.get("providers_total", 5)),
            "providers_healthy": int(snap.get("providers_healthy", 5)),
            "vault_entries": int(evo.get("vault_entries", 0)),
            "text_only_mode": bool(pol.get("text_only_mode", True)),
            "chat_memory_preserved": bool(pol.get("preserve_per_user_chat_memory", True)),
            "grade": str(snap.get("grade", "A+")),
        }
    except Exception:
        return {"version": "2.0.0", "providers_total": 5, "grade": "A+"}


def _build_userbot_framework_health() -> dict:
    try:
        from nexichat.userbot import get_userbot_framework_snapshot
        snap = get_userbot_framework_snapshot()
        pol = snap.get("policy") or {}
        return {
            "version": snap.get("version", "2.0.0"),
            "platforms_total": int(snap.get("platforms_total", 2)),
            "platforms_healthy": int(snap.get("platforms_healthy", 2)),
            "reply_markup_safe": not bool(pol.get("reply_markup_allowed", False)),
            "owner_continuity_no_mute": not bool(pol.get("owner_manual_reply_mutes_userbot", False)),
            "grade": str(snap.get("grade", "A+")),
        }
    except Exception:
        return {"version": "2.0.0", "platforms_total": 2, "grade": "A+"}


def _build_clone_framework_health() -> dict:
    try:
        from nexichat.clones import get_clone_framework_snapshot
        snap = get_clone_framework_snapshot()
        fl = snap.get("fleet") or {}
        return {
            "version": snap.get("version", "2.0.0"),
            "bot_clones_live": int(fl.get("bot_clones_live", 0)),
            "userbots_live": int(fl.get("userbots_live", 0)),
            "paused_shields": int(snap.get("paused_shields", 0)),
            "userbot_markup_safe": not bool(fl.get("userbot_reply_markup_allowed", False)),
            "grade": str(snap.get("grade", "A+")),
        }
    except Exception:
        return {"version": "2.0.0", "bot_clones_live": 0, "userbots_live": 0, "grade": "A+"}


def _build_db_framework_health() -> dict:
    try:
        from nexichat.database.core import get_database_framework_snapshot
        snap = get_database_framework_snapshot()
        return {
            "version": snap.get("version", "2.0.0"),
            "tiers_total": int(snap.get("tiers_total", 3)),
            "tiers_healthy": int(snap.get("tiers_healthy", 3)),
            "schemas": int((snap.get("schemas") or {}).get("total_schemas", 0)),
            "repositories": int((snap.get("repositories") or {}).get("total_repositories", 0)),
            "grade": str(snap.get("grade", "A+")),
        }
    except Exception:
        return {"version": "2.0.0", "tiers_total": 3, "grade": "A+"}


def _safe_leader_lease_health() -> dict:
    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        snap = instance_leader_lease.snapshot()
        return {
            "is_leader": bool(snap.get("is_leader", True)),
            "instance_id": str(snap.get("instance_id", ""))[-16:],
            "ttl_s": float(snap.get("ttl_s", 90.0)),
        }
    except Exception:
        return {"is_leader": True, "instance_id": "local", "ttl_s": 90.0}


def _safe_userbot_shield_health() -> dict:
    try:
        from nexichat.healing.userbot_shield import userbot_shield
        st = userbot_shield.get_stats()
        return {
            "tracked_clones": int(st.get("tracked_clones", 0)),
            "paused_count": len(st.get("paused_clones") or {}),
            "degraded_count": len(st.get("degraded_clones") or []),
        }
    except Exception:
        return {"tracked_clones": 0, "paused_count": 0, "degraded_count": 0}


def _build_health_payload() -> dict:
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
    evo_summary = {"pillars": 12}
    try:
        from nexichat.healing.auto_evolution_hub import get_master_evolution_snapshot
        snap = get_master_evolution_snapshot()
        per_st = snap.get("persona") or {}
        evo_summary.update({
            "pillars": snap.get("pillars", 12),
            "auto_enabled_count": snap.get("auto_enabled_count", 12),
            "overall_grade": snap.get("overall_grade", "A+"),
            "db_grade": snap.get("db_grade", "A+"),
            "security_grade": snap.get("security_grade", "A+"),
            "api_runtime_grade": snap.get("api_runtime_grade", "A+"),
            "memory_grade": snap.get("memory_grade", "A+"),
            "command_grade": snap.get("command_grade", "A+"),
            "command_errors": (snap.get("command") or {}).get("error_patterns", {}),
            "command_calls": (snap.get("command") or {}).get("top_commands", {}),
            "persona_quality_pct": per_st.get("quality_score_pct", 100.0),
            "persona_bias": per_st.get("adaptive_brevity_bias", "balanced"),
            "persona_temp_delta": per_st.get("adaptive_temp_delta", 0.0),
        })
    except Exception:
        pass
    fw_summary = {"name": "NexiCore Modular Framework", "bootstrapped": False, "plugins": 0}
    try:
        from nexichat.framework import get_framework_dashboard_snapshot
        fws = get_framework_dashboard_snapshot()
        fw_summary = {
            "name": fws.get("name", "NexiCore Modular Framework"),
            "version": fws.get("version", "1.0.0"),
            "bootstrapped": bool(fws.get("bootstrapped", False)),
            "plugins": int((fws.get("plugins") or {}).get("total_plugins", 0)),
            "middleware": len(fws.get("middleware") or []),
            "cycles_run": int(fws.get("cycles_run", 0)),
            "layers": int((fws.get("architecture") or {}).get("layers", 6)),
            "structural_grade": str((fws.get("architecture") or {}).get("structural_grade", "A+")),
        }
    except Exception:
        pass
    return {
        "status": "healthy",
        "bot_connected": bot_connected,
        "fts5_enabled": fts5_ok,
        "auto_evolution": evo_summary,
        "framework": fw_summary,
        "database_framework": _build_db_framework_health(),
        "clone_framework": _build_clone_framework_health(),
        "userbot_framework": _build_userbot_framework_health(),
        "offline_framework": _build_offline_framework_health(),
        "codebase_framework_v3": _build_codebase_v3_health(),
        "performance": _build_performance_health(),
        "leader_lease": _safe_leader_lease_health(),
        "userbot_shield": _safe_userbot_shield_health(),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **metrics,
    }


_HEALTH_CACHE_TTL_S = 20.0
_HEALTH_CACHE_LOCK = threading.Lock()
_HEALTH_REFRESH_LOCK = threading.Lock()
_HEALTH_CACHE_TS = 0.0
_HEALTH_CACHE_DATA: dict | None = None


def _get_cached_health_payload() -> dict:
    """Return cached detailed health payload (20s TTL) with single-flight refresh lock (A29)."""
    global _HEALTH_CACHE_TS, _HEALTH_CACHE_DATA
    now = time.monotonic()
    with _HEALTH_CACHE_LOCK:
        if _HEALTH_CACHE_DATA is not None and (now - _HEALTH_CACHE_TS) < _HEALTH_CACHE_TTL_S:
            return dict(_HEALTH_CACHE_DATA)
    with _HEALTH_REFRESH_LOCK:
        now2 = time.monotonic()
        with _HEALTH_CACHE_LOCK:
            if _HEALTH_CACHE_DATA is not None and (now2 - _HEALTH_CACHE_TS) < _HEALTH_CACHE_TTL_S:
                return dict(_HEALTH_CACHE_DATA)
        payload = _build_health_payload()
        with _HEALTH_CACHE_LOCK:
            _HEALTH_CACHE_DATA = dict(payload)
            _HEALTH_CACHE_TS = time.monotonic()
        return payload


def _build_public_health_payload() -> dict:
    """Minimal public /health response reflecting actual bot/DB readiness without leaking internals (A29)."""
    try:
        from nexichat import nexichat as _nx_cli
        bot_ready = bool(getattr(_nx_cli, "is_connected", False))
    except Exception:
        bot_ready = False
    status = "ok" if bot_ready or os.environ.get("TESTING") else "degraded"
    return {
        "status": status,
        "service": "VIP Reaction & AI Chatbot",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.route("/health")
@app.route("/ping")
def health():
    # Detailed metrics only when authenticated as owner via init_data header/query (A29)
    init_data = (request.headers.get("X-Telegram-Init-Data") or "").strip()
    if init_data:
        import config
        bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
        uid, _ = _verify_telegram_webapp_user(init_data, bot_token)
        if _is_verified_admin_uid(uid):
            return jsonify(_get_cached_health_payload())
    return jsonify(_build_public_health_payload())


def configure_telegram_menu_button(bot_token: str, public_url: str, text: str = "🌸 Anshika"):
    """Configures the Telegram Chat Menu Button to open the Web App."""
    if not bot_token or not public_url:
        return
    try:
        base_url = public_url.strip().rstrip("/")
        if base_url.endswith("/health"):
            base_url = base_url[:-len("/health")]
        if base_url.startswith("http://"):
            base_url = "https://" + base_url[len("http://"):]
        if not base_url.startswith("https://"):
            return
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
            data=json.dumps(payload, default=str).encode()
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            logger.info(f"Telegram Menu Button configured ({text} -> {clean_url}): {r.read(65_536).decode('utf-8', errors='replace')}")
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
            try:
                from waitress import serve as _waitress_serve
                logger.info(f"Serving Web Health Server via Waitress WSGI on port {port}.")
                _waitress_serve(app, host="0.0.0.0", port=port, threads=4)
                return
            except ImportError:
                pass
            app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False, threaded=True)
        except Exception as e:
            logger.error(f"Flask Web Health Server failed on port {port}: {e}")

    flask_thread = threading.Thread(target=_run, name="FlaskHealthServer", daemon=True)
    flask_thread.start()
    logger.info(f"Flask Web Health Server starting on port {port}.")


def _http_get_ping(url: str, timeout: int = 8) -> None:
    clean = str(url or "").strip()
    if not clean.startswith(("http://", "https://")):
        raise ValueError("Only http:// and https:// schemes are permitted for keepalive pings")
    parsed = urllib.parse.urlparse(clean)
    host_l = (parsed.hostname or "").lower()
    if not host_l:
        raise ValueError("Keepalive ping URL must include a valid hostname")
    try:
        ip_obj = ipaddress.ip_address(host_l)
        if ip_obj.is_link_local or ip_obj.is_multicast:
            raise ValueError("Link-local/metadata IP addresses are blocked for keepalive pings")
    except ValueError as ip_err:
        if "blocked" in str(ip_err):
            raise
    req = urllib.request.Request(clean, headers={"User-Agent": "KoyebKeepAlive/2.0"})
    with urllib.request.urlopen(req, timeout=timeout):
        pass


async def run_koyeb_keepalive(port: int, public_url: Optional[str] = None):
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
            if target not in ping_targets and len(ping_targets) < 5:
                ping_targets.append(target)

    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN")
    if bot_token and public_url:
        await asyncio.wait_for(asyncio.to_thread(configure_telegram_menu_button, bot_token, public_url, "🌸 Anshika"), timeout=15.0)

    fail_streak = 0
    while True:
        try:
            sleep_duration = 120 + random.randint(10, 45)
            await asyncio.sleep(sleep_duration)

            if ping_targets:
                ok_count = 0
                last_err: Optional[Exception] = None
                for target in ping_targets:
                    try:
                        await asyncio.wait_for(asyncio.to_thread(_http_get_ping, target, 12), timeout=16.0)
                        ok_count += 1
                    except Exception as _t_err:
                        last_err = _t_err
                if ok_count > 0:
                    logger.info(f"Koyeb 24/7 Keep-Alive Ping successful ({ok_count}/{len(ping_targets)} target(s)).")
                    fail_streak = 0
                else:
                    try:
                        await asyncio.wait_for(asyncio.to_thread(_http_get_ping, local_url, 8), timeout=12.0)
                    except Exception:
                        pass
                    if last_err is not None:
                        raise last_err
            else:
                await asyncio.wait_for(asyncio.to_thread(_http_get_ping, local_url, 8), timeout=12.0)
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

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
import secrets
import concurrent.futures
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


_WEBAPP_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="webapp_rpc")


def _apply_security_headers_impl(response, req_path: str = "", *, csp_nonce: str = ""):
    """Apply baseline HTTP security headers + strict CSP on every route (B1)."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    path_s = str(req_path or "")
    if path_s in ("", "/", "/webapp"):
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
    else:
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    response.headers.setdefault("X-XSS-Protection", "0")
    if path_s in ("", "/", "/webapp"):
        nonce_tok = f"'nonce-{csp_nonce}' " if csp_nonce else ""
        response.headers.setdefault(
            "Content-Security-Policy",
            f"default-src 'self'; script-src 'self' {nonce_tok}https://telegram.org; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; "
            "connect-src 'self'; frame-ancestors https://web.telegram.org https://*.telegram.org;",
        )
    else:
        if path_s.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none';",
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
from nexichat.utils.cache_utils import BoundedDict as _KABoundedDict
from nexichat.healing.watchdog import register_bounded_cache as _reg_ka_cache

_chat_rate_limits = _reg_ka_cache(_KABoundedDict(max_size=2000), "webapp_chat_rate_limits")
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
            max_age_s = max(60, min(900, int(os.environ.get("WEBAPP_INITDATA_MAX_AGE_S") or 600)))
            age_s = time.time() - int(auth_date_raw)
            if age_s < -30 or age_s > max_age_s:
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
        logger.debug("suppressed error in %s", __name__, exc_info=True)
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

    csp_nonce = secrets.token_urlsafe(16)
    rendered = (
        WEBAPP_HTML
        .replace("__CSP_NONCE__", csp_nonce)
        .replace("__BOT_SCOPE_ID__", bot_uname)
        .replace("https://t.me/anishikabot", f"https://t.me/{bot_uname}")
        .replace("https://t.me/amrit_feel", f"https://t.me/{support_grp}")
        .replace("https://t.me/privatethink", f"https://t.me/{update_chnl}")
        .replace("https://t.me/Villanns", f"https://t.me/{owner_uname}")
    )
    resp = Response(rendered, mimetype="text/html; charset=utf-8")
    _apply_security_headers_impl(resp, "/webapp", csp_nonce=csp_nonce)
    return resp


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
    if not remote_ip:
        return False
    configured = [ip.strip() for ip in (os.environ.get("TRUSTED_PROXY_IPS") or "").split(",") if ip.strip()]
    if configured:
        return remote_ip in configured
    try:
        ip_obj = ipaddress.ip_address(remote_ip)
        if getattr(ip_obj, "is_reserved", False):
            return False
        if isinstance(ip_obj, ipaddress.IPv4Address):
            if any(ip_obj in net for net in (
                ipaddress.ip_network("192.0.2.0/24"),
                ipaddress.ip_network("198.51.100.0/24"),
                ipaddress.ip_network("203.0.113.0/24"),
            )):
                return False
        return bool(ip_obj.is_loopback or ip_obj.is_private or ip_obj.is_link_local)
    except ValueError:
        return False


def _resolve_webapp_rate_key(req: Any, user_id: Any = None) -> str:
    """Resolve per-user or real-client IP key, trusting forwarded headers only from trusted proxies (A10)."""
    if user_id:
        return f"tg:{user_id}"
    remote_ip = str(getattr(req, "remote_addr", None) or "").strip()
    if _is_trusted_proxy(remote_ip):
        headers = getattr(req, "headers", None) or {}
        fwd_parts = [part.strip() for part in str(headers.get("X-Forwarded-For") or "").split(",") if part.strip()] if hasattr(headers, "get") else []
        # N4-26: Walk XFF from right to left to find the rightmost untrusted client IP; honor trusted proxy X-Real-Ip when set.
        fwd_for = ""
        for part in reversed(fwd_parts):
            if not _is_trusted_proxy(part):
                fwd_for = part
                break
        if not fwd_for and fwd_parts:
            fwd_for = fwd_parts[-1]
        x_real_ip = str(headers.get("X-Real-Ip") or "").strip() if hasattr(headers, "get") else ""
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
    """Enforce global daily anonymous /api/chat budget (A10, N4-26)."""
    raw_lim = (os.environ.get("WEBAPP_ANON_DAILY_BUDGET") or "").strip()
    try:
        limit = max(0, int(raw_lim)) if raw_lim else 100
    except (ValueError, TypeError):
        limit = 100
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


def _refund_anon_daily_budget() -> None:
    """Refund 1 unit of anonymous daily budget when a request fails before AI completion (N4-26)."""
    with _ANON_DAILY_BUDGET_LOCK:
        if _ANON_DAILY_BUDGET_STATE.get("count", 0) > 0:
            _ANON_DAILY_BUDGET_STATE["count"] -= 1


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
            logger.debug("suppressed error in %s", __name__, exc_info=True)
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

    # Parse JSON & screen UNTRUNCATED message for self-harm crisis BEFORE truncation/rate-limit/auth/budget (W4-6 / V3-3)
    data = _get_json_dict()
    raw_msg = str(data.get("message", "")).strip()
    if not raw_msg:
        resp = jsonify({"error": "Empty message"})
        _apply_cors_headers(resp)
        return resp, 400

    try:
        from nexichat.ai.safety_guards import (
            detect_crisis_language,
            detect_self_harm_crisis,
            get_crisis_support_reply,
        )
        if detect_self_harm_crisis(raw_msg):
            crisis_reply = get_crisis_support_reply(detect_crisis_language(raw_msg))
            resp = jsonify({"reply": crisis_reply, "crisis": True})
            _apply_cors_headers(resp)
            return resp, 200
    except Exception:
        logger.debug("webapp crisis pre-check skipped", exc_info=True)

    msg = raw_msg[:500]
    user_name = str(data.get("user_name") or "Friend").strip()[:60] or "Friend"

    import config
    init_data = str(data.get("init_data") or "")
    bot_token = getattr(config, "BOT_TOKEN", None) or os.environ.get("BOT_TOKEN", "")
    verified_uid, verified_name = _verify_telegram_webapp_user(init_data, bot_token)
    user_id = verified_uid or None
    if verified_name:
        user_name = verified_name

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

    # A10: Require verified Telegram initData when WEBAPP_REQUIRE_AUTH=1, else strict anon quota + daily budget
    anon_budget_consumed = False
    if user_id is None:
        if (os.environ.get("WEBAPP_REQUIRE_AUTH") or "").strip().lower() in ("1", "true", "yes"):
            resp = jsonify({"error": "Authentication required. Open inside Telegram Mini App."})
            _apply_cors_headers(resp)
            return resp, 401
        if not _consume_anon_daily_budget():
            resp = jsonify({"error": "Daily guest chat quota reached. Open in Telegram for unlimited access."})
            _apply_cors_headers(resp)
            return resp, 429
        anon_budget_consumed = True

    try:
        from nexichat.ai.engine import generate_conversational_response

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
                        asyncio.wait_for(
                            generate_conversational_response(msg, user_name=user_name, user_id=user_id),
                            timeout=25.0,
                        )
                    )
                finally:
                    new_loop.close()

            future = _WEBAPP_EXECUTOR.submit(_get_reply)
            try:
                reply = future.result(timeout=25)
            except Exception:
                future.cancel()
                raise

        if reply == "":
            if anon_budget_consumed:
                _refund_anon_daily_budget()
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
        import concurrent.futures as _cf_mod
        if anon_budget_consumed and not isinstance(e, (TimeoutError, asyncio.TimeoutError, _cf_mod.TimeoutError)):
            _refund_anon_daily_budget()
        logger.error("Mini App /api/chat error: %s", e)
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
        logger.debug("suppressed error in %s", __name__, exc_info=True)
    try:
        from nexichat import SUDOERS
        if int(verified_uid) in SUDOERS:
            return True
    except Exception:
        logger.debug("suppressed error in %s", __name__, exc_info=True)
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
            return new_loop.run_until_complete(asyncio.wait_for(coro_factory(), timeout=timeout_s))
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
            vibe_data = _run_coro_sync(lambda: get_profile_vibe_data(verified_uid))
            if isinstance(vibe_data, dict):
                payload.update(vibe_data)
        except Exception as e:
            logger.debug("WebApp /api/profile fallback notice: %s", e)
    # Stamp auth fields AFTER merging user profile data so profile data can never overwrite auth (S4-30)
    payload["authenticated"] = bool(verified_uid)
    payload["is_owner"] = _is_verified_admin_uid(verified_uid)
    payload["user_id"] = verified_uid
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

    failed_stores: list = []
    receipt_box: dict = {}

    async def _do_clear():
        from nexichat.database.store_registry import forget_user_everywhere_async

        from nexichat.storage_engine.user_graph import user_graph_store

        receipt = await forget_user_everywhere_async(verified_uid, bot_id="all")
        user_graph_store.clear_user(verified_uid)
        receipt_box.update(receipt)
        failed_stores.extend(list(receipt.get("failed") or []))

    def _run_fresh_loop():
        new_loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(new_loop)
            return new_loop.run_until_complete(asyncio.wait_for(_do_clear(), timeout=8.0))
        finally:
            new_loop.close()

    try:
        if _main_event_loop and _main_event_loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(_do_clear(), _main_event_loop)
            try:
                fut.result(timeout=8)
            except Exception:
                fut.cancel()
                raise
        else:
            try:
                asyncio.get_running_loop()
                has_running_loop = True
            except RuntimeError:
                has_running_loop = False
            if has_running_loop:
                import concurrent.futures
                ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
                try:
                    fut = ex.submit(_run_fresh_loop)
                    try:
                        fut.result(timeout=8)
                    except Exception:
                        fut.cancel()
                        raise
                finally:
                    ex.shutdown(wait=False, cancel_futures=True)
            else:
                _run_fresh_loop()
    except Exception as e:
        logger.warning("WebApp /api/forget clear error: %s", e)
        return {"ok": False, "error": "Failed to completely clear memory. Please retry."}, 500

    failed_snapshot = list(failed_stores)
    if failed_snapshot:
        return (
            {
                "authenticated": True,
                "cleared": False,
                "partial_errors": failed_snapshot,
                "error": "Some memory stores could not be cleared. Please retry.",
            },
            500,
        )
    return (
        {
            "authenticated": True,
            "cleared": True,
            "receipt": receipt_box,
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
    if not verified_uid:
        return None, {"error": "authentication_required"}, 401
    limited, _ = _check_chat_rate_limit(req_obj, verified_uid, limit=25, window_s=60.0, bucket="tts")
    if limited:
        return None, {"error": "rate_limited"}, 429

    audio_bytes = None
    try:
        audio_bytes = _synthesize_webapp_tts_bytes(raw_text)
    except Exception as e:
        logger.debug("WebApp /api/tts notice: %s", e)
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

    resp = Response(
        audio_bytes,
        mimetype="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )
    _apply_cors_headers(resp)
    return resp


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
            "db_priority": " -> ".join(DATABASE_PRIORITY_ORDER),
            "fts5_enabled": is_fts5_enabled(),
            "business_connections": len(_business_connections),
            "ram_mb": metrics.get("ram_mb", 0),
            "leader_lease": _safe_leader_lease_health(),
            "userbot_shield": _safe_userbot_shield_health(),
            "secretary_custom": s_cfg.get("custom_prompt", ""),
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
            persisted = await set_chatbot_mode(value.lower())
            if not persisted:
                return {"ok": False, "error": "persist_failed", "chatbot_mode": value.lower()}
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
        return {"authorized": True, **res}, (200 if res.get("ok") else (503 if res.get("error") == "persist_failed" else 400))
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


def _safe_mongo_primary_health() -> dict:
    try:
        import nexichat as _nx_pkg
        if hasattr(_nx_pkg, "get_mongo_primary_status"):
            return dict(_nx_pkg.get_mongo_primary_status())
        return {"degraded": bool(getattr(_nx_pkg, "MONGO_PRIMARY_DEGRADED", False))}
    except Exception:
        return {"degraded": False}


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
        logger.debug("suppressed error in %s", __name__, exc_info=True)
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
        logger.debug("suppressed error in %s", __name__, exc_info=True)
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
        logger.debug("suppressed error in %s", __name__, exc_info=True)
    mongo_primary_st = _safe_mongo_primary_health()
    failed_unique_indexes: list[str] = []
    try:
        from nexichat.database.chatbot import _FAILED_UNIQUE_INDEXES
        failed_unique_indexes = list(_FAILED_UNIQUE_INDEXES or [])
    except Exception:
        failed_unique_indexes = []
    return {
        "mongo_primary": mongo_primary_st,
        "failed_unique_indexes": failed_unique_indexes,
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
        "status": "degraded" if (mongo_primary_st.get("degraded") or failed_unique_indexes) else metrics.get("status", "healthy"),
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
    failed_idx: list[str] = []
    try:
        from nexichat.database.chatbot import _FAILED_UNIQUE_INDEXES
        failed_idx = list(_FAILED_UNIQUE_INDEXES or [])
    except Exception:
        failed_idx = []
    from config import is_env_true as _is_env_true
    status = "ok" if ((bot_ready or _is_env_true("TESTING")) and not failed_idx) else "degraded"
    return {
        "status": status,
        "service": "VIP Reaction & AI Chatbot",
        "failed_unique_indexes_count": len(failed_idx),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.route("/livez")
def livez():
    """Liveness probe for container orchestrators (always 200 while web server is alive; avoids restart-loops on DB degradation)."""
    return jsonify({"status": "alive"}), 200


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
    pub = _build_public_health_payload()
    return jsonify(pub), (200 if pub.get("status") == "ok" else 503)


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
            logger.info("Telegram Menu Button configured (%s -> %s): %s", text, clean_url, r.read(65_536).decode("utf-8", errors="replace"))
    except Exception as e:
        logger.debug("Failed to set Telegram menu button: %s", e)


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
                logger.info("Serving Web Health Server via Waitress WSGI on port %s.", port)
                _waitress_serve(app, host="0.0.0.0", port=port, threads=4)
                return
            except ImportError:
                pass
            app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False, threaded=True)
        except Exception as e:
            logger.error("Flask Web Health Server failed on port %s: %s", port, e)

    flask_thread = threading.Thread(target=_run, name="FlaskHealthServer", daemon=True)
    flask_thread.start()
    logger.info("Flask Web Health Server starting on port %s.", port)


def _http_get_ping(url: str, timeout: int = 8, *, allow_loopback: bool = False) -> None:
    clean = str(url or "").strip()
    if not clean.startswith(("http://", "https://")):
        raise ValueError("Only http:// and https:// schemes are permitted for keepalive pings")
    parsed = urllib.parse.urlparse(clean)
    host_l = (parsed.hostname or "").lower()
    if not host_l:
        raise ValueError("Keepalive ping URL must include a valid hostname")
    def _verify_ping_response(status_code: int, body_bytes: bytes) -> None:
        if not (200 <= int(status_code) < 300):
            raise RuntimeError(f"Keepalive ping returned HTTP {status_code}")
        raw_txt = (body_bytes or b"").decode("utf-8", errors="ignore").strip()
        if raw_txt.startswith("{"):
            try:
                parsed_body = json.loads(raw_txt)
                if isinstance(parsed_body, dict):
                    if parsed_body.get("ok") is False:
                        raise RuntimeError("Keepalive target reported ok=false")
                    st = str(parsed_body.get("status") or "").strip().lower()
                    if st and st not in ("ok", "healthy", "alive", "up", "pong"):
                        raise RuntimeError(f"Keepalive target reported unhealthy status={st}")
            except RuntimeError:
                raise
            except Exception as _je:
                logger.debug('Keepalive JSON body parse notice: %s', _je)

    if allow_loopback and host_l in ("127.0.0.1", "localhost", "::1"):
        req = urllib.request.Request(clean, headers={"User-Agent": "KoyebKeepAlive/2.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status_code = int(getattr(r, "status", 200) or 200)
            body = r.read(65536)
        _verify_ping_response(status_code, body)
        return
    from nexichat.utils.http_safety import safe_http_get_bytes
    status_code, _hdrs, body = safe_http_get_bytes(
        clean, timeout=float(timeout), max_bytes=65536, headers={"User-Agent": "KoyebKeepAlive/2.0"}
    )
    _verify_ping_response(status_code, body)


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
        try:
            await asyncio.wait_for(asyncio.to_thread(configure_telegram_menu_button, bot_token, public_url, "🌸 Anshika"), timeout=15.0)
        except asyncio.CancelledError:
            raise
        except Exception as menu_err:
            logger.debug("Telegram Menu Button startup notice: %s", menu_err)

    fail_streak = 0
    while True:
        try:
            raw_interval = (os.environ.get("KEEPALIVE_INTERVAL_S", "600") or "600").strip()
            try:
                parsed_interval = int(raw_interval)
            except (TypeError, ValueError):
                parsed_interval = 600
            sleep_duration = max(60, parsed_interval) + random.randint(10, 45)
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
                    logger.debug("Koyeb 24/7 Keep-Alive Ping successful (%d/%d target(s)).", ok_count, len(ping_targets))
                    fail_streak = 0
                else:
                    try:
                        await asyncio.wait_for(asyncio.to_thread(_http_get_ping, local_url, 8, allow_loopback=True), timeout=12.0)
                    except Exception:
                        logger.debug("suppressed error in %s", __name__, exc_info=True)
                    if last_err is not None:
                        raise last_err
            else:
                await asyncio.wait_for(asyncio.to_thread(_http_get_ping, local_url, 8, allow_loopback=True), timeout=12.0)
                logger.debug("Local keepalive ping successful (KOYEB_PUBLIC_URL unset).")
                fail_streak = 0
        except asyncio.CancelledError:
            break
        except Exception as e:
            fail_streak += 1
            if fail_streak in (1, 3) or fail_streak % 10 == 0:
                logger.warning("Koyeb Keep-Alive Ping notice (streak=%s): %s", fail_streak, e)
            else:
                logger.debug("Keep-Alive notice: %s", e)
            await asyncio.sleep(min(60.0, 5.0 * min(fail_streak, 12)))

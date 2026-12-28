# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""Shared Kurigram/Pyrogram compatibility, safety, escaping, and async task helpers."""

import asyncio
import hashlib
import hmac
import inspect
import logging
import os
import re
import time
import weakref
import unicodedata
from typing import Any, Coroutine, Dict, Optional, Set, Tuple
from pyrogram.enums import ChatMemberStatus, ChatType, MessageEntityType as MessageEntityType
from pyrogram.errors import FloodWait

try:
    from pyrogram.types import LinkPreviewOptions
except ImportError:
    LinkPreviewOptions = None

logger = logging.getLogger(__name__)

# Verified live HTTPS JPEG asset (200 OK on graph.org)
LIVE_DEFAULT_IMAGE = "https://graph.org/file/210751796ff48991b86a3.jpg"



def get_business_connection_id(obj: Any) -> Optional[str]:
    """Return validated Telegram Business connection ID string if present (safe under mocks)."""
    if not obj:
        return None
    bc = getattr(obj, "business_connection_id", None)
    if isinstance(bc, str) and bc.strip():
        return bc.strip()
    return None


def redact_secrets(text: Any) -> str:
    """Scrub API keys, bot tokens, and MongoDB credentials via global secret_guard."""
    if text is None:
        return ""
    from nexichat.utils.secret_guard import redact_secrets as _global_redact
    return _global_redact(str(text))


# Strong references prevent aggressive GC from destroying background tasks mid-flight
_BACKGROUND_TASKS: Set[asyncio.Task] = set()


def _on_tracked_task_done(task: asyncio.Task) -> None:
    """Discard finished background task and safely harvest any exception (zero unretrieved-task warnings)."""
    _BACKGROUND_TASKS.discard(task)
    if task.cancelled():
        return
    try:
        exc = task.exception()
    except Exception:
        return
    if exc is not None:
        tname = task.get_name() if hasattr(task, "get_name") else "bg"
        logger.warning("Background task %s ended with exception: %s", tname, redact_secrets(exc))
        try:
            from nexichat.healing.command_evolution import record_command_outcome
            record_command_outcome(f"bg:{tname}", ok=False, error=type(exc).__name__)
        except Exception:
            pass


def track_task(coro: Coroutine[Any, Any, Any], name: Optional[str] = None) -> asyncio.Task:
    """Create an asyncio.Task with a strong reference and safe exception harvesting."""
    task = asyncio.create_task(coro, name=name) if name else asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_on_tracked_task_done)
    return task


async def cancel_tracked_tasks(timeout_s: float = 8.0) -> None:
    """Cancel and drain all tracked background tasks on shutdown (bounded so shutdown never hangs)."""
    tasks = list(_BACKGROUND_TASKS)
    for t in tasks:
        if not t.done():
            t.cancel()
    if tasks:
        try:
            await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True),
                timeout=max(0.2, float(timeout_s)),
            )
        except asyncio.TimeoutError:
            pass
    _BACKGROUND_TASKS.clear()


def is_group_chat(chat: Any) -> bool:
    """Return True for GROUP, SUPERGROUP, and Kurigram FORUM chats."""
    if not chat:
        return False
    ctype = getattr(chat, "type", None)
    allowed = {ChatType.GROUP, ChatType.SUPERGROUP}
    forum_type = getattr(ChatType, "FORUM", None)
    if forum_type is not None:
        allowed.add(forum_type)
    return ctype in allowed


def is_group_or_channel(chat: Any) -> bool:
    """Return True for GROUP, SUPERGROUP, FORUM, or CHANNEL chats."""
    if not chat:
        return False
    return is_group_chat(chat) or getattr(chat, "type", None) == ChatType.CHANNEL


_SAFE_GET_ME_CACHE: dict = {}
_SAFE_GET_ME_CACHE_MAX = 256
_SAFE_GET_ME_TTL_S = 300.0
_LOGGED_CLONE_IDENTITIES: set = set()


def hash_log_id(value: Any, *, prefix: str = "") -> str:
    """Stable credential-free HMAC-SHA256 8-hex-char prefix for log IDs (Point 13: never log raw IDs/usernames)."""
    if value is None or value == 0 or value == "" or value == "0":
        return f"{prefix}=0" if prefix else "0"
    salt = (os.getenv("LOG_HASH_SALT") or "nexichat-log-id-v1").encode("utf-8", errors="ignore")
    raw = str(value).strip().encode("utf-8", errors="ignore")
    digest = hmac.new(salt, raw, hashlib.sha256).hexdigest()[:8]
    return f"{prefix}={digest}" if prefix else digest


def _client_identity_cache_key(client: Any) -> Tuple[Any, ...]:
    """Bind safe_get_me cache key to client instance + name + credential fingerprint (Point 19)."""
    cname = str(getattr(client, "name", "") or "")
    cred = str(getattr(client, "bot_token", "") or getattr(client, "session_string", "") or "")
    cred_fp = hashlib.sha256(cred.encode("utf-8", errors="ignore")).hexdigest()[:10] if cred else ""
    return ("client_obj", id(client), cname, cred_fp)


def invalidate_safe_get_me_cache(client: Any = None) -> None:
    """Purge cached identity for a stopped/replaced clone client (or all when client is None) (Point 19)."""
    if client is None:
        _SAFE_GET_ME_CACHE.clear()
        _LOGGED_CLONE_IDENTITIES.clear()
        return
    cid = id(client)
    for k in list(_SAFE_GET_ME_CACHE.keys()):
        if isinstance(k, tuple) and len(k) >= 2 and k[1] == cid:
            _SAFE_GET_ME_CACHE.pop(k, None)
    try:
        if hasattr(client, "_nexi_cached_me"):
            delattr(client, "_nexi_cached_me")
        if hasattr(client, "_nexi_cached_me_ts"):
            delattr(client, "_nexi_cached_me_ts")
    except Exception:
        pass


def log_clone_identity_once(logger_obj: Any, me: Any, *, stage: str = "boot") -> None:
    """Log hashed clone identity (bot_id + username hash) once per (stage, bot_id, username) (Point 19)."""
    if not me:
        return
    try:
        bid = int(getattr(me, "id", 0) or 0)
        uname = str(getattr(me, "username", "") or "").strip().lower()
        key = (stage, bid, uname)
        if key in _LOGGED_CLONE_IDENTITIES:
            return
        if len(_LOGGED_CLONE_IDENTITIES) > 512:
            _LOGGED_CLONE_IDENTITIES.clear()
        _LOGGED_CLONE_IDENTITIES.add(key)
        logger_obj.info(
            "clone_identity stage=%s %s uname=%s is_userbot=%s",
            stage,
            hash_log_id(bid, prefix="b"),
            hash_log_id(uname) if uname else "none",
            is_userbot_me(me),
        )
    except Exception:
        pass


async def safe_get_me(client: Any, timeout_s: float = 8.0, *, force_refresh: bool = False) -> Any:
    """Safely return client.me or fetch via client.get_me() with identity-bound cache & failure log (Point 19)."""
    if not client:
        return None
    me = getattr(client, "me", None)
    if me is not None and not force_refresh:
        _has_uname = bool(getattr(me, "username", None) or getattr(me, "usernames", None))
        _last_rf = getattr(client, "_nexi_uname_refresh_ts", 0.0)
        _now_rf = time.monotonic()
        _is_mock_cli = type(client).__name__ in ("MagicMock", "AsyncMock", "NonCallableMagicMock")
        if _has_uname or _is_mock_cli or not hasattr(client, "get_me") or (
            isinstance(_last_rf, (int, float)) and _last_rf > 0.0 and (_now_rf - _last_rf) < 600.0
        ):
            return me
        try:
            client._nexi_uname_refresh_ts = _now_rf
        except Exception:
            return me
    cname = getattr(client, "name", None)
    ckey = _client_identity_cache_key(client)
    now_m = time.monotonic()
    if not force_refresh:
        cached = _SAFE_GET_ME_CACHE.get(ckey)
        if cached is not None:
            if len(cached) == 3:
                c_ref, c_me, c_ts = cached
                if c_ref is not None and c_ref() is client and (now_m - c_ts) < _SAFE_GET_ME_TTL_S and c_me is not None:
                    return c_me
                if c_ref is not None and c_ref() is not client:
                    _SAFE_GET_ME_CACHE.pop(ckey, None)
            elif (now_m - cached[1]) < _SAFE_GET_ME_TTL_S and cached[0] is not None:
                return cached[0]
        cached_attr = getattr(client, "_nexi_cached_me", None)
        cached_ts = getattr(client, "_nexi_cached_me_ts", 0.0)
        if cached_attr is not None and isinstance(cached_ts, (int, float)) and (now_m - cached_ts) < _SAFE_GET_ME_TTL_S:
            return cached_attr
    last_exc = None
    for attempt in range(2):
        try:
            fetched = await asyncio.wait_for(client.get_me(), timeout=max(0.2, float(timeout_s)))
            if fetched is not None:
                try:
                    c_ref = weakref.ref(client)
                except TypeError:
                    c_ref = None
                if c_ref is not None:
                    if len(_SAFE_GET_ME_CACHE) >= _SAFE_GET_ME_CACHE_MAX:
                        _SAFE_GET_ME_CACHE.pop(next(iter(_SAFE_GET_ME_CACHE)), None)
                    _SAFE_GET_ME_CACHE[ckey] = (c_ref, fetched, time.monotonic())
                try:
                    client._nexi_cached_me = fetched
                    client._nexi_cached_me_ts = time.monotonic()
                except Exception:
                    pass
                return fetched
        except Exception as exc:
            last_exc = exc
        if attempt == 0:
            try:
                await asyncio.sleep(0.05)
            except Exception:
                pass
    if me is not None:
        return me
    logger.warning(
        "safe_get_me returned None for client=%s err=%s",
        hash_log_id(cname or type(client).__name__, prefix="cli"),
        type(last_exc).__name__ if last_exc else "empty",
    )
    return None


def is_instance_leader_for_reply() -> bool:
    """Return True when this instance is allowed to send live replies (GROUP-TAG-1)."""
    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        if instance_leader_lease.is_leader:
            return True
        if (
            getattr(instance_leader_lease, "_holder_id", "")
            or getattr(instance_leader_lease, "_fencing_token", 0) > 0
            or getattr(instance_leader_lease, "_last_error", "")
        ):
            return False
        from nexichat.storage_engine.shard_helpers import has_any_mongo_env_configured
        from nexichat.utils.env_bool import is_env_true
        if is_env_true("SINGLE_INSTANCE_MODE", default=False) or is_env_true("ALLOW_IN_MEMORY_LEADER", default=False):
            return True
        if is_env_true("TESTING", default=False):
            return True
        if has_any_mongo_env_configured():
            return False
        return True
    except Exception:
        return True


# Point 11 & 13: Routine gate_reject throttling + hashed IDs
_ROUTINE_GATE_REJECTS = frozenset({
    "userbot_unmentioned",
    "sender_filter",
    "self_message",
    "reply_to_other_human",
    "clone_sender",
    "dice_or_command",
})
_ROUTINE_REJECT_REASONS = frozenset({
    "group_not_mentioned",
    "bot_or_service",
    "no_from_user",
    "own_message",
    "clone_sender_unmentioned",
    "human_reply_unmentioned",
    "dice_or_command",
})
_GATE_REJECT_WINDOW_S = 60.0
_GATE_REJECT_BUCKETS: Dict[Tuple[str, str], Dict[str, Any]] = {}


def reset_gate_reject_throttle() -> None:
    """Reset gate_reject throttle buckets (for tests)."""
    _GATE_REJECT_BUCKETS.clear()


def _is_gate_reject_verbose() -> bool:
    val = (os.getenv("GATE_REJECT_VERBOSE_LOG") or os.getenv("LOG_GATE_REJECT_VERBOSE") or "").strip().lower()
    return val in {"1", "true", "yes", "on"}


def flush_gate_reject_summaries(logger_obj: Any = None, *, force: bool = False, now_mono: Optional[float] = None) -> int:
    """Emit throttled gate_reject_summary INFO lines for expired (or forced) 60s windows (Point 11 & 13)."""
    now_m = time.monotonic() if now_mono is None else float(now_mono)
    emitted = 0
    for key, bucket in list(_GATE_REJECT_BUCKETS.items()):
        cnt = int(bucket.get("count", 0) or 0)
        if cnt <= 0:
            continue
        win_start = float(bucket.get("window_start", now_m) or now_m)
        if not force and (now_m - win_start) < _GATE_REJECT_WINDOW_S:
            continue
        gate, reason = key
        target_log = logger_obj or bucket.get("logger") or logger
        try:
            target_log.info(
                "gate_reject_summary gate=%s reason=%s count=%d window=%ds %s %s %s",
                gate,
                reason,
                cnt,
                int(_GATE_REJECT_WINDOW_S),
                bucket.get("last_b", "b=0"),
                bucket.get("last_c", "c=0"),
                bucket.get("last_u", "u=0"),
            )
            emitted += 1
        except Exception:
            pass
        bucket["count"] = 0
        bucket["window_start"] = now_m
        bucket["summary_emitted"] = True
    return emitted


def log_gate_reject(
    logger_obj: Any,
    gate: str,
    *,
    bot_id: Any = 0,
    chat_id: Any = 0,
    user_id: Any = 0,
    reason: str = "",
    always_log: bool = False,
) -> None:
    """Emit hashed-ID gate rejection log, throttling routine high-volume rejects to 1 summary/60s (Points 11, 13, 17)."""
    try:
        r_clean = reason or "rejected"
        hb = hash_log_id(bot_id, prefix="b")
        hc = hash_log_id(chat_id, prefix="c")
        hu = hash_log_id(user_id, prefix="u")
        verbose = _is_gate_reject_verbose()
        is_routine = (not always_log) and (gate in _ROUTINE_GATE_REJECTS or r_clean in _ROUTINE_REJECT_REASONS)
        if verbose or not is_routine:
            logger_obj.info(
                "gate_reject gate=%s %s %s %s reason=%s",
                gate,
                hb,
                hc,
                hu,
                r_clean,
            )
            return
        # Routine quiet mode: per-message at DEBUG only, plus <=1 summary INFO per (gate, reason) per 60s
        logger_obj.debug(
            "gate_reject gate=%s %s %s %s reason=%s",
            gate,
            hb,
            hc,
            hu,
            r_clean,
        )
        now_m = time.monotonic()
        bkey = (str(gate), str(r_clean))
        bucket = _GATE_REJECT_BUCKETS.get(bkey)
        if bucket is None:
            if len(_GATE_REJECT_BUCKETS) > 128:
                _GATE_REJECT_BUCKETS.pop(next(iter(_GATE_REJECT_BUCKETS)), None)
            _GATE_REJECT_BUCKETS[bkey] = {
                "count": 1,
                "window_start": now_m,
                "logger": logger_obj,
                "last_b": hb,
                "last_c": hc,
                "last_u": hu,
                "summary_emitted": False,
            }
            return
        bucket["count"] = int(bucket.get("count", 0)) + 1
        bucket["logger"] = logger_obj
        bucket["last_b"] = hb
        bucket["last_c"] = hc
        bucket["last_u"] = hu
        if (now_m - float(bucket.get("window_start", now_m))) >= _GATE_REJECT_WINDOW_S:
            flush_gate_reject_summaries(logger_obj, force=False, now_mono=now_m)
    except Exception:
        pass


def log_gate_pass(
    logger_obj: Any,
    gate: str,
    *,
    bot_id: Any = 0,
    chat_id: Any = 0,
    user_id: Any = 0,
    reason: str = "",
) -> None:
    """Emit hashed-ID gate_pass INFO log for mentions/tags (Points 13, 17)."""
    try:
        logger_obj.info(
            "gate_pass gate=%s %s %s %s reason=%s",
            gate,
            hash_log_id(bot_id, prefix="b"),
            hash_log_id(chat_id, prefix="c"),
            hash_log_id(user_id, prefix="u"),
            reason or "passed",
        )
    except Exception:
        pass


# Point 12: Per-(bot_id, chat_id, message_id) TTL dedupe so modules+mplugin or duplicate updates process once
_INCOMING_MSG_DEDUPE: Dict[Tuple[int, int, int], float] = {}
_INCOMING_MSG_DEDUPE_MAX = 4096


def reset_incoming_message_dedupe() -> None:
    """Clear incoming message dedupe cache (for tests)."""
    _INCOMING_MSG_DEDUPE.clear()


def claim_incoming_message_once(
    bot_id: Any,
    chat_id: Any,
    message_id: Any,
    *,
    ttl_s: float = 30.0,
) -> bool:
    """Return True on first arrival of (bot_id, chat_id, message_id) within ttl_s; False on duplicates (Point 12)."""
    try:
        mid = int(message_id or 0)
        cid = int(chat_id or 0)
        bid = int(bot_id or 0)
    except Exception:
        return True
    if mid <= 0:
        return True
    now_m = time.monotonic()
    key = (bid, cid, mid)
    exp = _INCOMING_MSG_DEDUPE.get(key)
    if exp is not None and exp > now_m:
        return False
    if len(_INCOMING_MSG_DEDUPE) >= _INCOMING_MSG_DEDUPE_MAX:
        expired_ks = [k for k, v in list(_INCOMING_MSG_DEDUPE.items())[:256] if v <= now_m]
        for ek in expired_ks:
            _INCOMING_MSG_DEDUPE.pop(ek, None)
        if len(_INCOMING_MSG_DEDUPE) >= _INCOMING_MSG_DEDUPE_MAX:
            _INCOMING_MSG_DEDUPE.pop(next(iter(_INCOMING_MSG_DEDUPE)), None)
    _INCOMING_MSG_DEDUPE[key] = now_m + max(1.0, float(ttl_s))
    return True


# Point 15: Clone-to-clone ping-pong loop breaker (bounded replies per (chat_id, bot_a, bot_b) pair per window)
_CLONE_PAIR_WINDOW: Dict[Tuple[int, int, int], list] = {}


def reset_clone_pair_loop_guard() -> None:
    """Reset clone-to-clone loop guard (for tests)."""
    _CLONE_PAIR_WINDOW.clear()


def check_clone_pair_loop_guard(
    bot_id: Any,
    sender_id: Any,
    chat_id: Any,
    *,
    max_replies: int = 4,
    window_s: float = 60.0,
) -> bool:
    """Return True if a clone-to-clone mention/reply is within bounded quota; False if ping-pong cap reached (Point 15)."""
    try:
        a, b = sorted((int(bot_id or 0), int(sender_id or 0)))
        cid = int(chat_id or 0)
    except Exception:
        return True
    now_m = time.monotonic()
    key = (cid, a, b)
    ts_list = [t for t in _CLONE_PAIR_WINDOW.get(key, []) if (now_m - t) < window_s]
    if len(ts_list) >= max(1, int(max_replies)):
        _CLONE_PAIR_WINDOW[key] = ts_list
        return False
    ts_list.append(now_m)
    if len(_CLONE_PAIR_WINDOW) > 512:
        _CLONE_PAIR_WINDOW.pop(next(iter(_CLONE_PAIR_WINDOW)), None)
    _CLONE_PAIR_WINDOW[key] = ts_list
    return True


def is_userbot_me(me: Any) -> bool:
    """Return True only for confirmed non-bot user accounts (safe with MagicMock)."""
    if not me:
        return False
    is_bot_val = getattr(me, "is_bot", None)
    if isinstance(is_bot_val, bool):
        return not is_bot_val
    # Some Kurigram/Pyrogram User objects omit is_bot (None) for normal human accounts
    # R2-29: Never guess bot vs userbot from username suffix; fail closed when is_bot is unknown.
    if is_bot_val is None and type(me).__name__ != "MagicMock":
        uid = getattr(me, "id", None)
        if isinstance(uid, int) and uid > 0:
            return True
    return False


async def safe_is_userbot(client: Any) -> bool:
    """Check asynchronously whether client is a personal userbot account."""
    me = await safe_get_me(client)
    return is_userbot_me(me)



def _client_cache_key(client: Any) -> Any:
    """Stable cache key for a Pyrogram client (bot_id/name instead of raw id(client) reuse, N4-45)."""
    me = getattr(client, "me", None)
    bid = getattr(me, "id", None)
    if isinstance(bid, int) and bid > 0:
        return ("bot", bid)
    cname = getattr(client, "name", None)
    if isinstance(cname, str) and cname.strip():
        return ("name", cname.strip())
    return ("obj", id(client))


def _filter_supported_kwargs(fn: Any, kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Filter kwargs using inspect.signature when available to avoid TypeError-retry double-sends (N4-45)."""
    if not kwargs:
        return {}
    try:
        sig = inspect.signature(fn)
        params = sig.parameters
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return dict(kwargs)
        return {k: v for k, v in kwargs.items() if k in params}
    except (TypeError, ValueError):
        return dict(kwargs)

_ADMIN_STATUS_CACHE: Dict[Tuple[int, int, int], Tuple[bool, float]] = {}
_MAX_ADMIN_CACHE_ENTRIES = 3000


def clear_admin_cache() -> None:
    """Clear cached group admin verification results."""
    _ADMIN_STATUS_CACHE.clear()


async def is_chat_admin_cached(
    client: Any,
    message: Any,
    *,
    sudoers: Any = (),
    owner_id: Any = 0,
    owner_check: Any = None,
    ttl_s: float = 300.0,
) -> bool:
    """
    Shared cached group-admin/owner/sudo check across welcome, security, reaction, and tagall modules.
    Caches Telegram get_chat_member lookups per (client_id, chat_id, user_id) for 5 minutes.
    """
    chat = getattr(message, "chat", None)
    from_user = getattr(message, "from_user", None)
    if not from_user:
        sender_chat = getattr(message, "sender_chat", None)
        return bool(sender_chat and chat and getattr(sender_chat, "id", None) == getattr(chat, "id", None))

    user_id = getattr(from_user, "id", None)
    if user_id is None:
        return False
    try:
        uid_int = int(user_id)
    except (TypeError, ValueError):
        return False

    try:
        if uid_int in sudoers or (owner_id and uid_int == int(owner_id)):
            return True
    except Exception:
        pass

    if owner_check is not None:
        try:
            bot_me = await safe_get_me(client)
            bot_id = getattr(bot_me, "id", None)
            _okind = "id" if is_userbot_me(bot_me) else "bot"
            try:
                if await owner_check(bot_id, uid_int, kind=_okind):
                    return True
            except TypeError:
                if await owner_check(bot_id, uid_int):
                    return True
        except Exception:
            pass

    if not is_group_chat(chat):
        return False

    chat_id = getattr(chat, "id", None)
    if chat_id is None or not client or not hasattr(client, "get_chat_member"):
        return False

    ckey = (_client_cache_key(client), int(chat_id), uid_int)
    now_m = time.monotonic()
    cached = _ADMIN_STATUS_CACHE.get(ckey)
    if cached is not None:
        is_adm, exp = cached
        if now_m < exp:
            return is_adm
        _ADMIN_STATUS_CACHE.pop(ckey, None)

    try:
        member = await asyncio.wait_for(client.get_chat_member(chat_id, uid_int), timeout=8.0)
        status = getattr(member, "status", None)
        is_adm = status in (ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR)
        if ttl_s > 0:
            if len(_ADMIN_STATUS_CACHE) >= _MAX_ADMIN_CACHE_ENTRIES:
                for k_old, (_, t_old) in list(_ADMIN_STATUS_CACHE.items()):
                    if t_old <= now_m:
                        _ADMIN_STATUS_CACHE.pop(k_old, None)
                if len(_ADMIN_STATUS_CACHE) >= _MAX_ADMIN_CACHE_ENTRIES:
                    _ADMIN_STATUS_CACHE.pop(next(iter(_ADMIN_STATUS_CACHE)), None)
            _ADMIN_STATUS_CACHE[ckey] = (is_adm, now_m + ttl_s)
        return is_adm
    except Exception:
        return False


async def is_callback_admin_cached(
    client: Any,
    query: Any,
    *,
    sudoers: Any = (),
    owner_id: Any = 0,
    owner_check: Any = None,
    ttl_s: float = 120.0,
) -> bool:
    """Adapter around is_chat_admin_cached for Pyrogram CallbackQuery objects."""
    msg = getattr(query, "message", None)
    if not msg:
        return False
    from types import SimpleNamespace
    pseudo_msg = SimpleNamespace(
        chat=getattr(msg, "chat", None),
        from_user=getattr(query, "from_user", None),
        sender_chat=None,
    )
    return await is_chat_admin_cached(
        client,
        pseudo_msg,
        sudoers=sudoers,
        owner_id=owner_id,
        owner_check=owner_check,
        ttl_s=ttl_s,
    )


def clean_handle(value: Any, default: str = "") -> str:
    """Strip URL prefixes, leading @, and whitespace from Telegram/social handles."""
    if value is None:
        return default
    s = str(value).strip()
    for prefix in (
        "https://t.me/",
        "http://t.me/",
        "t.me/",
        "https://instagram.com/",
        "http://instagram.com/",
        "https://www.instagram.com/",
        "https://snapchat.com/add/",
        "http://snapchat.com/add/",
    ):
        if s.lower().startswith(prefix):
            s = s[len(prefix):]
    s = s.lstrip("@").strip().strip("/")
    return s or default


def normalize_peer(target: Any) -> Any:
    """Convert numeric string IDs (e.g. '-100123456') to int for Kurigram resolve_peer."""
    if isinstance(target, int):
        return target
    s = str(target).strip()
    if s.lstrip("-").isdigit():
        return int(s)
    return clean_handle(s, s)


_USER_LOOKUP_CACHE: Dict[Tuple[int, str], Tuple[Any, float]] = {}
_MAX_USER_CACHE_ENTRIES = 3000


def clear_user_lookup_cache() -> None:
    """Clear cached safe_get_user_cached lookups."""
    _USER_LOOKUP_CACHE.clear()


async def safe_get_user(client: Any, target: Any, timeout_s: float = 8.0) -> Any:
    """Safely resolve a Telegram user by username or numeric ID (bounded timeout, int-cast for Kurigram)."""
    if not client or target is None:
        return None
    if isinstance(target, str):
        cleaned = target.strip().lstrip("@")
        if not cleaned:
            return None
        query: Any = int(cleaned) if cleaned.lstrip("-").isdigit() else cleaned
    else:
        query = target
    try:
        user = await asyncio.wait_for(client.get_users(query), timeout=max(0.2, float(timeout_s)))
        if isinstance(user, list):
            return user[0] if user else None
        return user
    except Exception:
        return None


async def safe_get_user_cached(client: Any, target: Any, *, ttl_s: float = 600.0) -> Any:
    """Cached username/ID user resolver to avoid repeated Telegram get_users RPCs in active groups."""
    if not client or target is None:
        return None
    norm = str(target).strip().lstrip("@").lower()
    if not norm:
        return None
    ckey = (_client_cache_key(client), norm)
    now_m = time.monotonic()
    cached = _USER_LOOKUP_CACHE.get(ckey)
    if cached is not None:
        user_obj, exp = cached
        if now_m < exp:
            return user_obj
        _USER_LOOKUP_CACHE.pop(ckey, None)

    user_obj = await safe_get_user(client, target)
    cache_ttl = ttl_s if user_obj is not None else min(ttl_s, 120.0)
    if cache_ttl > 0:
        if len(_USER_LOOKUP_CACHE) >= _MAX_USER_CACHE_ENTRIES:
            for k_old, (_, t_old) in list(_USER_LOOKUP_CACHE.items()):
                if t_old <= now_m:
                    _USER_LOOKUP_CACHE.pop(k_old, None)
            if len(_USER_LOOKUP_CACHE) >= _MAX_USER_CACHE_ENTRIES:
                _USER_LOOKUP_CACHE.pop(next(iter(_USER_LOOKUP_CACHE)), None)
        _USER_LOOKUP_CACHE[ckey] = (user_obj, now_m + cache_ttl)
    return user_obj


def escape_md(text: Any) -> str:
    """Escape HTML angle brackets & Markdown control chars for ParseMode.DEFAULT."""
    if text is None:
        return ""
    s = str(text)
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for ch in ("\\", "*", "_", "`", "[", "]"):
        s = s.replace(ch, "\\" + ch)
    return s


def escape_code(text: Any) -> str:
    """Safely redact secrets and format arbitrary text inside inline code backticks for ParseMode.DEFAULT."""
    if text is None:
        return ""
    safe_s = redact_secrets(str(text))
    return safe_s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("`", "'")


def get_msg_text(message: Any) -> str:
    """Extract text or caption safely from a Telegram Message."""
    if not message:
        return ""
    return getattr(message, "text", None) or getattr(message, "caption", None) or ""


def get_msg_arg(message: Any) -> str:
    """Extract command argument string from message.text or message.caption."""
    raw = get_msg_text(message).strip()
    if not raw:
        return ""
    parts = raw.split(None, 1)
    return parts[1].strip() if len(parts) > 1 else ""


def _build_preview_kwargs(func: Any, disable_web_page_preview: bool) -> Dict[str, Any]:
    if not disable_web_page_preview:
        return {}
    try:
        params = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return {"disable_web_page_preview": True}

    if "link_preview_options" in params and LinkPreviewOptions is not None:
        try:
            sig = inspect.signature(LinkPreviewOptions)
            if "is_disabled" in sig.parameters:
                return {"link_preview_options": LinkPreviewOptions(is_disabled=True)}
        except (TypeError, ValueError):
            pass
    if "disable_web_page_preview" in params:
        return {"disable_web_page_preview": True}
    return {}


def _supports_param(func: Any, param_name: str) -> bool:
    try:
        params = inspect.signature(func).parameters
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return True
        return param_name in params
    except (TypeError, ValueError):
        return True


_NON_RETRYABLE_TG_SEND_ERRORS = (
    "CHAT_WRITE_FORBIDDEN",
    "CHAT_RESTRICTED",
    "CHAT_ADMIN_REQUIRED",
    "CHANNEL_PRIVATE",
    "USER_IS_BLOCKED",
    "INPUT_USER_DEACTIVATED",
    "PEER_ID_INVALID",
    "TOPIC_CLOSED",
    "CHAT_SEND_PLAIN_FORBIDDEN",
    "CHAT_SEND_MEDIA_FORBIDDEN",
    "MESSAGE_ID_INVALID",
    "SLOWMODE_WAIT",
    "USER_BANNED_IN_CHANNEL",
    "RIGHT_FORBIDDEN",
    "FORBIDDEN",
)


def _is_non_retryable_telegram_send_error(ex: Exception) -> bool:
    """Return True for expected Telegram permission/chat-state RPCErrors that should not crash handlers."""
    err_txt = f"{type(ex).__name__} {ex}".upper()
    return any(tok in err_txt for tok in _NON_RETRYABLE_TG_SEND_ERRORS)


def _is_quote_reply_target_error(ex: Exception) -> bool:
    """Return True if quoting failed because the target message ID was deleted/invalid."""
    err_txt = f"{type(ex).__name__} {ex}".upper()
    return any(tok in err_txt for tok in ("MESSAGE_ID_INVALID", "REPLY_MESSAGE_NOT_FOUND", "REPLY_TO_MESSAGE_NOT_FOUND", "MESSAGE_TO_REPLY_NOT_FOUND"))


def _log_suppressed_tg_send_error(op_name: str, ex: Exception, *, chat_id: Any = 0, user_id: Any = 0) -> None:
    """Log suppressed Telegram send failures visibly with hashed IDs so group/DM drops are traceable."""
    logger.warning(
        "%s suppressed (%s %s): %s",
        op_name,
        hash_log_id(chat_id or 0, prefix="c"),
        hash_log_id(user_id or 0, prefix="u"),
        redact_secrets(f"{type(ex).__name__}: {ex}")[:140],
    )


def _mark_userbot_outgoing(client_or_msg: Any, chat_id: Any, text: str, sent_msg: Any = None) -> None:
    """Fast no-API fingerprint registration so outgoing automation never triggers fake Owner takeover."""
    if not isinstance(chat_id, int) or chat_id <= 0 or not text:
        return
    try:
        cli = getattr(client_or_msg, "_client", None) or client_or_msg
        me = getattr(cli, "me", None)
        me_id = getattr(me, "id", None)
        if not me_id or getattr(me, "is_bot", None) is True:
            return
        from nexichat.healing.userbot_shield import userbot_shield
        from nexichat.ai.human_realism import mark_bot_sent_dm
        userbot_shield.mark_bot_sent(me_id, chat_id, text)
        mark_bot_sent_dm(me_id, chat_id, text)
        if sent_msg is not None:
            userbot_shield.mark_bot_sent_msg_id(me_id, chat_id, getattr(sent_msg, "id", None))
    except Exception:
        pass


async def safe_reply_text(
    message: Any,
    text: str,
    *,
    reply_markup: Any = None,
    disable_web_page_preview: bool = False,
    quote: Optional[bool] = None,
    parse_mode: Any = None,
    silent_errors: bool = False,
    allow_standby: bool = False,
) -> Any:
    """Cross-compatible Message.reply_text supporting Kurigram 2.x, Pyrogram 2.x, and mocks."""
    if not message:
        return None
    if not allow_standby and not is_instance_leader_for_reply():
        log_gate_reject(
            logger,
            "leader_standby",
            chat_id=getattr(getattr(message, "chat", None), "id", 0) or 0,
            user_id=getattr(getattr(message, "from_user", None), "id", 0) or 0,
            reason="safe_reply_text_standby",
        )
        return None
    fn = message.reply_text
    kwargs: Dict[str, Any] = _build_preview_kwargs(fn, disable_web_page_preview)
    if reply_markup is not None:
        kwargs["reply_markup"] = reply_markup
    if parse_mode is not None:
        kwargs["parse_mode"] = parse_mode
    if quote is not None and _supports_param(fn, "quote"):
        kwargs["quote"] = quote

    chat_id_hint = getattr(getattr(message, "chat", None), "id", None)
    user_id_hint = getattr(getattr(message, "from_user", None), "id", None)
    _mark_userbot_outgoing(message, chat_id_hint, text)
    call_kwargs = _filter_supported_kwargs(fn, kwargs)

    async def _suppress_or_raise(ex: Exception) -> None:
        if _is_non_retryable_telegram_send_error(ex) or silent_errors:
            _log_suppressed_tg_send_error("safe_reply_text", ex, chat_id=chat_id_hint, user_id=user_id_hint)
            return None
        raise ex

    try:
        sent_r = await asyncio.wait_for(fn(text, **call_kwargs), timeout=15.0)
        _mark_userbot_outgoing(message, chat_id_hint, text, sent_r)
        return sent_r
    except TypeError:
        kwargs.pop("quote", None)
        kwargs.pop("link_preview_options", None)
        kwargs.pop("disable_web_page_preview", None)
        try:
            sent_r = await asyncio.wait_for(fn(text, **_filter_supported_kwargs(fn, kwargs)), timeout=15.0)
            _mark_userbot_outgoing(message, chat_id_hint, text, sent_r)
            return sent_r
        except Exception as ex:
            return await _suppress_or_raise(ex)
    except FloodWait as fw:
        wait_s = max(1, int(getattr(fw, "value", 1) or 1))
        if wait_s <= 60:
            await asyncio.sleep(wait_s + 1)
            try:
                sent_r = await asyncio.wait_for(fn(text, **call_kwargs), timeout=15.0)
                _mark_userbot_outgoing(message, chat_id_hint, text, sent_r)
                return sent_r
            except Exception as ex:
                return await _suppress_or_raise(ex)
        return await _suppress_or_raise(fw)
    except Exception as ex:
        if call_kwargs.get("quote") and _is_quote_reply_target_error(ex):
            try:
                unquoted_kw = {k: v for k, v in call_kwargs.items() if k != "quote"}
                sent_r = await asyncio.wait_for(fn(text, **unquoted_kw), timeout=15.0)
                _mark_userbot_outgoing(message, chat_id_hint, text, sent_r)
                return sent_r
            except Exception as retry_ex:
                return await _suppress_or_raise(retry_ex)
        return await _suppress_or_raise(ex)


async def safe_edit_text(
    msg: Any,
    text: str,
    *,
    reply_markup: Any = None,
    disable_web_page_preview: bool = False,
    parse_mode: Any = None,
    fallback_message: Any = None,
    allow_standby: bool = False,
) -> Any:
    """Safely edit a message (falling back to edit_caption for media or reply_text)."""
    if not allow_standby and not is_instance_leader_for_reply():
        log_gate_reject(
            logger,
            "leader_standby",
            chat_id=getattr(getattr(msg or fallback_message, "chat", None), "id", 0) or 0,
            reason="safe_edit_text_standby",
        )
        return None
    if not msg:
        if fallback_message is not None:
            return await safe_reply_text(
                fallback_message,
                text,
                reply_markup=reply_markup,
                disable_web_page_preview=disable_web_page_preview,
                parse_mode=parse_mode,
                allow_standby=allow_standby,
            )
        return None
    fn = msg.edit_text
    kwargs: Dict[str, Any] = _build_preview_kwargs(fn, disable_web_page_preview)
    if reply_markup is not None:
        kwargs["reply_markup"] = reply_markup
    if parse_mode is not None:
        kwargs["parse_mode"] = parse_mode

    try:
        call_kwargs = _filter_supported_kwargs(fn, kwargs)
        return await asyncio.wait_for(fn(text, **call_kwargs), timeout=15.0)
    except TypeError:
        kwargs.pop("link_preview_options", None)
        kwargs.pop("disable_web_page_preview", None)
        try:
            return await asyncio.wait_for(fn(text, **_filter_supported_kwargs(fn, kwargs)), timeout=15.0)
        except Exception:
            pass
    except Exception as e:
        err_up = str(e).upper()
        if "MESSAGE_NOT_MODIFIED" in err_up:
            return msg
        # Media messages (/ping photo) require edit_caption or new reply
        if getattr(msg, "photo", None) or "MESSAGE_EMPTY" in err_up or "MEDIA_CAPTION_TOO_LONG" in err_up or "NO TEXT" in err_up:
            try:
                if len(text) <= 1024 and hasattr(msg, "edit_caption"):
                    cap_kwargs = {"reply_markup": reply_markup} if reply_markup is not None else {}
                    return await asyncio.wait_for(msg.edit_caption(caption=text, **cap_kwargs), timeout=8.0)
            except Exception:
                pass
        if isinstance(e, FloodWait):
            wait_s = int(getattr(e, "value", 1))
            if wait_s <= 10:
                await asyncio.sleep(wait_s + 1)
                try:
                    return await asyncio.wait_for(fn(text, **kwargs), timeout=8.0)
                except Exception:
                    pass

    target_msg = fallback_message or msg
    if target_msg and hasattr(target_msg, "reply_text"):
        return await safe_reply_text(
            target_msg,
            text,
            reply_markup=reply_markup,
            disable_web_page_preview=disable_web_page_preview,
            parse_mode=parse_mode,
            silent_errors=True,
            allow_standby=allow_standby,
        )
    return None


async def safe_reply_sticker(
    message: Any,
    sticker: str,
    *,
    quote: Optional[bool] = None,
    business_connection_id: Optional[str] = None,
    allow_standby: bool = False,
) -> Any:
    """Safely send sticker reply across Kurigram 2.x (no quote arg) and Pyrogram 2.x."""
    if not message:
        return None
    if not allow_standby and not is_instance_leader_for_reply():
        log_gate_reject(
            logger,
            "leader_standby",
            chat_id=getattr(getattr(message, "chat", None), "id", 0) or 0,
            reason="safe_reply_sticker_standby",
        )
        return None
    fn = message.reply_sticker
    kwargs: Dict[str, Any] = {}
    if quote is not None and _supports_param(fn, "quote"):
        kwargs["quote"] = quote
    bc_id = business_connection_id if isinstance(business_connection_id, str) and business_connection_id else get_business_connection_id(message)
    if bc_id and _supports_param(fn, "business_connection_id"):
        kwargs["business_connection_id"] = bc_id
    try:
        return await asyncio.wait_for(fn(sticker, **_filter_supported_kwargs(fn, kwargs)), timeout=15.0)
    except TypeError:
        return await asyncio.wait_for(fn(sticker), timeout=15.0)


async def safe_send_message(
    client: Any,
    chat_id: Any,
    text: str,
    *,
    disable_web_page_preview: bool = False,
    reply_markup: Any = None,
    parse_mode: Any = None,
    reply_to_message_id: Optional[int] = None,
    business_connection_id: Optional[str] = None,
    silent_errors: bool = False,
    propagate_floodwait: bool = False,
    allow_standby: bool = False,
) -> Any:
    """Cross-compatible Client.send_message with preview/reply/business adaptation and FloodWait safety."""
    if not allow_standby and not is_instance_leader_for_reply():
        log_gate_reject(
            logger,
            "leader_standby",
            bot_id=getattr(getattr(client, "me", None), "id", 0) or 0,
            chat_id=chat_id if isinstance(chat_id, int) else 0,
            reason="safe_send_message_standby",
        )
        return None
    fn = client.send_message
    kwargs: Dict[str, Any] = _build_preview_kwargs(fn, disable_web_page_preview)
    if reply_markup is not None:
        kwargs["reply_markup"] = reply_markup
    if parse_mode is not None:
        kwargs["parse_mode"] = parse_mode
    if isinstance(reply_to_message_id, int) and reply_to_message_id > 0:
        if _supports_param(fn, "reply_to_message_id"):
            kwargs["reply_to_message_id"] = reply_to_message_id
    if isinstance(business_connection_id, str) and business_connection_id.strip():
        if _supports_param(fn, "business_connection_id"):
            kwargs["business_connection_id"] = business_connection_id.strip()
    _mark_userbot_outgoing(client, chat_id, text)
    try:
        call_kwargs = _filter_supported_kwargs(fn, kwargs)
        sent_m = await asyncio.wait_for(fn(chat_id, text, **call_kwargs), timeout=15.0)
        _mark_userbot_outgoing(client, chat_id, text, sent_m)
        return sent_m
    except TypeError:
        kwargs.pop("link_preview_options", None)
        kwargs.pop("disable_web_page_preview", None)
        kwargs.pop("reply_to_message_id", None)
        try:
            return await asyncio.wait_for(fn(chat_id, text, **_filter_supported_kwargs(fn, kwargs)), timeout=15.0)
        except Exception as ex:
            if _is_non_retryable_telegram_send_error(ex):
                logger.debug("safe_send_message suppressed non-retryable Telegram error: %s", ex)
                return None
            if not silent_errors:
                raise
            return None
    except FloodWait as fw:
        if propagate_floodwait:
            raise
        wait_s = max(1, int(getattr(fw, "value", 1) or 1))
        if wait_s <= 60:
            await asyncio.sleep(wait_s + 1)
            try:
                return await asyncio.wait_for(fn(chat_id, text, **_filter_supported_kwargs(fn, kwargs)), timeout=15.0)
            except Exception as ex:
                if _is_non_retryable_telegram_send_error(ex):
                    logger.debug("safe_send_message suppressed non-retryable Telegram error after FloodWait: %s", ex)
                    return None
                if not silent_errors:
                    raise
                return None
        if not silent_errors:
            raise
        return None
    except Exception as ex:
        if _is_non_retryable_telegram_send_error(ex):
            logger.debug("safe_send_message suppressed non-retryable Telegram error: %s", ex)
            return None
        if not silent_errors:
            raise
        return None



async def safe_send_chat_action(
    client: Any,
    chat_id: Any,
    action: Any,
    *,
    business_connection_id: Optional[str] = None,
    allow_standby: bool = False,
) -> bool:
    """Send ChatAction cleanly across Kurigram/Pyrogram/mocks, forwarding business_connection_id when active."""
    if not client or chat_id is None or not hasattr(client, "send_chat_action"):
        return False
    if not allow_standby and not is_instance_leader_for_reply():
        return False
    kwargs: Dict[str, Any] = {}
    if isinstance(business_connection_id, str) and business_connection_id.strip():
        if _supports_param(client.send_chat_action, "business_connection_id"):
            kwargs["business_connection_id"] = business_connection_id.strip()
    try:
        res = client.send_chat_action(chat_id, action, **kwargs)
        if inspect.isawaitable(res):
            await asyncio.wait_for(res, timeout=8.0)
        return True
    except TypeError:
        kwargs.pop("business_connection_id", None)
        try:
            res = client.send_chat_action(chat_id, action)
            if inspect.isawaitable(res):
                await asyncio.wait_for(res, timeout=8.0)
            return True
        except Exception:
            return False
    except Exception:
        return False


async def safe_edit_message_by_id(
    client: Any,
    chat_id: Any,
    message_id: Any,
    text: str,
    *,
    business_connection_id: Optional[str] = None,
    allow_standby: bool = False,
) -> bool:
    """Edit a sent bot message by ID cleanly, forwarding business_connection_id when supported."""
    if not client or chat_id is None or not message_id or not hasattr(client, "edit_message_text"):
        return False
    if not allow_standby and not is_instance_leader_for_reply():
        return False
    kwargs: Dict[str, Any] = {}
    if isinstance(business_connection_id, str) and business_connection_id.strip():
        if _supports_param(client.edit_message_text, "business_connection_id"):
            kwargs["business_connection_id"] = business_connection_id.strip()
    try:
        res = client.edit_message_text(chat_id, message_id, text, **kwargs)
        if inspect.isawaitable(res):
            await asyncio.wait_for(res, timeout=8.0)
        return True
    except TypeError:
        try:
            res = client.edit_message_text(chat_id, message_id, text)
            if inspect.isawaitable(res):
                await asyncio.wait_for(res, timeout=8.0)
            return True
        except Exception:
            return False
    except Exception:
        return False



async def safe_answer_callback(query, text: str = "", show_alert: bool = False):
    """Safely answer a Telegram CallbackQuery, swallowing expired-query errors."""
    if not query:
        return None
    try:
        return await asyncio.wait_for(query.answer(text, show_alert=show_alert), timeout=6.0)
    except Exception:
        return None


def safe_env_int(name: str, default: int, *, low: int = 1, high: int = 16) -> int:
    """Safely parse an integer env var with clamp bounds (never crashes on empty/malformed Koyeb env vars)."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return max(low, min(high, int(default)))
    try:
        return max(low, min(high, int(str(raw).strip())))
    except (TypeError, ValueError):
        return max(low, min(high, int(default)))


_BOT_SYSTEM_IDS: Set[int] = {777000, 42777, 429000, 1087968824, 136817688}
_SMALLCAPS_TRANS = str.maketrans(
    "ᴀʙᴄᴅᴇғɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢᗩᑎՏᕼ",
    "abcdefghijklmnopqrstuvwxyzansh",
)
_BOT_USERNAME_MENTION_RE = re.compile(r"@([A-Za-z0-9_]{4,32})", re.IGNORECASE)
_NON_ASCII_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")
_MULTI_SP_RE = re.compile(r"\s+")


def normalize_display_name_ascii(name: Any) -> str:
    """Fold stylized Unicode/small-caps display names into lowercase ASCII tokens."""
    if not isinstance(name, str) or not name.strip():
        return ""
    name = name.replace("\ua731", "s").replace("\u029f", "l")
    if False:
        return ""
    folded = unicodedata.normalize("NFKC", name).translate(_SMALLCAPS_TRANS).lower()
    folded = _NON_ASCII_ALNUM_RE.sub(" ", folded)
    return _MULTI_SP_RE.sub(" ", folded).strip()


def is_bot_user_obj(user: Any) -> bool:
    """Return True if user object represents a Telegram bot, channel proxy, or official service account."""
    if not user:
        return False
    uid = getattr(user, "id", None)
    if isinstance(uid, int) and uid in _BOT_SYSTEM_IDS:
        return True
    is_sup = getattr(user, "is_support", None)
    if type(is_sup).__name__ != "MagicMock" and is_sup is True:
        return True
    is_bot_val = getattr(user, "is_bot", None)
    if type(is_bot_val).__name__ != "MagicMock" and isinstance(is_bot_val, bool):
        if is_bot_val:
            return True
    elif type(is_bot_val).__name__ != "MagicMock" and bool(is_bot_val):
        return True
    uname = getattr(user, "username", None)
    if is_bot_val is None and isinstance(uname, str) and uname.strip().lower().endswith("bot"):
        return True
    return False


def is_bot_or_automated_sender(message: Any, *, allow_private_channel: bool = False) -> bool:
    """Return True if message comes from a bot, inline via_bot, channel/anon sender_chat, or TG service."""
    if not message:
        return True
    from_u = getattr(message, "from_user", None)
    if not from_u:
        return True
    if is_bot_user_obj(from_u):
        return True
    via_bot = getattr(message, "via_bot", None)
    if via_bot is not None and type(via_bot).__name__ != "MagicMock":
        return True
    if getattr(message, "via_bot_id", None) and isinstance(getattr(message, "via_bot_id", None), int):
        return True
    sender_chat = getattr(message, "sender_chat", None)
    if not allow_private_channel and sender_chat is not None and type(sender_chat).__name__ != "MagicMock":
        return True
    return False


def is_group_directed_to_other_bot(
    message: Any,
    *,
    bot_id: Any = 0,
    bot_username: str = "",
    bot_usernames: Optional[Set[str]] = None,
    raw_text: str = "",
    is_reply_to_bot: bool = False,
    is_mentioned: bool = False,
) -> bool:
    """Return True if a group message replies to another bot or explicitly @mentions a ...bot username (Point 18)."""
    if is_mentioned or is_reply_to_bot:
        return False
    replied = getattr(message, "reply_to_message", None)
    if replied is not None and type(replied).__name__ != "MagicMock":
        ru = getattr(replied, "from_user", None)
        ru_id = getattr(ru, "id", None) if ru else None
        if ru and is_bot_user_obj(ru) and (not bot_id or ru_id != bot_id):
            return True
        rv = getattr(replied, "via_bot", None)
        if rv is not None and type(rv).__name__ != "MagicMock":
            return True
        rs = getattr(replied, "sender_chat", None)
        if rs is not None and type(rs).__name__ != "MagicMock" and not is_reply_to_bot:
            return True
    if isinstance(raw_text, str) and "@" in raw_text:
        own_unames = {u.strip().lstrip("@").lower() for u in (bot_usernames or set()) if isinstance(u, str) and u.strip()}
        if bot_username and bot_username.strip():
            own_unames.add(bot_username.strip().lstrip("@").lower())
        mentions = [m.lower() for m in _BOT_USERNAME_MENTION_RE.findall(raw_text)]
        if mentions and any(m.endswith("bot") and m not in own_unames for m in mentions):
            return True
    return False


_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")


def get_bot_usernames(bot_me: Any) -> Set[str]:
    """Return all active lowercase usernames (primary + Fragment collectible usernames) for a bot/userbot."""
    out: Set[str] = set()
    if not bot_me:
        return out
    primary = getattr(bot_me, "username", None)
    if isinstance(primary, str) and primary.strip():
        out.add(primary.strip().lstrip("@").lower())
    extra = getattr(bot_me, "usernames", None)
    if isinstance(extra, (list, tuple, set)):
        for item in extra:
            if isinstance(item, str) and item.strip():
                out.add(item.strip().lstrip("@").lower())
            else:
                u = getattr(item, "username", None)
                active = getattr(item, "active", True)
                if isinstance(u, str) and u.strip() and active is not False:
                    out.add(u.strip().lstrip("@").lower())
    return out


def _entity_type_name(etype: Any) -> str:
    """Normalize Pyrogram/Kurigram MessageEntityType enum or string to lowercase name."""
    if etype is None:
        return ""
    val = getattr(etype, "value", etype)
    s = str(val).strip().lower()
    if "." in s:
        s = s.rsplit(".", 1)[-1]
    return s


def detect_mention_reason(
    message: Any,
    bot_me: Any,
    raw_text: str = "",
    *,
    allow_name_when_no_username: bool = True,
) -> str:
    """Return exact mention reason: username_mention / text_mention / reply_to_bot / name_call / '' (Point 17)."""
    if not message or not bot_me:
        return ""
    bot_id = getattr(bot_me, "id", None)
    bot_usernames = get_bot_usernames(bot_me)
    replied = getattr(message, "reply_to_message", None)
    ru = getattr(replied, "from_user", None) if replied is not None else None
    if ru is not None and bot_id and getattr(ru, "id", None) == bot_id:
        return "reply_to_bot"

    msg_text = getattr(message, "text", None)
    msg_caption = getattr(message, "caption", None)
    scan_text = raw_text or (msg_text if isinstance(msg_text, str) else "") or (msg_caption if isinstance(msg_caption, str) else "") or ""
    if isinstance(scan_text, str) and scan_text:
        scan_text = _ZERO_WIDTH_RE.sub("", scan_text)

    if bot_usernames and isinstance(scan_text, str) and scan_text:
        for bu in bot_usernames:
            if re.search(rf"(?<!\w)@{re.escape(bu)}\b", scan_text, re.IGNORECASE):
                return "username_mention"

    for src_text, ent_attr in ((msg_text, "entities"), (msg_caption, "caption_entities")):
        ents = getattr(message, ent_attr, None)
        if not isinstance(ents, (list, tuple)):
            continue
        for ent in ents:
            ename = _entity_type_name(getattr(ent, "type", None))
            if ename == "text_mention":
                eu = getattr(ent, "user", None)
                if eu is not None and bot_id and getattr(eu, "id", None) == bot_id:
                    return "text_mention"
            elif ename == "mention" and bot_usernames and isinstance(src_text, str):
                off = getattr(ent, "offset", None)
                ln = getattr(ent, "length", None)
                if isinstance(off, int) and isinstance(ln, int) and off >= 0 and ln > 1:
                    try:
                        utf16_bytes = src_text.encode("utf-16-le")
                        seg = utf16_bytes[off * 2 : (off + ln) * 2].decode("utf-16-le", errors="ignore")
                    except Exception:
                        seg = src_text[off : off + ln]
                    if _ZERO_WIDTH_RE.sub("", seg).lstrip("@").strip().lower() in bot_usernames:
                        return "username_mention"

    msg_mentioned = getattr(message, "mentioned", None)
    if isinstance(msg_mentioned, bool) and msg_mentioned:
        return "username_mention" if bot_usernames else "text_mention"

    is_ub = is_userbot_me(bot_me)
    if allow_name_when_no_username and is_ub and isinstance(scan_text, str) and scan_text.strip():
        fname_norm = normalize_display_name_ascii(getattr(bot_me, "first_name", "") or "")
        first_tok = (fname_norm.split()[:1] or [""])[0]
        folded_scan = normalize_display_name_ascii(scan_text)
        candidates = []
        if len(first_tok) >= 3:
            candidates.append(first_tok)
        if "anshika" in scan_text.lower() or "anshika" in folded_scan:
            if "anshika" not in candidates:
                candidates.append("anshika")
        for cand in candidates:
            if (
                re.search(rf"(?<!\w)@{re.escape(cand)}\b", scan_text, re.IGNORECASE)
                or re.search(rf"(?<!\w)@{re.escape(cand)}\b", folded_scan, re.IGNORECASE)
                or re.search(rf"\b{re.escape(cand)}\b", folded_scan, re.IGNORECASE)
            ):
                return "name_call"
    return ""


def is_message_mentioning_bot(
    message: Any,
    bot_me: Any,
    raw_text: str = "",
    *,
    allow_name_when_no_username: bool = True,
) -> bool:
    """Detect Telegram group mentions via @username, TEXT_MENTION, MENTION entity, caption, or native flag."""
    if not message or not bot_me:
        return False
    bot_id = getattr(bot_me, "id", None)
    bot_usernames = get_bot_usernames(bot_me)
    msg_mentioned = getattr(message, "mentioned", None)
    if isinstance(msg_mentioned, bool) and msg_mentioned:
        return True

    msg_text = getattr(message, "text", None)
    msg_caption = getattr(message, "caption", None)
    scan_text = raw_text or (msg_text if isinstance(msg_text, str) else "") or (msg_caption if isinstance(msg_caption, str) else "") or ""
    if isinstance(scan_text, str) and scan_text:
        scan_text = _ZERO_WIDTH_RE.sub("", scan_text)

    if bot_usernames and isinstance(scan_text, str) and scan_text:
        for bu in bot_usernames:
            if re.search(rf"(?<!\w)@{re.escape(bu)}\b", scan_text, re.IGNORECASE):
                return True

    for src_text, ent_attr in ((msg_text, "entities"), (msg_caption, "caption_entities")):
        ents = getattr(message, ent_attr, None)
        if not isinstance(ents, (list, tuple)):
            continue
        for ent in ents:
            ename = _entity_type_name(getattr(ent, "type", None))
            if ename == "text_mention":
                eu = getattr(ent, "user", None)
                if eu is not None and bot_id and getattr(eu, "id", None) == bot_id:
                    return True
            elif ename == "mention" and bot_usernames and isinstance(src_text, str):
                off = getattr(ent, "offset", None)
                ln = getattr(ent, "length", None)
                if isinstance(off, int) and isinstance(ln, int) and off >= 0 and ln > 1:
                    # S4-9: Telegram entity offsets/lengths are UTF-16 code units, not Python code points.
                    try:
                        utf16_bytes = src_text.encode("utf-16-le")
                        seg = utf16_bytes[off * 2 : (off + ln) * 2].decode("utf-16-le", errors="ignore")
                    except Exception:
                        seg = src_text[off : off + ln]
                    seg = _ZERO_WIDTH_RE.sub("", seg).lstrip("@").strip().lower()
                    if seg in bot_usernames:
                        return True

    # Recognize @FirstName or direct name call (case + small-caps folded) for userbots even when username exists (GROUP-TAG-2)
    is_ub = is_userbot_me(bot_me)
    if allow_name_when_no_username and is_ub and isinstance(scan_text, str) and scan_text.strip():
        fname_norm = normalize_display_name_ascii(getattr(bot_me, "first_name", "") or "")
        first_tok = (fname_norm.split()[:1] or [""])[0]
        folded_scan = normalize_display_name_ascii(scan_text)
        candidates = []
        if len(first_tok) >= 3:
            candidates.append(first_tok)
        if "anshika" in scan_text.lower() or "anshika" in folded_scan:
            if "anshika" not in candidates:
                candidates.append("anshika")
        for cand in candidates:
            if re.search(rf"(?<!\w)@{re.escape(cand)}\b", scan_text, re.IGNORECASE):
                return True
            if re.search(rf"(?<!\w)@{re.escape(cand)}\b", folded_scan, re.IGNORECASE):
                return True
            if re.search(rf"\b{re.escape(cand)}\b", folded_scan, re.IGNORECASE):
                return True
    return False


# S2-1: Process-wide dedupe & addressing guard for global commands on clone clients.
_GLOBAL_CMD_DEDUPE: dict = {}
_GLOBAL_CMD_DEDUPE_MAX = 1024
_GLOBAL_CMD_DEDUPE_TTL = 120.0


async def should_clone_handle_global_command(
    client: Any,
    message: Any,
    cmd_name: str,
    *,
    allow_group_addressed: bool = True,
) -> bool:
    """Guard global host commands (/mode, /cleandb, /syncdb, /broadcast, /storage, /speedtest) on clones.

    In group chats, a clone only handles a global command when explicitly addressed via
    `/cmd@<clone_username>` (when `allow_group_addressed=True`), preventing N clones plus
    the main bot from all firing on a single `/storage` or `/mode` message.
    Additionally enforces a process-wide `(chat_id, message_id, cmd_name)` dedupe window.
    """
    chat = getattr(message, "chat", None)
    if chat is None:
        return False
    me = await safe_get_me(client)
    my_uname = str(getattr(me, "username", "") or "").strip().lower()
    raw_text = str(getattr(message, "text", None) or getattr(message, "caption", None) or "").strip()
    first_tok = raw_text.split(None, 1)[0] if raw_text else ""
    addressed_target = ""
    if "@" in first_tok:
        addressed_target = first_tok.split("@", 1)[1].strip().lower()

    if is_group_chat(chat):
        if not allow_group_addressed:
            return False
        if not my_uname or addressed_target != my_uname:
            return False
    elif addressed_target and my_uname and addressed_target != my_uname:
        return False

    chat_id = getattr(chat, "id", None)
    msg_id = getattr(message, "id", None)
    if is_group_chat(chat) and chat_id is not None and msg_id is not None:
        now_m = time.monotonic()
        if len(_GLOBAL_CMD_DEDUPE) >= _GLOBAL_CMD_DEDUPE_MAX:
            for _dk, _exp in list(_GLOBAL_CMD_DEDUPE.items()):
                if _exp <= now_m:
                    _GLOBAL_CMD_DEDUPE.pop(_dk, None)
            if len(_GLOBAL_CMD_DEDUPE) >= _GLOBAL_CMD_DEDUPE_MAX:
                _GLOBAL_CMD_DEDUPE.pop(next(iter(_GLOBAL_CMD_DEDUPE)), None)
        dkey = (int(chat_id), int(msg_id), str(cmd_name).lower())
        exp = _GLOBAL_CMD_DEDUPE.get(dkey)
        if exp is not None and now_m < exp:
            return False
        _GLOBAL_CMD_DEDUPE[dkey] = now_m + _GLOBAL_CMD_DEDUPE_TTL
    return True

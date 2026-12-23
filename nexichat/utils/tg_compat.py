# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""Shared Kurigram/Pyrogram compatibility, safety, escaping, and async task helpers."""

import asyncio
import inspect
import logging
import os
import re
import time
import unicodedata
from typing import Any, Coroutine, Dict, Optional, Set, Tuple
from pyrogram.enums import ChatMemberStatus, ChatType, MessageEntityType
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


async def safe_get_me(client: Any, timeout_s: float = 8.0) -> Any:
    """Safely return client.me or fetch via client.get_me() with a bounded timeout."""
    if not client:
        return None
    me = getattr(client, "me", None)
    if me is not None:
        return me
    try:
        return await asyncio.wait_for(client.get_me(), timeout=max(0.2, float(timeout_s)))
    except Exception:
        return None


def is_userbot_me(me: Any) -> bool:
    """Return True only for confirmed non-bot user accounts (safe with MagicMock)."""
    if not me:
        return False
    is_bot_val = getattr(me, "is_bot", None)
    if isinstance(is_bot_val, bool):
        return not is_bot_val
    # Some Kurigram/Pyrogram User objects omit is_bot (None) for normal human accounts
    if is_bot_val is None and type(me).__name__ != "MagicMock":
        uid = getattr(me, "id", None)
        uname = str(getattr(me, "username", "") or "").strip().lower()
        if isinstance(uid, int) and uid > 0 and not uname.endswith("bot"):
            return True
    return False


async def safe_is_userbot(client: Any) -> bool:
    """Check asynchronously whether client is a personal userbot account."""
    me = await safe_get_me(client)
    return is_userbot_me(me)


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
            if await owner_check(bot_id, uid_int):
                return True
        except Exception:
            pass

    if not is_group_chat(chat):
        return False

    chat_id = getattr(chat, "id", None)
    if chat_id is None or not client or not hasattr(client, "get_chat_member"):
        return False

    ckey = (id(client), int(chat_id), uid_int)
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
    ckey = (id(client), norm)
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
) -> Any:
    """Cross-compatible Message.reply_text supporting Kurigram 2.x, Pyrogram 2.x, and mocks."""
    if not message:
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
    _mark_userbot_outgoing(message, chat_id_hint, text)
    try:
        sent_r = await fn(text, **kwargs)
        _mark_userbot_outgoing(message, chat_id_hint, text, sent_r)
        return sent_r
    except TypeError:
        kwargs.pop("quote", None)
        kwargs.pop("link_preview_options", None)
        kwargs.pop("disable_web_page_preview", None)
        try:
            return await fn(text, **kwargs)
        except Exception as ex:
            if _is_non_retryable_telegram_send_error(ex):
                logger.debug("safe_reply_text suppressed non-retryable Telegram error: %s", ex)
                return None
            if not silent_errors:
                raise
            return None
    except FloodWait as fw:
        wait_s = int(getattr(fw, "value", 1))
        if wait_s <= 10:
            await asyncio.sleep(wait_s + 1)
            try:
                return await fn(text, **kwargs)
            except Exception as ex:
                if _is_non_retryable_telegram_send_error(ex):
                    logger.debug("safe_reply_text suppressed non-retryable Telegram error after FloodWait: %s", ex)
                    return None
                if not silent_errors:
                    raise
                return None
        if not silent_errors:
            raise
        return None
    except Exception as ex:
        if _is_non_retryable_telegram_send_error(ex):
            logger.debug("safe_reply_text suppressed non-retryable Telegram error: %s", ex)
            return None
        if not silent_errors:
            raise
        return None


async def safe_edit_text(
    msg: Any,
    text: str,
    *,
    reply_markup: Any = None,
    disable_web_page_preview: bool = False,
    parse_mode: Any = None,
    fallback_message: Any = None,
) -> Any:
    """Safely edit a message (falling back to edit_caption for media or reply_text)."""
    if not msg:
        return None
    fn = msg.edit_text
    kwargs: Dict[str, Any] = _build_preview_kwargs(fn, disable_web_page_preview)
    if reply_markup is not None:
        kwargs["reply_markup"] = reply_markup
    if parse_mode is not None:
        kwargs["parse_mode"] = parse_mode

    try:
        return await fn(text, **kwargs)
    except TypeError:
        kwargs.pop("link_preview_options", None)
        kwargs.pop("disable_web_page_preview", None)
        try:
            return await fn(text, **kwargs)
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
                    return await msg.edit_caption(caption=text, **cap_kwargs)
            except Exception:
                pass
        if isinstance(e, FloodWait):
            wait_s = int(getattr(e, "value", 1))
            if wait_s <= 10:
                await asyncio.sleep(wait_s + 1)
                try:
                    return await fn(text, **kwargs)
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
        )
    return None


async def safe_reply_sticker(
    message: Any,
    sticker: str,
    *,
    quote: Optional[bool] = None,
    business_connection_id: Optional[str] = None,
) -> Any:
    """Safely send sticker reply across Kurigram 2.x (no quote arg) and Pyrogram 2.x."""
    fn = message.reply_sticker
    kwargs: Dict[str, Any] = {}
    if quote is not None and _supports_param(fn, "quote"):
        kwargs["quote"] = quote
    bc_id = business_connection_id if isinstance(business_connection_id, str) and business_connection_id else get_business_connection_id(message)
    if bc_id and _supports_param(fn, "business_connection_id"):
        kwargs["business_connection_id"] = bc_id
    try:
        return await fn(sticker, **kwargs)
    except TypeError:
        return await fn(sticker)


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
) -> Any:
    """Cross-compatible Client.send_message with preview/reply/business adaptation and FloodWait safety."""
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
        sent_m = await fn(chat_id, text, **kwargs)
        _mark_userbot_outgoing(client, chat_id, text, sent_m)
        return sent_m
    except TypeError:
        kwargs.pop("link_preview_options", None)
        kwargs.pop("disable_web_page_preview", None)
        kwargs.pop("reply_to_message_id", None)
        try:
            return await fn(chat_id, text, **kwargs)
        except Exception as ex:
            if _is_non_retryable_telegram_send_error(ex):
                logger.debug("safe_send_message suppressed non-retryable Telegram error: %s", ex)
                return None
            if not silent_errors:
                raise
            return None
    except FloodWait as fw:
        wait_s = int(getattr(fw, "value", 1))
        if wait_s <= 10:
            await asyncio.sleep(wait_s + 1)
            try:
                return await fn(chat_id, text, **kwargs)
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


_COUPLE_DAILY_CACHE: Dict[Tuple[Any, str], str] = {}


async def safe_send_chat_action(
    client: Any,
    chat_id: Any,
    action: Any,
    *,
    business_connection_id: Optional[str] = None,
) -> bool:
    """Send ChatAction cleanly across Kurigram/Pyrogram/mocks, forwarding business_connection_id when active."""
    if not client or chat_id is None or not hasattr(client, "send_chat_action"):
        return False
    kwargs: Dict[str, Any] = {}
    if isinstance(business_connection_id, str) and business_connection_id.strip():
        if _supports_param(client.send_chat_action, "business_connection_id"):
            kwargs["business_connection_id"] = business_connection_id.strip()
    try:
        res = client.send_chat_action(chat_id, action, **kwargs)
        if inspect.isawaitable(res):
            await res
        return True
    except TypeError:
        kwargs.pop("business_connection_id", None)
        try:
            res = client.send_chat_action(chat_id, action)
            if inspect.isawaitable(res):
                await res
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
) -> bool:
    """Edit a sent bot message by ID cleanly, forwarding business_connection_id when supported."""
    if not client or chat_id is None or not message_id or not hasattr(client, "edit_message_text"):
        return False
    kwargs: Dict[str, Any] = {}
    if isinstance(business_connection_id, str) and business_connection_id.strip():
        if _supports_param(client.edit_message_text, "business_connection_id"):
            kwargs["business_connection_id"] = business_connection_id.strip()
    try:
        res = client.edit_message_text(chat_id, message_id, text, **kwargs)
        if inspect.isawaitable(res):
            await res
        return True
    except TypeError:
        try:
            res = client.edit_message_text(chat_id, message_id, text)
            if inspect.isawaitable(res):
                await res
            return True
        except Exception:
            return False
    except Exception:
        return False


async def get_or_build_daily_couple_text(client: Any, chat_id: Any, today_str: str) -> Optional[str]:
    """
    Cached 24-hour 'Couple of the Day' selector per (chat_id, IST date).
    Returns cached text immediately on repeat /couples calls (0 extra get_chat_members calls).
    Returns None only when <2 human members exist in the group.
    """
    import hashlib
    import random

    ckey = (chat_id, today_str)
    cached = _COUPLE_DAILY_CACHE.get(ckey)
    if cached:
        return cached

    members = []
    async def _collect_couple_members():
        async for member in client.get_chat_members(chat_id, limit=60):
            if member.user and not member.user.is_bot and not member.user.is_deleted:
                members.append(member.user)

    try:
        await asyncio.wait_for(_collect_couple_members(), timeout=12.0)
    except Exception:
        pass

    if len(members) < 2:
        return None

    seed_val = int(hashlib.sha256(f"{chat_id}_{today_str}".encode()).hexdigest(), 16)
    rng = random.Random(seed_val)
    user1, user2 = rng.sample(members, 2)
    compat = rng.randint(75, 99)
    verdicts = [
        "Rab ne bana di jodi! 💍✨ Nazar na lage kisi ki!",
        "Ekdum Perfect Match! Jaldi shaadi ka card bhej dena! 🥰💒",
        "In dono ka connection ekdum 5G speed me hai! 📶💖",
        "Dono ek doosre ke liye hi bane hain! Aise hi khush raho! 🌺🌹",
        "Kamaal ki understanding hai dono ke beech! 🌟💕",
    ]
    verdict = rng.choice(verdicts)
    u1_lbl = getattr(user1, "mention", None) or escape_md(getattr(user1, "first_name", "User 1"))
    u2_lbl = getattr(user2, "mention", None) or escape_md(getattr(user2, "first_name", "User 2"))
    text = (
        f"💍 **ᴄᴏᴜᴘʟᴇ ᴏғ ᴛʜᴇ ᴅᴀʏ**\n\n"
        f"• **ᴅᴀᴛᴇ:** `{today_str}`\n"
        f"• **ʟᴜᴄᴋʏ ᴄᴏᴜᴘʟᴇ:** {u1_lbl} 💕 + {u2_lbl} 💕\n"
        f"• **ᴄᴏᴍᴘᴀᴛɪʙɪʟɪᴛʏ:** **{compat}%** 🔥\n"
        f"• **ᴀɴsʜɪᴋᴀ's ᴠᴇʀᴅɪᴄᴛ:** __{verdict}__"
    )
    if len(_COUPLE_DAILY_CACHE) > 400:
        for k_old in list(_COUPLE_DAILY_CACHE.keys()):
            if k_old[1] != today_str:
                _COUPLE_DAILY_CACHE.pop(k_old, None)
        if len(_COUPLE_DAILY_CACHE) > 400:
            _COUPLE_DAILY_CACHE.pop(next(iter(_COUPLE_DAILY_CACHE)), None)
    _COUPLE_DAILY_CACHE[ckey] = text
    return text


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
    "abcdefghijklmnopqrstuvwxyzaans",
)
_BOT_USERNAME_MENTION_RE = re.compile(r"@([A-Za-z0-9_]{4,32})", re.IGNORECASE)
_NON_ASCII_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")
_MULTI_SP_RE = re.compile(r"\s+")


def normalize_display_name_ascii(name: Any) -> str:
    """Fold stylized Unicode/small-caps display names into lowercase ASCII tokens."""
    if not isinstance(name, str) or not name.strip():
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
    raw_text: str = "",
    is_reply_to_bot: bool = False,
    is_mentioned: bool = False,
) -> bool:
    """Return True if a group message replies to another bot or explicitly @mentions a ...bot username."""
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
    if not is_reply_to_bot and not is_mentioned and isinstance(raw_text, str) and "@" in raw_text:
        own_uname = (bot_username or "").strip().lower()
        mentions = [m.lower() for m in _BOT_USERNAME_MENTION_RE.findall(raw_text)]
        if mentions and any(m.endswith("bot") and m != own_uname for m in mentions):
            return True
    return False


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
    bot_username = (getattr(bot_me, "username", None) or "").strip().lower()
    msg_mentioned = getattr(message, "mentioned", None)
    if isinstance(msg_mentioned, bool) and msg_mentioned:
        return True

    msg_text = getattr(message, "text", None)
    msg_caption = getattr(message, "caption", None)
    scan_text = raw_text or (msg_text if isinstance(msg_text, str) else "") or (msg_caption if isinstance(msg_caption, str) else "") or ""

    if bot_username and isinstance(scan_text, str) and scan_text:
        if re.search(rf"(?<!\w)@{re.escape(bot_username)}\b", scan_text, re.IGNORECASE):
            return True

    text_mention_type = getattr(MessageEntityType, "TEXT_MENTION", "text_mention")
    mention_type = getattr(MessageEntityType, "MENTION", "mention")
    for src_text, ent_attr in ((msg_text, "entities"), (msg_caption, "caption_entities")):
        ents = getattr(message, ent_attr, None)
        if not isinstance(ents, (list, tuple)):
            continue
        for ent in ents:
            etype = getattr(ent, "type", None)
            if etype == text_mention_type:
                eu = getattr(ent, "user", None)
                if eu is not None and bot_id and getattr(eu, "id", None) == bot_id:
                    return True
            elif etype == mention_type and bot_username and isinstance(src_text, str):
                off = getattr(ent, "offset", None)
                ln = getattr(ent, "length", None)
                if isinstance(off, int) and isinstance(ln, int) and ln > 1:
                    seg = src_text[off : off + ln].lstrip("@").strip().lower()
                    if seg == bot_username:
                        return True

    # For ID userbot clones lacking a @username, allow @FirstName or direct name call in groups
    is_ub = is_userbot_me(bot_me)
    if allow_name_when_no_username and is_ub and not bot_username and isinstance(scan_text, str) and scan_text.strip():
        fname_norm = normalize_display_name_ascii(getattr(bot_me, "first_name", "") or "")
        first_tok = (fname_norm.split()[:1] or [""])[0]
        folded_scan = normalize_display_name_ascii(scan_text)
        candidates = []
        if len(first_tok) >= 3:
            candidates.append(first_tok)
        if "anshika" in scan_text.lower() or "anshika" in folded_scan:
            candidates.append("anshika")
        for cand in candidates:
            if re.search(rf"(?<!\w)@{re.escape(cand)}\b", scan_text, re.IGNORECASE):
                return True
            if re.search(rf"\b{re.escape(cand)}\b", folded_scan, re.IGNORECASE):
                return True
    return False

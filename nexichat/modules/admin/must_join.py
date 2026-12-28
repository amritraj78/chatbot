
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
  Ye file Force Subscribe (Must Join) feature implement karti hai.

Kaise kaam karta hai?
  1. Private chat me aane wale har naye user ko check karti hai ki usne Updates Channel
     (https://t.me/privatethink) join kiya hai ya nahi.
  2. Agar nahi kiya hai, toh bot user ko prompt karti hai join karne ke liye aur
     message processing stop_propagation() se pause kar deti hai.
================================================================================
"""

from nexichat.utils.cache_utils import BoundedDict
import asyncio
import logging
import time
from typing import Any, Dict, Optional, Tuple
from pyrogram import Client, filters
try:
    from pyrogram import StopPropagation
except ImportError:
    class StopPropagation(Exception):
        pass
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, Message
from pyrogram.errors import ChatAdminRequired, UserNotParticipant, ChatWriteForbidden, FloodWait

_NO_FALLBACK_ERRORS = (
    (asyncio.TimeoutError, FloodWait)
    if isinstance(FloodWait, type) and issubclass(FloodWait, Exception)
    else (asyncio.TimeoutError,)
)
from nexichat import nexichat as app, SUDOERS
from nexichat.utils.tg_compat import LIVE_DEFAULT_IMAGE, clean_handle, normalize_peer, safe_reply_text
from config import UPDATE_CHNL as MUST_JOIN, OWNER_ID

logger = logging.getLogger(__name__)
_last_admin_warning = 0

MUST_JOIN_CACHE_TTL_S = 120.0
NEGATIVE_JOIN_CACHE_TTL_S = 15.0
INVITE_LINK_CACHE_TTL_S = 1800.0
_MAX_JOIN_CACHE_SIZE = 5000
PROMPT_COOLDOWN_TTL_S = 5.0
_verified_join_cache: Dict[Tuple[str, int], float] = BoundedDict(max_size=2000)
_negative_join_cache: Dict[Tuple[str, int], float] = BoundedDict(max_size=2000)
_invite_link_cache: Dict[Tuple[int, str], Tuple[Optional[str], float]] = BoundedDict(max_size=500)
_prompt_cooldown_cache: Dict[Tuple[str, int], float] = BoundedDict(max_size=2000)


def clear_must_join_cache() -> None:
    """Clear verified member, negative-join, prompt cooldown, and invite-link caches (mainly for tests/admin resets)."""
    _verified_join_cache.clear()
    _negative_join_cache.clear()
    _invite_link_cache.clear()
    _prompt_cooldown_cache.clear()


def _is_negative_join_cached(channel_key: str, user_id: int, now: float) -> bool:
    key = (channel_key, user_id)
    exp = _negative_join_cache.get(key)
    if exp is None:
        return False
    if now < exp:
        return True
    _negative_join_cache.pop(key, None)
    return False


def _mark_negative_join_cached(channel_key: str, user_id: int, now: float) -> None:
    _verified_join_cache.pop((channel_key, user_id), None)
    _negative_join_cache[(channel_key, user_id)] = now + NEGATIVE_JOIN_CACHE_TTL_S


def _is_join_cached(channel_key: str, user_id: int, now: float) -> bool:
    key = (channel_key, user_id)
    exp = _verified_join_cache.get(key)
    if exp is None:
        return False
    if now < exp:
        return True
    _verified_join_cache.pop(key, None)
    return False


def _mark_join_cached(channel_key: str, user_id: int, now: float) -> None:
    if len(_verified_join_cache) >= _MAX_JOIN_CACHE_SIZE:
        for k, exp in list(_verified_join_cache.items()):
            if exp <= now:
                _verified_join_cache.pop(k, None)
        if len(_verified_join_cache) >= _MAX_JOIN_CACHE_SIZE:
            overflow = len(_verified_join_cache) - _MAX_JOIN_CACHE_SIZE + 1
            for k in list(_verified_join_cache.keys())[:overflow]:
                _verified_join_cache.pop(k, None)
    _negative_join_cache.pop((channel_key, user_id), None)
    _verified_join_cache[(channel_key, user_id)] = now + MUST_JOIN_CACHE_TTL_S


async def _resolve_channel_link(app: Client, channel_peer: Any, now: float) -> Optional[str]:
    if isinstance(channel_peer, str):
        return f"https://t.me/{channel_peer}"
    cache_key = (id(app), str(channel_peer))
    cached = _invite_link_cache.get(cache_key)
    if cached and now < cached[1]:
        return cached[0]
    link = None
    try:
        chat_info = await asyncio.wait_for(app.get_chat(channel_peer), timeout=8.0)
        uname = getattr(chat_info, "username", None)
        inv = getattr(chat_info, "invite_link", None)
        if inv:
            link = inv
        elif uname:
            link = f"https://t.me/{uname}"
    except Exception:
        link = None
    if link:
        _invite_link_cache[cache_key] = (link, now + INVITE_LINK_CACHE_TTL_S)
    return link


@app.on_message(filters.incoming & filters.private, group=-1)
async def must_join_channel(app: Client, msg: Message):
    global _last_admin_warning
    if not MUST_JOIN or not msg.from_user or (isinstance(getattr(msg.from_user, "is_bot", None), bool) and msg.from_user.is_bot):
        return

    # Don't restrict the bot owner or sudoers
    user_id = int(msg.from_user.id)
    if (int(OWNER_ID or 0) > 0 and user_id == int(OWNER_ID)) or user_id in SUDOERS:
        return

    channel_peer = normalize_peer(MUST_JOIN)
    if not channel_peer:
        return

    channel_key = str(channel_peer)
    now_mono = time.monotonic()
    if _is_join_cached(channel_key, user_id, now_mono):
        return

    try:
        try:
            if _is_negative_join_cached(channel_key, user_id, now_mono):
                raise UserNotParticipant
            member = await asyncio.wait_for(app.get_chat_member(channel_peer, user_id), timeout=8.0)
            status_name = getattr(getattr(member, "status", None), "name", None)
            upper_status = status_name.upper() if isinstance(status_name, str) else ""
            if upper_status not in ("OWNER", "CREATOR", "ADMINISTRATOR", "MEMBER", "RESTRICTED"):
                raise UserNotParticipant
            if upper_status == "RESTRICTED" and not bool(getattr(member, "is_member", False)):
                raise UserNotParticipant
            _mark_join_cached(channel_key, user_id, now_mono)
        except UserNotParticipant:
            _mark_negative_join_cached(channel_key, user_id, now_mono)
            link = await _resolve_channel_link(app, channel_peer, now_mono)

            if link and link.startswith(("https://", "http://", "tg://")):
                notice_caption = (
                    f"**👋 ʜᴇʟʟᴏ {msg.from_user.mention},**\n\n"
                    f"**ʏᴏᴜ ɴᴇᴇᴅ ᴛᴏ ᴊᴏɪɴ ᴛʜᴇ [ᴄʜᴀɴɴᴇʟ]({link}) ᴛᴏ sᴇɴᴅ ᴍᴇssᴀɢᴇs ɪɴ ᴛʜɪs ʙᴏᴛ.** 🌸"
                )
                _me_obj = getattr(app, "me", None)
                _is_ub_app = bool(_me_obj is not None and getattr(_me_obj, "is_bot", True) is False)
                join_btn = (
                    None
                    if _is_ub_app
                    else InlineKeyboardMarkup(
                        [[InlineKeyboardButton("๏ ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ ๏", url=link)]]
                    )
                )
            else:
                notice_caption = (
                    f"**👋 ʜᴇʟʟᴏ {msg.from_user.mention},**\n\n"
                    f"**ʏᴏᴜ ɴᴇᴇᴅ ᴛᴏ ᴊᴏɪɴ ᴏᴜʀ ᴜᴘᴅᴀᴛᴇs ᴄʜᴀɴɴᴇʟ ᴛᴏ sᴇɴᴅ ᴍᴇssᴀɢᴇs ɪɴ ᴛʜɪs ʙᴏᴛ.** 🌸"
                )
                join_btn = None

            try:
                prompt_key = (channel_key, user_id)
                last_prompt = _prompt_cooldown_cache.get(prompt_key, 0.0)
                if (now_mono - last_prompt) >= PROMPT_COOLDOWN_TTL_S:
                    _sent_ok = False
                    try:
                        _res_p = await asyncio.wait_for(
                            msg.reply_photo(
                                photo=LIVE_DEFAULT_IMAGE,
                                caption=notice_caption,
                                reply_markup=join_btn,
                            ),
                            timeout=8.0,
                        )
                        _sent_ok = _res_p is not None
                    except _NO_FALLBACK_ERRORS as _fw_or_to:
                        # S1-12: Do NOT fallback-send text on TimeoutError/FloodWait (avoids double-sends/flooding).
                        logger.debug("Must-join photo timeout/floodwait for %s: %s", user_id, _fw_or_to)
                        _prompt_cooldown_cache[prompt_key] = time.monotonic()
                        _sent_ok = False
                    except Exception:
                        _res_t = await safe_reply_text(
                            msg,
                            notice_caption,
                            reply_markup=join_btn,
                            disable_web_page_preview=True,
                            silent_errors=True,
                        )
                        _sent_ok = _res_t is not None
                    if _sent_ok:
                        _prompt_cooldown_cache[prompt_key] = time.monotonic()
            except ChatWriteForbidden:
                pass
            except Exception as ex:
                logger.debug(f"Must-join reply notice: {ex}")
            finally:
                try:
                    res = msg.stop_propagation()
                    if asyncio.iscoroutine(res):
                        await res
                except StopPropagation:
                    raise
                except Exception:
                    pass
    except StopPropagation:
        raise
    except ChatAdminRequired:
        now = time.time()
        if now - _last_admin_warning > 1800:
            _last_admin_warning = now
            handle_disp = clean_handle(MUST_JOIN, str(MUST_JOIN))
            logger.warning(f"Bot needs to be promoted as Admin in channel @{handle_disp} for Force Subscribe to verify members.")
            try:
                if int(OWNER_ID) > 0:
                    bot_uname = app.me.username if app.me else (getattr(app, "username", None) or "the bot")
                    await asyncio.wait_for(
                        app.send_message(
                            int(OWNER_ID),
                            f"⚠️ **[MUST JOIN NOTICE]**\n\n"
                            f"Please promote @{bot_uname} as an **Admin** in your Updates Channel (`{handle_disp}`) "
                            f"so the bot can check if users have joined before chatting! ✨"
                        ),
                        timeout=10.0,
                    )
            except Exception:
                pass
    except Exception as e:
        logger.warning("Must-join check failed (fail-closed) for user=%s: %s", getattr(getattr(msg, "from_user", None), "id", None), e)
        # N2-14: Never suppress crisis messages during API errors; fail-closed for ordinary messages
        try:
            from nexichat.ai.safety_guards import detect_self_harm_crisis
            _txt = getattr(msg, "text", None) or getattr(msg, "caption", None) or ""
            if _txt and detect_self_harm_crisis(_txt):
                return
        except Exception:
            pass
        try:
            res = msg.stop_propagation()
            if asyncio.iscoroutine(res):
                await res
        except StopPropagation:
            raise
        except Exception:
            pass

import asyncio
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
  Ye file Group & Private AFK (Away From Keyboard) System manage karti hai.
  
Features:
  1. /afk <reason> se user apna AFK status set kar sakta hai.
  2. Jab bhi koi doosra user AFK person ko tag ya reply karta hai, toh bot
     Anshika sweet tone me unko bata deti hai ki wo AFK hain.
  3. Jab AFK user wapas aakar koi bhi message bhejta hai, toh bot automatically
     unka AFK remove karti hai aur sweet welcome back karti hai!
================================================================================
"""

import time
from pyrogram import Client, filters
from pyrogram.enums import ChatAction, MessageEntityType
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from nexichat import nexichat
from nexichat.utils.tg_compat import (
    get_msg_text,
    is_bot_or_automated_sender,
    is_bot_user_obj,
    safe_get_user_cached,
    safe_answer_callback,
    safe_reply_text,
)
from nexichat.ai.chat_flow import (
    build_natural_afk_notice_text,
    build_natural_afk_return_text,
    build_natural_afk_set_text,
    save_afk_reason_to_memory,
)
from nexichat.database.chatbot import is_chatbot_enabled, set_user_afk, get_user_afk, remove_user_afk

# Throttle per (chat_id, target_user_id) so we don't cross-mute AFK alerts across groups
from nexichat.utils.cache_utils import BoundedDict as _BoundedDict
from nexichat.healing.watchdog import register_bounded_cache as _reg_cache
_afk_notified = _reg_cache(_BoundedDict(max_size=1000))


def format_duration(seconds: float) -> str:
    """Format seconds into readable time string."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} seconds"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} minutes"
    hours = minutes // 60
    rem_min = minutes % 60
    if hours < 24:
        return f"{hours}h {rem_min}m"
    days = hours // 24
    rem_hours = hours % 24
    return f"{days}d {rem_hours}h"


def _is_afk_command_text(raw_text: str, bot_username: str = "") -> bool:
    """Unified AFK command recognizer shared by handler and listener (T1-51/V2-3)."""
    txt = (raw_text or "").lstrip()
    if not txt:
        return False
    head = txt.split(None, 1)[0].lower()
    if head in ("/afk", "!afk", ".afk"):
        return True
    own_uname = (bot_username or "").strip().lstrip("@").lower()
    for pref in ("/afk@", "!afk@", ".afk@"):
        if head.startswith(pref) and len(head) > len(pref):
            mentioned = head[len(pref):]
            if not own_uname or mentioned != own_uname:
                return False
            return True
    return False


@nexichat.on_message(filters.command(["afk"]))
async def afk_command(client: Client, message: Message):
    """Set AFK status with optional reason."""
    user = message.from_user
    if not user:
        return

    reason = (" ".join(message.command[1:]).strip()[:200] if len(message.command) > 1 else "") or "Busy with life / offline"
    await set_user_afk(user.id, reason)
    await save_afk_reason_to_memory(
        user.id,
        reason,
        user_name=getattr(user, "first_name", None) or "",
        username=getattr(user, "username", None) or "",
    )

    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass

    chatbot_on = True
    try:
        if message.chat and isinstance(message.chat.id, int):
            chatbot_on = await is_chatbot_enabled(message.chat.id)
    except Exception:
        chatbot_on = True

    text = build_natural_afk_set_text(user.mention, reason, chatbot_on=chatbot_on, is_userbot=False)
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🟢 I'm Back (Clear AFK)", callback_data=f"afk_clear_{user.id}"),
                InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE"),
            ]
        ]
    )
    await safe_reply_text(message, text, reply_markup=markup)


@nexichat.on_callback_query(filters.regex(r"^afk_clear_(\d+)$"))
async def afk_clear_callback(client: Client, query: CallbackQuery):
    """Allow the AFK user to clear their AFK status with one tap."""
    user = query.from_user
    if not user:
        return
    try:
        target_uid = int(query.data.split("_")[-1])
    except Exception:
        return await safe_answer_callback(query, "❌ Invalid AFK action.", show_alert=True)
    if user.id != target_uid:
        return await safe_answer_callback(query, "🔒 Only the AFK user can clear their own AFK!", show_alert=True)

    user_afk = await get_user_afk(target_uid)
    if not user_afk:
        await safe_answer_callback(query, "✅ You are already back online!", show_alert=False)
        if query.message:
            try:
                await asyncio.wait_for(query.message.edit_reply_markup(reply_markup=None), timeout=6.0)
            except Exception:
                pass
        return

    await remove_user_afk(target_uid)
    elapsed = time.time() - user_afk.get("time", time.time())
    duration_str = format_duration(elapsed)
    chatbot_on = True
    try:
        if query.message and query.message.chat and isinstance(query.message.chat.id, int):
            chatbot_on = await is_chatbot_enabled(query.message.chat.id)
    except Exception:
        chatbot_on = True
    welcome_text = build_natural_afk_return_text(
        user.mention,
        duration_str,
        prev_reason=str(user_afk.get("reason") or ""),
        chatbot_on=chatbot_on,
        is_userbot=False,
    )
    await safe_answer_callback(query, "🟢 Welcome back! AFK cleared.", show_alert=False)
    if query.message:
        try:
            await query.message.edit_text(welcome_text, reply_markup=None)
        except Exception:
            pass


def _extract_utf16_slice(text: str, offset: int, length: int) -> str:
    """Slice Telegram entity bounds accurately using UTF-16 code units (handles emojis before @mentions)."""
    try:
        raw = text.encode("utf-16-le")
        return raw[offset * 2 : (offset + length) * 2].decode("utf-16-le", errors="ignore")
    except Exception:
        return text[offset : offset + length]


@nexichat.on_message(filters.incoming & (filters.group | filters.private), group=2)
async def afk_listener(client: Client, message: Message):
    """
    1. If an AFK user speaks, remove their AFK and welcome them back.
    2. If anyone mentions or replies to an AFK user, notify them.
    """
    user = message.from_user
    if is_bot_or_automated_sender(message):
        return

    # In-place cleanup preserves _BoundedDict registration with watchdog
    if len(_afk_notified) > 500:
        cutoff = time.time() - 3600
        for _k in [k for k, ts in list(_afk_notified.items()) if ts <= cutoff]:
            _afk_notified.pop(_k, None)

    raw_text = get_msg_text(message)
    _own_u = getattr(getattr(client, "me", None), "username", "") or getattr(nexichat, "username", "") or ""
    is_afk_cmd = _is_afk_command_text(raw_text, bot_username=_own_u)

    # 1. Check if the sender was AFK
    user_afk = await get_user_afk(user.id)
    if user_afk and not is_afk_cmd:
        await remove_user_afk(user.id)
        elapsed = time.time() - user_afk.get("time", time.time())
        duration_str = format_duration(elapsed)

        try:
            await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
        except Exception:
            pass

        chatbot_on = True
        try:
            if message.chat and isinstance(message.chat.id, int):
                chatbot_on = await is_chatbot_enabled(message.chat.id)
        except Exception:
            chatbot_on = True

        text = build_natural_afk_return_text(
            user.mention,
            duration_str,
            prev_reason=str(user_afk.get("reason") or ""),
            chatbot_on=chatbot_on,
            is_userbot=False,
        )
        await safe_reply_text(message, text, silent_errors=True)

    # 2. Check if this message replies to an AFK user
    chat_id = message.chat.id if message.chat else 0
    now = time.time()
    if message.reply_to_message and message.reply_to_message.from_user:
        replied_user = message.reply_to_message.from_user
        if replied_user.id != user.id and not is_bot_user_obj(replied_user):
            replied_afk = await get_user_afk(replied_user.id)
            if replied_afk:
                tkey = (chat_id, replied_user.id)
                last_notice = _afk_notified.get(tkey, 0)
                if now - last_notice > 12:  # Throttle 12s per (chat, user)
                    _afk_notified[tkey] = now
                    elapsed = now - replied_afk.get("time", now)
                    dur_str = format_duration(elapsed)
                    chatbot_on = True
                    try:
                        if isinstance(chat_id, int) and chat_id != 0:
                            chatbot_on = await is_chatbot_enabled(chat_id)
                    except Exception:
                        chatbot_on = True
                    text = build_natural_afk_notice_text(
                        replied_user.mention,
                        str(replied_afk.get("reason", "Busy")),
                        dur_str,
                        chatbot_on=chatbot_on,
                        is_userbot=False,
                    )
                    await safe_reply_text(message, text, silent_errors=True)

    # 3. Check if someone was mentioned via @username or text mention (text OR caption entities)
    entities = (getattr(message, "entities", None) or []) + (getattr(message, "caption_entities", None) or [])
    if entities:
        seen_unames = set()
        mention_checks = 0
        notices_sent = 0
        for ent in entities:
            if mention_checks >= 5 or notices_sent >= 2:
                break
            target_user = None
            if ent.type == MessageEntityType.TEXT_MENTION and getattr(ent, "user", None):
                mention_checks += 1
                target_user = ent.user
            elif ent.type == MessageEntityType.MENTION and raw_text:
                uname = _extract_utf16_slice(raw_text, ent.offset, ent.length).lstrip("@").lower()
                if not uname or uname in seen_unames:
                    continue
                seen_unames.add(uname)
                mention_checks += 1
                target_user = await safe_get_user_cached(client, uname)

            if target_user and target_user.id != user.id and not getattr(target_user, "is_bot", False):
                # T1-22 / R5-Reg9: Only announce AFK for verified group members; fail closed if get_chat_member missing/non-async
                if getattr(message, "chat", None) and not str(getattr(message.chat, "type", "")).lower().endswith("private"):
                    _gcm_fn = getattr(client, "get_chat_member", None)
                    if not callable(_gcm_fn):
                        continue
                    try:
                        _cm_call = _gcm_fn(chat_id, target_user.id)
                        if not (asyncio.iscoroutine(_cm_call) or hasattr(_cm_call, "__await__")):
                            continue
                        _cm = await asyncio.wait_for(_cm_call, timeout=4.0)
                        _cm_st = str(getattr(getattr(_cm, "status", None), "name", getattr(_cm, "status", "")) or "").upper()
                        if _cm is None or _cm_st in ("LEFT", "BANNED", "KICKED"):
                            continue
                    except Exception:
                        # T1-22: Fail closed — never leak AFK status/reason if membership cannot be verified
                        continue
                t_afk = await get_user_afk(target_user.id)
                if t_afk:
                    tkey = (chat_id, target_user.id)
                    last_notice = _afk_notified.get(tkey, 0)
                    if now - last_notice > 12:
                        _afk_notified[tkey] = now
                        elapsed = now - t_afk.get("time", now)
                        dur_str = format_duration(elapsed)
                        chatbot_on = True
                        try:
                            if isinstance(chat_id, int) and chat_id != 0:
                                chatbot_on = await is_chatbot_enabled(chat_id)
                        except Exception:
                            chatbot_on = True
                        text = build_natural_afk_notice_text(
                            target_user.mention,
                            str(t_afk.get("reason", "Busy")),
                            dur_str,
                            chatbot_on=chatbot_on,
                            is_userbot=False,
                        )
                        await safe_reply_text(message, text, silent_errors=True)
                        notices_sent += 1


@nexichat.on_edited_message((filters.group | filters.private) & ~filters.bot, group=2)
async def afk_edited_listener(client: Client, message: Message):
    """Handle edited messages for AFK clear & mention notices (S1-16)."""
    return await afk_listener(client, message)

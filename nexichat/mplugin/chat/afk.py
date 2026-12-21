# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT (Cloned Bot Plugin)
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
  Ye file Cloned Bots ke liye AFK (Away From Keyboard) System provide karti hai.
================================================================================
"""

import time
from pyrogram import Client, filters
from pyrogram.enums import ChatAction, MessageEntityType
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from nexichat.utils.tg_compat import (
    get_msg_arg,
    get_msg_text,
    is_userbot_me,
    safe_get_me,
    safe_get_user_cached,
    safe_answer_callback, safe_reply_text,
)
from nexichat.ai.chat_flow import (
    build_natural_afk_notice_text,
    build_natural_afk_return_text,
    build_natural_afk_set_text,
    save_afk_reason_to_memory,
)
from nexichat.database.chatbot import is_chatbot_enabled, set_user_afk, get_user_afk, remove_user_afk
from nexichat.mplugin.helpers import is_owner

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


@Client.on_message(filters.command(["afk"]))
async def afk_command(client: Client, message: Message):
    """Set AFK status with optional reason."""
    user = message.from_user
    if not user:
        return

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)
    is_ub = is_userbot_me(bot_me)
    if is_ub and not await is_owner(bot_id, user.id):
        return await safe_reply_text(message, "❌ **Only the account owner can set AFK on this userbot.**")

    reason = (get_msg_arg(message).strip()[:200]) or "Busy with life / offline"
    await set_user_afk(user.id, reason, bot_id=bot_id)
    await save_afk_reason_to_memory(
        user.id,
        reason,
        user_name=getattr(user, "first_name", None) or "",
        username=getattr(user, "username", None) or "",
        bot_id=bot_id,
    )

    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass

    chatbot_on = True
    try:
        if message.chat and isinstance(message.chat.id, int):
            chatbot_on = await is_chatbot_enabled(message.chat.id, bot_id=bot_id)
    except Exception:
        chatbot_on = True

    text = build_natural_afk_set_text(user.mention, reason, chatbot_on=chatbot_on, is_userbot=is_ub)
    markup = (
        None
        if is_ub
        else InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🟢 I'm Back (Clear AFK)", callback_data=f"afk_clear_{user.id}"),
                    InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE"),
                ]
            ]
        )
    )
    await safe_reply_text(message, text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^afk_clear_(\d+)$"))
async def afk_clear_callback(client: Client, query: CallbackQuery):
    """Allow the AFK user on cloned bots to clear their AFK status with one tap."""
    user = query.from_user
    if not user:
        return
    try:
        target_uid = int(query.data.split("_")[-1])
    except Exception:
        return await safe_answer_callback(query, "❌ Invalid AFK action.", show_alert=True)
    if user.id != target_uid:
        return await safe_answer_callback(query, "🔒 Only the AFK user can clear their own AFK!", show_alert=True)

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)
    is_ub = bool(bot_me and is_userbot_me(bot_me))

    user_afk = await get_user_afk(target_uid, bot_id=bot_id)
    if not user_afk:
        await safe_answer_callback(query, "✅ You are already back online!", show_alert=False)
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    await remove_user_afk(target_uid, bot_id=bot_id)
    elapsed = time.time() - user_afk.get("time", time.time())
    duration_str = format_duration(elapsed)
    chatbot_on = True
    try:
        if query.message and query.message.chat and isinstance(query.message.chat.id, int):
            chatbot_on = await is_chatbot_enabled(query.message.chat.id, bot_id=bot_id)
    except Exception:
        chatbot_on = True
    welcome_text = build_natural_afk_return_text(
        user.mention,
        duration_str,
        prev_reason=str(user_afk.get("reason") or ""),
        chatbot_on=chatbot_on,
        is_userbot=is_ub,
    )
    await safe_answer_callback(query, "🟢 Welcome back! AFK cleared.", show_alert=False)
    try:
        await query.message.edit_text(welcome_text, reply_markup=None)
    except Exception:
        pass


def _extract_utf16_slice(text: str, offset: int, length: int) -> str:
    """Slice Telegram entity bounds accurately using UTF-16 code units."""
    try:
        raw = text.encode("utf-16-le")
        return raw[offset * 2 : (offset + length) * 2].decode("utf-16-le", errors="ignore")
    except Exception:
        return text[offset : offset + length]


@Client.on_message(filters.incoming & (filters.group | filters.private), group=2)
async def afk_listener(client: Client, message: Message):
    """
    1. If an AFK user speaks, remove their AFK and welcome them back.
    2. If anyone mentions or replies to an AFK user, notify them.
    """
    user = message.from_user
    if not user or getattr(user, "is_bot", False) or getattr(message, "via_bot", None):
        return

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", 0)
    db_bot_id = getattr(bot_me, "id", None)
    if bot_me and user.id == bot_me.id:
        return

    chat_id = message.chat.id
    raw_text = get_msg_text(message)
    is_ub = bool(bot_me and is_userbot_me(bot_me))

    # In-place cleanup preserves _BoundedDict registration with watchdog
    if len(_afk_notified) > 500:
        cutoff = time.time() - 3600
        for _k in [k for k, ts in list(_afk_notified.items()) if ts <= cutoff]:
            _afk_notified.pop(_k, None)

    # 1. Check if the sender was AFK
    user_afk = await get_user_afk(user.id, bot_id=db_bot_id)
    if user_afk and not raw_text.lower().startswith(("/afk", "!afk")):
        await remove_user_afk(user.id, bot_id=db_bot_id)
        elapsed = time.time() - user_afk.get("time", time.time())
        duration_str = format_duration(elapsed)

        try:
            await client.send_chat_action(chat_id, ChatAction.TYPING)
        except Exception:
            pass

        chatbot_on = True
        try:
            if isinstance(chat_id, int):
                chatbot_on = await is_chatbot_enabled(chat_id, bot_id=db_bot_id)
        except Exception:
            chatbot_on = True

        text = build_natural_afk_return_text(
            user.mention,
            duration_str,
            prev_reason=str(user_afk.get("reason") or ""),
            chatbot_on=chatbot_on,
            is_userbot=is_ub,
        )
        await safe_reply_text(message, text, silent_errors=True)

    # 2. Check if this message replies to an AFK user
    now = time.time()
    if message.reply_to_message and message.reply_to_message.from_user:
        replied_user = message.reply_to_message.from_user
        if replied_user.id != user.id and not getattr(replied_user, "is_bot", False):
            replied_afk = await get_user_afk(replied_user.id, bot_id=db_bot_id)
            if replied_afk:
                notice_key = (bot_id, chat_id, replied_user.id)
                last_notice = _afk_notified.get(notice_key, 0)
                if now - last_notice > 12:
                    _afk_notified[notice_key] = now
                    elapsed = now - replied_afk.get("time", now)
                    dur_str = format_duration(elapsed)
                    chatbot_on = True
                    try:
                        if isinstance(chat_id, int):
                            chatbot_on = await is_chatbot_enabled(chat_id, bot_id=db_bot_id)
                    except Exception:
                        chatbot_on = True
                    text = build_natural_afk_notice_text(
                        replied_user.mention,
                        str(replied_afk.get("reason", "Busy")),
                        dur_str,
                        chatbot_on=chatbot_on,
                        is_userbot=is_ub,
                    )
                    await safe_reply_text(message, text, silent_errors=True)

    # 3. Check if someone was mentioned via @username or text mention (in text or captions)
    entities = (getattr(message, "entities", None) or []) + (getattr(message, "caption_entities", None) or [])
    if entities:
        seen_unames = set()
        for ent in entities:
            target_user = None
            if ent.type == MessageEntityType.TEXT_MENTION and getattr(ent, "user", None):
                target_user = ent.user
            elif ent.type == MessageEntityType.MENTION and raw_text:
                uname = _extract_utf16_slice(raw_text, ent.offset, ent.length).lstrip("@").lower()
                if not uname or uname in seen_unames:
                    continue
                seen_unames.add(uname)
                target_user = await safe_get_user_cached(client, uname)

            if target_user and target_user.id != user.id and not getattr(target_user, "is_bot", False):
                t_afk = await get_user_afk(target_user.id, bot_id=db_bot_id)
                if t_afk:
                    notice_key = (bot_id, chat_id, target_user.id)
                    last_notice = _afk_notified.get(notice_key, 0)
                    if now - last_notice > 12:
                        _afk_notified[notice_key] = now
                        elapsed = now - t_afk.get("time", now)
                        dur_str = format_duration(elapsed)
                        chatbot_on = True
                        try:
                            if isinstance(chat_id, int):
                                chatbot_on = await is_chatbot_enabled(chat_id, bot_id=db_bot_id)
                        except Exception:
                            chatbot_on = True
                        text = build_natural_afk_notice_text(
                            target_user.mention,
                            str(t_afk.get("reason", "Busy")),
                            dur_str,
                            chatbot_on=chatbot_on,
                            is_userbot=is_ub,
                        )
                        await safe_reply_text(message, text, silent_errors=True)

import asyncio
# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT (Cloned Bot Plugin)
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Cloned Plugin Welcome)
================================================================================
Is file ka kya kaam hai?
  Ye file Cloned Bots ke liye Group Welcome & Goodbye Cards handle karti hai.
================================================================================
"""

import logging
from pyrogram import Client, filters
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message
)
import config
from nexichat.utils.tg_compat import (
    clean_handle,
    escape_md,
    is_chat_admin_cached,
    is_group_chat,
    is_userbot_me,
    safe_answer_callback,
    safe_edit_text,
    safe_get_me,
    safe_reply_text,
)
from nexichat.ai.chat_flow import build_natural_group_welcome, build_smart_member_welcome
from nexichat.mplugin.helpers import is_owner
from nexichat.database.chatbot import is_chatbot_enabled
from nexichat.database.reactions import get_welcome_mode, is_welcome_enabled, set_welcome_enabled, set_welcome_mode
from nexichat.database.clonestats import add_served_cuser, add_served_cchat

logger = logging.getLogger(__name__)


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if sender is admin, clone owner, or global sudo (cached)."""
    return await is_chat_admin_cached(client, message, owner_check=is_owner)


def _format_welcome_panel(chat_title: str, mode: str) -> str:
    if mode == "auto":
        status_icon = "⚡ AUTO (Smart Anti-Raid)"
    elif mode == "on":
        status_icon = "🟢 ENABLED"
    else:
        status_icon = "🔴 DISABLED"
    return (
        f"🌸 **ᴡᴇʟᴄᴏᴍᴇ sᴇᴛᴛɪɴɢs**\n\n"
        f"• **ɢʀᴏᴜᴘ:** {chat_title}\n"
        f"• **ᴍᴏᴅᴇ:** `{status_icon}`\n\n"
        f"⚙️ **ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/welcome auto` - Smart Auto Welcome (Recommended)\n"
        f"• `/welcome on` - Turn Welcome ON\n"
        f"• `/welcome off` - Turn Welcome OFF"
    )


def _welcome_panel_markup(mode: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⚡ Auto ✓" if mode == "auto" else "⚡ Auto", callback_data="wlc_auto"),
            InlineKeyboardButton("🟢 ON ✓" if mode == "on" else "🟢 ON", callback_data="wlc_on"),
            InlineKeyboardButton("🔴 OFF ✓" if mode == "off" else "🔴 OFF", callback_data="wlc_off"),
        ],
        [
            InlineKeyboardButton("✖️ Close", callback_data="CLOSE"),
        ],
    ])


from nexichat.healing.watchdog import register_bounded_cache
from nexichat.utils.cache_utils import BoundedDict

_WELCOME_CMD_RATE_BUCKETS: BoundedDict = register_bounded_cache(BoundedDict(max_size=1024), "mplugin_welcome_cmd_rate_buckets")


def _allow_welcome_cmd(chat_id: int, user_id: int, now: float | None = None) -> bool:
    """Per-(chat, user) sliding-window rate limit for /welcome command (T1-19)."""
    import time as _t
    t = _t.monotonic() if now is None else float(now)
    key = (int(chat_id), int(user_id))
    if len(_WELCOME_CMD_RATE_BUCKETS) > 1000 and key not in _WELCOME_CMD_RATE_BUCKETS:
        _WELCOME_CMD_RATE_BUCKETS.pop(next(iter(_WELCOME_CMD_RATE_BUCKETS)), None)
    hist = [ts for ts in _WELCOME_CMD_RATE_BUCKETS.get(key, ()) if (t - ts) < 30.0]
    if len(hist) >= 5:
        _WELCOME_CMD_RATE_BUCKETS[key] = hist
        return False
    hist.append(t)
    _WELCOME_CMD_RATE_BUCKETS[key] = hist
    return True


@Client.on_message(filters.command(["welcome"]))
async def welcome_toggle_cmd(client: Client, message: Message):
    """Toggle welcome messages: /welcome auto | /welcome on | /welcome off"""
    chat_id = message.chat.id
    _cmd_uid = getattr(getattr(message, 'from_user', None), 'id', 0) or 0
    if not _allow_welcome_cmd(chat_id, _cmd_uid):
        return
    bot_info = await safe_get_me(client)
    bot_id = getattr(bot_info, "id", None)
    is_ub = is_userbot_me(bot_info)
    if not is_group_chat(message.chat):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ Ye command sirf groups me use ki ja sakti hai ji!")

    if not await is_admin_or_sudo(client, message):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ Only administrators can change welcome settings.")
    chat_title = escape_md(message.chat.title or "This Group")

    if len(message.command) > 1:
        action = message.command[1].lower()
        if action in ["auto", "smart", "default"]:
            await set_welcome_mode(chat_id, "auto", bot_id=bot_id)
            return await safe_reply_text(message, "⚡ **Welcome Mode: AUTO (Recommended)**\nSmart natural greets ON rahengi aur bulk/raid joins par spam automatically avoid hoga! 🌸")
        elif action in ["on", "enable", "yes"]:
            await set_welcome_enabled(chat_id, True, bot_id=bot_id)
            return await safe_reply_text(message, "🌸 **Welcome messages are now ENABLED for this group!** 🥰")
        elif action in ["off", "disable", "no"]:
            await set_welcome_enabled(chat_id, False, bot_id=bot_id)
            return await safe_reply_text(message, "🛑 **Welcome messages are now DISABLED for this group.** 😴")

    mode = await get_welcome_mode(chat_id, bot_id=bot_id)
    markup = None if is_ub else _welcome_panel_markup(mode)
    await safe_reply_text(message, _format_welcome_panel(chat_title, mode), reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^wlc_(auto|on|off)$"))
async def welcome_panel_callback(client: Client, query: CallbackQuery):
    msg = query.message
    if not msg or not msg.chat:
        return await safe_answer_callback(query, "Chat unavailable.", show_alert=True)
    chat_id = msg.chat.id
    bot_info = await safe_get_me(client)
    bot_id = getattr(bot_info, "id", None)
    uid = getattr(query.from_user, "id", 0)
    from nexichat import SUDOERS
    from nexichat.utils.tg_compat import is_callback_admin_cached
    is_priv = bool(uid and ((int(config.OWNER_ID or 0) > 0 and uid == int(config.OWNER_ID)) or uid in SUDOERS or (bot_id is not None and await is_owner(bot_id, uid, kind="id" if is_userbot_me(bot_info) else "bot"))))
    if not is_priv:
        is_priv = await is_callback_admin_cached(
            client, query, owner_id=int(config.OWNER_ID), sudoers=SUDOERS, owner_check=is_owner, ttl_s=120.0
        )
    if not is_priv:
        return await safe_answer_callback(query, "❌ Only chat admins can change welcome settings!", show_alert=True)

    _wlc_parts = (query.data or "").split("_", 1)
    if len(_wlc_parts) < 2:
        return await safe_answer_callback(query, "Invalid welcome mode.", show_alert=True)
    mode = _wlc_parts[1]
    await set_welcome_mode(chat_id, mode, bot_id=bot_id)
    chat_title = escape_md(msg.chat.title or "This Group")
    await safe_edit_text(msg, _format_welcome_panel(chat_title, mode), reply_markup=_welcome_panel_markup(mode))
    toast = {"auto": "⚡ Welcome set to AUTO!", "on": "🟢 Welcome ENABLED!", "off": "🔴 Welcome DISABLED!"}.get(mode, "Updated!")
    await safe_answer_callback(query, toast)


_WELCOME_RATE_BUCKETS: BoundedDict = register_bounded_cache(BoundedDict(max_size=1024), "mplugin_welcome_rate_buckets")
_WELCOME_RATE_MAX_PER_WINDOW = 5
_WELCOME_RATE_WINDOW_S = 30.0


def _allow_welcome_send(chat_id: int, now: float | None = None) -> bool:
    """Per-chat sliding-window rate limit against join-raid FloodWait storms (N2-32 / T1-19 / T2-11)."""
    import time as _t
    t = _t.monotonic() if now is None else float(now)
    cid = int(chat_id)
    if len(_WELCOME_RATE_BUCKETS) > 1000 and cid not in _WELCOME_RATE_BUCKETS:
        # Evict oldest 10% of buckets instead of clearing all active chats
        _by_age = sorted(
            _WELCOME_RATE_BUCKETS.items(),
            key=lambda kv: kv[1][-1] if kv[1] else 0.0,
        )
        for _old_cid, _ in _by_age[:max(1, len(_by_age) // 10)]:
            _WELCOME_RATE_BUCKETS.pop(_old_cid, None)
    hist = [ts for ts in _WELCOME_RATE_BUCKETS.get(cid, ()) if (t - ts) < _WELCOME_RATE_WINDOW_S]
    if len(hist) >= _WELCOME_RATE_MAX_PER_WINDOW:
        _WELCOME_RATE_BUCKETS[cid] = hist
        return False
    hist.append(t)
    _WELCOME_RATE_BUCKETS[cid] = hist
    return True


@Client.on_message(filters.new_chat_members)
async def new_member_welcome(client: Client, message: Message):
    """Sweet girl welcome card for cloned bots."""
    chat_id = message.chat.id
    bot_info = await safe_get_me(client)
    if not bot_info:
        return
    bot_id = bot_info.id
    is_ub = is_userbot_me(bot_info)
    log_client = None if is_ub else client
    bot_name = escape_md(getattr(bot_info, "first_name", None) or "VIP AI")

    members = message.new_chat_members or []
    bot_added = any(m.id == bot_id for m in members)
    if bot_added:
        await add_served_cchat(bot_id, chat_id, client=log_client, chat=message.chat)

    welcome_mode = await get_welcome_mode(chat_id, bot_id=bot_id)
    if is_ub or welcome_mode == "off" or not await is_welcome_enabled(chat_id, bot_id=bot_id):
        return
    if welcome_mode == "auto" and len(members) > 3:
        # Auto anti-raid mode: skip welcome flood when >3 users join at once
        return
    # Charge per message sent inside loop (T1-19)

    chatbot_on = await is_chatbot_enabled(chat_id, bot_id=bot_id)

    support_grp = clean_handle(config.SUPPORT_GRP, "amrit_feel")
    update_chnl = clean_handle(config.UPDATE_CHNL, "privatethink")
    owner_uname = clean_handle(config.OWNER_USERNAME, "Villanns")
    ig_handle = clean_handle(config.INSTAGRAM, "ex_amrit")
    snap_handle = clean_handle(config.SNAPCHAT, "ex_amrit")
    chat_title = escape_md(message.chat.title or "this group")
    bulk_join = len(members) > 3
    welcomed_humans = 0
    max_welcomes = 5

    for member in members:
        if member.id == bot_id:
            btn = None if is_ub else InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🌸 Support Group 🌸", url=f"https://t.me/{support_grp}"),
                    InlineKeyboardButton("✨ Updates ✨", url=f"https://t.me/{update_chnl}"),
                ],
                [
                    InlineKeyboardButton("👑 Creator 👑", url=f"https://t.me/{owner_uname}"),
                ]
            ])
            text = (
                f"hii {chat_title} 🌸 `/chatbot` aur `/reactions` commands on hain ✨"
                if chatbot_on
                else (
                    f"🌸 **ʜᴇʟʟᴏ {chat_title}!** 💖\n\n"
                    f"ɪ ᴀᴍ **{bot_name}**, ʏᴏᴜʀ sᴍᴀʀᴛ **ᴄʟᴏɴᴇᴅ ᴀɪ ɢɪʀʟғʀɪᴇɴᴅ & ᴀᴜᴛᴏ-ʀᴇᴀᴄᴛɪᴏɴ ʙᴏᴛ**! ✨\n\n"
                    f"• **ᴄᴏᴍᴍᴀɴᴅs:** `/help`, `/chatbot on`, `/reactions on`"
                )
            )
            await safe_reply_text(
                message,
                text,
                reply_markup=None if chatbot_on else btn,
                disable_web_page_preview=True,
                silent_errors=True,
            )
            continue

        if getattr(member, "is_bot", False):
            continue
        if welcomed_humans >= max_welcomes or not _allow_welcome_send(chat_id):
            continue
        welcomed_humans += 1

        try:
            await asyncio.wait_for(
                add_served_cuser(bot_id, member.id, client=log_client, user=member, is_dm=False),
                timeout=4.0,
            )
        except Exception:
            pass
        text, btn = await build_smart_member_welcome(
            member.id,
            member.mention,
            chat_title,
            chatbot_on=chatbot_on,
            bot_name=bot_name,
            support_h=support_grp,
            update_h=update_chnl,
            owner_h=owner_uname,
            ig_h=ig_handle,
            snap_h=snap_handle,
            bot_id=bot_id,
            client=log_client,
            button_cls=InlineKeyboardButton,
            markup_cls=InlineKeyboardMarkup,
        )
        if chatbot_on or is_ub:
            await safe_reply_text(message, text, silent_errors=True)
            continue
        user_photo = None
        if not bulk_join:
            async def _fetch_pfp(uid):
                async for p in client.get_chat_photos(uid, limit=1):
                    return p.file_id
                return None

            try:
                user_photo = await asyncio.wait_for(_fetch_pfp(member.id), timeout=6.0)
            except Exception:
                user_photo = None

        if user_photo:
            try:
                await asyncio.wait_for(
                    message.reply_photo(photo=user_photo, caption=text, reply_markup=btn),
                    timeout=8.0,
                )
                continue
            except Exception:
                pass

        await safe_reply_text(message, text, reply_markup=btn, disable_web_page_preview=True, silent_errors=True)


@Client.on_message(filters.left_chat_member)
async def member_left_goodbye(client: Client, message: Message):
    """Sweet goodbye note."""
    if not getattr(message, "chat", None):
        return
    chat_id = message.chat.id
    bot_info = await safe_get_me(client)
    bot_id = getattr(bot_info, "id", None)
    if (bot_info and is_userbot_me(bot_info)) or not await is_welcome_enabled(chat_id, bot_id=bot_id):
        return

    left_user = message.left_chat_member
    if left_user and not getattr(left_user, "is_bot", False) and (bot_id is None or left_user.id != bot_id):
        if not _allow_welcome_send(chat_id):
            return
        if await is_chatbot_enabled(chat_id, bot_id=bot_id):
            txt = build_natural_group_welcome(left_user.mention, is_leaving=True)
        else:
            txt = f"🥺 **Alvida {left_user.mention}!** Apna khayal rakhna aur jaldi wapas aana ji! 🌸👋"
        await safe_reply_text(message, txt, silent_errors=True)

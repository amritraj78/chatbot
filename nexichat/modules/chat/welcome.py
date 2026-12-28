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
  Ye file group me Naye Members ke aane par Royal Welcome Card bhejti hai
  aur kisi member ke left hone par Goodbye card bhejti hai.
  
Isme kaun-kaun se commands hain?
  - /welcome - Welcome status check karein.
  - /welcome on - Group me welcome chalu karein.
  - /welcome off - Group me welcome band karein.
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
from config import OWNER_ID
from nexichat import nexichat, SUDOERS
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
from nexichat.database.chatbot import is_chatbot_enabled
from nexichat.database.reactions import get_welcome_mode, is_welcome_enabled, set_welcome_enabled, set_welcome_mode
from nexichat.database.chats import add_served_chat
from nexichat.database.users import add_served_user

logger = logging.getLogger(__name__)


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if the sender is an admin, owner, or sudo (cached per chat/client)."""
    return await is_chat_admin_cached(client, message, sudoers=SUDOERS, owner_id=OWNER_ID)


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

_WELCOME_CMD_RATE_BUCKETS: BoundedDict = register_bounded_cache(BoundedDict(max_size=1024), "welcome_cmd_rate_buckets")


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


@nexichat.on_message(filters.command(["welcome"]))
async def welcome_toggle_cmd(client: Client, message: Message):
    """Toggle welcome messages: /welcome auto | /welcome on | /welcome off"""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ Ye command sirf groups me use ki ja sakti hai ji!")
    chat_id = message.chat.id
    _cmd_uid = getattr(getattr(message, 'from_user', None), 'id', 0) or 0
    if not _allow_welcome_cmd(chat_id, _cmd_uid):
        return

    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ Only administrators can change welcome settings.")

    bot_me = await safe_get_me(client)
    is_ub = is_userbot_me(bot_me)
    chat_title = escape_md(message.chat.title or "Group")

    if len(message.command) > 1:
        action = message.command[1].lower()
        if action in ["auto", "smart", "default"]:
            await set_welcome_mode(chat_id, "auto")
            return await safe_reply_text(message, "⚡ **Welcome Mode: AUTO (Recommended)**\nSmart natural greets ON rahengi aur bulk/raid joins par spam automatically avoid hoga! 🌸")
        elif action in ["on", "enable", "yes"]:
            await set_welcome_enabled(chat_id, True)
            return await safe_reply_text(message, "🌸 **Welcome messages are now ENABLED for this group!** 🥰")
        elif action in ["off", "disable", "no"]:
            await set_welcome_enabled(chat_id, False)
            return await safe_reply_text(message, "🛑 **Welcome messages are now DISABLED for this group.** 😴")

    mode = await get_welcome_mode(chat_id)
    markup = None if is_ub else _welcome_panel_markup(mode)
    await safe_reply_text(message, _format_welcome_panel(chat_title, mode), reply_markup=markup)


@nexichat.on_callback_query(filters.regex(r"^wlc_(auto|on|off)$"))
async def welcome_panel_callback(client: Client, query: CallbackQuery):
    msg = query.message
    if not msg or not msg.chat:
        return await safe_answer_callback(query, "Chat unavailable.", show_alert=True)
    chat_id = msg.chat.id
    uid = getattr(query.from_user, "id", 0)
    from nexichat.utils.tg_compat import is_callback_admin_cached
    is_priv = bool(uid and (uid in SUDOERS or (int(OWNER_ID or 0) > 0 and uid == int(OWNER_ID))))
    if not is_priv:
        is_priv = await is_callback_admin_cached(
            client, query, owner_id=int(OWNER_ID), sudoers=SUDOERS, ttl_s=120.0
        )
    if not is_priv:
        return await safe_answer_callback(query, "❌ Only chat admins can change welcome settings!", show_alert=True)

    _wlc_parts = (query.data or "").split("_", 1)
    if len(_wlc_parts) < 2:
        return await safe_answer_callback(query, "Invalid welcome mode.", show_alert=True)
    mode = _wlc_parts[1]
    await set_welcome_mode(chat_id, mode)
    chat_title = escape_md(msg.chat.title or "Group")
    await safe_edit_text(msg, _format_welcome_panel(chat_title, mode), reply_markup=_welcome_panel_markup(mode))
    toast = {"auto": "⚡ Welcome set to AUTO!", "on": "🟢 Welcome ENABLED!", "off": "🔴 Welcome DISABLED!"}.get(mode, "Updated!")
    await safe_answer_callback(query, toast)


_WELCOME_RATE_BUCKETS: BoundedDict = register_bounded_cache(BoundedDict(max_size=1024), "welcome_rate_buckets")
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


@nexichat.on_message(filters.new_chat_members)
async def new_member_welcome(client: Client, message: Message):
    """Sweet girl welcome card when a new member joins."""
    chat_id = message.chat.id
    bot_info = await safe_get_me(client)
    bot_id = getattr(bot_info, "id", None)
    is_ub = bool(bot_info and is_userbot_me(bot_info))
    bot_name = escape_md(getattr(bot_info, "first_name", None) or "VIP AI")

    # Always register served chat when bot itself is added, even if welcome cards are disabled
    for member in (message.new_chat_members or []):
        if bot_id and member.id == bot_id:
            await add_served_chat(chat_id, client=client, chat=message.chat)

    welcome_mode = await get_welcome_mode(chat_id)
    if is_ub or welcome_mode == "off" or not await is_welcome_enabled(chat_id):
        return
    if welcome_mode == "auto" and len(message.new_chat_members or []) > 3:
        # Auto anti-raid mode: skip welcome flood when >3 users join at once
        return
    # Charge per message sent inside loop (T1-19)

    chatbot_on = await is_chatbot_enabled(chat_id)

    support_h = clean_handle(config.SUPPORT_GRP, "amrit_feel")
    update_h = clean_handle(config.UPDATE_CHNL, "privatethink")
    owner_h = clean_handle(config.OWNER_USERNAME, "Villanns")
    ig_h = clean_handle(config.INSTAGRAM, "ex_amrit")
    snap_h = clean_handle(config.SNAPCHAT, "ex_amrit")
    chat_title = escape_md(message.chat.title or "this group")

    joined = message.new_chat_members or []
    is_bulk_join = len(joined) > 3
    welcomed_humans = 0
    max_welcomes = 5

    for member in joined:
        if bot_id and member.id == bot_id:
            btn = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("🌸 Support Group 🌸", url=f"https://t.me/{support_h}"),
                    InlineKeyboardButton("✨ Updates ✨", url=f"https://t.me/{update_h}"),
                ],
                [
                    InlineKeyboardButton("👑 Creator 👑", url=f"https://t.me/{owner_h}"),
                ]
            ])
            text = (
                f"hii {chat_title} 🌸 `/chatbot` aur `/reactions` commands on hain ✨"
                if chatbot_on
                else (
                    f"🌸 **ʜᴇʟʟᴏ {chat_title}!** 💖\n\n"
                    f"ɪ ᴀᴍ **{bot_name}**, ʏᴏᴜʀ sᴍᴀʀᴛ **ᴀɪ ɢɪʀʟғʀɪᴇɴᴅ & ᴀᴜᴛᴏ-ʀᴇᴀᴄᴛɪᴏɴ ʙᴏᴛ**! ✨\n"
                    f"Main sabhi messages par cute emojis react karungi aur pyari baatein karungi! 🥰\n\n"
                    f"• **ᴄᴏᴍᴍᴀɴᴅs:** `/help`, `/chatbot on`, `/reactions on`"
                )
            )
            await safe_reply_text(message, text, reply_markup=None if chatbot_on else btn, disable_web_page_preview=True, silent_errors=True)
            continue

        if getattr(member, "is_bot", False):
            continue
        if welcomed_humans >= max_welcomes or not _allow_welcome_send(chat_id):
            continue
        welcomed_humans += 1

        # Normal user joined (passive group sight — do not mark dm_started=True)
        try:
            await asyncio.wait_for(
                add_served_user(member.id, client=client, user=member, is_dm=False),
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
            support_h=support_h,
            update_h=update_h,
            owner_h=owner_h,
            ig_h=ig_h,
            snap_h=snap_h,
            client=client,
            button_cls=InlineKeyboardButton,
            markup_cls=InlineKeyboardMarkup,
        )
        if chatbot_on:
            await safe_reply_text(message, text, silent_errors=True)
            continue
        user_photo = None
        if not is_bulk_join:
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


@nexichat.on_message(filters.left_chat_member)
async def member_left_goodbye(client: Client, message: Message):
    """Sweet goodbye note when someone leaves."""
    if not getattr(message, "chat", None):
        return
    chat_id = message.chat.id
    bot_info = await safe_get_me(client)
    if (bot_info and is_userbot_me(bot_info)) or not await is_welcome_enabled(chat_id):
        return

    left_user = message.left_chat_member
    if left_user and not getattr(left_user, "is_bot", False):
        if not _allow_welcome_send(chat_id):
            return
        if await is_chatbot_enabled(chat_id):
            txt = build_natural_group_welcome(left_user.mention, is_leaving=True)
        else:
            txt = f"🥺 **Alvida {left_user.mention}!** Apna khayal rakhna aur jaldi wapas aana ji! 🌸👋"
        await safe_reply_text(message, txt, silent_errors=True)

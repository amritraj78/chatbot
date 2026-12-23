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
  Ye file Cloned Bots ke liye invite links aur group info export feature provide karti hai.

Kaise kaam karta hai?
  1. Clone bot owner ko permissions verify karne ke baad group invite link aur details deta hai.
================================================================================
"""

import asyncio
import re
import uuid

from pyrogram import Client, filters
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from nexichat.utils.tg_compat import (
    clean_handle,
    escape_code, redact_secrets,
    escape_md,
    is_userbot_me,
    normalize_peer,
    safe_get_me,
    safe_reply_text,
)
from nexichat.mplugin.helpers import is_owner


def _record_ub_floodwait(bot_me, exc) -> None:
    if not is_userbot_me(bot_me):
        return
    try:
        from nexichat.healing.userbot_shield import userbot_shield
        userbot_shield.record_flood_wait(bot_me.id, int(getattr(exc, "value", 0) or 60))
    except Exception:
        pass


@Client.on_message(filters.command("givelink"))
async def give_link_command(client, message):
    if not message.from_user or not getattr(message, "chat", None):
        return
    bot_me = await safe_get_me(client)
    if not bot_me:
        return
    if not await is_owner(bot_me.id, message.from_user.id):
        if is_userbot_me(bot_me):
            return
        await safe_reply_text(message, "You don't have permission to use this command on this bot.")
        return
    try:
        link = await asyncio.wait_for(client.export_chat_invite_link(message.chat.id), timeout=10.0)
        is_ub = bool(is_userbot_me(bot_me))
        markup = (
            InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔗 Join Group", url=link), InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE")]]
            )
            if (not is_ub and isinstance(link, str) and link.startswith("http"))
            else None
        )
        await safe_reply_text(message, f"**Here's the invite link for this chat:**\n\n{link}", reply_markup=markup)
    except FloodWait as e:
        _record_ub_floodwait(bot_me, e)
        await safe_reply_text(message, f"**FloodWait: {getattr(e, 'value', 0)} seconds.**")
    except Exception as e:
        await safe_reply_text(message, f"❌ **Unable to generate invite link:** `{escape_code(redact_secrets(str(e)))}`")


@Client.on_message(filters.command(["link", "invitelink"], prefixes=["/", "!", "%", ",", ".", "@", "#"]))
async def link_command_handler(client: Client, message: Message):
    if not message.from_user or not getattr(message, "chat", None):
        return
    bot_me = await safe_get_me(client)
    if not bot_me:
        return
    if not await is_owner(bot_me.id, message.from_user.id):
        if is_userbot_me(bot_me):
            return
        await safe_reply_text(message, "You don't have permission to use this command on this bot.")
        return
    if len(message.command) != 2:
        await safe_reply_text(message, "**Invalid usage. Correct format: `/link <group_id>`**")
        return

    group_id = message.command[1].strip()
    safe_group_slug = re.sub(r"[^A-Za-z0-9_-]", "", group_id.replace("@", "")) or "chat"
    file_name = f"group_info_{safe_group_slug}_{uuid.uuid4().hex[:8]}.txt"

    try:
        chat_target = normalize_peer(group_id)
        chat = await asyncio.wait_for(client.get_chat(chat_target), timeout=10.0)

        if chat is None:
            await safe_reply_text(message, "**Unable to get information for the specified group ID.**")
            return

        try:
            invite_link = await asyncio.wait_for(client.export_chat_invite_link(chat.id), timeout=10.0)
        except FloodWait as e:
            _record_ub_floodwait(bot_me, e)
            await safe_reply_text(message, f"**FloodWait: {getattr(e, 'value', 0)} seconds.**")
            return

        group_data = {
            "id": chat.id,
            "type": str(chat.type),
            "title": chat.title,
            "members_count": getattr(chat, "members_count", None),
            "description": getattr(chat, "description", None),
            "invite_link": invite_link,
            "is_verified": getattr(chat, "is_verified", False),
            "is_restricted": getattr(chat, "is_restricted", False),
            "is_creator": getattr(chat, "is_creator", False),
            "is_scam": getattr(chat, "is_scam", False),
            "is_fake": getattr(chat, "is_fake", False),
            "dc_id": getattr(chat, "dc_id", None),
            "has_protected_content": getattr(chat, "has_protected_content", False),
        }

        import io
        report_text = "\n".join(f"{key}: {value}" for key, value in group_data.items()) + "\n"
        doc_buf = io.BytesIO(report_text.encode("utf-8"))
        doc_buf.name = file_name

        bot_uname = clean_handle(getattr(bot_me, "username", None) or getattr(client, "username", None), "chatbot")
        is_ub = bool(is_userbot_me(bot_me))
        doc_markup = (
            InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔗 Join Group", url=invite_link), InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE")]]
            )
            if (not is_ub and isinstance(invite_link, str) and invite_link.startswith("http"))
            else None
        )
        await asyncio.wait_for(
            client.send_document(
                chat_id=message.chat.id,
                document=doc_buf,
                caption=f"📋 **ɢʀᴏᴜᴘ ɪɴғᴏʀᴍᴀᴛɪᴏɴ**\n• **ᴛɪᴛʟᴇ:** {escape_md(chat.title)}\n• **ɪᴅ:** `{chat.id}`\n\n🌸 **sᴄʀᴀᴘᴇᴅ ʙʏ:** @{bot_uname}",
                reply_markup=doc_markup,
            ),
            timeout=15.0,
        )

    except FloodWait as e:
        _record_ub_floodwait(bot_me, e)
        await safe_reply_text(message, f"**FloodWait: {getattr(e, 'value', 0)} seconds.**")
    except Exception as e:
        await safe_reply_text(message, f"**Error:** `{escape_code(redact_secrets(str(e)))}`")

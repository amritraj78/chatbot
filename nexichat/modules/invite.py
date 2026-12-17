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
  Ye file Chat Invite Links export karne aur Group Information (.txt file format me)
  scrape karke owner/sudo users ko provide karne ke liye hai.

Kaise kaam karta hai?
  1. /givelink: Jis chat me command run ki gayi ho, uska invite link export karta hai.
  2. /link <group_id>: Group details (title, members count, description, invite link, etc.)
     ek clean txt report me likhkar Telegram par document format me bhejta hai aur
     temp file ko turant delete kar deta hai (zero disk waste).
================================================================================
"""

import asyncio
import os
import re
import uuid

from pyrogram import Client, filters
from pyrogram.errors import FloodWait
from pyrogram.types import Message

from nexichat import nexichat, SUDOERS
from nexichat.core.tg_compat import escape_code, escape_md, normalize_peer, safe_get_me, safe_reply_text


@nexichat.on_message(filters.command("givelink") & SUDOERS)
async def give_link_command(client, message):
    chat = message.chat.id
    try:
        link = await client.export_chat_invite_link(chat)
        await safe_reply_text(message, f"**Here's the invite link for this chat:**\n\n{link}")
    except FloodWait as e:
        await safe_reply_text(message, f"**FloodWait: {e.value} seconds.**")
    except Exception as e:
        await safe_reply_text(message, f"❌ **Unable to generate invite link:** `{escape_code(e)}`")


@nexichat.on_message(filters.command(["link", "invitelink"], prefixes=["/", "!", "%", ",", ".", "@", "#"]) & SUDOERS)
async def link_command_handler(client: Client, message: Message):
    if len(message.command) != 2:
        await safe_reply_text(message, "**Invalid usage. Correct format:** `/link &lt;group_id&gt;`")
        return

    group_id = message.command[1].strip()
    safe_group_slug = re.sub(r"[^A-Za-z0-9_-]", "", group_id.replace("@", "")) or "chat"
    file_name = f"group_info_{safe_group_slug}_{uuid.uuid4().hex[:8]}.txt"

    try:
        chat_target = normalize_peer(group_id)
        chat = await client.get_chat(chat_target)

        if chat is None:
            await safe_reply_text(message, "**Unable to get information for the specified group ID.**")
            return

        try:
            invite_link = await client.export_chat_invite_link(chat.id)
        except FloodWait as e:
            await safe_reply_text(message, f"**FloodWait: {e.value} seconds.**")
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

        def _write_report():
            with open(file_name, "w", encoding="utf-8") as file:
                for key, value in group_data.items():
                    file.write(f"{key}: {value}\n")

        await asyncio.to_thread(_write_report)

        me = await safe_get_me(client)
        bot_username = getattr(nexichat, "username", None) or getattr(me, "username", None) or "bot"
        await client.send_document(
            chat_id=message.chat.id,
            document=file_name,
            caption=f"📋 **ɢʀᴏᴜᴘ ɪɴғᴏʀᴍᴀᴛɪᴏɴ**\n• **ᴛɪᴛʟᴇ:** {escape_md(chat.title or 'Chat')}\n• **ɪᴅ:** `{chat.id}`\n\n🌸 **sᴄʀᴀᴘᴇᴅ ʙʏ:** @{bot_username}",
        )

    except FloodWait as e:
        await safe_reply_text(message, f"**FloodWait: {e.value} seconds.**")
    except Exception as e:
        await safe_reply_text(message, f"**Error:** `{escape_code(e)}`")

    finally:
        if os.path.exists(file_name):
            try:
                os.remove(file_name)
            except Exception:
                pass

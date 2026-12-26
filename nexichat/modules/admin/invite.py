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
import re
import uuid

from pyrogram import Client, filters
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.utils.tg_compat import escape_code, redact_secrets, escape_md, is_userbot_me, normalize_peer, safe_get_me, safe_reply_text, safe_send_message

_INVITE_RPC_TIMEOUT_S = 10.0


@nexichat.on_message(filters.command("givelink") & (SUDOERS | filters.user(int(OWNER_ID))))
async def give_link_command(client, message):
    if not getattr(message, "chat", None):
        return
    chat = message.chat.id
    _cmd_args = [str(a).strip().lower() for a in (getattr(message, "command", None) or [])[1:]]
    _confirmed_rotate = any(a in ("confirm", "--confirm", "rotate", "yes") for a in _cmd_args)
    try:
        chat_obj = None
        try:
            chat_obj = await asyncio.wait_for(client.get_chat(chat), timeout=_INVITE_RPC_TIMEOUT_S)
        except (asyncio.TimeoutError, FloodWait):
            raise
        except Exception:
            chat_obj = None
        link = getattr(chat_obj, "invite_link", None) if chat_obj is not None else None
        if not link:
            if not _confirmed_rotate:
                return await safe_reply_text(
                    message,
                    "⚠️ **No existing invite link is visible for this chat.**\n"
                    "Generating a new one will **rotate (invalidate)** the current primary invite link.\n"
                    "Run `/givelink confirm` to proceed.",
                )
            link = await asyncio.wait_for(client.export_chat_invite_link(chat), timeout=_INVITE_RPC_TIMEOUT_S)
        me = await safe_get_me(client)
        markup = (
            InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔗 Join Group", url=link), InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE")]]
            )
            if (not is_userbot_me(me) and isinstance(link, str) and link.startswith("http"))
            else None
        )
        _req_uid = getattr(getattr(message, "from_user", None), "id", None)
        _chat_type = str(getattr(getattr(message, "chat", None), "type", "")).upper()
        _is_group_chat = "GROUP" in _chat_type
        if isinstance(_req_uid, int) and _is_group_chat:
            _dm_ok = await safe_send_message(
                client,
                _req_uid,
                f"**Here's the invite link for chat `{chat}`:**\n\n{link}",
                reply_markup=markup,
                silent_errors=True,
            )
            if _dm_ok:
                await safe_reply_text(message, "📩 **Invite link sent to your DM.**")
            else:
                await safe_reply_text(message, "⚠️ **Could not DM you the invite link. Please start me in Private DM and retry `/givelink`.**")
        else:
            await safe_reply_text(message, f"**Here's the invite link for this chat:**\n\n{link}", reply_markup=markup)
    except asyncio.TimeoutError:
        await safe_reply_text(message, "⚠️ **Invite link request timed out. Please try again.**")
    except FloodWait as e:
        await safe_reply_text(message, f"**FloodWait: {getattr(e, 'value', getattr(e, 'x', 0))} seconds.**")
    except Exception as e:
        await safe_reply_text(message, f"❌ **Unable to generate invite link:** `{escape_code(redact_secrets(str(e)))}`")


@nexichat.on_message(filters.command(["link", "invitelink"], prefixes=["/", "!", "%", ",", ".", "@", "#"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def link_command_handler(client: Client, message: Message):
    if not getattr(message, "chat", None):
        return
    if not getattr(message, "command", None) or len(message.command) != 2:
        await safe_reply_text(message, "**Invalid usage. Correct format:** `/link <group_id>`")
        return

    group_id = message.command[1].strip()
    safe_group_slug = re.sub(r"[^A-Za-z0-9_-]", "", group_id.replace("@", "")) or "chat"
    file_name = f"group_info_{safe_group_slug}_{uuid.uuid4().hex[:8]}.txt"

    try:
        chat_target = normalize_peer(group_id)
        chat = await asyncio.wait_for(client.get_chat(chat_target), timeout=_INVITE_RPC_TIMEOUT_S)

        if chat is None:
            await safe_reply_text(message, "**Unable to get information for the specified group ID.**")
            return

        try:
            invite_link = getattr(chat, 'invite_link', None) or await asyncio.wait_for(client.export_chat_invite_link(chat.id), timeout=_INVITE_RPC_TIMEOUT_S)
        except asyncio.TimeoutError:
            await safe_reply_text(message, "⚠️ **Exporting invite link timed out. Please try again.**")
            return
        except FloodWait as e:
            await safe_reply_text(message, f"**FloodWait: {getattr(e, 'value', getattr(e, 'x', 0))} seconds.**")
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

        me = await safe_get_me(client)
        bot_username = getattr(nexichat, "username", None) or getattr(me, "username", None) or "bot"
        doc_markup = (
            InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔗 Join Group", url=invite_link), InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE")]]
            )
            if (not is_userbot_me(me) and isinstance(invite_link, str) and invite_link.startswith("http"))
            else None
        )
        await asyncio.wait_for(
            client.send_document(
                chat_id=message.chat.id,
                document=doc_buf,
                caption=f"📋 **ɢʀᴏᴜᴘ ɪɴғᴏʀᴍᴀᴛɪᴏɴ**\n• **ᴛɪᴛʟᴇ:** {escape_md(chat.title or 'Chat')}\n• **ɪᴅ:** `{chat.id}`\n\n🌸 **sᴄʀᴀᴘᴇᴅ ʙʏ:** @{bot_username}",
                reply_markup=doc_markup,
            ),
            timeout=_INVITE_RPC_TIMEOUT_S,
        )

    except asyncio.TimeoutError:
        await safe_reply_text(message, "⚠️ **Group info request timed out. Please try again.**")
    except FloodWait as e:
        await safe_reply_text(message, f"**FloodWait: {getattr(e, 'value', getattr(e, 'x', 0))} seconds.**")
    except Exception as e:
        await safe_reply_text(message, f"**Error:** `{escape_code(redact_secrets(str(e)))}`")

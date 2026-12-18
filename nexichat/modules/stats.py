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
  Ye file User Statistics aur VIP Profile manage karti hai:
  1. /stats - Total served users aur groups ki count batati hai.
  2. /id - User ID, Chat ID, aur Replied Message ID nikal kar deti hai.
  3. /profile ya /me - User ka VIP Official ID Card, nickname, aur bot uptime dikhati hai.
================================================================================
"""

import time
import logging
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup

from config import OWNER_ID, SUPPORT_GRP, INSTAGRAM, SNAPCHAT, OWNER_USERNAME
from nexichat import _boot_, get_readable_time, nexichat, SUDOERS
from nexichat.core.tg_compat import (
    clean_handle,
    escape_code,
    escape_md,
    get_msg_arg,
    safe_get_me,
    safe_get_user,
    safe_reply_text,
)
from nexichat.database.chats import get_served_chats
from nexichat.database.users import get_served_users
from nexichat.database.chatbot import (
    get_relationship_stage,
    get_user_nickname,
    get_vivid_user_memory,
)

logger = logging.getLogger(__name__)


@nexichat.on_message(filters.command("stats"))
async def stats(cli: Client, message: Message):
    users = len(await get_served_users())
    chats = len(await get_served_chats())

    api_info = ""
    user_id = message.from_user.id if message.from_user else 0
    if user_id in SUDOERS or user_id == int(OWNER_ID):
        try:
            from nexichat.database.chatbot import get_api_usage_stats
            st = await get_api_usage_stats()
            api_info = (
                f"\n\n📊 **ᴠɪᴘ ᴀɪ ᴀᴘɪ ᴜsᴀɢᴇ**\n"
                f"• **ɢʀᴏǫ ᴀɪ:** `{st['groq_calls']}`/`{st['groq_quota']}` ({st['groq_used_pct']}% ᴜsᴇᴅ | {st['groq_left_pct']}% ʟᴇғᴛ)\n"
                f"• **ɢᴇᴍɪɴɪ ᴀɪ:** `{st['gemini_calls']}`/`{st['gemini_quota']}` ({st['gemini_used_pct']}% ᴜsᴇᴅ | {st['gemini_left_pct']}% ʟᴇғᴛ)\n"
                f"• **ᴛᴏᴛᴀʟ ǫᴜᴇʀɪᴇs:** `{st['total_calls']}` | **ᴅʙ ғᴀʟʟʙᴀᴄᴋ:** `{st['db_fallback_calls']}`"
            )
        except Exception:
            pass

    bot_obj = await safe_get_me(cli)
    bot_title = escape_md(getattr(bot_obj, "first_name", None) or "VIP REACTION")
    await safe_reply_text(
        message,
        f"📊 **{bot_title} sᴛᴀᴛs**\n\n"
        f"• **ᴄʜᴀᴛs:** `{chats}`\n"
        f"• **ᴜsᴇʀs:** `{users}`{api_info}",
    )


@nexichat.on_message(filters.command("id"))
async def getid(client: Client, message: Message):
    chat = message.chat
    your_id = message.from_user.id if message.from_user else 0
    message_id = message.id
    reply = message.reply_to_message

    msg_link = getattr(message, "link", None)
    if msg_link:
        text = f"**[ᴍᴇssᴀɢᴇ ɪᴅ:]({msg_link})** `{message_id}`\n"
    else:
        text = f"**ᴍᴇssᴀɢᴇ ɪᴅ:** `{message_id}`\n"
    text += f"**[ʏᴏᴜʀ ɪᴅ:](tg://user?id={your_id})** `{your_id}`\n"

    arg = get_msg_arg(message)
    if arg:
        target_token = arg.split()[0].strip()
        target_user = await safe_get_user(client, target_token)
        if not target_user:
            return await safe_reply_text(message, "ᴛʜɪs ᴜsᴇʀ ᴅᴏᴇsɴ'ᴛ ᴇxɪsᴛ.", quote=True)
        text += f"**[ᴜsᴇʀ ɪᴅ:](tg://user?id={target_user.id})** `{target_user.id}`\n"

    chat_username = getattr(chat, "username", None)
    if chat_username:
        text += f"**[ᴄʜᴀᴛ ɪᴅ:](https://t.me/{chat_username})** `{chat.id}`\n\n"
    else:
        text += f"**ᴄʜᴀᴛ ɪᴅ :** `{chat.id}`\n\n"

    if (
        reply
        and not getattr(reply, "empty", False)
        and not getattr(reply, "forward_from_chat", None)
        and not getattr(reply, "sender_chat", None)
        and getattr(reply, "from_user", None)
    ):
        reply_link = getattr(reply, "link", None)
        if reply_link:
            text += f"**[ʀᴇᴘʟɪᴇᴅ ᴍᴇssᴀɢᴇ ɪᴅ:]({reply_link})** `{reply.id}`\n"
        else:
            text += f"**ʀᴇᴘʟɪᴇᴅ ᴍᴇssᴀɢᴇ ɪᴅ:** `{reply.id}`\n"
        text += f"**[ʀᴇᴘʟɪᴇᴅ ᴜsᴇʀ ɪᴅ:](tg://user?id={reply.from_user.id})** `{reply.from_user.id}`\n\n"

    if reply and getattr(reply, "forward_from_chat", None):
        fwd_title = escape_md(reply.forward_from_chat.title or "Channel")
        text += f"ᴛʜᴇ ғᴏʀᴡᴀʀᴅᴇᴅ ᴄʜᴀɴɴᴇʟ, {fwd_title}, ʜᴀs ᴀɴ ɪᴅ ᴏғ `{reply.forward_from_chat.id}`\n\n"

    if reply and getattr(reply, "sender_chat", None):
        text += f"ɪᴅ ᴏғ ᴛʜᴇ ʀᴇᴘʟɪᴇᴅ ᴄʜᴀᴛ/ᴄʜᴀɴɴᴇʟ, ɪs `{reply.sender_chat.id}`"

    await safe_reply_text(
        message,
        text,
        disable_web_page_preview=True,
        parse_mode=ParseMode.DEFAULT,
    )


@nexichat.on_message(filters.command(["profile", "me", "myinfo"]))
async def user_profile(client: Client, message: Message):
    user = message.from_user
    if not user:
        return

    uptime = get_readable_time(time.time() - _boot_)
    is_owner = (user.id == int(OWNER_ID))
    role = "👑 ᴏᴡɴᴇʀ / ʙᴏss" if is_owner else "💎 ᴠɪᴘ ᴍᴇᴍʙᴇʀ"

    nickname = await get_user_nickname(user.id)
    nick_str = f"• **ɴɪᴄᴋɴᴀᴍᴇ:** `{escape_code(nickname)}`\n" if nickname else ""

    vivid_mem = await get_vivid_user_memory(user.id)
    rel_stage = (vivid_mem or {}).get("relationship_stage") or get_relationship_stage(vivid_mem)
    stage_labels = {
        "close_bestie": "💖 ᴄʟᴏsᴇ ʙᴇsᴛɪᴇ",
        "friendly": "🌸 ғʀɪᴇɴᴅʟʏ",
        "new": "✨ ɴᴇᴡ",
    }
    stage_str = stage_labels.get(rel_stage, "✨ ɴᴇᴡ")
    raw_topics = [str(t) for t in ((vivid_mem or {}).get("topics") or [])[:3] if t]
    topics_str = escape_code(", ".join(raw_topics)) if raw_topics else "general chat"
    mood_str = escape_md(str((vivid_mem or {}).get("mood") or "chill"))
    vibe_line = f"• **ᴀɴsʜɪᴋᴀ ᴠɪʙᴇ:** {stage_str} (`{topics_str}` | {mood_str})\n"

    ig_handle = clean_handle(INSTAGRAM, "ex_amrit")
    snap_handle = clean_handle(SNAPCHAT, "ex_amrit")
    owner_handle = clean_handle(OWNER_USERNAME, "Villanns")

    text = f"""👑 **ᴜsᴇʀ ᴠɪᴘ ᴘʀᴏғɪʟᴇ**
ᴠ2.0

🌸 **ʜᴇʏ {user.mention}!**
ʏᴏᴜʀ ᴏғғɪᴄɪᴀʟ ᴠɪᴘ ᴘʀᴏғɪʟᴇ ᴄᴀʀᴅ:

• **ɴᴀᴍᴇ:** {escape_md(user.first_name or "User")}
• **ᴜsᴇʀ ɪᴅ:** `{user.id}`
• **ᴜsᴇʀɴᴀᴍᴇ:** @{user.username if user.username else 'None'}
{nick_str}{vibe_line}• **sᴛᴀᴛᴜs:** {role}
• **ᴅᴄ ɪᴅ:** `{getattr(user, 'dc_id', None) or 'Unknown'}`
• **ʙᴏᴛ ᴜᴘᴛɪᴍᴇ:** `{uptime}`

👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{owner_handle}) 💖"""
    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📷 ɪɴsᴛᴀɢʀᴀᴍ", url=f"https://instagram.com/{ig_handle}"),
            InlineKeyboardButton("👻 sɴᴀᴘᴄʜᴀᴛ", url=f"https://snapchat.com/add/{snap_handle}"),
        ],
        [
            InlineKeyboardButton("👑 ᴄʀᴇᴀᴛᴏʀ", url=f"https://t.me/{owner_handle}"),
            InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
        ]
    ])
    await safe_reply_text(message, text, reply_markup=btn, disable_web_page_preview=True)

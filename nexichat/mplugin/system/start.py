# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT (Cloned Bot Plugin)
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Cloned Plugin Start)
================================================================================
Is file ka kya kaam hai?
  Ye file Cloned Bots ke liye Welcome (/start) message handle karti hai.
================================================================================
"""

import asyncio
from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup
from pyrogram.enums import ChatType
from nexichat.utils.tg_compat import (
    clean_handle,
    escape_md,
    is_userbot_me,
    safe_get_me,
    safe_reply_text,
)
from nexichat.database.clonestats import add_served_cuser, add_served_cchat
from nexichat.mplugin.helpers.inline import get_start_buttons


@Client.on_message(filters.command("start"))
async def start_message(client: Client, message: Message):
    bot_info = await safe_get_me(client)
    if not bot_info:
        return
    if is_userbot_me(bot_info):
        return

    if not getattr(message, "chat", None):
        return
    bot_id = bot_info.id
    try:
        if message.chat.type == ChatType.PRIVATE:
            if message.from_user:
                await asyncio.wait_for(
                    add_served_cuser(bot_id, message.from_user.id, client=client, user=message.from_user),
                    timeout=4.0,
                )
        else:
            await asyncio.wait_for(
                add_served_cchat(bot_id, message.chat.id, client=client, chat=message.chat),
                timeout=4.0,
            )
    except Exception:
        pass

    first_name = escape_md(message.from_user.first_name if message.from_user else "Friend")

    text = (
        f"🌸 **ᴀɴsʜɪᴋᴀ ᴀɪ ᴄʜᴀᴛʙᴏᴛ**\n"
        f"ᴠ2.0\n\n"
        f"ʜᴇʏ {first_name} 👋\n\n"
        f"ɪ ᴀᴍ ᴀɴsʜɪᴋᴀ, ᴀ ʜɪɢʜ-ᴘᴇʀғᴏʀᴍᴀɴᴄᴇ ᴀɪ ᴄʜᴀᴛʙᴏᴛ ᴅᴇsɪɢɴᴇᴅ ᴛᴏ ᴄʜᴀᴛ, ʀᴇᴀᴄᴛ ᴀɴᴅ ᴇɴᴛᴇʀᴛᴀɪɴ ʏᴏᴜʀ ɢʀᴏᴜᴘs:\n\n"
        f"• 🌸 **sᴡᴇᴇᴛ ɪɴᴅɪᴀɴ ɢɪʀʟ ᴄʜᴀᴛ** (ᴛᴇxᴛ, sᴛɪᴄᴋᴇʀs, ᴍᴇᴅɪᴀ)\n"
        f"• ⚡ **ᴀᴜᴛᴏ-ʀᴇᴀᴄᴛɪᴏɴs** (ɢʀᴏᴜᴘs & ᴄʜᴀɴɴᴇʟs)\n"
        f"• 🧠 **ᴘᴇʀsɪsᴛᴇɴᴛ ᴅᴍ ᴍᴇᴍᴏʀʏ ʀᴇᴄᴀʟʟ**\n"
        f"• 🎮 **ғᴜɴ ɢᴀᴍᴇs, ʀᴏᴀsᴛs & sʜᴀʏᴀʀɪs**\n"
        f"• 👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns)\n\n"
        f"ᴊᴜsᴛ ᴀᴅᴅ ᴍᴇ ᴛᴏ ʏᴏᴜʀ ɢʀᴏᴜᴘ ᴀɴᴅ ɢʀᴀɴᴛ ᴀᴅᴍɪɴ ᴘᴇʀᴍɪssɪᴏɴs!"
    )
    bot_uname = clean_handle(getattr(bot_info, "username", None) or getattr(client, "username", None))
    sent = await safe_reply_text(
        message,
        text,
        reply_markup=InlineKeyboardMarkup(get_start_buttons(bot_uname)),
        disable_web_page_preview=True,
    )
    if sent and getattr(message, "from_user", None):
        from nexichat.mplugin.system.callback import register_panel_opener
        register_panel_opener(getattr(getattr(sent, "chat", None), "id", 0), getattr(sent, "id", 0), message.from_user.id, bot_id=getattr(getattr(client, "me", None), "id", 0) or 0)


@Client.on_message(filters.command(["help", "commands", "menu"]))
async def help_command(client: Client, message: Message):
    """Display full categorized help menu with interactive inline buttons for clone bots."""
    bot_info = await safe_get_me(client)
    if not bot_info or is_userbot_me(bot_info):
        return
    from nexichat.mplugin.helpers.inline import HELP_BTN
    from nexichat.mplugin.helpers.read import HELP_READ
    sent = await safe_reply_text(
        message,
        HELP_READ,
        reply_markup=InlineKeyboardMarkup(HELP_BTN),
        disable_web_page_preview=True,
    )
    if sent and getattr(message, "from_user", None):
        from nexichat.mplugin.system.callback import register_panel_opener
        register_panel_opener(getattr(getattr(sent, "chat", None), "id", 0), getattr(sent, "id", 0), message.from_user.id, bot_id=getattr(getattr(client, "me", None), "id", 0) or 0)

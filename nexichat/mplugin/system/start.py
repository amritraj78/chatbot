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

    from nexichat.handlers_shared.start_shared import build_start_caption, maybe_register_panel_opener
    text = build_start_caption(first_name)
    bot_uname = clean_handle(getattr(bot_info, "username", None) or getattr(client, "username", None))
    sent = await safe_reply_text(
        message,
        text,
        reply_markup=InlineKeyboardMarkup(get_start_buttons(bot_uname)),
        disable_web_page_preview=True,
    )
    from nexichat.mplugin.system.callback import register_panel_opener
    maybe_register_panel_opener(sent, message, client, register_panel_opener)


@Client.on_message(filters.command(["help", "commands", "menu"]))
async def help_command(client: Client, message: Message):
    """Display full categorized help menu with interactive inline buttons for clone bots."""
    bot_info = await safe_get_me(client)
    if not bot_info or is_userbot_me(bot_info):
        return
    from nexichat.handlers_shared.start_shared import maybe_register_panel_opener
    from nexichat.mplugin.helpers.inline import HELP_BTN
    from nexichat.mplugin.helpers.read import HELP_READ
    sent = await safe_reply_text(
        message,
        HELP_READ,
        reply_markup=InlineKeyboardMarkup(HELP_BTN),
        disable_web_page_preview=True,
    )
    from nexichat.mplugin.system.callback import register_panel_opener
    maybe_register_panel_opener(sent, message, client, register_panel_opener)

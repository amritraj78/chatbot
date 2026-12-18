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
from pyrogram.enums import ChatMemberStatus
from pyrogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message
)
import config
from nexichat.core.tg_compat import (
    clean_handle,
    escape_md,
    is_group_chat,
    is_userbot_me,
    safe_get_me,
    safe_reply_text,
)
from nexichat.core.chat_flow import build_natural_group_welcome
from nexichat.mplugin.helpers import is_owner
from nexichat.database.chatbot import is_chatbot_enabled
from nexichat.database.reactions import is_welcome_enabled, set_welcome_enabled
from nexichat.database.clonestats import add_served_cuser, add_served_cchat

logger = logging.getLogger(__name__)


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if sender is admin, clone owner, or global sudo."""
    if not message.from_user:
        if message.sender_chat and message.sender_chat.id == message.chat.id:
            return True
        return False

    user_id = message.from_user.id
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)
    if await is_owner(bot_id, user_id):
        return True

    if is_group_chat(message.chat):
        try:
            member = await client.get_chat_member(message.chat.id, user_id)
            if member.status in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                return True
        except Exception:
            return False

    return False


@Client.on_message(filters.command(["welcome"]))
async def welcome_toggle_cmd(client: Client, message: Message):
    """Toggle welcome messages: /welcome on | /welcome off"""
    chat_id = message.chat.id
    if not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ Ye command sirf groups me use ki ja sakti hai ji!")

    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ Only administrators can change welcome settings.")

    bot_info = await safe_get_me(client)
    bot_id = getattr(bot_info, "id", None)

    if len(message.command) > 1:
        action = message.command[1].lower()
        if action in ["on", "enable", "yes"]:
            await set_welcome_enabled(chat_id, True, bot_id=bot_id)
            return await safe_reply_text(message, "🌸 **Welcome messages are now ENABLED for this group!** 🥰")
        elif action in ["off", "disable", "no"]:
            await set_welcome_enabled(chat_id, False, bot_id=bot_id)
            return await safe_reply_text(message, "🛑 **Welcome messages are now DISABLED for this group.** 😴")

    enabled = await is_welcome_enabled(chat_id, bot_id=bot_id)
    status_icon = "🟢 ENABLED" if enabled else "🔴 DISABLED"
    await safe_reply_text(
        message,
        f"🌸 **ᴡᴇʟᴄᴏᴍᴇ sᴇᴛᴛɪɴɢs**\n\n"
        f"• **ɢʀᴏᴜᴘ:** {escape_md(message.chat.title or 'This Group')}\n"
        f"• **sᴛᴀᴛᴜs:** `{status_icon}`\n\n"
        f"⚙️ **ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/welcome on` - Turn Welcome ON\n"
        f"• `/welcome off` - Turn Welcome OFF",
    )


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

    if is_ub or not await is_welcome_enabled(chat_id, bot_id=bot_id):
        return

    chatbot_on = await is_chatbot_enabled(chat_id, bot_id=bot_id)

    support_grp = clean_handle(config.SUPPORT_GRP, "amrit_feel")
    update_chnl = clean_handle(config.UPDATE_CHNL, "privatethink")
    owner_uname = clean_handle(config.OWNER_USERNAME, "Villanns")
    ig_handle = clean_handle(config.INSTAGRAM, "ex_amrit")
    snap_handle = clean_handle(config.SNAPCHAT, "ex_amrit")
    chat_title = escape_md(message.chat.title or "this group")
    bulk_join = len(members) > 3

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

        await add_served_cuser(bot_id, member.id, client=log_client, user=member)
        if chatbot_on:
            await safe_reply_text(message, build_natural_group_welcome(member.mention), silent_errors=True)
            continue
        btn = None if is_ub else InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🌸 Support Group 🌸", url=f"https://t.me/{support_grp}"),
                InlineKeyboardButton("✨ Updates ✨", url=f"https://t.me/{update_chnl}"),
            ],
            [
                InlineKeyboardButton("📷 ɪɴsᴛᴀɢʀᴀᴍ", url=f"https://instagram.com/{ig_handle}"),
                InlineKeyboardButton("👻 sɴᴀᴘᴄʜᴀᴛ", url=f"https://snapchat.com/add/{snap_handle}"),
            ]
        ])
        text = (
            f"🌸 **ᴡᴇʟᴄᴏᴍᴇ ᴛᴏ {chat_title}** 🌸\n\n"
            f"💖 **ʜᴇʏ {member.mention}! ᴡᴇʟᴄᴏᴍᴇ ʙᴀʙʏ** 🥰\n\n"
            f"ɪ ᴀᴍ **{bot_name}**, ʏᴏᴜʀ ᴀɪ ɢɪʀʟғʀɪᴇɴᴅ & ᴄᴏᴍᴘᴀɴɪᴏɴ! ✨\n\n"
            f"• **ᴍᴇᴍʙᴇʀ ɪᴅ:** `{member.id}`\n"
            f"• **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{owner_uname}) 👑"
        )
        user_photo = None
        if not bulk_join:
            try:
                async for p in client.get_chat_photos(member.id, limit=1):
                    user_photo = p.file_id
                    break
            except Exception:
                pass

        if user_photo:
            try:
                await message.reply_photo(photo=user_photo, caption=text, reply_markup=btn)
                continue
            except Exception:
                pass

        await safe_reply_text(message, text, reply_markup=btn, disable_web_page_preview=True, silent_errors=True)


@Client.on_message(filters.left_chat_member)
async def member_left_goodbye(client: Client, message: Message):
    """Sweet goodbye note."""
    chat_id = message.chat.id
    bot_info = await safe_get_me(client)
    bot_id = getattr(bot_info, "id", None)
    if (bot_info and is_userbot_me(bot_info)) or not await is_welcome_enabled(chat_id, bot_id=bot_id):
        return

    left_user = message.left_chat_member
    if left_user and not getattr(left_user, "is_bot", False) and (bot_id is None or left_user.id != bot_id):
        if await is_chatbot_enabled(chat_id, bot_id=bot_id):
            txt = build_natural_group_welcome(left_user.mention, is_leaving=True)
        else:
            txt = f"🥺 **Alvida {left_user.mention}!** Apna khayal rakhna aur jaldi wapas aana ji! 🌸👋"
        await safe_reply_text(message, txt, silent_errors=True)

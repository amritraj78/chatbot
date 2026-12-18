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
from pyrogram.enums import ChatMemberStatus
from pyrogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message
)
import config
from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.core.tg_compat import clean_handle, escape_md, is_group_chat, is_userbot_me, safe_get_me, safe_reply_text
from nexichat.core.chat_flow import build_natural_group_welcome
from nexichat.database.chatbot import is_chatbot_enabled
from nexichat.database.reactions import is_welcome_enabled, set_welcome_enabled
from nexichat.database.chats import add_served_chat
from nexichat.database.users import add_served_user

logger = logging.getLogger(__name__)


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if the sender is an admin or sudo."""
    if not message.from_user:
        if message.sender_chat and message.chat and message.sender_chat.id == message.chat.id:
            return True
        return False

    user_id = message.from_user.id
    if user_id in SUDOERS or user_id == int(OWNER_ID):
        return True

    if is_group_chat(message.chat):
        try:
            member = await client.get_chat_member(message.chat.id, user_id)
            if member.status in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                return True
        except Exception:
            return False

    return False


@nexichat.on_message(filters.command(["welcome"]))
async def welcome_toggle_cmd(client: Client, message: Message):
    """Toggle welcome messages: /welcome on | /welcome off"""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ Ye command sirf groups me use ki ja sakti hai ji!")
    chat_id = message.chat.id

    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ Only administrators can change welcome settings.")

    if len(message.command) > 1:
        action = message.command[1].lower()
        if action in ["on", "enable", "yes"]:
            await set_welcome_enabled(chat_id, True)
            return await safe_reply_text(message, "🌸 **Welcome messages are now ENABLED for this group!** 🥰")
        elif action in ["off", "disable", "no"]:
            await set_welcome_enabled(chat_id, False)
            return await safe_reply_text(message, "🛑 **Welcome messages are now DISABLED for this group.** 😴")

    enabled = await is_welcome_enabled(chat_id)
    status_icon = "🟢 ENABLED" if enabled else "🔴 DISABLED"
    await safe_reply_text(
        message,
        f"🌸 **ᴡᴇʟᴄᴏᴍᴇ sᴇᴛᴛɪɴɢs**\n\n"
        f"• **ɢʀᴏᴜᴘ:** {escape_md(message.chat.title or 'Group')}\n"
        f"• **sᴛᴀᴛᴜs:** `{status_icon}`\n\n"
        f"⚙️ **ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/welcome on` - Turn Welcome ON\n"
        f"• `/welcome off` - Turn Welcome OFF",
    )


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

    if is_ub or not await is_welcome_enabled(chat_id):
        return

    chatbot_on = await is_chatbot_enabled(chat_id)

    support_h = clean_handle(config.SUPPORT_GRP, "amrit_feel")
    update_h = clean_handle(config.UPDATE_CHNL, "privatethink")
    owner_h = clean_handle(config.OWNER_USERNAME, "Villanns")
    ig_h = clean_handle(config.INSTAGRAM, "ex_amrit")
    snap_h = clean_handle(config.SNAPCHAT, "ex_amrit")
    chat_title = escape_md(message.chat.title or "this group")

    joined = message.new_chat_members or []
    is_bulk_join = len(joined) > 3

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

        # Normal user joined
        await add_served_user(member.id, client=client, user=member)
        if chatbot_on:
            await safe_reply_text(message, build_natural_group_welcome(member.mention), silent_errors=True)
            continue
        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🌸 Support Group 🌸", url=f"https://t.me/{support_h}"),
                InlineKeyboardButton("✨ Updates ✨", url=f"https://t.me/{update_h}"),
            ],
            [
                InlineKeyboardButton("📷 ɪɴsᴛᴀɢʀᴀᴍ", url=f"https://instagram.com/{ig_h}"),
                InlineKeyboardButton("👻 sɴᴀᴘᴄʜᴀᴛ", url=f"https://snapchat.com/add/{snap_h}"),
            ]
        ])
        text = (
            f"🌸 **ᴡᴇʟᴄᴏᴍᴇ ᴛᴏ {chat_title}** 🌸\n\n"
            f"💖 **ʜᴇʏ {member.mention}! ᴡᴇʟᴄᴏᴍᴇ ʙᴀʙʏ** 🥰\n\n"
            f"ɪ ᴀᴍ **{bot_name}**, ʏᴏᴜʀ ᴀɪ ɢɪʀʟғʀɪᴇɴᴅ & ᴄᴏᴍᴘᴀɴɪᴏɴ! ✨\n"
            f"Masti se chat karo, stickers bhejo aur pyari pyari baatein karo! 🌸\n\n"
            f"• **ᴍᴇᴍʙᴇʀ ɪᴅ:** `{member.id}`\n"
            f"• **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{owner_h}) 👑"
        )
        user_photo = None
        if not is_bulk_join:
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


@nexichat.on_message(filters.left_chat_member)
async def member_left_goodbye(client: Client, message: Message):
    """Sweet goodbye note when someone leaves."""
    chat_id = message.chat.id
    bot_info = await safe_get_me(client)
    if (bot_info and is_userbot_me(bot_info)) or not await is_welcome_enabled(chat_id):
        return

    left_user = message.left_chat_member
    if left_user and not getattr(left_user, "is_bot", False):
        if await is_chatbot_enabled(chat_id):
            txt = build_natural_group_welcome(left_user.mention, is_leaving=True)
        else:
            txt = f"🥺 **Alvida {left_user.mention}!** Apna khayal rakhna aur jaldi wapas aana ji! 🌸👋"
        await safe_reply_text(message, txt, silent_errors=True)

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
  Ye file Chatbot ka Main Controller hai. Yahi se decide hota hai ki user ke
  message ka reply kaise dena hai.
  
Kaise kaam karta hai?
  1. /chatbot on|off command handle karta hai.
  2. Har message type ka reply karta hai:
     - Sticker ka reply sticker se.
     - Voice note ka reply voice note se (/voice se banta hai).
     - Photo / Video / GIF ka sweet reply.
  3. Continuous Self-Learning: Group me log aapas me baat karte hain, toh ye
     unke sawal-jawab passive tareeqe se learn karke Telegram Database me save
     karti rehti hai!
  4. /voice <text> se girl voice generate karta hai.
  5. /draw <prompt> se free AI images generate karta hai.
================================================================================
"""

import os
import re
import random
import asyncio
import logging
from datetime import datetime, timedelta
from pyrogram import Client, filters
from pyrogram.enums import ChatAction, ChatMemberStatus, ChatType
from pyrogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    CallbackQuery
)

from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.database.chatbot import (
    is_chatbot_enabled,
    set_chatbot_enabled,
    is_db_fallback_enabled,
    set_db_fallback_enabled,
    set_chatbot_mode,
    get_chatbot_mode,
    format_mode_dashboard,
    save_chat_reply,
    save_sticker,
    get_random_sticker,
    save_user_nickname,
    get_user_nickname,
    format_api_usage_dashboard
)
from nexichat.modules.helpers.media_gen import generate_ai_image, generate_voice_file
from nexichat.database.chats import add_served_chat
from nexichat.database.users import add_served_user
from nexichat.modules.helpers.ai import (
    generate_conversational_response,
    calculate_love,
    get_random_shayari,
    get_random_joke,
    is_abusive,
    get_abuse_refusal,
    get_voice_reply,
    get_photo_reply,
    get_video_reply,
    get_animation_reply
)

logger = logging.getLogger(__name__)

# Anti-spam flood protection
_message_counts = {}
_blocklist = {}


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if the sender is an admin or sudo."""
    if not message.from_user:
        if message.sender_chat and message.sender_chat.id == message.chat.id:
            return True
        return False

    user_id = message.from_user.id
    if user_id in SUDOERS or user_id == int(OWNER_ID):
        return True

    if message.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP]:
        try:
            member = await client.get_chat_member(message.chat.id, user_id)
            if member.status in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                return True
        except Exception:
            return False

    return False


@nexichat.on_message(filters.command(["chatbot", "chat"]))
async def chatbot_toggle_cmd(client: Client, message: Message):
    """
    Toggle or check chatbot status:
    /chatbot on -> Turn chatbot ON
    /chatbot off -> Turn chatbot OFF
    /chatbot -> Show interactive toggle menu
    """
    chat_id = message.chat.id

    if len(message.command) > 1:
        if message.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP]:
            if not await is_admin_or_sudo(client, message):
                return await message.reply_text("❌ **Only administrators can change chatbot settings.**")

        action = message.command[1].lower()
        if action in ["on", "enable", "yes", "true"]:
            await set_chatbot_enabled(chat_id, True)
            return await message.reply_text("🤖 **AI Chatbot is now ENABLED for this chat!** 🌸\nMain ab yahan sabhi messages, stickers aur voice notes ka reply dungi ji! 🥰")
        elif action in ["off", "disable", "no", "false"]:
            await set_chatbot_enabled(chat_id, False)
            return await message.reply_text("🛑 **AI Chatbot is now DISABLED for this chat.** 😴")
        else:
            return await message.reply_text("ℹ️ **Usage:** `/chatbot on` or `/chatbot off`")

    enabled = await is_chatbot_enabled(chat_id)
    status_icon = "🟢 **ᴇɴᴀʙʟᴇᴅ**" if enabled else "🔴 **ᴅɪsᴀʙʟᴇᴅ**"

    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🟢 ᴇɴᴀʙʟᴇ", callback_data="cb_enable_chatbot"),
            InlineKeyboardButton("🔴 ᴅɪsᴀʙʟᴇ", callback_data="cb_disable_chatbot"),
        ],
        [
            InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")
        ]
    ])

    text = (
        f"🤖 **ᴀɪ ᴄʜᴀᴛʙᴏᴛ sᴇᴛᴛɪɴɢs**\n\n"
        f"✦ **ᴄʜᴀᴛ:** {message.chat.title or message.chat.first_name or 'This Chat'}\n"
        f"✦ **sᴛᴀᴛᴜs:** {status_icon}\n"
        f"✦ **ᴘᴇʀsᴏɴᴀ:** sᴡᴇᴇᴛ ɪɴᴅɪᴀɴ ɢɪʀʟ (ᴀɴsʜɪᴋᴀ) 🌸\n\n"
        f"ᴡʜᴇɴ ᴇɴᴀʙʟᴇᴅ, ɪ ᴡɪʟʟ ʀᴇᴘʟʏ ᴛᴏ ᴍᴇssᴀɢᴇs, ǫᴜᴇsᴛɪᴏɴs, sᴛɪᴄᴋᴇʀs ᴀɴᴅ ᴍᴇᴅɪᴀ!\n\n"
        f"✦ **ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/chatbot on` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏɴ\n"
        f"• `/chatbot off` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏғғ\n"
        f"• `/ask <query>` - ᴀsᴋ ᴀɴʏ ᴀɪ ǫᴜᴇsᴛɪᴏɴ\n"
        f"• `/love <name1> <name2>` - ʟᴏᴠᴇ ᴄᴀʟᴄᴜʟᴀᴛᴏʀ %\n"
        f"• `/shayri` - ᴘᴏᴇᴛɪᴄ sʜᴀʏᴀʀɪs\n"
        f"• `/joke` - ғᴜɴɴʏ ᴊᴏᴋᴇs"
    )
    await message.reply_text(text, reply_markup=btn)


@nexichat.on_callback_query(filters.regex(r"^cb_(enable|disable)_chatbot$"))
async def chatbot_callback_handler(client: Client, query: CallbackQuery):
    """Handles inline button clicks for enabling/disabling chatbot."""
    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)
    chat_id = query.message.chat.id
    user_id = query.from_user.id if query.from_user else 0

    if query.message.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP]:
        try:
            member = await client.get_chat_member(chat_id, user_id)
            if member.status not in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR] and user_id not in SUDOERS and user_id != int(OWNER_ID):
                return await query.answer("❌ Only admins can toggle chatbot settings!", show_alert=True)
        except Exception:
            return await query.answer("❌ Admin verification failed.", show_alert=True)

    action = query.data.split("_")[1]
    if action == "enable":
        await set_chatbot_enabled(chat_id, True)
        await query.answer("Chatbot enabled!", show_alert=False)
    else:
        await set_chatbot_enabled(chat_id, False)
        await query.answer("Chatbot disabled!", show_alert=False)

    enabled = await is_chatbot_enabled(chat_id)
    status_icon = "🟢 **ᴇɴᴀʙʟᴇᴅ**" if enabled else "🔴 **ᴅɪsᴀʙʟᴇᴅ**"

    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🟢 ᴇɴᴀʙʟᴇ", callback_data="cb_enable_chatbot"),
            InlineKeyboardButton("🔴 ᴅɪsᴀʙʟᴇ", callback_data="cb_disable_chatbot"),
        ],
        [
            InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")
        ]
    ])

    text = (
        f"🤖 **ᴀɪ ᴄʜᴀᴛʙᴏᴛ sᴇᴛᴛɪɴɢs**\n\n"
        f"✦ **ᴄʜᴀᴛ:** {query.message.chat.title or query.message.chat.first_name or 'This Chat'}\n"
        f"✦ **sᴛᴀᴛᴜs:** {status_icon}\n"
        f"✦ **ᴘᴇʀsᴏɴᴀ:** sᴡᴇᴇᴛ ɪɴᴅɪᴀɴ ɢɪʀʟ (ᴀɴsʜɪᴋᴀ) 🌸\n\n"
        f"ᴡʜᴇɴ ᴇɴᴀʙʟᴇᴅ, ɪ ᴡɪʟʟ ʀᴇᴘʟʏ ᴛᴏ ᴍᴇssᴀɢᴇs, ǫᴜᴇsᴛɪᴏɴs, sᴛɪᴄᴋᴇʀs ᴀɴᴅ ᴍᴇᴅɪᴀ!\n\n"
        f"✦ **ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/chatbot on` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏɴ\n"
        f"• `/chatbot off` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏғғ\n"
        f"• `/ask <query>` - ᴀsᴋ ᴀɴʏ ᴀɪ ǫᴜᴇsᴛɪᴏɴ\n"
        f"• `/love <name1> <name2>` - ʟᴏᴠᴇ ᴄᴀʟᴄᴜʟᴀᴛᴏʀ %\n"
        f"• `/shayri` - ᴘᴏᴇᴛɪᴄ sʜᴀʏᴀʀɪs\n"
        f"• `/joke` - ғᴜɴɴʏ ᴊᴏᴋᴇs"
    )
    try:
        await query.message.edit_text(text, reply_markup=btn)
    except Exception:
        pass


@nexichat.on_message(filters.command(["api", "usage", "quota"]))
async def api_usage_cmd(client: Client, message: Message):
    """
    VIP AI API Usage & Daily Quota Dashboard for Creator / Sudoers.
    Performs real-time live ping & quota diagnostics across all AI providers.
    """
    user_id = message.from_user.id if message.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await message.reply_text("❌ **This API Quota Dashboard is reserved for the Bot Creator/Sudoers.**")

    status_msg = await message.reply_text("🔍 **ʟɪᴠᴇ ᴀɪ ᴀᴘɪ & sᴇʀᴠᴇʀ ǫᴜᴏᴛᴀ ᴄʜᴇᴄᴋ...**")
    dashboard_text = await format_api_usage_dashboard(live_check=True)
    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 ʟɪᴠᴇ ʀᴇ-ᴛᴇsᴛ & ʀᴇғʀᴇsʜ", callback_data="cb_refresh_api_usage"),
        ],
        [
            InlineKeyboardButton("🤖 ᴀᴜᴛᴏ ᴍᴏᴅᴇ", callback_data="cb_mode_auto"),
            InlineKeyboardButton("🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ", callback_data="cb_mode_database"),
            InlineKeyboardButton("⚡ sᴛʀɪᴄᴛ ᴀᴘɪ", callback_data="cb_mode_api"),
        ],
        [
            InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")
        ]
    ])
    await status_msg.edit_text(dashboard_text, reply_markup=btn)


@nexichat.on_callback_query(filters.regex(r"^cb_refresh_api_usage$"))
async def api_usage_callback_handler(client: Client, query: CallbackQuery):
    """Refreshes the live API usage dashboard on demand for Creator/Sudoers."""
    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await query.answer("❌ Only the Creator/Sudoers can view this dashboard!", show_alert=True)

    await query.answer("🔄 Live re-testing all AI APIs...", show_alert=False)
    dashboard_text = await format_api_usage_dashboard(live_check=True)
    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 ʟɪᴠᴇ ʀᴇ-ᴛᴇsᴛ & ʀᴇғʀᴇsʜ", callback_data="cb_refresh_api_usage"),
        ],
        [
            InlineKeyboardButton("🤖 ᴀᴜᴛᴏ ᴍᴏᴅᴇ", callback_data="cb_mode_auto"),
            InlineKeyboardButton("🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ", callback_data="cb_mode_database"),
            InlineKeyboardButton("⚡ sᴛʀɪᴄᴛ ᴀᴘɪ", callback_data="cb_mode_api"),
        ],
        [
            InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")
        ]
    ])
    try:
        await query.message.edit_text(dashboard_text, reply_markup=btn)
    except Exception:
        pass


@nexichat.on_message(filters.command(["mode", "dbmode", "databasemode"]))
async def db_mode_cmd(client: Client, message: Message):
    """
    Owner/Sudo command to control Chatbot Reply Source:
    /mode auto -> APIs first, auto switch to Telegram/Mongo DB when limit finishes
    /mode database (or /dbmode on) -> Strictly bypass APIs; reply from DB only
    /mode api (or /dbmode off) -> Strictly use APIs only
    /mode -> Interactive mode selection dashboard
    """
    user_id = message.from_user.id if message.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await message.reply_text("❌ **This setting is reserved for the Bot Creator/Sudoers.**")

    if len(message.command) > 1:
        action = message.command[1].lower()
        if action in ["auto", "default"]:
            await set_chatbot_mode("auto")
            return await message.reply_text("🤖 **Chatbot Mode: AUTO (Recommended)**\nHigh-speed AI APIs will be used first. When API quotas hit limit, Telegram Cloud & MongoDB DB will be used automatically!")
        elif action in ["database", "db", "on", "enable", "yes", "true"]:
            await set_chatbot_mode("database")
            return await message.reply_text("🗄️ **Chatbot Mode: DATABASE ONLY**\nAll external APIs are bypassed! Bot will strictly search and reply from Telegram Cloud Channel and MongoDB database (0 API credits used).")
        elif action in ["api", "off", "disable", "no", "false"]:
            await set_chatbot_mode("api")
            return await message.reply_text("⚡ **Chatbot Mode: STRICT API ONLY**\nBot will strictly use Live AI APIs and will NOT fallback to database replies.")
        else:
            return await message.reply_text("ℹ️ **Usage:** `/mode auto`, `/mode database`, or `/mode api`")

    text, btn = await format_mode_dashboard()
    await message.reply_text(text, reply_markup=btn)


@nexichat.on_callback_query(filters.regex(r"^cb_mode_(auto|database|api)$"))
async def mode_callback_handler(client: Client, query: CallbackQuery):
    """Handles owner/sudo callbacks to select chatbot reply mode."""
    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await query.answer("❌ Only Creator/Sudoers can change reply mode!", show_alert=True)

    mode_map = {
        "cb_mode_auto": "auto",
        "cb_mode_database": "database",
        "cb_mode_api": "api"
    }
    target_mode = mode_map.get(query.data, "auto")
    await set_chatbot_mode(target_mode)
    await query.answer(f"✅ Switched to {target_mode.upper()} mode!", show_alert=True)

    text, btn = await format_mode_dashboard()
    try:
        await query.message.edit_text(text, reply_markup=btn)
    except Exception:
        pass


@nexichat.on_callback_query(filters.regex(r"^cb_dbmode_(enable|disable)$"))
async def dbmode_callback_handler(client: Client, query: CallbackQuery):
    """Handles legacy callbacks to toggle Database Fallback mode."""
    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await query.answer("❌ Only Creator/Sudoers can change this!", show_alert=True)

    action = query.data.split("_")[-1]
    is_en = (action == "enable")
    await set_chatbot_mode("auto" if is_en else "api")
    await query.answer("✅ Database fallback mode ENABLED!" if is_en else "🛑 Strict API-only mode ENABLED!", show_alert=True)

    text, btn = await format_mode_dashboard()
    try:
        await query.message.edit_text(text, reply_markup=btn)
    except Exception:
        pass


@nexichat.on_message(filters.command(["ask", "ai", "gemini", "gpt", "chatgpt"]))
async def ask_ai_command(client: Client, message: Message):
    """Ask AI any question directly via command with animated typing effect."""
    if len(message.command) < 2 and not (message.reply_to_message and (message.reply_to_message.text or message.reply_to_message.caption)):
        return await message.reply_text(
            "💡 **Usage:** `/ask <your question>` or reply to a message with `/ask`\n\n"
            "**Example:** `/ask who is cm of bihar`\n"
            "**Example:** `/ask how day is long`"
        )

    query = " ".join(message.command[1:]) if len(message.command) > 1 else (message.reply_to_message.text or message.reply_to_message.caption)
    user_name = message.from_user.first_name if message.from_user else "Friend"
    user_id = message.from_user.id if message.from_user else None

    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    status_msg = await message.reply_text("✍️ **ᴛʏᴘɪɴɢ...** 🌸", quote=True)

    response = await generate_conversational_response(query, user_name, is_question_mode=True, client=client, user_id=user_id)

    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
        await status_msg.edit_text("💭 **sᴏᴄʜ ʀᴀʜɪ ʜᴏᴏɴ...** ✨")
        await asyncio.sleep(0.5)
        await status_msg.edit_text(response)
    except Exception:
        try:
            await status_msg.edit_text(response)
        except Exception:
            await message.reply_text(response, quote=True)


@nexichat.on_message(filters.command(["love", "crush"]))
async def love_command(client: Client, message: Message):
    """Calculate love compatibility percentage with typing animation."""
    if len(message.command) < 3:
        return await message.reply_text(
            "❤️ **Usage:** `/love <Name1> <Name2>`\n\n"
            "**Example:** `/love Rahul Anshika`",
            quote=True
        )

    name1 = message.command[1]
    name2 = message.command[2]

    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    status_msg = await message.reply_text("❤️ **ᴄᴀʟᴄᴜʟᴀᴛɪɴɢ ʟᴏᴠᴇ...** 🔮", quote=True)
    await asyncio.sleep(0.7)
    result = calculate_love(name1, name2)
    try:
        await status_msg.edit_text(result)
    except Exception:
        await message.reply_text(result, quote=True)


@nexichat.on_message(filters.command(["shayri", "shayari"]))
async def shayari_command(client: Client, message: Message):
    """Get a random poetic shayari with typing animation."""
    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    status_msg = await message.reply_text("✍️ **ᴛʏᴘɪɴɢ sʜᴀʏᴀʀɪ...** 🌸", quote=True)
    await asyncio.sleep(0.6)
    shayari = get_random_shayari()
    try:
        await status_msg.edit_text(shayari)
    except Exception:
        await message.reply_text(shayari, quote=True)


@nexichat.on_message(filters.command(["joke", "jokes"]))
async def joke_command(client: Client, message: Message):
    """Get a random funny joke with typing animation."""
    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    status_msg = await message.reply_text("✍️ **ᴛʏᴘɪɴɢ ᴊᴏᴋᴇ...** 😂", quote=True)
    await asyncio.sleep(0.6)
    joke = get_random_joke()
    try:
        await status_msg.edit_text(joke)
    except Exception:
        await message.reply_text(joke, quote=True)



@nexichat.on_message(filters.command(["draw", "imagine", "art", "gen"]))
async def draw_command(client: Client, message: Message):
    """Generate high-quality AI image from prompt."""
    if len(message.command) < 2 and not (message.reply_to_message and (message.reply_to_message.text or message.reply_to_message.caption)):
        return await message.reply_text(
            "🎨 **Usage:** `/draw <your prompt>`\n\n"
            "**Example:** `/draw cute anime girl with flowers`\n"
            "**Example:** `/draw cyberpunk lord shiva 4k`"
        )

    prompt = " ".join(message.command[1:]) if len(message.command) > 1 else (message.reply_to_message.text or message.reply_to_message.caption)

    try:
        await client.send_chat_action(message.chat.id, ChatAction.UPLOAD_PHOTO)
    except Exception:
        pass
    status_msg = await message.reply_text("🎨 **ɢᴇɴᴇʀᴀᴛɪɴɢ ʏᴏᴜʀ ᴀɪ ᴀʀᴛ...** ✨\n*Please wait 5-10 seconds...* ⏳")

    img_path = await asyncio.to_thread(generate_ai_image, prompt)
    if not img_path or not os.path.exists(img_path):
        return await status_msg.edit_text("❌ Image generate nahi ho payi ji, please dusra prompt try karein!")

    try:
        await message.reply_photo(
            photo=img_path,
            caption=(
                f"🎨 **ᴀɪ ɢᴇɴᴇʀᴀᴛᴇᴅ ᴀʀᴛ**\n\n"
                f"• **ᴘʀᴏᴍᴘᴛ:** `{prompt}`\n"
                f"• **ɢᴇɴᴇʀᴀᴛᴇᴅ ʙʏ:** {client.me.mention if client.me else 'VIP AI'}\n"
                f"• **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns) 👑"
            )
        )
        await status_msg.delete()
    except Exception as e:
        logger.error(f"Failed to send drawn photo: {e}")
        await status_msg.edit_text("❌ Photo upload nahi ho saki ji!")
    finally:
        if img_path and os.path.exists(img_path):
            try:
                os.remove(img_path)
            except Exception:
                pass


@nexichat.on_message(filters.command(["voice", "tts", "speak"]))
async def voice_command(client: Client, message: Message):
    """Generate a sweet girl voice note (.mp3) from text."""
    if len(message.command) < 2 and not (message.reply_to_message and (message.reply_to_message.text or message.reply_to_message.caption)):
        return await message.reply_text(
            "🎤 **Usage:** `/voice <your text>` or reply to a message with `/voice`\n\n"
            "**Example:** `/voice Namaste ji, kaise ho aap?`"
        )

    text = " ".join(message.command[1:]) if len(message.command) > 1 else (message.reply_to_message.text or message.reply_to_message.caption)
    try:
        await client.send_chat_action(message.chat.id, ChatAction.RECORD_AUDIO)
    except Exception:
        pass
    status_msg = await message.reply_text("🎤 **ʀᴇᴄᴏʀᴅɪɴɢ ᴠᴏɪᴄᴇ ɴᴏᴛᴇ...** 🌸")

    voice_path = await asyncio.to_thread(generate_voice_file, text)
    if not voice_path or not os.path.exists(voice_path):
        return await status_msg.edit_text("❌ Voice note generate nahi ho paya ji, please thodi der baad try karein!")

    try:
        await message.reply_voice(
            voice=voice_path,
            caption=f"🎤 *Anshika Voice Note* 🌸",
        )
        await status_msg.delete()
    except Exception as e:
        logger.error(f"Failed to send voice note: {e}")
        await status_msg.edit_text("❌ Voice note send nahi ho saka ji!")
    finally:
        if voice_path and os.path.exists(voice_path):
            try:
                os.remove(voice_path)
            except Exception:
                pass


@nexichat.on_message(filters.command(["setname", "nickname", "myname"]))
async def setname_command(client: Client, message: Message):
    """Set custom nickname so the bot addresses the user by this name."""
    if len(message.command) < 2:
        return await message.reply_text(
            "🏷️ **Usage:** `/setname <your nickname>`\n\n"
            "**Example:** `/setname Vicky`"
        )

    if not message.from_user:
        return await message.reply_text("❌ **Only personal users can set a nickname.**")

    new_name = " ".join(message.command[1:]).strip()
    await save_user_nickname(message.from_user.id, new_name)
    await message.reply_text(f"🌸 **Maine yaad kar liya ji!** 🥰\nAb se main aapko **{new_name}** bulaungi! ✨")


async def mark_as_read(client: Client, message: Message):
    """Mark incoming message as read so the sender sees double tick (seen ✓✓)."""
    try:
        if client.me and not getattr(client.me, "is_bot", False):
            await client.read_chat_history(message.chat.id, max_id=message.id)
    except Exception as e:
        logger.debug(f"read_chat_history notice: {e}")


async def send_natural_chat_reply(client: Client, message: Message, response_text: str):
    """
    Sends conversational reply with natural human girl timing:
    - 2.0s to 3.5s realistic reading pause
    - Marks message as read (Seen -> Double Tick ✓✓)
    - 4.0s to 8.5s active typing indicator ('typing...')
    - Eliminates robotic instantaneous machine-speed replies!
    """
    chat_id = message.chat.id
    try:
        # 1. Realistic human reading pause before opening message
        await asyncio.sleep(random.uniform(2.0, 3.5))

        # 2. Mark as read (Seen -> Double Tick ✓✓) so sender sees it was opened
        await mark_as_read(client, message)

        # 3. Dynamic typing indicator scaled by length (4.0s to 8.5s)
        typing_duration = min(max(len(response_text) * 0.18, 4.0), 8.5)
        elapsed = 0.0
        while elapsed < typing_duration:
            try:
                await client.send_chat_action(chat_id, ChatAction.TYPING)
            except Exception:
                pass
            chunk = min(2.5, typing_duration - elapsed)
            await asyncio.sleep(chunk)
            elapsed += chunk

        await message.reply_text(response_text, quote=True)
    except Exception as e:
        logger.debug(f"Failed to send natural chatbot reply: {e}")


# Automatic conversational listener for ALL media types
@nexichat.on_message(
    (filters.incoming & (filters.group | filters.private)),
    group=2
)
async def auto_chatbot_listener(client: Client, message: Message):
    """
    Conversational girl listener:
    - Replies in private chats automatically.
    - Replies in groups when chatbot is enabled!
    - Handles text, stickers (with sticker), voice notes, photos, videos, GIFs!
    - Strict anti-abuse refusal without using bad words.
    - Q&A Memory learning so it remembers answers.
    - Anti-flood spam protection.
    """
    global _message_counts, _blocklist

    if not message.from_user:
        return

    # 1. Strictly ignore any bot messages
    if message.from_user.is_bot:
        return

    # 2. Ignore messages sent via inline bots
    if getattr(message, "via_bot", None):
        return

    # 3. Ignore own messages
    if client.me and message.from_user.id == client.me.id:
        return

    # 4. Ignore cloned bots or userbots running on this system
    try:
        from nexichat.modules.clone import CLONES, USER_CLONES
        if message.from_user.id in CLONES or message.from_user.id in USER_CLONES:
            return
    except Exception:
        pass

    # 5. In groups: if message was a reply to another bot (and not to our bot), do not reply
    if message.chat.type in [ChatType.GROUP, ChatType.SUPERGROUP]:
        if (
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.is_bot
            and client.me
            and message.reply_to_message.from_user.id != client.me.id
        ):
            return

    # Ignore animated dice and game triggers so games module processes them
    if message.dice:
        return

    # Ignore bot commands so commands are handled by their own handlers
    raw_text = message.text or message.caption or ""
    if raw_text.startswith(("/", "!", ".")) or raw_text.lower().strip() in ["dice", "roll", "dart", "basket", "football", "slot", "bowling"]:
        return

    user_id = message.from_user.id
    chat_id = message.chat.id
    current_time = datetime.now()

    # Track served entities & log to Telegram DB
    if message.chat.type == ChatType.PRIVATE:
        await add_served_user(user_id, client=client, user=message.from_user)
    else:
        await add_served_chat(chat_id, client=client, chat=message.chat)

    # Clean expired blocks and stale message counts per (chat_id, user_id)
    flood_key = (chat_id, user_id)
    _blocklist = {k: t for k, t in _blocklist.items() if t > current_time}
    if len(_message_counts) > 200:
        _message_counts = {
            k: data for k, data in _message_counts.items()
            if (current_time - data["last_time"]).total_seconds() < 20
        }
    if flood_key in _blocklist:
        return

    # Anti-spam flood check: Max 15 in private chats, 7 in groups per 10s
    flood_threshold = 15 if message.chat.type == ChatType.PRIVATE else 7
    if flood_key not in _message_counts:
        _message_counts[flood_key] = {"count": 1, "last_time": current_time}
    else:
        diff = (current_time - _message_counts[flood_key]["last_time"]).total_seconds()
        if diff <= 10:
            _message_counts[flood_key]["count"] += 1
        else:
            _message_counts[flood_key] = {"count": 1, "last_time": current_time}

        if _message_counts[flood_key]["count"] >= flood_threshold:
            _blocklist[flood_key] = current_time + timedelta(seconds=8)
            _message_counts.pop(flood_key, None)
            await message.reply_text(
                f"⚠️ Arey {message.from_user.mention}! Thoda sa aaram se na please! 🙈\n"
                "Anshika thak jayegi! Thoda ruk ke baat karo na! 🌸✨",
                quote=True
            )
            return

    # Check if chatbot is enabled for this chat
    if not await is_chatbot_enabled(chat_id):
        return

    saved_name = await get_user_nickname(user_id)
    user_name = saved_name or message.from_user.first_name or "Friend"
    bot_me = client.me or (await client.get_me())
    bot_id = bot_me.id
    bot_username = (bot_me.username or "").lower()

    # In groups:
    # 1. If replied to bot or mentioned bot -> 100% reply
    # 2. If general group message and chatbot is ON -> reply!
    is_private = message.chat.type == ChatType.PRIVATE
    is_reply_to_bot = (
        message.reply_to_message
        and message.reply_to_message.from_user
        and message.reply_to_message.from_user.id == bot_id
    )
    is_mentioned = bot_username and (f"@{bot_username}" in raw_text.lower())

    # Passive self-learning for human-to-human conversations in groups
    if not is_private and message.reply_to_message and message.reply_to_message.from_user:
        replied_u = message.reply_to_message.from_user
        if not replied_u.is_bot and replied_u.id != bot_id and replied_u.id != user_id:
            prompt_t = (message.reply_to_message.text or "").strip()
            reply_t = (message.text or "").strip()
            if prompt_t and reply_t and 2 <= len(prompt_t) <= 200 and 2 <= len(reply_t) <= 300:
                if (
                    not prompt_t.startswith(("/", "!", "."))
                    and not reply_t.startswith(("/", "!", "."))
                    and not is_abusive(prompt_t)
                    and not is_abusive(reply_t)
                    and not re.search(r"(https?://|t\.me/|@\w+)", prompt_t + " " + reply_t, re.IGNORECASE)
                ):
                    asyncio.create_task(save_chat_reply(prompt_t, "text", reply_t, client=client))
            if not is_mentioned:
                return


    # ========================================================
    # 1. HANDLE STICKERS (Sticker ka reply sticker se, per-bot file_id scope)
    # ========================================================
    if message.sticker:
        reply_stk = get_random_sticker(fallback=message.sticker.file_id, bot_id=bot_id, exclude_file_id=message.sticker.file_id)
        await save_sticker(message.sticker.file_id, client=client, bot_id=bot_id)
        await asyncio.sleep(random.uniform(2.0, 3.5))
        await mark_as_read(client, message)
        if reply_stk:
            try:
                await client.send_chat_action(chat_id, ChatAction.CHOOSE_STICKER)
                await asyncio.sleep(random.uniform(2.0, 3.5))
                await message.reply_sticker(reply_stk, quote=True)
                return
            except Exception:
                try:
                    await message.copy(chat_id, reply_to_message_id=message.id)
                    return
                except Exception:
                    pass
        await send_natural_chat_reply(client, message, "Hehe kitna cute sticker hai na ji!")
        return

    # ========================================================
    # 2. HANDLE VOICE NOTES & AUDIO (Reply with Text Message)
    # ========================================================
    if message.voice or message.audio:
        await send_natural_chat_reply(client, message, get_voice_reply())
        return

    # ========================================================
    # 3. HANDLE PHOTOS
    # ========================================================
    if message.photo:
        if message.caption and len(message.caption.strip()) > 1:
            caption_reply = await generate_conversational_response(message.caption.strip(), user_name, is_question_mode=True, client=client, user_id=user_id)
            await send_natural_chat_reply(client, message, caption_reply)
        else:
            await send_natural_chat_reply(client, message, get_photo_reply())
        return

    # ========================================================
    # 4. HANDLE VIDEOS
    # ========================================================
    if message.video:
        await send_natural_chat_reply(client, message, get_video_reply())
        return

    # ========================================================
    # 5. HANDLE ANIMATIONS / GIFS
    # ========================================================
    if message.animation:
        await send_natural_chat_reply(client, message, get_animation_reply())
        return

    # ========================================================
    # 6. HANDLE TEXT MESSAGES
    # ========================================================
    if not message.text:
        return

    clean_text = message.text
    if bot_username:
        clean_text = clean_text.replace(f"@{bot_username}", "").strip()

    if not clean_text:
        clean_text = "hello"

    # Auto-learn user nickname if user introduces themselves
    name_match = re.search(r"(?:mera naam|my name is|call me)\s+([a-zA-Z\u0900-\u097F]+)", clean_text, re.IGNORECASE)
    if name_match:
        extracted = name_match.group(1).strip()
        if 2 <= len(extracted) <= 20 and not is_abusive(extracted):
            await save_user_nickname(user_id, extracted)
            user_name = extracted.title()

    # Anti-abuse check
    if is_abusive(clean_text):
        await send_natural_chat_reply(client, message, get_abuse_refusal())
        return

    # Generate girl-style AI conversational response with vivid user memory
    try:
        response_text = await generate_conversational_response(clean_text, user_name, client=client, user_id=user_id)
        if response_text:
            await send_natural_chat_reply(client, message, response_text)
        else:
            await send_natural_chat_reply(client, message, "Hii! Kahiye kya chal raha hai apka? 🌸")
    except Exception as e:
        logger.error(f"Error generating conversational reply: {e}", exc_info=True)
        try:
            await send_natural_chat_reply(client, message, "Hii! Aur sunao kaise ho ap? 🌸")
        except Exception:
            pass

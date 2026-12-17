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
  Ye file Help Menu aur Inline Buttons ke Clicks (Callback Queries) handle karti hai.
  Jab user menu me button dabata hai (jaise [AI Chat], [Reactions], [Games],
  [Group & Welcome], [Owner & Admin]), ye file message ko edit karke 
  us category ki help text dikhati hai.
================================================================================
"""

from pyrogram import Client
try:
    from pyrogram import ContinuePropagation
except ImportError:
    class ContinuePropagation(Exception):
        pass
from pyrogram.enums import ChatType, ChatMemberStatus
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.core.tg_compat import escape_md, is_group_chat, safe_edit_text
from nexichat.database.chatbot import (
    set_chatbot_enabled,
    is_chatbot_enabled,
    set_db_fallback_enabled,
    is_db_fallback_enabled,
    set_chatbot_mode,
    get_chatbot_mode,
    format_mode_dashboard,
    format_api_usage_dashboard,
)
from nexichat.modules.helpers import (
    ABOUT_BTN,
    ABOUT_READ,
    ADMIN_READ,
    CHATBOT_BACK,
    CHATBOT_READ,
    AI_CHATBOT_READ,
    DEV_OP,
    get_start_buttons,
    HELP_BTN,
    HELP_READ,
    HELP_GAMES_READ,
    HELP_GROUP_READ,
    TOOLS_DATA_READ,
)


async def _safe_edit(query: CallbackQuery, text: str, reply_markup: InlineKeyboardMarkup = None):
    """Safely edits the message (adapting to Kurigram/Pyrogram and photo captions)."""
    await safe_edit_text(
        query.message,
        text,
        reply_markup=reply_markup,
        disable_web_page_preview=True,
        fallback_message=query.message,
    )


async def _safe_answer(query: CallbackQuery, text: str = "", show_alert: bool = False):
    try:
        if text:
            await query.answer(text, show_alert=show_alert)
        else:
            await query.answer()
    except Exception:
        pass


HANDLED_QUERIES = {
    "HELP", "CLOSE", "BACK", "SBACK", "ABOUT", "ADMINS",
    "HELP_GAMES", "HELP_GROUP", "TOOLS_DATA", "BACK_HELP",
    "CHATBOT_BACK", "CHATBOT_CMD", "AI_CHATBOT_CMD",
    "cb_enable_chatbot", "cb_disable_chatbot",
    "cb_mode_auto", "cb_mode_database", "cb_mode_api",
    "cb_dbmode_enable", "cb_dbmode_disable",
    "cb_refresh_api_usage", "soon"
}

_DEFERRED_ANSWER_QUERIES = {
    "soon",
    "cb_refresh_api_usage",
    "cb_enable_chatbot",
    "cb_disable_chatbot",
    "cb_mode_auto",
    "cb_mode_database",
    "cb_mode_api",
    "cb_dbmode_enable",
    "cb_dbmode_disable",
}


@nexichat.on_callback_query()
async def cb_handler(client: Client, query: CallbackQuery):
    data = query.data
    if not query.message:
        if data in HANDLED_QUERIES:
            await _safe_answer(query, "This menu is unavailable here.", show_alert=True)
        return

    if data not in HANDLED_QUERIES:
        if hasattr(query, "continue_propagation"):
            try:
                query.continue_propagation()
            except ContinuePropagation:
                raise
            except Exception:
                pass
        return

    if data not in _DEFERRED_ANSWER_QUERIES:
        await _safe_answer(query)

    if data == "HELP":
        await _safe_edit(query, text=HELP_READ, reply_markup=InlineKeyboardMarkup(HELP_BTN))
    elif data == "CLOSE":
        try:
            await query.message.delete()
        except Exception:
            pass
    elif data in ["BACK", "SBACK"]:
        first_name = escape_md(query.from_user.first_name) if (query.from_user and query.from_user.first_name) else "Friend"
        back_text = (
            f"🌸 **ᴀɴsʜɪᴋᴀ ᴀɪ ᴄʜᴀᴛʙᴏᴛ**\n"
            f"ᴠ2.0\n\n"
            f"ʜᴇʏ {first_name} 👋\n\n"
            f"ɪ ᴀᴍ ᴀɴsʜɪᴋᴀ, ᴀ ʜɪɢʜ-ᴘᴇʀғᴏʀᴍᴀɴᴄᴇ ᴀɪ ᴄʜᴀᴛʙᴏᴛ ᴅᴇsɪɢɴᴇᴅ ᴛᴏ ᴄʜᴀᴛ, ʀᴇᴀᴄᴛ ᴀɴᴅ ᴇɴᴛᴇʀᴛᴀɪɴ ʏᴏᴜʀ ɢʀᴏᴜᴘs:\n\n"
            f"• 🌸 **sᴡᴇᴇᴛ ɪɴᴅɪᴀɴ ɢɪʀʟ ᴄʜᴀᴛ** (ᴛᴇxᴛ, sᴛɪᴄᴋᴇʀs, ᴍᴇᴅɪᴀ)\n"
            f"• ⚡ **ᴀᴜᴛᴏ-ʀᴇᴀᴄᴛɪᴏɴs** (ɢʀᴏᴜᴘs & ᴄʜᴀɴɴᴇʟs)\n"
            f"• 🧠 **ᴘᴇʀsɪsᴛᴇɴᴛ ᴅᴍ ᴍᴇᴍᴏʀʏ ʀᴇᴄᴀʟʟ**\n"
            f"• 🎮 **ғᴜɴ ɢᴀᴍᴇs, ʟᴏᴠᴇ ᴛᴇsᴛs & sʜᴀʏᴀʀɪs**\n"
            f"• 👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns)\n\n"
            f"ᴊᴜsᴛ ᴀᴅᴅ ᴍᴇ ᴛᴏ ʏᴏᴜʀ ɢʀᴏᴜᴘ ᴀɴᴅ ɢʀᴀɴᴛ ᴀᴅᴍɪɴ ᴘᴇʀᴍɪssɪᴏɴs!"
        )
        bot_uname = getattr(client, "username", None) or (client.me.username if getattr(client, "me", None) else None)
        await _safe_edit(query, text=back_text, reply_markup=InlineKeyboardMarkup(get_start_buttons(bot_uname)))
    elif data == "ABOUT":
        await _safe_edit(query, text=ABOUT_READ, reply_markup=InlineKeyboardMarkup(ABOUT_BTN))
    elif data == "ADMINS":
        await _safe_edit(query, text=ADMIN_READ, reply_markup=InlineKeyboardMarkup(CHATBOT_BACK))
    elif data == "HELP_GAMES":
        await _safe_edit(query, text=HELP_GAMES_READ, reply_markup=InlineKeyboardMarkup(CHATBOT_BACK))
    elif data == "HELP_GROUP":
        await _safe_edit(query, text=HELP_GROUP_READ, reply_markup=InlineKeyboardMarkup(CHATBOT_BACK))
    elif data == "TOOLS_DATA":
        await _safe_edit(query, text=TOOLS_DATA_READ, reply_markup=InlineKeyboardMarkup(CHATBOT_BACK))
    elif data == "BACK_HELP" or data == "CHATBOT_BACK":
        await _safe_edit(query, text=HELP_READ, reply_markup=InlineKeyboardMarkup(HELP_BTN))
    elif data == "CHATBOT_CMD":
        await _safe_edit(query, text=CHATBOT_READ, reply_markup=InlineKeyboardMarkup(CHATBOT_BACK))
    elif data == "AI_CHATBOT_CMD":
        await _safe_edit(query, text=AI_CHATBOT_READ, reply_markup=InlineKeyboardMarkup(CHATBOT_BACK))
    elif data in ["cb_enable_chatbot", "cb_disable_chatbot"]:
        chat_id = query.message.chat.id
        if is_group_chat(query.message.chat):
            user_id = query.from_user.id if query.from_user else 0
            if user_id not in SUDOERS and user_id != int(OWNER_ID):
                try:
                    member = await client.get_chat_member(chat_id, user_id)
                    if member.status not in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                        return await _safe_answer(query, "❌ Only admins can toggle chatbot settings!", show_alert=True)
                except Exception:
                    return await _safe_answer(query, "❌ Admin verification failed.", show_alert=True)

        is_en = (data == "cb_enable_chatbot")
        await set_chatbot_enabled(chat_id, is_en)
        await _safe_answer(query, "Chatbot enabled! 🌸" if is_en else "Chatbot disabled! 😴", show_alert=False)

        status_icon = "🟢 **ᴇɴᴀʙʟᴇᴅ**" if is_en else "🔴 **ᴅɪsᴀʙʟᴇᴅ**"
        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🟢 ᴇɴᴀʙʟᴇ", callback_data="cb_enable_chatbot"),
                InlineKeyboardButton("🔴 ᴅɪsᴀʙʟᴇ", callback_data="cb_disable_chatbot"),
            ],
            [
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")
            ]
        ])
        chat_label = escape_md(query.message.chat.title or query.message.chat.first_name or "This Chat")
        text = (
            f"🤖 **ᴀɪ ᴄʜᴀᴛʙᴏᴛ sᴇᴛᴛɪɴɢs**\n\n"
            f"✦ **ᴄʜᴀᴛ:** {chat_label}\n"
            f"✦ **sᴛᴀᴛᴜs:** {status_icon}\n"
            f"✦ **ᴘᴇʀsᴏɴᴀ:** sᴡᴇᴇᴛ ɪɴᴅɪᴀɴ ɢɪʀʟ (ᴀɴsʜɪᴋᴀ) 🌸\n\n"
            f"ᴡʜᴇɴ ᴇɴᴀʙʟᴇᴅ, ɪ ᴡɪʟʟ ʀᴇᴘʟʏ ᴛᴏ ᴍᴇssᴀɢᴇs, ǫᴜᴇsᴛɪᴏɴs, sᴛɪᴄᴋᴇʀs ᴀɴᴅ ᴍᴇᴅɪᴀ!\n\n"
            f"**ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
            f"• `/chatbot on` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏɴ\n"
            f"• `/chatbot off` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏғғ\n"
            f"• `/ask &lt;query&gt;` - ᴀsᴋ ᴀɴʏ ᴀɪ ǫᴜᴇsᴛɪᴏɴ\n"
            f"• `/love &lt;name1&gt; &lt;name2&gt;` - ʟᴏᴠᴇ ᴄᴀʟᴄᴜʟᴀᴛᴏʀ\n"
            f"• `/shayri` - ᴘᴏᴇᴛɪᴄ sʜᴀʏᴀʀɪs\n"
            f"• `/joke` - ғᴜɴɴʏ ᴊᴏᴋᴇs"
        )
        await _safe_edit(query, text, reply_markup=btn)

    elif data in ["cb_mode_auto", "cb_mode_database", "cb_mode_api"]:
        user_id = query.from_user.id if query.from_user else 0
        if user_id not in SUDOERS and user_id != int(OWNER_ID):
            return await _safe_answer(query, "❌ Only Creator/Sudoers can change reply mode!", show_alert=True)

        mode_map = {
            "cb_mode_auto": "auto",
            "cb_mode_database": "database",
            "cb_mode_api": "api"
        }
        target_mode = mode_map[data]
        await set_chatbot_mode(target_mode)
        await _safe_answer(query, f"✅ Switched to {target_mode.upper()} mode!", show_alert=True)

        text, btn = await format_mode_dashboard()
        await _safe_edit(query, text, reply_markup=btn)

    elif data in ["cb_dbmode_enable", "cb_dbmode_disable"]:
        user_id = query.from_user.id if query.from_user else 0
        if user_id not in SUDOERS and user_id != int(OWNER_ID):
            return await _safe_answer(query, "❌ Only Creator/Sudoers can change this!", show_alert=True)

        is_en = (data == "cb_dbmode_enable")
        await set_chatbot_mode("auto" if is_en else "api")
        await _safe_answer(query, "✅ Database fallback mode ENABLED!" if is_en else "🛑 Strict API-only mode ENABLED!", show_alert=True)

        text, btn = await format_mode_dashboard()
        await _safe_edit(query, text, reply_markup=btn)

    elif data == "cb_refresh_api_usage":
        user_id = query.from_user.id if query.from_user else 0
        if user_id not in SUDOERS and user_id != int(OWNER_ID):
            return await _safe_answer(query, "❌ Only Creator/Sudoers can view this dashboard!", show_alert=True)
        await _safe_answer(query, "🔄 Live re-testing all AI APIs...", show_alert=False)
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
        await _safe_edit(query, dashboard_text, reply_markup=btn)

    elif data == "soon":
        await _safe_answer(query, "🚀 This feature is coming soon in the next update! Stay tuned! 🌸", show_alert=True)
    else:
        query.continue_propagation()

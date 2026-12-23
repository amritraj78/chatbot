import asyncio
import time
from pyrogram import Client, filters
try:
    from pyrogram import ContinuePropagation
except ImportError:
    class ContinuePropagation(Exception):
        pass
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

from config import OWNER_ID
from nexichat import SUDOERS
from nexichat.ai.chat_flow import build_api_usage_markup, build_chatbot_settings_payload
from nexichat.utils.tg_compat import (
    safe_answer_callback,
    clean_handle,
    escape_md,
    is_callback_admin_cached,
    is_group_chat,
    safe_edit_text,
    safe_get_me,
)
from nexichat.mplugin.helpers import is_owner
from nexichat.database.chatbot import (
    set_chatbot_enabled,
    set_chatbot_mode,
    format_mode_dashboard,
    format_api_usage_dashboard,
)
from nexichat.mplugin.helpers import (
    ABOUT_BTN,
    ABOUT_READ,
    ADMIN_READ,
    CHATBOT_BACK,
    CHATBOT_READ,
    AI_CHATBOT_READ,
    get_start_buttons,
    HELP_BTN,
    HELP_READ,
    HELP_GAMES_READ,
    HELP_GROUP_READ,
    TOOLS_DATA_READ,
)


async def _safe_edit(query: CallbackQuery, text: str, reply_markup: InlineKeyboardMarkup = None):
    """Safely edits the message via Kurigram-compatible helper."""
    await safe_edit_text(
        query.message,
        text,
        reply_markup=reply_markup,
        disable_web_page_preview=True,
        fallback_message=query.message,
    )


HANDLED_QUERIES = {
    "HELP", "CLOSE", "checkin_toggle", "BACK", "SBACK", "ABOUT", "ADMINS",
    "HELP_GAMES", "HELP_GROUP", "TOOLS_DATA", "BACK_HELP",
    "CHATBOT_BACK", "CHATBOT_CMD", "AI_CHATBOT_CMD",
    "cb_enable_chatbot", "cb_disable_chatbot",
    "cb_mode_auto", "cb_mode_database", "cb_mode_api",
    "cb_dbmode_enable", "cb_dbmode_disable",
    "cb_refresh_api_usage", "soon",
}

_API_REFRESH_COOLDOWN: dict = {}
_API_REFRESH_TTL_S = 15.0

_DEFERRED_ANSWER_QUERIES = {
    "soon", "cb_refresh_api_usage",
    "cb_enable_chatbot", "cb_disable_chatbot",
    "cb_mode_auto", "cb_mode_database", "cb_mode_api",
    "cb_dbmode_enable", "cb_dbmode_disable",
}


@Client.on_callback_query()
async def cb_handler(client: Client, query: CallbackQuery):
    data = query.data
    if not query.message:
        if data in HANDLED_QUERIES:
            try:
                await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
            except Exception:
                pass
            return
        if hasattr(query, "continue_propagation"):
            try:
                query.continue_propagation()
            except ContinuePropagation:
                raise
            except Exception:
                pass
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
        try:
            await safe_answer_callback(query)
        except Exception:
            pass

    if data == "HELP":
        await _safe_edit(query, text=HELP_READ, reply_markup=InlineKeyboardMarkup(HELP_BTN))
    elif data == "checkin_toggle":
        from nexichat.database.cold_store import get_checkin_pref, set_checkin_enabled

        uid = query.from_user.id if query.from_user else 0
        if uid:
            curr = bool(get_checkin_pref(uid).get("enabled", True))
            new_state = not curr
            set_checkin_enabled(uid, new_state)
            status_str = "🟢 **ON (Smart Human Follow-ups Active)**" if new_state else "🔴 **OFF**"
            btn_txt = "🔕 Turn OFF Check-ins" if new_state else "🔔 Turn ON Check-ins"
            markup = InlineKeyboardMarkup([
                [InlineKeyboardButton(btn_txt, callback_data="checkin_toggle")],
                [InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")],
            ])
            await _safe_edit(
                query,
                text=(
                    f"🔔 **ᴘʀᴏᴀᴄᴛɪᴠᴇ sᴍᴀʀᴛ ᴄʜᴇᴄᴋ-ɪɴs**\n\n"
                    f"• **sᴛᴀᴛᴜs:** {status_str}\n"
                    f"• **ʟɪᴍɪᴛ:** Max 1 natural DM check-in per 24h (zero spam)\n\n"
                    f"⚙️ `/checkin on` | `/checkin off`"
                ),
                reply_markup=markup,
            )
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
        me = await safe_get_me(client)
        bot_uname = clean_handle(getattr(me, "username", None) or getattr(client, "username", None))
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
        if not getattr(query.message, "chat", None):
            return await safe_answer_callback(query, "Chat context unavailable.", show_alert=True)
        chat_id = query.message.chat.id
        user_id = query.from_user.id if query.from_user else 0
        me = await safe_get_me(client)
        bot_id = getattr(me, "id", None)
        is_privileged = await is_owner(bot_id, user_id)

        if is_group_chat(query.message.chat) and not is_privileged:
            if not await is_callback_admin_cached(
                client, query, sudoers=SUDOERS, owner_id=OWNER_ID, owner_check=is_owner, ttl_s=120.0
            ):
                return await safe_answer_callback(query, "❌ Only admins can toggle chatbot settings!", show_alert=True)

        is_en = (data == "cb_enable_chatbot")
        await set_chatbot_enabled(chat_id, is_en, bot_id=bot_id)
        try:
            await safe_answer_callback(query, "Chatbot enabled! 🌸" if is_en else "Chatbot disabled! 😴", show_alert=False)
        except Exception:
            pass

        chat_title = escape_md(query.message.chat.title or query.message.chat.first_name or "This Chat")
        text, btn = build_chatbot_settings_payload(
            chat_title,
            is_en,
            button_cls=InlineKeyboardButton,
            markup_cls=InlineKeyboardMarkup,
        )
        await safe_edit_text(query.message, text, reply_markup=btn)

    elif data in ["cb_mode_auto", "cb_mode_database", "cb_mode_api"]:
        user_id = query.from_user.id if query.from_user else 0
        if user_id not in SUDOERS and user_id != int(OWNER_ID):
            return await safe_answer_callback(query, "❌ Only Creator/Sudoers can change reply mode!", show_alert=True)

        mode_map = {
            "cb_mode_auto": "auto",
            "cb_mode_database": "database",
            "cb_mode_api": "api"
        }
        target_mode = mode_map[data]
        await set_chatbot_mode(target_mode)
        await safe_answer_callback(query, f"✅ Switched to {target_mode.upper()} mode!", show_alert=True)

        text, btn = await format_mode_dashboard()
        await safe_edit_text(query.message, text, reply_markup=btn, disable_web_page_preview=True)

    elif data in ["cb_dbmode_enable", "cb_dbmode_disable"]:
        user_id = query.from_user.id if query.from_user else 0
        if user_id not in SUDOERS and user_id != int(OWNER_ID):
            return await safe_answer_callback(query, "❌ Only Creator/Sudoers can change this!", show_alert=True)

        is_en = (data == "cb_dbmode_enable")
        await set_chatbot_mode("auto" if is_en else "api")
        await safe_answer_callback(query, "✅ Database fallback mode ENABLED!" if is_en else "🛑 Strict API-only mode ENABLED!", show_alert=True)

        text, btn = await format_mode_dashboard()
        await safe_edit_text(query.message, text, reply_markup=btn, disable_web_page_preview=True)

    elif data == "cb_refresh_api_usage":
        user_id = query.from_user.id if query.from_user else 0
        if user_id not in SUDOERS and user_id != int(OWNER_ID):
            return await safe_answer_callback(query, "❌ Only Creator/Sudoers can view this dashboard!", show_alert=True)
        _now = time.monotonic()
        if (_now - _API_REFRESH_COOLDOWN.get(user_id, 0.0)) < _API_REFRESH_TTL_S:
            return await safe_answer_callback(query, "⏳ Please wait a few seconds before re-testing AI APIs.", show_alert=False)
        if len(_API_REFRESH_COOLDOWN) > 200:
            _API_REFRESH_COOLDOWN.clear()
        _API_REFRESH_COOLDOWN[user_id] = _now
        await safe_answer_callback(query, "🔄 Live re-testing all AI APIs...", show_alert=False)
        try:
            dashboard_text = await asyncio.wait_for(format_api_usage_dashboard(live_check=True), timeout=15.0)
        except asyncio.TimeoutError:
            dashboard_text = await format_api_usage_dashboard(live_check=False)
        btn = build_api_usage_markup(button_cls=InlineKeyboardButton, markup_cls=InlineKeyboardMarkup)
        await safe_edit_text(query.message, dashboard_text, reply_markup=btn)

    elif data == "soon":
        await safe_answer_callback(query, "🚀 This feature is coming soon in the next update! Stay tuned! 🌸", show_alert=True)
    else:
        query.continue_propagation()


@Client.on_callback_query(filters.regex(r"^chat_fun_"))
async def chat_fun_replay_callback(client: Client, query: CallbackQuery):
    from nexichat.ai.engine import get_random_joke, get_random_shayari
    from nexichat.mplugin.chat.chatbot import _chat_fun_kb
    from nexichat.utils.tg_compat import safe_answer_callback, safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    parts = (getattr(query, "data", None) or "").split("_")
    kind = parts[2] if len(parts) >= 3 else "shayari"
    text = get_random_shayari() if kind == "shayari" else get_random_joke()
    await safe_answer_callback(query, "Fresh one! ✨", show_alert=False)
    await safe_edit_text(query.message, text, reply_markup=_chat_fun_kb(kind), fallback_message=query.message)

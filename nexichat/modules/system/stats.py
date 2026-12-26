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
from pyrogram.types import CallbackQuery, Message, InlineKeyboardButton, InlineKeyboardMarkup

from config import OWNER_ID, INSTAGRAM, SNAPCHAT, OWNER_USERNAME
from nexichat import _boot_, get_readable_time, nexichat, SUDOERS
from nexichat.utils.tg_compat import (
    clean_handle,
    escape_code,
    escape_md,
    get_msg_arg,
    is_userbot_me,
    safe_answer_callback,
    safe_edit_text,
    safe_get_me,
    safe_reply_text,
)
from nexichat.database.chats import count_served_chats, get_served_chats
from nexichat.database.users import count_served_users, get_served_users
_ORIG_GET_SERVED_USERS = get_served_users
_ORIG_GET_SERVED_CHATS = get_served_chats
_STATS_REFRESH_COOLDOWN: dict = {}
_STATS_REFRESH_TTL_S = 5.0


async def _get_main_stats_counts() -> tuple:
    users = (
        await count_served_users()
        if get_served_users is _ORIG_GET_SERVED_USERS
        else len(await get_served_users())
    )
    chats = (
        await count_served_chats()
        if get_served_chats is _ORIG_GET_SERVED_CHATS
        else len(await get_served_chats())
    )
    return users, chats
from nexichat.database.chatbot import (
    get_profile_vibe_data,
    get_user_nickname,
)

logger = logging.getLogger(__name__)


def _format_owner_api_usage(st: dict) -> str:
    """Format compact live AI quota block for Owner/Sudo /stats output in small-caps font."""
    nv_q = int(st.get("nvidia_quota", 0) or 0)
    nv_line = (
        f"• **ɴᴠɪᴅɪᴀ ᴀɪ:** `{st.get('nvidia_calls', 0)}`/`{nv_q}` (`{st.get('nvidia_used_pct', 0.0)}%` ᴜsᴇᴅ | `{st.get('nvidia_left_pct', 100.0)}%` ʟᴇғᴛ)\n"
        if nv_q > 0 else ""
    )
    cf_accts = int(st.get("cloudflare_accounts", 0) or 0)
    cf_q = int(st.get("cloudflare_quota", 0) or 0)
    cf_line = (
        f"• **ᴄʟᴏᴜᴅғʟᴀʀᴇ ᴀɪ:** `{st.get('cloudflare_calls', 0)}`/`{cf_q}` (`{st.get('cloudflare_used_pct', 0.0)}%` ᴜsᴇᴅ | `{st.get('cloudflare_left_pct', 100.0)}%` ʟᴇғᴛ)\n"
        if (cf_accts or st.get("cloudflare_calls")) else ""
    )
    tot_q = int(st.get("total_daily_quota", 0) or 0)
    pool_line = f"• **ᴛᴏᴛᴀʟ ᴅᴀɪʟʏ ǫᴜᴏᴛᴀ:** `{tot_q}` (`{st.get('total_left_pct', 100.0)}%` ʟᴇғᴛ)\n" if tot_q > 0 else ""
    return (
        f"\n\n📊 **ᴠɪᴘ ᴀɪ ᴀᴘɪ ᴜsᴀɢᴇ**\n"
        f"• **ɢʀᴏǫ ᴀɪ:** `{st['groq_calls']}`/`{st['groq_quota']}` ({st['groq_used_pct']}% ᴜsᴇᴅ | {st['groq_left_pct']}% ʟᴇғᴛ)\n"
        f"• **ɢᴇᴍɪɴɪ ᴀɪ:** `{st['gemini_calls']}`/`{st['gemini_quota']}` ({st['gemini_used_pct']}% ᴜsᴇᴅ | {st['gemini_left_pct']}% ʟᴇғᴛ)\n"
        f"{nv_line}{cf_line}{pool_line}"
        f"• **ᴛᴏᴛᴀʟ ǫᴜᴇʀɪᴇs:** `{st['total_calls']}` | **ᴅʙ ғᴀʟʟʙᴀᴄᴋ:** `{st['db_fallback_calls']}`"
    )


@nexichat.on_message(filters.command("stats"))
async def stats(cli: Client, message: Message):
    users, chats = await _get_main_stats_counts()

    api_info = ""
    user_id = message.from_user.id if message.from_user else 0
    if user_id in SUDOERS or user_id == int(OWNER_ID):
        try:
            from nexichat.database.chatbot import get_api_usage_stats
            api_info = _format_owner_api_usage(await get_api_usage_stats())
        except Exception:
            pass

    bot_obj = await safe_get_me(cli)
    is_ub = is_userbot_me(bot_obj)
    bot_title = escape_md(getattr(bot_obj, "first_name", None) or "VIP REACTION")
    markup = None if is_ub else _stats_inline_markup()
    await safe_reply_text(
        message,
        f"📊 **{bot_title} sᴛᴀᴛs**\n\n"
        f"• **ᴄʜᴀᴛs:** `{chats}`\n"
        f"• **ᴜsᴇʀs:** `{users}`{api_info}",
        reply_markup=markup,
    )


def _stats_inline_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 ʀᴇғʀᴇsʜ", callback_data="stats_refresh"),
            InlineKeyboardButton("📚 ʜᴇʟᴘ", callback_data="HELP"),
        ],
        [
            InlineKeyboardButton("✖️ ᴄʟᴏsᴇ", callback_data="CLOSE"),
        ],
    ])


@nexichat.on_callback_query(filters.regex(r"^stats_refresh$"))
async def stats_refresh_cb(cli: Client, query: CallbackQuery):
    _chat_id = getattr(getattr(query, "message", None), "chat", None)
    _chat_key = getattr(_chat_id, "id", 0) or 0
    _uid = getattr(getattr(query, "from_user", None), "id", 0) or 0
    _now = time.monotonic()
    _ckey = (_chat_key, _uid)
    _last = _STATS_REFRESH_COOLDOWN.get(_ckey, 0.0)
    if (_now - _last) < _STATS_REFRESH_TTL_S:
        return await safe_answer_callback(query, "⏳ Please wait a few seconds before refreshing again.")
    if len(_STATS_REFRESH_COOLDOWN) > 500:
        _STATS_REFRESH_COOLDOWN.pop(next(iter(_STATS_REFRESH_COOLDOWN)), None)
    _STATS_REFRESH_COOLDOWN[_ckey] = _now
    users, chats = await _get_main_stats_counts()
    api_info = ""
    user_id = query.from_user.id if query.from_user else 0
    if user_id in SUDOERS or user_id == int(OWNER_ID):
        try:
            from nexichat.database.chatbot import get_api_usage_stats
            api_info = _format_owner_api_usage(await get_api_usage_stats())
        except Exception:
            pass
    bot_obj = await safe_get_me(cli)
    bot_title = escape_md(getattr(bot_obj, "first_name", None) or "VIP REACTION")
    text = (
        f"📊 **{bot_title} sᴛᴀᴛs**\n\n"
        f"• **ᴄʜᴀᴛs:** `{chats}`\n"
        f"• **ᴜsᴇʀs:** `{users}`{api_info}"
    )
    if query.message:
        await safe_edit_text(query.message, text, reply_markup=_stats_inline_markup())
    await safe_answer_callback(query, "🔄 Stats refreshed!")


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
    arg_parts = (arg or "").strip().split()
    if arg_parts:
        from nexichat.utils.tg_compat import safe_get_user_cached
        target_token = arg_parts[0].strip()
        target_user = await safe_get_user_cached(client, target_token)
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

    if reply and getattr(reply, "forward_from", None):
        fwd_name = escape_md(reply.forward_from.first_name or "User")
        text += f"ᴛʜᴇ ғᴏʀᴡᴀʀᴅᴇᴅ ᴜsᴇʀ, {fwd_name}, ʜᴀs ᴀɴ ɪᴅ ᴏғ `{reply.forward_from.id}`\n\n"

    if reply and getattr(reply, "forward_from_chat", None):
        fwd_title = escape_md(reply.forward_from_chat.title or "Channel")
        text += f"ᴛʜᴇ ғᴏʀᴡᴀʀᴅᴇᴅ ᴄʜᴀɴɴᴇʟ, {fwd_title}, ʜᴀs ᴀɴ ɪᴅ ᴏғ `{reply.forward_from_chat.id}`\n\n"

    if reply and getattr(reply, "sender_chat", None):
        text += f"ɪᴅ ᴏғ ᴛʜᴇ ʀᴇᴘʟɪᴇᴅ ᴄʜᴀᴛ/ᴄʜᴀɴɴᴇʟ, ɪs `{reply.sender_chat.id}`"

    bot_obj = await safe_get_me(client)
    id_btn = None if is_userbot_me(bot_obj) else InlineKeyboardMarkup([[InlineKeyboardButton("✖️ ᴄʟᴏsᴇ", callback_data="CLOSE")]])
    await safe_reply_text(
        message,
        text,
        reply_markup=id_btn,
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
    is_sudo = user.id in SUDOERS
    role = "👑 ᴏᴡɴᴇʀ / ʙᴏss" if is_owner else ("🛡️ sᴜᴅᴏ ᴀᴅᴍɪɴ" if is_sudo else "💎 ᴠɪᴘ ᴍᴇᴍʙᴇʀ")

    nickname = await get_user_nickname(user.id)
    nick_str = f"• **ɴɪᴄᴋɴᴀᴍᴇ:** `{escape_code(nickname)}`\n" if nickname else ""

    vibe = await get_profile_vibe_data(user.id)
    vibe = vibe if isinstance(vibe, dict) else {}
    raw_topics = vibe.get("topics") or []
    topics_str = escape_code(", ".join(str(x) for x in raw_topics if x is not None) or "general")
    mood_str = escape_md(str(vibe.get("mood") or "neutral"))
    stage_label = escape_md(str(vibe.get("stage_label") or "New Friend"))
    vibe_line = f"• **ᴀɴsʜɪᴋᴀ ᴠɪʙᴇ:** {stage_label} (`{topics_str}` | {mood_str})\n"

    ig_handle = clean_handle(INSTAGRAM, "ex_amrit")
    snap_handle = clean_handle(SNAPCHAT, "ex_amrit")
    owner_handle = clean_handle(OWNER_USERNAME, "Villanns")

    text = f"""👑 **ᴜsᴇʀ ᴠɪᴘ ᴘʀᴏғɪʟᴇ**
ᴠ2.0

🌸 **ʜᴇʏ {user.mention}!**
ʏᴏᴜʀ ᴏғғɪᴄɪᴀʟ ᴠɪᴘ ᴘʀᴏғɪʟᴇ ᴄᴀʀᴅ:

• **ɴᴀᴍᴇ:** {escape_md(user.first_name or "User")}
• **ᴜsᴇʀ ɪᴅ:** `{user.id}`
• **ᴜsᴇʀɴᴀᴍᴇ:** {('@' + escape_md(user.username)) if user.username else 'None'}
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

import time
import logging
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import CallbackQuery, Message, InlineKeyboardButton, InlineKeyboardMarkup

from config import OWNER_ID, INSTAGRAM, SNAPCHAT, OWNER_USERNAME
from nexichat import _boot_, get_readable_time, SUDOERS
from nexichat.utils.tg_compat import (
    clean_handle,
    escape_code,
    escape_md,
    get_msg_arg,
    is_userbot_me,
    safe_answer_callback,
    safe_edit_text,
    safe_get_me,
    safe_get_user_cached as safe_get_user,
    safe_reply_text,
)
from nexichat.database.clonestats import (
    count_served_cchats,
    count_served_cusers,
    get_served_cchats,
    get_served_cusers,
)
_ORIG_GET_SERVED_CUSERS = get_served_cusers
_ORIG_GET_SERVED_CCHATS = get_served_cchats
_STATS_REFRESH_COOLDOWN: dict = {}
_STATS_REFRESH_TTL_S = 5.0


async def _get_clone_stats_counts(bot_id) -> tuple:
    users = (
        await count_served_cusers(bot_id)
        if get_served_cusers is _ORIG_GET_SERVED_CUSERS
        else len(await get_served_cusers(bot_id))
    )
    chats = (
        await count_served_cchats(bot_id)
        if get_served_cchats is _ORIG_GET_SERVED_CCHATS
        else len(await get_served_cchats(bot_id))
    )
    return users, chats
from nexichat.database.chatbot import get_profile_vibe_data, get_user_nickname
from nexichat.mplugin.helpers import is_owner

logger = logging.getLogger(__name__)


@Client.on_message(filters.command("stats"))
async def stats(cli: Client, message: Message):
    bot_obj = await safe_get_me(cli)
    if not bot_obj:
        return
    bot_id = bot_obj.id
    if is_userbot_me(bot_obj):
        _uid = message.from_user.id if message.from_user else 0
        if not _uid or not await is_owner(bot_id, _uid, kind="id"):
            return
    users, chats = await _get_clone_stats_counts(bot_id)

    api_info = ""
    user_id = message.from_user.id if message.from_user else 0
    if user_id and ((int(OWNER_ID or 0) > 0 and user_id == int(OWNER_ID)) or user_id in SUDOERS):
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

    is_ub = is_userbot_me(bot_obj)
    bot_name = escape_md(getattr(bot_obj, "first_name", None) or "VIP REACTION")
    markup = None if is_ub else _stats_inline_markup()
    await safe_reply_text(
        message,
        f"📊 **{bot_name} sᴛᴀᴛs**\n\n"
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


@Client.on_callback_query(filters.regex(r"^stats_refresh$"))
async def stats_refresh_cb(cli: Client, query: CallbackQuery):
    bot_obj = await safe_get_me(cli)
    if not bot_obj:
        return await safe_answer_callback(query, "Bot unavailable.", show_alert=True)
    bot_id = bot_obj.id
    _chat_id = getattr(getattr(query, "message", None), "chat", None)
    _chat_key = getattr(_chat_id, "id", 0) or 0
    _uid = getattr(getattr(query, "from_user", None), "id", 0) or 0
    _existing_txt = str(getattr(getattr(query, "message", None), "text", "") or "")
    _is_priv = bool(_uid and ((int(OWNER_ID or 0) > 0 and _uid == int(OWNER_ID)) or _uid in SUDOERS))
    _has_api_block = any(tok in _existing_txt for tok in ("API", "Quota", "🔑", "ᴀᴘɪ", "ǫᴜᴏᴛᴀ", "ᴠɪᴘ ᴀɪ"))
    if _has_api_block and not _is_priv:
        return await safe_answer_callback(query, "🔒 Only bot admins can refresh this stats panel.", show_alert=True)
    _now = time.monotonic()
    _ckey = (bot_id, _chat_key, _uid)
    _last = _STATS_REFRESH_COOLDOWN.get(_ckey, 0.0)
    if (_now - _last) < _STATS_REFRESH_TTL_S:
        return await safe_answer_callback(query, "⏳ Please wait a few seconds before refreshing again.")
    if len(_STATS_REFRESH_COOLDOWN) > 500:
        _STATS_REFRESH_COOLDOWN.pop(next(iter(_STATS_REFRESH_COOLDOWN)), None)
    _STATS_REFRESH_COOLDOWN[_ckey] = _now
    users, chats = await _get_clone_stats_counts(bot_id)
    api_info = ""
    if _is_priv:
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
    bot_name = escape_md(getattr(bot_obj, "first_name", None) or "VIP REACTION")
    text = (
        f"📊 **{bot_name} sᴛᴀᴛs**\n\n"
        f"• **ᴄʜᴀᴛs:** `{chats}`\n"
        f"• **ᴜsᴇʀs:** `{users}`{api_info}"
    )
    if query.message:
        await safe_edit_text(query.message, text, reply_markup=_stats_inline_markup())
    await safe_answer_callback(query, "🔄 Stats refreshed!")


@Client.on_message(filters.command("id"))
async def getid(client: Client, message: Message):
    bot_obj = await safe_get_me(client)
    chat = message.chat
    your_id = message.from_user.id if message.from_user else 0
    if is_userbot_me(bot_obj):
        if not your_id or not bot_obj or not await is_owner(bot_obj.id, your_id, kind="id"):
            return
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
        target_token = arg_parts[0].strip()
        target_user = await safe_get_user(client, target_token)
        if not target_user:
            return await safe_reply_text(message, "ᴛʜɪs ᴜsᴇʀ ᴅᴏᴇsɴ'ᴛ ᴇxɪsᴛ.", quote=True)
        text += f"**[ᴜsᴇʀ ɪᴅ:](tg://user?id={target_user.id})** `{target_user.id}`\n"

    chat_username = clean_handle(getattr(chat, "username", None))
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
        fwd_name = escape_md(reply.forward_from.first_name)
        text += f"ᴛʜᴇ ғᴏʀᴡᴀʀᴅᴇᴅ ᴜsᴇʀ, {fwd_name}, ʜᴀs ᴀɴ ɪᴅ ᴏғ `{reply.forward_from.id}`\n\n"

    if reply and getattr(reply, "forward_from_chat", None):
        fwd_title = escape_md(reply.forward_from_chat.title)
        text += f"ᴛʜᴇ ғᴏʀᴡᴀʀᴅᴇᴅ ᴄʜᴀɴɴᴇʟ, {fwd_title}, ʜᴀs ᴀɴ ɪᴅ ᴏғ `{reply.forward_from_chat.id}`\n\n"

    if reply and getattr(reply, "sender_chat", None):
        text += f"ɪᴅ ᴏғ ᴛʜᴇ ʀᴇᴘʟɪᴇᴅ ᴄʜᴀᴛ/ᴄʜᴀɴɴᴇʟ, ɪs `{reply.sender_chat.id}`"

    id_btn = None if is_userbot_me(bot_obj) else InlineKeyboardMarkup([[InlineKeyboardButton("✖️ ᴄʟᴏsᴇ", callback_data="CLOSE")]])
    await safe_reply_text(
        message,
        text,
        reply_markup=id_btn,
        disable_web_page_preview=True,
        parse_mode=ParseMode.DEFAULT,
    )


@Client.on_message(filters.command(["profile", "me", "myinfo"]))
async def user_profile(client: Client, message: Message):
    user = message.from_user
    if not user:
        return

    uptime = get_readable_time(time.time() - _boot_)
    bot_obj = await safe_get_me(client)
    bot_id = getattr(bot_obj, "id", None)
    is_ub = is_userbot_me(bot_obj)
    _kind = "id" if is_ub else "bot"
    from nexichat.mplugin.helpers.cowner import get_clone_owner
    _clone_owner_id = await get_clone_owner(bot_id, kind=_kind) if bot_id is not None else None
    is_true_owner = (user.id == int(OWNER_ID)) or (_clone_owner_id is not None and int(_clone_owner_id) == int(user.id))
    is_sudo_user = (not is_true_owner) and (bot_id is not None and await is_owner(bot_id, user.id, kind=_kind))
    if is_true_owner:
        role = "👑 ᴏᴡɴᴇʀ / ʙᴏss"
    elif is_sudo_user:
        role = "🛡️ sᴜᴅᴏ ᴀᴅᴍɪɴ"
    else:
        role = "💎 ᴠɪᴘ ᴍᴇᴍʙᴇʀ"

    nickname = await get_user_nickname(user.id, bot_id=bot_id)
    nick_str = f"• **ɴɪᴄᴋɴᴀᴍᴇ:** `{escape_code(nickname)}`\n" if nickname else ""
    vibe = await get_profile_vibe_data(user.id, bot_id=bot_id)
    topics_str = escape_code(", ".join(vibe["topics"]))
    mood_str = escape_md(vibe["mood"])
    vibe_line = f"• **ᴀɴsʜɪᴋᴀ ᴠɪʙᴇ:** {vibe['stage_label']} (`{topics_str}` | {mood_str})\n"

    ig_handle = clean_handle(INSTAGRAM, "ex_amrit")
    snap_handle = clean_handle(SNAPCHAT, "ex_amrit")
    owner_handle = clean_handle(OWNER_USERNAME, "Villanns")
    footer_line = "✨ __VIP Profile Card__" if is_ub else f"👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{owner_handle}) 💖"

    text = f"""👑 **ᴜsᴇʀ ᴠɪᴘ ᴘʀᴏғɪʟᴇ**
ᴠ2.0

🌸 **ʜᴇʏ {user.mention}!**
ʏᴏᴜʀ ᴏғғɪᴄɪᴀʟ ᴠɪᴘ ᴘʀᴏғɪʟᴇ ᴄᴀʀᴅ:

• **ɴᴀᴍᴇ:** {escape_md(user.first_name or "Friend")}
• **ᴜsᴇʀ ɪᴅ:** `{user.id}`
• **ᴜsᴇʀɴᴀᴍᴇ:** @{clean_handle(user.username) if user.username else 'None'}
{nick_str}{vibe_line}• **sᴛᴀᴛᴜs:** {role}
• **ᴅᴄ ɪᴅ:** `{getattr(user, 'dc_id', None) or 'Unknown'}`
• **ʙᴏᴛ ᴜᴘᴛɪᴍᴇ:** `{uptime}`

{footer_line}"""
    btn = None if is_ub else InlineKeyboardMarkup([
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

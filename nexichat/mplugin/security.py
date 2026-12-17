# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT (Cloned Bot Plugin)
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Cloned Security Controller)
================================================================================
Is file ka kya kaam hai?
  Ye file Cloned Bots ke liye Anti-Link aur Anti-Spam protection handle karti hai.
================================================================================
"""

import re
import asyncio
import logging
from pyrogram import Client, filters
from pyrogram.enums import ChatMemberStatus, MessageEntityType
try:
    from pyrogram import StopPropagation
except ImportError:
    class StopPropagation(Exception):
        pass
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)
from nexichat.core.tg_compat import (
    escape_md,
    get_msg_text,
    is_group_chat,
    is_userbot_me,
    safe_edit_text,
    safe_get_me,
    safe_reply_text,
    safe_send_message,
    track_task,
)
from nexichat.mplugin.helpers import is_owner
from nexichat.database.reactions import (
    is_antilink_enabled,
    set_antilink_enabled,
    is_antispam_enabled,
    set_antispam_enabled
)

logger = logging.getLogger(__name__)

LINK_REGEX = re.compile(r"(https?://\S+|t\.me/\S+|telegram\.me/\S+|www\.\S+)", re.IGNORECASE)


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Verify if user is chat admin, clone owner, or bot sudoer."""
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


def get_security_markup(antilink: bool, antispam: bool) -> InlineKeyboardMarkup:
    """Inline keyboard for interactive security dashboard."""
    link_btn = "🔴 Turn OFF Link Shield" if antilink else "🟢 Turn ON Link Shield"
    spam_btn = "🔴 Turn OFF Spam Shield" if antispam else "🟢 Turn ON Spam Shield"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(link_btn, callback_data="sec_toggle_antilink"),
        ],
        [
            InlineKeyboardButton(spam_btn, callback_data="sec_toggle_antispam"),
        ],
        [
            InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
        ]
    ])


@Client.on_message(filters.command(["security", "shield", "protect"]))
async def security_status_cmd(client: Client, message: Message):
    """View and toggle group security settings for cloned bot."""
    chat_id = message.chat.id
    if not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ **Security shield sirf groups ke liye hai ji!** 🌸")

    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ **Only administrators can view or modify security settings.**")

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)
    antilink = await is_antilink_enabled(chat_id, bot_id=bot_id)
    antispam = await is_antispam_enabled(chat_id, bot_id=bot_id)

    link_icon = "🟢 **ACTIVE (Auto-Delete Links)**" if antilink else "🔴 **INACTIVE**"
    spam_icon = "🟢 **ACTIVE (Auto-Delete Mass Spams)**" if antispam else "🔴 **INACTIVE**"

    text = (
        f"🛡️ **ɢʀᴏᴜᴘ sᴇᴄᴜʀɪᴛʏ sʜɪᴇʟᴅ**\n\n"
        f"• **ᴄʜᴀᴛ:** {escape_md(message.chat.title or 'This Group')}\n"
        f"• **ᴀɴᴛɪ-ʟɪɴᴋ:** {link_icon}\n"
        f"• **ᴀɴᴛɪ-sᴘᴀᴍ:** {spam_icon}\n\n"
        f"⚙️ **ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/antilink on` | `/antilink off` - Toggle link deletion\n"
        f"• `/antispam on` | `/antispam off` - Toggle spam deletion\n\n"
        f"🛡️ __Protects against scam bots, invite spam & mass forwards!__"
    )
    markup = None if is_userbot_me(bot_me) else get_security_markup(antilink, antispam)
    await safe_reply_text(message, text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^sec_toggle_(antilink|antispam)$"))
async def security_callback_handler(client: Client, query: CallbackQuery):
    """Handle interactive toggle buttons for security."""
    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)
    chat_id = query.message.chat.id
    user_id = query.from_user.id if query.from_user else 0
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)

    if not await is_owner(bot_id, user_id):
        try:
            member = await client.get_chat_member(chat_id, user_id)
            if member.status not in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                return await query.answer("❌ Only administrators can modify security shield!", show_alert=True)
        except Exception:
            return await query.answer("❌ Verification failed.", show_alert=True)

    action = query.data.split("_")[2]
    if action == "antilink":
        curr = await is_antilink_enabled(chat_id, bot_id=bot_id)
        await set_antilink_enabled(chat_id, not curr, bot_id=bot_id)
        await query.answer(f"Anti-Link set to {not curr}!")
    elif action == "antispam":
        curr = await is_antispam_enabled(chat_id, bot_id=bot_id)
        await set_antispam_enabled(chat_id, not curr, bot_id=bot_id)
        await query.answer(f"Anti-Spam set to {not curr}!")

    antilink = await is_antilink_enabled(chat_id, bot_id=bot_id)
    antispam = await is_antispam_enabled(chat_id, bot_id=bot_id)

    link_icon = "🟢 **ACTIVE (Auto-Delete Links)**" if antilink else "🔴 **INACTIVE**"
    spam_icon = "🟢 **ACTIVE (Auto-Delete Mass Spams)**" if antispam else "🔴 **INACTIVE**"

    text = (
        f"🛡️ **ɢʀᴏᴜᴘ sᴇᴄᴜʀɪᴛʏ sʜɪᴇʟᴅ**\n\n"
        f"• **ᴄʜᴀᴛ:** {escape_md(query.message.chat.title or 'This Group')}\n"
        f"• **ᴀɴᴛɪ-ʟɪɴᴋ:** {link_icon}\n"
        f"• **ᴀɴᴛɪ-sᴘᴀᴍ:** {spam_icon}\n\n"
        f"⚙️ **ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/antilink on` | `/antilink off` - Toggle link deletion\n"
        f"• `/antispam on` | `/antispam off` - Toggle spam deletion\n\n"
        f"🛡️ __Protects against scam bots, invite spam & mass forwards!__"
    )
    await safe_edit_text(query.message, text, reply_markup=get_security_markup(antilink, antispam))


@Client.on_message(filters.command("antilink"))
async def antilink_cmd(client: Client, message: Message):
    """Command toggle for Anti-Link: /antilink on|off"""
    if not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ Group command only!")
    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ Admin command only!")

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)

    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ["on", "enable", "yes"]:
            await set_antilink_enabled(message.chat.id, True, bot_id=bot_id)
            return await safe_reply_text(message, "🛡️ **Anti-Link Shield is now ENABLED!**\nUnauthorized links will be automatically deleted! 🌸")
        elif arg in ["off", "disable", "no"]:
            await set_antilink_enabled(message.chat.id, False, bot_id=bot_id)
            return await safe_reply_text(message, "🛑 **Anti-Link Shield is now DISABLED.**")
    return await safe_reply_text(message, "ℹ️ **Usage:** `/antilink on` or `/antilink off`")


@Client.on_message(filters.command("antispam"))
async def antispam_cmd(client: Client, message: Message):
    """Command toggle for Anti-Spam: /antispam on|off"""
    if not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ Group command only!")
    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ Admin command only!")

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)

    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ["on", "enable", "yes"]:
            await set_antispam_enabled(message.chat.id, True, bot_id=bot_id)
            return await safe_reply_text(message, "🛡️ **Anti-Spam Shield is now ENABLED!**\nMass-mentions and spam forwards will be deleted! 🌸")
        elif arg in ["off", "disable", "no"]:
            await set_antispam_enabled(message.chat.id, False, bot_id=bot_id)
            return await safe_reply_text(message, "🛑 **Anti-Spam Shield is now DISABLED.**")
    return await safe_reply_text(message, "ℹ️ **Usage:** `/antispam on` or `/antispam off`")


async def _delete_later(msg: Message, delay: int = 5) -> None:
    if not msg:
        return
    try:
        await asyncio.sleep(delay)
        await msg.delete()
    except (asyncio.CancelledError, Exception):
        pass


def _contains_link(message: Message, raw_text: str) -> bool:
    """Detect URLs via regex or Telegram URL/TEXT_LINK entities in text or captions."""
    if raw_text and LINK_REGEX.search(raw_text):
        return True
    url_type = getattr(MessageEntityType, "URL", "url")
    text_link_type = getattr(MessageEntityType, "TEXT_LINK", "text_link")
    entities = (getattr(message, "entities", None) or []) + (getattr(message, "caption_entities", None) or [])
    for ent in entities:
        ent_type = getattr(ent, "type", None)
        if ent_type in (url_type, text_link_type) or getattr(ent, "url", None):
            return True
    return False


def _count_mentions(message: Message, raw_text: str) -> int:
    count = len(re.findall(r"(?<!\S)@[A-Za-z0-9_]{3,}", raw_text))
    entities = (getattr(message, "entities", None) or []) + (getattr(message, "caption_entities", None) or [])
    for ent in entities:
        if getattr(ent, "type", None) == getattr(MessageEntityType, "TEXT_MENTION", "text_mention"):
            count += 1
    return count


@Client.on_message(
    (filters.group & ~filters.bot),
    group=1
)
async def auto_security_guard(client: Client, message: Message):
    """Automatic guard for cloned bots checking for links and mass spam."""
    if not message.from_user:
        return

    bot_me = await safe_get_me(client)
    if not bot_me or is_userbot_me(bot_me) or message.from_user.id == bot_me.id:
        return

    bot_id = bot_me.id
    chat_id = message.chat.id
    raw_text = get_msg_text(message)

    antilink_on = await is_antilink_enabled(chat_id, bot_id=bot_id)
    antispam_on = await is_antispam_enabled(chat_id, bot_id=bot_id)

    has_link = antilink_on and _contains_link(message, raw_text)
    is_spam = antispam_on and (_count_mentions(message, raw_text) >= 5)
    if not has_link and not is_spam:
        return

    if await is_admin_or_sudo(client, message):
        return

    if has_link:
        deleted = False
        try:
            await message.delete()
            deleted = True
            mention_str = message.from_user.mention if message.from_user else "User"
            warn = await safe_send_message(
                client,
                chat_id,
                f"⚠️ {mention_str}! Is group me unauthorized links allowed nahi hain ji! 🌸",
                silent_errors=True,
            )
            if warn:
                track_task(_delete_later(warn, 5))
        except Exception as e:
            logger.debug(f"Anti-link action notice: {e}")
        if deleted:
            try:
                res = message.stop_propagation()
                if asyncio.iscoroutine(res):
                    await res
            except StopPropagation:
                raise
            except Exception:
                pass
            return

    if is_spam:
        deleted = False
        try:
            await message.delete()
            deleted = True
            mention_str = message.from_user.mention if message.from_user else "User"
            warn = await safe_send_message(
                client,
                chat_id,
                f"⚠️ {mention_str}! Mass spamming allowed nahi hai ji! 😴",
                silent_errors=True,
            )
            if warn:
                track_task(_delete_later(warn, 5))
        except Exception as e:
            logger.debug(f"Anti-spam action notice: {e}")
        if deleted:
            try:
                res = message.stop_propagation()
                if asyncio.iscoroutine(res):
                    await res
            except StopPropagation:
                raise
            except Exception:
                pass
            return

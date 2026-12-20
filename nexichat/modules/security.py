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
  Ye file group security, anti-spam aur anti-link shield ko handle karti hai:
  1. /antilink on|off - Group me links (t.me/..., http://...) auto-delete karta hai.
  2. /antispam on|off - Mass-mention aur spam forwards ko auto-delete karta hai.
  3. /security ya /shield - Group security dashboard aur toggle buttons dikhata hai.
  4. Admins aur Sudoers safe rehte hain (unke links delete nahi hote).
================================================================================
"""

import re
import asyncio
import logging
from pyrogram import Client, filters
from pyrogram.enums import ChatType, ChatMemberStatus, MessageEntityType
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
from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.core.tg_compat import (
    escape_md,
    is_callback_admin_cached,
    is_chat_admin_cached,
    is_group_chat,
    safe_edit_text,
    safe_reply_text,
    safe_send_message,
    track_task,
)
from nexichat.database.reactions import (
    is_antilink_enabled,
    set_antilink_enabled,
    is_antispam_enabled,
    set_antispam_enabled
)

logger = logging.getLogger(__name__)

LINK_REGEX = re.compile(r"(https?://\S+|t\.me/\S+|telegram\.me/\S+|telegram\.dog/\S+|tg://\S+|www\.\S+)", re.IGNORECASE)


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Verify if user is chat admin, owner, or bot sudoer (cached per chat/client)."""
    return await is_chat_admin_cached(client, message, sudoers=SUDOERS, owner_id=OWNER_ID)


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


@nexichat.on_message(filters.command(["security", "shield", "protect"]))
async def security_status_cmd(client: Client, message: Message):
    """View and toggle group security settings."""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ **Security shield sirf groups ke liye hai ji!** 🌸")
    chat_id = message.chat.id

    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ **Only administrators can view or modify security settings.**")

    antilink = await is_antilink_enabled(chat_id)
    antispam = await is_antispam_enabled(chat_id)

    link_icon = "🟢 **ACTIVE (Auto-Delete Links)**" if antilink else "🔴 **INACTIVE**"
    spam_icon = "🟢 **ACTIVE (Auto-Delete Mass Spams)**" if antispam else "🔴 **INACTIVE**"

    text = (
        f"🛡️ **ɢʀᴏᴜᴘ sᴇᴄᴜʀɪᴛʏ sʜɪᴇʟᴅ**\n\n"
        f"• **ᴄʜᴀᴛ:** {escape_md(message.chat.title or 'Group')}\n"
        f"• **ᴀɴᴛɪ-ʟɪɴᴋ:** {link_icon}\n"
        f"• **ᴀɴᴛɪ-sᴘᴀᴍ:** {spam_icon}\n\n"
        f"⚙️ **ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/antilink on` | `/antilink off` - Toggle link deletion\n"
        f"• `/antispam on` | `/antispam off` - Toggle spam deletion\n\n"
        f"🛡️ __Protects against scam bots, invite spam & mass forwards!__"
    )
    await safe_reply_text(message, text, reply_markup=get_security_markup(antilink, antispam))


@nexichat.on_callback_query(filters.regex(r"^sec_toggle_(antilink|antispam)$"))
async def security_callback_handler(client: Client, query: CallbackQuery):
    """Handle interactive toggle buttons for security."""
    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)
    chat_id = query.message.chat.id
    user_id = query.from_user.id if query.from_user else 0

    if not await is_callback_admin_cached(
        client, query, sudoers=SUDOERS, owner_id=OWNER_ID, ttl_s=120.0
    ):
        return await query.answer("❌ Only administrators can modify security shield!", show_alert=True)

    action = query.data.split("_")[2]
    if action == "antilink":
        curr = await is_antilink_enabled(chat_id)
        await set_antilink_enabled(chat_id, not curr)
        await query.answer(f"Anti-Link set to {not curr}!")
    elif action == "antispam":
        curr = await is_antispam_enabled(chat_id)
        await set_antispam_enabled(chat_id, not curr)
        await query.answer(f"Anti-Spam set to {not curr}!")

    antilink = await is_antilink_enabled(chat_id)
    antispam = await is_antispam_enabled(chat_id)

    link_icon = "🟢 **ACTIVE (Auto-Delete Links)**" if antilink else "🔴 **INACTIVE**"
    spam_icon = "🟢 **ACTIVE (Auto-Delete Mass Spams)**" if antispam else "🔴 **INACTIVE**"

    text = (
        f"🛡️ **ɢʀᴏᴜᴘ sᴇᴄᴜʀɪᴛʏ sʜɪᴇʟᴅ**\n\n"
        f"• **ᴄʜᴀᴛ:** {escape_md(query.message.chat.title or 'Group')}\n"
        f"• **ᴀɴᴛɪ-ʟɪɴᴋ:** {link_icon}\n"
        f"• **ᴀɴᴛɪ-sᴘᴀᴍ:** {spam_icon}\n\n"
        f"⚙️ **ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/antilink on` | `/antilink off` - Toggle link deletion\n"
        f"• `/antispam on` | `/antispam off` - Toggle spam deletion\n\n"
        f"🛡️ __Protects against scam bots, invite spam & mass forwards!__"
    )
    await safe_edit_text(query.message, text, reply_markup=get_security_markup(antilink, antispam))


@nexichat.on_message(filters.command("antilink"))
async def antilink_cmd(client: Client, message: Message):
    """Command toggle for Anti-Link: /antilink on|off"""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ Group command only!")
    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ Admin command only!")

    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ["on", "enable", "yes"]:
            await set_antilink_enabled(message.chat.id, True)
            return await safe_reply_text(message, "🛡️ **Anti-Link Shield is now ENABLED!**\nUnauthorized links will be automatically deleted! 🌸")
        elif arg in ["off", "disable", "no"]:
            await set_antilink_enabled(message.chat.id, False)
            return await safe_reply_text(message, "🛑 **Anti-Link Shield is now DISABLED.**")
    return await safe_reply_text(message, "ℹ️ **Usage:** `/antilink on` or `/antilink off`")


@nexichat.on_message(filters.command("antispam"))
async def antispam_cmd(client: Client, message: Message):
    """Command toggle for Anti-Spam: /antispam on|off"""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ Group command only!")
    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ Admin command only!")

    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ["on", "enable", "yes"]:
            await set_antispam_enabled(message.chat.id, True)
            return await safe_reply_text(message, "🛡️ **Anti-Spam Shield is now ENABLED!**\nMass-mentions and spam forwards will be deleted! 🌸")
        elif arg in ["off", "disable", "no"]:
            await set_antispam_enabled(message.chat.id, False)
            return await safe_reply_text(message, "🛑 **Anti-Spam Shield is now DISABLED.**")
    return await safe_reply_text(message, "ℹ️ **Usage:** `/antispam on` or `/antispam off`")


async def _delete_later(msg: Message, delay: int = 5) -> None:
    try:
        await asyncio.sleep(delay)
        await msg.delete()
    except (asyncio.CancelledError, Exception):
        pass


def _count_mentions(message: Message, raw_text: str) -> int:
    count = len(re.findall(r"@[A-Za-z0-9_]{3,}", raw_text or ""))
    mention_t = getattr(MessageEntityType, "MENTION", "mention")
    tmention_t = getattr(MessageEntityType, "TEXT_MENTION", "text_mention")
    ents = (getattr(message, "entities", None) or []) if isinstance(getattr(message, "entities", None), list) else []
    cents = (getattr(message, "caption_entities", None) or []) if isinstance(getattr(message, "caption_entities", None), list) else []
    ent_mentions = 0
    for ent in ents + cents:
        if getattr(ent, "type", None) in (mention_t, tmention_t):
            ent_mentions += 1
    return max(count, ent_mentions)


def _contains_link(message: Message, raw_text: str) -> bool:
    if raw_text and LINK_REGEX.search(raw_text):
        return True
    url_type = getattr(MessageEntityType, "URL", "url")
    text_link_type = getattr(MessageEntityType, "TEXT_LINK", "text_link")
    ents = (getattr(message, "entities", None) or []) if isinstance(getattr(message, "entities", None), list) else []
    cents = (getattr(message, "caption_entities", None) or []) if isinstance(getattr(message, "caption_entities", None), list) else []
    for ent in ents + cents:
        etype = getattr(ent, "type", None)
        if etype in (url_type, text_link_type) or isinstance(getattr(ent, "url", None), str):
            return True
    markup = getattr(message, "reply_markup", None)
    inline_kb = getattr(markup, "inline_keyboard", None)
    if isinstance(inline_kb, list):
        for row in inline_kb:
            if isinstance(row, list):
                for btn in row:
                    if isinstance(getattr(btn, "url", None), str) and btn.url:
                        return True
    return False


# High-priority security listener
@nexichat.on_message(
    (filters.group & ~filters.bot),
    group=1
)
async def auto_security_guard(client: Client, message: Message):
    """
    Automatic guard checking incoming messages for unauthorized links and mass spam.
    Runs with high priority (group=1) before AFK, chatbot, and reaction handlers.
    """
    if not message.from_user and not getattr(message, "sender_chat", None):
        return

    chat_id = message.chat.id
    raw_text = (message.text if isinstance(getattr(message, "text", None), str) else "") or (
        message.caption if isinstance(getattr(message, "caption", None), str) else ""
    )

    link_enabled = await is_antilink_enabled(chat_id)
    spam_enabled = await is_antispam_enabled(chat_id)
    has_link = link_enabled and _contains_link(message, raw_text)
    has_via_bot = spam_enabled and getattr(getattr(message, "via_bot", None), "is_bot", None) is True and has_link
    has_spam = spam_enabled and (_count_mentions(message, raw_text) >= 5 or has_via_bot)

    # Fast return without expensive get_chat_member RPC if message is completely clean
    if not has_link and not has_spam:
        return

    # Don't restrict group admins
    if await is_admin_or_sudo(client, message):
        return

    # 1. Anti-Link Filter
    if has_link:
        try:
            await message.delete()
            mention_str = message.from_user.mention if message.from_user else "User"
            warn = await safe_send_message(
                client,
                chat_id,
                f"⚠️ {mention_str}! is group me unauthorized links allowed nhi hain",
                silent_errors=True,
            )
            if warn:
                track_task(_delete_later(warn, 5), name="sec_del_antilink")
        except Exception as e:
            logger.debug(f"Anti-link action notice: {e}")
        try:
            res = message.stop_propagation()
            if asyncio.iscoroutine(res):
                await res
        except StopPropagation:
            raise
        except Exception:
            pass
        return

    # 2. Anti-Spam Filter (mass mentions >= 5 / via_bot link ad)
    if has_spam:
        try:
            await message.delete()
            mention_str = message.from_user.mention if message.from_user else "User"
            warn = await safe_send_message(
                client,
                chat_id,
                f"⚠️ {mention_str}! mass spamming allowed nhi hai",
                silent_errors=True,
            )
            if warn:
                track_task(_delete_later(warn, 5), name="sec_del_antispam")
        except Exception as e:
            logger.debug(f"Anti-spam action notice: {e}")
        try:
            res = message.stop_propagation()
            if asyncio.iscoroutine(res):
                await res
        except StopPropagation:
            raise
        except Exception:
            pass
        return

import os
import re
import time
import json
import asyncio
import logging
from datetime import datetime, timezone
from pyrogram import Client, filters
from pyrogram.errors import FloodWait

from nexichat.core.tg_compat import (
    escape_code,
    get_msg_arg,
    safe_edit_text,
    safe_get_me,
    safe_reply_text,
    safe_send_message,
)
from nexichat.mplugin.helpers import is_strict_clone_owner
from nexichat.database.clonestats import get_served_cchats, get_served_cusers

logger = logging.getLogger(__name__)

ACTIVE_BROADCASTS = {}


def _parse_broadcast_flags(raw_args: str):
    """Parse exact whitespace-delimited broadcast flags without substring collisions."""
    tokens = raw_args.split()
    valid_flags = {"-pin", "-pinloud", "-nogroup", "-user"}
    flags = {flag: False for flag in valid_flags}
    remaining = []
    for tok in tokens:
        low = tok.lower()
        if low in valid_flags:
            flags[low] = True
        else:
            remaining.append(tok)
    cleaned_text = raw_args
    for flag, active in flags.items():
        if active:
            cleaned_text = re.sub(rf"(?<!\S){re.escape(flag)}(?!\S)", "", cleaned_text, flags=re.IGNORECASE)
    cleaned_text = cleaned_text.strip()
    if not cleaned_text and remaining:
        cleaned_text = " ".join(remaining)
    return flags, cleaned_text


@Client.on_message(filters.command(["broadcast", "gcast"]))
async def broadcast_message(client, message):
    if not message.from_user:
        return
    bot_me = await safe_get_me(client)
    if not bot_me:
        return
    bot_id = bot_me.id
    user_id = message.from_user.id
    if not await is_strict_clone_owner(bot_id, user_id):
        await safe_reply_text(message, "You don't have permission to use this command on this bot.")
        return

    if ACTIVE_BROADCASTS.get(bot_id):
        return await safe_reply_text(
            message,
            "A broadcast is already in progress on this bot. Please wait for it to complete.",
        )

    ACTIVE_BROADCASTS[bot_id] = True
    try:
        query = get_msg_arg(message)
        flags, cleaned_text = _parse_broadcast_flags(query)

        if message.reply_to_message:
            broadcast_content = message.reply_to_message
            broadcast_type = "reply"
        else:
            if not cleaned_text:
                return await safe_reply_text(
                    message,
                    "**Please provide text after the command or reply to a message for broadcasting.**\n\n"
                    "Flags: `-pin`, `-pinloud`, `-nogroup`, `-user`",
                )
            broadcast_content = cleaned_text
            broadcast_type = "text"

        await safe_reply_text(message, "**Started broadcasting...**")

        async def _send_target(target_id: int):
            if broadcast_type == "reply":
                m = await client.forward_messages(
                    target_id, message.chat.id, [broadcast_content.id]
                )
                return m[0] if isinstance(m, list) and m else m
            return await safe_send_message(client, target_id, broadcast_content)

        if not flags.get("-nogroup", False):
            sent = 0
            pin_count = 0
            chats = await get_served_cchats(bot_id)
            for chat in chats:
                chat_id = int(chat["chat_id"])
                if chat_id == message.chat.id:
                    continue
                try:
                    try:
                        m = await _send_target(chat_id)
                    except FloodWait as e:
                        flood_time = int(e.value)
                        if flood_time > 200:
                            continue
                        await asyncio.sleep(flood_time + 1)
                        m = await _send_target(chat_id)
                    if m is not None:
                        sent += 1
                    if m and (flags.get("-pin", False) or flags.get("-pinloud", False)):
                        try:
                            disable_notif = not flags.get("-pinloud", False)
                            await m.pin(disable_notification=disable_notif)
                            pin_count += 1
                        except Exception:
                            pass
                except Exception:
                    continue
                await asyncio.sleep(0.05)
            await safe_reply_text(
                message,
                f"**Broadcasted to {sent} chats and pinned in {pin_count} chats.**",
            )

        if flags.get("-user", False):
            susr = 0
            users = await get_served_cusers(bot_id)
            for user in users:
                uid = int(user["user_id"])
                try:
                    try:
                        m = await _send_target(uid)
                    except FloodWait as e:
                        flood_time = int(e.value)
                        if flood_time > 200:
                            continue
                        await asyncio.sleep(flood_time + 1)
                        m = await _send_target(uid)
                    if m is not None:
                        susr += 1
                except Exception:
                    continue
                await asyncio.sleep(0.05)
            await safe_reply_text(message, f"**Broadcasted to {susr} users.**")
    finally:
        ACTIVE_BROADCASTS.pop(bot_id, None)


@Client.on_message(filters.command(["exportdb", "backupdb"]))
async def export_database(client, message):
    if not message.from_user:
        return
    bot_me = await safe_get_me(client)
    if not bot_me:
        return
    bot_id = bot_me.id
    user_id = message.from_user.id
    if not await is_strict_clone_owner(bot_id, user_id):
        await safe_reply_text(message, "You don't have permission to use this command.")
        return

    status_msg = await safe_reply_text(message, "⏳ **Exporting clone database, please wait...**")
    filename = f"clone_db_backup_{bot_id}_{int(time.time())}.json"
    try:
        from nexichat.database import chatbot as cb_mod
        if not cb_mod._cache_loaded:
            await cb_mod.load_replies_cache()

        served_users = await get_served_cusers(bot_id)
        served_chats = await get_served_cchats(bot_id)

        bot_stickers_map = getattr(cb_mod, "_bot_stickers_cache", {})
        clone_stickers = list(bot_stickers_map.get(bot_id, []))
        clone_nicknames = {}
        for key, nick in cb_mod._nicknames_cache.items():
            if isinstance(key, tuple) and len(key) == 2 and key[0] == bot_id:
                clone_nicknames[str(key[1])] = nick

        backup_data = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "bot_id": bot_id,
            "stats": {
                "served_users_count": len(served_users),
                "served_chats_count": len(served_chats),
                "nicknames_count": len(clone_nicknames),
                "stickers_count": len(clone_stickers),
            },
            "nicknames": clone_nicknames,
            "stickers": clone_stickers,
            "served_users": [u.get("user_id") for u in served_users if isinstance(u, dict)],
            "served_chats": [c.get("chat_id") for c in served_chats if isinstance(c, dict)],
        }

        def _write_json():
            with open(filename, "w", encoding="utf-8") as f:
                json.dump(backup_data, f, indent=2, ensure_ascii=False)

        await asyncio.to_thread(_write_json)

        await message.reply_document(
            document=filename,
            caption=(
                f"📁 **Clone VIP Database Backup**\n\n"
                f"👥 Users: {len(served_users)}\n"
                f"💬 Chats: {len(served_chats)}\n"
                f"🎭 Stickers: {len(clone_stickers)}\n"
                f"💖 Nicknames: {len(clone_nicknames)}\n\n"
                f"👑 **Backup Complete!**"
            ),
        )
        if status_msg:
            try:
                await status_msg.delete()
            except Exception:
                pass
    except Exception as e:
        if status_msg:
            await safe_edit_text(status_msg, f"❌ **Export failed:** `{escape_code(e)}`", fallback_message=message)
        else:
            await safe_reply_text(message, f"❌ **Export failed:** `{escape_code(e)}`")
    finally:
        if os.path.exists(filename):
            try:
                os.remove(filename)
            except Exception:
                pass

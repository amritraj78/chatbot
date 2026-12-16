import os
import time
import json
import asyncio
import logging
from datetime import datetime, timezone
from pyrogram import Client, filters
from pyrogram.errors import FloodWait

from config import OWNER_ID
from nexichat.mplugin.helpers import is_owner
from nexichat.database.clonestats import get_served_cchats, get_served_cusers

logger = logging.getLogger(__name__)

AUTO_SLEEP = 5
ACTIVE_BROADCASTS = {}


@Client.on_message(filters.command(["broadcast", "gcast"]))
async def broadcast_message(client, message):
    bot_id = (await client.get_me()).id
    user_id = message.from_user.id if message.from_user else 0
    if not await is_owner(bot_id, user_id):
        await message.reply_text("You don't have permission to use this command on this bot.")
        return

    if ACTIVE_BROADCASTS.get(bot_id):
        return await message.reply_text(
            "A broadcast is already in progress on this bot. Please wait for it to complete."
        )

    ACTIVE_BROADCASTS[bot_id] = True
    try:
        try:
            query = message.text.split(None, 1)[1].strip()
        except IndexError:
            query = message.text.strip()
        except Exception as eff:
            return await message.reply_text(f"**Error**: {eff}")

        if message.reply_to_message:
            broadcast_content = message.reply_to_message
            broadcast_type = "reply"
            flags = {
                "-pin": "-pin" in query,
                "-pinloud": "-pinloud" in query,
                "-nogroup": "-nogroup" in query,
                "-user": "-user" in query,
            }
        else:
            if len(message.command) < 2:
                return await message.reply_text(
                    "**Please provide text after the command or reply to a message for broadcasting.**"
                )
            flags = {
                "-pin": "-pin" in query,
                "-pinloud": "-pinloud" in query,
                "-nogroup": "-nogroup" in query,
                "-user": "-user" in query,
            }
            for flag in flags:
                query = query.replace(flag, "").strip()
            if not query:
                return await message.reply_text(
                    "Please provide a valid text message or a flag: -pin, -nogroup, -pinloud, -user"
                )
            broadcast_content = query
            broadcast_type = "text"

        await message.reply_text("**Started broadcasting...**")

        async def _send_target(target_id: int):
            if broadcast_type == "reply":
                m = await client.forward_messages(
                    target_id, message.chat.id, [broadcast_content.id]
                )
                return m[0] if isinstance(m, list) and m else m
            return await client.send_message(target_id, text=broadcast_content)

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
                    sent += 1
                    if flags.get("-pin", False) or flags.get("-pinloud", False):
                        try:
                            await m.pin(disable_notification=flags.get("-pin", False))
                            pin_count += 1
                        except Exception:
                            pass
                except Exception:
                    continue
            await message.reply_text(
                f"**Broadcasted to {sent} chats and pinned in {pin_count} chats.**"
            )

        if flags.get("-user", False):
            susr = 0
            users = await get_served_cusers(bot_id)
            for user in users:
                uid = int(user["user_id"])
                try:
                    try:
                        await _send_target(uid)
                    except FloodWait as e:
                        flood_time = int(e.value)
                        if flood_time > 200:
                            continue
                        await asyncio.sleep(flood_time + 1)
                        await _send_target(uid)
                    susr += 1
                except Exception:
                    continue
            await message.reply_text(f"**Broadcasted to {susr} users.**")
    finally:
        ACTIVE_BROADCASTS.pop(bot_id, None)


@Client.on_message(filters.command(["exportdb", "backupdb"]))
async def export_database(client, message):
    bot_id = (await client.get_me()).id
    user_id = message.from_user.id if message.from_user else 0
    if not await is_owner(bot_id, user_id) and user_id != int(OWNER_ID):
        await message.reply_text("You don't have permission to use this command.")
        return

    status_msg = await message.reply_text("⏳ **Exporting database, please wait...**")
    filename = f"clone_db_backup_{bot_id}_{int(time.time())}.json"
    try:
        from nexichat.database import chatbot as cb_mod
        if not cb_mod._cache_loaded:
            await cb_mod.load_replies_cache()
        from nexichat.database.clonestats import get_served_cchats, get_served_cusers

        served_users = await get_served_cusers(bot_id)
        served_chats = await get_served_cchats(bot_id)

        backup_data = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "bot_id": bot_id,
            "stats": {
                "served_users_count": len(served_users),
                "served_chats_count": len(served_chats),
                "qa_memory_count": len(cb_mod._qa_cache),
                "nicknames_count": len(cb_mod._nicknames_cache),
                "stickers_count": len(cb_mod._stickers_cache),
                "learned_replies_count": len(cb_mod._replies_cache)
            },
            "qa_memory": cb_mod._qa_cache,
            "nicknames": {str(k): v for k, v in cb_mod._nicknames_cache.items()},
            "served_users": [u.get("user_id") for u in served_users if isinstance(u, dict)],
            "served_chats": [c.get("chat_id") for c in served_chats if isinstance(c, dict)],
        }

        with open(filename, "w", encoding="utf-8") as f:
            json.dump(backup_data, f, indent=2, ensure_ascii=False)

        await message.reply_document(
            document=filename,
            caption=(
                f"📁 **Clone VIP Database Backup**\n\n"
                f"👥 Users: {len(served_users)}\n"
                f"💬 Chats: {len(served_chats)}\n"
                f"🧠 Q&A Learned: {len(cb_mod._qa_cache)}\n"
                f"💖 Nicknames: {len(cb_mod._nicknames_cache)}\n\n"
                f"👑 **Backup Complete!**"
            )
        )
        await status_msg.delete()
    except Exception as e:
        await status_msg.edit_text(f"❌ **Export failed:** `{e}`")
    finally:
        if os.path.exists(filename):
            try:
                os.remove(filename)
            except Exception:
                pass

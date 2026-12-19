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
  Ye file Owner & Sudoers ke liye Global Broadcast (/gcast) aur Database Export (/exportdb) handle karti hai:
  1. /gcast <message> - Sabhi served groups aur users ko ek sath broadcast message bhejta hai.
  2. /exportdb - Poore bot ka data (Learned Q&As, Nicknames, Users, Chats) ka JSON file bana kar
     Owner (@Villanns) ko Telegram par bhej deta hai for instant 1-click backup.
================================================================================
"""

import io
import os
import time
import json
import asyncio
import logging
from datetime import datetime, timezone
from pyrogram import Client, filters
from pyrogram.errors import FloodWait
from pyrogram.types import Message

from config import OWNER_ID
from nexichat import nexichat as app, SUDOERS
from nexichat.core.chat_flow import execute_broadcast_pass
from nexichat.core.tg_compat import escape_code, get_msg_text, safe_edit_text, safe_reply_text
from nexichat.database.chats import get_served_chats, remove_served_chat
from nexichat.database.users import get_served_users, remove_served_user

logger = logging.getLogger(__name__)

AUTO_SLEEP = 5
IS_BROADCASTING = False
broadcast_lock = asyncio.Lock()

_FLAG_TOKENS = {"-pin", "-pinloud", "-nogroup", "-user"}


@app.on_message(filters.command(["broadcast", "gcast"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def broadcast_message(client: Client, message: Message):
    global IS_BROADCASTING
    if IS_BROADCASTING or broadcast_lock.locked():
        return await safe_reply_text(
            message,
            "A broadcast is already in progress. Please wait for it to complete."
        )

    async with broadcast_lock:
        IS_BROADCASTING = True
        try:
            raw_text = get_msg_text(message).strip()
            parts = raw_text.split(None, 1)
            raw_arg = parts[1].strip() if len(parts) > 1 else ""
            tokens = raw_arg.split()
            flags = {f: (f in tokens) for f in _FLAG_TOKENS}
            clean_query = " ".join(tok for tok in tokens if tok not in _FLAG_TOKENS).strip()

            if message.reply_to_message:
                broadcast_content = message.reply_to_message
                broadcast_type = "reply"
            else:
                if not clean_query:
                    return await safe_reply_text(
                        message,
                        "**Please provide a valid text message or reply to a message.**\n\n"
                        "**Flags:** `-pin`, `-pinloud`, `-nogroup`, `-user`"
                    )
                broadcast_content = clean_query
                broadcast_type = "text"

            await safe_reply_text(message, "**Started broadcasting...**")

            async def _send_target(target_id: int):
                if broadcast_type == "reply":
                    m = await client.forward_messages(
                        target_id, message.chat.id, [broadcast_content.id]
                    )
                    return m[0] if isinstance(m, list) and m else m
                return await client.send_message(target_id, text=broadcast_content)

            if not flags.get("-nogroup", False):
                chats = await get_served_chats()
                chat_ids = [int(c["chat_id"]) for c in chats if int(c["chat_id"]) != message.chat.id]
                sent, pin_count, pruned_c = await execute_broadcast_pass(
                    chat_ids,
                    _send_target,
                    pin=flags.get("-pin", False),
                    pin_loud=flags.get("-pinloud", False),
                    prune_fn=remove_served_chat,
                )
                prune_note = f" | Cleaned `{pruned_c}` dead chats." if pruned_c else ""
                await safe_reply_text(
                    message,
                    f"**Broadcasted to {sent} chats and pinned in {pin_count} chats.{prune_note}**"
                )

            if flags.get("-user", False):
                try:
                    users = await get_served_users(dm_only=True)
                except TypeError:
                    users = await get_served_users()
                user_ids = [int(u["user_id"]) for u in users]
                susr, _, pruned_u = await execute_broadcast_pass(
                    user_ids,
                    _send_target,
                    prune_fn=remove_served_user,
                )
                prune_unote = f" | Cleaned `{pruned_u}` blocked/deactivated users." if pruned_u else ""
                await safe_reply_text(message, f"**Broadcasted to {susr} users.{prune_unote}**")

        finally:
            IS_BROADCASTING = False


@app.on_message(filters.command(["exportdb", "backupdb"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def export_database(client, message):
    status_msg = await safe_reply_text(message, "⏳ **Exporting database, please wait...**")
    buf_name = f"db_backup_{int(time.time())}.json"
    try:
        from nexichat.database import chatbot as cb_mod
        from nexichat.database.cold_store import count_cold_entries
        if not cb_mod._cache_loaded:
            await cb_mod.load_replies_cache()
        served_users = await get_served_users()
        served_chats = await get_served_chats()
        cold_replies_cnt, cold_qa_cnt = count_cold_entries()
        vivid_profiles = {
            str(k): {
                pk: pv for pk, pv in v.items()
                if pk in ("user_id", "name", "username", "interactions", "relationship_stage", "topics", "facts", "diary_card", "created_at", "last_seen")
            }
            for k, v in getattr(cb_mod, "_user_vivid_memory", {}).items()
            if isinstance(v, dict)
        }
        try:
            from nexichat.database.sudoers import get_sudoers
            sudoers_list = await get_sudoers()
        except Exception:
            sudoers_list = []

        backup_data = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "stats": {
                "served_users_count": len(served_users),
                "served_chats_count": len(served_chats),
                "qa_memory_count": len(cb_mod._qa_cache),
                "nicknames_count": len(cb_mod._nicknames_cache),
                "stickers_count": len(cb_mod._stickers_cache),
                "learned_replies_count": len(cb_mod._replies_cache),
                "vivid_profiles_count": len(vivid_profiles),
                "cold_replies_count": cold_replies_cnt,
                "cold_qa_count": cold_qa_cnt,
                "sudoers_count": len(sudoers_list),
            },
            "qa_memory": dict(cb_mod._qa_cache),
            "learned_replies": [
                {rk: rv for rk, rv in r.items() if rk != "_id"}
                for r in cb_mod._replies_cache if isinstance(r, dict)
            ],
            "nicknames": {str(k): v for k, v in cb_mod._nicknames_cache.items()},
            "stickers": list(cb_mod._stickers_cache),
            "vivid_profiles": vivid_profiles,
            "sudoers": sudoers_list,
            "served_users": [u.get("user_id") for u in served_users if isinstance(u, dict)],
            "served_chats": [c.get("chat_id") for c in served_chats if isinstance(c, dict)],
        }

        raw_bytes = json.dumps(backup_data, indent=2, ensure_ascii=False).encode("utf-8")
        buf = io.BytesIO(raw_bytes)
        buf.name = buf_name

        await message.reply_document(
            document=buf,
            file_name=buf_name,
            caption=(
                f"📁 **VIP Database Backup**\n\n"
                f"👥 Users: {len(served_users)}\n"
                f"💬 Chats: {len(served_chats)}\n"
                f"🧠 Q&A Learned: {len(cb_mod._qa_cache)} (Cold: {cold_qa_cnt})\n"
                f"💖 Nicknames: {len(cb_mod._nicknames_cache)}\n\n"
                f"👑 **Owner Backup Complete (Zero-Disk Stream)!**"
            )
        )
        if status_msg:
            try:
                await status_msg.delete()
            except Exception:
                pass
    except Exception as e:
        await safe_edit_text(status_msg, f"❌ **Export failed:** `{escape_code(e)}`", fallback_message=message)

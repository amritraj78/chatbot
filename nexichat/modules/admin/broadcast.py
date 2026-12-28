import asyncio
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
import time
import json
import logging
from datetime import datetime, timedelta, timezone
from pyrogram import Client, filters
from pyrogram.types import Message

from config import OWNER_ID
from nexichat import nexichat as app, SUDOERS
from nexichat.ai.chat_flow import execute_broadcast_pass
from nexichat.utils.tg_compat import escape_code, get_msg_text, redact_secrets, safe_edit_text, safe_reply_text
from nexichat.database.chats import get_served_chats, remove_served_chat
from nexichat.database.users import get_served_users, remove_served_user

logger = logging.getLogger(__name__)

AUTO_SLEEP = 5
IS_BROADCASTING = False
from nexichat.utils.cache_utils import LoopLockRegistry
_broadcast_locks = LoopLockRegistry()

_FLAG_TOKENS = {"-pin", "-pinloud", "-nogroup", "-user", "-group"}
_export_db_locks = LoopLockRegistry()
_EXPORT_DB_IN_FLIGHT = False


def _parse_broadcast_flags(raw_args: str):
    """Parse leading whitespace-delimited broadcast flags only (never strip mid-message text — T1-13)."""
    s = str(raw_args or "")
    flags = dict.fromkeys(_FLAG_TOKENS, False)
    pos = 0
    n = len(s)
    while pos < n:
        while pos < n and s[pos].isspace():
            pos += 1
        if pos >= n:
            break
        end = pos
        while end < n and not s[end].isspace():
            end += 1
        tok = s[pos:end]
        if tok == "--":
            pos = end
            break
        low = tok.lower()
        if low in _FLAG_TOKENS:
            flags[low] = True
            pos = end
        else:
            break
    cleaned_text = s[pos:].strip()
    return flags, cleaned_text


def _extract_valid_ids(docs, field: str, *, exclude_id=None) -> list:
    out = []
    seen = set()
    for doc in docs or []:
        if not isinstance(doc, dict):
            continue
        raw = doc.get(field)
        if raw is None or isinstance(raw, bool):
            continue
        try:
            val = int(raw)
        except (TypeError, ValueError):
            continue
        if exclude_id is not None and val == exclude_id:
            continue
        if val in seen:
            continue
        seen.add(val)
        out.append(val)
    return out


@app.on_message(filters.command(["broadcast", "gcast"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def broadcast_message(client: Client, message: Message):
    global IS_BROADCASTING
    if IS_BROADCASTING:
        return await safe_reply_text(
            message,
            "A broadcast is already in progress. Please wait for it to complete."
        )

    async with _broadcast_locks.acquire("main"):
        if IS_BROADCASTING:
            return await safe_reply_text(
                message,
                "A broadcast is already in progress. Please wait for it to complete."
            )
        IS_BROADCASTING = True
        try:
            raw_text = get_msg_text(message).strip()
            parts = raw_text.split(None, 1)
            raw_arg = parts[1].strip() if len(parts) > 1 else ""
            flags, clean_query = _parse_broadcast_flags(raw_arg)

            if message.reply_to_message:
                broadcast_content = message.reply_to_message
                broadcast_type = "reply"
            else:
                if not clean_query:
                    return await safe_reply_text(
                        message,
                        "**Please provide a valid text message or reply to a message.**\n\n"
                        "**Flags:** `-pin`, `-pinloud`, `-nogroup`, `-user`, `-group`"
                    )
                broadcast_content = clean_query
                broadcast_type = "text"

            await safe_reply_text(message, "**Started broadcasting...**")

            async def _send_target(target_id: int):
                if broadcast_type == "reply":
                    m = await asyncio.wait_for(
                        client.forward_messages(
                            target_id, message.chat.id, [broadcast_content.id]
                        ),
                        timeout=15.0,
                    )
                    return m[0] if isinstance(m, list) and m else m
                return await asyncio.wait_for(
                    client.send_message(target_id, text=broadcast_content),
                    timeout=15.0,
                )

            _me_bc = getattr(client, "me", None)
            if _me_bc is None:
                try:
                    from nexichat.utils.tg_compat import safe_get_me
                    _me_bc = await safe_get_me(client)
                except Exception:
                    _me_bc = None
            main_sender_id = getattr(_me_bc, "id", None)

            if not flags.get("-nogroup", False) and (not flags.get("-user", False) or flags.get("-group", False)):
                chats = await get_served_chats()
                chat_ids = _extract_valid_ids(chats, "chat_id", exclude_id=message.chat.id)
                sent, pin_count, pruned_c = await execute_broadcast_pass(
                    chat_ids,
                    _send_target,
                    pin=flags.get("-pin", False),
                    pin_loud=flags.get("-pinloud", False),
                    prune_fn=remove_served_chat,
                    sender_id=main_sender_id,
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
                user_ids = _extract_valid_ids(users, "user_id")
                from nexichat.ai.stop_forget_guard import is_user_stop_cooldown_active, log_stop_forget_event
                _bc_bid = main_sender_id or 0
                _eligible_uids = []
                _skipped_cd = 0
                for _u in user_ids:
                    if is_user_stop_cooldown_active(_bc_bid, _u, _u) or (
                        _bc_bid != 0 and is_user_stop_cooldown_active(0, _u, _u)
                    ):
                        _skipped_cd += 1
                        log_stop_forget_event(
                            "broadcast_skipped_cooldown",
                            bot_id=_bc_bid,
                            chat_id=_u,
                            user_id=_u,
                            reason="stop_cooldown_active",
                        )
                    else:
                        _eligible_uids.append(_u)
                susr, _, pruned_u = await execute_broadcast_pass(
                    _eligible_uids,
                    _send_target,
                    prune_fn=remove_served_user,
                    sender_id=main_sender_id,
                )
                prune_unote = f" | Cleaned `{pruned_u}` blocked/deactivated users." if pruned_u else ""
                cd_unote = f" | Skipped `{_skipped_cd}` cooldown users." if _skipped_cd else ""
                await safe_reply_text(message, f"**Broadcasted to {susr} users.{prune_unote}{cd_unote}**")

        finally:
            IS_BROADCASTING = False


@app.on_message(filters.command(["exportdb", "backupdb"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def export_database(client, message):
    from nexichat.ai.chat_flow import is_private_chat
    if not is_private_chat(message):
        return await safe_reply_text(
            message,
            "🔒 **Security:** `/exportdb` can only be run in Private DM to prevent leaking database backups in groups.",
            quote=True,
        )
    global _EXPORT_DB_IN_FLIGHT
    if _EXPORT_DB_IN_FLIGHT:
        return await safe_reply_text(message, "⏳ **A database export is already running. Please wait for it to finish.**")
    _EXPORT_DB_IN_FLIGHT = True
    status_msg = None
    buf_name = f"db_backup_{int(time.time())}.json"
    try:
        status_msg = await safe_reply_text(message, "⏳ **Exporting database, please wait...**")
        from nexichat.database import chatbot as cb_mod
        from nexichat.database.cold_store import count_cold_entries
        if not cb_mod._cache_loaded:
            await cb_mod.load_replies_cache()
        served_users = await asyncio.wait_for(get_served_users(), timeout=10.0)
        served_chats = await asyncio.wait_for(get_served_chats(), timeout=10.0)
        cold_replies_cnt, cold_qa_cnt = await asyncio.wait_for(asyncio.to_thread(count_cold_entries), timeout=8.0)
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
            "timestamp": datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat(),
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

        raw_bytes = await asyncio.wait_for(asyncio.to_thread(lambda: json.dumps(backup_data, indent=2, ensure_ascii=False, default=str).encode("utf-8")), timeout=15.0)
        buf = io.BytesIO(raw_bytes)
        buf.name = buf_name

        await asyncio.wait_for(
            message.reply_document(
                document=buf,
                file_name=buf_name,
                caption=(
                    f"📁 **VIP Database Backup**\n\n"
                    f"👥 Users: {len(served_users)}\n"
                    f"💬 Chats: {len(served_chats)}\n"
                    f"🧠 Q&A Learned: {len(cb_mod._qa_cache)} (Cold: {cold_qa_cnt})\n"
                    f"💖 Nicknames: {len(cb_mod._nicknames_cache)}\n\n"
                    f"👑 **Owner Backup Complete (Zero-Disk Stream)!**"
                ),
            ),
            timeout=30.0,
        )
        if status_msg:
            try:
                await status_msg.delete()
            except Exception:
                pass
    except Exception as e:
        await safe_edit_text(status_msg, f"❌ **Export failed:** `{escape_code(redact_secrets(str(e)))}`", fallback_message=message)
    finally:
        _EXPORT_DB_IN_FLIGHT = False


def _get_bc_evolve_keyboard():
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from nexichat.healing.broadcast_evolution import is_broadcast_auto_evolve_enabled

    auto_on = is_broadcast_auto_evolve_enabled()
    lbl = "⚙️ Broadcast AUTO: ON (Switch OFF)" if auto_on else "⚙️ Broadcast AUTO: OFF (Switch ON)"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(lbl, callback_data="sentinel_bcevo_auto")],
            [
                InlineKeyboardButton("🩺 Self-Heal Broadcast", callback_data="sentinel_bcevo_heal"),
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_bcevo_refresh"),
            ],
            [InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")],
        ]
    )


@app.on_message(filters.command(["bcevolve", "bcauto", "bcheal"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def broadcast_evolve_command(client: Client, message: Message):
    """Owner/Sudo live Broadcast AUTO Self-Evolution, Anti-Flood Pacing & Target Health panel."""
    from nexichat.healing.broadcast_evolution import (
        format_broadcast_evolve_report,
        run_broadcast_self_heal,
        set_broadcast_auto_evolve,
    )

    notice = ""
    parts = get_msg_text(message).strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("auto", "on", "enable"):
            set_broadcast_auto_evolve(True)
            notice = "Broadcast AUTO Self-Evolution ON kar diya gaya."
        elif sub in ("off", "disable", "manual"):
            set_broadcast_auto_evolve(False)
            notice = "Broadcast AUTO Self-Evolution MANUAL (OFF) kar diya gaya."
        elif sub in ("heal", "prune"):
            res = run_broadcast_self_heal()
            notice = f"Broadcast Self-Heal done (quarantines_cleared={res['quarantines_cleared']}, concurrency={res['concurrency']})."
    await safe_reply_text(
        message,
        format_broadcast_evolve_report(notice=notice),
        reply_markup=_get_bc_evolve_keyboard(),
    )


@app.on_callback_query(filters.regex(r"^sentinel_bcevo_"))
async def broadcast_evolve_callback(client: Client, query):
    from nexichat.healing.broadcast_evolution import (
        format_broadcast_evolve_report,
        is_broadcast_auto_evolve_enabled,
        run_broadcast_self_heal,
        set_broadcast_auto_evolve,
    )
    from nexichat.utils.tg_compat import safe_answer_callback

    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)

    act = query.data
    notice = ""
    toast = "Refreshed! 🔄"
    if act == "sentinel_bcevo_auto":
        st = set_broadcast_auto_evolve(not is_broadcast_auto_evolve_enabled())
        lbl = "AUTO (ON)" if st else "MANUAL (OFF)"
        notice = f"Broadcast Mode switched to {lbl}."
        toast = f"Broadcast Mode: {lbl} ⚙️"
    elif act == "sentinel_bcevo_heal":
        res = run_broadcast_self_heal()
        notice = f"Broadcast Self-Heal done (cleared={res['quarantines_cleared']}, conc={res['concurrency']})."
        toast = "Broadcast Self-Healed! 🩺"

    await safe_answer_callback(query, toast, show_alert=False)
    if query.message:
        await safe_edit_text(
            query.message,
            format_broadcast_evolve_report(notice=notice),
            reply_markup=_get_bc_evolve_keyboard(),
            fallback_message=query.message,
        )

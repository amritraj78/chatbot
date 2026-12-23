import asyncio
import io
import re
import time
import json
import logging
from datetime import datetime, timedelta, timezone
from pyrogram import Client, filters
from pyrogram.types import Message

from config import OWNER_ID
from nexichat.ai.chat_flow import execute_broadcast_pass
from nexichat.utils.tg_compat import (
    escape_code,
    get_msg_arg,
    get_msg_text,
    safe_edit_text,
    is_userbot_me,
    redact_secrets,
    safe_get_me,
    safe_reply_text,
    safe_send_message,
)
from nexichat.mplugin.helpers import is_strict_clone_owner
from nexichat.database.clonestats import (
    get_served_cchats,
    get_served_cusers,
    remove_served_cchat,
    remove_served_cuser,
)

logger = logging.getLogger(__name__)

ACTIVE_BROADCASTS = {}


def _parse_broadcast_flags(raw_args: str):
    """Parse exact whitespace-delimited broadcast flags without substring collisions."""
    tokens = raw_args.split()
    valid_flags = {"-pin", "-pinloud", "-nogroup", "-user"}
    flags = dict.fromkeys(valid_flags, False)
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


def _extract_valid_ids(docs, field: str, *, exclude_id=None) -> list:
    out = []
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
        out.append(val)
    return out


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
        if is_userbot_me(bot_me):
            return
        await safe_reply_text(message, "You don't have permission to use this command on this bot.")
        return

    if is_userbot_me(bot_me):
        from nexichat.healing.userbot_shield import userbot_shield
        paused, p_reason, p_rem = userbot_shield.is_paused(bot_id)
        if paused:
            return await safe_reply_text(
                message,
                f"🛡️ **Userbot Anti-Ban Shield active ({p_reason}, `{int(p_rem)}s` left).** Broadcast blocked to protect account.",
            )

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
                m = await asyncio.wait_for(
                    client.forward_messages(
                        target_id, message.chat.id, [broadcast_content.id]
                    ),
                    timeout=15.0,
                )
                return m[0] if isinstance(m, list) and m else m
            return await asyncio.wait_for(
                safe_send_message(client, target_id, broadcast_content),
                timeout=15.0,
            )

        if not flags.get("-nogroup", False):
            chats = await get_served_cchats(bot_id)
            chat_ids = _extract_valid_ids(chats, "chat_id", exclude_id=message.chat.id)
            sent, pin_count, pruned_c = await execute_broadcast_pass(
                chat_ids,
                _send_target,
                pin=flags.get("-pin", False),
                pin_loud=flags.get("-pinloud", False),
                prune_fn=lambda cid: remove_served_cchat(bot_id, cid),
            )
            prune_note = f" | Cleaned `{pruned_c}` dead chats." if pruned_c else ""
            await safe_reply_text(
                message,
                f"**Broadcasted to {sent} chats and pinned in {pin_count} chats.{prune_note}**",
            )

        if flags.get("-user", False):
            try:
                users = await get_served_cusers(bot_id, dm_only=True)
            except TypeError:
                users = await get_served_cusers(bot_id)
            user_ids = _extract_valid_ids(users, "user_id")
            susr, _, pruned_u = await execute_broadcast_pass(
                user_ids,
                _send_target,
                prune_fn=lambda uid: remove_served_cuser(bot_id, uid),
            )
            prune_unote = f" | Cleaned `{pruned_u}` blocked/deactivated users." if pruned_u else ""
            await safe_reply_text(message, f"**Broadcasted to {susr} users.{prune_unote}**")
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
        if is_userbot_me(bot_me):
            return
        await safe_reply_text(message, "You don't have permission to use this command.")
        return

    status_msg = await safe_reply_text(message, "⏳ **Exporting clone database, please wait...**")
    buf_name = f"clone_db_backup_{bot_id}_{int(time.time())}.json"
    try:
        from nexichat.database import chatbot as cb_mod
        if not cb_mod._cache_loaded:
            await cb_mod.load_replies_cache()

        served_users = await asyncio.wait_for(get_served_cusers(bot_id), timeout=10.0)
        served_chats = await asyncio.wait_for(get_served_cchats(bot_id), timeout=10.0)

        bot_stickers_map = getattr(cb_mod, "_bot_stickers_cache", {})
        clone_stickers = list(bot_stickers_map.get(bot_id, []))
        clone_nicknames = {}
        for key, nick in cb_mod._nicknames_cache.items():
            if isinstance(key, tuple) and len(key) == 2 and key[0] == bot_id:
                clone_nicknames[str(key[1])] = nick

        backup_data = {
            "timestamp": datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat(),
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

        raw_bytes = await asyncio.wait_for(asyncio.to_thread(lambda: json.dumps(backup_data, indent=2, ensure_ascii=False, default=str).encode("utf-8")), timeout=15.0)
        buf = io.BytesIO(raw_bytes)
        buf.name = buf_name

        await asyncio.wait_for(
            message.reply_document(
                document=buf,
                file_name=buf_name,
                caption=(
                    f"📁 **Clone VIP Database Backup**\n\n"
                    f"👥 Users: {len(served_users)}\n"
                    f"💬 Chats: {len(served_chats)}\n"
                    f"🎭 Stickers: {len(clone_stickers)}\n"
                    f"💖 Nicknames: {len(clone_nicknames)}\n\n"
                    f"👑 **Backup Complete (Zero-Disk Stream)!**"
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
        safe_err = escape_code(redact_secrets(str(e)))
        if status_msg:
            await safe_edit_text(status_msg, f"❌ **Export failed:** `{safe_err}`", fallback_message=message)
        else:
            await safe_reply_text(message, f"❌ **Export failed:** `{safe_err}`")


@Client.on_message(filters.command(["bcevolve", "bcauto", "bcheal"]))
async def clone_broadcast_evolve_command(client: Client, message: Message):
    """Clone parity command for /bcevolve Broadcast AUTO Self-Evolution dashboard."""
    from nexichat.healing.broadcast_evolution import (
        format_broadcast_evolve_report,
        run_broadcast_self_heal,
        set_broadcast_auto_evolve,
    )
    from nexichat.modules.admin.broadcast import _get_bc_evolve_keyboard
    from nexichat.utils.tg_compat import is_userbot_me

    bot_me = await safe_get_me(client)
    uid = message.from_user.id if message.from_user else 0
    from nexichat import SUDOERS
    from nexichat.mplugin.helpers import is_owner
    is_host_admin = bool(uid and (uid == int(OWNER_ID) or uid in SUDOERS))
    is_allowed = is_host_admin or bool(bot_me and (uid == bot_me.id or await is_owner(bot_me.id, uid)))
    if not is_allowed:
        if is_userbot_me(bot_me):
            return
        return await safe_reply_text(message, "❌ **Only Bot/Clone Owner can open /bcevolve.**")
    notice = ""
    parts = get_msg_text(message).strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("auto", "on", "enable", "off", "disable", "manual", "heal", "prune") and not is_host_admin:
            return await safe_reply_text(message, "❌ **Only Host Owner/Sudoers can modify global Broadcast Auto-Evolution settings.**")
        if sub in ("auto", "on", "enable"):
            set_broadcast_auto_evolve(True)
            notice = "Broadcast AUTO Self-Evolution ON kar diya gaya."
        elif sub in ("off", "disable", "manual"):
            set_broadcast_auto_evolve(False)
            notice = "Broadcast AUTO Self-Evolution MANUAL (OFF) kar diya gaya."
        elif sub in ("heal", "prune"):
            res = run_broadcast_self_heal()
            notice = f"Broadcast Self-Heal done (cleared={res['quarantines_cleared']}, conc={res['concurrency']})."
    markup = None if is_userbot_me(bot_me) else _get_bc_evolve_keyboard()
    await safe_reply_text(message, format_broadcast_evolve_report(notice=notice), reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^sentinel_bcevo_"))
async def clone_broadcast_evolve_callback(client: Client, query):
    from nexichat.healing.broadcast_evolution import (
        format_broadcast_evolve_report,
        is_broadcast_auto_evolve_enabled,
        run_broadcast_self_heal,
        set_broadcast_auto_evolve,
    )
    from nexichat.modules.admin.broadcast import _get_bc_evolve_keyboard
    from nexichat.utils.tg_compat import safe_answer_callback

    bot_me = await safe_get_me(client)
    uid = query.from_user.id if query.from_user else 0
    from nexichat import SUDOERS
    from nexichat.mplugin.helpers import is_owner
    is_host_admin = bool(uid and (uid == int(OWNER_ID) or uid in SUDOERS))
    is_allowed = is_host_admin or bool(bot_me and (uid == bot_me.id or await is_owner(bot_me.id, uid)))
    if not is_allowed:
        return await safe_answer_callback(query, "Bot/Clone Owner only!", show_alert=True)

    act = query.data
    if act in ("sentinel_bcevo_auto", "sentinel_bcevo_heal") and not is_host_admin:
        return await safe_answer_callback(query, "Host Owner/Sudoers only!", show_alert=True)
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

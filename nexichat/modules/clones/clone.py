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
  Ye file Bot Cloning System (/clone, /cloned, /delclone) handle karti hai.
  Koi bhi user @BotFather se token bana kar /clone <token> bhejta hai, toh bot
  unke liye unka apna Reaction + AI Chatbot clone create kar deta hai jo 
  nexichat/mplugin se automatically chalne lagta hai!
================================================================================
"""

import logging
from nexichat.utils.tg_compat import safe_env_int
import asyncio
import os
import hashlib
import time
from datetime import datetime, timedelta, timezone
_IST_CLONE = timezone(timedelta(hours=5, minutes=30))
from typing import Any, Dict, Optional, Tuple
from pyrogram import Client, filters
from pyrogram.enums import ChatType
from pyrogram.errors import PeerIdInvalid
from pyrogram.errors.exceptions.bad_request_400 import AccessTokenExpired, AccessTokenInvalid
from pyrogram.types import BotCommand
from config import API_HASH, API_ID, OWNER_ID
from nexichat import nexichat as app, SUDOERS, save_clonebot_owner, delete_clone_owner, save_idclonebot_owner
from nexichat import db as mongodb
from nexichat.utils.tg_compat import escape_code, escape_md, get_msg_arg, redact_secrets, safe_edit_text, safe_reply_text, safe_send_message, track_task
from nexichat.database.clonestats import get_served_cusers, get_served_cchats
from nexichat.clones.vault import (
    CLONE_OP_LOCKS,
    check_clone_rate_limit,
    find_clone_by_secret,
    protect_clone_secret,
    release_clone_cap_slot,
    check_clone_caps,
    normalize_clone_owner_id,
    reserve_clone_cap_slot,
    try_reserve_clone_cap_slot,
    reveal_and_migrate_clone_secret,
    scrub_credential_message,
)

logger = logging.getLogger(__name__)

CLONES = set()
CLONE_CLIENTS = {}
USER_CLONES = {}
CLONE_STATS: Dict[Tuple[str, Any], Dict[str, Any]] = {}
cloneownerdb = mongodb.clone_owners
clonebotdb = mongodb.clonebotdb
cloneuserdb = mongodb.cloneuserdb


def mark_clone_online(kind: str, cid: Any, *, is_reconnect: bool = False) -> None:
    """Record clone/ID-clone connection timestamp and reconnect count."""
    if not cid:
        return
    now = time.time()
    key = (str(kind), cid)
    entry = CLONE_STATS.get(key)
    if entry is None:
        CLONE_STATS[key] = {
            "started_at": now,
            "last_ok_ts": now,
            "replies": 0,
            "reconnects": 1 if is_reconnect else 0,
        }
    else:
        entry["last_ok_ts"] = now
        if is_reconnect:
            entry["started_at"] = now
            entry["reconnects"] = int(entry.get("reconnects", 0)) + 1


def _schedule_userbot_unread_catchup(uc_client: Any, tag: str) -> None:
    """Schedule one background unread-DM catch-up sweep after userbot start/reconnect."""
    from config import is_env_true as _is_env_true
    if _is_env_true("TESTING") or not uc_client:
        return
    try:
        from nexichat.mplugin.chat.chatbot import catchup_userbot_unread_dms
        track_task(catchup_userbot_unread_dms(uc_client), name=f"ub_catchup_{tag}")
    except Exception as _ce:
        logger.debug(f"Userbot unread catch-up schedule notice ({tag}): {_ce}")


def record_clone_reply_stat(cid: Any, *, is_userbot: bool = False) -> None:
    """Increment live reply counter for a cloned bot or ID clone."""
    if not cid:
        return
    kind = "id" if is_userbot else "bot"
    key = (kind, cid)
    now = time.time()
    entry = CLONE_STATS.setdefault(key, {"started_at": now, "last_ok_ts": now, "replies": 0, "reconnects": 0})
    entry["replies"] = int(entry.get("replies", 0)) + 1
    entry["last_ok_ts"] = now


def _format_clone_uptime(started_at: float) -> str:
    secs = max(0, int(time.time() - float(started_at or time.time())))
    if secs < 60:
        return f"{secs}s"
    mins = secs // 60
    if mins < 60:
        return f"{mins}m"
    hrs = mins // 60
    if hrs < 24:
        return f"{hrs}h {mins % 60}m"
    return f"{hrs // 24}d {hrs % 24}h"


def get_clone_stat_summary(kind: str, cid: Any) -> str:
    """Return compact uptime/replies/reconnect badge for /clonestats & /idclones."""
    entry = CLONE_STATS.get((str(kind), cid))
    if not entry:
        return ""
    up = _format_clone_uptime(entry.get("started_at", time.time()))
    reps = int(entry.get("replies", 0))
    recons = int(entry.get("reconnects", 0))
    rc_part = f" | 🔁 `{recons}`" if recons > 0 else ""
    q_part = ""
    try:
        from nexichat.healing.clone_brain import clone_brain
        badge = clone_brain.get_clone_quality_badge(cid, kind)
        if badge:
            q_part = f" | {badge}"
    except Exception:
        logger.debug("suppressed error in %s", __name__, exc_info=True)
    return f"⏱️ `{up}` | 💬 `{reps}`{rc_part}{q_part}"


def _clone_commands():
    return [
        BotCommand("start", "Start the bot"),
        BotCommand("help", "Get the help menu"),
        BotCommand("reactions", "Toggle reactions (/reactions on|off)"),
        BotCommand("chatbot", "Toggle AI chatbot (/chatbot on|off)"),
        BotCommand("setname", "Set your custom nickname for AI"),
        BotCommand("forget", "Reset your own DM chat memory 🧹"),
        BotCommand("ask", "Ask AI any question"),
        BotCommand("afk", "Set AFK status 😴"),
        BotCommand("tagall", "Mention all members in batches 📢"),
        BotCommand("cancel", "Cancel tag-all process 🛑"),
        BotCommand("draw", "Free AI image generator"),
        BotCommand("welcome", "Toggle group welcome card"),
        BotCommand("profile", "View your VIP profile card"),
        BotCommand("security", "Group shield & antilink protection 🛡️"),
        BotCommand("antilink", "Toggle group anti-link security"),
        BotCommand("antispam", "Toggle group flood protector"),
        BotCommand("mode", "Control AI reply source (Owner)"),
        BotCommand("api", "Check AI API health & quota (Owner)"),
        BotCommand("dbstats", "Brain, Telegram DB & Key Shield stats (Owner)"),
        BotCommand("panel", "Live Master Control Panel (Owner) 🎛️"),
        BotCommand("syncdb", "Re-sync memories from Telegram DB (Owner)"),
        BotCommand("inspect", "Inspect user's 14d memory (Owner)"),
        BotCommand("teach", "Teach reply pair to Anshika (Owner)"),
        BotCommand("truth", "Fun spicy truth game"),
        BotCommand("dare", "Exciting dare game"),
        BotCommand("roast", "Playful roast card 🔥"),
        BotCommand("quote", "Generate quote card 📜"),
        BotCommand("shayri", "Poetic shayari generator"),
        BotCommand("joke", "Funny joke generator"),
        BotCommand("clone", "Make your own reaction bot"),
        BotCommand("idclone", "Make your ID clone via string session"),
        BotCommand("ping", "Check bot latency"),
        BotCommand("id", "Get user/chat ID"),
        BotCommand("stats", "Check bot stats"),
        BotCommand("exportdb", "Download DB backup"),
        BotCommand("gcast", "Broadcast message to groups/users"),
    ]


@app.on_message(filters.command(["clone", "host", "deploy"]))
async def clone_txt(client, message):
    if not message.from_user:
        return await safe_reply_text(message, "❌ **Anonymous admins/channels cannot clone bots.**")
    if not message.from_user:
        return
    user_id = message.from_user.id

    if len(message.command) > 1:
        bot_token = message.command[1].strip()
        if getattr(message.chat, "type", None) != ChatType.PRIVATE:
            try:
                await message.delete()
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)
            return await safe_reply_text(
                message,
                "🔒 **Security Alert:** Please send `/clone <bot_token>` ONLY in my Private DM (Inbox) so your token stays secret!"
            )

        msg_deleted = await scrub_credential_message(message)
        is_priv = (user_id == int(OWNER_ID)) or (user_id in SUDOERS)
        ok_rl, wait_s = check_clone_rate_limit(user_id, is_privileged=is_priv)
        if not ok_rl:
            return await safe_reply_text(message, f"⏳ **Please wait `{wait_s}s` before trying to clone again.**")

        try:
            enc_token, token_hash = protect_clone_secret(bot_token)
        except Exception as vault_err:
            return await safe_reply_text(message, f"⚠️ **Clone vault not configured:** `{escape_code(str(vault_err))}`")

        mi = await safe_reply_text(message, "Please wait while I check the bot token.")
        _tok_bid_str = str(bot_token or "").split(":", 1)[0].strip()
        _op_lock_key = f"bot_id:{_tok_bid_str}" if _tok_bid_str.isdigit() else f"bot:{token_hash}"
        async with CLONE_OP_LOCKS.acquire(_op_lock_key):
            try:
                existing_bot = await find_clone_by_secret(clonebotdb, bot_token, field="token", hash_field="token_hash")
            except Exception as _pre_err:
                logger.warning("Pre-start clone token lookup failed (fail-closed): %s", _pre_err)
                await safe_edit_text(mi, "⚠️ **Unable to verify bot ownership right now. Please retry shortly.**", fallback_message=message)
                return
            _ex_owner = normalize_clone_owner_id(existing_bot.get("user_id")) if existing_bot else None
            if existing_bot and _ex_owner not in (None, int(user_id)) and not is_priv:
                await safe_edit_text(mi, "🔒 **This bot is already registered by another user.**", fallback_message=message)
                return
            if existing_bot and existing_bot.get("bot_id") in CLONE_CLIENTS:
                warn = "" if msg_deleted else "\n⚠️ __Please delete your message containing the token from chat history.__"
                await safe_edit_text(mi, f"**🤖 Your bot is already cloned and running ✅**{warn}", fallback_message=message)
                return
            # N2-1/N2-10: Pre-start ownership check by numeric bot_id prefix (fail-closed on DB error, normalized owner)
            _pre_by_id = None
            if _tok_bid_str.isdigit():
                try:
                    _pre_by_id = await asyncio.wait_for(clonebotdb.find_one({"bot_id": int(_tok_bid_str)}), timeout=8.0)
                except Exception as _pre_id_err:
                    logger.warning("Pre-start clone bot_id lookup failed (fail-closed): %s", _pre_id_err)
                    await safe_edit_text(mi, "⚠️ **Unable to verify bot ownership right now. Please retry shortly.**", fallback_message=message)
                    return
                _pre_owner = normalize_clone_owner_id(_pre_by_id.get("user_id")) if _pre_by_id else None
                if _pre_by_id and _pre_owner not in (None, int(user_id)) and not is_priv:
                    await safe_edit_text(mi, "🔒 **This bot is already registered by another user.**", fallback_message=message)
                    return

            ai = None
            ai_registered = False
            async with reserve_clone_cap_slot(
                clonebotdb, user_id, kind="bot", is_privileged=is_priv, skip_reservation=bool(existing_bot or _pre_by_id), check_caps_fn=check_clone_caps
            ) as (ok_cap, cap_msg):
                if not ok_cap:
                    await safe_edit_text(mi, cap_msg, fallback_message=message)
                    return
                try:
                    ai = Client(
                        name=f"clone_{token_hash[:16]}",
                        api_id=API_ID,
                        api_hash=API_HASH,
                        bot_token=bot_token,
                        plugins={"root": "nexichat/mplugin"},
                        workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 2, low=1, high=12),
                        in_memory=True,
                    )
                    from nexichat.storage_engine.instance_lease import instance_leader_lease
                    if not instance_leader_lease.check_fencing_token(expected_token=instance_leader_lease.fencing_token):
                        return await safe_edit_text(mi, "⚠️ **This worker is in standby (leader lease fenced). Please retry in a moment.**", fallback_message=message)
                    await asyncio.wait_for(ai.start(), timeout=25.0)
                    bot = await asyncio.wait_for(ai.get_me(), timeout=15.0)
                    bot_id = bot.id
                    existing_by_id = await asyncio.wait_for(clonebotdb.find_one({"bot_id": bot_id}), timeout=8.0)
                    if existing_by_id and normalize_clone_owner_id(existing_by_id.get("user_id")) not in (None, int(user_id)) and not is_priv:
                        await safe_edit_text(mi, "🔒 **This bot is already registered by another user.**", fallback_message=message)
                        return
                    try:
                        await asyncio.wait_for(ai.set_bot_commands(_clone_commands()), timeout=10.0)
                    except Exception as cmd_err:
                        logger.debug(f"Clone set_bot_commands notice: {cmd_err}")

                    await safe_edit_text(mi, "**Cloning process started. Please wait for the bot to start.**", fallback_message=message)
                    details = {
                        "bot_id": bot.id,
                        "is_bot": True,
                        "user_id": user_id,
                        "name": bot.first_name or "Bot",
                        "token": enc_token,
                        "token_hash": token_hash,
                        "username": bot.username or "",
                    }
                    prev_doc = dict(existing_by_id) if isinstance(existing_by_id, dict) else (dict(existing_bot) if isinstance(existing_bot, dict) else None)
                    await asyncio.wait_for(clonebotdb.update_one({"bot_id": bot.id}, {"$set": details}, upsert=True), timeout=8.0)
                    try:
                        await save_clonebot_owner(bot_id, user_id)
                    except Exception:
                        try:
                            if prev_doc is not None:
                                prev_clean = {k: v for k, v in prev_doc.items() if k != "_id"}
                                await asyncio.wait_for(clonebotdb.update_one({"bot_id": bot.id}, {"$set": prev_clean}, upsert=True), timeout=6.0)
                            else:
                                await asyncio.wait_for(clonebotdb.delete_one({"bot_id": bot.id}), timeout=6.0)
                        except Exception:
                            logger.debug("suppressed clonebotdb rollback error", exc_info=True)
                        raise
                    old_bot_cli = CLONE_CLIENTS.get(bot.id)
                    if old_bot_cli and old_bot_cli is not ai:
                        try:
                            await asyncio.wait_for(old_bot_cli.stop(), timeout=5.0)
                        except Exception:
                            logger.debug("suppressed error in %s", __name__, exc_info=True)
                    CLONES.add(bot.id)
                    CLONE_CLIENTS[bot.id] = ai
                    ai_registered = True
                    mark_clone_online("bot", bot.id)
                except (AccessTokenExpired, AccessTokenInvalid):
                    await safe_edit_text(mi, "**Invalid bot token. Please provide a valid one.**", fallback_message=message)
                    return
                except Exception as e:
                    await safe_edit_text(mi, f"⚠️ **Error starting bot:**\n\n`{escape_code(redact_secrets(str(e)))}`\n\n**Forward this message to @Villanns for assistance**", fallback_message=message)
                    return
                finally:
                    if ai is not None and not ai_registered:
                        try:
                            await asyncio.wait_for(ai.stop(), timeout=5.0)
                        except Exception:
                            logger.debug("suppressed error in %s", __name__, exc_info=True)

        # N2-24: Registration already succeeded; isolate post-registration notifications as non-fatal warnings
        _notify_warn = ""
        try:
            cloned_bots_list = await asyncio.wait_for(clonebotdb.find().to_list(length=1000), timeout=10.0)
            total_clones = len(cloned_bots_list)
            await safe_send_message(
                app,
                int(OWNER_ID),
                f"**#New_Clone**\n\n**Bot:- @{bot.username}**\n\n**Owner ID:-** `{user_id}`\n\n**Total Cloned:-** {total_clones}",
                silent_errors=True,
            )
            try:
                from nexichat.database.telegram_db import send_to_telegram_db
                await send_to_telegram_db(
                    app,
                    f"✦ **#DATABASE #NEW_CLONE** ✦\n"
                    f"━━━━━━━━━━━━━━━━━━━━━\n"
                    f"🤖 **Bot:** @{bot.username}\n"
                    f"🆔 **Bot ID:** `{bot.id}`\n"
                    f"👤 **Cloned By User:** `{user_id}`\n"
                    f"📊 **Total Clones:** {total_clones}\n"
                    f"📅 **Date:** {datetime.now(_IST_CLONE).strftime('%Y-%m-%d %H:%M:%S')}\n"
                    f"━━━━━━━━━━━━━━━━━━━━━"
                )
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)
        except PeerIdInvalid:
            _notify_warn = f"\n\n⚠️ __Owner notification skipped: please start @{getattr(app, 'username', None) or 'bot'} from owner ID.__"
        except Exception as _notify_err:
            logger.warning("Post-registration clone notification warning (clone is running): %s", _notify_err)
            _notify_warn = "\n\n⚠️ __Non-fatal: owner/archive notification failed, but your clone is active and running.__"

        await safe_edit_text(
            mi,
            f"**Bot @{bot.username} has been successfully cloned and started ✅.**\n**Remove clone by :- /delclone**\n**Check all cloned bot list by:- /cloned**{_notify_warn}",
            fallback_message=message,
        )
    else:
        await safe_reply_text(message, "**Provide Bot Token after /clone Command from @Botfather in DM.**\n\n**Example:** `/clone <bot_token>`")



async def _enforce_clone_dm_only(message, cmd_label: str) -> bool:
    """R2-3: Enforce Private DM-only for sensitive clone management/listing commands without parsing or echoing args."""
    _ctype = getattr(getattr(message, "chat", None), "type", None)
    _is_priv = (_ctype == ChatType.PRIVATE) or (isinstance(_ctype, str) and _ctype.strip().lower() in ("private", "chattype.private"))
    if not _is_priv:
        try:
            await message.delete()
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)
        await safe_reply_text(
            message,
            f"🔒 **Security Alert:** Please use `{cmd_label}` ONLY in Private DM (Inbox), never in a group!",
            quote=False,
        )
        return True
    return False


@app.on_message(filters.command("cloned"))
async def list_cloned_bots(client, message):
    if await _enforce_clone_dm_only(message, "/cloned"):
        return
    try:
        uid = message.from_user.id if message.from_user else 0
        is_priv = (uid in SUDOERS or uid == int(OWNER_ID))
        cloned_bots = clonebotdb.find() if is_priv else clonebotdb.find({"user_id": uid})
        cloned_bots_list = await asyncio.wait_for(cloned_bots.to_list(length=1000), timeout=10.0)
        if not cloned_bots_list:
            await safe_reply_text(message, "No bots have been cloned yet.")
            return
        total_clones = len(cloned_bots_list)
        hdr = "**Total Cloned Bots:**" if is_priv else "**Your Cloned Bots:**"
        text = f"{hdr} {total_clones}\n\n"
        shown = 0
        for bot in cloned_bots_list[:25]:
            b_name = escape_md(bot.get("name", "Bot"))
            b_uname = escape_code(bot.get("username", "unknown"))
            text += f"**Bot ID:** `{bot.get('bot_id')}`\n"
            text += f"**Bot Name:** {b_name}\n"
            text += f"**Bot Username:** @{b_uname}\n\n"
            shown += 1
        if total_clones > shown:
            text += f"__...and {total_clones - shown} more clones.__"
        await safe_reply_text(message, text)
    except Exception as e:
        logging.exception(e)
        await safe_reply_text(message, "**An error occurred while listing cloned bots.**")


@app.on_message(filters.command(["clonestats", "cstats"]) & (filters.user(int(OWNER_ID))))
async def clone_fleet_stats_cmd(client, message):
    """Owner command: View detailed metrics of all cloned bots in the fleet."""
    try:
        _exact_total = None
        if hasattr(clonebotdb, "count_documents"):
            try:
                _exact_total = int(await asyncio.wait_for(clonebotdb.count_documents({}), timeout=6.0))
            except Exception:
                _exact_total = None
        cloned_bots = clonebotdb.find()
        cloned_bots_list = await asyncio.wait_for(cloned_bots.to_list(length=1001), timeout=10.0)
        if not cloned_bots_list:
            return await safe_reply_text(message, "ℹ️ **No bots are currently cloned.**")

        _clones_capped = len(cloned_bots_list) > 1000
        if _clones_capped:
            cloned_bots_list = cloned_bots_list[:1000]
        total_clones = _exact_total if _exact_total is not None else len(cloned_bots_list)
        total_clones_disp = f"{total_clones}+" if (_clones_capped and _exact_total is None) else str(total_clones)
        active_in_ram = len(CLONES)

        total_users = 0
        total_chats = 0
        lines = []

        _sem = asyncio.Semaphore(8)
        async def _fetch_one_stat(bdoc):
            _bid = bdoc.get("bot_id")
            _had_err = False
            async with _sem:
                try:
                    _u = len(await asyncio.wait_for(get_served_cusers(_bid), timeout=5.0))
                except Exception:
                    _u = None
                    _had_err = True
                try:
                    _c = len(await asyncio.wait_for(get_served_cchats(_bid), timeout=5.0))
                except Exception:
                    _c = None
                    _had_err = True
                return bdoc, _u, _c, _had_err

        # T1-27 / R5-Reg10: Fetch only the displayed top-15 rows (avoids 20s gather starvation on 100+ slow bots)
        displayed_bots = cloned_bots_list[:15]
        tasks = [track_task(_fetch_one_stat(b), name=f'clonestat_{i}') for i, b in enumerate(displayed_bots)]
        done, pending = await asyncio.wait(tasks, timeout=20.0)
        if pending:
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

        partial_failures = 0
        for bdoc, task in zip(displayed_bots, tasks, strict=True):
            if task in pending or task.cancelled():
                partial_failures += 1
                bot, b_users, b_chats, had_err = bdoc, None, None, True
            else:
                exc = task.exception()
                if exc is not None:
                    logger.debug("clonestats fetch error: %s", exc)
                    partial_failures += 1
                    bot, b_users, b_chats, had_err = bdoc, None, None, True
                else:
                    bot, b_users, b_chats, had_err = task.result()
                    if had_err:
                        partial_failures += 1

            bid = bot.get("bot_id")
            if isinstance(b_users, int):
                total_users += b_users
            if isinstance(b_chats, int):
                total_chats += b_chats
            is_live = "🟢 Live" if (bid in CLONE_CLIENTS and getattr(CLONE_CLIENTS[bid], "is_connected", False)) else ("🟡 Loaded" if bid in CLONES else "🔴 Idle")
            stat_badge = get_clone_stat_summary("bot", bid)
            stat_line = f"\n  {stat_badge}" if stat_badge else ""
            safe_uname = escape_md(str(bot.get("username") or "Bot").lstrip("@") or "Bot")
            u_disp = str(b_users) if isinstance(b_users, int) else "?"
            c_disp = str(b_chats) if isinstance(b_chats, int) else "?"
            lines.append(
                f"• @{safe_uname}\n"
                f"  🆔 `{bid}` | {is_live}\n"
                f"  👥 Users: `{u_disp}` | 💬 Chats: `{c_disp}`{stat_line}"
            )

        partial_note = f" *(partial — {partial_failures} unavailable)*" if partial_failures > 0 else ""
        shown_lines = lines[:15]
        extra_count = max(0, total_clones - len(shown_lines))
        trunc_note = f"\n…and `{extra_count}` more clone(s)" if extra_count > 0 else ""

        _scope_lbl = f" (top {len(shown_lines)} shown)" if extra_count > 0 else ""
        fleet_text = (
            f"🤖 **ᴄʟᴏɴᴇᴅ ғʟᴇᴇᴛ sᴛᴀᴛs**\n\n"
            f"• **ᴛᴏᴛᴀʟ ᴄʟᴏɴᴇs:** `{total_clones_disp}`\n"
            f"• **ᴀᴄᴛɪᴠᴇ ɪɴ ʀᴀᴍ:** `{active_in_ram}`\n"
            f"• **ᴄʟᴏɴᴇ ᴜsᴇʀs{_scope_lbl}:** `{total_users}`{partial_note}\n"
            f"• **ᴄʟᴏɴᴇ ᴄʜᴀᴛs{_scope_lbl}:** `{total_chats}`{partial_note}\n"
            f"• **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns) 👑\n\n"
            f"📋 **ᴄʟᴏɴᴇs ʟɪsᴛ:**\n"
            + "\n".join(shown_lines)
            + trunc_note
            + "\n\n💡 __All learned data auto-uploaded to Telegram DB!__"
        )
        await safe_reply_text(message, fleet_text)
    except Exception as e:
        logger.error(f"Error in clonestats: {e}")
        await safe_reply_text(message, f"❌ Failed to fetch fleet stats: `{escape_code(redact_secrets(str(e)))}`")


@app.on_message(
    filters.command(["deletecloned", "delcloned", "delclone", "deleteclone", "removeclone", "cancelclone"])
)
async def delete_cloned_bot(client, message):
    if await _enforce_clone_dm_only(message, "/delclone"):
        return
    try:
        if not message.from_user:
            return await safe_reply_text(message, "❌ **Anonymous admins/channels cannot delete clones.**")
        if len(message.command) < 2:
            await safe_reply_text(message, "**⚠️ Please provide the bot token or @username after `/delclone`.**")
            return

        arg = " ".join(message.command[1:]).strip()
        deleted_token_msg = False
        if ":" in arg and arg.split(":", 1)[0].isdigit():
            deleted_token_msg = await scrub_credential_message(message, also_scrub_reply=False)
        ok = None
        if deleted_token_msg:
            try:
                ok = await safe_send_message(client, message.chat.id, "**Checking the cloned bot...**")
            except TypeError:
                ok = None
        if ok is None:
            ok = await safe_reply_text(message, "**Checking the cloned bot...**")

        cloned_bot = await find_clone_by_secret(clonebotdb, arg, field="token", hash_field="token_hash")
        if not cloned_bot and arg.lstrip("-").isdigit():
            cloned_bot = await asyncio.wait_for(clonebotdb.find_one({"bot_id": int(arg)}), timeout=8.0)
        if not cloned_bot:
            uname = arg.lstrip("@").lower()
            all_bots = await asyncio.wait_for(clonebotdb.find().to_list(length=1000), timeout=10.0)
            for b in all_bots:
                if str(b.get("username", "")).lower() == uname:
                    cloned_bot = b
                    break

        if cloned_bot:
            if not message.from_user:
                return await safe_edit_text(ok, "❌ **Anonymous admins cannot delete clones. Run this from your user account.**", fallback_message=message)
            requester_id = message.from_user.id
            if (int(OWNER_ID or 0) <= 0 or requester_id != int(OWNER_ID)) and requester_id != normalize_clone_owner_id(cloned_bot.get("user_id")):
                return await safe_edit_text(ok, "❌ **No matching clone found that you are authorized to delete.**", fallback_message=message)

            bid = cloned_bot.get("bot_id")
            _fb_flt = (
                {"_id": cloned_bot["_id"]}
                if (bid is None and cloned_bot.get("_id") is not None)
                else ({"token": cloned_bot["token"]} if (bid is None and cloned_bot.get("token")) else None)
            )
            purge_res = await purge_clone_runtime_and_data("bot", bid, stop_client=True, delete_db_record=True, fallback_filter=_fb_flt)
            if purge_res.get("refused") or purge_res.get("stop_failed") or purge_res.get("errors"):
                _err_txt = ", ".join(str(x) for x in (purge_res.get("errors") or ["failed"]))
                return await safe_edit_text(
                    ok,
                    f"⚠️ **Could not cleanly stop/remove cloned bot:** `{escape_code(_err_txt)}`",
                    fallback_message=message,
                )

            await safe_edit_text(
                ok,
                "**🤖 Your cloned bot has been stopped and removed from the database ✅**",
                fallback_message=message,
            )
        else:
            await safe_edit_text(
                ok,
                "❌ **No matching clone found that you are authorized to delete.**",
                fallback_message=message,
            )
    except Exception as e:
        await safe_reply_text(message, f"**An error occurred while deleting the cloned bot:** `{escape_code(redact_secrets(str(e)))}`")
        logging.exception(e)

# ==============================================================================
#                      USER ID CLONE (PYROGRAM V2 STRING SESSION)
# ==============================================================================


@app.on_message(filters.command(["idclone", "cloneid", "userclone"]))
async def id_clone_txt(client, message):
    """Clone a Telegram user account using a Pyrogram v2 string session."""
    if not message.from_user:
        return await safe_reply_text(message, "❌ **Anonymous admins/channels cannot create an ID clone.**")

    session_string = None
    if len(message.command) > 1:
        raw_cmd_text = (message.text or message.caption or "").strip()
        cmd_parts = raw_cmd_text.split(None, 1)
        session_string = cmd_parts[1].strip() if len(cmd_parts) > 1 else ""
    elif message.reply_to_message and message.reply_to_message.text:
        session_string = message.reply_to_message.text.strip()

    if not session_string:
        return await safe_reply_text(
            message,
            "👤 **ɪᴅ ᴄʟᴏɴᴇ sᴇᴛᴜᴘ ɢᴜɪᴅᴇ**\n\n"
            "🌸 **What is ID Clone?**\n"
            "ID Clone connects your personal Telegram ID as an AI Userbot!\n"
            "Your ID will automatically chat, react with emojis, and play games.\n\n"
            "• **ʀᴇǫᴜɪʀᴇᴅ sᴇssɪᴏɴ:** `Pyrogram v2 (64-bit)`\n"
            "⚠️ __Telethon or Pyrogram v1 sessions are NOT supported!__\n\n"
            "📱 **ʜᴏᴡ ᴛᴏ ɢᴇᴛ sᴇssɪᴏɴ:**\n"
            "1. Bot: `python3 scripts/generate_session.py` (local) (Choose Pyrogram v2)\n"
            "2. Bot: `python3 scripts/generate_session.py` (local — NEVER share your session with third-party bots)\n"
            "3. Termux Script: Run `python3 generate_session.py`\n\n"
            "🚀 **ᴄᴏᴍᴍᴀɴᴅ ᴜsᴀɢᴇ:**\n"
            "`/idclone <your_pyrogram_v2_string_session>`\n\n"
            "🔒 __Your session message is immediately deleted from chat history & stored in private database for security!__"
        )

    # Privacy & Security: Immediately attempt to delete the message containing the sensitive string session (A31)
    msg_deleted = await scrub_credential_message(message)

    if getattr(message.chat, "type", None) != ChatType.PRIVATE:
        return await safe_reply_text(
            message,
            "🔒 **Security Alert:** Please send `/idclone <session>` ONLY in my Private DM (Inbox), never in a public group!"
        )

    if not message.from_user:
        return
    user_id = message.from_user.id
    is_priv = (user_id == int(OWNER_ID)) or (user_id in SUDOERS)
    ok_rl, wait_s = check_clone_rate_limit(user_id, is_privileged=is_priv)
    if not ok_rl:
        return await safe_reply_text(message, f"⏳ **Please wait `{wait_s}s` before trying to ID-clone again.**")

    try:
        enc_session, session_hash = protect_clone_secret(session_string)
    except Exception as vault_err:
        return await safe_reply_text(message, f"⚠️ **Clone vault not configured:** `{escape_code(str(vault_err))}`")

    mi = await safe_reply_text(message, "⏳ **Validating string session and starting ID Clone...**")
    user_client = None
    registered_uid = None
    id_cap_reserved = False
    try:
      async with CLONE_OP_LOCKS.acquire(f"id:{session_hash}"):
        try:
            existing_session_doc = await find_clone_by_secret(cloneuserdb, session_string, field="session", hash_field="session_hash")
        except Exception as _id_pre_err:
            logger.warning("Pre-start ID clone lookup failed (fail-closed): %s", _id_pre_err)
            return await safe_edit_text(mi, "⚠️ **Unable to verify session ownership right now. Please retry shortly.**", fallback_message=message)
        if existing_session_doc and normalize_clone_owner_id(existing_session_doc.get("cloned_by")) not in (None, int(user_id)) and not is_priv:
            return await safe_edit_text(mi, "🔒 **This account is already registered by another user.**", fallback_message=message)
        ok_cap, cap_msg, id_cap_reserved = await try_reserve_clone_cap_slot(
            cloneuserdb, user_id, kind="id", is_privileged=is_priv, skip_reservation=bool(existing_session_doc)
        )
        if not ok_cap:
            return await safe_edit_text(mi, cap_msg, fallback_message=message)

        # Only stop prior instance BEFORE start if it is the exact same session (prevents AUTH_KEY_DUPLICATED);
        # otherwise validate the new session first before stopping any existing client (A8/N2-2).
        _pre_stopped_old = None
        if existing_session_doc and existing_session_doc.get("session_hash") == session_hash:
            old_uid = existing_session_doc.get("user_id")
            if old_uid and old_uid in USER_CLONES:
                _pre_stopped_old = (old_uid, USER_CLONES[old_uid])
                try:
                    await asyncio.wait_for(USER_CLONES[old_uid].stop(), timeout=5.0)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
                USER_CLONES.pop(old_uid, None)

        user_client = Client(
            name=f"user_{user_id}_{int(asyncio.get_running_loop().time())}",
            api_id=API_ID,
            api_hash=API_HASH,
            session_string=session_string,
            plugins={"root": "nexichat/mplugin"},
            workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 2, low=1, high=12),
            in_memory=True
        )
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        if not instance_leader_lease.check_fencing_token(expected_token=instance_leader_lease.fencing_token):
            return await safe_edit_text(mi, "⚠️ **This worker is in standby (leader lease fenced). Please retry in a moment.**", fallback_message=message)
        await asyncio.wait_for(user_client.start(), timeout=25.0)
        me = await asyncio.wait_for(user_client.get_me(), timeout=12.0)

        if getattr(me, "is_bot", False):
            await asyncio.wait_for(user_client.stop(), timeout=5.0)
            user_client = None
            return await safe_edit_text(
                mi,
                f"❌ **This string session belongs to a Bot (@{me.username})!**\n"
                "For bots, please use `/clone <bot_token>` instead.",
                fallback_message=message,
            )

        existing_by_uid = await asyncio.wait_for(cloneuserdb.find_one({"user_id": me.id}), timeout=8.0)
        if existing_by_uid and normalize_clone_owner_id(existing_by_uid.get("cloned_by")) not in (None, int(user_id)) and not is_priv:
            await asyncio.wait_for(user_client.stop(), timeout=5.0)
            user_client = None
            return await safe_edit_text(mi, "🔒 **This account is already registered by another user.**", fallback_message=message)

        details = {
            "user_id": me.id,
            "cloned_by": user_id,
            "name": me.first_name or "User",
            "username": me.username or "",
            "session": enc_session,
            "session_hash": session_hash,
            "is_bot": False,
            "cloned_at": datetime.now(_IST_CLONE).strftime("%Y-%m-%d %H:%M:%S")
        }
        prev_id_doc = dict(existing_by_uid) if isinstance(existing_by_uid, dict) else (dict(existing_session_doc) if isinstance(existing_session_doc, dict) else None)
        try:
            await asyncio.wait_for(cloneuserdb.update_one({"user_id": me.id}, {"$set": details}, upsert=True), timeout=8.0)
            await save_idclonebot_owner(me.id, user_id)
        except Exception:
            try:
                if prev_id_doc is not None:
                    prev_clean = {k: v for k, v in prev_id_doc.items() if k != "_id"}
                    await asyncio.wait_for(cloneuserdb.update_one({"user_id": me.id}, {"$set": prev_clean}, upsert=True), timeout=6.0)
                else:
                    await asyncio.wait_for(cloneuserdb.delete_one({"user_id": me.id}), timeout=6.0)
            except Exception:
                logger.debug("suppressed cloneuserdb rollback error", exc_info=True)
            if _pre_stopped_old is not None:
                _rb_uid, _rb_cli = _pre_stopped_old
                try:
                    await asyncio.wait_for(_rb_cli.start(), timeout=10.0)
                    USER_CLONES[_rb_uid] = _rb_cli
                except Exception:
                    logger.debug("suppressed pre-stopped id clone restart rollback error", exc_info=True)
            raise
        old_client = USER_CLONES.get(me.id)
        if old_client and old_client is not user_client:
            try:
                await asyncio.wait_for(old_client.stop(), timeout=5.0)
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)
        USER_CLONES[me.id] = user_client
        try:
            from nexichat.utils.tg_compat import log_clone_identity_once
            log_clone_identity_once(logging.getLogger(__name__), me, stage="boot")
        except Exception:
            logger.debug("suppressed clone identity log error", exc_info=True)
        registered_uid = me.id
        mark_clone_online("id", me.id)
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            userbot_shield.register_session_start(me.id)
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)
        _schedule_userbot_unread_catchup(user_client, str(me.id))

        cloned_users_list = await asyncio.wait_for(cloneuserdb.find().to_list(length=1000), timeout=10.0)
        total_users = len(cloned_users_list)

        # Log to Telegram Cloud DB
        try:
            from nexichat.database.telegram_db import send_to_telegram_db
            await send_to_telegram_db(
                app,
                f"✦ **#DATABASE #NEW_ID_CLONE** ✦\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"👤 **Account:** {escape_md(me.first_name or 'User')} (@{me.username or 'None'})\n"
                f"🆔 **User ID:** `{me.id}`\n"
                f"👑 **Cloned By:** `{user_id}`\n"
                f"📊 **Total ID Clones:** `{total_users}`\n"
                f"📅 **Date:** {datetime.now(_IST_CLONE).strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"━━━━━━━━━━━━━━━━━━━━━"
            )
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)

        # Notify Owner
        await safe_send_message(
            app,
            int(OWNER_ID),
            f"**#New_ID_Clone**\n\n"
            f"👤 **User:** {escape_md(me.first_name or 'User')} (@{me.username or 'None'})\n"
            f"🆔 **User ID:** `{me.id}`\n"
            f"👑 **Cloned By:** `{user_id}`\n"
            f"📊 **Total ID Clones:** {total_users}",
            silent_errors=True,
        )

        user_tag = f"@{me.username}" if me.username else escape_md(me.first_name or "User")
        await safe_edit_text(
            mi,
            f"👤 **ɪᴅ ᴄʟᴏɴᴇ ᴀᴄᴛɪᴠᴀᴛᴇᴅ**\n\n"
            f"🌸 **Congratulations! Your ID Clone is LIVE!** ⚡\n\n"
            f"• **ᴀᴄᴄᴏᴜɴᴛ:** {user_tag}\n"
            f"• **ᴜsᴇʀ ɪᴅ:** `{me.id}`\n"
            f"• **ᴘᴇʀsᴏɴᴀ:** Anshika Realistic Human Girl\n"
            f"• **ᴍᴏᴅᴇ:** DM & Group Mention/Reply Assistant\n"
            f"• **sᴛᴀᴛᴜs:** 🟢 Online & Active\n\n"
            f"⚙️ **ᴄᴏᴍᴍᴀɴᴅs:**\n"
            f"• `/delidclone` - Stop & delete ID clone\n"
            f"• `/idclones` - View active ID clones\n"
            f"• `/reactions on/off` - Toggle reacts\n\n"
            f"💡 __Your account is now chatting autonomously!__" + ("" if msg_deleted else "\n⚠️ __Please delete your message containing the session string from chat history.__"),
            fallback_message=message,
        )

    except Exception as e:
        if user_client is not None and registered_uid is None:
            try:
                await asyncio.wait_for(user_client.stop(), timeout=5.0)
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)
        logging.warning(f"Error while ID cloning user {user_id}: {type(e).__name__}")
        err_msg = str(e)
        if "session" in err_msg.lower() or "base64" in err_msg.lower() or "codec" in err_msg.lower():
            err_msg = "Invalid Pyrogram v2 string session format. Ensure you generated a Pyrogram v2 session."
        await safe_edit_text(mi, f"❌ **Failed to start ID Clone:**\n`{escape_code(redact_secrets(str(err_msg)))}`\n\n**Contact @Villanns for support.**", fallback_message=message)
    finally:
        if id_cap_reserved:
            await release_clone_cap_slot("id", user_id)


@app.on_message(filters.command(["delidclone", "deleteidclone", "delid", "removeidclone"]))
async def del_id_clone_txt(client, message):
    """Stop and delete a user ID clone."""
    if await _enforce_clone_dm_only(message, "/delidclone"):
        return
    try:
        if not message.from_user:
            return await safe_reply_text(message, "❌ **Anonymous admins/channels cannot delete ID clones.**")
        user_id = message.from_user.id
        target_uid = None

        if len(message.command) > 1:
            arg = get_msg_arg(message)
            if arg.lstrip("-").isdigit():
                target_uid = int(arg)
            else:
                try:
                    await message.delete()
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
                doc = await find_clone_by_secret(cloneuserdb, arg, field="session", hash_field="session_hash")
                if not doc:
                    uname = arg.lstrip("@").lower()
                    all_u = await asyncio.wait_for(cloneuserdb.find().to_list(length=1000), timeout=10.0)
                    for u_doc in all_u:
                        if str(u_doc.get("username", "")).lower() == uname:
                            doc = u_doc
                            break
                if doc:
                    target_uid = doc.get("user_id")
        else:
            target_uid = user_id

        if target_uid is None:
            return await safe_reply_text(message, "❌ **No matching clone found that you are authorized to delete.**")

        clone_doc = await asyncio.wait_for(cloneuserdb.find_one({"user_id": target_uid}), timeout=8.0)
        if not clone_doc:
            clone_doc = await asyncio.wait_for(cloneuserdb.find_one({"cloned_by": target_uid}), timeout=8.0)

        if not clone_doc:
            return await safe_reply_text(message, "❌ **No matching clone found that you are authorized to delete.**")

        if (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID)) and user_id != normalize_clone_owner_id(clone_doc.get("cloned_by")) and user_id != normalize_clone_owner_id(clone_doc.get("user_id")):
            return await safe_reply_text(message, "❌ **No matching clone found that you are authorized to delete.**")

        uid = clone_doc["user_id"]
        purge_res = await purge_clone_runtime_and_data("id", uid, stop_client=True, delete_db_record=True)
        if purge_res.get("refused") or purge_res.get("stop_failed") or purge_res.get("errors"):
            _err_txt = ", ".join(str(x) for x in (purge_res.get("errors") or ["failed"]))
            return await safe_reply_text(
                message,
                f"⚠️ **Could not cleanly stop/remove ID Clone `{uid}`:** `{escape_code(_err_txt)}`",
            )

        await safe_reply_text(
            message,
            f"✅ **ID Clone for `{escape_code(clone_doc.get('name', uid))}` (`{uid}`) has been successfully stopped and removed!**"
        )
    except Exception as e:
        logging.warning(f"Error deleting ID clone: {type(e).__name__}")
        await safe_reply_text(message, f"❌ **Error while deleting ID clone:** `{escape_code(redact_secrets(str(e)))}`")


@app.on_message(filters.command(["idclones", "idcloned", "myidclones"]))
async def list_id_clones(client, message):
    """List all registered user ID clones."""
    if await _enforce_clone_dm_only(message, "/idclones"):
        return
    try:
        if not message.from_user:
            return await safe_reply_text(message, "❌ **Anonymous admins/channels cannot view ID clones.**")
        user_id = message.from_user.id
        is_owner = (user_id == int(OWNER_ID))

        if is_owner:
            clones_cursor = cloneuserdb.find()
        else:
            clones_cursor = cloneuserdb.find({"cloned_by": user_id})

        clones_list = await asyncio.wait_for(clones_cursor.to_list(length=1000), timeout=10.0)
        if not clones_list:
            return await safe_reply_text(
                message,
                "ℹ️ **No ID clones are currently registered.**\n\n"
                "Use `/idclone <session>` to create your own Userbot ID clone!"
            )

        lines = []
        for c in clones_list:
            uid = c.get("user_id")
            name = escape_md(c.get("name", "Unknown"))
            uname = f"@{c['username']}" if c.get("username") else "No username"
            status = "🟢 Live" if (uid in USER_CLONES and getattr(USER_CLONES[uid], "is_connected", False)) else "🔴 Offline"
            stat_badge = get_clone_stat_summary("id", uid)
            stat_part = f" | {stat_badge}" if stat_badge else ""
            lines.append(f"• **{name}** ({uname})\n  🆔 `{uid}` | Status: {status}{stat_part}")

        text = (
            f"👤 **ᴀᴄᴛɪᴠᴇ ɪᴅ ᴄʟᴏɴᴇs**\n\n"
            f"• **ᴛᴏᴛᴀʟ ʀᴇɢɪsᴛᴇʀᴇᴅ:** `{len(clones_list)}`\n"
            f"• **ᴀᴄᴛɪᴠᴇ ɪɴ ʀᴀᴍ:** `{len(USER_CLONES)}`\n\n"
            f"📋 **ᴄʟᴏɴᴇs ʟɪsᴛ:**\n"
            + "\n".join(lines[:20]) +
            "\n\n💡 __Use `/delidclone` to remove your ID clone.__"
        )
        await safe_reply_text(message, text)
    except Exception as e:
        logging.exception(e)
        await safe_reply_text(message, "❌ **An error occurred while listing ID clones.**")


_STOPPING_CLONES: set = set()


def _is_protected_purge_id(norm_kind: str, clone_id: Any) -> bool:
    """Refuse purging main bot ID, OWNER_ID, or 0 (W2-1)."""
    if clone_id is None:
        return False
    try:
        cid_int = int(clone_id)
    except (TypeError, ValueError):
        return False
    if cid_int <= 0:
        return True
    try:
        if OWNER_ID and cid_int == int(OWNER_ID):
            return True
    except (TypeError, ValueError):
        pass
    if norm_kind == "bot":
        main_id = getattr(app, "id", None) or getattr(getattr(app, "me", None), "id", None)
        try:
            if main_id and cid_int == int(main_id):
                return True
        except (TypeError, ValueError):
            pass
    return False


_DELALL_PENDING_CONFIRM: Dict[tuple, Dict[str, Any]] = {}
_DELALL_CONFIRM_TTL_S: float = 120.0
_DELALL_CONFIRM_PHRASES = frozenset({
    "haan sab mitao",
    "confirm delete all",
})
_DELALL_LOCKS: Dict[str, asyncio.Lock] = {}


def _get_delall_lock(norm_kind: str) -> asyncio.Lock:
    lock = _DELALL_LOCKS.get(norm_kind)
    if lock is None:
        lock = asyncio.Lock()
        _DELALL_LOCKS[norm_kind] = lock
    return lock


def _prune_delall_pending_confirm(now: Optional[float] = None) -> None:
    """Time-only expiry for pending /delall* confirmations (exempt from size-based trim)."""
    cur = time.monotonic() if now is None else float(now)
    expired = [k for k, v in list(_DELALL_PENDING_CONFIRM.items()) if float(v.get("expires_at", 0.0)) <= cur]
    for k in expired:
        _DELALL_PENDING_CONFIRM.pop(k, None)


def _verified_deleted_count(res: Any) -> Optional[int]:
    """Return deleted_count only when it is a real non-negative int (never bool/None)."""
    if res is None:
        return None
    dc = getattr(res, "deleted_count", None)
    if isinstance(dc, int) and not isinstance(dc, bool) and dc >= 0:
        return dc
    return None


def _extract_delall_arg(message: Any) -> str:
    """Extract normalized confirmation phrase after /delallclone or /delallidclone."""
    cmd = getattr(message, "command", None)
    if isinstance(cmd, (list, tuple)) and len(cmd) > 1:
        raw = " ".join(str(x) for x in cmd[1:])
    else:
        txt = str(getattr(message, "text", None) or getattr(message, "caption", None) or "").strip()
        parts = txt.split(None, 1)
        raw = parts[1] if len(parts) > 1 else ""
    return " ".join(raw.strip().lower().split())


async def _handle_delall_command(
    client: Any,
    message: Any,
    kind: str,
    *,
    coll: Any = None,
    owner_coll: Any = None,
    stats_dict: Any = None,
    reply_fn: Any = None,
    edit_fn: Any = None,
) -> None:
    """Leader + owner + 2-step confirmation + verified-count delall handler."""
    norm_kind = "id" if str(kind or "bot").lower() == "id" else "bot"
    cmd_label = "/delallidclone" if norm_kind == "id" else "/delallclone"
    kind_label = "ID clones" if norm_kind == "id" else "cloned bots"
    _reply = reply_fn or safe_reply_text
    _edit = edit_fn or safe_edit_text

    if await _enforce_clone_dm_only(message, cmd_label):
        return
    if not message.from_user or int(message.from_user.id) != int(OWNER_ID):
        return

    from nexichat.storage_engine.instance_lease import instance_leader_lease
    from nexichat.utils.tg_compat import is_instance_leader_for_reply
    if not is_instance_leader_for_reply() or not instance_leader_lease.check_fencing_token(
        expected_token=instance_leader_lease.fencing_token
    ):
        return

    target_coll = coll if coll is not None else (cloneuserdb if norm_kind == "id" else clonebotdb)
    target_owner_coll = owner_coll if owner_coll is not None else cloneownerdb
    target_stats = stats_dict if stats_dict is not None else CLONE_STATS
    reg = USER_CLONES if norm_kind == "id" else CLONE_CLIENTS

    uid = int(message.from_user.id)
    _prune_delall_pending_confirm()
    arg = _extract_delall_arg(message)
    pending_key = (uid, norm_kind)
    pending = _DELALL_PENDING_CONFIRM.get(pending_key)

    if not pending or arg not in _DELALL_CONFIRM_PHRASES:
        db_count = 0
        count_err = False
        try:
            if hasattr(target_coll, "count_documents"):
                db_count = int(await asyncio.wait_for(target_coll.count_documents({}), timeout=6.0))
            elif hasattr(target_coll, "find"):
                db_count = len(await asyncio.wait_for(target_coll.find().to_list(length=5001), timeout=8.0))
        except Exception:
            count_err = True
        ram_count = len(reg)
        total_est = max(db_count, ram_count)
        _DELALL_PENDING_CONFIRM[pending_key] = {
            "expires_at": time.monotonic() + _DELALL_CONFIRM_TTL_S,
            "db_count": db_count,
            "ram_count": ram_count,
            "total": total_est,
        }
        what_txt = (
            "saare ID clones (DB records, active userbot sessions, owner records, ID clone stats)"
            if norm_kind == "id"
            else "saare Bot clones (DB records, active bot clients, owner records, sudoers/settings/stats)"
        )
        count_note = f"`{db_count}` DB + `{ram_count}` active in RAM (est. `{total_est}`)"
        if count_err:
            count_note += " (DB count unavailable)"
        await _reply(
            message,
            f"⚠️ **Confirmation Required (`{cmd_label}`)**\n\n"
            f"• **Kya mitega:** {what_txt}\n"
            f"• **Kitna mitega:** {count_note}\n\n"
            f"Confirm karne ke liye 120s ke andar bhejo:\n`{cmd_label} HAAN SAB MITAO`",
        )
        return

    _DELALL_PENDING_CONFIRM.pop(pending_key, None)
    status_msg = None
    try:
        status_msg = await _reply(message, f"⏳ **Stopping and deleting all {kind_label}...**")
        rep = await _purge_all_clones_of_kind(
            norm_kind,
            coll=target_coll,
            owner_coll=target_owner_coll,
            stats_dict=target_stats,
        )
        db_expected = int(rep.get("db_expected", 0) or 0)
        verified_del = int(rep.get("verified_deleted", 0) or 0)
        unverified_failure = db_expected > 0 and verified_del <= 0
        if rep["failed"] or rep["errors"] or unverified_failure:
            err_summary = ", ".join(str(x) for x in (rep.get("errors") or ["unverified_deleted_count"]))[:240]
            await _edit(
                status_msg,
                f"❌ **{kind_label.capitalize()} teardown failed / incomplete:** "
                f"purged `{rep['purged']}/{rep['total']}`, verified DB deleted `{verified_del}`, "
                f"failed `{rep['failed']}` (`{escape_code(err_summary)}`).",
                fallback_message=message,
            )
        else:
            await _edit(
                status_msg,
                f"✅ **All {kind_label} have been stopped and deleted successfully!** "
                f"(purged `{rep['purged']}`, verified DB deleted `{verified_del}`)",
                fallback_message=message,
            )
    except Exception as e:
        logging.exception(e)
        err_msg = f"❌ **Error deleting all {kind_label}:** `{escape_code(redact_secrets(str(e)))}`"
        if status_msg:
            await _edit(status_msg, err_msg, fallback_message=message)
        else:
            await _reply(message, err_msg)


async def _purge_all_clones_of_kind(
    kind: str,
    *,
    coll: Any = None,
    owner_coll: Any = None,
    stats_dict: Any = None,
) -> Dict[str, Any]:
    """Unified bulk teardown for delallclone / delallidclone across both trees (S2-4, S2-5, W2-2, DELALL-SAFETY)."""
    norm_kind = "id" if str(kind or "bot").lower() == "id" else "bot"
    target_coll = coll if coll is not None else (cloneuserdb if norm_kind == "id" else clonebotdb)
    target_owner_coll = owner_coll if owner_coll is not None else cloneownerdb
    target_stats = stats_dict if stats_dict is not None else CLONE_STATS
    id_field = "user_id" if norm_kind == "id" else "bot_id"
    owner_field = "cloned_by" if norm_kind == "id" else "user_id"
    reg = USER_CLONES if norm_kind == "id" else CLONE_CLIENTS

    from nexichat.storage_engine.instance_lease import instance_leader_lease
    from nexichat.utils.tg_compat import is_instance_leader_for_reply

    async with _get_delall_lock(norm_kind):
        _start_token = instance_leader_lease.fencing_token
        if not is_instance_leader_for_reply() or not instance_leader_lease.check_fencing_token(
            expected_token=_start_token
        ):
            return {
                "total": 0,
                "purged": 0,
                "verified_deleted": 0,
                "db_expected": 0,
                "failed": 1,
                "errors": ["leader:standby_or_fenced"],
                "capped": False,
                "owner_sweep_aborted": True,
            }

        ids: set = set(reg.keys())
        orphan_filters: list = []
        find_failed = False
        find_capped = False
        errors: list = []
        db_total_count: Optional[int] = None
        count_failed = False
        try:
            if hasattr(target_coll, "count_documents"):
                db_total_count = int(await asyncio.wait_for(target_coll.count_documents({}), timeout=6.0))
        except Exception as _ce:
            db_total_count = None
            count_failed = True
            errors.append(f"count:{type(_ce).__name__}")
        try:
            docs = await asyncio.wait_for(target_coll.find().to_list(length=5001), timeout=10.0)
            if len(docs) > 5000:
                find_capped = True
                if db_total_count is None:
                    db_total_count = len(docs)
                docs = docs[:5000]
                errors.append("find:cap_exceeded")
        except Exception as _fe:
            docs = []
            find_failed = True
            errors.append(f"find:{type(_fe).__name__}")

        # Snapshot exact _ids and owners before deleting (TOCTOU + dual-field ID guard)
        doc_ids_by_cid: Dict[Any, list] = {}
        owners_by_cid: Dict[Any, set] = {}
        db_cids: set = set()
        for doc in docs:
            if not isinstance(doc, dict):
                continue
            cid = doc.get(id_field)
            if cid is not None:
                ids.add(cid)
                db_cids.add(cid)
                if doc.get("_id") is not None:
                    doc_ids_by_cid.setdefault(cid, []).append(doc["_id"])
                _owner_val = doc.get(owner_field)
                if _owner_val is not None:
                    owners_by_cid.setdefault(cid, set()).add(_owner_val)
            elif doc.get("_id") is not None:
                orphan_filters.append({"_id": doc["_id"]})
        initial_ids = set(ids)
        db_expected = max(len(docs), int(db_total_count or 0))
        if (db_total_count or 0) > 0 and not docs and not find_failed:
            errors.append("db:count_mismatch")

        purged = 0
        verified_deleted = 0
        failed = (1 if find_failed else 0) + (1 if find_capped else 0) + (1 if count_failed else 0)
        if "db:count_mismatch" in errors:
            failed += 1
        protected_or_failed_ids: set = set()
        for cid in list(ids):
            if not is_instance_leader_for_reply() or not instance_leader_lease.check_fencing_token(
                expected_token=_start_token
            ):
                failed += 1
                protected_or_failed_ids.add(cid)
                errors.append("leader:lost_mid_purge")
                break
            _snap_doc_ids = doc_ids_by_cid.get(cid)
            _owner_set = owners_by_cid.get(cid)
            _expected_owner = next(iter(_owner_set)) if (_owner_set and len(_owner_set) == 1) else None
            _in_db = cid in db_cids
            res = await purge_clone_runtime_and_data(
                norm_kind,
                cid,
                stop_client=True,
                delete_db_record=True,
                db_coll=target_coll,
                delete_owner_fn=delete_clone_owner,
                defer_shield_persist=True,
                expected_doc_ids=_snap_doc_ids,
                expected_owner_id=_expected_owner,
                require_db_delete_verify=_in_db,
            )
            verified_deleted += int(res.get("verified_deleted_count", 0) or 0)
            if res.get("errors") or res.get("refused") or res.get("stop_failed"):
                failed += 1
                protected_or_failed_ids.add(cid)
                errors.extend(res.get("errors") or [])
            else:
                purged += 1
        if norm_kind == "id":
            try:
                from nexichat.healing.userbot_shield import userbot_shield
                userbot_shield.flush_persisted_state()
            except Exception:
                logger.debug("suppressed error flushing userbot_shield state", exc_info=True)
        for flt in orphan_filters:
            if not is_instance_leader_for_reply() or not instance_leader_lease.check_fencing_token(
                expected_token=_start_token
            ):
                failed += 1
                errors.append("leader:lost_mid_purge")
                break
            res = await purge_clone_runtime_and_data(
                norm_kind,
                None,
                stop_client=False,
                delete_db_record=True,
                fallback_filter=flt,
                db_coll=target_coll,
                delete_owner_fn=delete_clone_owner,
                require_db_delete_verify=True,
            )
            verified_deleted += int(res.get("verified_deleted_count", 0) or 0)
            if res.get("errors"):
                failed += 1
                errors.extend(res["errors"])
            else:
                purged += 1

        # Sweep only stale stats / clone_brain profiles of this kind not tied to a surviving/failed/protected clone
        surviving_ids = set(reg.keys()) | protected_or_failed_ids
        for _sk in [k for k in list(target_stats.keys()) if isinstance(k, tuple) and k[0] == norm_kind and k[1] not in surviving_ids]:
            target_stats.pop(_sk, None)
        try:
            from nexichat.healing.clone_brain import clone_brain
            for _pk in [k for k in list(clone_brain._profiles.keys()) if isinstance(k, tuple) and k[0] == norm_kind and k[1] not in surviving_ids]:
                clone_brain._profiles.pop(_pk, None)
        except Exception:
            logger.debug("suppressed error clearing clone_brain profiles", exc_info=True)

        # Sweep stale orphan owner-table rows of this kind ONLY when find succeeded completely and zero failures/survivors exist
        owner_key = "clone_id" if norm_kind == "id" else "bot_id"
        other_owner_key = "bot_id" if owner_key == "clone_id" else "clone_id"
        _owner_id_int = int(OWNER_ID or 0)
        owner_sweep_aborted = bool(find_failed or find_capped or surviving_ids or failed > 0)
        if not owner_sweep_aborted:
            try:
                if not hasattr(target_owner_coll, "find"):
                    failed += 1
                    owner_sweep_aborted = True
                    errors.append("owner_sweep:no_find")
                else:
                    try:
                        _orphan_owners = await asyncio.wait_for(
                            target_owner_coll.find({owner_key: {"$exists": True}}).to_list(length=5001),
                            timeout=8.0,
                        )
                    except Exception as _ofe:
                        failed += 1
                        owner_sweep_aborted = True
                        errors.append(f"owner_sweep_find:{type(_ofe).__name__}")
                        _orphan_owners = []
                if not owner_sweep_aborted:
                    if len(_orphan_owners) > 5000:
                        failed += 1
                        owner_sweep_aborted = True
                        errors.append("owner_sweep_find:cap_exceeded")
                    else:
                        _live_now = set(reg.keys())
                        _proven_ids = set()
                        _proven_doc_ids = []
                        _proven_no_id_vals = set()
                        _dual_field_ids = set()
                        for d in _orphan_owners:
                            if not isinstance(d, dict):
                                continue
                            val = d.get(owner_key)
                            if val is None:
                                continue
                            try:
                                val_int = int(val)
                            except (TypeError, ValueError):
                                val_int = None
                            if d.get(other_owner_key) is not None:
                                _dual_field_ids.add(val)
                                if val_int is not None:
                                    _dual_field_ids.add(val_int)
                                continue
                            if _owner_id_int > 0 and val_int == _owner_id_int:
                                continue
                            if val in _live_now or (val_int is not None and val_int in _live_now):
                                continue
                            if val not in initial_ids and (val_int is None or val_int not in initial_ids):
                                if hasattr(target_coll, "find_one"):
                                    try:
                                        _still = await asyncio.wait_for(target_coll.find_one({id_field: val}), timeout=3.0)
                                        if _still:
                                            continue
                                    except Exception:
                                        continue
                                else:
                                    continue
                            _proven_ids.add(val)
                            if d.get("_id") is not None:
                                _proven_doc_ids.append(d["_id"])
                            else:
                                _proven_no_id_vals.add(val)
                        _no_id_doc_count = sum(
                            1 for d in _orphan_owners
                            if isinstance(d, dict) and d.get("_id") is None and d.get(owner_key) in _proven_no_id_vals and d.get(other_owner_key) is None
                        )
                        _short_delete_occurred = False
                        if _proven_doc_ids:
                            _dr1 = await asyncio.wait_for(
                                target_owner_coll.delete_many({"_id": {"$in": _proven_doc_ids}}),
                                timeout=8.0,
                            )
                            _dc1 = _verified_deleted_count(_dr1)
                            if _dc1 is None:
                                _short_delete_occurred = True
                                failed += 1
                                errors.append("owner_sweep:unverified_deleted_count")
                            elif _dc1 < len(_proven_doc_ids):
                                _short_delete_occurred = True
                                failed += 1
                                errors.append(f"owner_sweep:short_delete:{_dc1}/{len(_proven_doc_ids)}")
                        if _proven_no_id_vals:
                            _dr2 = await asyncio.wait_for(
                                target_owner_coll.delete_many(
                                    {owner_key: {"$in": list(_proven_no_id_vals)}, other_owner_key: {"$exists": False}}
                                ),
                                timeout=8.0,
                            )
                            _dc2 = _verified_deleted_count(_dr2)
                            _exp2 = max(len(_proven_no_id_vals), _no_id_doc_count)
                            if _dc2 is None:
                                _short_delete_occurred = True
                                failed += 1
                                errors.append("owner_sweep:unverified_deleted_count")
                            elif _dc2 < _exp2:
                                _short_delete_occurred = True
                                failed += 1
                                errors.append(f"owner_sweep:short_delete:{_dc2}/{_exp2}")
                        from nexichat import BOT_CLONE_OWNERS, CLONE_OWNERS, ID_CLONE_OWNERS
                        from nexichat.mplugin.helpers.cowner import invalidate_clone_owner_cache
                        _own_map = ID_CLONE_OWNERS if norm_kind == "id" else BOT_CLONE_OWNERS
                        _other_map = BOT_CLONE_OWNERS if norm_kind == "id" else ID_CLONE_OWNERS
                        if not _short_delete_occurred:
                            _swept_ids = (set(_proven_ids) | (set(initial_ids) & set(_own_map.keys()))) - _dual_field_ids
                            for _sid in _swept_ids:
                                try:
                                    _sid_int = int(_sid)
                                except (TypeError, ValueError):
                                    _sid_int = None
                                if _sid in _live_now or (_sid_int is not None and _sid_int in _live_now):
                                    continue
                                if _sid in _dual_field_ids or (_sid_int is not None and _sid_int in _dual_field_ids):
                                    continue
                                if _owner_id_int > 0 and _sid_int == _owner_id_int:
                                    continue
                                _own_map.pop(_sid, None)
                                if _sid in _other_map:
                                    CLONE_OWNERS[_sid] = _other_map[_sid]
                                else:
                                    CLONE_OWNERS.pop(_sid, None)
                                invalidate_clone_owner_cache(_sid)
            except Exception as _oe:
                failed += 1
                owner_sweep_aborted = True
                errors.append(f"owner_sweep:{type(_oe).__name__}")
        else:
            errors.append("owner_sweep:aborted_incomplete_or_surviving")
        _honest_total = max(len(ids) + len(orphan_filters), int(db_total_count or 0))
        return {
            "total": _honest_total,
            "purged": purged,
            "verified_deleted": verified_deleted,
            "db_expected": db_expected,
            "failed": failed,
            "errors": errors,
            "capped": find_capped,
            "owner_sweep_aborted": owner_sweep_aborted,
        }


@app.on_message(filters.command("delallidclone"))
async def delete_all_user_clones_cmd(client, message):
    """Owner command: Stop and remove all ID clones via unified per-clone purge (leader + confirm + verified)."""
    try:
        await _handle_delall_command(
            client,
            message,
            "id",
            coll=cloneuserdb,
            owner_coll=cloneownerdb,
            stats_dict=CLONE_STATS,
            reply_fn=safe_reply_text,
            edit_fn=safe_edit_text,
        )
    except Exception as e:
        logging.exception(e)
        await safe_reply_text(message, f"❌ **Error deleting all ID clones:** `{escape_code(redact_secrets(str(e)))}`")


async def purge_clone_runtime_and_data(
    kind: str,
    clone_id: Any,
    *,
    stop_client: bool = True,
    delete_db_record: bool = True,
    fallback_filter: Optional[Dict[str, Any]] = None,
    db_coll: Any = None,
    delete_owner_fn: Any = None,
    defer_shield_persist: bool = False,
    expected_doc_ids: Optional[list] = None,
    expected_owner_id: Any = None,
    require_db_delete_verify: bool = False,
) -> Dict[str, Any]:
    """Unified teardown for deleted or fatally dead bot/id clones (W2-1, S2-2, S2-4, S2-5, W2-2, W1-1).

    Namespace-safe: purging an ID clone never wipes bot-scoped sudoers, settings, or
    per-clone stats collections; refuses protected IDs (main bot, OWNER_ID, 0).
    """
    norm_kind = "id" if str(kind or "bot").lower() == "id" else "bot"
    summary: Dict[str, Any] = {
        "kind": norm_kind,
        "clone_id": clone_id,
        "stopped": False,
        "db_deleted": False,
        "verified_deleted_count": 0,
        "refused": False,
        "steps": {},
        "errors": [],
    }

    if _is_protected_purge_id(norm_kind, clone_id):
        summary["refused"] = True
        summary["errors"].append("refused_protected_id")
        return summary

    if clone_id is not None:
        reg = CLONE_CLIENTS if norm_kind == "bot" else USER_CLONES
        running_cli = reg.get(clone_id)
        if stop_client and running_cli is not None:
            try:
                await asyncio.wait_for(running_cli.stop(), timeout=5.0)
                reg.pop(clone_id, None)
                if norm_kind == "bot":
                    CLONES.discard(clone_id)
                _STOPPING_CLONES.discard((norm_kind, clone_id))
                summary["stopped"] = True
                summary["steps"]["stop"] = "ok"
            except Exception as _se:
                # W1-1 / W2-2 / R3-P0#2: Keep failed client registered & mark in _STOPPING_CLONES;
                # abort DB/owner/sudoers/settings deletion so a running zombie cannot lose its ownership/DB state.
                _STOPPING_CLONES.add((norm_kind, clone_id))
                summary["stop_failed"] = True
                summary["steps"]["stop"] = f"error:{type(_se).__name__}"
                summary["errors"].append(f"stop:{type(_se).__name__}")
                logger.warning("stop error in purge_clone_runtime_and_data for (%s, %s); aborting DB deletion", norm_kind, clone_id, exc_info=True)
                return summary
        elif not stop_client:
            reg.pop(clone_id, None)
            if norm_kind == "bot":
                CLONES.discard(clone_id)
            _STOPPING_CLONES.discard((norm_kind, clone_id))
            summary["steps"]["stop"] = "skipped"
        else:
            if norm_kind == "bot":
                CLONES.discard(clone_id)
            summary["steps"]["stop"] = "not_running"

        CLONE_STATS.pop((norm_kind, clone_id), None)
        try:
            from nexichat.healing.clone_brain import clone_brain
            clone_brain._profiles.pop((norm_kind, clone_id), None)
        except Exception as _cbe:
            summary["errors"].append(f"clone_brain:{type(_cbe).__name__}")
        if norm_kind == "id":
            try:
                from nexichat.healing.userbot_shield import userbot_shield
                userbot_shield.resume_clone(clone_id, persist=not defer_shield_persist)
                userbot_shield._session_started_at.pop(str(clone_id), None)
                if hasattr(userbot_shield, "_afk_notes"):
                    userbot_shield._afk_notes.pop(clone_id, None)
                    userbot_shield._afk_notes.pop(str(clone_id), None)
            except Exception as _use:
                summary["errors"].append(f"userbot_shield:{type(_use).__name__}")

        try:
            _del_owner = delete_owner_fn or delete_clone_owner
            try:
                await asyncio.wait_for(_del_owner(clone_id, kind=norm_kind), timeout=8.0)
            except TypeError:
                await asyncio.wait_for(_del_owner(clone_id), timeout=8.0)
            summary["steps"]["owner"] = "ok"
        except Exception as _oe:
            summary["steps"]["owner"] = f"error:{type(_oe).__name__}"
            summary["errors"].append(f"owner:{type(_oe).__name__}")
        finally:
            try:
                from nexichat import BOT_CLONE_OWNERS, CLONE_OWNERS, ID_CLONE_OWNERS
                CLONE_OWNERS.pop((norm_kind, clone_id), None)
                if norm_kind == "bot":
                    BOT_CLONE_OWNERS.pop(clone_id, None)
                    if clone_id in ID_CLONE_OWNERS:
                        CLONE_OWNERS[clone_id] = ID_CLONE_OWNERS[clone_id]
                    else:
                        CLONE_OWNERS.pop(clone_id, None)
                else:
                    ID_CLONE_OWNERS.pop(clone_id, None)
                    if clone_id in BOT_CLONE_OWNERS:
                        CLONE_OWNERS[clone_id] = BOT_CLONE_OWNERS[clone_id]
                    else:
                        CLONE_OWNERS.pop(clone_id, None)
            except Exception:
                logger.debug("suppressed error popping CLONE_OWNERS", exc_info=True)
            try:
                from nexichat.mplugin.helpers.cowner import invalidate_clone_owner_cache
                invalidate_clone_owner_cache(clone_id)
            except Exception:
                logger.debug("suppressed error invalidating clone owner cache", exc_info=True)

    if delete_db_record:
        target_coll = db_coll if db_coll is not None else (cloneuserdb if norm_kind == "id" else clonebotdb)
        id_field = "user_id" if norm_kind == "id" else "bot_id"
        owner_field = "cloned_by" if norm_kind == "id" else "user_id"
        deleted_any = False
        if clone_id is not None:
            db_filter: Dict[str, Any] = {id_field: clone_id}
            # Dual-field ID check: bind delete to expected owner when known so another user's clone can never be deleted
            if expected_owner_id is not None:
                db_filter[owner_field] = expected_owner_id
            # Snapshot/TOCTOU guard: restrict delete to exact snapshotted _ids so rows inserted mid-purge survive
            if expected_doc_ids:
                db_filter["_id"] = {"$in": list(expected_doc_ids)}
            try:
                res = await asyncio.wait_for(target_coll.delete_many(db_filter), timeout=8.0)
                dc = _verified_deleted_count(res)
                if dc is None:
                    summary["steps"]["db"] = "error:unverified_deleted_count"
                    if require_db_delete_verify:
                        summary["errors"].append("db:unverified_deleted_count")
                elif dc <= 0:
                    summary["steps"]["db"] = "ok:0" if not require_db_delete_verify else "error:zero_deleted"
                    if require_db_delete_verify:
                        summary["errors"].append("db:zero_deleted")
                else:
                    deleted_any = True
                    summary["verified_deleted_count"] += dc
                    summary["steps"]["db"] = f"ok:{dc}"
            except (TypeError, AttributeError):
                try:
                    res = await asyncio.wait_for(target_coll.delete_one(db_filter), timeout=8.0)
                    dc = _verified_deleted_count(res)
                    if dc is None:
                        summary["steps"]["db"] = "error:unverified_deleted_count"
                        if require_db_delete_verify:
                            summary["errors"].append("db:unverified_deleted_count")
                    elif dc <= 0:
                        summary["steps"]["db"] = "ok:0" if not require_db_delete_verify else "error:zero_deleted"
                        if require_db_delete_verify:
                            summary["errors"].append("db:zero_deleted")
                    else:
                        deleted_any = True
                        summary["verified_deleted_count"] += dc
                        summary["steps"]["db"] = f"ok:{dc}"
                except Exception as _dbe2:
                    summary["steps"]["db"] = f"error:{type(_dbe2).__name__}"
                    summary["errors"].append(f"db:{type(_dbe2).__name__}")
            except Exception as _dbe:
                summary["steps"]["db"] = f"error:{type(_dbe).__name__}"
                summary["errors"].append(f"db:{type(_dbe).__name__}")
                logger.debug("clone db delete error", exc_info=True)
        if fallback_filter:
            try:
                # S2-4/S2-5: Always delete_one for fallback_filter (never delete_many on shared token_hash)
                res_fb = await asyncio.wait_for(target_coll.delete_one(fallback_filter), timeout=8.0)
                dc_fb = _verified_deleted_count(res_fb)
                if dc_fb is None:
                    summary["steps"]["db_fallback"] = "error:unverified_deleted_count"
                    if require_db_delete_verify:
                        summary["errors"].append("db_fallback:unverified_deleted_count")
                elif dc_fb <= 0:
                    summary["steps"]["db_fallback"] = "ok:0" if not require_db_delete_verify else "error:zero_deleted"
                    if require_db_delete_verify:
                        summary["errors"].append("db_fallback:zero_deleted")
                else:
                    deleted_any = True
                    summary["verified_deleted_count"] += dc_fb
                    summary["steps"]["db_fallback"] = f"ok:{dc_fb}"
            except Exception as _fbe:
                summary["steps"]["db_fallback"] = f"error:{type(_fbe).__name__}"
                summary["errors"].append(f"db_fallback:{type(_fbe).__name__}")
                logger.debug("clone db fallback delete error", exc_info=True)
        summary["db_deleted"] = deleted_any

    # W2-1 / S2-2: Only bot clones own bot-scoped sudoers, per-bot settings, and bot stats collections.
    # Purging an ID clone must NEVER wipe a bot clone's sudoers/settings/stats.
    if clone_id is not None and norm_kind == "bot":
        try:
            from nexichat.database.sudoers import invalidate_sudoers_cache, sudoersdb as _sudoersdb
            if _sudoersdb is not None:
                await asyncio.wait_for(_sudoersdb.delete_many({"bot_id": clone_id}), timeout=6.0)
            invalidate_sudoers_cache(clone_id)
            summary["steps"]["sudoers"] = "ok"
        except Exception as _sue:
            summary["steps"]["sudoers"] = f"error:{type(_sue).__name__}"
            summary["errors"].append(f"sudoers:{type(_sue).__name__}")
        try:
            from nexichat.database.reactions import reactionsdb, welcome_db, security_db
            from nexichat.database.chatbot import chatbot_status_db
            for _scoll in (reactionsdb, welcome_db, security_db, chatbot_status_db):
                if _scoll is not None and hasattr(_scoll, "delete_many"):
                    try:
                        await asyncio.wait_for(_scoll.delete_many({"bot_id": clone_id}), timeout=6.0)
                    except Exception as _pe:
                        summary["errors"].append(f"settings:{type(_pe).__name__}")
            summary["steps"]["settings"] = "ok"
        except Exception as _ste:
            summary["steps"]["settings"] = f"error:{type(_ste).__name__}"
            summary["errors"].append(f"settings:{type(_ste).__name__}")
        try:
            from nexichat.database.clonestats import drop_clone_stats_collections
            await asyncio.wait_for(drop_clone_stats_collections(clone_id), timeout=8.0)
            summary["steps"]["stats"] = "ok"
        except Exception as _cse:
            summary["steps"]["stats"] = f"error:{type(_cse).__name__}"
            summary["errors"].append(f"stats:{type(_cse).__name__}")

    return summary


async def stop_all_clones_on_lease_loss(kind: Optional[str] = None) -> Dict[str, int]:
    """Stop all running clone clients when leader lease is lost (W1-1).

    Pops a client from CLONE_CLIENTS / USER_CLONES ONLY after its stop() succeeds.
    Any client whose stop() fails or times out remains registered and is marked in
    _STOPPING_CLONES so a subsequent re-leader never spawns a twin session.
    """
    stopped_bots = 0
    stopped_ids = 0
    failed_bots = 0
    failed_ids = 0
    norm = None if kind is None else ("id" if str(kind).lower() == "id" else "bot")

    async def _stop_one(k: str, cid: Any, cli: Any) -> tuple:
        if cli is None or not hasattr(cli, "stop"):
            return (k, cid, True)
        try:
            from nexichat.utils.tg_compat import invalidate_safe_get_me_cache
            invalidate_safe_get_me_cache(cli)
        except Exception:
            logger.debug("suppressed safe_get_me cache invalidation error", exc_info=True)
        try:
            await asyncio.wait_for(cli.stop(), timeout=3.0)
            return (k, cid, True)
        except Exception:
            return (k, cid, False)

    tasks = []
    if norm in (None, "bot"):
        for cid, cli in list(CLONE_CLIENTS.items()):
            tasks.append(_stop_one("bot", cid, cli))
    if norm in (None, "id"):
        for uid, cli in list(USER_CLONES.items()):
            tasks.append(_stop_one("id", uid, cli))

    if tasks:
        results = await asyncio.gather(*tasks, return_exceptions=False)
        for k, cid, ok in results:
            if k == "bot":
                if ok:
                    CLONE_CLIENTS.pop(cid, None)
                    CLONES.discard(cid)
                    CLONE_STATS.pop(("bot", cid), None)
                    _STOPPING_CLONES.discard(("bot", cid))
                    stopped_bots += 1
                else:
                    _STOPPING_CLONES.add(("bot", cid))
                    failed_bots += 1
            else:
                if ok:
                    USER_CLONES.pop(cid, None)
                    CLONE_STATS.pop(("id", cid), None)
                    _STOPPING_CLONES.discard(("id", cid))
                    stopped_ids += 1
                else:
                    _STOPPING_CLONES.add(("id", cid))
                    failed_ids += 1

    return {
        "stopped_bots": stopped_bots,
        "stopped_ids": stopped_ids,
        "failed_bots": failed_bots,
        "failed_ids": failed_ids,
    }


_FATAL_CLONE_SESSION_TOKENS = (
    "AUTH_KEY_UNREGISTERED",
    "SESSION_REVOKED",
    "USER_DEACTIVATED",
    "USER_DEACTIVATED_BAN",
    "AUTH_KEY_INVALID",
    "ACCESS_TOKEN_EXPIRED",
    "ACCESS_TOKEN_INVALID",
)


def _is_fatal_clone_error(err: Exception) -> bool:
    mod_name = str(getattr(type(err), "__module__", "") or "").lower()
    cls_name = type(err).__name__.upper()
    err_upper = str(err or "").upper()
    if any(tok in cls_name for tok in _FATAL_CLONE_SESSION_TOKENS) or "UNAUTHORIZED" in cls_name:
        return True
    if ("pyrogram" in mod_name or "kurigram" in mod_name or "TELEGRAM SAYS:" in err_upper or "[401" in err_upper):
        return any(tok in err_upper for tok in _FATAL_CLONE_SESSION_TOKENS)
    return False


async def _notify_owner_dead_clone(title: str, id_label: str, item_id: Any, detail: str) -> None:
    """Send a crisp owner alert whenever an expired/revoked clone or ID clone is auto-cleaned."""
    if not OWNER_ID or not getattr(app, "is_connected", False):
        return
    try:
        await safe_send_message(
            app,
            OWNER_ID,
            f"🧹 **{title}**\n\n• **{id_label}:** `{item_id}`\n• **Reason:** {detail}",
            silent_errors=True,
        )
    except Exception:
        logger.debug("suppressed error in %s", __name__, exc_info=True)


async def restart_user_clones():
    """Restart all saved user ID clones on bot startup, auto-cleaning dead/revoked sessions."""
    global USER_CLONES
    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        if not instance_leader_lease.check_fencing_token():
            logging.error("Aborting restart_user_clones: instance lease fenced/unengaged (N4-4).")
            return
    except Exception as _fence_err:
        logging.error("Aborting restart_user_clones: fencing check raised %s (N4-4).", _fence_err)
        return
    try:
        logging.info("Restarting all cloned user IDs...")
        _uc_cur = cloneuserdb.find()
        if hasattr(_uc_cur, "to_list"):
            raw_users = await asyncio.wait_for(_uc_cur.to_list(length=1000), timeout=15.0)
        else:
            async def _drain_uc():
                _out = []
                async for _u in _uc_cur:
                    _out.append(_u)
                    if len(_out) >= 1000:
                        break
                return _out
            raw_users = await asyncio.wait_for(_drain_uc(), timeout=15.0)
        if not raw_users:
            logging.info("No ID clones found to restart.")
            return
        # S1-6: Deduplicate by user_id so duplicate DB rows never spawn concurrent sessions (AUTH_KEY_DUPLICATED)
        dedup_users: Dict[Any, Dict[str, Any]] = {}
        for u in raw_users:
            _uid = u.get("user_id")
            if _uid is not None:
                dedup_users[_uid] = u
        users = list(dedup_users.values())
        if not users:
            logging.info("No valid ID clones found to restart.")
            return

        _uc_conc = safe_env_int("CLONE_RESTART_CONCURRENCY", 2, low=1, high=8)
        _uc_gap_s = 0.0 if os.getenv("TESTING", "").strip().lower() in ("1", "true", "yes") else max(0.0, float(os.getenv("CLONE_RESTART_STAGGER_S", "0.75") or 0.75))
        sem = asyncio.Semaphore(_uc_conc)

        async def restart_user(user_doc):
            async with sem:
                if _uc_gap_s > 0.0:
                    await asyncio.sleep(_uc_gap_s)
                uid = user_doc.get("user_id")
                if not uid:
                    logging.warning("Skipping identity-less ID clone doc without user_id during restart (S2-16).")
                    return
                old_uc = USER_CLONES.get(uid)
                if ("id", uid) in _STOPPING_CLONES:
                    if old_uc is not None:
                        try:
                            await asyncio.wait_for(old_uc.stop(), timeout=5.0)
                            USER_CLONES.pop(uid, None)
                            _STOPPING_CLONES.discard(("id", uid))
                            old_uc = None
                        except Exception:
                            logging.warning("Skipping ID clone %s restart: previous client still stopping (W1-1).", uid)
                            return
                    else:
                        _STOPPING_CLONES.discard(("id", uid))
                if old_uc is not None and getattr(old_uc, "is_connected", False):
                    mark_clone_online("id", uid)
                    return
                session_str = await reveal_and_migrate_clone_secret(cloneuserdb, user_doc, field="session", hash_field="session_hash", id_field="user_id")
                if not session_str:
                    return
                if old_uc is not None:
                    try:
                        await asyncio.wait_for(old_uc.stop(), timeout=5.0)
                    except Exception:
                        _STOPPING_CLONES.add(("id", uid))
                        logger.debug("Skipping ID clone %s restart: old client stop failed (W1-1).", uid, exc_info=True)
                        return
                    USER_CLONES.pop(uid, None)
                uc = Client(
                    name=f"user_{uid}",
                    api_id=API_ID,
                    api_hash=API_HASH,
                    session_string=session_str,
                    plugins={"root": "nexichat/mplugin"},
                    workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 2, low=1, high=12),
                    in_memory=True
                )
                try:
                    from nexichat.storage_engine.instance_lease import instance_leader_lease
                    if not instance_leader_lease.check_fencing_token():
                        logging.error("Aborting ID clone %s start: instance lease lost mid-run (N4-4).", uid)
                        return
                    await asyncio.wait_for(uc.start(), timeout=25.0)
                    USER_CLONES[uid] = uc
                    mark_clone_online("id", uid)
                    try:
                        from nexichat.healing.userbot_shield import userbot_shield
                        userbot_shield.register_session_start(uid)
                    except Exception:
                        logger.debug("suppressed error in %s", __name__, exc_info=True)
                    _schedule_userbot_unread_catchup(uc, str(uid))
                    logging.info(f"ID Clone user {uid} successfully restarted.")
                except Exception as e:
                    try:
                        if getattr(uc, "is_connected", False):
                            await asyncio.wait_for(uc.stop(), timeout=5.0)
                    except Exception:
                        logger.debug("suppressed error in %s", __name__, exc_info=True)
                    if _is_fatal_clone_error(e):
                        await purge_clone_runtime_and_data("id", uid, stop_client=False, delete_db_record=True)
                        logging.warning(f"Auto-removed dead ID Clone user {uid} session ({type(e).__name__}: {e})")
                        await _notify_owner_dead_clone(
                            "Dead ID Clone Cleaned",
                            "User ID",
                            uid,
                            f"Session invalidated/duplicated (`{type(e).__name__}`). Re-clone with `/idclone` if needed.",
                        )
                    else:
                        try:
                            from nexichat.healing.clone_brain import clone_brain
                            clone_brain.record_exchange(uid, "id", ok=False)
                        except Exception:
                            logger.debug("suppressed clone_brain record_exchange error", exc_info=True)
                        logging.warning(f"Could not restart ID Clone user {uid}: {e}")

        async with CLONE_OP_LOCKS.acquire("__restart_user_clones__"):
            await asyncio.gather(*(restart_user(u) for u in users), return_exceptions=True)
        logging.info(f"Restarted {len(USER_CLONES)} ID clones.")
    except Exception as e:
        logging.exception(f"Error in restart_user_clones: {e}")


async def restart_bots():
    global CLONES
    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        if not instance_leader_lease.check_fencing_token():
            logging.error("Aborting restart_bots: instance lease fenced/unengaged (N4-4).")
            return
    except Exception as _fence_err:
        logging.error("Aborting restart_bots: fencing check raised %s (N4-4).", _fence_err)
        return
    try:
        logging.info("Restarting all cloned bots...")
        _bc_cur = clonebotdb.find()
        if hasattr(_bc_cur, "to_list"):
            raw_bots = await asyncio.wait_for(_bc_cur.to_list(length=1000), timeout=15.0)
        else:
            async def _drain_bc():
                _out = []
                async for _b in _bc_cur:
                    _out.append(_b)
                    if len(_out) >= 1000:
                        break
                return _out
            raw_bots = await asyncio.wait_for(_drain_bc(), timeout=15.0)
        # S1-6: Deduplicate by bot_id (or token_hash) so duplicate DB rows never spawn concurrent sessions
        dedup_bots: Dict[Any, Dict[str, Any]] = {}
        for _b in raw_bots:
            _bkey = _b.get("bot_id") or _b.get("token_hash") or _b.get("token")
            if _bkey is not None:
                dedup_bots[_bkey] = _b
        bots = list(dedup_bots.values())
        _bot_conc = safe_env_int("CLONE_RESTART_CONCURRENCY", 2, low=1, high=8)
        _bot_gap_s = 0.0 if os.getenv("TESTING", "").strip().lower() in ("1", "true", "yes") else max(0.0, float(os.getenv("CLONE_RESTART_STAGGER_S", "0.75") or 0.75))
        sem = asyncio.Semaphore(_bot_conc)

        async def restart_bot(bot):
            async with sem:
                if _bot_gap_s > 0.0:
                    await asyncio.sleep(_bot_gap_s)
                raw_bid = bot.get("bot_id")
                if raw_bid is not None:
                    existing_live = CLONE_CLIENTS.get(raw_bid)
                    if ("bot", raw_bid) in _STOPPING_CLONES:
                        if existing_live is not None:
                            try:
                                await asyncio.wait_for(existing_live.stop(), timeout=5.0)
                                CLONE_CLIENTS.pop(raw_bid, None)
                                CLONES.discard(raw_bid)
                                _STOPPING_CLONES.discard(("bot", raw_bid))
                                existing_live = None
                            except Exception:
                                logging.warning("Skipping bot clone %s restart: previous client still stopping (W1-1).", raw_bid)
                                return
                        else:
                            _STOPPING_CLONES.discard(("bot", raw_bid))
                    if existing_live is not None and getattr(existing_live, "is_connected", False):
                        CLONES.add(raw_bid)
                        mark_clone_online("bot", raw_bid)
                        return
                bot_token = await reveal_and_migrate_clone_secret(clonebotdb, bot, field="token", hash_field="token_hash", id_field="bot_id")
                if not bot_token:
                    return
                bid = raw_bid if raw_bid is not None else int(hashlib.sha256(bot_token.encode("utf-8")).hexdigest()[:12], 16)
                ai = Client(
                    name=f"clone_{bid}",
                    api_id=API_ID,
                    api_hash=API_HASH,
                    bot_token=bot_token,
                    plugins={"root": "nexichat/mplugin"},
                    workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 2, low=1, high=12),
                    in_memory=True,
                )
                try:
                    from nexichat.storage_engine.instance_lease import instance_leader_lease
                    if not instance_leader_lease.check_fencing_token():
                        logging.error("Aborting bot clone %s start: instance lease lost mid-run (N4-4).", bid)
                        return
                    await asyncio.wait_for(ai.start(), timeout=25.0)
                    bot_info = await asyncio.wait_for(ai.get_me(), timeout=15.0)
                    try:
                        await asyncio.wait_for(ai.set_bot_commands(_clone_commands()), timeout=10.0)
                    except Exception as cmd_err:
                        logger.debug(f"Restart clone set_bot_commands notice for {bid}: {cmd_err}")

                    old_cli = CLONE_CLIENTS.get(bot_info.id)
                    if old_cli and old_cli is not ai:
                        try:
                            await asyncio.wait_for(old_cli.stop(), timeout=5.0)
                        except Exception:
                            logger.debug("suppressed error in %s", __name__, exc_info=True)
                    CLONES.add(bot_info.id)
                    CLONE_CLIENTS[bot_info.id] = ai
                    mark_clone_online("bot", bot_info.id)

                except (AccessTokenExpired, AccessTokenInvalid) as tok_err:
                    try:
                        await asyncio.wait_for(ai.stop(), timeout=5.0)
                    except Exception:
                        logger.debug("suppressed error in %s", __name__, exc_info=True)
                    _fb_flt = {"token_hash": bot.get("token_hash", "")} if not raw_bid and bot.get("token_hash") else None
                    await purge_clone_runtime_and_data("bot", raw_bid, stop_client=True, delete_db_record=True, fallback_filter=_fb_flt)
                    logging.info(f"Removed expired or invalid token for bot ID: {raw_bid}")
                    await _notify_owner_dead_clone(
                        "Dead Cloned Bot Cleaned",
                        "Bot ID",
                        bid,
                        f"Bot token expired/revoked (`{type(tok_err).__name__}`). Re-clone with `/clone` if needed.",
                    )
                except Exception as e:
                    try:
                        await asyncio.wait_for(ai.stop(), timeout=5.0)
                    except Exception:
                        logger.debug("suppressed error in %s", __name__, exc_info=True)
                    if _is_fatal_clone_error(e):
                        _fb_flt = {"token_hash": bot.get("token_hash", "")} if not raw_bid and bot.get("token_hash") else None
                        await purge_clone_runtime_and_data("bot", raw_bid, stop_client=True, delete_db_record=True, fallback_filter=_fb_flt)
                        logging.warning(f"Auto-removed dead cloned bot ID {raw_bid}: {type(e).__name__}: {e}")
                        await _notify_owner_dead_clone(
                            "Dead Cloned Bot Cleaned",
                            "Bot ID",
                            bid,
                            f"Fatal clone error (`{type(e).__name__}`). Re-clone with `/clone` if needed.",
                        )
                    else:
                        logging.warning(f"Error while restarting cloned bot ID {raw_bid}: {type(e).__name__}: {e}")
            
        async with CLONE_OP_LOCKS.acquire("__restart_bots__"):
            await asyncio.gather(*(restart_bot(bot) for bot in bots), return_exceptions=True)
        
    except Exception:
        logging.exception("Error while restarting bots.")


@app.on_message(filters.command(["delallclone", "delallclones"]))
async def delete_all_cloned_bots(client, message):
    """Owner command: Stop and remove all bot clones (leader + confirm + verified)."""
    await _handle_delall_command(
        client,
        message,
        "bot",
        coll=clonebotdb,
        owner_coll=cloneownerdb,
        stats_dict=CLONE_STATS,
        reply_fn=safe_reply_text,
        edit_fn=safe_edit_text,
    )


_WATCHDOG_BOT_CURSOR = 0
_WATCHDOG_ID_CURSOR = 0


_HEAL_CLONES_IN_PROGRESS: bool = False


async def heal_disconnected_clones(
    main_client: Optional[Client] = None,
    *,
    max_per_cycle: int = 5,
) -> Dict[str, int]:
    """
    Runtime Watchdog: Detect disconnected bot clones / user ID clones and auto-reconnect them
    (or auto-clean fatally expired/revoked tokens/sessions with an owner alert).
    """
    global _WATCHDOG_BOT_CURSOR, _WATCHDOG_ID_CURSOR, _HEAL_CLONES_IN_PROGRESS
    if _HEAL_CLONES_IN_PROGRESS:
        return {"checked": 0, "reconnected": 0, "cleaned": 0}
    _HEAL_CLONES_IN_PROGRESS = True
    try:
        global _WATCHDOG_BOT_CURSOR, _WATCHDOG_ID_CURSOR
        summary = {"checked": 0, "reconnected": 0, "cleaned": 0}
        total_budget = max(2, int(max_per_cycle))
        reconn_budget = max(1, (total_budget + 1) // 2)
        id_reconn_budget = max(1, total_budget - reconn_budget)

        try:
            bots = await asyncio.wait_for(clonebotdb.find().to_list(length=1000), timeout=10.0)
        except Exception:
            bots = []

        # S1-6: Deduplicate by bot_id
        _dedup_b: Dict[Any, Dict[str, Any]] = {}
        for _b in bots:
            _bid0 = _b.get("bot_id")
            if _bid0 is not None:
                _dedup_b[_bid0] = _b
        bots = list(_dedup_b.values())
        if bots:
            _b_off = _WATCHDOG_BOT_CURSOR % len(bots)
            bots = bots[_b_off:] + bots[:_b_off]
            _WATCHDOG_BOT_CURSOR = (_b_off + reconn_budget) % len(bots)
        for bot in bots:
            bid = bot.get("bot_id")
            if not bid:
                continue
            summary["checked"] += 1
            existing_cli = CLONE_CLIENTS.get(bid)
            if existing_cli and getattr(existing_cli, "is_connected", False):
                mark_clone_online("bot", bid)
                continue
            # S1-5: Check reconnect budget BEFORE decrypting/migrating clone secret
            if reconn_budget <= 0:
                continue
            token = await reveal_and_migrate_clone_secret(clonebotdb, bot, field="token", hash_field="token_hash", id_field="bot_id")
            if not token:
                continue
            from nexichat.storage_engine.instance_lease import instance_leader_lease
            if not instance_leader_lease.check_fencing_token(expected_token=instance_leader_lease.fencing_token):
                logger.warning("Skipping bot clone heal start for %s: leader lease fenced (N4-4).", bid)
                continue
            reconn_budget -= 1
            if existing_cli:
                try:
                    await asyncio.wait_for(existing_cli.stop(), timeout=5.0)
                except Exception:
                    _STOPPING_CLONES.add(("bot", bid))
                    logger.debug("Skipping bot clone heal for %s: existing client stop failed (W1-1).", bid, exc_info=True)
                    continue
                CLONE_CLIENTS.pop(bid, None)

            ai = Client(
                name=f"clone_heal_{bid}_{int(time.time())}",
                api_id=API_ID,
                api_hash=API_HASH,
                bot_token=token,
                plugins={"root": "nexichat/mplugin"},
                workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 2, low=1, high=12),
                in_memory=True,
            )
            try:
                await asyncio.wait_for(ai.start(), timeout=25.0)
                me = await asyncio.wait_for(ai.get_me(), timeout=15.0)
                try:
                    await asyncio.wait_for(ai.set_bot_commands(_clone_commands()), timeout=10.0)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
                real_bid = getattr(me, "id", bid)
                CLONES.add(real_bid)
                CLONE_CLIENTS[real_bid] = ai
                mark_clone_online("bot", real_bid, is_reconnect=True)
                summary["reconnected"] += 1
                logging.info(f"Watchdog auto-reconnected cloned bot {real_bid}")
            except (AccessTokenExpired, AccessTokenInvalid) as tok_err:
                try:
                    await asyncio.wait_for(ai.stop(), timeout=5.0)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
                _fb_flt = {"token_hash": bot.get("token_hash", "")} if not bid and bot.get("token_hash") else None
                _purge_res = await purge_clone_runtime_and_data("bot", bid, stop_client=False, delete_db_record=True, fallback_filter=_fb_flt)
                CLONE_STATS.pop(("bot", bid), None)
                if isinstance(_purge_res, dict) and _purge_res.get("db_deleted") and not _purge_res.get("stop_failed"):
                    summary["cleaned"] += 1
                await _notify_owner_dead_clone(
                    "Dead Cloned Bot Cleaned",
                    "Bot ID",
                    bid,
                    f"Bot token expired/revoked during watchdog check (`{type(tok_err).__name__}`).",
                )
            except Exception as e:
                try:
                    await asyncio.wait_for(ai.stop(), timeout=5.0)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
                if _is_fatal_clone_error(e):
                    _fb_flt = {"token_hash": bot.get("token_hash", "")} if not bid and bot.get("token_hash") else None
                    _purge_res = await purge_clone_runtime_and_data("bot", bid, stop_client=False, delete_db_record=True, fallback_filter=_fb_flt)
                    if isinstance(_purge_res, dict) and _purge_res.get("db_deleted") and not _purge_res.get("stop_failed"):
                        summary["cleaned"] += 1
                    await _notify_owner_dead_clone(
                        "Dead Cloned Bot Cleaned",
                        "Bot ID",
                        bid,
                        f"Fatal clone error during watchdog check (`{type(e).__name__}`).",
                    )
                else:
                    logging.debug(f"Watchdog bot reconnect skipped for {bid}: {e}")

        try:
            users = await asyncio.wait_for(asyncio.wait_for(cloneuserdb.find().to_list(length=1000), timeout=10.0), timeout=10.0)
        except Exception:
            users = []

        # S1-6: Deduplicate by user_id
        _dedup_u: Dict[Any, Dict[str, Any]] = {}
        for _u in users:
            _uid0 = _u.get("user_id")
            if _uid0 is not None:
                _dedup_u[_uid0] = _u
        users = list(_dedup_u.values())
        if users:
            _u_off = _WATCHDOG_ID_CURSOR % len(users)
            users = users[_u_off:] + users[:_u_off]
            _WATCHDOG_ID_CURSOR = (_u_off + id_reconn_budget) % len(users)
        for udoc in users:
            uid = udoc.get("user_id")
            if not uid:
                continue
            summary["checked"] += 1
            existing_uc = USER_CLONES.get(uid)
            if existing_uc and getattr(existing_uc, "is_connected", False):
                mark_clone_online("id", uid)
                continue
            try:
                from nexichat.healing.userbot_shield import userbot_shield as _ub_shield
                _ub_paused, _ub_reason, _ub_rem = _ub_shield.is_paused(uid)
                if _ub_paused:
                    logging.debug(
                        f"Watchdog skipped shield-paused ID clone {uid} ({_ub_reason}, {int(_ub_rem)}s left)"
                    )
                    continue
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)
            # S1-5: Check reconnect budget BEFORE decrypting/migrating session secret
            if id_reconn_budget <= 0:
                continue
            session_str = await reveal_and_migrate_clone_secret(cloneuserdb, udoc, field="session", hash_field="session_hash", id_field="user_id")
            if not session_str:
                continue
            from nexichat.storage_engine.instance_lease import instance_leader_lease
            if not instance_leader_lease.check_fencing_token(expected_token=instance_leader_lease.fencing_token):
                logger.warning("Skipping userbot clone heal start for %s: leader lease fenced (N4-4).", uid)
                continue
            id_reconn_budget -= 1
            if existing_uc:
                try:
                    await asyncio.wait_for(existing_uc.stop(), timeout=5.0)
                except Exception:
                    _STOPPING_CLONES.add(("id", uid))
                    logger.debug("Skipping userbot clone heal for %s: existing client stop failed (W1-1).", uid, exc_info=True)
                    continue
                USER_CLONES.pop(uid, None)

            uc = Client(
                name=f"user_heal_{uid}_{int(time.time())}",
                api_id=API_ID,
                api_hash=API_HASH,
                session_string=session_str,
                plugins={"root": "nexichat/mplugin"},
                workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 2, low=1, high=12),
                in_memory=True,
            )
            try:
                await asyncio.wait_for(uc.start(), timeout=25.0)
                USER_CLONES[uid] = uc
                mark_clone_online("id", uid, is_reconnect=True)
                try:
                    from nexichat.healing.userbot_shield import userbot_shield
                    userbot_shield.register_session_start(uid)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
                _schedule_userbot_unread_catchup(uc, f"heal_{uid}")
                summary["reconnected"] += 1
                logging.info(f"Watchdog auto-reconnected ID clone {uid}")
            except Exception as e:
                try:
                    if getattr(uc, "is_connected", False):
                        await asyncio.wait_for(uc.stop(), timeout=5.0)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
                if _is_fatal_clone_error(e):
                    _purge_res = await purge_clone_runtime_and_data("id", uid, stop_client=False, delete_db_record=True)
                    CLONE_STATS.pop(("id", uid), None)
                    if isinstance(_purge_res, dict) and _purge_res.get("db_deleted") and not _purge_res.get("stop_failed"):
                        summary["cleaned"] += 1
                    await _notify_owner_dead_clone(
                        "Dead ID Clone Cleaned",
                        "User ID",
                        uid,
                        f"Session invalidated during watchdog check (`{type(e).__name__}`).",
                    )
                else:
                    _fw_val = getattr(e, "value", None)
                    _is_pyro_fw = False
                    try:
                        from pyrogram.errors import FloodWait as _PyroFW
                        _is_pyro_fw = isinstance(_PyroFW, type) and issubclass(_PyroFW, BaseException) and isinstance(e, _PyroFW)
                    except Exception:
                        _is_pyro_fw = False
                    if _is_pyro_fw:
                        try:
                            from nexichat.healing.userbot_shield import userbot_shield as _ub_shield
                            _ub_shield.record_flood_wait(uid, int(_fw_val or 60))
                        except Exception:
                            logger.debug("suppressed error in %s", __name__, exc_info=True)
                    logging.debug(f"Watchdog ID clone reconnect skipped for {uid}: {e}")

        return summary


    finally:
        _HEAL_CLONES_IN_PROGRESS = False


@app.on_message(filters.command(["clonehealth", "clonebrain"]) & filters.user(int(OWNER_ID)))
async def clone_health_dashboard_cmd(client, message):
    """Show live Clone Fleet Self-Healing, Quality Score & Learned Audience Vibe dashboard."""
    from nexichat.healing.clone_brain import clone_brain

    rep = clone_brain.get_fleet_report()
    fs = rep.get("fleet_stats") or {}
    lines = [
        "**🩺 Clone Fleet Self-Healing & Self-Learning Dashboard**\n",
        f"• **Bot Clones Live:** `{len(CLONE_CLIENTS)}` | **ID Clones Live:** `{len(USER_CLONES)}`",
        f"• **Zombies Healed:** `{fs.get('zombies_recovered', 0)}` | **Breaker Trips:** `{fs.get('breaker_trips', 0)}` | **Auto-Recoveries:** `{fs.get('auto_recoveries', 0)}`",
        f"• **Cross-Clone Lessons:** `{fs.get('cross_clone_lessons', 0)}` | **Backoff Skips:** `{fs.get('backoff_skips', 0)}`\n",
    ]
    clones_list = rep.get("clones") or []
    if not clones_list:
        lines.append("_Abhi kisi clone ka live telemetry record nahi hua hai (pehli chat ke baad auto-update hoga)._")
    else:
        for item in clones_list[:20]:
            st_icon = "🟡" if item["in_cooldown"] else ("🟢" if item["quality_score"] >= 70 else "🔴")
            lines.append(
                f"{st_icon} `{item['kind'].upper()}:{item['cid']}` — ⭐ `{item['quality_score']}/100` | "
                f"⚡ `{int(item['ema_latency_ms'])}ms` | 💬 `{item['replies_ok']}` ok / `{item['replies_err']}` err | "
                f"🎯 `{item['learned_vibe']}`"
            )
    if USER_CLONES:
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            lines.append("\n🛡️ **Userbot Anti-Ban Safety Shield:**")
            _lvl_icon = {"GREEN": "🟢", "YELLOW": "🟡", "RED": "🔴"}
            for _uid in list(USER_CLONES.keys())[:10]:
                st = userbot_shield.get_adaptive_safety_status(_uid)
                icon = _lvl_icon.get(st["level"], "🟢")
                warm_tag = " • Warmup" if st.get("warmup_active") else ""
                lines.append(
                    f"{icon} `ID:{_uid}` — `{st['level']}{warm_tag}` | "
                    f"1m:`{st['minute_used']}` 1h:`{st['hour_used']}` | "
                    f"Delay:`{st['recommended_delay_mult']}x`"
                )
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)
    await safe_reply_text(message, "\n".join(lines))


def _get_clone_evolve_keyboard():
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from nexichat.healing.clone_brain import clone_brain

    auto_on = clone_brain.is_auto_evolve_enabled()
    lbl = "⚙️ Fleet AUTO: ON (Switch OFF)" if auto_on else "⚙️ Fleet AUTO: OFF (Switch ON)"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(lbl, callback_data="sentinel_cloneevo_auto")],
            [
                InlineKeyboardButton("🩺 Self-Heal Fleet", callback_data="sentinel_cloneevo_heal"),
                InlineKeyboardButton("🧠 Sync Hive-Mind", callback_data="sentinel_cloneevo_sync"),
            ],
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_cloneevo_refresh"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ],
        ]
    )


@app.on_message(filters.command(["cloneevolve", "cloneauto", "cloneheal"]) & filters.user(int(OWNER_ID)))
async def clone_fleet_evolve_cmd(client, message):
    """Owner live Clone Fleet AUTO Self-Evolution, Hive-Mind DNA & Self-Healing panel."""
    from nexichat.healing.clone_brain import clone_brain

    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("auto", "on", "enable"):
            clone_brain.set_auto_evolve(True)
            notice = "Clone Fleet AUTO Self-Evolution ON kar diya gaya."
        elif sub in ("off", "disable", "manual"):
            clone_brain.set_auto_evolve(False)
            notice = "Clone Fleet AUTO Self-Evolution MANUAL (OFF) kar diya gaya."
        elif sub in ("heal", "prune"):
            res = clone_brain.run_fleet_autonomous_self_heal()
            notice = f"Fleet Self-Heal done (recovered={res['recovered_cooldowns']}, tuned={res['auto_tuned']}, ghosts={res['pruned_ghosts']})."
        elif sub == "sync":
            vibe = clone_brain.sync_hive_mind_dna()
            notice = f"Hive-Mind DNA synced (vibe='{vibe}')."

    txt = clone_brain.format_fleet_evolve_report(
        bot_clones_live=len(CLONE_CLIENTS),
        id_clones_live=len(USER_CLONES),
        notice=notice,
    )
    await safe_reply_text(message, txt, reply_markup=_get_clone_evolve_keyboard())


@app.on_callback_query(filters.regex(r"^sentinel_cloneevo_"))
async def clone_fleet_evolve_cb(client, query):
    from nexichat.healing.clone_brain import clone_brain
    from nexichat.utils.tg_compat import safe_answer_callback, safe_edit_text

    uid = query.from_user.id if query.from_user else 0
    if not uid or int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID):
        return await safe_answer_callback(query, "Owner only!", show_alert=True)

    act = query.data
    notice = ""
    toast = "Refreshed! 🔄"
    if act == "sentinel_cloneevo_auto":
        st = clone_brain.set_auto_evolve(not clone_brain.is_auto_evolve_enabled())
        lbl = "AUTO (ON)" if st else "MANUAL (OFF)"
        notice = f"Clone Fleet Mode switched to {lbl}."
        toast = f"Fleet Mode: {lbl} ⚙️"
    elif act == "sentinel_cloneevo_heal":
        res = clone_brain.run_fleet_autonomous_self_heal()
        notice = f"Fleet Self-Heal done (recovered={res['recovered_cooldowns']}, tuned={res['auto_tuned']})."
        toast = "Fleet Self-Healed! 🩺"
    elif act == "sentinel_cloneevo_sync":
        vibe = clone_brain.sync_hive_mind_dna()
        notice = f"Hive-Mind DNA synced: '{vibe}'."
        toast = "Hive-Mind Synced! 🧠"

    await safe_answer_callback(query, toast, show_alert=False)
    txt = clone_brain.format_fleet_evolve_report(
        bot_clones_live=len(CLONE_CLIENTS),
        id_clones_live=len(USER_CLONES),
        notice=notice,
    )
    if query.message:
        await safe_edit_text(
            query.message,
            txt,
            reply_markup=_get_clone_evolve_keyboard(),
            fallback_message=query.message,
        )

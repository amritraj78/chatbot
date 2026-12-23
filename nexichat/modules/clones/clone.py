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
import os
from nexichat.utils.tg_compat import safe_env_int
import asyncio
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
    check_clone_caps,
    check_clone_rate_limit,
    find_clone_by_secret,
    protect_clone_secret,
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
    if os.getenv("TESTING") or not uc_client:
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
        pass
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
        BotCommand("couples", "Couple of the day game 💍"),
        BotCommand("propose", "Group propose game 💕"),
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
        BotCommand("flirt", "Sweet romantic flirt"),
        BotCommand("love", "Love compatibility calculator"),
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
                pass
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
        async with CLONE_OP_LOCKS.acquire(f"bot:{token_hash}"):
            existing_bot = await find_clone_by_secret(clonebotdb, bot_token, field="token", hash_field="token_hash")
            if existing_bot and existing_bot.get("bot_id") in CLONE_CLIENTS:
                warn = "" if msg_deleted else "\n⚠️ __Please delete your message containing the token from chat history.__"
                await safe_edit_text(mi, f"**🤖 Your bot is already cloned and running ✅**{warn}", fallback_message=message)
                return
            if not existing_bot:
                ok_cap, cap_msg = await check_clone_caps(clonebotdb, user_id, kind="bot", is_privileged=is_priv)
                if not ok_cap:
                    await safe_edit_text(mi, cap_msg, fallback_message=message)
                    return

            ai = None
            ai_registered = False
            try:
                ai = Client(
                    name=f"clone_{token_hash[:16]}",
                    api_id=API_ID,
                    api_hash=API_HASH,
                    bot_token=bot_token,
                    plugins={"root": "nexichat/mplugin"},
                    workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 8, low=1, high=12),
                    in_memory=True,
                )
                await asyncio.wait_for(ai.start(), timeout=25.0)
                bot = await asyncio.wait_for(ai.get_me(), timeout=15.0)
                bot_id = bot.id
                # Ownership check: do not let another non-owner overwrite an active clone owned by someone else
                existing_by_id = await asyncio.wait_for(clonebotdb.find_one({"bot_id": bot_id}), timeout=8.0)
                if existing_by_id and existing_by_id.get("user_id") not in (None, user_id) and not is_priv:
                    await safe_edit_text(mi, "🔒 **This bot is already registered by another user.**", fallback_message=message)
                    return
                await save_clonebot_owner(bot_id, user_id)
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
                await asyncio.wait_for(clonebotdb.update_one({"bot_id": bot.id}, {"$set": details}, upsert=True), timeout=8.0)
                old_bot_cli = CLONE_CLIENTS.get(bot.id)
                if old_bot_cli and old_bot_cli is not ai:
                    try:
                        await asyncio.wait_for(old_bot_cli.stop(), timeout=5.0)
                    except Exception:
                        pass
                CLONES.add(bot.id)
                CLONE_CLIENTS[bot.id] = ai
                ai_registered = True
                mark_clone_online("bot", bot.id)
            except (AccessTokenExpired, AccessTokenInvalid):
                await safe_edit_text(mi, "**Invalid bot token. Please provide a valid one.**", fallback_message=message)
                return
            except Exception as e:
                if existing_bot:
                    await safe_edit_text(mi, "**🤖 Your bot is already cloned ✅**", fallback_message=message)
                    return
                await safe_edit_text(mi, f"⚠️ **Error starting bot:**\n\n`{escape_code(redact_secrets(str(e)))}`\n\n**Forward this message to @Villanns for assistance**", fallback_message=message)
                return
            finally:
                if ai is not None and not ai_registered:
                    try:
                        await asyncio.wait_for(ai.stop(), timeout=5.0)
                    except Exception:
                        pass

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
                pass

            await safe_edit_text(
                mi,
                f"**Bot @{bot.username} has been successfully cloned and started ✅.**\n**Remove clone by :- /delclone**\n**Check all cloned bot list by:- /cloned**",
                fallback_message=message,
            )

        except PeerIdInvalid:
            await safe_edit_text(mi, f"**Your Bot Successfully Cloned👍**\n**You can check by /cloned**\n\n**But please start me (@{getattr(app, 'username', None) or 'bot'}) from owner id**", fallback_message=message)
        except Exception as e:
            logging.exception("Error while saving cloned bot.")
            await safe_edit_text(
                mi,
                f"⚠️ **Error:**\n\n`{escape_code(redact_secrets(str(e)))}`\n\n**Forward this message to @Villanns for assistance**",
                fallback_message=message,
            )
    else:
        await safe_reply_text(message, "**Provide Bot Token after /clone Command from @Botfather in DM.**\n\n**Example:** `/clone <bot_token>`")


@app.on_message(filters.command("cloned"))
async def list_cloned_bots(client, message):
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
        cloned_bots = clonebotdb.find()
        cloned_bots_list = await asyncio.wait_for(cloned_bots.to_list(length=1000), timeout=10.0)
        if not cloned_bots_list:
            return await safe_reply_text(message, "ℹ️ **No bots are currently cloned.**")

        total_clones = len(cloned_bots_list)
        active_in_ram = len(CLONES)

        total_users = 0
        total_chats = 0
        lines = []

        for bot in cloned_bots_list:
            bid = bot.get("bot_id")
            b_users = len(await get_served_cusers(bid))
            b_chats = len(await get_served_cchats(bid))
            total_users += b_users
            total_chats += b_chats
            is_live = "🟢 Live" if (bid in CLONE_CLIENTS and getattr(CLONE_CLIENTS[bid], "is_connected", False)) else ("🟡 Loaded" if bid in CLONES else "🔴 Idle")
            stat_badge = get_clone_stat_summary("bot", bid)
            stat_line = f"\n  {stat_badge}" if stat_badge else ""
            lines.append(
                f"• @{bot.get('username', 'Bot')}\n"
                f"  🆔 `{bid}` | {is_live}\n"
                f"  👥 Users: `{b_users}` | 💬 Chats: `{b_chats}`{stat_line}"
            )

        fleet_text = (
            f"🤖 **ᴄʟᴏɴᴇᴅ ғʟᴇᴇᴛ sᴛᴀᴛs**\n\n"
            f"• **ᴛᴏᴛᴀʟ ᴄʟᴏɴᴇs:** `{total_clones}`\n"
            f"• **ᴀᴄᴛɪᴠᴇ ɪɴ ʀᴀᴍ:** `{active_in_ram}`\n"
            f"• **ᴄʟᴏɴᴇ ᴜsᴇʀs:** `{total_users}`\n"
            f"• **ᴄʟᴏɴᴇ ᴄʜᴀᴛs:** `{total_chats}`\n"
            f"• **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns) 👑\n\n"
            f"📋 **ᴄʟᴏɴᴇs ʟɪsᴛ:**\n"
            + "\n".join(lines[:15]) +
            "\n\n💡 __All learned data auto-uploaded to Telegram DB!__"
        )
        await safe_reply_text(message, fleet_text)
    except Exception as e:
        logger.error(f"Error in clonestats: {e}")
        await safe_reply_text(message, f"❌ Failed to fetch fleet stats: `{escape_code(redact_secrets(str(e)))}`")


@app.on_message(
    filters.command(["deletecloned", "delcloned", "delclone", "deleteclone", "removeclone", "cancelclone"])
)
async def delete_cloned_bot(client, message):
    try:
        if not message.from_user:
            return await safe_reply_text(message, "❌ **Anonymous admins/channels cannot delete clones.**")
        if len(message.command) < 2:
            await safe_reply_text(message, "**⚠️ Please provide the bot token or @username after `/delclone`.**")
            return

        arg = " ".join(message.command[1:]).strip()
        deleted_token_msg = False
        if ":" in arg and arg.split(":", 1)[0].isdigit():
            try:
                await message.delete()
                deleted_token_msg = True
            except Exception:
                pass
        ok = (
            await safe_send_message(client, message.chat.id, "**Checking the cloned bot...**")
            if deleted_token_msg
            else await safe_reply_text(message, "**Checking the cloned bot...**")
        )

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
            if requester_id != int(OWNER_ID) and requester_id != cloned_bot.get("user_id"):
                return await safe_edit_text(ok, "❌ **Only the clone creator or bot owner can delete this clone.**", fallback_message=message)

            bid = cloned_bot.get("bot_id")
            running_cli = CLONE_CLIENTS.pop(bid, None)
            if running_cli:
                try:
                    await asyncio.wait_for(running_cli.stop(), timeout=5.0)
                except Exception:
                    pass
            if bid is not None:
                await asyncio.wait_for(clonebotdb.delete_many({"bot_id": bid}), timeout=8.0)
            elif cloned_bot.get("token"):
                await asyncio.wait_for(clonebotdb.delete_many({"token": cloned_bot["token"]}), timeout=8.0)
            CLONES.discard(bid)
            CLONE_STATS.pop(("bot", bid), None)
            try:
                from nexichat.healing.clone_brain import clone_brain
                clone_brain._profiles.pop(("bot", bid), None)
            except Exception:
                pass
            if bid:
                await delete_clone_owner(bid)

            await safe_edit_text(
                ok,
                "**🤖 Your cloned bot has been stopped and removed from the database ✅**",
                fallback_message=message,
            )
        else:
            await safe_edit_text(
                ok,
                "**Provide Bot Token or @username after /delclone Command.**\n\n**Example:** `/delclone <bot_token>`",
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
            "1. Bot: @StringSessionGeneratorRobot (Choose Pyrogram v2)\n"
            "2. Bot: @SessionGeneratorBot\n"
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
    try:
      async with CLONE_OP_LOCKS.acquire(f"id:{session_hash}"):
        existing_session_doc = await find_clone_by_secret(cloneuserdb, session_string, field="session", hash_field="session_hash")
        if not existing_session_doc:
            ok_cap, cap_msg = await check_clone_caps(cloneuserdb, user_id, kind="id", is_privileged=is_priv)
            if not ok_cap:
                return await safe_edit_text(mi, cap_msg, fallback_message=message)

        # Only stop prior instance BEFORE start if it is the exact same session (prevents AUTH_KEY_DUPLICATED);
        # otherwise validate the new session first before stopping any existing client (A8).
        if existing_session_doc and existing_session_doc.get("session_hash") == session_hash:
            old_uid = existing_session_doc.get("user_id")
            if old_uid and old_uid in USER_CLONES:
                try:
                    await asyncio.wait_for(USER_CLONES[old_uid].stop(), timeout=5.0)
                except Exception:
                    pass
                USER_CLONES.pop(old_uid, None)

        user_client = Client(
            name=f"user_{user_id}_{int(asyncio.get_running_loop().time())}",
            api_id=API_ID,
            api_hash=API_HASH,
            session_string=session_string,
            plugins={"root": "nexichat/mplugin"},
            workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 8, low=1, high=12),
            in_memory=True
        )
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
        if existing_by_uid and existing_by_uid.get("cloned_by") not in (None, user_id) and not is_priv:
            await asyncio.wait_for(user_client.stop(), timeout=5.0)
            user_client = None
            return await safe_edit_text(mi, "🔒 **This account is already registered by another user.**", fallback_message=message)

        # New session validated — now safely stop previous running instance in memory if active (A8)
        old_client = USER_CLONES.get(me.id)
        if old_client and old_client is not user_client:
            try:
                await asyncio.wait_for(old_client.stop(), timeout=5.0)
            except Exception:
                pass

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

        await asyncio.wait_for(cloneuserdb.update_one({"user_id": me.id}, {"$set": details}, upsert=True), timeout=8.0)
        await save_idclonebot_owner(me.id, user_id)
        USER_CLONES[me.id] = user_client
        registered_uid = me.id
        mark_clone_online("id", me.id)
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            userbot_shield.register_session_start(me.id)
        except Exception:
            pass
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
            pass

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
                pass
        logging.warning(f"Error while ID cloning user {user_id}: {type(e).__name__}")
        err_msg = str(e)
        if "session" in err_msg.lower() or "base64" in err_msg.lower() or "codec" in err_msg.lower():
            err_msg = "Invalid Pyrogram v2 string session format. Ensure you generated a Pyrogram v2 session."
        await safe_edit_text(mi, f"❌ **Failed to start ID Clone:**\n`{escape_code(redact_secrets(str(err_msg)))}`\n\n**Contact @Villanns for support.**", fallback_message=message)


@app.on_message(filters.command(["delidclone", "deleteidclone", "delid", "removeidclone"]))
async def del_id_clone_txt(client, message):
    """Stop and delete a user ID clone."""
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
                    pass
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
            return await safe_reply_text(message, "⚠️ **No matching ID clone found.**")

        clone_doc = await asyncio.wait_for(cloneuserdb.find_one({"user_id": target_uid}), timeout=8.0)
        if not clone_doc:
            clone_doc = await asyncio.wait_for(cloneuserdb.find_one({"cloned_by": target_uid}), timeout=8.0)

        if not clone_doc:
            return await safe_reply_text(message, "⚠️ **No active ID clone found for your account.**")

        if user_id != int(OWNER_ID) and user_id != clone_doc.get("cloned_by") and user_id != clone_doc.get("user_id"):
            return await safe_reply_text(message, "❌ **You are not authorized to delete this ID clone.**")

        uid = clone_doc["user_id"]
        if uid in USER_CLONES:
            try:
                await asyncio.wait_for(USER_CLONES[uid].stop(), timeout=5.0)
            except Exception:
                pass
            USER_CLONES.pop(uid, None)

        await asyncio.wait_for(cloneuserdb.delete_one({"user_id": uid}), timeout=8.0)
        CLONE_STATS.pop(("id", uid), None)
        try:
            from nexichat import CLONE_OWNERS
            CLONE_OWNERS.pop(uid, None)
        except Exception:
            pass
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            userbot_shield.resume_clone(uid)
            userbot_shield._session_started_at.pop(str(uid), None)
        except Exception:
            pass
        try:
            from nexichat.healing.clone_brain import clone_brain
            clone_brain._profiles.pop(("id", uid), None)
        except Exception:
            pass
        try:
            await asyncio.wait_for(cloneownerdb.delete_one({"clone_id": uid}), timeout=8.0)
        except Exception:
            pass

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


@app.on_message(filters.command("delallidclone") & filters.user(int(OWNER_ID)))
async def delete_all_user_clones_cmd(client, message):
    """Owner command: Stop and remove all ID clones."""
    try:
        msg = await safe_reply_text(message, "⏳ **Stopping and deleting all ID clones...**")
        for _uid, uc in list(USER_CLONES.items()):
            try:
                await asyncio.wait_for(uc.stop(), timeout=5.0)
            except Exception:
                pass
        _removed_id_uids = list(USER_CLONES.keys())
        USER_CLONES.clear()
        for _k in [k for k in list(CLONE_STATS.keys()) if isinstance(k, tuple) and k[0] == "id"]:
            CLONE_STATS.pop(_k, None)
        try:
            from nexichat import CLONE_OWNERS
            for _ruid in _removed_id_uids:
                CLONE_OWNERS.pop(_ruid, None)
        except Exception:
            pass
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            for _ruid in _removed_id_uids:
                userbot_shield.resume_clone(_ruid)
                userbot_shield._session_started_at.pop(str(_ruid), None)
        except Exception:
            pass
        try:
            from nexichat.healing.clone_brain import clone_brain
            for _pk in [k for k in list(clone_brain._profiles.keys()) if isinstance(k, tuple) and k[0] == "id"]:
                clone_brain._profiles.pop(_pk, None)
        except Exception:
            pass
        await asyncio.wait_for(cloneuserdb.delete_many({}), timeout=8.0)
        try:
            await asyncio.wait_for(cloneownerdb.delete_many({"clone_id": {"$exists": True}}), timeout=8.0)
        except Exception:
            pass
        await safe_edit_text(msg, "✅ **All ID clones have been stopped and deleted successfully!**", fallback_message=message)
    except Exception as e:
        logging.exception(e)
        await safe_reply_text(message, f"❌ **Error deleting all ID clones:** `{escape_code(redact_secrets(str(e)))}`")


_FATAL_CLONE_SESSION_TOKENS = (
    "AUTH_KEY_DUPLICATED",
    "AUTH_KEY_UNREGISTERED",
    "SESSION_REVOKED",
    "USER_DEACTIVATED",
    "USER_DEACTIVATED_BAN",
    "AUTH_KEY_INVALID",
    "ACCESS_TOKEN_EXPIRED",
    "ACCESS_TOKEN_INVALID",
)


def _is_fatal_clone_error(err: Exception) -> bool:
    err_upper = str(err or "").upper()
    return any(tok in err_upper for tok in _FATAL_CLONE_SESSION_TOKENS)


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
        pass


async def restart_user_clones():
    """Restart all saved user ID clones on bot startup, auto-cleaning dead/revoked sessions."""
    global USER_CLONES
    try:
        logging.info("Restarting all cloned user IDs...")
        users = [u async for u in cloneuserdb.find()]
        if not users:
            logging.info("No ID clones found to restart.")
            return

        sem = asyncio.Semaphore(5)

        async def restart_user(user_doc):
            async with sem:
                uid = user_doc.get("user_id")
                session_str = await reveal_and_migrate_clone_secret(cloneuserdb, user_doc, field="session", hash_field="session_hash", id_field="user_id")
                if not session_str:
                    return
                old_uc = USER_CLONES.pop(uid, None)
                if old_uc is not None:
                    try:
                        await asyncio.wait_for(old_uc.stop(), timeout=5.0)
                    except Exception:
                        pass
                uc = Client(
                    name=f"user_{uid}",
                    api_id=API_ID,
                    api_hash=API_HASH,
                    session_string=session_str,
                    plugins={"root": "nexichat/mplugin"},
                    workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 8, low=1, high=12),
                    in_memory=True
                )
                try:
                    await asyncio.wait_for(uc.start(), timeout=25.0)
                    USER_CLONES[uid] = uc
                    mark_clone_online("id", uid)
                    try:
                        from nexichat.healing.userbot_shield import userbot_shield
                        userbot_shield.register_session_start(uid)
                    except Exception:
                        pass
                    _schedule_userbot_unread_catchup(uc, str(uid))
                    logging.info(f"ID Clone user {uid} successfully restarted.")
                except Exception as e:
                    try:
                        if getattr(uc, "is_connected", False):
                            await asyncio.wait_for(uc.stop(), timeout=5.0)
                    except Exception:
                        pass
                    if _is_fatal_clone_error(e):
                        USER_CLONES.pop(uid, None)
                        CLONE_STATS.pop(("id", uid), None)
                        try:
                            await asyncio.wait_for(cloneuserdb.delete_one({"user_id": uid}), timeout=8.0)
                            await asyncio.wait_for(cloneownerdb.delete_one({"clone_id": uid}), timeout=8.0)
                        except Exception:
                            pass
                        logging.warning(f"Auto-removed dead ID Clone user {uid} session ({type(e).__name__}: {e})")
                        await _notify_owner_dead_clone(
                            "Dead ID Clone Cleaned",
                            "User ID",
                            uid,
                            f"Session invalidated/duplicated (`{type(e).__name__}`). Re-clone with `/idclone` if needed.",
                        )
                    else:
                        logging.warning(f"Could not restart ID Clone user {uid}: {e}")

        await asyncio.gather(*(restart_user(u) for u in users), return_exceptions=True)
        logging.info(f"Restarted {len(USER_CLONES)} ID clones.")
    except Exception as e:
        logging.exception(f"Error in restart_user_clones: {e}")


async def restart_bots():
    global CLONES
    try:
        logging.info("Restarting all cloned bots...")
        bots = [bot async for bot in clonebotdb.find()]
        sem = asyncio.Semaphore(5)

        async def restart_bot(bot):
            async with sem:
                bot_token = await reveal_and_migrate_clone_secret(clonebotdb, bot, field="token", hash_field="token_hash", id_field="bot_id")
                if not bot_token:
                    return
                bid = bot.get("bot_id", abs(hash(bot_token)))
                ai = Client(
                    name=f"clone_{bid}",
                    api_id=API_ID,
                    api_hash=API_HASH,
                    bot_token=bot_token,
                    plugins={"root": "nexichat/mplugin"},
                    workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 8, low=1, high=12),
                    in_memory=True,
                )
                try:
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
                            pass
                    CLONES.add(bot_info.id)
                    CLONE_CLIENTS[bot_info.id] = ai
                    mark_clone_online("bot", bot_info.id)

                except (AccessTokenExpired, AccessTokenInvalid) as tok_err:
                    try:
                        await asyncio.wait_for(ai.stop(), timeout=5.0)
                    except Exception:
                        pass
                    await asyncio.wait_for(clonebotdb.delete_one({"bot_id": bot.get("bot_id")} if bot.get("bot_id") else {"token": bot.get("token")}), timeout=8.0)
                    if bot.get("bot_id"):
                        await delete_clone_owner(bot.get("bot_id"))
                    logging.info(f"Removed expired or invalid token for bot ID: {bot.get('bot_id')}")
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
                        pass
                    if _is_fatal_clone_error(e):
                        await asyncio.wait_for(clonebotdb.delete_one({"bot_id": bot.get("bot_id")} if bot.get("bot_id") else {"token": bot.get("token")}), timeout=8.0)
                        if bot.get("bot_id"):
                            await delete_clone_owner(bot.get("bot_id"))
                        logging.warning(f"Auto-removed dead cloned bot ID {bot.get('bot_id')}: {type(e).__name__}: {e}")
                        await _notify_owner_dead_clone(
                            "Dead Cloned Bot Cleaned",
                            "Bot ID",
                            bid,
                            f"Fatal clone error (`{type(e).__name__}`). Re-clone with `/clone` if needed.",
                        )
                    else:
                        logging.warning(f"Error while restarting cloned bot ID {bot.get('bot_id')}: {type(e).__name__}: {e}")
            
        await asyncio.gather(*(restart_bot(bot) for bot in bots), return_exceptions=True)
        
    except Exception:
        logging.exception("Error while restarting bots.")


@app.on_message(filters.command("delallclone") & filters.user(int(OWNER_ID)))
async def delete_all_cloned_bots(client, message):
    a = None
    try:
        a = await safe_reply_text(message, "**Stopping and deleting all cloned bots...**")
        for _bid, running_cli in list(CLONE_CLIENTS.items()):
            try:
                await asyncio.wait_for(running_cli.stop(), timeout=5.0)
            except Exception:
                pass
        _removed_bot_ids = list(CLONE_CLIENTS.keys())
        CLONE_CLIENTS.clear()
        for _k in [k for k in list(CLONE_STATS.keys()) if isinstance(k, tuple) and k[0] == "bot"]:
            CLONE_STATS.pop(_k, None)
        try:
            from nexichat import CLONE_OWNERS
            for _rbid in _removed_bot_ids:
                CLONE_OWNERS.pop(_rbid, None)
        except Exception:
            pass
        try:
            from nexichat.healing.clone_brain import clone_brain
            for _pk in [k for k in list(clone_brain._profiles.keys()) if isinstance(k, tuple) and k[0] == "bot"]:
                clone_brain._profiles.pop(_pk, None)
        except Exception:
            pass
        await asyncio.wait_for(clonebotdb.delete_many({}), timeout=8.0)
        await asyncio.wait_for(cloneownerdb.delete_many({"bot_id": {"$exists": True}}), timeout=8.0)
        CLONES.clear()
        await safe_edit_text(a, "**All cloned bots have been stopped and deleted successfully ✅**", fallback_message=message)
    except Exception as e:
        err_msg = f"**An error occurred while deleting all cloned bots.** `{escape_code(redact_secrets(str(e)))}`"
        if a:
            await safe_edit_text(a, err_msg, fallback_message=message)
        else:
            await safe_reply_text(message, err_msg)
        logging.exception(e)


_WATCHDOG_BOT_CURSOR = 0
_WATCHDOG_ID_CURSOR = 0


async def heal_disconnected_clones(
    main_client: Optional[Client] = None,
    *,
    max_per_cycle: int = 5,
) -> Dict[str, int]:
    """
    Runtime Watchdog: Detect disconnected bot clones / user ID clones and auto-reconnect them
    (or auto-clean fatally expired/revoked tokens/sessions with an owner alert).
    """
    global _WATCHDOG_BOT_CURSOR, _WATCHDOG_ID_CURSOR
    summary = {"checked": 0, "reconnected": 0, "cleaned": 0}
    total_budget = max(2, int(max_per_cycle))
    reconn_budget = max(1, (total_budget + 1) // 2)
    id_reconn_budget = max(1, total_budget - reconn_budget)

    try:
        bots = await asyncio.wait_for(asyncio.wait_for(clonebotdb.find().to_list(length=1000), timeout=10.0), timeout=10.0)
    except Exception:
        bots = []

    if bots:
        _b_off = _WATCHDOG_BOT_CURSOR % len(bots)
        bots = bots[_b_off:] + bots[:_b_off]
        _WATCHDOG_BOT_CURSOR = (_b_off + reconn_budget) % len(bots)
    for bot in bots:
        bid = bot.get("bot_id")
        token = await reveal_and_migrate_clone_secret(clonebotdb, bot, field="token", hash_field="token_hash", id_field="bot_id")
        if not bid or not token:
            continue
        summary["checked"] += 1
        existing_cli = CLONE_CLIENTS.get(bid)
        if existing_cli and getattr(existing_cli, "is_connected", False):
            mark_clone_online("bot", bid)
            continue
        if reconn_budget <= 0:
            continue
        reconn_budget -= 1
        if existing_cli:
            try:
                await asyncio.wait_for(existing_cli.stop(), timeout=5.0)
            except Exception:
                pass
            CLONE_CLIENTS.pop(bid, None)

        ai = Client(
            name=f"clone_heal_{bid}_{int(time.time())}",
            api_id=API_ID,
            api_hash=API_HASH,
            bot_token=token,
            plugins={"root": "nexichat/mplugin"},
            workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 8, low=1, high=12),
            in_memory=True,
        )
        try:
            await asyncio.wait_for(ai.start(), timeout=25.0)
            me = await asyncio.wait_for(ai.get_me(), timeout=15.0)
            try:
                await asyncio.wait_for(ai.set_bot_commands(_clone_commands()), timeout=10.0)
            except Exception:
                pass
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
                pass
            try:
                await asyncio.wait_for(clonebotdb.delete_one({"token": token}), timeout=8.0)
                await asyncio.wait_for(delete_clone_owner(bid), timeout=8.0)
            except Exception:
                pass
            CLONES.discard(bid)
            CLONE_CLIENTS.pop(bid, None)
            CLONE_STATS.pop(("bot", bid), None)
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
                pass
            if _is_fatal_clone_error(e):
                try:
                    await asyncio.wait_for(clonebotdb.delete_one({"token": token}), timeout=8.0)
                    await asyncio.wait_for(delete_clone_owner(bid), timeout=8.0)
                except Exception:
                    pass
                CLONES.discard(bid)
                CLONE_CLIENTS.pop(bid, None)
                CLONE_STATS.pop(("bot", bid), None)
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

    if users:
        _u_off = _WATCHDOG_ID_CURSOR % len(users)
        users = users[_u_off:] + users[:_u_off]
        _WATCHDOG_ID_CURSOR = (_u_off + id_reconn_budget) % len(users)
    for udoc in users:
        uid = udoc.get("user_id")
        session_str = await reveal_and_migrate_clone_secret(cloneuserdb, udoc, field="session", hash_field="session_hash", id_field="user_id")
        if not uid or not session_str:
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
            pass
        if id_reconn_budget <= 0:
            continue
        id_reconn_budget -= 1
        if existing_uc:
            try:
                await asyncio.wait_for(existing_uc.stop(), timeout=5.0)
            except Exception:
                pass
            USER_CLONES.pop(uid, None)

        uc = Client(
            name=f"user_heal_{uid}_{int(time.time())}",
            api_id=API_ID,
            api_hash=API_HASH,
            session_string=session_str,
            plugins={"root": "nexichat/mplugin"},
            workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 8, low=1, high=12),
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
                pass
            _schedule_userbot_unread_catchup(uc, f"heal_{uid}")
            summary["reconnected"] += 1
            logging.info(f"Watchdog auto-reconnected ID clone {uid}")
        except Exception as e:
            try:
                if getattr(uc, "is_connected", False):
                    await asyncio.wait_for(uc.stop(), timeout=5.0)
            except Exception:
                pass
            if _is_fatal_clone_error(e):
                USER_CLONES.pop(uid, None)
                CLONE_STATS.pop(("id", uid), None)
                try:
                    await asyncio.wait_for(cloneuserdb.delete_one({"user_id": uid}), timeout=8.0)
                    await asyncio.wait_for(cloneownerdb.delete_one({"clone_id": uid}), timeout=8.0)
                except Exception:
                    pass
                summary["cleaned"] += 1
                await _notify_owner_dead_clone(
                    "Dead ID Clone Cleaned",
                    "User ID",
                    uid,
                    f"Session invalidated during watchdog check (`{type(e).__name__}`).",
                )
            else:
                _fw_val = getattr(e, "value", None)
                if type(e).__name__ == "FloodWait" or (isinstance(_fw_val, (int, float)) and _fw_val > 0 and "flood" in str(e).lower()):
                    try:
                        from nexichat.healing.userbot_shield import userbot_shield as _ub_shield
                        _ub_shield.record_flood_wait(uid, int(_fw_val or 60))
                    except Exception:
                        pass
                logging.debug(f"Watchdog ID clone reconnect skipped for {uid}: {e}")

    return summary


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
            pass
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
    if uid != int(OWNER_ID):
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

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
  Ye pooray bot ka Main Entry Point hai (python3 -m nexichat se execute hota hai).
  
Execution Flow:
  1. Pre-flight diagnostics: Credentials & environment variables validate karta hai.
     Agar koi error ho, toh exact reason aur step-by-step fix print karta hai.
  2. Flask Web Health Server & Koyeb 24/7 Keep-Alive daemon launch karta hai.
  3. Pyrogram Client login karke Telegram se connect hota hai.
  4. Sare command modules (reaction, chatbot, games, afk, tagall, etc.) dynamically import karta hai.
  5. Storage & RAM Sentinel Watchdog monitor start karta hai.
  6. Telegram Cloud Database sync initiate karta hai.
  7. Idle mode me continuous chalte rehta hai.
================================================================================
"""

import os
import asyncio
try:
    _loop = asyncio.get_event_loop()
    if _loop.is_closed():
        raise RuntimeError("loop closed")
except RuntimeError:
    _loop = asyncio.new_event_loop()
    asyncio.set_event_loop(_loop)

import importlib
from pyrogram import idle
from pyrogram.types import BotCommand

import config
from config import OWNER_ID
from nexichat import LOGGER, nexichat, load_clone_owners
from nexichat.modules import ALL_MODULES
from nexichat.modules.clone import restart_bots, restart_user_clones
from nexichat.core import (
    validate_environment,
    explain_telegram_login_error,
    find_available_port,
    start_flask_server,
    run_koyeb_keepalive,
    log_startup_banner,
    set_main_event_loop,
)
from nexichat.core.tg_compat import track_task, cancel_tracked_tasks


async def anony_boot():
    LOGGER.info("═══════════════════════════════════════════════")
    LOGGER.info("🚀 Starting VIP Reaction & AI Chatbot Engine...")
    LOGGER.info("═══════════════════════════════════════════════")

    try:
        set_main_event_loop(asyncio.get_running_loop())
    except RuntimeError:
        pass

    # 1. Pre-Flight Diagnostic Check
    is_valid, report = validate_environment(config)
    if not is_valid:
        LOGGER.error(report)
        return

    # 2. Determine Web Port & Launch Keep-Alive Health Server
    raw_port = (os.environ.get("PORT") or "8000").strip() or "8000"
    try:
        env_port = int(raw_port)
    except ValueError:
        env_port = 8000
    port = find_available_port(env_port)
    start_flask_server(port)
    public_url = getattr(config, "KOYEB_PUBLIC_URL", None)
    track_task(run_koyeb_keepalive(port, public_url), name="koyeb_keepalive")

    # 3. Start Pyrogram Client
    try:
        await nexichat.start()
        db_mode = "MongoDB Atlas" if config.MONGO_URL else "In-Memory RAM Engine + Telegram Cloud DB"
        log_startup_banner(nexichat.username, OWNER_ID, db_mode, port, workers=8)

        try:
            await nexichat.send_message(
                int(OWNER_ID),
                f"**{nexichat.mention} Is started✅**\n\n"
                f"✦ **Engine:** Anshika AI\n"
                f"✦ **Health Port:** `{port}`\n"
                f"✦ **RAM & Storage Sentinel:** Active 🛡️"
            )
        except Exception:
            LOGGER.info(f"@{nexichat.username} Started. (Tip: Send /start from owner account {OWNER_ID} to enable private alerts).")

    except Exception as ex:
        diag = explain_telegram_login_error(ex)
        LOGGER.error(diag)
        return

    # 4. Load All Command Modules Dynamically before restarting clones
    for all_module in ALL_MODULES:
        try:
            importlib.import_module("nexichat.modules." + all_module)
            LOGGER.info(f"📦 Successfully imported : {all_module}")
        except Exception as err:
            LOGGER.error(f"❌ Failed to load module '{all_module}': {err}", exc_info=True)

    await load_clone_owners()
    track_task(restart_bots(), name="restart_bots")
    track_task(restart_user_clones(), name="restart_user_clones")

    # 5. Restore & Sync Database Strictly by Priority: #1 Telegram Cloud -> #2 MongoDB Atlas -> #3 Koyeb Cache
    try:
        from nexichat.database.chatbot import ensure_database_indexes, load_replies_cache
        from nexichat.database.telegram_db import (
            sync_database_from_telegram,
            sync_using_owner_userbot,
            start_periodic_telegram_sync,
            restore_from_telegram_master_index,
        )

        # Tier 1: Hydrate Telegram Master Index + Buckets + Shards FIRST before Mongo/Koyeb caches
        try:
            await asyncio.wait_for(restore_from_telegram_master_index(nexichat), timeout=10.0)
        except Exception as ex:
            LOGGER.debug(f"Telegram Cloud Master Index startup notice: {ex}")

        try:
            from nexichat.modules.helpers.ai import load_runtime_state_from_db
            await asyncio.wait_for(load_runtime_state_from_db(), timeout=4.0)
        except Exception as ex:
            LOGGER.debug(f"AI runtime state restore notice: {ex}")

        # Tier 2 & 3: Ensure MongoDB indexes & fill Koyeb micro-cache AFTER Telegram Priority #1
        track_task(ensure_database_indexes(), name="db_indexes")
        track_task(load_replies_cache(client=nexichat), name="db_cache_preload")

        async def _initial_tg_sync():
            await asyncio.sleep(2)
            try:
                from nexichat.modules.clone import USER_CLONES
                if not await sync_using_owner_userbot(USER_CLONES):
                    await sync_database_from_telegram(nexichat)
            except Exception:
                await sync_database_from_telegram(nexichat)
            try:
                await asyncio.sleep(10)
                from nexichat.database.chatbot import purge_low_quality_db_entries
                await purge_low_quality_db_entries()
            except Exception:
                pass

        track_task(_initial_tg_sync(), name="tg_db_initial_sync")
        track_task(start_periodic_telegram_sync(nexichat, interval_seconds=600), name="tg_db_periodic_sync")
    except Exception as ex:
        LOGGER.warning(f"Telegram DB sync task startup notice: {ex}")

    # 6. Storage & RAM Sentinel Monitor (Alerts owner if storage >= 90% and auto-cleans cache)
    try:
        from nexichat.modules.sentinel import sentinel_monitor_loop
        track_task(sentinel_monitor_loop(nexichat), name="sentinel_monitor")
    except Exception as ex:
        LOGGER.warning(f"Storage sentinel monitor startup notice: {ex}")

    # 7. Start Instagram AI Userbot (if configured and enabled)
    try:
        from nexichat.core.instagram_bot import start_instagram_bot
        track_task(start_instagram_bot(), name="instagram_userbot")
    except Exception as ex:
        LOGGER.warning(f"Instagram userbot startup notice: {ex}")

    # 8. Register Global Bot Commands in Telegram UI

    try:
        await nexichat.set_bot_commands(
            commands=[
                BotCommand("start", "Start the bot & main menu"),
                BotCommand("help", "Help & all commands guide"),
                BotCommand("chatbot", "Toggle Anshika AI chat (on/off)"),
                BotCommand("reactions", "Toggle reactions (on/off)"),
                BotCommand("setreactions", "Set custom group reactions"),
                BotCommand("resetreactions", "Reset default group reactions"),
                BotCommand("setname", "Set your custom nickname for AI"),
                BotCommand("forget", "Reset your own DM chat memory 🧹"),
                BotCommand("ask", "Ask Anshika AI any question"),
                BotCommand("couples", "Couple of the day game 💍"),
                BotCommand("propose", "Group propose game 💕"),
                BotCommand("afk", "Set AFK status 😴"),
                BotCommand("tagall", "Mention all members in batches 📢"),
                BotCommand("cancel", "Cancel tag-all process 🛑"),
                BotCommand("dice", "Dice match game vs Anshika 🎲"),
                BotCommand("toss", "Flip coin (Heads/Tails) 🪙"),
                BotCommand("truth", "Fun spicy truth game"),
                BotCommand("dare", "Exciting dare game"),
                BotCommand("flirt", "Sweet romantic flirt"),
                BotCommand("love", "Love compatibility test"),
                BotCommand("roast", "Playful roast card 🔥"),
                BotCommand("quote", "Generate quote card 📜"),
                BotCommand("shayri", "Sweet Hindi shayari"),
                BotCommand("joke", "Funny joke generator"),
                BotCommand("voice", "Girl voice note generator"),
                BotCommand("draw", "Free AI image generator"),
                BotCommand("welcome", "Group welcome card toggle"),
                BotCommand("profile", "View your VIP profile card"),
                BotCommand("security", "Group shield & antilink protection 🛡️"),
                BotCommand("antilink", "Toggle group anti-link security"),
                BotCommand("antispam", "Toggle group flood protector"),
                BotCommand("mode", "Control AI reply source (Owner)"),
                BotCommand("api", "Check AI API health & quota (Owner)"),
                BotCommand("storage", "Koyeb RAM & Disk sentinel (Owner)"),
                BotCommand("dbstats", "Brain, Telegram DB & Key Shield stats (Owner)"),
                BotCommand("panel", "Live Master Control Panel (Owner) 🎛️"),
                BotCommand("syncdb", "Re-sync memories from Telegram DB (Owner)"),
                BotCommand("cleandb", "Clean low-quality DB replies (Owner)"),
                BotCommand("inspect", "Inspect user's 14d memory (Owner)"),
                BotCommand("teach", "Teach reply pair to Anshika (Owner)"),
                BotCommand("secretary", "Set Business Secretary Mode tone"),
                BotCommand("clonestats", "Cloned fleet live stats (Owner)"),
                BotCommand("speedtest", "Run network speedtest (Owner)"),
                BotCommand("clone", "Make your own reaction bot"),
                BotCommand("cloned", "List all cloned bots"),
                BotCommand("delclone", "Delete your cloned bot"),
                BotCommand("idclone", "Clone personal account via session"),
                BotCommand("idclones", "List all ID clones"),
                BotCommand("delidclone", "Delete your ID clone"),
                BotCommand("sudo", "List sudo users"),
                BotCommand("ping", "Check bot latency"),
                BotCommand("id", "Get user/chat ID"),
                BotCommand("stats", "Check bot stats"),
                BotCommand("exportdb", "Download DB backup (Owner)"),
                BotCommand("gcast", "Broadcast message to groups/users"),
            ]
        )
        LOGGER.info("Bot commands set successfully.")
    except Exception as ex:
        LOGGER.error(f"Failed to set bot commands: {ex}")

    _self_heal_wd = None
    try:
        from nexichat.core.self_heal import SelfHealWatchdog, heal_disconnected_clones
        from nexichat.core.api_shield import maybe_send_live_low_api_alert
        from nexichat.modules.clone import CLONE_CLIENTS, USER_CLONES

        async def _periodic_live_checks():
            await heal_disconnected_clones(CLONE_CLIENTS)
            await heal_disconnected_clones(USER_CLONES)
            await maybe_send_live_low_api_alert(nexichat, live_ping=False)

        _self_heal_wd = SelfHealWatchdog(
            interval_s=60.0,
            ram_threshold_mb=380.0,
            extra_checks=[_periodic_live_checks],
        )
        _self_heal_wd.start()
        LOGGER.info("🩺 10-Pillar SelfHealWatchdog + Live Low-API Owner Alert started.")
    except Exception as ex:
        LOGGER.warning(f"SelfHealWatchdog startup notice: {ex}")

    LOGGER.info(f"@{nexichat.username} Started.")
    try:
        await idle()
    except (asyncio.CancelledError, KeyboardInterrupt):
        LOGGER.info("Shutdown signal received.")
    finally:
        LOGGER.info("🛑 Gracefully stopping nexichat & releasing Pyrogram SQLite sessions...")
        try:
            if _self_heal_wd is not None:
                await _self_heal_wd.stop()
        except Exception:
            pass
        try:
            from nexichat.modules.helpers.ai import close_async_http_clients
            await close_async_http_clients()
        except Exception:
            pass
        try:
            from nexichat.modules.helpers.ai import persist_runtime_state_now
            await asyncio.wait_for(persist_runtime_state_now(), timeout=3.0)
        except Exception as e:
            LOGGER.debug(f"AI runtime state flush notice: {e}")
        try:
            from nexichat.database.telegram_db import flush_all_dm_chat_uploads
            await asyncio.wait_for(flush_all_dm_chat_uploads(nexichat), timeout=5.0)
        except Exception as e:
            LOGGER.debug(f"DM upload flush notice: {e}")
        try:
            await cancel_tracked_tasks()
        except Exception as e:
            LOGGER.debug(f"Background task cancellation notice: {e}")
        try:
            from nexichat.database.cold_store import close_cold_store
            close_cold_store()
        except Exception:
            pass
        try:
            from nexichat.core.instagram_bot import stop_instagram_bot
            await stop_instagram_bot()
        except Exception as e:
            LOGGER.debug(f"Instagram stop notice: {e}")
        try:
            from nexichat.modules.clone import CLONE_CLIENTS, USER_CLONES
            for clone_dict in (CLONE_CLIENTS, USER_CLONES):
                for clone_client in list(clone_dict.values()):
                    try:
                        if getattr(clone_client, "is_connected", False):
                            await clone_client.stop()
                    except Exception:
                        pass
                clone_dict.clear()
        except Exception as e:
            LOGGER.debug(f"Clone stop notice: {e}")
        try:
            if getattr(nexichat, "is_connected", False):
                await nexichat.stop()
        except Exception as e:
            LOGGER.debug(f"Stop exception notice: {e}")
        LOGGER.info("✅ All sessions safely flushed. Ready for clean Koyeb rebuild.")



if __name__ == "__main__":
    try:
        asyncio.get_event_loop().run_until_complete(anony_boot())
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        LOGGER.info("VIP Reaction Bot stopped safely.")

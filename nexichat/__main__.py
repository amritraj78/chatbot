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
from nexichat.utils.tg_compat import safe_env_int
import asyncio
import random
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
from nexichat.modules.clones.clone import restart_bots, restart_user_clones
from nexichat.healing import (
    explain_telegram_login_error,
    find_available_port,
    validate_environment,
)
from nexichat.utils import log_startup_banner
from nexichat.web import (
    run_koyeb_keepalive,
    set_main_event_loop,
    start_flask_server,
)
from nexichat.utils.tg_compat import track_task, cancel_tracked_tasks


def _global_asyncio_exception_handler(loop, context):
    """Prevent unhandled background asyncio Task/Future exceptions from destabilizing the 24/7 bot."""
    exc = context.get("exception")
    msg = context.get("message", "Unhandled asyncio error")
    if exc is not None:
        LOGGER.debug("Asyncio global guard caught (%s): %s", type(exc).__name__, msg)
    else:
        LOGGER.debug("Asyncio global guard notice: %s", msg)


def get_boot_phase_delays(*, testing: bool = False) -> dict:
    """Return staggered boot phase delays (seconds) for Phases B, C, and D with jitter (PERF-1)."""
    if testing:
        return {
            "phase_b_indexes": 0.0,
            "phase_b_cache": 0.0,
            "phase_c_bots": 0.0,
            "phase_c_user_clones": 0.0,
            "phase_d_tg_initial": 0.0,
            "phase_d_sentinel": 0.0,
            "phase_d_catchup": 0.0,
            "phase_d_tg_periodic": 0.0,
            "phase_d_proactive": 0.0,
            "phase_d_evolution": 0.0,
            "phase_d_distiller": 0.0,
        }
    return {
        "phase_b_indexes": round(30.0 + random.uniform(0.0, 15.0), 2),
        "phase_b_cache": round(40.0 + random.uniform(0.0, 20.0), 2),
        "phase_c_bots": round(25.0 + random.uniform(0.0, 10.0), 2),
        "phase_c_user_clones": round(45.0 + random.uniform(0.0, 15.0), 2),
        "phase_d_tg_initial": round(35.0 + random.uniform(0.0, 10.0), 2),
        "phase_d_sentinel": round(60.0 + random.uniform(0.0, 15.0), 2),
        "phase_d_tg_periodic": round(90.0 + random.uniform(0.0, 20.0), 2),
        "phase_d_catchup": round(115.0 + random.uniform(0.0, 20.0), 2),
        "phase_d_proactive": round(150.0 + random.uniform(0.0, 25.0), 2),
        "phase_d_evolution": round(210.0 + random.uniform(0.0, 30.0), 2),
        "phase_d_distiller": round(270.0 + random.uniform(0.0, 30.0), 2),
    }


async def anony_boot():
    try:
        asyncio.get_running_loop().set_exception_handler(_global_asyncio_exception_handler)
    except Exception:
        pass
    LOGGER.info("═══════════════════════════════════════════════")
    LOGGER.info("🚀 Starting VIP Reaction & AI Chatbot Engine...")
    LOGGER.info("═══════════════════════════════════════════════")

    try:
        set_main_event_loop(asyncio.get_running_loop())
    except RuntimeError:
        pass

    # 1. Pre-Flight Diagnostic Check FIRST (before acquiring any lease or binding ports, N4-5)
    is_valid, report = validate_environment(config)
    if not is_valid:
        LOGGER.error(report)
        raise SystemExit(1)

    # Startup master config validation (A14)
    try:
        from nexichat.ai.master_config import validate_master_config
        _mc_diag = validate_master_config()
        if not _mc_diag.get("valid", True):
            LOGGER.warning("⚠️ Master config validation issues: %s", "; ".join(_mc_diag.get("issues") or []))
    except Exception as _mc_err:
        LOGGER.debug("Master config validation notice: %s", _mc_err)

    # Acquire distributed leader lease on fixed hash-ring coordination cluster + fail-closed config identity guard
    def _live_mongo_db():
        try:
            from nexichat.storage_engine.shard_router import mongo_shard_router as _msr
            _cdb = _msr.get_coordination_async_db()
            if _cdb is not None:
                return _cdb
        except Exception:
            pass
        import nexichat as _nx_live
        return getattr(_nx_live, "db", None)

    _cfg_fp = ""
    _cfg_mismatch_alert = ""
    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        from nexichat.storage_engine.mongo_concurrency import (
            on_leader_acquired_reset_caches,
            verify_or_register_cluster_config_async,
        )
        from nexichat.storage_engine.shard_router import mongo_shard_router as _msr_boot

        instance_leader_lease.add_state_listener(on_leader_acquired_reset_caches)
        _cfg_fp = _msr_boot.get_config_fingerprint()
        _coord_db = _live_mongo_db()
        _cfg_ok, _remote_fp = await asyncio.wait_for(
            verify_or_register_cluster_config_async(
                _coord_db,
                _cfg_fp,
                instance_id=instance_leader_lease.instance_id,
                cluster_count=max(1, _msr_boot._total_shards()),
                coord_cluster_idx=_msr_boot.get_coordination_cluster_index(),
            ),
            timeout=3.0,
        )
        if not _cfg_ok:
            instance_leader_lease.set_config_mismatch(True, local_fp=_cfg_fp, remote_fp=_remote_fp)
            _cfg_mismatch_alert = (
                "⚠️ **Cluster Config Identity Mismatch Detected**\n"
                "Instance forced to **STANDBY** (fail-closed).\n"
                f"• Local FP: `{_cfg_fp}`\n• Remote FP: `{_remote_fp or 'unknown'}`\n"
                "• Fix: Ensure old server is stopped, then delete `instance_config/cluster_config_identity` in MongoDB Atlas OR set `MONGO_RESET_CONFIG_IDENTITY=1` on Koyeb and redeploy (remove it after ACTIVE)."
            )
        else:
            instance_leader_lease.set_config_mismatch(False, local_fp=_cfg_fp, remote_fp=_remote_fp)
        _won_lease = await asyncio.wait_for(
            instance_leader_lease.try_acquire_or_renew_async(_coord_db),
            timeout=3.0,
        )
        LOGGER.info(
            "👑 Instance Leader Lease: %s (id=%s, reply_gate=%s, cfg_fp=%s)",
            "ACTIVE" if _won_lease else "STANDBY",
            instance_leader_lease.instance_id,
            "OPEN" if _won_lease else "CLOSED",
            _cfg_fp or "none",
        )
        track_task(
            instance_leader_lease.run_renewal_loop(_live_mongo_db),
            name="instance_leader_lease_renew",
        )
    except Exception as _lease_err:
        LOGGER.debug("Leader lease init notice: %s", _lease_err)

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
        log_startup_banner(nexichat.username, OWNER_ID, db_mode, port, workers=safe_env_int("PYROGRAM_WORKERS", 2, low=1, high=16), config_fp=_cfg_fp)

        from nexichat.storage_engine.instance_lease import instance_leader_lease as _boot_lease
        if _cfg_mismatch_alert:
            try:
                await nexichat.send_message(int(OWNER_ID), _cfg_mismatch_alert)
            except Exception:
                pass
        elif _boot_lease.is_leader:
            try:
                await nexichat.send_message(
                    int(OWNER_ID),
                    f"**{nexichat.mention} Is started✅**\n\n"
                    f"✦ **Persona:** Anshika\n"
                    f"✦ **Health Port:** `{port}`\n"
                    f"✦ **Config FP:** `{_cfg_fp or 'none'}`\n"
                    f"✦ **RAM & Storage Sentinel:** Active 🛡️"
                )
            except Exception:
                LOGGER.info("@%s Started. (Tip: Send /start from owner account %s to enable private alerts).", nexichat.username, OWNER_ID)
        else:
            LOGGER.info("Standby minimalism: skipping owner-started message (cfg_fp=%s).", _cfg_fp or "none")

    except Exception as ex:
        diag = explain_telegram_login_error(ex)
        LOGGER.error(diag)
        try:
            from nexichat.storage_engine.instance_lease import instance_leader_lease
            await asyncio.wait_for(instance_leader_lease.release_async(_live_mongo_db()), timeout=2.0)
        except Exception:
            pass
        raise SystemExit(1)

    # 4. Load All Command Modules Dynamically before restarting clones (PERF-8: 1 summary INFO line)
    _loaded_modules_n = 0
    for all_module in ALL_MODULES:
        try:
            importlib.import_module("nexichat.modules." + all_module)
            _loaded_modules_n += 1
            LOGGER.debug("📦 Successfully imported : %s", all_module)
        except Exception as err:
            LOGGER.error("❌ Failed to load module '%s': %s", all_module, err, exc_info=True)
    LOGGER.info("📦 Imported %d/%d command modules.", _loaded_modules_n, len(ALL_MODULES))

    await load_clone_owners()

    from nexichat.storage_engine.instance_lease import instance_leader_lease as _bg_lease

    _boot_delays = get_boot_phase_delays(testing=config.is_env_true("TESTING"))
    _leader_state_event = asyncio.Event()
    _leader_lost_event = asyncio.Event()
    _main_loop = asyncio.get_running_loop()

    def _apply_leader_events(is_leader_now: bool) -> None:
        if is_leader_now:
            _leader_lost_event.clear()
            _leader_state_event.set()
        else:
            _leader_state_event.clear()
            _leader_lost_event.set()

    _apply_leader_events(_bg_lease.is_leader)

    def _on_lease_state_change(is_leader_now: bool) -> None:
        """Instant push callback from InstanceLeaderLease: closes the 30s lease-loss window."""
        try:
            _main_loop.call_soon_threadsafe(_apply_leader_events, bool(is_leader_now))
        except RuntimeError:
            pass

    if hasattr(_bg_lease, "add_state_listener"):
        _bg_lease.add_state_listener(_on_lease_state_change)

    async def _leader_event_bridge():
        """Event-driven leader watcher with instant lease-loss push + >=30s safety fallback poll (PERF-2)."""
        _fallback_s = max(30.0, float(safe_env_int("LEADER_BRIDGE_FALLBACK_S", 30, low=30, high=120)))
        last_state = _bg_lease.is_leader
        _apply_leader_events(last_state)
        while True:
            try:
                await asyncio.sleep(_fallback_s)
                cur = _bg_lease.is_leader
                if cur != last_state:
                    last_state = cur
                    _apply_leader_events(cur)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.debug("Leader event bridge notice: %s", exc)

    track_task(_leader_event_bridge(), name="leader_event_bridge")

    async def _run_when_leader(coro_factory, name: str, *, restart_on_exit: bool = True, initial_delay_s: float = 0.0):
        """Event-driven leader lease wrapper with >=30s safety fallback poll (A2, PERF-1, PERF-2)."""
        _completed_once = False
        _prev_child = None
        _first_run = True
        _error_streak = 0
        while True:
            if not restart_on_exit and _completed_once:
                return
            while not _bg_lease.is_leader:
                _leader_state_event.clear()
                try:
                    await asyncio.wait_for(_leader_state_event.wait(), timeout=30.0)
                except asyncio.TimeoutError:
                    pass
            if _first_run and initial_delay_s > 0.0 and not config.is_env_true("TESTING"):
                _first_run = False
                await asyncio.sleep(initial_delay_s)
                if not _bg_lease.is_leader:
                    continue
            _first_run = False
            # Never start a second singleton while a previous cancelled child is still alive (T1-2, U1-7)
            if _prev_child is not None:
                _wait_deadline = asyncio.get_running_loop().time() + 15.0
                while not _prev_child.done() and asyncio.get_running_loop().time() < _wait_deadline:
                    await asyncio.sleep(0.5)
                if not _prev_child.done():
                    LOGGER.warning("Previous leader job '%s' hung past drain timeout; forcing cancel.", name)
                    _prev_child.cancel()
                    try:
                        await asyncio.wait_for(asyncio.shield(_prev_child), timeout=2.0)
                    except asyncio.CancelledError:
                        _cur = asyncio.current_task()
                        if _cur is not None and hasattr(_cur, "cancelling") and _cur.cancelling() > 0:
                            raise
                    except Exception:
                        pass
                if _prev_child.done() and not _prev_child.cancelled():
                    try:
                        _pexc = _prev_child.exception()
                        if _pexc is not None:
                            LOGGER.warning("Previous leader job '%s' ended with error: %s", name, _pexc)
                    except Exception:
                        pass
                _prev_child = None
                if not _bg_lease.is_leader:
                    continue
            lease_lost = False
            _started_mono = asyncio.get_running_loop().time()
            child = track_task(coro_factory(), name=f"leader:{name}")
            try:
                while not child.done():
                    if not _bg_lease.is_leader:
                        lease_lost = True
                        LOGGER.warning("Leader lease lost; pausing singleton job '%s'.", name)
                        child.cancel()
                        try:
                            await asyncio.wait_for(asyncio.shield(child), timeout=3.0)
                        except asyncio.CancelledError:
                            _cur = asyncio.current_task()
                            if _cur is not None and hasattr(_cur, "cancelling") and _cur.cancelling() > 0:
                                raise
                        except Exception:
                            pass
                        if not child.done():
                            _prev_child = child
                        break
                    _lost_wait = track_task(_leader_lost_event.wait(), name=f"leader_lost_wait:{name}")
                    try:
                        await asyncio.wait({child, _lost_wait}, timeout=60.0, return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        if not _lost_wait.done():
                            _lost_wait.cancel()
                            try:
                                await _lost_wait
                            except asyncio.CancelledError:
                                _cur = asyncio.current_task()
                                if _cur is not None and hasattr(_cur, "cancelling") and _cur.cancelling() > 0:
                                    raise
                            except Exception:
                                pass
                if child.done() and not child.cancelled() and not lease_lost:
                    exc = child.exception()
                    if exc is not None:
                        _ran_s = asyncio.get_running_loop().time() - _started_mono
                        _error_streak = 1 if _ran_s >= 60.0 else (_error_streak + 1)
                        LOGGER.warning("Leader job '%s' exited with error (streak=%d): %s", name, _error_streak, exc)
                    elif not restart_on_exit:
                        _completed_once = True
                        return
                    else:
                        _error_streak = 0
                elif lease_lost:
                    _error_streak = 0
            except asyncio.CancelledError:
                child.cancel()
                try:
                    await asyncio.wait_for(child, timeout=2.0)
                except (asyncio.CancelledError, Exception):
                    pass
                raise
            except Exception as _lerr:
                _error_streak += 1
                LOGGER.warning("Leader wrapper '%s' error (streak=%d): %s", name, _error_streak, _lerr)
            _backoff_s = min(60.0, 5.0 * (2 ** min(_error_streak, 4))) if _error_streak > 0 else 5.0
            await asyncio.sleep(_backoff_s)

    async def _stop_clone_registry_on_lease_loss(kind: str):
        from nexichat.modules.clones.clone import stop_all_clones_on_lease_loss
        await stop_all_clones_on_lease_loss(kind)

    async def _leader_managed_clones(kind: str, starter_fn):
        try:
            await starter_fn()
            while True:
                try:
                    await asyncio.sleep(30.0)
                except asyncio.CancelledError:
                    raise
                except Exception as _lce:
                    LOGGER.debug("Leader clone hold loop notice (%s): %s", kind, _lce)
        except asyncio.CancelledError:
            await _stop_clone_registry_on_lease_loss(kind)
            raise

    # Phase C (PERF-1): stagger clone startups after Phase A bot online
    track_task(_run_when_leader(lambda: _leader_managed_clones("bot", restart_bots), "restart_bots", restart_on_exit=True, initial_delay_s=_boot_delays["phase_c_bots"]), name="restart_bots")
    track_task(_run_when_leader(lambda: _leader_managed_clones("id", restart_user_clones), "restart_user_clones", restart_on_exit=True, initial_delay_s=_boot_delays["phase_c_user_clones"]), name="restart_user_clones")

    # 5. Restore & Sync Database Strictly by Priority: #1 Telegram Cloud -> #2 MongoDB Atlas -> #3 Koyeb Cache
    try:
        from nexichat.database.chatbot import ensure_database_indexes, load_replies_cache
        from nexichat.database.telegram_db import (
            sync_database_from_telegram,
            sync_using_owner_userbot,
            start_periodic_telegram_sync,
            restore_from_telegram_master_index,
        )

        # Point 10 Standby Minimalism: ONLY leader restores master index, creates indexes, or preloads caches
        async def _leader_restore_and_runtime_state():
            try:
                from nexichat.database.cold_store import get_cold_store_stats
                _cs_stats = get_cold_store_stats()
                _is_warm = int(_cs_stats.get("replies", 0) or 0) > 0 or int(_cs_stats.get("timeline", 0) or 0) > 0
                if _is_warm:
                    await asyncio.wait_for(restore_from_telegram_master_index(nexichat), timeout=60.0)
                else:
                    await asyncio.wait_for(restore_from_telegram_master_index(nexichat), timeout=5.0)
            except Exception as ex:
                LOGGER.debug("Telegram Cloud Master Index startup notice: %s", ex)
            try:
                from nexichat.ai.engine import load_runtime_state_from_db
                await asyncio.wait_for(load_runtime_state_from_db(), timeout=4.0)
            except Exception as ex:
                LOGGER.debug("AI runtime state restore notice: %s", ex)

        async def _boot_mongo_and_shards():
            import nexichat as _nx_mod
            if getattr(_nx_mod.db, "is_in_memory", None) is True and not config.is_env_true("TESTING"):
                try:
                    await asyncio.wait_for(_nx_mod.retry_primary_mongo_boot(), timeout=24.0)
                except Exception as _re:
                    LOGGER.debug("Background Mongo boot recovery notice: %s", _re)
            await ensure_database_indexes()

        async def _staggered_cache_preload():
            await load_replies_cache(client=nexichat)

        track_task(_run_when_leader(_leader_restore_and_runtime_state, "tg_master_index_restore", restart_on_exit=False), name="tg_master_index_restore")
        track_task(_run_when_leader(_boot_mongo_and_shards, "db_indexes_and_shard_warmup", restart_on_exit=False, initial_delay_s=_boot_delays["phase_b_indexes"]), name="db_indexes_and_shard_warmup")
        track_task(_run_when_leader(_staggered_cache_preload, "db_cache_preload", restart_on_exit=False, initial_delay_s=_boot_delays["phase_b_cache"]), name="db_cache_preload")

        async def _initial_tg_sync():
            await asyncio.sleep(_boot_delays["phase_d_tg_initial"] if _boot_delays["phase_d_tg_initial"] > 0.0 else 2.0)
            from nexichat.storage_engine.instance_lease import instance_leader_lease as _ill
            if not _ill.is_leader:
                LOGGER.info("Standby instance skipping initial Telegram DB write/sync.")
                return
            try:
                from nexichat.modules.clones.clone import USER_CLONES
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
        track_task(_run_when_leader(lambda: start_periodic_telegram_sync(nexichat, interval_seconds=600), "tg_db_periodic_sync", initial_delay_s=_boot_delays["phase_d_tg_periodic"]), name="tg_db_periodic_sync")
    except Exception as ex:
        LOGGER.warning("Telegram DB sync task startup notice: %s", ex)

    # 5b. Recover & replay unprocessed pending DM batches persisted before restart (A4)
    async def _replay_recovered_on_boot():
        try:
            await asyncio.sleep(3.0)
            from nexichat.ai.chat_flow import chat_turn_coordinator
            replayed = await chat_turn_coordinator.replay_recovered_batches(nexichat)
            if replayed:
                LOGGER.info("♻️ Replayed %d recovered pending DM batch(es) after restart.", replayed)
        except Exception as _rec_ex:
            LOGGER.debug("Pending batch startup recovery notice: %s", _rec_ex)

    track_task(_run_when_leader(_replay_recovered_on_boot, "pending_batch_replay", restart_on_exit=False), name="pending_batch_replay")

    # 6. Storage & RAM Sentinel Monitor + Leader-Gated Singleton Background Jobs (A2)
    try:

        from nexichat.modules.admin.sentinel import sentinel_monitor_loop
        track_task(_run_when_leader(lambda: sentinel_monitor_loop(nexichat), "sentinel_monitor", initial_delay_s=_boot_delays["phase_d_sentinel"]), name="sentinel_monitor")
        from nexichat.ai.proactive_checkin import proactive_checkin_loop
        track_task(_run_when_leader(lambda: proactive_checkin_loop(nexichat, interval_seconds=900), "proactive_checkin", initial_delay_s=_boot_delays["phase_d_proactive"]), name="proactive_checkin_loop")
        from nexichat.mplugin.chat.chatbot import userbot_unread_catchup_loop
        track_task(_run_when_leader(lambda: userbot_unread_catchup_loop(interval_seconds=90), "userbot_unread_catchup", initial_delay_s=_boot_delays["phase_d_catchup"]), name="userbot_unread_catchup")
        from nexichat.ai.self_evolution import auto_evolution_background_loop
        track_task(_run_when_leader(lambda: auto_evolution_background_loop(interval_seconds=1800), "auto_evolution", initial_delay_s=_boot_delays["phase_d_evolution"]), name="auto_evolution_loop")
        from nexichat.healing.nightly_quota_distiller import nightly_quota_distiller_loop
        track_task(_run_when_leader(lambda: nightly_quota_distiller_loop(interval_seconds=900), "nightly_quota_distiller", initial_delay_s=_boot_delays["phase_d_distiller"]), name="nightly_quota_distiller")
        from nexichat.database.nextgen_storage import user_graph_flush_loop
        track_task(_run_when_leader(lambda: user_graph_flush_loop(interval_seconds=12), "user_graph_flush"), name="user_graph_write_behind_flush")
    except Exception as ex:
        LOGGER.warning("Storage sentinel monitor startup notice: %s", ex)

    # 7. Start Instagram AI Userbot (leader-owned lifetime; stops cleanly on lease loss — T1-3)
    try:
        from nexichat.integrations.instagram_bot import start_instagram_bot, stop_instagram_bot

        async def _ig_leader_job():
            res = await start_instagram_bot()
            if res is None:
                # Disabled or not configured: sleep so leader wrapper doesn't spin or latch prematurely
                await asyncio.sleep(300.0)
                return
            # U1-1: start_instagram_bot() may return an InstagramUserbot instance (with _worker_task) or an awaitable Task
            worker = getattr(res, "_worker_task", None)
            if worker is None and hasattr(res, "__await__"):
                worker = res
            try:
                if worker is not None:
                    await worker
                else:
                    # Bot object started without an exposed worker task; hold until cancelled
                    while getattr(res, "is_running", True):
                        await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                await stop_instagram_bot()
                raise

        track_task(_run_when_leader(_ig_leader_job, "instagram_userbot", restart_on_exit=True), name="instagram_userbot")
    except Exception as ex:
        LOGGER.warning("Instagram userbot startup notice: %s", ex)

    # 8. Register Global Bot Commands in Telegram UI

    try:
        await asyncio.wait_for(
            nexichat.set_bot_commands(
                commands=[
                BotCommand("start", "Start the bot & main menu"),
                BotCommand("help", "Help & all commands guide"),
                BotCommand("chatbot", "Toggle Anshika chat (on/off)"),
                BotCommand("reactions", "Toggle reactions (on/off)"),
                BotCommand("setreactions", "Set custom group reactions"),
                BotCommand("resetreactions", "Reset default group reactions"),
                BotCommand("setname", "Set your custom nickname for AI"),
                BotCommand("forget", "Reset your own DM chat memory 🧹"),
                BotCommand("ask", "Ask Anshika any question"),
                BotCommand("afk", "Set AFK status 😴"),
                BotCommand("tagall", "Mention all members in batches 📢"),
                BotCommand("cancel", "Cancel tag-all process 🛑"),
                BotCommand("dice", "Dice match game vs Anshika 🎲"),
                BotCommand("toss", "Flip coin (Heads/Tails) 🪙"),
                BotCommand("truth", "Fun spicy truth game"),
                BotCommand("dare", "Exciting dare game"),
                BotCommand("roast", "Playful roast card 🔥"),
                BotCommand("quote", "Generate quote card 📜"),
                BotCommand("shayri", "Hindi life & friendship shayari"),
                BotCommand("joke", "Funny joke generator"),
                BotCommand("draw", "Free AI image generator"),
                BotCommand("welcome", "Group welcome card toggle"),
                BotCommand("profile", "View your VIP profile card"),
                BotCommand("security", "Group shield & antilink protection 🛡️"),
                BotCommand("antilink", "Toggle group anti-link security"),
                BotCommand("antispam", "Toggle group flood protector"),
                BotCommand("antiscam", "Toggle AI crypto/job/raid scam shield 🛡️"),
                BotCommand("evolve", "Self-learning & self-healing panel"),
                BotCommand("framework", "Modular Plugin & Auto-Evolution Framework 🧩"),
        BotCommand("dbhealth", "Live Telegram DB & realism health"),
        BotCommand("checkin", "Toggle proactive DM follow-up check-ins 🔔"),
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
            ),
            timeout=12.0,
        )
        LOGGER.info("Bot commands set successfully.")
    except Exception as ex:
        LOGGER.error("Failed to set bot commands: %s", ex)

    _self_heal_wd = None
    try:
        from nexichat.healing.watchdog import (
            SelfHealWatchdog,
            heal_disconnected_clones,
            heal_mongodb_connection,
            heal_telegram_db_channel,
        )
        from nexichat.healing.api_shield import maybe_send_live_low_api_alert
        from nexichat.modules.clones.clone import CLONE_CLIENTS, USER_CLONES

        async def _periodic_live_checks():
            try:
                from nexichat.utils.tg_compat import flush_gate_reject_summaries
                flush_gate_reject_summaries(LOGGER, force=False)
            except Exception:
                pass
            try:
                from nexichat.database.missed_reply_catchup import report_clone_ownership_and_check_mismatch_async
                _conn_cids = list(CLONE_CLIENTS.keys()) + list(USER_CLONES.keys())
                async def _alert_owner(msg_txt: str):
                    try:
                        await nexichat.send_message(int(OWNER_ID), msg_txt)
                    except Exception:
                        pass
                await report_clone_ownership_and_check_mismatch_async(
                    _live_mongo_db(),
                    instance_id=_bg_lease.instance_id,
                    is_leader=bool(_bg_lease.is_leader),
                    connected_clone_ids=_conn_cids,
                    owner_alert_fn=_alert_owner,
                )
            except Exception:
                pass
            if not _bg_lease.is_leader:
                return
            m_heal = await heal_mongodb_connection()
            if m_heal.get("recovered"):
                try:
                    from nexichat.database.chatbot import (
                        ensure_database_indexes as _ensure_idx,
                        purge_low_quality_db_entries as _purge_low,
                    )
                    # PERF-5: _ensure_idx() already performs warmup_all_shards() once
                    await _ensure_idx()
                    await _purge_low()
                except Exception as _rec_err:
                    LOGGER.debug("Post-recovery Mongo maintenance notice: %s", _rec_err)
            await heal_disconnected_clones(CLONE_CLIENTS)
            await heal_disconnected_clones(USER_CLONES, kind="id")
            await maybe_send_live_low_api_alert(nexichat, live_ping=False)
            try:
                from nexichat.healing.api_shield import run_idle_surplus_cycle
                await run_idle_surplus_cycle(nexichat)
            except Exception:
                pass
            try:
                from nexichat.ai.self_learning import run_self_learning_maintenance
                async def _run_sl_maint():
                    return await asyncio.to_thread(run_self_learning_maintenance)

                await asyncio.wait_for(_run_sl_maint(), timeout=25.0)
                await heal_telegram_db_channel(nexichat)
            except Exception:
                pass

        _self_heal_wd = SelfHealWatchdog(
            interval_s=180.0,
            ram_threshold_mb=380.0,
            extra_checks=[_periodic_live_checks],
        )
        try:
            from nexichat.framework import bootstrap_framework
            fw_snap = bootstrap_framework()
            LOGGER.info(
                "🧩 NexiCore Framework bootstrapped (%d plugins discovered, %d middleware layers).",
                fw_snap["plugins"]["total_plugins"],
                len(fw_snap["middleware"]),
            )
        except Exception as fw_ex:
            LOGGER.debug("NexiCore framework bootstrap notice: %s", fw_ex)
        _self_heal_wd.start()
        LOGGER.info("🩺 12-Pillar SelfHealWatchdog (CPU-tuned 180s/9m) + Live Low-API Owner Alert started.")
    except Exception as ex:
        LOGGER.warning("SelfHealWatchdog startup notice: %s", ex)

    LOGGER.info("@%s Started.", nexichat.username)
    try:
        await idle()
    except (asyncio.CancelledError, KeyboardInterrupt):
        LOGGER.info("Shutdown signal received.")
    finally:
        LOGGER.info("🛑 Gracefully stopping nexichat & releasing Pyrogram SQLite sessions...")
        # Phase 1: Flush dirty state BEFORE cancelling background tasks or closing clients (N4-25)
        try:
            from nexichat.ai.engine import persist_runtime_state_now
            await asyncio.wait_for(persist_runtime_state_now(), timeout=3.0)
        except Exception as e:
            LOGGER.debug("AI runtime state flush notice: %s", e)
        try:
            from nexichat.database.telegram_db import flush_all_dm_chat_uploads
            await asyncio.wait_for(flush_all_dm_chat_uploads(nexichat), timeout=5.0)
        except Exception as e:
            LOGGER.debug("DM upload flush notice: %s", e)
        try:
            from nexichat.database.telegram_db import save_self_learning_vault_to_telegram
            await asyncio.wait_for(save_self_learning_vault_to_telegram(nexichat, force=True), timeout=4.0)
        except Exception as e:
            LOGGER.debug("Self-learning vault flush notice: %s", e)
        try:
            from nexichat.database.telegram_db import flush_master_index_if_dirty
            await asyncio.wait_for(flush_master_index_if_dirty(nexichat, force=True), timeout=4.0)
        except Exception as e:
            LOGGER.debug("Master index flush notice: %s", e)
        try:
            from nexichat.storage_engine.user_graph import user_graph_store
            await asyncio.wait_for(user_graph_store.flush_dirty_async(max_batch=500), timeout=3.0)
        except Exception:
            pass
        # Phase 2: Stop watchdog, cancel background tasks, release leader lease
        try:
            if _self_heal_wd is not None:
                await asyncio.wait_for(_self_heal_wd.stop(), timeout=3.0)
        except Exception:
            pass
        try:
            await asyncio.wait_for(cancel_tracked_tasks(), timeout=5.0)
        except Exception as e:
            LOGGER.debug("Background task cancellation notice: %s", e)
        try:
            from nexichat.storage_engine.instance_lease import instance_leader_lease
            instance_leader_lease.force_step_down("shutdown")
            _bg_lease.remove_state_listener(_on_lease_state_change)
            await asyncio.wait_for(
                instance_leader_lease.release_async(_live_mongo_db()),
                timeout=2.0,
            )
        except Exception:
            pass
        try:
            from nexichat.ai.engine import close_async_http_clients
            await close_async_http_clients()
        except Exception:
            pass
        try:
            from nexichat.ai.live_grounding import close_grounding_http_client
            await close_grounding_http_client()
        except Exception:
            pass
        try:
            from nexichat.integrations.instagram_bot import stop_instagram_bot
            await asyncio.wait_for(stop_instagram_bot(), timeout=4.0)
        except Exception as e:
            LOGGER.debug("Instagram stop notice: %s", e)
        # Phase 3: Parallel clone stop under a strict total shutdown budget (N4-25)
        try:
            from nexichat.modules.clones.clone import CLONE_CLIENTS, USER_CLONES
            async def _stop_clone_client(clone_client):
                await asyncio.wait_for(clone_client.stop(), timeout=3.0)
            stop_coros = []
            for clone_dict in (CLONE_CLIENTS, USER_CLONES):
                for clone_client in list(clone_dict.values()):
                    if getattr(clone_client, "is_connected", False):
                        stop_coros.append(_stop_clone_client(clone_client))
                clone_dict.clear()
            if stop_coros:
                await asyncio.wait_for(asyncio.gather(*stop_coros, return_exceptions=True), timeout=6.0)
        except Exception as e:
            LOGGER.debug("Clone stop notice: %s", e)
        try:
            if getattr(nexichat, "is_connected", False):
                await asyncio.wait_for(nexichat.stop(), timeout=5.0)
        except Exception as e:
            LOGGER.debug("Stop exception notice: %s", e)
        try:
            from nexichat.database.cold_store import close_cold_store
            await asyncio.wait_for(asyncio.to_thread(close_cold_store), timeout=3.0)
        except Exception:
            pass
        try:
            import nexichat as _nx
            for _cli_attr in ("mongo", "_mongo_async", "mongodb"):
                _cli = getattr(_nx, _cli_attr, None)
                if _cli is not None and hasattr(_cli, "close"):
                    try:
                        _cli.close()
                    except Exception:
                        pass
            from nexichat.storage_engine.shard_router import mongo_shard_router
            mongo_shard_router.configure([])
        except Exception as e:
            LOGGER.debug("MongoDB client close notice: %s", e)
        LOGGER.info("✅ All sessions safely flushed. Ready for clean Koyeb rebuild.")



if __name__ == "__main__":
    try:
        asyncio.get_event_loop().run_until_complete(anony_boot())
    except KeyboardInterrupt:
        pass
    finally:
        LOGGER.info("VIP Reaction Bot stopped safely.")

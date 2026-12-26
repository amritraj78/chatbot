import logging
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
  Ye file Bot ke authorized Sudoers (co-admins) ko database me save, fetch aur
  remove karne ka kaam karti hai.

Kaise kaam karta hai?
  1. get_sudoers(): MongoDB me `sudoers` collection se authorized user IDs fetch karta hai.
  2. add_sudo(user_id): Naye sudo user ko add karta hai.
  3. remove_sudo(user_id): Sudo user ko remove karta hai.
================================================================================
"""

import asyncio
import inspect
import time

logger = logging.getLogger(__name__)
from collections import OrderedDict
from typing import Optional
import threading
from nexichat import mongodb
from nexichat.utils.cache_utils import stable_method_id

sudoersdb = mongodb.sudoers
_SUDOERS_CACHE: OrderedDict = OrderedDict()
_SUDOERS_CACHE_TTL_S = 60.0
_SUDOERS_CACHE_MAX = 500
_DB_OP_TIMEOUT_S = 6.0
_SUDO_WRITE_LOCKS: dict = {}


def _get_sudo_write_lock(bot_id: Optional[int] = None) -> asyncio.Lock:
    lock = _SUDO_WRITE_LOCKS.get(bot_id)
    if lock is None:
        lock = asyncio.Lock()
        if len(_SUDO_WRITE_LOCKS) > 512:
            for _lk in [k for k, v in list(_SUDO_WRITE_LOCKS.items()) if not v.locked()]:
                _SUDO_WRITE_LOCKS.pop(_lk, None)
        _SUDO_WRITE_LOCKS[bot_id] = lock
    return lock


def _sudo_cache_key(bot_id: Optional[int] = None) -> tuple:
    inner = getattr(sudoersdb, "_col", getattr(sudoersdb, "_collection", sudoersdb))
    cluster_idx = getattr(mongodb, "_active_cluster_idx", None)
    return (
        id(sudoersdb),
        id(inner),
        stable_method_id(sudoersdb, "find_one"),
        cluster_idx,
        getattr(sudoersdb, "name", "sudoers"),
        bot_id,
    )


def invalidate_sudoers_cache(bot_id: Optional[int] = None) -> None:
    if bot_id is None:
        _SUDOERS_CACHE.clear()
        return
    for k in [k for k in list(_SUDOERS_CACHE.keys()) if k[-1] == bot_id]:
        _SUDOERS_CACHE.pop(k, None)


def _sudo_query(bot_id: Optional[int] = None) -> dict:
    return {"sudo": "sudo"} if bot_id is None else {"sudo": f"clone_{bot_id}"}


async def _call_db(fn, *args, timeout_s: Optional[float] = None, cancel_event: Optional[threading.Event] = None, on_late_complete=None, **kwargs):
    eff = max(0.2, float(_DB_OP_TIMEOUT_S if timeout_s is None else timeout_s))
    _cancel = cancel_event or threading.Event()

    async def _exec():
        if inspect.iscoroutinefunction(fn):
            return await fn(*args, **kwargs)
        if hasattr(sudoersdb, "_data") or "motor" in type(sudoersdb).__module__.lower():
            res = fn(*args, **kwargs)
        else:
            def _guarded_sync():
                if _cancel.is_set():
                    return None
                try:
                    return fn(*args, **kwargs)
                finally:
                    if _cancel.is_set() and callable(on_late_complete):
                        try:
                            on_late_complete()
                        except Exception:
                            logger.debug("late-complete hook error", exc_info=True)
            res = await asyncio.wait_for(asyncio.to_thread(_guarded_sync), timeout=eff)
        if inspect.isawaitable(res):
            return await res
        return res

    try:
        return await asyncio.wait_for(_exec(), timeout=eff)
    except asyncio.TimeoutError:
        _cancel.set()
        if callable(on_late_complete):
            try:
                on_late_complete()
            except Exception:
                logger.debug("timeout invalidate error", exc_info=True)
        logger.warning("Sudo DB operation timed out after %.2fs; flagged cancel & invalidated cache (S4-23).", eff)
        raise


async def get_sudoers(bot_id: Optional[int] = None) -> list:
    ckey = _sudo_cache_key(bot_id)
    now = time.monotonic()
    cached = _SUDOERS_CACHE.get(ckey)
    if cached is not None:
        vals, exp = cached
        if now < exp:
            _SUDOERS_CACHE.move_to_end(ckey)
            return list(vals)
        _SUDOERS_CACHE.pop(ckey, None)
    try:
        sudoers = await _call_db(sudoersdb.find_one, _sudo_query(bot_id))
        raw_val = sudoers.get("sudoers", []) if sudoers else []
        if isinstance(raw_val, (str, bytes)):
            s = raw_val.decode("utf-8", errors="ignore") if isinstance(raw_val, bytes) else raw_val
            s = s.strip()
            result = []
            if s.isdigit():
                ival = int(s)
                if ival > 0:
                    result.append(ival)
            logger.warning("Coerced malformed string sudoers field safely")
        elif isinstance(raw_val, (list, tuple, set)):
            result = []
            seen: set[int] = set()
            for item in raw_val:
                if isinstance(item, (bool, float)):
                    logger.warning("Dropping non-int sudoer entry: %r", item)
                    continue
                try:
                    ival = int(item)
                    if ival > 0 and ival not in seen:
                        seen.add(ival)
                        result.append(ival)
                except (TypeError, ValueError):
                    logger.warning("Dropping malformed sudoer entry: %r", item)
        else:
            if raw_val is not None:
                logger.warning("Dropping malformed non-list sudoers field of type %s", type(raw_val).__name__)
            result = []
        if len(_SUDOERS_CACHE) >= _SUDOERS_CACHE_MAX:
            _SUDOERS_CACHE.popitem(last=False)
        _SUDOERS_CACHE[ckey] = (tuple(result), now + _SUDOERS_CACHE_TTL_S)
        return result
    except Exception:
        return []


async def _refresh_main_sudoers_filter() -> None:
    try:
        from nexichat import sync_sudoers_filter
        fresh = await get_sudoers(None)
        sync_sudoers_filter(fresh)
    except Exception:
        pass


async def add_sudo(user_id: int, bot_id: Optional[int] = None) -> bool:
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        return False
    async with _get_sudo_write_lock(bot_id):
        try:
            await _call_db(
                sudoersdb.update_one,
                _sudo_query(bot_id),
                {"$addToSet": {"sudoers": user_id}},
                upsert=True,
                on_late_complete=lambda: invalidate_sudoers_cache(bot_id),
            )
            invalidate_sudoers_cache(bot_id)
            if bot_id is None:
                await _refresh_main_sudoers_filter()
            return True
        except Exception:
            invalidate_sudoers_cache(bot_id)
            return False


async def remove_sudo(user_id: int, bot_id: Optional[int] = None) -> bool:
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        return False
    async with _get_sudo_write_lock(bot_id):
        try:
            res = await _call_db(
                sudoersdb.update_one,
                _sudo_query(bot_id),
                {"$pull": {"sudoers": user_id}},
                upsert=False,
                on_late_complete=lambda: invalidate_sudoers_cache(bot_id),
            )
            invalidate_sudoers_cache(bot_id)
            if bot_id is None:
                await _refresh_main_sudoers_filter()

            # U4-13: Removing an absent user is idempotent — return True whenever the update succeeded
            matched = getattr(res, "matched_count", None)
            mod = getattr(res, "modified_count", None)
            if mod is not None and int(mod) > 0:
                return True
            if matched is not None and int(matched) >= 0:
                return True
            return True
        except Exception:
            invalidate_sudoers_cache(bot_id)
            return False


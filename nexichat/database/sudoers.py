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

from nexichat.utils.cache_utils import stable_method_id
import asyncio
import inspect
import time
from collections import OrderedDict
from typing import Optional
from nexichat import mongodb

sudoersdb = mongodb.sudoers
_SUDOERS_CACHE: OrderedDict = OrderedDict()
_SUDOERS_CACHE_TTL_S = 60.0
_SUDOERS_CACHE_MAX = 500
_DB_OP_TIMEOUT_S = 6.0


def _sudo_cache_key(bot_id: Optional[int] = None) -> tuple:
    return (id(sudoersdb), stable_method_id(sudoersdb, "find_one"), bot_id)


def invalidate_sudoers_cache(bot_id: Optional[int] = None) -> None:
    if bot_id is None:
        _SUDOERS_CACHE.clear()
        return
    for k in [k for k in list(_SUDOERS_CACHE.keys()) if k[2] == bot_id]:
        _SUDOERS_CACHE.pop(k, None)


def _sudo_query(bot_id: Optional[int] = None) -> dict:
    return {"sudo": "sudo"} if bot_id is None else {"sudo": f"clone_{bot_id}"}


async def _call_db(fn, *args, timeout_s: Optional[float] = None, **kwargs):
    async def _exec():
        if inspect.iscoroutinefunction(fn):
            return await fn(*args, **kwargs)
        if hasattr(sudoersdb, "_data") or "motor" in type(sudoersdb).__module__.lower():
            res = fn(*args, **kwargs)
        else:
            res = await asyncio.wait_for(asyncio.to_thread(fn, *args, **kwargs), timeout=10.0)
        if inspect.isawaitable(res):
            return await res
        return res

    eff = _DB_OP_TIMEOUT_S if timeout_s is None else timeout_s
    return await asyncio.wait_for(_exec(), timeout=max(0.2, float(eff)))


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
        result = list(sudoers.get("sudoers", [])) if sudoers else []
        if len(_SUDOERS_CACHE) >= _SUDOERS_CACHE_MAX:
            _SUDOERS_CACHE.popitem(last=False)
        _SUDOERS_CACHE[ckey] = (tuple(result), now + _SUDOERS_CACHE_TTL_S)
        return result
    except Exception:
        return []


async def add_sudo(user_id: int, bot_id: Optional[int] = None) -> bool:
    if not isinstance(user_id, int) or user_id <= 0:
        return False
    try:
        await _call_db(
            sudoersdb.update_one,
            _sudo_query(bot_id),
            {"$addToSet": {"sudoers": user_id}},
            upsert=True,
        )
        invalidate_sudoers_cache(bot_id)
        return True
    except Exception:
        return False


async def remove_sudo(user_id: int, bot_id: Optional[int] = None) -> bool:
    if not isinstance(user_id, int) or user_id <= 0:
        return False
    try:
        await _call_db(
            sudoersdb.update_one,
            _sudo_query(bot_id),
            {"$pull": {"sudoers": user_id}},
            upsert=False,
        )
        invalidate_sudoers_cache(bot_id)
        return True
    except Exception:
        return False


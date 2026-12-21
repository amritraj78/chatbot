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
from typing import Optional
from nexichat import mongodb

sudoersdb = mongodb.sudoers


def _sudo_query(bot_id: Optional[int] = None) -> dict:
    return {"sudo": "sudo"} if bot_id is None else {"sudo": f"clone_{bot_id}"}


async def _call_db(fn, *args, **kwargs):
    if inspect.iscoroutinefunction(fn):
        return await fn(*args, **kwargs)
    if hasattr(sudoersdb, "_data") or "motor" in type(sudoersdb).__module__.lower():
        res = fn(*args, **kwargs)
    else:
        res = await asyncio.to_thread(fn, *args, **kwargs)
    if inspect.isawaitable(res):
        return await res
    return res


async def get_sudoers(bot_id: Optional[int] = None) -> list:
    try:
        sudoers = await _call_db(sudoersdb.find_one, _sudo_query(bot_id))
        if not sudoers:
            return []
        return list(sudoers.get("sudoers", []))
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
        return True
    except Exception:
        return False


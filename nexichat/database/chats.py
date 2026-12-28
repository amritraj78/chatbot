from typing import Optional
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
  Ye file bot ke served groups (chats) ko MongoDB aur Telegram DB Channel dono
  me track aur save karne ka kaam karti hai.

Kaise kaam karta hai?
  1. Jab bot kisi group me add hota hai ya koi command chalti hai, add_served_chat()
     chat ko MongoDB me save karta hai aur saath me Telegram Channel me bhi log karta hai.
  2. Broadcast (Gcast) aur Stats ke waqt get_served_chats() sari chats return karta hai.
================================================================================
"""

import asyncio
from nexichat import db
from nexichat.utils.cache_utils import BoundedDict as _BoundedDict, stable_method_id
from nexichat.utils.tg_compat import is_userbot_me

chatsdb = db.chatsdb
_SEEN_SERVED_CHATS: _BoundedDict = _BoundedDict(max_size=5000)


def _chats_tok():
    return (getattr(chatsdb, 'name', 'chatsdb'), stable_method_id(chatsdb, 'find_one'))


async def get_served_chats(*, max_items: Optional[int] = 10000) -> list:
    if max_items is not None and int(max_items) <= 0:
        raise ValueError("max_items must be a positive integer or None")
    try:
        chats = chatsdb.find({"chat_id": {"$lt": 0}})
        if not chats:
            return []
        if hasattr(chats, "to_list"):
            return list(await asyncio.wait_for(chats.to_list(length=max_items), timeout=15.0))
        async def _drain():
            out = []
            async for doc in chats:
                out.append(doc)
                if max_items is not None and len(out) >= max_items:
                    break
            return out
        return await asyncio.wait_for(_drain(), timeout=15.0)
    except Exception:
        return []


async def count_served_chats() -> int:
    """Fast count of served chats without loading up to 10,000 documents into RAM."""
    try:
        if hasattr(chatsdb, "count_documents"):
            return int(await asyncio.wait_for(chatsdb.count_documents({"chat_id": {"$lt": 0}}), timeout=8.0))
        return len(await get_served_chats())
    except Exception:
        return 0


async def is_served_chat(chat_id: int) -> bool:
    if (_chats_tok(), chat_id) in _SEEN_SERVED_CHATS:
        return True
    try:
        chat = await asyncio.wait_for(chatsdb.find_one({"chat_id": chat_id}), timeout=6.0)
        if chat:
            _SEEN_SERVED_CHATS[(_chats_tok(), chat_id)] = True
        return bool(chat)
    except Exception:
        return False


async def add_served_chat(chat_id: int, client=None, chat=None):
    if not chat_id:
        return None
    db_tok = _chats_tok()
    if (db_tok, chat_id) in _SEEN_SERVED_CHATS:
        return None
    try:
        is_served = await is_served_chat(chat_id)
        if is_served:
            return None
        res = await asyncio.wait_for(
            chatsdb.update_one(
                {"chat_id": chat_id},
                {"$set": {"chat_id": chat_id}},
                upsert=True,
            ),
            timeout=6.0,
        )
        _SEEN_SERVED_CHATS[(db_tok, chat_id)] = True
        if client and chat and not is_userbot_me(getattr(client, "me", None)):
            try:
                from nexichat.database.telegram_db import log_chat_to_telegram
                await asyncio.wait_for(log_chat_to_telegram(client, chat), timeout=5.0)
            except Exception:
                pass
        return res
    except Exception:
        return None


async def remove_served_chat(chat_id: int):
    try:
        return await asyncio.wait_for(chatsdb.delete_many({"chat_id": chat_id}), timeout=6.0)
    except Exception:
        return None
    finally:
        _SEEN_SERVED_CHATS.pop((_chats_tok(), chat_id), None)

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

from nexichat import db

chatsdb = db.chatsdb
_SEEN_SERVED_CHATS: set = set()


async def get_served_chats() -> list:
    try:
        chats = chatsdb.find({"chat_id": {"$lt": 0}})
        if not chats:
            return []
        return list(await chats.to_list(length=10000))
    except Exception:
        return []


async def is_served_chat(chat_id: int) -> bool:
    if (id(chatsdb), chat_id) in _SEEN_SERVED_CHATS:
        return True
    try:
        chat = await chatsdb.find_one({"chat_id": chat_id})
        if chat:
            if len(_SEEN_SERVED_CHATS) > 5000:
                _SEEN_SERVED_CHATS.clear()
            _SEEN_SERVED_CHATS.add((id(chatsdb), chat_id))
        return bool(chat)
    except Exception:
        return False


async def add_served_chat(chat_id: int, client=None, chat=None):
    if not chat_id:
        return None
    db_tok = id(chatsdb)
    if (db_tok, chat_id) in _SEEN_SERVED_CHATS:
        return None
    try:
        is_served = await is_served_chat(chat_id)
        if is_served:
            return None
        res = await chatsdb.update_one(
            {"chat_id": chat_id},
            {"$set": {"chat_id": chat_id}},
            upsert=True,
        )
        if len(_SEEN_SERVED_CHATS) > 5000:
            _SEEN_SERVED_CHATS.clear()
        _SEEN_SERVED_CHATS.add((db_tok, chat_id))
        if client and chat:
            try:
                from nexichat.database.telegram_db import log_chat_to_telegram
                await log_chat_to_telegram(client, chat)
            except Exception:
                pass
        return res
    except Exception:
        return None


async def remove_served_chat(chat_id: int):
    _SEEN_SERVED_CHATS.discard((id(chatsdb), chat_id))
    try:
        is_served = await is_served_chat(chat_id)
        if not is_served:
            return None
        return await chatsdb.delete_many({"chat_id": chat_id})
    except Exception:
        return None

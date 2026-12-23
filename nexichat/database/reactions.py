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
  Ye file Reactions aur Welcome Card ke database settings save karti hai:
  1. DEFAULT_EMOJIS: Agar chat me koi custom emoji set na ho toh default emojis.
  2. is_reactions_enabled / set_reactions_enabled: Reactions on/off status.
  3. get_chat_emojis / set_chat_emojis / reset_chat_emojis: Custom emoji list.
  4. is_welcome_enabled / set_welcome_enabled: Welcome card on/off status.
================================================================================
"""

from nexichat.utils.cache_utils import stable_method_id
import asyncio
from collections import OrderedDict
import logging
import time
from typing import Any, List, Optional, Tuple
from nexichat import db

logger = logging.getLogger(__name__)
reactionsdb = db.reactions

# Default emojis used when no custom emojis are set for a chat (All 100% supported by Telegram Bot API)
DEFAULT_EMOJIS = ["👍", "❤️", "🔥", "🥰", "👏", "🎉", "🤩", "👌", "😍", "⚡", "🫡", "💯"]

_SETTINGS_CACHE_TTL_S = 60.0
_SETTINGS_CACHE_MAX = 1000
_SETTINGS_DOC_CACHE: "OrderedDict[Tuple[int, int, Any, int], Tuple[float, Optional[dict]]]" = OrderedDict()


def _chat_query(chat_id: int, bot_id: Optional[int] = None) -> dict:
    return {"chat_id": chat_id} if bot_id is None else {"clone_chat_key": f"{bot_id}:{chat_id}", "bot_id": bot_id}


async def _find_cached_doc(coll: Any, chat_id: int, bot_id: Optional[int] = None) -> Optional[dict]:
    """Fetch a per-chat settings doc with a 60s collection-scoped RAM cache to eliminate per-message DB round-trips."""
    ckey = (id(coll), stable_method_id(coll, "find_one"), bot_id, int(chat_id))
    now_m = time.monotonic()
    hit = _SETTINGS_DOC_CACHE.get(ckey)
    if hit is not None:
        exp, doc = hit
        if now_m < exp:
            _SETTINGS_DOC_CACHE.move_to_end(ckey)
            return doc
        _SETTINGS_DOC_CACHE.pop(ckey, None)

    doc = await asyncio.wait_for(coll.find_one(_chat_query(chat_id, bot_id)), timeout=6.0)
    _SETTINGS_DOC_CACHE[ckey] = (now_m + _SETTINGS_CACHE_TTL_S, doc if isinstance(doc, dict) else None)
    _SETTINGS_DOC_CACHE.move_to_end(ckey)
    while len(_SETTINGS_DOC_CACHE) > _SETTINGS_CACHE_MAX:
        _SETTINGS_DOC_CACHE.popitem(last=False)
    return doc


def _invalidate_cached_doc(coll: Any, chat_id: int, bot_id: Optional[int] = None) -> None:
    cid = id(coll)
    target_chat = int(chat_id)
    for k in [k for k in list(_SETTINGS_DOC_CACHE.keys()) if k[0] == cid and k[2] == bot_id and k[3] == target_chat]:
        _SETTINGS_DOC_CACHE.pop(k, None)


async def is_reactions_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if automatic reactions are enabled for this chat (defaults to True)."""
    try:
        chat = await _find_cached_doc(reactionsdb, chat_id, bot_id)
        if not chat:
            return True
        val = chat.get("enabled", True)
        return True if val is None else bool(val)
    except Exception as e:
        logger.debug(f"is_reactions_enabled error: {e}")
        return True


async def set_reactions_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable reactions for a specific chat."""
    _invalidate_cached_doc(reactionsdb, chat_id, bot_id)
    try:
        await asyncio.wait_for(reactionsdb.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"enabled": enabled}},
            upsert=True,
        ), timeout=6.0)
    except Exception as e:
        logger.warning(f"set_reactions_enabled failed for {chat_id}: {e}")


async def get_chat_emojis(chat_id: int, bot_id: Optional[int] = None) -> List[str]:
    """Get the list of emojis configured for a chat. Returns DEFAULT_EMOJIS if unset."""
    try:
        chat = await _find_cached_doc(reactionsdb, chat_id, bot_id)
        if not chat or "emojis" not in chat or not chat["emojis"]:
            return list(DEFAULT_EMOJIS)
        return list(chat["emojis"])
    except Exception as e:
        logger.debug(f"get_chat_emojis error: {e}")
        return list(DEFAULT_EMOJIS)


async def set_chat_emojis(chat_id: int, emojis: List[str], bot_id: Optional[int] = None):
    """Set custom reaction emojis for a specific chat."""
    _invalidate_cached_doc(reactionsdb, chat_id, bot_id)
    try:
        await asyncio.wait_for(reactionsdb.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"emojis": list(emojis)}},
            upsert=True,
        ), timeout=6.0)
    except Exception as e:
        logger.warning(f"set_chat_emojis failed for {chat_id}: {e}")


async def reset_chat_emojis(chat_id: int, bot_id: Optional[int] = None):
    """Reset a chat's custom emojis back to the default list."""
    _invalidate_cached_doc(reactionsdb, chat_id, bot_id)
    try:
        await asyncio.wait_for(reactionsdb.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"emojis": list(DEFAULT_EMOJIS)}},
            upsert=True,
        ), timeout=6.0)
    except Exception as e:
        logger.warning(f"reset_chat_emojis failed for {chat_id}: {e}")


welcome_db = db.welcome_status


async def is_welcome_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if welcome messages are enabled for a chat (defaults to True)."""
    try:
        doc = await _find_cached_doc(welcome_db, chat_id, bot_id)
        if not doc:
            return True
        val = doc.get("enabled", True)
        return True if val is None else bool(val)
    except Exception as e:
        logger.debug(f"is_welcome_enabled error: {e}")
        return True


async def set_welcome_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable welcome messages for a chat."""
    _invalidate_cached_doc(welcome_db, chat_id, bot_id)
    try:
        mode = "on" if enabled else "off"
        await asyncio.wait_for(welcome_db.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"enabled": bool(enabled), "mode": mode}},
            upsert=True,
        ), timeout=6.0)
    except Exception as e:
        logger.warning(f"set_welcome_enabled failed for {chat_id}: {e}")


async def get_welcome_mode(chat_id: int, bot_id: Optional[int] = None) -> str:
    """Return welcome mode: 'auto' (default), 'on', or 'off'."""
    try:
        doc = await _find_cached_doc(welcome_db, chat_id, bot_id)
        if not doc:
            return "auto"
        mode = str(doc.get("mode") or "").strip().lower()
        if mode in ("auto", "on", "off"):
            return mode
        val = doc.get("enabled", True)
        return "auto" if (val is None or bool(val)) else "off"
    except Exception as e:
        logger.debug(f"get_welcome_mode error: {e}")
        return "auto"


async def set_welcome_mode(chat_id: int, mode: str, bot_id: Optional[int] = None):
    """Set welcome mode to 'auto', 'on', or 'off'."""
    _invalidate_cached_doc(welcome_db, chat_id, bot_id)
    norm = str(mode or "auto").strip().lower()
    if norm not in ("auto", "on", "off"):
        norm = "auto"
    try:
        await asyncio.wait_for(welcome_db.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"enabled": norm != "off", "mode": norm}},
            upsert=True,
        ), timeout=6.0)
    except Exception as e:
        logger.warning(f"set_welcome_mode failed for {chat_id}: {e}")


security_db = db.security_status


async def is_antilink_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if Anti-Link is enabled for a group (defaults to False)."""
    try:
        doc = await _find_cached_doc(security_db, chat_id, bot_id)
        if not doc:
            return False
        val = doc.get("antilink", False)
        return False if val is None else bool(val)
    except Exception as e:
        logger.debug(f"is_antilink_enabled error: {e}")
        return False


async def set_antilink_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable Anti-Link for a group."""
    _invalidate_cached_doc(security_db, chat_id, bot_id)
    try:
        await asyncio.wait_for(security_db.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"antilink": enabled}},
            upsert=True,
        ), timeout=6.0)
    except Exception as e:
        logger.warning(f"set_antilink_enabled failed for {chat_id}: {e}")


async def is_antispam_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if Anti-Spam is enabled for a group (defaults to True)."""
    try:
        doc = await _find_cached_doc(security_db, chat_id, bot_id)
        if not doc:
            return True
        val = doc.get("antispam", True)
        return True if val is None else bool(val)
    except Exception as e:
        logger.debug(f"is_antispam_enabled error: {e}")
        return True


async def set_antispam_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable Anti-Spam for a group."""
    _invalidate_cached_doc(security_db, chat_id, bot_id)
    try:
        await asyncio.wait_for(security_db.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"antispam": enabled}},
            upsert=True,
        ), timeout=6.0)
    except Exception as e:
        logger.warning(f"set_antispam_enabled failed for {chat_id}: {e}")


async def is_antiscam_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if AI Anti-Scam & Toxic Raid Shield is enabled for a group (defaults to True)."""
    try:
        doc = await _find_cached_doc(security_db, chat_id, bot_id)
        if not doc:
            return True
        val = doc.get("antiscam", True)
        return True if val is None else bool(val)
    except Exception as e:
        logger.debug(f"is_antiscam_enabled error: {e}")
        return True


async def set_antiscam_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable AI Anti-Scam & Toxic Raid Shield for a group."""
    _invalidate_cached_doc(security_db, chat_id, bot_id)
    try:
        await asyncio.wait_for(security_db.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"antiscam": bool(enabled)}},
            upsert=True,
        ), timeout=6.0)
    except Exception as e:
        logger.warning(f"set_antiscam_enabled failed for {chat_id}: {e}")

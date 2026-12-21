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

import logging
from typing import List, Optional
from nexichat import db

logger = logging.getLogger(__name__)
reactionsdb = db.reactions

# Default emojis used when no custom emojis are set for a chat (All 100% supported by Telegram Bot API)
DEFAULT_EMOJIS = ["👍", "❤️", "🔥", "🥰", "👏", "🎉", "🤩", "👌", "😍", "⚡", "🫡", "💯"]


def _chat_query(chat_id: int, bot_id: Optional[int] = None) -> dict:
    return {"chat_id": chat_id} if bot_id is None else {"clone_chat_key": f"{bot_id}:{chat_id}", "bot_id": bot_id}


async def is_reactions_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if automatic reactions are enabled for this chat (defaults to True)."""
    try:
        chat = await reactionsdb.find_one(_chat_query(chat_id, bot_id))
        if not chat:
            return True
        val = chat.get("enabled", True)
        return True if val is None else bool(val)
    except Exception as e:
        logger.debug(f"is_reactions_enabled error: {e}")
        return True


async def set_reactions_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable reactions for a specific chat."""
    try:
        await reactionsdb.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"enabled": enabled}},
            upsert=True,
        )
    except Exception as e:
        logger.warning(f"set_reactions_enabled failed for {chat_id}: {e}")


async def get_chat_emojis(chat_id: int, bot_id: Optional[int] = None) -> List[str]:
    """Get the list of emojis configured for a chat. Returns DEFAULT_EMOJIS if unset."""
    try:
        chat = await reactionsdb.find_one(_chat_query(chat_id, bot_id))
        if not chat or "emojis" not in chat or not chat["emojis"]:
            return list(DEFAULT_EMOJIS)
        return list(chat["emojis"])
    except Exception as e:
        logger.debug(f"get_chat_emojis error: {e}")
        return list(DEFAULT_EMOJIS)


async def set_chat_emojis(chat_id: int, emojis: List[str], bot_id: Optional[int] = None):
    """Set custom reaction emojis for a specific chat."""
    try:
        await reactionsdb.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"emojis": list(emojis)}},
            upsert=True,
        )
    except Exception as e:
        logger.warning(f"set_chat_emojis failed for {chat_id}: {e}")


async def reset_chat_emojis(chat_id: int, bot_id: Optional[int] = None):
    """Reset a chat's custom emojis back to the default list."""
    try:
        await reactionsdb.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"emojis": list(DEFAULT_EMOJIS)}},
            upsert=True,
        )
    except Exception as e:
        logger.warning(f"reset_chat_emojis failed for {chat_id}: {e}")


welcome_db = db.welcome_status


async def is_welcome_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if welcome messages are enabled for a chat (defaults to True)."""
    try:
        doc = await welcome_db.find_one(_chat_query(chat_id, bot_id))
        if not doc:
            return True
        val = doc.get("enabled", True)
        return True if val is None else bool(val)
    except Exception as e:
        logger.debug(f"is_welcome_enabled error: {e}")
        return True


async def set_welcome_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable welcome messages for a chat."""
    try:
        mode = "on" if enabled else "off"
        await welcome_db.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"enabled": bool(enabled), "mode": mode}},
            upsert=True,
        )
    except Exception as e:
        logger.warning(f"set_welcome_enabled failed for {chat_id}: {e}")


async def get_welcome_mode(chat_id: int, bot_id: Optional[int] = None) -> str:
    """Return welcome mode: 'auto' (default), 'on', or 'off'."""
    try:
        doc = await welcome_db.find_one(_chat_query(chat_id, bot_id))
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
    norm = str(mode or "auto").strip().lower()
    if norm not in ("auto", "on", "off"):
        norm = "auto"
    try:
        await welcome_db.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"enabled": norm != "off", "mode": norm}},
            upsert=True,
        )
    except Exception as e:
        logger.warning(f"set_welcome_mode failed for {chat_id}: {e}")


security_db = db.security_status


async def is_antilink_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if Anti-Link is enabled for a group (defaults to False)."""
    try:
        doc = await security_db.find_one(_chat_query(chat_id, bot_id))
        if not doc:
            return False
        val = doc.get("antilink", False)
        return False if val is None else bool(val)
    except Exception as e:
        logger.debug(f"is_antilink_enabled error: {e}")
        return False


async def set_antilink_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable Anti-Link for a group."""
    try:
        await security_db.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"antilink": enabled}},
            upsert=True,
        )
    except Exception as e:
        logger.warning(f"set_antilink_enabled failed for {chat_id}: {e}")


async def is_antispam_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if Anti-Spam is enabled for a group (defaults to True)."""
    try:
        doc = await security_db.find_one(_chat_query(chat_id, bot_id))
        if not doc:
            return True
        val = doc.get("antispam", True)
        return True if val is None else bool(val)
    except Exception as e:
        logger.debug(f"is_antispam_enabled error: {e}")
        return True


async def set_antispam_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable Anti-Spam for a group."""
    try:
        await security_db.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"antispam": enabled}},
            upsert=True,
        )
    except Exception as e:
        logger.warning(f"set_antispam_enabled failed for {chat_id}: {e}")


async def is_antiscam_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if AI Anti-Scam & Toxic Raid Shield is enabled for a group (defaults to True)."""
    try:
        doc = await security_db.find_one(_chat_query(chat_id, bot_id))
        if not doc:
            return True
        val = doc.get("antiscam", True)
        return True if val is None else bool(val)
    except Exception as e:
        logger.debug(f"is_antiscam_enabled error: {e}")
        return True


async def set_antiscam_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable AI Anti-Scam & Toxic Raid Shield for a group."""
    try:
        await security_db.update_one(
            _chat_query(chat_id, bot_id),
            {"$set": {"antiscam": bool(enabled)}},
            upsert=True,
        )
    except Exception as e:
        logger.warning(f"set_antiscam_enabled failed for {chat_id}: {e}")

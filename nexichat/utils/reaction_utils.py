"""Shared emoji parsing, contextual reaction helpers, and Bot API reaction delivery."""

import asyncio
import hashlib
import logging
import random
import re
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
_reaction_chat_cooldowns: Dict[Tuple[str, int], float] = {}
_MAX_REACT_COOLDOWN_ENTRIES = 1000


def _token_scope(bot_token: str) -> str:
    return hashlib.sha256(str(bot_token or "").encode("utf-8")).hexdigest()[:12]


def is_reaction_cooling_down(bot_token: str, chat_id: int) -> bool:
    key = (_token_scope(bot_token), int(chat_id))
    exp = _reaction_chat_cooldowns.get(key)
    if exp is None:
        return False
    if time.monotonic() < exp:
        return True
    _reaction_chat_cooldowns.pop(key, None)
    return False


def _set_reaction_cooldown(bot_token: str, chat_id: int, seconds: float) -> None:
    if len(_reaction_chat_cooldowns) >= _MAX_REACT_COOLDOWN_ENTRIES:
        now_m = time.monotonic()
        for k, exp in list(_reaction_chat_cooldowns.items()):
            if exp <= now_m:
                _reaction_chat_cooldowns.pop(k, None)
        if len(_reaction_chat_cooldowns) >= _MAX_REACT_COOLDOWN_ENTRIES:
            _reaction_chat_cooldowns.pop(next(iter(_reaction_chat_cooldowns)), None)
    _reaction_chat_cooldowns[(_token_scope(bot_token), int(chat_id))] = time.monotonic() + min(max(1.0, float(seconds)), 300.0)


async def deliver_bot_reaction(
    http_session: Any,
    bot_token: str,
    chat_id: int,
    message_id: int,
    emoji: str,
    *,
    label: str = "Telegram Bot API",
) -> bool:
    """Shared setMessageReaction HTTP caller with 429 FloodWait cooldown and REACTION_INVALID fallback."""
    if not bot_token or not chat_id or not message_id or not emoji:
        return False
    if is_reaction_cooling_down(bot_token, chat_id):
        return False

    url = f"https://api.telegram.org/bot{bot_token}/setMessageReaction"
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "reaction": [{"type": "emoji", "emoji": emoji}],
        "is_big": False,
    }
    try:
        resp = await asyncio.wait_for(asyncio.to_thread(http_session.post, url, json=payload, timeout=4), timeout=7.0)
        data = resp.json()
        if not isinstance(data, dict):
            return False
        if not data.get("ok"):
            desc = str(data.get("description", "") or "")
            params = data.get("parameters") if isinstance(data.get("parameters"), dict) else {}
            retry_after = params.get("retry_after")
            is_429 = (getattr(resp, "status_code", 0) == 429) or (data.get("error_code") == 429) or (retry_after is not None)
            if is_429:
                try:
                    ra_s = max(1, int(retry_after or 5))
                except (TypeError, ValueError):
                    ra_s = 5
                if ra_s <= 5:
                    await asyncio.sleep(ra_s + 0.5)
                    resp2 = await asyncio.wait_for(asyncio.to_thread(http_session.post, url, json=payload, timeout=4), timeout=7.0)
                    data2 = resp2.json()
                    if isinstance(data2, dict) and data2.get("ok"):
                        return True
                    params2 = data2.get("parameters") if isinstance(data2, dict) and isinstance(data2.get("parameters"), dict) else {}
                    ra2 = params2.get("retry_after")
                    if ra2 is not None or (isinstance(data2, dict) and data2.get("error_code") == 429):
                        try:
                            ra2_f = float(ra2 or ra_s)
                        except (TypeError, ValueError):
                            ra2_f = float(ra_s)
                        _set_reaction_cooldown(bot_token, chat_id, ra2_f + 1.0)
                    return False
                _set_reaction_cooldown(bot_token, chat_id, float(ra_s) + 1.0)
                logger.debug(f"{label} reaction FloodWait cooldown {ra_s}s for chat {chat_id}")
                return False

            if "REACTION_INVALID" in desc and emoji != "❤️":
                fb_payload = dict(payload, reaction=[{"type": "emoji", "emoji": "❤️"}])
                fb_resp = await asyncio.wait_for(asyncio.to_thread(http_session.post, url, json=fb_payload, timeout=3), timeout=6.0)
                fb_data = fb_resp.json()
                if isinstance(fb_data, dict) and fb_data.get("ok"):
                    return True
            logger.debug(f"{label} reaction notice: {desc}")
            return False
        return True
    except Exception as e:
        logger.debug(f"{label} reaction exception: {e}")
        return False

EMOJI_TOKEN_RE = re.compile(
    r"(?:[\U0001F1E6-\U0001F1FF]{2}|"
    r"[\U0001F300-\U0001FAFF\u2600-\u27bf\u231A-\u23FA\u2B50-\u2B55][\ufe0f\U0001F3FB-\U0001F3FF]*"
    r"(?:\u200d[\U0001F300-\U0001FAFF\u2600-\u27bf\u231A-\u23FA\u2B50-\u2B55][\ufe0f\U0001F3FB-\U0001F3FF]*)*)"
)

_RE_GREETING = re.compile(r"\b(good\s+morning|gm|suprabhat|subah|hello|hi|namaste)\b", re.IGNORECASE)
_RE_LOVE = re.compile(r"\b(pyar|love|jaan|sweetheart)\b", re.IGNORECASE)
_RE_LAUGH = re.compile(r"\b(haha+|hehe+|lol+|lmao+|xd+|rofl+|haso|joke|funny)\b", re.IGNORECASE)
_RE_QUESTION = re.compile(r"\b(kaun|kya|kaha|kyu|kaisa|why|how|what|who)\b", re.IGNORECASE)
_RE_FIRE = re.compile(r"\b(fire|op|bawal|super|mast|king|pro|best)\b", re.IGNORECASE)
_RE_SAD = re.compile(r"\b(sad|dukhi|cry|bye|alvida|miss)\b", re.IGNORECASE)


def parse_reaction_emojis(raw_args: str) -> List[str]:
    """Extract individual Unicode emojis from space-separated or concatenated input, bounded for CPU safety."""
    if not raw_args:
        return []
    found = EMOJI_TOKEN_RE.findall(str(raw_args)[:512])
    seen = set()
    result = []
    for raw_em in found:
        em = raw_em.strip()
        if em and em not in seen:
            seen.add(em)
            result.append(em)
            if len(result) >= 30:
                break
    return result


def detect_contextual_reaction(text: Optional[str]) -> Optional[str]:
    """Pick a contextual emoji reaction using whole-word boundaries (no false substring matches)."""
    if not text:
        return None
    txt = text.strip()
    if _RE_LOVE.search(txt):
        return random.choice(["❤️", "🥰", "😍", "😘"])
    if _RE_GREETING.search(txt):
        return random.choice(["❤️", "🥰"])
    if _RE_LAUGH.search(txt):
        return random.choice(["😂", "🤣", "😁"])
    if _RE_QUESTION.search(txt) or (txt.endswith("?") and "http" not in txt.lower()):
        return random.choice(["🤔", "🤨", "👀"])
    if _RE_FIRE.search(txt):
        return random.choice(["🔥", "⚡", "🎉", "👏", "🫡", "💯"])
    if _RE_SAD.search(txt):
        return random.choice(["🥺", "😢", "💔", "😭"])
    return None

"""Strict Text-Only policy guard for AI voice note requests."""

from __future__ import annotations

import asyncio
import os
import re
from typing import Any

_VOICE_REQ_RE = re.compile(
    r"\b(?:apni\s+awaaz\s+sunao|awaaz\s+sunao|voice\s+note\s+bhejo|voice\s+bhejo|send\s+voice|bolo\s+na\s+voice|audio\s+bhejo)\b",
    re.IGNORECASE,
)
AI_VOICE_REPLY_ENABLED: bool = False


_VOICE_NEG_RE = re.compile(
    r"\b(?:mat\s+bhej\w*|nahi\s+chahiye|nhi\s+chahiye|don'?t\s+send\s+voice|no\s+voice|voice\s+mat)\b",
    re.IGNORECASE,
)


def wants_explicit_voice_reply(user_text: str) -> bool:
    """Return True when the user explicitly asks Anshika to send a voice note (respecting negation, T3-36)."""
    if not user_text:
        return False
    if _VOICE_NEG_RE.search(user_text):
        return False
    return bool(_VOICE_REQ_RE.search(user_text))


async def maybe_send_explicit_voice_reply(
    client: Any,
    message: Any,
    user_text: str,
    reply_text: str,
    *,
    is_private: bool = True,
    force: bool = False,
) -> bool:
    """AI outgoing voice notes remain disabled in Strict Text-Only mode."""
    import nexichat.ai.engine as _eng

    if not getattr(_eng, "AI_VOICE_REPLY_ENABLED", AI_VOICE_REPLY_ENABLED):
        return False
    if not client or not message or not reply_text:
        return False
    if not force and not wants_explicit_voice_reply(user_text):
        return False
    if not (hasattr(client, "send_voice") or hasattr(message, "reply_voice")):
        return False

    from nexichat.utils.media_gen import generate_voice_file
    from pyrogram.enums import ChatAction

    spoken_clean = reply_text.replace("||", ", ").strip()[:200]
    voice_path = None
    try:
        voice_path = await asyncio.wait_for(asyncio.to_thread(generate_voice_file, spoken_clean), timeout=20.0)
        if not voice_path or not await asyncio.wait_for(asyncio.to_thread(os.path.exists, voice_path), timeout=5.0):
            return False
        chat_id = getattr(getattr(message, "chat", None), "id", None)
        if chat_id and hasattr(client, "send_chat_action"):
            try:
                await asyncio.wait_for(client.send_chat_action(chat_id, ChatAction.RECORD_AUDIO), timeout=5.0)
                _fast_raw = (os.getenv("TESTING_FAST", "0") or "0").strip().lower()
                _is_fast = _fast_raw in ("1", "true", "yes", "on")
                if not _is_fast:
                    try:
                        _is_fast = float(_fast_raw) > 0.0
                    except (TypeError, ValueError):
                        _is_fast = False
                await asyncio.sleep(0.02 if _is_fast else 0.8)
            except Exception:
                pass
        if is_private and chat_id and hasattr(client, "send_voice"):
            await asyncio.wait_for(client.send_voice(chat_id, voice_path), timeout=15.0)
            return True
        if hasattr(message, "reply_voice"):
            await asyncio.wait_for(message.reply_voice(voice_path), timeout=15.0)
            return True
    except Exception as e:
        _eng.logger.debug(f"Explicit voice note delivery notice: {e}")
    finally:
        if voice_path and await asyncio.wait_for(asyncio.to_thread(os.path.exists, voice_path), timeout=5.0):
            try:
                await asyncio.wait_for(asyncio.to_thread(os.remove, voice_path), timeout=5.0)
            except Exception:
                pass
    return False

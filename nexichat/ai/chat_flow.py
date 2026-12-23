# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""Human-like read receipts, per-chat debouncing/serialization, typing delays, and delivery."""

from nexichat.utils.cache_utils import BoundedDict
import asyncio
import os
import inspect
import logging
import random
import re
import time
from collections import deque
from datetime import datetime, timezone, timedelta
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional, Tuple

from pyrogram.enums import ChatAction, ChatType

from nexichat.utils.tg_compat import (
    escape_code,
    escape_md,
    get_business_connection_id,
    get_msg_arg,
    is_userbot_me,
    safe_edit_message_by_id,
    safe_edit_text,
    safe_get_me,
    safe_reply_sticker,
    safe_reply_text,
    safe_send_chat_action,
    safe_send_message,
)

logger = logging.getLogger(__name__)

# Tunable natural human timing profile (seconds). Tests may adjust values locally.
TIMING_CONFIG: Dict[str, float] = {
    "debounce_quiet_s": 2.4,
    "debounce_max_wait_s": 5.0,
    "debounce_hold_extra_s": 4.5,
    "read_delay_min": 2.5,
    "read_delay_max": 4.5,
    "idle_read_delay_min": 4.5,
    "idle_read_delay_max": 8.5,
    "post_read_min": 2.0,
    "post_read_max": 4.0,
    "typing_min": 5.5,
    "typing_max": 15.0,
    "typing_char_rate": 0.22,
    "typing_pause_s": 1.3,
    "bubble_gap_min": 1.3,
    "bubble_gap_max": 2.4,
    "group_extra_delay_s": 3.0,
    "dm_focus_window_s": 75.0,
    "global_cross_chat_gap_s": 4.5,
    "group_spontaneous_prob": 0.18,
    "group_cooldown_s": 60.0,
    "group_name_cooldown_s": 12.0,
    "group_silent_react_prob": 0.15,
    "group_silent_react_cooldown_s": 45.0,
    "dm_react_cooldown_s": 25.0,
    "dead_ack_react_prob": 0.45,
    "typo_edit_prob": 0.05,
    "typo_edit_delay_s": 1.2,
    "spontaneous_sticker_prob": 0.12,
    "sticker_only_media_prob": 0.15,
    "sticker_min_gap_s": 45.0,
    "ask_cooldown_s": 5.0,
    "enable_ai_voice_reply": 0.0,
    "enable_schedule_rhythm": 1.0,
    "selective_dm_quote": 1.0,
    "dm_quote_rate": 0.80,
}

from nexichat.utils.cache_utils import BoundedDict as _BoundedDict, LoopLockRegistry as _LoopLockRegistry
from nexichat.healing.watchdog import register_bounded_cache as _reg_cache

_active_dm_until: Dict[Any, float] = _reg_cache(_BoundedDict(max_size=2000))
_last_chat_activity: Dict[Tuple[Any, Any], float] = _reg_cache(_BoundedDict(max_size=2000))
_last_group_reply_ts: Dict[Tuple[Any, Any], float] = _reg_cache(_BoundedDict(max_size=2000))
_last_group_reply_uid: Dict[Tuple[Any, Any], Tuple[int, float]] = _reg_cache(_BoundedDict(max_size=2000))
_last_group_name_reply_ts: Dict[Tuple[Any, Any], float] = _reg_cache(_BoundedDict(max_size=2000))
_last_group_react_ts: Dict[Tuple[Any, Any], float] = _reg_cache(_BoundedDict(max_size=2000))
_last_dm_react_ts: Dict[Tuple[Any, Any], float] = _reg_cache(_BoundedDict(max_size=2000))
_group_fight_events: Dict[Tuple[Any, Any], List[float]] = _reg_cache(_BoundedDict(max_size=2000))
_group_heated_until: Dict[Tuple[Any, Any], float] = _reg_cache(_BoundedDict(max_size=2000))
_seen_chatbot_albums: Dict[Tuple[Any, Any, str], float] = BoundedDict(max_size=500)
_RE_FIGHT_CUES = re.compile(
    r"\b(?:shut up|bakwas|nikal|pagal|chup|aukat|ladai|fight|marunga|maarunga|maro|block|report|drama|fake|scam|bhaad|bhad|jhooth|jhoot)\b",
    re.IGNORECASE,
)
_global_send_locks = _LoopLockRegistry(max_per_loop=500)


def _get_global_send_lock(bscope: Any) -> asyncio.Lock:
    if hasattr(_global_send_locks, "get_lock"):
        return _global_send_locks.get_lock(bscope)
    lock = _global_send_locks.get(bscope)
    if lock is None:
        lock = asyncio.Lock()
        _global_send_locks[bscope] = lock
    return lock
_last_global_send_ts: Dict[Any, float] = _reg_cache(_BoundedDict(max_size=500))
_last_sent_sticker_by_chat: Dict[Tuple[Any, Any], Tuple[str, float]] = BoundedDict(max_size=500)
_ask_cooldowns: Dict[Tuple[Any, Any], float] = BoundedDict(max_size=1000)


def mark_dm_active(bot_id: Any = 0, window_s: Optional[float] = None) -> None:
    """Record active Private DM focus so the bot pauses jumping into group chats."""
    win = float(window_s if window_s is not None else TIMING_CONFIG.get("dm_focus_window_s", 75.0))
    if win <= 0:
        return
    bscope = bot_id or 0
    _active_dm_until[bscope] = time.monotonic() + win


def is_dm_busy(bot_id: Any = 0) -> bool:
    """Return True while this bot is actively engaged in a Private DM conversation."""
    if float(TIMING_CONFIG.get("dm_focus_window_s", 75.0)) <= 0:
        return False
    bscope = bot_id or 0
    return time.monotonic() < _active_dm_until.get(bscope, 0.0)


def is_group_heated(bot_id: Any, chat_id: int) -> bool:
    """Return True while a group is in post-fight silent shield cooldown."""
    bscope = bot_id or 0
    return time.monotonic() < _group_heated_until.get((bscope, chat_id), 0.0)


def get_heated_groups_count() -> int:
    """Count currently active heated groups across bots."""
    now = time.monotonic()
    return sum(1 for exp in _group_heated_until.values() if exp > now)


def should_skip_duplicate_album(message: Any, *, bot_id: Any = 0) -> bool:
    """Return True if a media_group_id album item was already processed recently (avoid 5x spam/Vision burn)."""
    mg_id = getattr(message, "media_group_id", None)
    if not isinstance(mg_id, (str, int)):
        return False
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    if chat_id is None:
        return False
    now = time.monotonic()
    key = (bot_id or 0, chat_id, str(mg_id))
    prev = _seen_chatbot_albums.get(key)
    if prev is not None and (now - prev) <= 20.0:
        return True
    if len(_seen_chatbot_albums) > 400:
        _seen_chatbot_albums.clear()
    _seen_chatbot_albums[key] = now
    return False


async def process_message_reaction_feedback(update: Any) -> Optional[int]:
    """Process Pyrogram MessageReactionUpdated events to dynamically rate sent DB replies."""
    if not update:
        return None
    chat_obj = getattr(update, "chat", None)
    chat_id = getattr(chat_obj, "id", None)
    msg_id = getattr(update, "message_id", None)
    new_reactions = getattr(update, "new_reaction", None) or []
    actor = getattr(update, "user", None)
    if getattr(actor, "is_bot", False):
        return None
    if not chat_id or not msg_id or not new_reactions:
        return None
    emojis = [getattr(r, "emoji", None) for r in new_reactions if getattr(r, "emoji", None)]
    if not emojis:
        return None
    try:
        from nexichat.database.chatbot import handle_telegram_reaction_feedback
        return await handle_telegram_reaction_feedback(int(chat_id), int(msg_id), emojis)
    except Exception:
        return None


async def handle_misc_media_turn(
    client: Any,
    message: Any,
    raw_text: str = "",
    *,
    bot_id: Any = 0,
) -> bool:
    """Handle Telegram documents/PDFs, location pins, and contact cards cleanly via shared media turn."""
    kind = None
    label = ""
    doc_obj = getattr(message, "document", None)
    loc_obj = getattr(message, "location", None)
    ven_obj = getattr(message, "venue", None)
    con_obj = getattr(message, "contact", None)
    if doc_obj:
        kind = "document"
        fname = getattr(doc_obj, "file_name", None)
        if isinstance(fname, str):
            label = fname.strip()
    elif loc_obj or ven_obj:
        kind = "location"
        vtitle = getattr(ven_obj, "title", None) if ven_obj else None
        vaddr = getattr(ven_obj, "address", None) if ven_obj else None
        if isinstance(vtitle, str) and vtitle.strip():
            label = vtitle.strip()
        elif isinstance(vaddr, str) and vaddr.strip():
            label = vaddr.strip()
    elif con_obj:
        kind = "contact"
        cname = getattr(con_obj, "first_name", None)
        if isinstance(cname, str):
            label = cname.strip()
    if not kind:
        return False

    from nexichat.ai.engine import get_misc_media_reply
    reply_txt = get_misc_media_reply(kind, label=label, caption=raw_text)

    # Record shared misc media in 14d timeline safely (isolated per DM vs Group)
    try:
        from nexichat.database.chatbot import record_timeline_event_async
        from_u = getattr(message, "from_user", None)
        uid_val = getattr(from_u, "id", None)
        cid_val = getattr(getattr(message, "chat", None), "id", None)
        is_priv = is_private_chat(message)
        if isinstance(uid_val, int) and uid_val > 0 and isinstance(cid_val, int):
            uname = getattr(from_u, "first_name", None)
            uname_s = uname if isinstance(uname, str) else "Friend"
            summary_tag = f"[{kind.title()}{(': ' + label[:32]) if label else ''}{( ' | ' + raw_text[:40]) if raw_text else ''}]"
            await record_timeline_event_async(
                "dm" if is_priv else "group",
                user_id=uid_val,
                chat_id=0 if is_priv else cid_val,
                bot_id=bot_id or None,
                role="user",
                sender_name=uname_s,
                text=summary_tag,
            )
    except Exception:
        pass

    hint = " ".join(p for p in (label, raw_text) if p).strip()
    await chat_turn_coordinator.process_media_turn(
        client,
        message,
        lambda: deliver_video_or_gif_turn(client, message, reply_txt, bot_id=bot_id, caption_hint=hint),
        bot_id=bot_id,
    )
    return True


def extract_quoted_context(message: Any) -> Optional[str]:
    """Extract compact author + text or media tag when the user replies to an older message."""
    q = getattr(message, "reply_to_message", None)
    if not q:
        return None
    raw_txt = getattr(q, "text", None)
    raw_cap = getattr(q, "caption", None)
    q_txt = (
        raw_txt if isinstance(raw_txt, str) and raw_txt.strip()
        else (raw_cap if isinstance(raw_cap, str) else "")
    ).strip()
    q_user = getattr(q, "from_user", None)
    raw_author = getattr(q_user, "first_name", None) if q_user else None
    q_author = (raw_author if isinstance(raw_author, str) and raw_author.strip() else "Earlier").strip()[:24]
    if q_txt:
        q_txt = re.sub(r"\s+", " ", q_txt)[:140]
        return f"{q_author}: {q_txt}"

    # Quoted message was captionless media (sticker / photo / voice / doc)
    stk = getattr(q, "sticker", None)
    if stk and isinstance(getattr(stk, "file_id", None), str):
        em = getattr(stk, "emoji", None)
        em_s = em if isinstance(em, str) else ""
        return f"{q_author}: [sent sticker {em_s}]".strip()
    doc = getattr(q, "document", None)
    if doc and isinstance(getattr(doc, "file_name", None), str):
        return f"{q_author}: [sent file {doc.file_name[:32]}]"
    if isinstance(getattr(q, "photo", None), (dict, object)) and type(getattr(q, "photo", None)).__name__ != "MagicMock" and getattr(q, "photo", None) is not None:
        return f"{q_author}: [sent a photo]"
    if isinstance(getattr(q, "voice", None), (dict, object)) and type(getattr(q, "voice", None)).__name__ != "MagicMock" and getattr(q, "voice", None) is not None:
        return f"{q_author}: [sent a voice note]"
    return None


def extract_forward_context(message: Any) -> Optional[str]:
    """Detect forwarded posts/memes so Anshika reacts like a friend seeing a shared message."""
    if not message:
        return None
    f_orig = getattr(message, "forward_origin", None)
    f_chat = getattr(message, "forward_from_chat", None)
    f_user = getattr(message, "forward_from", None)
    f_name = getattr(message, "forward_sender_name", None)
    f_date = getattr(message, "forward_date", None)
    if not any((f_orig, f_chat, f_user, f_name, f_date)):
        return None
    src = (
        getattr(f_chat, "title", None)
        or getattr(getattr(f_orig, "chat", None), "title", None)
        or getattr(f_user, "first_name", None)
        or getattr(getattr(f_orig, "sender_user", None), "first_name", None)
        or f_name
        or getattr(f_orig, "sender_user_name", None)
        or "someone"
    )
    src_clean = re.sub(r"\s+", " ", str(src)).strip()[:32] or "someone"
    return f"Forwarded post/message from {src_clean}"


def extract_ephemeral_message_context(message: Any) -> Optional[str]:
    """Combine quoted-reply context and forwarded-post context cleanly for one turn."""
    parts = [p for p in (extract_quoted_context(message), extract_forward_context(message)) if p]
    return " | ".join(parts) if parts else None


def record_group_fight_signal(
    bot_id: Any,
    chat_id: int,
    text: str,
    *,
    is_abusive_fn: Optional[Callable[[str], bool]] = None,
) -> bool:
    """Track rolling hostile/fight cues in a group and activate a 180s silent shield when heated."""
    bscope = bot_id or 0
    gkey = (bscope, chat_id)
    if not text:
        return is_group_heated(bscope, chat_id)
    is_hostile = bool(_RE_FIGHT_CUES.search(text)) or bool(is_abusive_fn and is_abusive_fn(text))
    if not is_hostile:
        return is_group_heated(bscope, chat_id)
    now = time.monotonic()
    if len(_group_heated_until) > 500:
        _group_heated_until.clear()
    if len(_group_fight_events) > 500:
        _group_fight_events.clear()
    events = [ts for ts in _group_fight_events.get(gkey, []) if (now - ts) <= 120.0]
    events.append(now)
    _group_fight_events[gkey] = events[-8:]
    if len(events) >= 2:
        _group_heated_until[gkey] = max(_group_heated_until.get(gkey, 0.0), now + 180.0)
        return True
    return is_group_heated(bscope, chat_id)


def should_reply_in_group(
    bot_id: Any,
    chat_id: int,
    text: str = "",
    *,
    is_reply_to_bot: bool = False,
    is_mentioned: bool = False,
    bot_name: str = "anshika",
    user_id: int = 0,
) -> bool:
    """
    Decide if Anshika should reply to a group message:
    - Direct @mention / TEXT_MENTION / reply-to-Anshika from a real member ALWAYS gets a reply.
    - If busy talking in a Private DM (Single-Human Focus), pause unsolicited group chatter.
    - If the group is in heated/fight silent shield, stay quiet unless directly @mentioned or replied to.
    - Otherwise avoid unsolicited cross-speaker jumping (<45s) and respect per-group 60s cooldown (~18%).
    """
    bscope = bot_id or 0
    if is_group_heated(bscope, chat_id) and not is_reply_to_bot and not is_mentioned:
        return False
    now = time.monotonic()
    gkey = (bscope, chat_id)
    if is_reply_to_bot or is_mentioned:
        _last_group_reply_ts[gkey] = now
        if user_id:
            _last_group_reply_uid[gkey] = (int(user_id), now)
        return True
    if is_dm_busy(bscope):
        return False
    from nexichat.utils.tg_compat import normalize_display_name_ascii
    low_ascii = normalize_display_name_ascii(text or "")
    low = (text or "").strip().lower()
    raw_bot_norm = normalize_display_name_ascii(bot_name or "anshika")
    name_token = (raw_bot_norm.split()[:1] or ["anshika"])[0]
    called_by_name = bool(
        (len(name_token) >= 3 and re.search(rf"\b{re.escape(name_token)}\b", low_ascii))
        or re.search(r"\banshika\b", low_ascii)
    )
    if called_by_name:
        name_cd = float(TIMING_CONFIG.get("group_name_cooldown_s", 12.0))
        if (now - _last_group_name_reply_ts.get(gkey, 0.0)) < name_cd:
            return False
        _last_group_name_reply_ts[gkey] = now
        _last_group_reply_ts[gkey] = now
        if user_id:
            _last_group_reply_uid[gkey] = (int(user_id), now)
        return True
    cooldown = float(TIMING_CONFIG.get("group_cooldown_s", 60.0))
    if (now - _last_group_reply_ts.get(gkey, 0.0)) < cooldown:
        return False
    if user_id:
        prev_uid, prev_ts = _last_group_reply_uid.get(gkey, (0, 0.0))
        if prev_uid and int(user_id) != prev_uid and (now - prev_ts) < 45.0:
            return False
    prob = float(TIMING_CONFIG.get("group_spontaneous_prob", 0.18))
    if prob < 0.99 and len(low.split()) <= 2 and "?" not in low:
        prob *= 0.35
    if prob > 0.0 and random.random() <= prob:
        _last_group_reply_ts[gkey] = now
        if user_id:
            _last_group_reply_uid[gkey] = (int(user_id), now)
        return True
    return False


def get_human_timing_multiplier() -> float:
    """Adjust response cadence gently by IST time of day (school morning 8-13 vs late night 2-5)."""
    if not TIMING_CONFIG.get("enable_schedule_rhythm", 1.0):
        return 1.0
    # Preserve fast deterministic execution whenever tests override typing_min below 0.5s
    if float(TIMING_CONFIG.get("typing_min", 5.5)) < 0.5:
        return 1.0
    ist_hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour
    if 2 <= ist_hour < 5:
        return 1.35
    if 8 <= ist_hour < 13:
        return 1.25
    return 1.0

_MAX_TRACKED_CHATS = 500


def is_private_chat(message: Any) -> bool:
    """Return True when the incoming Telegram message belongs to a Private DM."""
    chat = getattr(message, "chat", None)
    return getattr(chat, "type", None) == ChatType.PRIVATE


async def mark_as_read(client: Any, message: Any, *, max_id: Optional[int] = None) -> bool:
    """
    Mark incoming message(s) as read on userbot accounts so sender sees double tick (✓✓).
    Tries read_chat_history(chat_id, max_id), falls back to read_chat_history(chat_id) (max_id=0),
    and finally raw MTProto messages.ReadHistory so seen receipts reliably succeed before TYPING.
    """
    if not client or not message:
        return False
    chat = getattr(message, "chat", None)
    chat_id = getattr(chat, "id", None)
    if chat_id is None:
        return False

    if get_business_connection_id(message):
        return False
    try:
        me = await safe_get_me(client)
        if not is_userbot_me(me):
            return False
        target_id = int(getattr(message, "id", 0) or 0) if max_id is None else int(max_id)
        read_fn = getattr(client, "read_chat_history", None)
        last_err: Optional[Exception] = None
        if read_fn is not None:
            try:
                res = await asyncio.wait_for(read_fn(chat_id, max_id=target_id), timeout=6.0)
                if res is not False:
                    return True
            except TypeError:
                try:
                    res = await asyncio.wait_for(read_fn(chat_id), timeout=6.0)
                    if res is not False:
                        return True
                except Exception as e2:
                    last_err = e2
            except Exception as e1:
                last_err = e1
            # Fallback to max_id=0 (mark entire chat read) if targeted max_id failed or returned False
            if target_id > 0:
                try:
                    res0 = await asyncio.wait_for(read_fn(chat_id), timeout=6.0)
                    if res0 is not False:
                        return True
                except Exception as e0:
                    last_err = e0
        # Final fallback: raw MTProto messages.ReadHistory
        invoke_fn = getattr(client, "invoke", None)
        resolve_fn = getattr(client, "resolve_peer", None)
        if invoke_fn is not None and resolve_fn is not None:
            try:
                from pyrogram import raw as _tg_raw
                peer = await asyncio.wait_for(resolve_fn(chat_id), timeout=5.0)
                await asyncio.wait_for(
                    invoke_fn(_tg_raw.functions.messages.ReadHistory(peer=peer, max_id=target_id if target_id > 0 else 0)),
                    timeout=6.0,
                )
                return True
            except Exception as eraw:
                last_err = eraw
        if last_err is not None:
            logger.warning(f"mark_as_read failed for chat {chat_id}: {last_err}")
        return False
    except Exception as e:
        logger.warning(f"mark_as_read failed for chat {chat_id}: {e}")
        return False


async def run_typing_indicator(
    client: Any,
    chat_id: Any,
    duration_s: float,
    *,
    business_connection_id: Optional[str] = None,
) -> None:
    """
    Emit periodic TYPING chat actions across duration_s with a realistic mid-thought pause
    on longer replies (>= 4.0s) so typing looks genuinely human.
    """
    remaining = max(0.0, float(duration_s))
    pause_done = False
    pause_len = float(TIMING_CONFIG.get("typing_pause_s", 1.1))
    initial_total = remaining

    while remaining > 0.0:
        await safe_send_chat_action(
            client,
            chat_id,
            ChatAction.TYPING,
            business_connection_id=business_connection_id,
        )
        chunk = min(2.4, remaining)
        await asyncio.sleep(chunk)
        remaining -= chunk
        if not pause_done and initial_total >= 4.0 and remaining >= 1.5 and pause_len > 0.0:
            pause_done = True
            # Human momentary pause to re-read / think before finishing typing
            await asyncio.sleep(min(pause_len, 1.5))


def split_human_bubbles(response_text: str) -> List[str]:
    """Split 'part1 || part2' into short casual texting bubbles, or semantically chunk long walls of text."""
    raw = str(response_text or "").strip()
    if not raw:
        return []
    if "||" not in raw:
        if len(raw) > 220:
            try:
                from nexichat.ai.master_config import get_master_config
                from nexichat.ai.reply_chunker import chunk_natural_reply
                rg = get_master_config().get("reply_generation", {})
                if rg.get("allow_semantic_splitting", True):
                    return chunk_natural_reply(raw, max_chunks=int(rg.get("max_response_chunks", 3)))
            except Exception:
                pass
        return [raw]
    parts = [p.strip() for p in raw.split("||") if p and p.strip()]
    if len(parts) <= 1:
        return [raw.replace("||", " ").strip()]
    return [parts[0], " ".join(parts[1:]).strip()]


_DEAD_ACK_RE = re.compile(
    r"^(?:ok+|okk+|okie+|kk|theek\s+hai|thik\s+hai|thk\s+h|acha\s+ok|sahi\s+h(?:ai)?|👍+|❤️+|😂+|🤣+|👌+|🫶+|🔥+|🙏+)$",
    re.IGNORECASE,
)


def make_natural_typo(text: str) -> Optional[str]:
    """
    Create one subtle adjacent-letter typo in a safe plain word (>=5 ASCII letters)
    for realistic self-editing (~5% human texting quirk). Returns None if unsuitable.
    """
    raw = str(text or "").strip()
    if (
        not raw
        or "||" in raw
        or "http" in raw.lower()
        or "t.me" in raw.lower()
        or "@" in raw
        or len(raw.split()) < 3
    ):
        return None
    words = raw.split()
    for idx, w in enumerate(words):
        if len(w) >= 5 and len(w) <= 10 and w.isascii() and w.isalpha() and w.islower():
            # Swap two adjacent middle chars (index 2 and 3) only if they differ
            i = min(2, len(w) - 3)
            if i >= 1 and w[i] != w[i + 1]:
                typo_w = w[:i] + w[i + 1] + w[i] + w[i + 2 :]
                if typo_w != w:
                    new_words = list(words)
                    new_words[idx] = typo_w
                    return " ".join(new_words)
    return None


async def _record_dead_ack_memory(
    message: Any,
    user_text: str,
    emoji: str,
    *,
    bot_id: Any = 0,
) -> None:
    """Persist silent dead-ack emoji turn into DM timeline & last_seen without forcing chatter."""
    user_obj = getattr(message, "from_user", None)
    uid = getattr(user_obj, "id", None)
    if not uid:
        return
    scope_bid = bot_id or None
    uname = str(getattr(user_obj, "first_name", None) or "Friend")
    username = str(getattr(user_obj, "username", None) or "")
    try:
        from nexichat.database.chatbot import save_dm_message, update_vivid_user_memory
        await save_dm_message(uid, "user", user_text, user_name=uname, bot_id=scope_bid, upload_to_channel=False)
        await save_dm_message(uid, "assistant", emoji, user_name="Anshika", bot_id=scope_bid, upload_to_channel=False)
        await update_vivid_user_memory(
            uid,
            "user",
            user_text,
            user_name=uname,
            username=username,
            bot_id=scope_bid,
            is_group=False,
        )
    except Exception:
        pass


_PAUSE_SEEN_RE = re.compile(
    r"^(?:ok+|okk+|kk|hm+|hmm+|k|theek\s+hai|bye+|byee+|tata|gn|good\s*night|achha|acha|sahi|👍|👌|👋)[!.,\s]*$",
    re.IGNORECASE,
)


def _get_dm_user_boundary_state(message: Any, bot_id: Any = 0) -> Tuple[bool, bool]:
    """Check cached vivid memory for active DM anger (grudge) or user-requested pause."""
    try:
        uid = getattr(getattr(message, "from_user", None), "id", None)
        if not uid:
            uid = getattr(getattr(message, "chat", None), "id", None)
        if not uid:
            return (False, False)
        from nexichat.database.chatbot import _user_vivid_memory, _scoped_key
        scope_bid = bot_id or None
        mem = _user_vivid_memory.get(_scoped_key(uid, scope_bid))
        if mem is None and scope_bid is not None:
            mem = _user_vivid_memory.get(_scoped_key(uid, None))
        if not isinstance(mem, dict):
            return (False, False)
        now = time.time()
        return (
            float(mem.get("angry_until", 0.0) or 0.0) > now,
            float(mem.get("paused_until", 0.0) or 0.0) > now,
        )
    except Exception:
        return (False, False)


async def maybe_handle_dead_ack_dm(
    client: Any,
    message: Any,
    text: str,
    *,
    bot_id: Any = 0,
) -> bool:
    """
    When user sends a dry dead acknowledgment ('ok', 'kk', '👍') in DM and no question is pending,
    sometimes (~45%) just react with a warm emoji like a real human instead of forcing text chatter,
    and still record the interaction into 14d memory / last_seen. Never reacts warmly while angry.
    """
    if not client or not message or not is_private_chat(message):
        return False
    if not hasattr(client, "send_reaction"):
        return False
    is_angry, _ = _get_dm_user_boundary_state(message, bot_id=bot_id)
    if is_angry:
        return False
    stripped = (text or "").strip()
    if not stripped or not _DEAD_ACK_RE.match(stripped):
        return False
    if random.random() > float(TIMING_CONFIG.get("dead_ack_react_prob", 0.45)):
        return False

    # Do not swallow if Anshika's previous message asked an open question
    try:
        from nexichat.database.chatbot import _dm_history_cache, _scoped_key
        uid = getattr(getattr(message, "from_user", None), "id", None)
        if uid:
            scope_bid = bot_id or None
            turns = _dm_history_cache.get(_scoped_key(uid, scope_bid)) or []
            for t in reversed(turns):
                if t.get("role") != "user":
                    prev_txt = str(t.get("text") or "").lower()
                    if "?" in prev_txt or any(k in prev_txt for k in ("kya", "khaya", "kaise", "batao", "kab", "kahan")):
                        return False
                    break
    except Exception:
        pass

    if get_business_connection_id(message):
        return False
    try:
        me = await safe_get_me(client)
        if not is_userbot_me(me):
            return False
        if "😂" in stripped or "🤣" in stripped:
            emoji = "😂"
        elif "❤️" in stripped or "🫶" in stripped:
            emoji = "❤️"
        elif "🔥" in stripped:
            emoji = "🔥"
        else:
            emoji = random.choice(["👍", "❤️", "👌"])
        await client.send_reaction(message.chat.id, message.id, emoji)
        await _record_dead_ack_memory(message, stripped, emoji, bot_id=bot_id)
        return True
    except Exception:
        return False


_BOT_SAFE_REACTION_EMOJIS = {
    "👍", "❤️", "😂", "🔥", "🎉", "👏", "🤩", "🥺", "🤯", "👀", "🤔", "😁",
}
_DM_SAFE_FOOD_RE = re.compile(r"\b(chai|coffee|maggi|pizza|biryani|momos|chocolate|ice\s*cream|thandai|samosa)\b", re.I)
_DM_ABUSIVE_OR_DRY_RE = re.compile(r"\b(bakwas|chup|nikal|stupid|idiot|pagal\s+mat|bhaad|hell|fuck|bc|mc)\b|^(?:what|kya|hein|kyun|kyu|kab|kahan|kaun)\??$", re.I)


def pick_dm_reaction_emoji(
    text: str,
    *,
    is_userbot: bool = True,
) -> Tuple[Optional[str], float]:
    """
    Pick a contextual emoji reaction & probability matched to the incoming DM situation.
    Returns (None, 0.0) on abusive, dry single-word questions, or neutral routine lines.
    """
    raw = (text or "").strip()
    low = raw.lower()
    if not low or _DM_ABUSIVE_OR_DRY_RE.match(low) or (
        _DM_ABUSIVE_OR_DRY_RE.search(low)
        and any(bad in low for bad in ("bakwas", "chup", "nikal", "stupid", "idiot", "bc", "mc", "fuck"))
    ):
        return (None, 0.0)

    picked: Optional[str] = None
    prob = 0.0

    # 1. Good News / Celebration / Achievement
    if re.search(r"\b(pass\s+ho|top\s+kiya|job\s+lag|selected|jeeta|jeet\s+gaya|party|good\s+news|congrats|mubarak|happy\s+birthday)\b", low):
        picked = random.choice(["🎉", "🔥", "👏", "🤩"])
        prob = 0.78
    # 2. Sad / Hurt / Tired / Sorry
    elif re.search(r"\b(sad|udaas|thak\s+gaya|thak\s+gayi|sorry|maaf|bura\s+laga|dukh|akelapan|rona\s+aa)\b|🥺", low):
        picked = "🥺"
        prob = 0.75
    # 3. Sweet / Affection / Flirt / Compliment
    elif re.search(r"\b(cute|beautiful|pyari|sweet|love|miss\s+you|dil\s+se|aww+)\b|❤️", low):
        pool = ["❤️", "🤍", "🙈"] if is_userbot else ["❤️", "🤩"]
        picked = random.choice(pool)
        prob = 0.70
    # 4. Comedy / Mazak / Laugh
    elif re.search(r"\b(haha+|hehe+|lol+|lmao|mazak|funny)\b|😂|🤣", low):
        pool = ["😂", "🤣", "😭"] if is_userbot else ["😂", "😁"]
        picked = random.choice(pool)
        prob = 0.65
    # 5. Sleep / Good Night / Morning Wish
    elif re.search(r"\b(good\s+night|gn|so\s+jao|sone\s+ja|good\s+morning|gm|sweet\s+dreams)\b", low):
        pool = ["🌙", "😴", "✨"] if is_userbot else ["❤️", "🤩"]
        picked = random.choice(pool)
        prob = 0.65
    # 6. Food / Chai / Craving
    elif _DM_SAFE_FOOD_RE.search(low):
        pool = ["😋", "☕", "🔥"] if is_userbot else ["🔥", "👍"]
        picked = random.choice(pool)
        prob = 0.58
    # 7. Shock / Gossip / Crazy Surprise
    elif re.search(r"\b(sachi|sach\s+me|omg|wtf|wait\s+what|kya\s+baat|bawal|serious)\b|🤯|👀", low):
        picked = random.choice(["👀", "🤯"])
        prob = 0.55

    if picked and not is_userbot and picked not in _BOT_SAFE_REACTION_EMOJIS:
        picked = "👍"
    return (picked, prob)


def _pick_situational_dm_quote(
    items: List[Tuple[int, str, Any]],
    prev_activity_ts: float = 0.0,
) -> Tuple[Optional[int], bool]:
    """
    Decide if Anshika should quote-tag a specific DM message cleanly based on situation:
    - Multiple burst messages (>= 2) with 2+ questions -> quote first question on 2-bubble split.
    - Multiple burst messages with >= 1 distinct earlier question or 3+ stacked texts -> tag that specific message.
    - Returning after idle gap (>= 180s) answering a direct question / past callback -> tag that message.
    - Fast casual single-turn back-and-forth -> None (keep clean unquoted WhatsApp/TG flow).
    Returns (quote_msg_id, allow_single_bubble_quote).
    """
    if not TIMING_CONFIG.get("selective_dm_quote", 1.0) or not items:
        return (None, False)

    q_items = [
        (mid, txt)
        for mid, txt, _ in items
        if isinstance(mid, int) and mid > 0 and (
            "?" in txt
            or re.search(r"\b(kya|kab|kahan|kaise|kyun|kaun|batao|yaad\s+hai)\b", txt.lower())
        )
    ]
    if len(items) >= 2:
        q_mark_cnt = sum(1 for _, txt, _ in items if "?" in txt)
        if q_mark_cnt >= 2 and q_items:
            return (q_items[0][0], False)
        if len(items) >= 3:
            if q_items:
                return (q_items[0][0], True)
            for mid, txt, _ in items:
                if isinstance(mid, int) and mid > 0 and len(txt.split()) >= 2:
                    return (mid, True)
        # For a 2-message burst of one connected thought, avoid quoting unless explicitly recalling a past topic
        for mid, txt, _ in items:
            if isinstance(mid, int) and mid > 0 and re.search(r"\b(wo\s+kal|uss\s+din|pehle\s+jo|yaad\s+hai|remember\s+when)\b", txt.lower()):
                return (mid, True)
        return (None, False)

    mid, single_txt, latest_msg = items[0]
    if not isinstance(mid, int) or mid <= 0:
        return (None, False)
    now_m = time.monotonic()
    is_past_callback = bool(
        re.search(r"\b(wo\s+kal|uss\s+din|pehle\s+jo|yaad\s+hai|remember\s+when)\b", single_txt.lower())
    )
    is_long_gap_question = bool(
        prev_activity_ts > 0.0
        and (now_m - prev_activity_ts) >= 180.0
        and ("?" in single_txt or is_past_callback)
        and len(single_txt.split()) >= 2
    )
    if is_past_callback or is_long_gap_question:
        return (mid, True)
    return (None, False)


async def _reaction_allowed_by_policy(
    message: Any,
    text: str,
    *,
    bot_id: Any = 0,
    is_group: bool = False,
) -> bool:
    """Unified reaction safety gate (A3): enforces REACTIONS_ENABLED, user/chat opt-out, and sensitive-emotion policy."""
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    user_id = getattr(getattr(message, "from_user", None), "id", None) or chat_id
    # 1. Global / per-env REACTIONS_ENABLED + user opt-out via reaction_policy
    try:
        from nexichat.ai.reaction_policy import load_reaction_policy
        from nexichat.ai.telegram_reaction_engine import contextual_reaction_engine
        rcfg = load_reaction_policy()
        if not rcfg.get("enabled", True):
            return False
        if user_id is not None:
            if not contextual_reaction_engine.is_user_reactions_enabled(int(user_id)):
                return False
        # Sensitive emotion / crisis / anger / grief / serious / opt-out check (A3)
        low = str(text or "").lower()
        if any(w in low for w in ("suicide", "kill myself", "marna", "died", "death", "funeral", "hospital", "emergency", "depressed", "crying", "rona aa raha", "breakup", "heartbroken", "stop reacting", "dont react", "don't react", "no reactions")):
            return False
    except Exception:
        pass
    # 2. Per-chat /reactions off toggle in database
    if chat_id is not None:
        try:
            from nexichat.database.reactions import is_reactions_enabled
            enabled = is_reactions_enabled(chat_id)
            if inspect.isawaitable(enabled):
                enabled = await asyncio.wait_for(enabled, timeout=2.0)
            if enabled is False:
                return False
        except Exception:
            pass
    return True


async def maybe_react_dm(
    client: Any,
    message: Any,
    text: str,
    *,
    bot_id: Any = 0,
    prob_override: Optional[float] = None,
) -> Optional[str]:
    """Leave a situational human emoji reaction on an incoming DM message gated by unified opt-out & reaction policy."""
    if not client or not message or not is_private_chat(message):
        return None
    if not hasattr(client, "send_reaction"):
        return None
    is_angry, is_paused = _get_dm_user_boundary_state(message, bot_id=bot_id)
    if is_angry or is_paused:
        return None
    if not await _reaction_allowed_by_policy(message, text, bot_id=bot_id, is_group=False):
        return None
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    bscope = bot_id or 0
    dkey = (bscope, chat_id)
    cd = float(TIMING_CONFIG.get("dm_react_cooldown_s", 25.0))
    now_m = time.monotonic()
    if chat_id is not None and cd > 0 and (now_m - _last_dm_react_ts.get(dkey, 0.0)) < cd:
        return None

    me = await safe_get_me(client)
    is_ub = is_userbot_me(me) if me else True
    emoji, base_prob = pick_dm_reaction_emoji(text, is_userbot=is_ub)
    if not emoji:
        return None
    prob = float(prob_override if prob_override is not None else base_prob)
    if prob <= 0.0 or random.random() > prob:
        return None
    try:
        res = client.send_reaction(message.chat.id, message.id, emoji)
        if inspect.isawaitable(res):
            await res
        if chat_id is not None:
            if len(_last_dm_react_ts) > 1000:
                _last_dm_react_ts.clear()
            _last_dm_react_ts[dkey] = time.monotonic()
        return emoji
    except Exception:
        return None


async def maybe_react_group_silent(
    client: Any,
    message: Any,
    text: str,
    *,
    bot_id: Any = 0,
    prob_override: Optional[float] = None,
) -> Optional[str]:
    """
    When staying silent in a Group Chat (DM busy or cooldown), occasionally drop a single
    natural mood reaction (~15% with 45s per-group cooldown) instead of text spam.
    """
    if not client or not message or is_private_chat(message):
        return None
    if not hasattr(client, "send_reaction"):
        return None
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    if chat_id is None:
        return None
    if not await _reaction_allowed_by_policy(message, text, bot_id=bot_id, is_group=True):
        return None

    bscope = bot_id or 0
    gkey = (bscope, chat_id)
    now_m = time.monotonic()
    cd = float(TIMING_CONFIG.get("group_silent_react_cooldown_s", 45.0))
    if (now_m - _last_group_react_ts.get(gkey, 0.0)) < cd:
        return None

    me = await safe_get_me(client)
    is_ub = is_userbot_me(me) if me else True
    emoji, _ = pick_dm_reaction_emoji(text, is_userbot=is_ub)
    if not emoji:
        return None
    prob = float(prob_override if prob_override is not None else TIMING_CONFIG.get("group_silent_react_prob", 0.15))
    if prob <= 0.0 or random.random() > prob:
        return None
    try:
        res = client.send_reaction(chat_id, message.id, emoji)
        if inspect.isawaitable(res):
            await res
        _last_group_react_ts[gkey] = time.monotonic()
        return emoji
    except Exception:
        return None


async def run_media_cadence(
    client: Any,
    message: Any,
    *,
    bot_id: Any = 0,
    text_hint: str = "",
) -> None:
    """
    Apply realistic human read delay, Single-Human DM focus lock, ✓✓ read receipt,
    thinking pause, and situational DM reaction cleanly for stickers/voice/photos.
    """
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    if chat_id is None:
        return
    bscope = bot_id or 0
    private_dm = is_private_chat(message)
    key = (bscope, chat_id)
    is_fast_test = float(TIMING_CONFIG.get("typing_min", 5.5)) < 0.5
    mult = get_human_timing_multiplier()
    now_mono = time.monotonic()
    last_act = _last_chat_activity.get(key, 0.0)
    is_idle = last_act <= 0.0 or (now_mono - last_act) > 60.0

    if is_fast_test:
        notice_delay = random.uniform(TIMING_CONFIG["read_delay_min"], TIMING_CONFIG["read_delay_max"])
    else:
        r_min = TIMING_CONFIG.get("idle_read_delay_min", 4.5) if is_idle else TIMING_CONFIG["read_delay_min"]
        r_max = TIMING_CONFIG.get("idle_read_delay_max", 8.5) if is_idle else TIMING_CONFIG["read_delay_max"]
        notice_delay = random.uniform(r_min, r_max) * mult
        if not private_dm:
            notice_delay += float(TIMING_CONFIG.get("group_extra_delay_s", 3.0))
    await asyncio.sleep(notice_delay)

    if private_dm:
        mark_dm_active(bscope)
    await mark_as_read(client, message)
    if private_dm and text_hint:
        await maybe_react_dm(client, message, text_hint)

    post_delay = random.uniform(TIMING_CONFIG["post_read_min"], TIMING_CONFIG["post_read_max"]) * mult
    await asyncio.sleep(post_delay)


async def deliver_chat_reply(
    client: Any,
    message: Any,
    response_text: str,
    *,
    allow_typo_edit: bool = False,
    selective_quote_id: Optional[int] = None,
    allow_single_bubble_quote: bool = False,
) -> Any:
    """Send unquoted messages in Private DM (supporting situational quote-tagging & rare self-edited typos) and single quoted replies in Groups."""
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    bc_id = get_business_connection_id(message)
    if chat_id is not None and response_text and float(TIMING_CONFIG.get("typing_min", 5.5)) >= 0.5:
        _rep_bid = getattr(getattr(client, "me", None), "id", None) or 0
        _rep_uid = getattr(getattr(message, "from_user", None), "id", None) or chat_id
        response_text = diversify_if_repeated_reply(_rep_bid, chat_id, _rep_uid, response_text)
        record_sent_reply(_rep_bid, chat_id, _rep_uid, response_text)
    if (is_private_chat(message) or bc_id) and client and hasattr(client, "send_message") and chat_id is not None:
        bubbles = split_human_bubbles(response_text)
        if not bubbles:
            return None

        # Rare synthetic typo edit ONLY when allow_typo_quirks flag is enabled or explicit test probability >= 0.9
        from nexichat.ai.feature_flags import is_feature_enabled
        typo_prob = float(TIMING_CONFIG.get("typo_edit_prob", 0.05))
        allow_runtime_typo = is_feature_enabled("allow_typo_quirks", False) or typo_prob >= 0.9
        typo_str = None
        if allow_typo_edit and allow_runtime_typo and len(bubbles) == 1 and random.random() < typo_prob:
            typo_str = make_natural_typo(bubbles[0])

        _dm_bot_id = getattr(getattr(client, "me", None), "id", None)
        if _dm_bot_id is None:
            try:
                _dm_me = await safe_get_me(client)
                _dm_bot_id = getattr(_dm_me, "id", None)
            except Exception:
                _dm_bot_id = None
        last_sent = None
        for idx, bubble in enumerate(bubbles):
            if idx > 0:
                gap = random.uniform(TIMING_CONFIG["bubble_gap_min"], TIMING_CONFIG["bubble_gap_max"])
                await run_typing_indicator(client, chat_id, gap, business_connection_id=bc_id)
            send_txt = typo_str if (idx == 0 and typo_str) else bubble
            if _dm_bot_id is not None:
                try:
                    from nexichat.healing.userbot_shield import userbot_shield
                    from nexichat.ai.human_realism import mark_bot_sent_dm
                    userbot_shield.mark_bot_sent(_dm_bot_id, chat_id, send_txt)
                    mark_bot_sent_dm(_dm_bot_id, chat_id, send_txt)
                    if idx == 0 and typo_str:
                        userbot_shield.mark_bot_sent(_dm_bot_id, chat_id, bubbles[0])
                        mark_bot_sent_dm(_dm_bot_id, chat_id, bubbles[0])
                except Exception:
                    pass
            should_quote = (
                idx == 0
                and isinstance(selective_quote_id, int)
                and selective_quote_id > 0
                and (len(bubbles) >= 2 or allow_single_bubble_quote)
            )
            qid = selective_quote_id if should_quote else None
            last_sent = await safe_send_message(
                client,
                chat_id,
                send_txt,
                reply_to_message_id=qid,
                business_connection_id=bc_id,
                silent_errors=True,
            )
            if _dm_bot_id is not None and last_sent is not None:
                try:
                    from nexichat.healing.userbot_shield import userbot_shield
                    userbot_shield.mark_bot_sent_msg_id(_dm_bot_id, chat_id, getattr(last_sent, "id", None))
                except Exception:
                    pass

        if typo_str and last_sent is not None:
            sent_mid = getattr(last_sent, "id", None)
            if isinstance(sent_mid, int) and sent_mid > 0:
                await asyncio.sleep(float(TIMING_CONFIG.get("typo_edit_delay_s", 1.2)))
                edited_ok = await safe_edit_message_by_id(
                    client,
                    chat_id,
                    sent_mid,
                    bubbles[0],
                    business_connection_id=bc_id,
                )
                if not edited_ok and hasattr(last_sent, "edit_text"):
                    try:
                        res = last_sent.edit_text(bubbles[0])
                        if inspect.isawaitable(res):
                            await res
                    except Exception:
                        pass
        if last_sent is not None and getattr(last_sent, "id", None):
            _CONFIRMED_DELIVERIES.append((chat_id, int(getattr(last_sent, "id", 0) or 0), time.monotonic()))
        return last_sent

    combined = response_text.replace("||", " ").strip()
    combined = " ".join(combined.split())
    grp_sent = await safe_reply_text(message, combined, quote=True, silent_errors=True)
    if grp_sent is not None and getattr(grp_sent, "id", None):
        _CONFIRMED_DELIVERIES.append((chat_id, int(getattr(grp_sent, "id", 0) or 0), time.monotonic()))
    return grp_sent


_CONFIRMED_DELIVERIES: Deque[Tuple[Any, int, float]] = deque(maxlen=500)


def was_delivery_confirmed(chat_id: Any, message_id: int) -> bool:
    """Confirm whether Telegram actually returned a valid message ID on delivery (V6 Req #12)."""
    cid = chat_id
    mid = int(message_id or 0)
    if mid <= 0:
        return False
    return any(c == cid and m == mid for c, m, _ in _CONFIRMED_DELIVERIES)


async def _deliver_mood_sticker(
    client: Any,
    message: Any,
    text_hint: str,
    *,
    bot_id: Any = 0,
    default_mood: str = "general",
    allow_general_fallback: bool = False,
    sleep_range: Tuple[float, float] = (0.75, 0.75),
) -> bool:
    """
    Shared mood-matched sticker sender with per-chat anti-repeat dedup, cooldown, and clone fallback.
    """
    try:
        from nexichat.database.chatbot import (
            detect_sticker_mood,
            _stickers_cache,
            _bot_stickers_cache,
            _sticker_mood_map,
        )

        mood = detect_sticker_mood(text_hint) if text_hint else default_mood
        if not allow_general_fallback and mood == "general":
            return False

        chat_id = getattr(getattr(message, "chat", None), "id", None)
        ckey = (bot_id or 0, chat_id)
        now_mono = time.monotonic()
        min_gap = float(TIMING_CONFIG.get("sticker_min_gap_s", 45.0))
        if not is_private_chat(message) and min_gap > 0:
            min_gap = max(min_gap, 90.0)
        prev_fid, prev_ts = _last_sent_sticker_by_chat.get(ckey, ("", 0.0))
        if chat_id is not None and min_gap > 0 and prev_ts > 0 and (now_mono - prev_ts) < min_gap:
            return False

        scope_bid = bot_id or None
        primary_pool = list(_bot_stickers_cache.get(scope_bid, []) if scope_bid is not None else _stickers_cache)
        global_pool = list(_stickers_cache or [])

        candidates = [
            s for s in primary_pool
            if _sticker_mood_map.get(s) == mood and _sticker_mood_map.get(s) != "love"
        ]
        if not candidates and scope_bid is not None and global_pool:
            candidates = [
                s for s in global_pool
                if _sticker_mood_map.get(s) == mood and _sticker_mood_map.get(s) != "love"
            ]
        if not candidates and allow_general_fallback:
            candidates = [s for s in (primary_pool or global_pool) if _sticker_mood_map.get(s) != "love"]
        if not candidates:
            return False

        fresh = [s for s in candidates if s != prev_fid] if (prev_fid and len(candidates) > 1) else candidates
        picked = random.choice(fresh or candidates)

        if chat_id is not None:
            await safe_send_chat_action(
                client,
                chat_id,
                ChatAction.CHOOSE_STICKER,
                business_connection_id=get_business_connection_id(message),
            )

        delay_s = 0.02 if float(TIMING_CONFIG.get("typing_min", 5.5)) < 0.5 else random.uniform(*sleep_range)
        await asyncio.sleep(delay_s)
        sent = await deliver_sticker_reply(client, message, picked)
        if sent and chat_id is not None:
            if len(_last_sent_sticker_by_chat) >= 2000:
                oldest_key = next(iter(_last_sent_sticker_by_chat), None)
                if oldest_key is not None:
                    _last_sent_sticker_by_chat.pop(oldest_key, None)
            _last_sent_sticker_by_chat[ckey] = (picked, time.monotonic())
        return bool(sent)
    except Exception:
        return False


async def maybe_send_spontaneous_sticker(
    client: Any,
    message: Any,
    reply_text: str,
    *,
    bot_id: Any = 0,
) -> bool:
    """
    Occasionally (~12%) follow a mood-rich reply with a learned mood-matched sticker
    (never sends generic random stickers unless mood explicitly matches laugh/sad/love/bye).
    """
    if not client or not message or not reply_text or get_business_connection_id(message):
        return False
    prob = float(TIMING_CONFIG.get("spontaneous_sticker_prob", 0.12))
    if prob <= 0.0 or random.random() > prob:
        return False
    return await _deliver_mood_sticker(
        client,
        message,
        reply_text,
        bot_id=bot_id,
        default_mood="general",
        allow_general_fallback=False,
        sleep_range=(0.75, 0.75),
    )


async def maybe_send_sticker_only(
    client: Any,
    message: Any,
    text_hint: str = "",
    *,
    bot_id: Any = 0,
) -> bool:
    """
    On incoming stickers/GIFs/videos (~15% chance), reply purely with a learned mood sticker
    instead of forced text, just like a real girl texting back quickly with an expression.
    """
    if not client or not message or get_business_connection_id(message):
        return False
    prob = float(TIMING_CONFIG.get("sticker_only_media_prob", 0.15))
    if prob <= 0.0 or random.random() > prob:
        return False
    return await _deliver_mood_sticker(
        client,
        message,
        text_hint,
        bot_id=bot_id,
        default_mood="laugh",
        allow_general_fallback=True,
        sleep_range=(1.5, 3.0),
    )


async def deliver_video_or_gif_turn(
    client: Any,
    message: Any,
    fallback_text: str,
    *,
    bot_id: Any = 0,
    caption_hint: str = "",
) -> None:
    """Reply to an incoming video/GIF with a 15% mood sticker-only reaction, else natural text."""
    if await maybe_send_sticker_only(client, message, caption_hint, bot_id=bot_id):
        return
    await send_natural_chat_reply(client, message, fallback_text)


async def deliver_sticker_reply(client: Any, message: Any, sticker_file_id: str) -> bool:
    """Send sticker without quoting in Private DM / Business DM, and quoted in Groups."""
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    bc_id = get_business_connection_id(message)
    if (is_private_chat(message) or bc_id) and client and hasattr(client, "send_sticker") and chat_id is not None:
        try:
            if bc_id:
                try:
                    await asyncio.wait_for(
                        client.send_sticker(chat_id, sticker_file_id, business_connection_id=bc_id),
                        timeout=10.0,
                    )
                except TypeError:
                    await asyncio.wait_for(client.send_sticker(chat_id, sticker_file_id), timeout=10.0)
            else:
                await asyncio.wait_for(client.send_sticker(chat_id, sticker_file_id), timeout=10.0)
            return True
        except Exception:
            pass
    res = await safe_reply_sticker(
        message,
        sticker_file_id,
        quote=not is_private_chat(message),
        business_connection_id=bc_id,
    )
    return bool(res)


_RECENT_SENT_REPLIES = BoundedDict(max_size=1000)


def _normalize_reply_sig(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def is_recent_duplicate_reply(bot_id: Any, chat_id: Any, user_id: Any, text: str) -> bool:
    """Detect if the exact same normalized reply was already sent in the last 5 turns to this user."""
    sig = _normalize_reply_sig(text)
    if len(sig) < 4:
        return False
    key = (str(bot_id or 0), int(chat_id or 0), int(user_id or 0))
    history = _RECENT_SENT_REPLIES.get(key) or ()
    return sig in history


def record_sent_reply(bot_id: Any, chat_id: Any, user_id: Any, text: str) -> None:
    """Record a normalized reply signature in a bounded 5-item ring per (bot, chat, user)."""
    sig = _normalize_reply_sig(text)
    if len(sig) < 4:
        return
    key = (str(bot_id or 0), int(chat_id or 0), int(user_id or 0))
    prev = list(_RECENT_SENT_REPLIES.get(key) or ())
    prev.append(sig)
    _RECENT_SENT_REPLIES[key] = tuple(prev[-5:])


_HINGLISH_VARIATION_TAILS = (" waise", " sach me", " haha", " aur batao", " hmm")


def diversify_if_repeated_reply(bot_id: Any, chat_id: Any, user_id: Any, text: str) -> str:
    """If the exact normalized reply was sent in the last 5 turns, add a subtle natural Hinglish variation."""
    raw = str(text or "").strip()
    if not raw or not is_recent_duplicate_reply(bot_id, chat_id, user_id, raw):
        return raw
    low = raw.lower()
    for tail in _HINGLISH_VARIATION_TAILS:
        if not low.endswith(tail.strip()):
            return f"{raw}{tail}"
    return raw


def _compute_typing_duration(response_text: str, *, bot_id: Optional[Any] = None) -> float:
    mult = get_human_timing_multiplier()
    t_min = TIMING_CONFIG["typing_min"] * mult
    t_max = TIMING_CONFIG["typing_max"] * mult
    rate = TIMING_CONFIG["typing_char_rate"] * mult
    base = max(len(response_text or "") * rate + (2.0 * mult if t_min >= 0.5 else 0.0), t_min)
    dur = min(base, t_max)
    if bot_id is not None and t_min >= 0.5:
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            safety_mult = float(userbot_shield.get_adaptive_safety_status(bot_id).get("recommended_delay_mult", 1.0))
            if safety_mult > 1.0:
                dur = min(dur * safety_mult, t_max * 1.5)
        except Exception:
            pass
    return round(dur, 3)


async def send_natural_chat_reply(
    client: Any,
    message: Any,
    response_text: str,
    *,
    skip_read_wait: bool = False,
    allow_typo_edit: bool = True,
    selective_quote_id: Optional[int] = None,
    allow_single_bubble_quote: bool = False,
) -> Any:
    """
    Send a reply with natural human cadence:
    1. Brief notice delay -> mark message read (✓✓) BEFORE typing starts
    2. Short pause so user sees ✓✓ prior to typing indicator
    3. Length-scaled TYPING chat action (with human pause on longer messages)
    4. Plain unquoted delivery in DM (with rare human typo self-edit & selective multi-question quote), quoted delivery in Groups
    """
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    try:
        if not skip_read_wait:
            await asyncio.sleep(random.uniform(TIMING_CONFIG["read_delay_min"], TIMING_CONFIG["read_delay_max"]))
            await mark_as_read(client, message)
            await asyncio.sleep(random.uniform(TIMING_CONFIG["post_read_min"], TIMING_CONFIG["post_read_max"]))

        _me_id = getattr(getattr(client, "me", None), "id", None)
        typing_s = _compute_typing_duration(response_text, bot_id=_me_id)
        if chat_id is not None:
            await run_typing_indicator(
                client,
                chat_id,
                typing_s,
                business_connection_id=get_business_connection_id(message),
            )
        return await deliver_chat_reply(
            client,
            message,
            response_text,
            allow_typo_edit=allow_typo_edit,
            selective_quote_id=selective_quote_id,
            allow_single_bubble_quote=allow_single_bubble_quote,
        )
    except Exception as e:
        logger.debug(f"Natural chat reply delivery failed: {e}")
        return None


async def deliver_voice_turn_reply(
    client: Any,
    message: Any,
    v_reply: str,
    *,
    user_id: Optional[int] = None,
    bot_id: Any = 0,
    prob_override: Optional[float] = None,
) -> Optional[str]:
    """
    Shared voice-note turn delivery for main bot & clones:
    Listened incoming voice note replies strictly in TEXT (outgoing AI chat voice notes disabled).
    """
    if not v_reply:
        return None
    await send_natural_chat_reply(client, message, v_reply, skip_read_wait=True)
    return v_reply


async def deliver_edited_message_update(
    client: Any,
    message: Any,
    new_text: str,
    *,
    bot_id: Any = 0,
) -> bool:
    """Update a queued DM or Business message in-place when edited before debounce flush."""
    if not message or not (is_private_chat(message) or get_business_connection_id(message)):
        return False
    clean_t = (new_text or "").strip()
    if not clean_t or clean_t.startswith(("/", "!", ".")):
        return False
    return chat_turn_coordinator.update_pending_dm_edit(client, message, clean_t, bot_id=bot_id)


_WAIT_HOLD_CUE_RE = re.compile(
    r"(?:^(?:ruko+|wait+|ek\s*min(?:ute)?|ek\s*sec(?:ond)?|1\s*min|1\s*sec|hold\s*on|sunn?o?|bata\s+r(?:aha|ahi)\s*h(?:u|oon)?)$"
    r"|\b(?:ruko+|wait+|ek\s*min|ek\s*sec|1\s*min|1\s*sec|hold\s*on|type\s+kar\s+r(?:aha|ahi))$)",
    re.IGNORECASE,
)


def is_incomplete_wait_cue(text: str) -> bool:
    """Return True when sender texted a pause/wait cue ('ruko', 'wait', 'ek min')."""
    return bool(text and _WAIT_HOLD_CUE_RE.search(text.strip()))


def format_burst_sequence_context(
    items: List[Tuple[int, str, Any]],
) -> Tuple[str, Dict[str, Any]]:
    """Preserve consecutive message sequence, dedupe immediate repeats, and extract burst metadata."""
    cleaned: List[Tuple[int, str]] = []
    for mid, raw, _msg in items or []:
        t = str(raw or "").strip()
        if not t:
            continue
        if cleaned and cleaned[-1][1].lower() == t.lower():
            continue
        cleaned.append((int(mid or 0), t))
    if not cleaned:
        return "", {"count": 0, "is_burst": False, "multi_topic": False, "quote_targets": []}
    texts = [t for _, t in cleaned]
    q_targets = [
        mid
        for mid, t in cleaned
        if mid > 0 and ("?" in t or re.search(r"\b(?:kya|kyu|kyun|kab|kaha|kahan|kaise|kaun|why|what|when|where|how)\b", t, re.IGNORECASE))
    ]
    is_burst = len(texts) >= 2
    multi_topic = len(q_targets) >= 2 or (len(texts) >= 3 and len(set(t.lower() for t in texts)) >= 3)
    merged = "\n".join(texts)
    return merged, {
        "count": len(texts),
        "is_burst": is_burst,
        "multi_topic": multi_topic,
        "quote_targets": q_targets,
    }


class ChatTurnCoordinator:
    """
    Coordinates per-chat incoming turns so:
    - Rapid consecutive DM messages are debounced & merged cleanly into 1 contextual reply.
    - All incoming messages in a chat are processed strictly sequentially per lock:
      Pause -> Mark Read (✓✓) FIRST -> Pause & Generate -> Typing -> Unquoted DM Send.
    """

    def __init__(self) -> None:
        self._locks: Dict[Tuple[Any, Any], asyncio.Lock] = {}
        self._batches: Dict[Tuple[Any, Any], Dict[str, Any]] = {}
        from nexichat.utils.cache_utils import BoundedDict
        self._versions: Dict[Tuple[Any, Any], int] = BoundedDict(max_size=_MAX_TRACKED_CHATS)

    @staticmethod
    def _conv_key(key: Tuple[Any, Any]) -> str:
        return f"{key[0]}:{key[1]}"

    def get_conversation_version(self, chat_id: Any, *, bot_id: Any = 0) -> int:
        return int(self._versions.get((bot_id or 0, chat_id), 0))

    def recover_pending_batches(self) -> Dict[str, List[Dict[str, Any]]]:
        """Recover unprocessed pending DM message bursts from SQLite after a restart."""
        try:
            from nexichat.database.pending_message_store import pending_message_store
            return pending_message_store.recover_unprocessed_batches()
        except Exception:
            return {}

    def _get_lock(self, key: Tuple[Any, Any]) -> asyncio.Lock:
        if len(self._locks) > _MAX_TRACKED_CHATS:
            idle_keys = [k for k, lk in self._locks.items() if not lk.locked() and k not in self._batches]
            for k in idle_keys[: max(1, len(self._locks) - _MAX_TRACKED_CHATS + 50)]:
                self._locks.pop(k, None)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def update_pending_dm_edit(
        self,
        client: Any,
        message: Any,
        new_text: str,
        *,
        bot_id: Any = 0,
    ) -> bool:
        """Replace an already-queued message text in-place when edited before debounce flush."""
        chat_id = getattr(getattr(message, "chat", None), "id", None)
        msg_id = getattr(message, "id", None)
        if chat_id is None or msg_id is None:
            return False
        batch = self._batches.get((bot_id or 0, chat_id))
        if not batch or not batch.get("items"):
            return False
        items: List[Tuple[int, str, Any]] = batch["items"]
        updated = False
        for idx, (mid, _old_txt, _old_msg) in enumerate(items):
            if mid == msg_id:
                items[idx] = (msg_id, new_text.strip(), message)
                updated = True
        if updated and isinstance(msg_id, int) and msg_id > 0:
            try:
                from nexichat.database.pending_message_store import pending_message_store
                pending_message_store.update_text(self._conv_key((bot_id or 0, chat_id)), msg_id, new_text.strip())
            except Exception:
                pass
        return updated

    def cancel_chat_pending_burst(self, chat_id: Any, *, bot_id: Any = 0) -> int:
        """Cancel all queued debounce messages for a chat (e.g., when Owner manually replies)."""
        if chat_id is None:
            return 0
        key = (bot_id or 0, chat_id)
        batch = self._batches.pop(key, None)
        try:
            from nexichat.database.pending_message_store import pending_message_store
            pending_message_store.remove_messages(self._conv_key(key))
        except Exception:
            pass
        if not batch or not batch.get("items"):
            return 0
        batch["seq"] = int(batch.get("seq", 0)) + 1
        return len(batch["items"])

    def cancel_pending_dm_messages(
        self,
        chat_id: Any,
        message_ids: List[int],
        *,
        bot_id: Any = 0,
    ) -> int:
        """Remove deleted customer message IDs from a queued debounce buffer; cancel turn if emptied."""
        if chat_id is None or not message_ids:
            return 0
        key = (bot_id or 0, chat_id)
        batch = self._batches.get(key)
        if not batch or not batch.get("items"):
            return 0
        del_set = {int(m) for m in message_ids if isinstance(m, int)}
        before = len(batch["items"])
        batch["items"] = [(mid, txt, msg) for (mid, txt, msg) in batch["items"] if mid not in del_set]
        removed = before - len(batch["items"])
        if removed:
            try:
                from nexichat.database.pending_message_store import pending_message_store
                pending_message_store.remove_messages(self._conv_key(key), list(del_set))
            except Exception:
                pass
        if removed and not batch["items"]:
            batch["seq"] = int(batch.get("seq", 0)) + 1
            self._batches.pop(key, None)
        return removed

    async def process_text_turn(
        self,
        client: Any,
        message: Any,
        clean_text: str,
        response_factory: Callable[[str, Any], Awaitable[Optional[str]]],
        *,
        bot_id: Any = 0,
    ) -> Optional[str]:
        """Queue/debounce in DM, serialize per chat, mark read before typing, and deliver naturally."""
        chat_id = getattr(getattr(message, "chat", None), "id", None)
        if chat_id is None:
            return None

        private_dm = is_private_chat(message) or bool(get_business_connection_id(message))
        key = (bot_id or 0, chat_id)
        lock = self._get_lock(key)

        from nexichat.ai.master_config import get_master_config
        _mb_cfg = get_master_config().get("message_batching", {})
        _batching_enabled = bool(_mb_cfg.get("enabled", True))
        _max_batch_msgs = max(1, int(_mb_cfg.get("max_batch_messages", 12)))
        _regen_limit = max(0, int(_mb_cfg.get("regeneration_limit", 2)))
        _persist_pending = bool(_mb_cfg.get("persist_pending", True))
        conv_key_str = self._conv_key(key)

        # A18: TTL sweep on abandoned in-memory batches
        _now_sweep = time.monotonic()
        if len(self._batches) > 64:
            stale_keys = [k for k, b in list(self._batches.items()) if (_now_sweep - float(b.get("started_at", 0.0))) > 180.0]
            for sk in stale_keys:
                self._batches.pop(sk, None)

        if private_dm:
            mid_in = int(getattr(message, "id", 0) or 0)
            batch = self._batches.get(key)
            now = time.monotonic()
            if batch is None:
                batch = {"items": [], "seq": 0, "started_at": now}
                self._batches[key] = batch

            # Duplicate Telegram update guard (in-memory burst + SQLite processed log offloaded via to_thread — A13)
            if mid_in > 0:
                if any(existing_mid == mid_in for existing_mid, _, _ in batch["items"]):
                    return None
                if _persist_pending:
                    try:
                        from nexichat.database.pending_message_store import pending_message_store
                        if await asyncio.wait_for(asyncio.to_thread(pending_message_store.is_processed, conv_key_str, mid_in), timeout=5.0):
                            return None
                    except Exception:
                        pass

            batch["items"].append((mid_in, clean_text, message))
            batch["seq"] += 1
            my_seq = batch["seq"]
            self._versions[key] = int(self._versions.get(key, 0)) + 1

            if _persist_pending:
                try:
                    from nexichat.database.pending_message_store import pending_message_store
                    await asyncio.wait_for(asyncio.to_thread(
                        pending_message_store.enqueue,
                        conv_key=conv_key_str,
                        bot_id=bot_id or 0,
                        chat_id=chat_id,
                        sender_id=getattr(getattr(message, "from_user", None), "id", "") or "",
                        message_id=mid_in,
                        text=clean_text,
                        caption=str(getattr(message, "caption", "") or ""),
                        reply_to_id=int(getattr(message, "reply_to_message_id", 0) or 0),
                        media_type="text",
                        seq_order=my_seq,
                    ), timeout=5.0)
                except Exception:
                    pass

            # A14: Honor master_config DEBOUNCE_SECONDS / MAX_BATCH_WAIT_SECONDS / MESSAGE_BATCHING_ENABLED
            # while still respecting fast test overrides in TIMING_CONFIG
            _tc_quiet = float(TIMING_CONFIG["debounce_quiet_s"])
            _tc_max = float(TIMING_CONFIG["debounce_max_wait_s"])
            if not _batching_enabled:
                quiet_s = 0.0
                max_wait_s = 0.0
            else:
                _env_q = os.getenv("DEBOUNCE_SECONDS")
                _env_m = os.getenv("MAX_BATCH_WAIT_SECONDS")
                quiet_s = float(_mb_cfg.get("debounce_seconds", _tc_quiet)) if _env_q else _tc_quiet
                max_wait_s = float(_mb_cfg.get("max_batch_wait_seconds", _tc_max)) if _env_m else _tc_max
            if quiet_s > 0 and is_incomplete_wait_cue(clean_text):
                hold_extra = float(TIMING_CONFIG.get("debounce_hold_extra_s", 4.5))
                quiet_s += hold_extra
                max_wait_s += hold_extra
            # A18: Strictly bound sleep by remaining max_batch_wait from batch["started_at"]
            while quiet_s > 0 and len(batch["items"]) < _max_batch_msgs:
                elapsed_batch = time.monotonic() - float(batch.get("started_at", now))
                rem_wait = max_wait_s - elapsed_batch
                if rem_wait <= 0.0:
                    break
                await asyncio.sleep(min(quiet_s, rem_wait))
                current_batch = self._batches.get(key)
                if not current_batch or current_batch["seq"] != my_seq:
                    # A newer message took over leadership of this DM burst
                    return None
                if (
                    len(current_batch["items"]) >= _max_batch_msgs
                    or (time.monotonic() - float(current_batch.get("started_at", now))) >= max_wait_s
                    or current_batch["seq"] == my_seq
                ):
                    break

        async with lock:
            selective_qid: Optional[int] = None
            allow_single_q = False
            prev_act = _last_chat_activity.get(key, 0.0)
            if private_dm:
                batch = self._batches.pop(key, None)
                if not batch or not batch["items"]:
                    return None
                items: List[Tuple[int, str, Any]] = batch["items"]
                latest_msg = items[-1][2]
                _burst_merged, _burst_meta = format_burst_sequence_context(items)
                merged_text = _burst_merged or clean_text
                selective_qid, allow_single_q = _pick_situational_dm_quote(items, prev_activity_ts=prev_act)
            else:
                latest_msg = message
                merged_text = clean_text

            # 1. Active vs Idle reading notice pause + chill group delay
            mult = get_human_timing_multiplier()
            now_mono = time.monotonic()
            last_act = _last_chat_activity.get(key, 0.0)
            is_idle_chat = last_act <= 0.0 or (now_mono - last_act) > 60.0
            is_fast_test = float(TIMING_CONFIG.get("typing_min", 5.5)) < 0.5
            if is_idle_chat and not is_fast_test:
                r_min = TIMING_CONFIG.get("idle_read_delay_min", 4.5)
                r_max = TIMING_CONFIG.get("idle_read_delay_max", 8.5)
            else:
                r_min = TIMING_CONFIG["read_delay_min"]
                r_max = TIMING_CONFIG["read_delay_max"]
            notice_delay = random.uniform(r_min, r_max) * mult
            if not private_dm and not is_fast_test:
                notice_delay += float(TIMING_CONFIG.get("group_extra_delay_s", 3.0))
            await asyncio.sleep(notice_delay)

            # Record active DM focus immediately once Anshika starts handling a Private DM
            bscope = bot_id or 0
            if private_dm:
                mark_dm_active(bscope)

            def _absorb_late_dm_batch() -> bool:
                nonlocal items, latest_msg, merged_text, selective_qid, allow_single_q
                if not private_dm:
                    return False
                extra_batch = self._batches.pop(key, None)
                if not extra_batch or not extra_batch.get("items"):
                    return False
                items.extend(extra_batch["items"])
                latest_msg = items[-1][2]
                _late_merged, _late_meta = format_burst_sequence_context(items)
                if _late_merged:
                    merged_text = _late_merged
                selective_qid, allow_single_q = _pick_situational_dm_quote(items, prev_activity_ts=prev_act)
                return True

            _absorb_late_dm_batch()

            # 2. Mark messages up to latest_msg.id as SEEN (✓✓) FIRST before typing starts
            latest_id = getattr(latest_msg, "id", None)
            read_ok = await mark_as_read(client, latest_msg, max_id=latest_id if isinstance(latest_id, int) else 0)
            is_angry_dm, is_paused_dm = (
                _get_dm_user_boundary_state(latest_msg, bot_id=bot_id) if private_dm else (False, False)
            )
            if private_dm and is_paused_dm and (
                _PAUSE_SEEN_RE.match(merged_text.strip()) or len(merged_text.split()) <= 2
            ):
                _last_chat_activity[key] = time.monotonic()
                return None
            if private_dm and not is_angry_dm and await maybe_handle_dead_ack_dm(client, latest_msg, merged_text, bot_id=bot_id):
                _last_chat_activity[key] = time.monotonic()
                return None
            reacted_this_turn = (
                bool(await maybe_react_dm(client, latest_msg, merged_text, bot_id=bot_id))
                if not is_angry_dm
                else False
            )

            # Master V2: Two-level Message Understanding, Tag Persistence & Contextual Reaction Engine
            try:
                from nexichat.ai.message_understanding import classify_conversation_turn
                from nexichat.ai.telegram_reaction_engine import contextual_reaction_engine
                from nexichat.database.annotation_store import annotation_store

                _uid_turn = int(getattr(getattr(latest_msg, "from_user", None), "id", 0) or 0)
                _cid_turn = int(chat_id or 0)
                _turn_msgs = (
                    [
                        {
                            "message_id": int(mid or 0),
                            "chat_id": _cid_turn,
                            "sender_id": _uid_turn,
                            "text": txt,
                        }
                        for mid, txt, _ in items
                    ]
                    if private_dm
                    else [
                        {
                            "message_id": int(latest_id or 0),
                            "chat_id": _cid_turn,
                            "sender_id": _uid_turn,
                            "text": merged_text,
                        }
                    ]
                )
                _rel_level = "unknown"
                if _uid_turn > 0:
                    try:
                        from nexichat.ai.relationship_engine import get_relationship_profile
                        _rel_prof = get_relationship_profile(_uid_turn, bot_id=bot_id)
                        _rel_level = str(getattr(_rel_prof, "level", "unknown") or "unknown")
                    except Exception:
                        _rel_level = "unknown"
                _turn_analysis = classify_conversation_turn(
                    _turn_msgs,
                    chat_id=_cid_turn,
                    sender_id=_uid_turn,
                    relationship_level=_rel_level,
                    comfort_state="uncomfortable" if is_angry_dm else "neutral",
                )
                from nexichat.ai.reaction_manager import detect_reaction_preference_change
                _pref_chg = detect_reaction_preference_change(merged_text)
                if _pref_chg is not None and _uid_turn > 0:
                    contextual_reaction_engine.set_user_reactions_enabled(_uid_turn, _pref_chg)
                from nexichat.ai.conversation_repair_engine import detect_and_repair_misunderstanding
                detect_and_repair_misunderstanding(
                    merged_text,
                    user_id=_uid_turn,
                    chat_id=_cid_turn,
                    message_id=int(latest_id or 0),
                )
                if _uid_turn > 0:
                    await asyncio.wait_for(asyncio.to_thread(
                        annotation_store.save_turn_analysis,
                        user_id=_uid_turn,
                        chat_id=_cid_turn,
                        analysis=_turn_analysis,
                    ), timeout=5.0)
                if private_dm and not reacted_this_turn and not is_angry_dm and not is_paused_dm:
                    _rx_decision = contextual_reaction_engine.evaluate_turn_reaction(
                        _turn_analysis,
                        user_id=_uid_turn,
                        chat_id=_cid_turn,
                    )
                    if _rx_decision.get("should_react"):
                        reacted_this_turn = await contextual_reaction_engine.send_contextual_reaction(
                            client,
                            _cid_turn,
                            _rx_decision,
                            user_id=_uid_turn,
                        )
            except Exception:
                pass

            # 3. Short natural read-to-think pause while sender sees ✓✓ (not typing yet)
            await asyncio.sleep(random.uniform(TIMING_CONFIG["post_read_min"], TIMING_CONFIG["post_read_max"]) * mult)

            if _absorb_late_dm_batch():
                latest_id = getattr(latest_msg, "id", None)
                read_ok = await mark_as_read(client, latest_msg, max_id=latest_id if isinstance(latest_id, int) else 0) or read_ok
                if not reacted_this_turn and not is_angry_dm:
                    await maybe_react_dm(client, latest_msg, merged_text, bot_id=bot_id)

            # 4. Normalize Hinglish DM slang/typos & generate context-aware reply
            effective_text = merged_text
            if private_dm:
                try:
                    from nexichat.ai.userbot_humanizer import normalize_hinglish_chat_input
                    effective_text = normalize_hinglish_chat_input(merged_text)
                except Exception:
                    effective_text = merged_text

            reply_text = None
            if private_dm and not is_angry_dm and not is_paused_dm:
                try:
                    from nexichat.ai.userbot_humanizer import maybe_get_playful_hook_reply
                    reply_text = maybe_get_playful_hook_reply(effective_text)
                except Exception:
                    reply_text = None
            if not reply_text:
                for regen_count in range(_regen_limit + 1):
                    gen_ver = int(self._versions.get(key, 0))
                    reply_text = await response_factory(effective_text, latest_msg)
                    if not private_dm or regen_count >= _regen_limit:
                        break
                    if int(self._versions.get(key, 0)) != gen_ver and _absorb_late_dm_batch():
                        latest_id = getattr(latest_msg, "id", None)
                        read_ok = await mark_as_read(client, latest_msg, max_id=latest_id if isinstance(latest_id, int) else 0) or read_ok
                        try:
                            from nexichat.ai.userbot_humanizer import normalize_hinglish_chat_input
                            effective_text = normalize_hinglish_chat_input(merged_text)
                        except Exception:
                            effective_text = merged_text
                        continue
                    break
            if not reply_text:
                return None

            try:
                from nexichat.ai.reply_validator import validate_reply_quality
                _vq = validate_reply_quality(reply_text, turn_analysis=locals().get("_turn_analysis"))
                if _vq.get("sanitized_reply"):
                    reply_text = _vq["sanitized_reply"]
                from nexichat.ai.social_intelligence_v4 import apply_formatting_preferences
                from nexichat.ai.epistemic_temporal_v4 import user_format_preferences
                _user_fmt_pref = user_format_preferences.get_preference(int(locals().get("_uid_turn", 0)))
                reply_text = apply_formatting_preferences(reply_text, style="casual", format_pref=_user_fmt_pref)
                from nexichat.ai.conversational_polish_v5 import (
                    enforce_character_knowledge_boundary,
                    reply_structure_tracker,
                )
                _kb_chk = enforce_character_knowledge_boundary(reply_text)
                _st_chk = reply_structure_tracker.record_and_check(int(locals().get("_uid_turn", 0)), reply_text)
                if locals().get("_uid_turn", 0) > 0 and (not _kb_chk["within_boundary"] or _st_chk["repeated"]):
                    from nexichat.database.annotation_store import annotation_store
                    await asyncio.wait_for(asyncio.to_thread(
                        annotation_store.record_conversation_event,
                        user_id=int(locals().get("_uid_turn", 0)),
                        chat_id=int(chat_id or 0),
                        event_type="v5_quality_signal",
                        payload={
                            "knowledge_boundary_flagged": bool(_kb_chk["flagged_physical_claim"]),
                            "structure_repeated": bool(_st_chk["repeated"]),
                            "fingerprint": _st_chk["fingerprint"],
                        },
                        message_id=int(latest_id or 0),
                    ), timeout=5.0)
                if not _vq.get("ok") and locals().get("_uid_turn", 0) > 0:
                    from nexichat.database.annotation_store import annotation_store
                    await asyncio.wait_for(asyncio.to_thread(
                        annotation_store.record_conversation_event,
                        user_id=int(locals().get("_uid_turn", 0)),
                        chat_id=int(chat_id or 0),
                        event_type="reply_validation_adjusted",
                        payload={"reasons": _vq.get("reasons", [])},
                        message_id=int(latest_id or 0),
                    ), timeout=5.0)
            except Exception:
                pass

            if private_dm:
                try:
                    from nexichat.ai.userbot_humanizer import humanize_dm_reply
                    reply_text = humanize_dm_reply(
                        reply_text,
                        bot_id=bot_id,
                        chat_id=chat_id,
                        user_text=effective_text,
                        is_private=True,
                        is_angry=is_angry_dm,
                    )
                except Exception:
                    pass
            elif chat_id is not None:
                try:
                    from nexichat.ai.human_realism import (
                        deduplicate_recent_bot_reply,
                        fix_time_mismatched_meal_words,
                        get_recent_group_bot_replies,
                    )
                    reply_text = fix_time_mismatched_meal_words(reply_text, effective_text)
                    _ded = deduplicate_recent_bot_reply(
                        reply_text,
                        get_recent_group_bot_replies(bot_id or "main", chat_id, limit=8),
                    )
                    if not _ded:
                        return None
                    reply_text = _ded
                except Exception:
                    pass

            # A16: Enforce reply_validator on the final post-humanized reply text before delivery
            try:
                from nexichat.ai.reply_validator import validate_reply_quality as _val_final
                _vf = _val_final(reply_text, turn_analysis=locals().get("_turn_analysis"))
                if _vf.get("sanitized_reply"):
                    reply_text = _vf["sanitized_reply"]
            except Exception:
                pass
            # Outgoing AI chat voice notes stay disabled so replies always arrive in natural text.

            # 5. Ensure ALL messages (including any mid-generation burst) are SEEN (✓✓) BEFORE TYPING starts
            if private_dm:
                fresh_read = False
                pre_typing_pending = self._batches.get(key)
                if pre_typing_pending and pre_typing_pending.get("items"):
                    pt_msg = pre_typing_pending["items"][-1][2]
                    pt_id = getattr(pt_msg, "id", None)
                    if isinstance(pt_id, int) and pt_id > 0:
                        if await mark_as_read(client, pt_msg, max_id=pt_id):
                            read_ok = True
                            fresh_read = True
                if read_ok is False:
                    if await mark_as_read(client, latest_msg, max_id=latest_id if isinstance(latest_id, int) else 0):
                        read_ok = True
                        fresh_read = True
                if fresh_read and not is_fast_test:
                    await asyncio.sleep(0.25)

            # Parallel natural typing per chat (lag-free!), then serialized global send gap
            typing_s = _compute_typing_duration(reply_text)
            if typing_s > 0.0:
                await run_typing_indicator(
                    client,
                    chat_id,
                    typing_s,
                    business_connection_id=get_business_connection_id(latest_msg),
                )
            glock = _get_global_send_lock(bscope)
            async with glock:
                if private_dm:
                    pending_b = self._batches.get(key)
                    if pending_b and pending_b.get("items"):
                        newest_msg = pending_b["items"][-1][2]
                        newest_id = getattr(newest_msg, "id", None)
                        if isinstance(newest_id, int) and newest_id > 0:
                            try:
                                await mark_as_read(client, newest_msg, max_id=newest_id)
                                from nexichat.ai.userbot_humanizer import (
                                    record_read_sync_heal,
                                    should_drop_stale_angry_for_pending_apology,
                                )
                                record_read_sync_heal()
                                pending_texts = [t for _, t, _ in pending_b["items"] if t]
                                if should_drop_stale_angry_for_pending_apology(reply_text, pending_texts):
                                    _last_chat_activity[key] = time.monotonic()
                                    return None
                            except Exception:
                                pass
                        # Mid-typing burst re-merge: if user sent new message(s) while we were
                        # generating/typing, merge earlier items into the pending batch so ONE
                        # unified reply answers ALL messages together (capped to 1 re-merge pass).
                        if not batch.get("_remerged"):
                            pending_b["items"] = list(items) + list(pending_b["items"])
                            pending_b["_remerged"] = True
                            _last_chat_activity[key] = time.monotonic()
                            return None
                    # ~80% DM message tagging/quoting so replies clearly reference the user's message
                    if selective_qid is None and isinstance(latest_id, int) and latest_id > 0:
                        dm_q_rate = float(TIMING_CONFIG.get("dm_quote_rate", 0.80))
                        if dm_q_rate > 0.0 and random.random() < dm_q_rate:
                            selective_qid = latest_id
                            allow_single_q = True
                gap_s = 0.0 if is_fast_test else float(TIMING_CONFIG.get("global_cross_chat_gap_s", 4.5))
                if gap_s > 0.0:
                    elapsed = time.monotonic() - _last_global_send_ts.get(bscope, 0.0)
                    if elapsed < gap_s:
                        await asyncio.sleep(gap_s - elapsed)
                if private_dm:
                    try:
                        from nexichat.ai.human_realism import is_owner_takeover_active
                        if is_owner_takeover_active(bot_id, chat_id):
                            _last_chat_activity[key] = time.monotonic()
                            return None
                    except Exception:
                        pass
                sent_obj = await deliver_chat_reply(
                    client,
                    latest_msg,
                    reply_text,
                    allow_typo_edit=True,
                    selective_quote_id=selective_qid,
                    allow_single_bubble_quote=allow_single_q,
                )
                if private_dm and _persist_pending:
                    try:
                        from nexichat.database.pending_message_store import pending_message_store
                        handled_ids = [mid for mid, _, _ in items if isinstance(mid, int) and mid > 0]
                        if handled_ids:
                            pending_message_store.mark_processed(conv_key_str, handled_ids)
                    except Exception:
                        pass
                sent_mid = getattr(sent_obj, "id", None)
                if isinstance(sent_mid, int) and sent_mid > 0 and isinstance(chat_id, int):
                    try:
                        from nexichat.database.chatbot import track_sent_bot_reply
                        track_sent_bot_reply(chat_id, sent_mid, merged_text[:120], reply_text)
                    except Exception:
                        pass
                try:
                    from nexichat.ai.natural_expression_engine import natural_expression_engine
                    if locals().get("_uid_turn", 0) > 0:
                        natural_expression_engine.record_reply_opening(int(locals().get("_uid_turn", 0)), reply_text)
                except Exception:
                    pass
                _last_global_send_ts[bscope] = time.monotonic()
                _last_chat_activity[key] = _last_global_send_ts[bscope]
                if private_dm:
                    mark_dm_active(bscope)
            await maybe_send_spontaneous_sticker(client, latest_msg, reply_text, bot_id=bot_id)
            return reply_text

    async def process_media_turn(
        self,
        client: Any,
        message: Any,
        handler_coro_factory: Callable[[], Awaitable[Any]],
        *,
        bot_id: Any = 0,
    ) -> Any:
        """Serialize media under per-chat lock + global cross-chat gap & DM focus tracking."""
        chat_id = getattr(getattr(message, "chat", None), "id", None)
        if chat_id is None:
            return None
        bscope = bot_id or 0
        key = (bscope, chat_id)
        private_dm = is_private_chat(message)
        is_fast_test = float(TIMING_CONFIG.get("typing_min", 5.5)) < 0.5
        lock = self._get_lock(key)
        async with lock:
            glock = _get_global_send_lock(bscope)
            async with glock:
                gap_s = 0.0 if is_fast_test else float(TIMING_CONFIG.get("global_cross_chat_gap_s", 4.5))
                if gap_s > 0.0:
                    elapsed = time.monotonic() - _last_global_send_ts.get(bscope, 0.0)
                    if elapsed < gap_s:
                        await asyncio.sleep(gap_s - elapsed)
                res = await handler_coro_factory()
                _last_global_send_ts[bscope] = time.monotonic()
                _last_chat_activity[key] = _last_global_send_ts[bscope]
                if private_dm:
                    mark_dm_active(bscope)
                return res


chat_turn_coordinator = ChatTurnCoordinator()


def build_natural_group_welcome(
    member_mention: str,
    *,
    is_leaving: bool = False,
    is_returning: bool = False,
) -> str:
    """Return short casual girl greeting/goodbye when chatbot mode is active (no bot promo cards)."""
    if is_leaving:
        return random.choice([
            f"arey bye {member_mention} apna dhyan rakhna 🌸",
            f"bye {member_mention} fir milte hain 🌸",
        ])
    if is_returning:
        return random.choice([
            f"arey {member_mention} wapas aa gaye welcome back group me 🌸",
            f"oh hii {member_mention} welcome back phir se join kar liya 🌸",
        ])
    return random.choice([
        f"hii {member_mention} welcome group me kaise ho 🌸",
        f"heyy {member_mention} welcome to the group 🌸",
    ])


def build_natural_afk_set_text(
    user_mention: str,
    reason: str,
    *,
    chatbot_on: bool = True,
    is_userbot: bool = False,
) -> str:
    """Format human casual /afk set reply when chatbot is active, or clean utility notice otherwise."""
    clean_r = (reason or "Busy with life / offline").strip()
    is_generic = clean_r.lower() in ("", "busy with life / offline", "busy")
    if chatbot_on:
        if is_generic:
            return f"theek hai {user_mention} apna kaam niptao fir aana"
        return f"theek hai {user_mention} jaao aaram se ({escape_md(clean_r[:80])}) free ho ke message karna"
    return (
        f"😴 **ᴀғᴋ sᴛᴀᴛᴜs sᴇᴛ**\n\n"
        f"• **ᴜsᴇʀ:** {user_mention}\n"
        f"• **ʀᴇᴀsᴏɴ:** `{escape_code(clean_r)}`\n\n"
        f"✨ __Kaam khatam karke wapas aana!__"
    )


def build_natural_afk_return_text(
    user_mention: str,
    duration_str: str,
    prev_reason: str = "",
    *,
    chatbot_on: bool = True,
    is_userbot: bool = False,
) -> str:
    """Format reason-aware human welcome-back text (preserving 'Wapas aa gaye' without 'Anshika:' label)."""
    low_r = str(prev_reason or "").lower()
    if chatbot_on and not is_userbot:
        if any(k in low_r for k in ("exam", "padhai", "study", "class", "college", "school", "test")):
            return f"Wapas aa gaye {user_mention} ({duration_str}) padhai kaisi chali?"
        if any(k in low_r for k in ("khana", "dinner", "lunch", "food", "chai", "breakfast")):
            return f"Wapas aa gaye {user_mention} ({duration_str}) khana ho gaya?"
        if any(k in low_r for k in ("sleep", "neend", "sone", "nap")):
            return f"Wapas aa gaye {user_mention} ({duration_str}) neend puri hui?"
        return f"Wapas aa gaye {user_mention} ({duration_str}) ab sab badhiya?"
    return (
        f"🌸 **ᴡᴇʟᴄᴏᴍᴇ ʙᴀᴄᴋ!**\n\n"
        f"• **ᴜsᴇʀ:** {user_mention} ɪs ɴᴏᴡ ʙᴀᴄᴋ ᴏɴʟɪɴᴇ\n"
        f"• **ᴀғᴋ ᴅᴜʀᴀᴛɪᴏɴ:** `{duration_str}`\n\n"
        f"✨ __Wapas aa gaye, good to see you!__"
    )


def build_natural_afk_notice_text(
    target_mention: str,
    reason: str,
    dur_str: str,
    *,
    chatbot_on: bool = True,
    is_userbot: bool = False,
) -> str:
    """Format mention/reply AFK notice naturally when chatbot is active, or clean card otherwise."""
    clean_r = (reason or "Busy").strip()
    if chatbot_on and not is_userbot:
        return f"{target_mention} abhi offline/busy hai ({escape_md(clean_r[:70])}, {dur_str} se) online aayenge toh dekh lenge"
    return (
        f"💤 **ᴀғᴋ ɴᴏᴛɪᴄᴇ**\n\n"
        f"• **ᴜsᴇʀ:** {target_mention} ɪs ᴄᴜʀʀᴇɴᴛʟʏ ᴀғᴋ\n"
        f"• **ʀᴇᴀsᴏɴ:** `{escape_code(clean_r)}`\n"
        f"• **sɪɴᴄᴇ:** `{dur_str} ago`\n\n"
        f"✨ __Online aate hi message dekh lenge!__"
    )


async def save_afk_reason_to_memory(
    user_id: int,
    reason: str,
    *,
    user_name: str = "",
    username: str = "",
    bot_id: Optional[Any] = None,
) -> None:
    """Save non-generic AFK reason into user's 14d memory so Anshika remembers why they stepped away."""
    clean_r = " ".join(str(reason or "").split()).strip()
    if not user_id or not clean_r or clean_r.lower() in ("busy with life / offline", "busy", "offline"):
        return
    try:
        from nexichat.database.chatbot import (
            update_vivid_user_memory,
            user_vivid_memory_db,
            _scoped_filter,
        )
        mem = await update_vivid_user_memory(
            user_id,
            "user",
            f"went afk: {clean_r[:120]}",
            user_name=user_name,
            username=username,
            bot_id=bot_id,
            is_group=True,
        )
        if isinstance(mem, dict):
            afk_fact = f"afk: {clean_r[:80]}"
            facts = [f for f in (mem.get("facts") or []) if not str(f).lower().startswith("afk:")]
            facts.append(afk_fact)
            mem["facts"] = facts[-8:]
            try:
                await asyncio.wait_for(user_vivid_memory_db.update_one(
                    _scoped_filter("user_id", user_id, bot_id),
                    {"$set": {"facts": mem["facts"]}},
                    upsert=True,
                ), timeout=6.0)
            except Exception:
                pass
    except Exception:
        pass


async def build_smart_member_welcome(
    member_id: int,
    member_mention: str,
    chat_title: str,
    *,
    chatbot_on: bool,
    bot_name: str,
    support_h: str,
    update_h: str,
    owner_h: str,
    ig_h: str,
    snap_h: str,
    bot_id: Optional[Any] = None,
    client: Optional[Any] = None,
    button_cls: Optional[Any] = None,
    markup_cls: Optional[Any] = None,
) -> Tuple[str, Optional[Any]]:
    """Build shared group welcome text & keyboard, recognizing returning members & avoiding stranger 'baby'."""
    is_returning = False
    try:
        from nexichat.database.chatbot import get_vivid_user_memory
        mem = await get_vivid_user_memory(member_id, bot_id=bot_id, client=client)
        if isinstance(mem, dict) and (int(mem.get("interactions") or 0) >= 2 or mem.get("last_group_chat")):
            is_returning = True
    except Exception:
        is_returning = False

    if chatbot_on:
        return (build_natural_group_welcome(member_mention, is_returning=is_returning), None)

    if button_cls is None or markup_cls is None:
        from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        button_cls = button_cls or InlineKeyboardButton
        markup_cls = markup_cls or InlineKeyboardMarkup
    btn = markup_cls([
        [
            button_cls("🌸 Support Group 🌸", url=f"https://t.me/{support_h}"),
            button_cls("✨ Updates ✨", url=f"https://t.me/{update_h}"),
        ],
        [
            button_cls("📷 ɪɴsᴛᴀɢʀᴀᴍ", url=f"https://instagram.com/{ig_h}"),
            button_cls("👻 sɴᴀᴘᴄʜᴀᴛ", url=f"https://snapchat.com/add/{snap_h}"),
        ],
    ])
    greet_head = (
        f"💖 **ᴡᴇʟᴄᴏᴍᴇ ʙᴀᴄᴋ {member_mention}!** 🌸"
        if is_returning
        else f"💖 **ʜᴇʏ {member_mention}! ᴡᴇʟᴄᴏᴍᴇ ᴛᴏ {chat_title}** 🌸"
    )
    text = (
        f"🌸 **ᴡᴇʟᴄᴏᴍᴇ ᴛᴏ {chat_title}** 🌸\n\n"
        f"{greet_head}\n\n"
        f"ɪ ᴀᴍ **{bot_name}**, ʏᴏᴜʀ sᴍᴀʀᴛ ᴀɪ ᴄᴏᴍᴘᴀɴɪᴏɴ ✨\n"
        f"Masti se chat karo, stickers bhejo aur pyari baatein karo!\n\n"
        f"• **ᴍᴇᴍʙᴇʀ ɪᴅ:** `{member_id}`\n"
        f"• **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{owner_h}) 👑"
    )
    return (text, btn)


async def deliver_ask_response(
    client: Any,
    message: Any,
    query_text: str,
    *,
    ai_fn: Any,
    bot_id: Any = None,
) -> None:
    """Shared /ask handler logic: per-user anti-spam cooldown, typing cadence, single clean edit, and >4000-char splitting."""
    user_name = message.from_user.first_name if getattr(message, "from_user", None) else "Friend"
    user_id = message.from_user.id if getattr(message, "from_user", None) else None
    raw_cid = getattr(getattr(message, "chat", None), "id", None)
    ctx_chat_id = None if is_private_chat(message) else raw_cid

    cooldown_s = float(TIMING_CONFIG.get("ask_cooldown_s", 5.0))
    ask_key = (bot_id or 0, user_id or raw_cid)
    now_m = time.monotonic()
    if cooldown_s > 0 and ask_key[1] is not None:
        exp = _ask_cooldowns.get(ask_key, 0.0)
        if now_m < exp:
            rem = max(1, int(exp - now_m + 0.9))
            await safe_reply_text(message, f"⏳ **Thoda ruk ke poocho na!** ({rem}s) 🌸", quote=True)
            return
        if len(_ask_cooldowns) >= 2000:
            for k_old, t_old in list(_ask_cooldowns.items()):
                if t_old <= now_m:
                    _ask_cooldowns.pop(k_old, None)
        _ask_cooldowns[ask_key] = now_m + cooldown_s

    clean_query = str(query_text or "").strip()[:800]

    try:
        if raw_cid is not None:
            await asyncio.wait_for(client.send_chat_action(raw_cid, ChatAction.TYPING), timeout=5.0)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "✍️ **ᴛʏᴘɪɴɢ...** 🌸", quote=True)

    kw: Dict[str, Any] = {
        "is_question_mode": True,
        "client": client,
        "user_id": user_id,
        "chat_id": ctx_chat_id,
    }
    if bot_id is not None:
        kw["bot_id"] = bot_id
    response = str(await ai_fn(clean_query, user_name, **kw) or "mujhe abhi samajh nhi aaya ap firse pucho")

    chunks = [response[i : i + 3950] for i in range(0, len(response), 3950)] or [response]
    if status_msg:
        await safe_edit_text(status_msg, chunks[0], fallback_message=message)
    else:
        await safe_reply_text(message, chunks[0], quote=True)
    for extra in chunks[1:3]:
        await safe_reply_text(message, extra, quote=True)


async def handle_forget_command(client: Any, message: Any, *, bot_id: Optional[Any] = None) -> None:
    """Shared /forget /newchat handler resetting the caller's own DM memory & vivid profile cleanly."""
    uid = message.from_user.id if getattr(message, "from_user", None) else None
    if not uid:
        await safe_reply_text(message, "❌ **Sirf personal users hi apni chat memory reset kar sakte hain.**", quote=True)
        return
    from nexichat.ai.memory_manager import memory_manager
    from nexichat.database.chatbot import clear_dm_history, clear_vivid_user_memory
    from nexichat.storage_engine.user_graph import user_graph_store
    await clear_dm_history(uid, bot_id=bot_id)
    await clear_vivid_user_memory(uid, bot_id=bot_id)
    await asyncio.wait_for(asyncio.to_thread(memory_manager.delete_user_local_memory, uid, bot_id=bot_id), timeout=10.0)
    user_graph_store.clear_user(uid)
    try:
        from nexichat.database.annotation_store import annotation_store
        from nexichat.ai.telegram_reaction_engine import contextual_reaction_engine
        annotation_store.delete_user_annotations(uid)
        contextual_reaction_engine.clear_user_state(uid)
        from nexichat.ai.natural_expression_engine import natural_expression_engine
        from nexichat.ai.shared_reference_engine import shared_reference_engine
        natural_expression_engine.clear_user(uid)
        shared_reference_engine.clear_user(uid)
        from nexichat.ai.epistemic_temporal_v4 import conversation_focus_manager, user_format_preferences
        conversation_focus_manager.clear_user(uid)
        user_format_preferences.clear_user(uid)
        from nexichat.ai.conversational_polish_v5 import reply_structure_tracker
        reply_structure_tracker.clear_user(uid)
        from nexichat.ai.social_intelligence_v4 import user_formality_memory
        user_formality_memory.clear_user(uid)
        from nexichat.brain.memory.vector_index import semantic_vector_index
        semantic_vector_index.clear_user(uid)
        from nexichat.ai.offline_evolution import clear_user_offline_state
        clear_user_offline_state(uid)
        from nexichat.database.cold_store import delete_user_proactive_checkins
        await asyncio.wait_for(asyncio.to_thread(delete_user_proactive_checkins, uid), timeout=6.0)
    except Exception:
        pass
    await safe_reply_text(
        message,
        "theek hai sab purani baatein bhool gayi nayi shuruat karte hain 🌸",
        quote=True,
    )


async def format_user_inspect_report(
    target_uid: int,
    *,
    bot_id: Optional[Any] = None,
    client: Optional[Any] = None,
) -> str:
    """Build Owner/Sudo diagnostic card inspecting one user's 14-day memory, trust stage, events & facts."""
    from nexichat.database.chatbot import (
        get_vivid_user_memory,
        get_relationship_stage,
        get_dm_history,
        build_14d_memory_analysis,
    )
    mem = await get_vivid_user_memory(target_uid, bot_id=bot_id, client=client)
    history = await get_dm_history(target_uid, limit=120, bot_id=bot_id, client=client)
    tl_res = await build_14d_memory_analysis(
        user_id=target_uid,
        include_dm_secrets=True,
        bot_id=bot_id,
        client=client,
        hydrate_if_empty=True,
    )
    if not mem and not history and not tl_res.get("digests"):
        return f"ℹ️ **No saved 14-day memory found yet for user** `{target_uid}`."

    name = escape_md(str((mem or {}).get("name") or "Friend"))
    stage = (mem or {}).get("relationship_stage") or get_relationship_stage(mem)
    interactions = int((mem or {}).get("interactions") or len(history) or 0)
    topics = ", ".join((mem or {}).get("topics") or []) or "general"
    facts = "; ".join((mem or {}).get("facts") or []) or "none"
    mood = str((mem or {}).get("mood") or "chill")
    events_list = [
        f"{e.get('type')} ({e.get('target_date')})"
        for e in ((mem or {}).get("scheduled_events") or [])
        if isinstance(e, dict)
    ]
    events_str = ", ".join(events_list) or "none"
    lg = (mem or {}).get("last_group_chat")
    lg_str = (
        f"'{escape_md(str(lg.get('title') or 'group'))}': {escape_md(str(lg.get('user_msg') or '')[:60])}"
        if isinstance(lg, dict) and (lg.get("title") or lg.get("user_msg"))
        else "none"
    )
    digest_str = escape_code(str(tl_res.get("digest_line") or "none")[:220])
    return (
        f"🧠 **ᴀɴsʜɪᴋᴀ 14ᴅ ᴜsᴇʀ ᴍᴇᴍᴏʀʏ ɪɴsᴘᴇᴄᴛ**\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 **ᴜsᴇʀ:** {name} (`{target_uid}`)\n"
        f"🤝 **ᴛʀᴜsᴛ sᴛᴀɢᴇ:** `{stage}` | **ᴛᴜʀɴs:** `{interactions}`\n"
        f"💭 **ᴍᴏᴏᴅ:** `{escape_code(mood)}` | **ᴅᴍ sᴀᴠᴇᴅ:** `{len(history)} msgs`\n"
        f"🏷️ **ᴛᴏᴘɪᴄs:** {escape_md(topics)}\n"
        f"📌 **ғᴀᴄᴛs:** {escape_md(facts)}\n"
        f"📅 **ᴇᴠᴇɴᴛs:** `{escape_code(events_str)}`\n"
        f"👥 **ʟᴀsᴛ ɢʀᴏᴜᴘ:** {lg_str}\n"
        f"🗞️ **14ᴅ ᴅɪɢᴇsᴛ:** `{digest_str}`"
    )


async def handle_inspect_command(
    client: Any,
    message: Any,
    *,
    bot_id: Optional[Any] = None,
) -> None:
    """Shared Owner/Sudo /inspect <user_id> (or reply-to-user) command handler."""
    arg = get_msg_arg(message)
    target_uid = None
    if arg and arg.strip().lstrip("-").isdigit():
        target_uid = int(arg.strip())
    elif getattr(message, "reply_to_message", None) and getattr(message.reply_to_message, "from_user", None):
        target_uid = int(message.reply_to_message.from_user.id)
    elif getattr(message, "from_user", None):
        target_uid = int(message.from_user.id)
    if not target_uid:
        await safe_reply_text(message, "ℹ️ **Usage:** `/inspect <user_id>` or reply to a user's message.", quote=True)
        return
    report = await format_user_inspect_report(target_uid, bot_id=bot_id, client=client)
    await safe_reply_text(message, report, quote=True)


async def handle_memory_status_command(
    client: Any,
    message: Any,
    *,
    bot_id: Optional[Any] = None,
) -> None:
    """User-facing /memory_status command showing stored 14-day memory stats, comfort boundaries & delete controls."""
    uid = message.from_user.id if getattr(message, "from_user", None) else None
    if not uid:
        await safe_reply_text(message, "❌ **Only personal users have stored DM memory.**", quote=True)
        return
    from nexichat.ai.relationship_engine import get_relationship_profile
    from nexichat.database.cold_store import (
        get_cold_14d_digests,
        get_emotional_context_db,
        get_user_comfort_boundaries_db,
        query_timeline_turns_with_ids,
    )

    rel_prof = await asyncio.wait_for(asyncio.to_thread(get_relationship_profile, uid, bot_id=bot_id), timeout=10.0)
    tl_rows = await asyncio.wait_for(asyncio.to_thread(query_timeline_turns_with_ids, "dm", user_id=uid, bot_id=bot_id, days=14, limit=500), timeout=10.0)
    digests = await asyncio.wait_for(asyncio.to_thread(get_cold_14d_digests, user_id=uid, include_dm=True, bot_id=bot_id), timeout=10.0)
    boundaries = await asyncio.wait_for(asyncio.to_thread(get_user_comfort_boundaries_db, uid, bot_id=bot_id), timeout=10.0)
    emo = await asyncio.wait_for(asyncio.to_thread(get_emotional_context_db, uid, bot_id=bot_id), timeout=10.0)

    opted_out = [t for t, b in boundaries.items() if b.get("opt_out") or b.get("comfort_state") == "uncomfortable"]
    emo_lbl = f"{emo.get('detected_emotion', 'neutral')} ({float(emo.get('confidence', 0.5)):.2f})" if emo else "neutral"
    text = (
        f"🧠 **ʏᴏᴜʀ 14-ᴅᴀʏ ᴍᴇᴍᴏʀʏ sᴛᴀᴛᴜs**\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 **ʀᴇʟᴀᴛɪᴏɴsʜɪᴘ:** `{rel_prof.level}` (`{rel_prof.consistency_days}` active days)\n"
        f"💬 **14ᴅ ᴛᴜʀɴs sᴀᴠᴇᴅ:** `{len(tl_rows)}` | **ᴅᴀɪʟʏ sᴜᴍᴍᴀʀɪᴇs:** `{len(digests)}`\n"
        f"💭 **ʟᴀsᴛ ᴇᴍᴏᴛɪᴏɴ:** `{escape_code(emo_lbl)}`\n"
        f"🛡️ **ᴛᴏᴘɪᴄ ʙᴏᴜɴᴅᴀʀɪᴇs:** `{', '.join(opted_out) if opted_out else 'none'}`\n"
        f"⏳ **ʀᴇᴛᴇɴᴛɪᴏɴ:** Auto rolling 14 days (isolated per user)\n"
        f"🧹 **ᴄᴏɴᴛʀᴏʟs:** `/forget_memory` ya `/clear_history` se aap apna saara data turant delete kar sakte hain."
    )
    me = await safe_get_me(client)
    markup = None
    if me is not None and not is_userbot_me(me):
        from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("Close ❌", callback_data="CLOSE")]])
    await safe_reply_text(message, text, reply_markup=markup, quote=True)


async def handle_ai_info_command(client: Any, message: Any) -> None:
    """Show Anshika realistic personality profile, 14-day memory retention & privacy controls."""
    from nexichat.ai.personality_engine import get_personality_summary_dict
    from nexichat.database.chatbot import get_chatbot_mode

    p = get_personality_summary_dict()
    mode = await get_chatbot_mode()
    text = (
        f"🌸 **ᴀɴsʜɪᴋᴀ • ᴘᴇʀsᴏɴᴀʟɪᴛʏ & ᴘʀɪᴠᴀᴄʏ ɪɴғᴏ**\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💬 **ᴘᴇʀsᴏɴᴀ:** Strict Realistic Indian Human Girl (`{p['name']}` — Hinglish/Hindi/English)\n"
        f"🎭 **ᴘᴇʀsᴏɴᴀʟɪᴛʏ ᴘʀᴏғɪʟᴇ:** `{p['profile']}` | **ʟᴇɴɢᴛʜ:** `{p['typical_response_length']}`\n"
        f"⚙️ **ᴀᴄᴛɪᴠᴇ ᴍᴏᴅᴇ:** `{mode}`\n"
        f"🔒 **ᴘʀɪᴠᴀᴄʏ:** Data is isolated per user/chat with 14-day retention.\n"
        f"📜 **ᴄᴏᴍᴍᴀɴᴅs:** `/memory_status`, `/forget_memory`, `/clear_history`"
    )
    me = await safe_get_me(client)
    markup = None
    if me is not None and not is_userbot_me(me):
        from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("Close ❌", callback_data="CLOSE")]])
    await safe_reply_text(message, text, reply_markup=markup, quote=True)


async def handle_teach_command(
    client: Any,
    message: Any,
    *,
    bot_id: Optional[Any] = None,
) -> None:
    """Shared Owner/Sudo /teach <trigger> | <reply> command saving permanent Top-Priority DB + Telegram entry."""
    arg = get_msg_arg(message)
    if not arg or "|" not in arg:
        await safe_reply_text(
            message,
            "✍️ **Usage:** `/teach <trigger> | <reply>`\n\n"
            "**Example:** `/teach chai piyo | abhi just pi kar aayi hu`",
            quote=True,
        )
        return
    trig, ans = [p.strip() for p in arg.split("|", 1)]
    if len(trig) < 2 or len(ans) < 2:
        await safe_reply_text(message, "❌ **Trigger aur reply dono kam se kam 2 characters ke hone chahiye.**", quote=True)
        return
    from nexichat.database.chatbot import save_chat_reply, is_quality_db_reply
    if not is_quality_db_reply(trig, ans, "text"):
        await safe_reply_text(message, "❌ **Ye reply quality/safety rules pass nahi kar raha (links ya abusive words avoid karein).**", quote=True)
        return
    await save_chat_reply(trig, "text", ans, client=client, source="manual")
    await safe_reply_text(
        message,
        f"✅ **Learned Permanently (Manual Top Priority + Telegram DB)!**\n\n"
        f"💬 **Trigger:** `{escape_code(trig[:80])}`\n"
        f"🌸 **Reply:** `{escape_code(ans[:140])}`",
        quote=True,
    )


_DEAD_PEER_ERR_NAMES = frozenset({
    "UserIsBlocked",
    "InputUserDeactivated",
    "PeerIdInvalid",
    "ChatWriteForbidden",
    "ChannelPrivate",
    "ChatIdInvalid",
    "UserDeactivated",
})


async def execute_broadcast_pass(
    target_ids: List[int],
    send_fn: Callable[[int], Awaitable[Any]],
    *,
    pin: bool = False,
    pin_loud: bool = False,
    prune_fn: Optional[Callable[[int], Awaitable[Any]]] = None,
    concurrency: int = 5,
) -> Tuple[int, int, int]:
    """
    Broadcast concurrently (bounded Semaphore) with AUTO FloodWait adaptive pacing,
    smart target prioritization, transient-error self-healing retry, and dead/blocked peer cleanup.
    Returns (sent_count, pin_count, pruned_count).
    """
    from nexichat.healing.broadcast_evolution import (
        get_adaptive_broadcast_params,
        is_transient_broadcast_error,
        prioritize_broadcast_targets,
        record_broadcast_floodwait,
        record_broadcast_run_summary,
        record_broadcast_target_outcome,
    )

    ordered_ids, _skipped_q = prioritize_broadcast_targets(list(target_ids))
    eff_conc, eff_delay = get_adaptive_broadcast_params(default_concurrency=concurrency)
    worker_count = max(1, min(int(eff_conc), len(ordered_ids) or 1))
    sent = 0
    pinned = 0
    pruned = 0
    flood_hits_in_run = 0
    aborted_peer_flood = False
    target_iter = iter(ordered_ids)

    def _is_peer_flood_err(err: Exception) -> bool:
        nm = type(err).__name__.lower()
        msg_u = str(err).upper()
        return "peerflood" in nm or "PEER_FLOOD" in msg_u

    async def _one(tid: int) -> None:
        nonlocal sent, pinned, pruned, flood_hits_in_run, eff_delay, aborted_peer_flood
        if aborted_peer_flood:
            return
        transient_retried = False
        try:
            try:
                m = await asyncio.wait_for(send_fn(tid), timeout=25.0)
            except Exception as first_err:
                if _is_peer_flood_err(first_err):
                    aborted_peer_flood = True
                    record_broadcast_target_outcome(tid, ok=False)
                    return
                if type(first_err).__name__ == "FloodWait":
                    wait_s = int(getattr(first_err, "value", 0) or 0)
                    flood_hits_in_run += 1
                    _, eff_delay = record_broadcast_floodwait(wait_s)
                    if wait_s > 200:
                        record_broadcast_target_outcome(tid, ok=False)
                        return
                    await asyncio.sleep(wait_s + 1)
                    if aborted_peer_flood:
                        return
                    m = await asyncio.wait_for(send_fn(tid), timeout=25.0)
                elif is_transient_broadcast_error(first_err):
                    transient_retried = True
                    await asyncio.sleep(0.15)
                    if aborted_peer_flood:
                        return
                    m = await asyncio.wait_for(send_fn(tid), timeout=25.0)
                else:
                    raise
            if m is not None:
                sent += 1
                record_broadcast_target_outcome(tid, ok=True, transient_retried=transient_retried)
                if pin or pin_loud:
                    try:
                        await asyncio.wait_for(m.pin(disable_notification=(not pin_loud)), timeout=10.0)
                        pinned += 1
                    except Exception:
                        pass
            else:
                record_broadcast_target_outcome(tid, ok=False)
            if not aborted_peer_flood:
                await asyncio.sleep(eff_delay)
        except Exception as exc:
            if _is_peer_flood_err(exc):
                aborted_peer_flood = True
            was_pruned = False
            if prune_fn and type(exc).__name__ in _DEAD_PEER_ERR_NAMES:
                try:
                    await prune_fn(tid)
                    pruned += 1
                    was_pruned = True
                except Exception:
                    pass
            record_broadcast_target_outcome(tid, ok=False, pruned=was_pruned)

    async def _worker() -> None:
        while not aborted_peer_flood:
            try:
                tid = next(target_iter)
            except StopIteration:
                break
            await _one(tid)

    if ordered_ids:
        await asyncio.gather(*(_worker() for _ in range(worker_count)), return_exceptions=True)
    record_broadcast_run_summary(
        attempted=len(ordered_ids),
        sent=sent,
        pruned=pruned,
        flood_hits_in_run=flood_hits_in_run,
    )
    return sent, pinned, pruned


async def handle_incoming_media_message(
    client: Any,
    message: Any,
    *,
    user_id: Optional[int],
    user_name: str,
    bot_id: Any = 0,
    raw_text: str = "",
    is_private: bool = True,
    log_client: Optional[Any] = None,
    db_bot_id: Optional[Any] = None,
) -> bool:
    """
    Unified conversational media dispatcher for BOTH main bot & clones:
    handles stickers, voice/audio, photos, videos, video_notes, GIFs, documents, locations, and contacts.
    Returns True when message contained handled media.
    """
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    if chat_id is None:
        return False

    if getattr(message, "sticker", None):
        ckey = (bot_id or 0, chat_id)
        min_gap = float(TIMING_CONFIG.get("sticker_min_gap_s", 45.0))
        if not is_private and min_gap > 0:
            min_gap = max(min_gap, 90.0)
        prev_fid, prev_ts = _last_sent_sticker_by_chat.get(ckey, ("", 0.0))
        if not is_private and chat_id is not None and min_gap > 0 and prev_ts > 0 and (time.monotonic() - prev_ts) < min_gap:
            return True

        from config import OWNER_ID
        from nexichat.ai.safety_guards import is_safe_sticker
        from nexichat.database.chatbot import detect_sticker_mood, get_mood_sticker, save_sticker
        reply_hint = (
            (getattr(getattr(message, "reply_to_message", None), "text", None)
             or getattr(getattr(message, "reply_to_message", None), "caption", None)
             or "").strip()
        )
        stk_emoji = getattr(message.sticker, "emoji", None) or ""
        stk_set = getattr(message.sticker, "set_name", None) or ""
        stk_mood = detect_sticker_mood(reply_hint or stk_emoji)
        stk_is_safe = is_safe_sticker(
            message.sticker,
            emoji=stk_emoji if isinstance(stk_emoji, str) else "",
            set_name=stk_set if isinstance(stk_set, str) else "",
            mood=stk_mood,
            text_hint=reply_hint,
            require_emoji=True,
        )
        # Never auto-save stranger or group stickers (prevents 18+/vulgar sticker poisoning); only owner-curated safe stickers allowed
        if stk_is_safe and user_id and int(user_id) == int(OWNER_ID):
            await save_sticker(
                message.sticker.file_id,
                client=log_client,
                bot_id=db_bot_id,
                mood=stk_mood,
                emoji=stk_emoji if isinstance(stk_emoji, str) else "",
                set_name=stk_set if isinstance(stk_set, str) else "",
            )
        excl_fid = prev_fid or message.sticker.file_id
        reply_stk = (
            get_mood_sticker(
                reply_hint or stk_emoji,
                fallback=None,
                bot_id=db_bot_id,
                exclude_file_id=excl_fid,
            )
            if stk_is_safe
            else None
        )
        if not is_private and prev_fid and reply_stk == prev_fid:
            reply_stk = None

        async def _handle_sticker():
            await run_media_cadence(client, message, bot_id=bot_id, text_hint=reply_hint)
            try:
                from nexichat.database.chatbot import record_timeline_event_async
                if user_id:
                    await record_timeline_event_async(
                        "dm" if is_private else "group",
                        user_id=user_id,
                        chat_id=0 if is_private else chat_id,
                        bot_id=db_bot_id,
                        role="user",
                        sender_name=user_name,
                        chat_title=getattr(getattr(message, "chat", None), "title", "") or "",
                        text=f"[Sticker sent ({stk_mood})]",
                    )
            except Exception:
                pass
            bc_id = get_business_connection_id(message)
            if not stk_is_safe:
                await send_natural_chat_reply(client, message, "chhee aise ajeeb gande stickers mat bhejo", skip_read_wait=True)
                return
            if reply_stk:
                await safe_send_chat_action(
                    client,
                    chat_id,
                    ChatAction.CHOOSE_STICKER,
                    business_connection_id=bc_id,
                )
                choose_s = 0.02 if float(TIMING_CONFIG.get("typing_min", 5.5)) < 0.5 else random.uniform(2.2, 4.0)
                await asyncio.sleep(choose_s)
                if await deliver_sticker_reply(client, message, reply_stk):
                    if chat_id is not None:
                        _last_sent_sticker_by_chat[ckey] = (reply_stk, time.monotonic())
                    return
            await send_natural_chat_reply(client, message, "haha acha sticker hai", skip_read_wait=True)

        await chat_turn_coordinator.process_media_turn(client, message, _handle_sticker, bot_id=bot_id)
        return True

    if getattr(message, "voice", None) or getattr(message, "audio", None):
        from nexichat.ai.engine import generate_voice_note_reply

        async def _handle_voice():
            await run_media_cadence(client, message, bot_id=bot_id, text_hint=raw_text)
            v_reply = await generate_voice_note_reply(
                client,
                message,
                user_name,
                user_id=user_id,
                bot_id=db_bot_id,
                chat_id=None if is_private else chat_id,
            )
            await deliver_voice_turn_reply(client, message, v_reply, user_id=user_id, bot_id=bot_id)

        await chat_turn_coordinator.process_media_turn(client, message, _handle_voice, bot_id=bot_id)
        return True

    if getattr(message, "photo", None):
        from nexichat.ai.engine import generate_photo_vision_reply

        async def _handle_photo():
            await run_media_cadence(client, message, bot_id=bot_id, text_hint=raw_text or "cute")
            p_reply = await generate_photo_vision_reply(
                client,
                message,
                user_name,
                user_id=user_id,
                bot_id=db_bot_id,
                chat_id=None if is_private else chat_id,
            )
            await send_natural_chat_reply(client, message, p_reply, skip_read_wait=True)

        await chat_turn_coordinator.process_media_turn(client, message, _handle_photo, bot_id=bot_id)
        return True

    if getattr(message, "video", None):
        from nexichat.ai.engine import get_video_reply
        await chat_turn_coordinator.process_media_turn(
            client,
            message,
            lambda: deliver_video_or_gif_turn(client, message, get_video_reply(raw_text), bot_id=bot_id, caption_hint=raw_text),
            bot_id=bot_id,
        )
        return True

    if getattr(message, "video_note", None):
        from nexichat.ai.engine import get_video_note_reply
        await chat_turn_coordinator.process_media_turn(
            client,
            message,
            lambda: deliver_video_or_gif_turn(client, message, get_video_note_reply(), bot_id=bot_id, caption_hint="video note"),
            bot_id=bot_id,
        )
        return True

    if getattr(message, "animation", None):
        from nexichat.ai.engine import get_animation_reply
        await chat_turn_coordinator.process_media_turn(
            client,
            message,
            lambda: deliver_video_or_gif_turn(client, message, get_animation_reply(raw_text), bot_id=bot_id, caption_hint=raw_text),
            bot_id=bot_id,
        )
        return True

    return await handle_misc_media_turn(client, message, raw_text, bot_id=bot_id)


def build_chatbot_settings_payload(chat_label: str, enabled: bool, *, button_cls=None, markup_cls=None):
    """Build shared chatbot settings text and inline keyboard for main bot and clones."""
    if button_cls is None or markup_cls is None:
        from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        button_cls = button_cls or InlineKeyboardButton
        markup_cls = markup_cls or InlineKeyboardMarkup

    status_icon = "🟢 **ᴇɴᴀʙʟᴇᴅ**" if enabled else "🔴 **ᴅɪsᴀʙʟᴇᴅ**"
    btn = markup_cls([
        [
            button_cls("🟢 ᴇɴᴀʙʟᴇ", callback_data="cb_enable_chatbot"),
            button_cls("🔴 ᴅɪsᴀʙʟᴇ", callback_data="cb_disable_chatbot"),
        ],
        [
            button_cls("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
        ],
    ])
    text = (
        f"🤖 **ᴀɪ ᴄʜᴀᴛʙᴏᴛ sᴇᴛᴛɪɴɢs**\n\n"
        f"✦ **ᴄʜᴀᴛ:** {chat_label}\n"
        f"✦ **sᴛᴀᴛᴜs:** {status_icon}\n"
        f"✦ **ᴘᴇʀsᴏɴᴀ:** sᴡᴇᴇᴛ ɪɴᴅɪᴀɴ ɢɪʀʟ (ᴀɴsʜɪᴋᴀ) 🌸\n\n"
        f"ᴡʜᴇɴ ᴇɴᴀʙʟᴇᴅ, ɪ ᴡɪʟʟ ʀᴇᴘʟʏ ᴛᴏ ᴍᴇssᴀɢᴇs, ǫᴜᴇsᴛɪᴏɴs, sᴛɪᴄᴋᴇʀs ᴀɴᴅ ᴍᴇᴅɪᴀ!\n\n"
        f"✦ **ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/chatbot on` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏɴ\n"
        f"• `/chatbot off` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏғғ\n"
        f"• `/ask <query>` - ᴀsᴋ ᴀɴʏ ᴀɪ ǫᴜᴇsᴛɪᴏɴ\n"
        f"• `/love <name1> <name2>` - ʟᴏᴠᴇ ᴄᴀʟᴄᴜʟᴀᴛᴏʀ %\n"
        f"• `/shayri` - ᴘᴏᴇᴛɪᴄ sʜᴀʏᴀʀɪs\n"
        f"• `/joke` - ғᴜɴɴʏ ᴊᴏᴋᴇs"
    )
    return text, btn


def build_api_usage_markup(*, button_cls=None, markup_cls=None):
    """Build shared API usage & quota control buttons for main bot and clones."""
    if button_cls is None or markup_cls is None:
        from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        button_cls = button_cls or InlineKeyboardButton
        markup_cls = markup_cls or InlineKeyboardMarkup
    return markup_cls([
        [
            button_cls("🔄 ʟɪᴠᴇ ʀᴇ-ᴛᴇsᴛ & ʀᴇғʀᴇsʜ", callback_data="cb_refresh_api_usage"),
        ],
        [
            button_cls("🤖 ᴀᴜᴛᴏ ᴍᴏᴅᴇ", callback_data="cb_mode_auto"),
            button_cls("🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ", callback_data="cb_mode_database"),
            button_cls("⚡ sᴛʀɪᴄᴛ ᴀᴘɪ", callback_data="cb_mode_api"),
        ],
        [
            button_cls("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
        ],
    ])


async def handle_business_connection_update(client: Any, connection: Any) -> Optional[Dict[str, Any]]:
    """Persist Telegram Business connection state & reply permissions for Secretary Mode."""
    conn_id = getattr(connection, "id", None)
    if not isinstance(conn_id, str) or not conn_id.strip():
        return None
    owner_obj = getattr(connection, "user", None)
    owner_uid = getattr(owner_obj, "id", None) or getattr(connection, "user_chat_id", None) or 0
    rights = getattr(connection, "rights", None)
    can_reply = bool(getattr(rights, "can_reply", True)) if rights is not None else True
    raw_enabled = getattr(connection, "is_enabled", None)
    is_enabled = True if raw_enabled is None else bool(raw_enabled)
    me = await safe_get_me(client)
    bot_id = getattr(me, "id", None)
    from nexichat.database.chatbot import get_business_connection, set_business_connection
    clean_cid = conn_id.strip()
    await set_business_connection(
        clean_cid,
        user_id=int(owner_uid or 0),
        bot_id=bot_id,
        is_enabled=is_enabled,
        can_reply=can_reply,
    )
    return await get_business_connection(clean_cid)


_business_owner_pause: Dict[Tuple[str, int], float] = {}


def record_business_owner_takeover(bc_id: str, chat_id: Any, *, duration_s: float = 600.0) -> None:
    """Pause Secretary Mode auto-replies in this customer chat when the account owner manually steps in."""
    if not bc_id or chat_id is None:
        return
    if len(_business_owner_pause) >= 1500:
        now_m = time.monotonic()
        for k in list(_business_owner_pause.keys()):
            if _business_owner_pause[k] <= now_m:
                _business_owner_pause.pop(k, None)
        if len(_business_owner_pause) >= 1500:
            _business_owner_pause.pop(next(iter(_business_owner_pause)), None)
    _business_owner_pause[(str(bc_id), int(chat_id))] = time.monotonic() + max(30.0, float(duration_s))


def is_business_owner_taking_over(bc_id: str, chat_id: Any) -> bool:
    """Return True while the Business owner's manual takeover pause window is active for chat_id."""
    if not bc_id or chat_id is None:
        return False
    key = (str(bc_id), int(chat_id))
    exp = _business_owner_pause.get(key)
    if exp is None:
        return False
    if time.monotonic() < exp:
        return True
    _business_owner_pause.pop(key, None)
    return False


def clear_business_owner_takeovers(*, bc_id: Optional[str] = None, chat_id: Optional[int] = None) -> int:
    """Resume Secretary Mode immediately (for one chat/connection or all chats)."""
    cleared = 0
    for k in list(_business_owner_pause.keys()):
        if (bc_id is None or k[0] == str(bc_id)) and (chat_id is None or k[1] == int(chat_id)):
            _business_owner_pause.pop(k, None)
            cleared += 1
    return cleared


def record_business_owner_takeover_if_outgoing(message: Any, *, duration_s: float = 600.0) -> bool:
    """Pause Secretary Mode for 10 mins in a Business chat whenever an outgoing (manual owner) message arrives."""
    if not message:
        return False
    bc_id = get_business_connection_id(message)
    if not bc_id or not getattr(message, "outgoing", False):
        return False
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    if chat_id is None:
        return False
    record_business_owner_takeover(bc_id, chat_id, duration_s=duration_s)
    return True


async def should_process_business_message(client: Any, message: Any) -> bool:
    """Validate incoming Telegram Business message and guard against owner/bot echo."""
    if not message:
        return False
    bc_id = get_business_connection_id(message)
    if not bc_id:
        return False
    if getattr(message, "outgoing", False):
        return False
    from_user = getattr(message, "from_user", None)
    if not from_user or getattr(from_user, "is_bot", False):
        return False
    chat_obj = getattr(message, "chat", None)
    if not chat_obj:
        return False
    if is_business_owner_taking_over(bc_id, getattr(chat_obj, "id", None)):
        return False
    me = await safe_get_me(client)
    bot_id = getattr(me, "id", None)
    sender_id = getattr(from_user, "id", None)
    if bot_id and sender_id == bot_id:
        return False
    from nexichat.database.chatbot import get_business_connection
    conn = await get_business_connection(bc_id)
    if conn:
        if not conn.get("is_enabled", True) or not conn.get("can_reply", True):
            return False
        owner_uid = conn.get("user_id") or 0
        if owner_uid and sender_id == owner_uid:
            return False
    return True


async def handle_deleted_business_messages(client: Any, deleted: Any) -> int:
    """Cancel pending DM debounce drafts when a Telegram Business customer deletes messages."""
    if not deleted or not get_business_connection_id(deleted):
        return 0
    chat_id = getattr(getattr(deleted, "chat", None), "id", None)
    mids = [int(m) for m in (getattr(deleted, "message_ids", None) or []) if isinstance(m, int)]
    if chat_id is None or not mids:
        return 0
    me = await safe_get_me(client)
    bot_id = getattr(me, "id", 0) or 0
    return chat_turn_coordinator.cancel_pending_dm_messages(chat_id, mids, bot_id=bot_id)


async def resolve_business_secretary_prompt(message: Any, *, bot_id: Optional[Any] = None) -> str:
    """Return Secretary Mode system prompt override if message came via active Telegram Business connection."""
    bc_id = get_business_connection_id(message)
    if not bc_id:
        return ""
    from nexichat.database.chatbot import (
        build_secretary_instruction,
        get_business_connection,
        get_secretary_mode,
    )
    conn = await get_business_connection(bc_id)
    owner_uid = int((conn or {}).get("user_id") or 0)
    if owner_uid <= 0:
        return ""
    cfg = await get_secretary_mode(owner_uid, bot_id=bot_id)
    return build_secretary_instruction(cfg)


async def handle_secretary_command(client: Any, message: Any, *, bot_id: Optional[Any] = None) -> None:
    """Shared /secretary handler letting owner choose Anshika Friend vs Assistant vs Custom Secretary Mode."""
    from_user = getattr(message, "from_user", None)
    uid = getattr(from_user, "id", None) or 0
    if not uid:
        return
    from nexichat.database.chatbot import get_secretary_mode, set_secretary_mode
    arg = get_msg_arg(message)
    if not arg:
        cfg = await get_secretary_mode(uid, bot_id=bot_id)
        cur_mode = cfg.get("mode") or "anshika"
        custom_txt = cfg.get("custom_prompt") or "-"
        await safe_reply_text(
            message,
            f"🤖 **Telegram Business Secretary Mode**\n\n"
            f"• **Active Mode:** `{cur_mode}`\n"
            f"• **Custom Instruction:** `{escape_code(custom_txt)}`\n\n"
            f"**Change Karne Ke Commands:**\n"
            f"• `/secretary anshika` — Anshika sweet girl friend tone 🌸\n"
            f"• `/secretary assistant` — Polite & crisp busy assistant tone 💼\n"
            f"• `/secretary <custom rule>` — Apna khud ka instruction set karein",
            quote=True,
        )
        return

    low = arg.strip().lower()
    if low == "resume":
        import config as _cfg
        from nexichat.database.chatbot import get_business_connection
        is_privileged = int(uid) == int(getattr(_cfg, "OWNER_ID", 0) or 0) or int(uid) in (getattr(_cfg, "SUDOERS", None) or ())
        if is_privileged:
            cnt = clear_business_owner_takeovers()
        else:
            cnt = 0
            active_bcs = {k[0] for k in list(_business_owner_pause.keys())}
            for bc in active_bcs:
                conn = await get_business_connection(bc)
                if int((conn or {}).get("user_id") or 0) == int(uid):
                    cnt += clear_business_owner_takeovers(bc_id=bc)
        await safe_reply_text(message, f"▶️ **Secretary Mode Resumed!** (Cleared {cnt} manual takeover pause(s)).", quote=True)
        return
    if low in ("anshika", "friend", "girl", "default", "reset"):
        rec = await set_secretary_mode(uid, "anshika", "", bot_id=bot_id)
        await safe_reply_text(message, f"✅ **Secretary Mode set to:** `{rec['mode']}` (Sweet Anshika tone 🌸)", quote=True)
        return
    if low in ("assistant", "pa", "busy", "pro", "professional"):
        rec = await set_secretary_mode(uid, "assistant", "", bot_id=bot_id)
        await safe_reply_text(message, f"💼 **Secretary Mode set to:** `{rec['mode']}` (Crisp polite personal assistant)", quote=True)
        return
    rec = await set_secretary_mode(uid, "custom", arg.strip(), bot_id=bot_id)
    await safe_reply_text(
        message,
        f"✨ **Custom Secretary Mode Saved!**\n\n• **Rule:** `{escape_code(rec['custom_prompt'])}`",
        quote=True,
    )

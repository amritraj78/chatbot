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
    log_gate_reject,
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
    "typo_edit_prob": 0.0,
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
_seen_chatbot_albums: Dict[Tuple[Any, Any, str], float] = _reg_cache(BoundedDict(max_size=500))
_RE_FIGHT_CUES = re.compile(
    r"\b(?:shut up|bakwas|nikal|pagal|chup|aukat|ladai|fight|marunga|maarunga|maro|block|report|drama|fake|scam|bhaad|bhad|jhooth|jhoot)\b",
    re.IGNORECASE,
)
_global_send_locks = _LoopLockRegistry(max_per_loop=500)


def _acquire_global_send_lock(bscope: Any):
    if hasattr(_global_send_locks, "acquire"):
        return _global_send_locks.acquire(bscope)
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
    events = [ts for ts in _group_fight_events.get(gkey, []) if (now - ts) <= 120.0]
    events.append(now)
    _group_fight_events[gkey] = events[-8:]
    if len(events) >= 2:
        _group_heated_until[gkey] = max(_group_heated_until.get(gkey, 0.0), now + 180.0)
        return True
    return is_group_heated(bscope, chat_id)


# W4-4 + F4: Crisis dedup stamped ONLY AFTER delivery; distinct message_ids are NEVER suppressed
_last_crisis_reply_ts: Dict[Tuple[Any, int, int], float] = _reg_cache(_BoundedDict(max_size=1000))
_last_crisis_msg_ids: Dict[Tuple[Any, int, int, int], float] = _reg_cache(_BoundedDict(max_size=2000))


def is_crisis_reply_deduped(
    bot_id: Any,
    chat_id: int,
    user_id: int,
    *,
    window_s: float = 120.0,
    message_id: Optional[int] = None,
) -> bool:
    """Return True ONLY if an exact duplicate crisis message was already DELIVERED within window_s (W4-4/F4).

    When `message_id` is positive, dedup strictly by (bot, chat, user, message_id) so distinct repeat
    crisis messages ALWAYS receive an immediate 14416 helpline reply.
    """
    bscope = bot_id or 0
    cid = int(chat_id or 0)
    uid = int(user_id or 0)
    if message_id is not None and int(message_id or 0) > 0:
        prev = _last_crisis_msg_ids.get((bscope, cid, uid, int(message_id)))
        if prev is None:
            return False
        return (time.monotonic() - prev) < float(window_s)
    key = (bscope, cid, uid)
    prev = _last_crisis_reply_ts.get(key)
    if prev is None:
        return False
    return (time.monotonic() - prev) < float(window_s)


def record_crisis_reply_delivered(
    bot_id: Any,
    chat_id: int,
    user_id: int,
    *,
    message_id: Optional[int] = None,
) -> None:
    """Stamp delivered crisis reply per (bot, chat, user[, message_id]) AND update _last_group_reply_ts (W4-4/F4)."""
    bscope = bot_id or 0
    cid = int(chat_id or 0)
    uid = int(user_id or 0)
    now = time.monotonic()
    _last_crisis_reply_ts[(bscope, cid, uid)] = now
    if message_id is not None and int(message_id or 0) > 0:
        _last_crisis_msg_ids[(bscope, cid, uid, int(message_id))] = now
    if cid:
        _last_group_reply_ts[(bscope, cid)] = now
        if uid:
            _last_group_reply_uid[(bscope, cid)] = (uid, now)


async def claim_crisis_delivery(
    bot_id: Any,
    chat_id: int,
    user_id: int,
    *,
    message_id: Optional[int] = None,
    window_s: float = 120.0,
) -> bool:
    """Atomically claim crisis delivery across instances (MongoDB when live, else RAM) to prevent duplicates."""
    bscope = bot_id or 0
    cid = int(chat_id or 0)
    uid = int(user_id or 0)
    if window_s > 0 and is_crisis_reply_deduped(bscope, cid, uid, window_s=window_s, message_id=message_id):
        return False
    if message_id is not None and int(message_id or 0) > 0:
        claim_id = f"crisis:{bscope}:{cid}:{uid}:m{int(message_id)}"
    else:
        bucket = int(time.time() // max(10.0, float(window_s or 120.0)))
        claim_id = f"crisis:{bscope}:{cid}:{uid}:b{bucket}"
    try:
        import nexichat as _nx
        from nexichat.storage_engine.shard_router import mongo_shard_router as _msr

        mongo_db = _msr.get_coordination_async_db() or getattr(_nx, "db", None)
        if mongo_db is not None and "inmemory" not in type(mongo_db).__name__.lower():
            coll = mongo_db["crisis_delivery_claims"]
            now_ts = time.time()
            if hasattr(coll, "find_one_and_update"):
                res = coll.find_one_and_update(
                    {"_id": claim_id, "expires_at": {"$lte": now_ts}},
                    {"$set": {"claimed_at": now_ts, "expires_at": now_ts + max(30.0, float(window_s or 120.0))}},
                    upsert=True,
                    return_document=True,
                )
                if inspect.isawaitable(res):
                    await asyncio.wait_for(res, timeout=2.5)
    except Exception as _ce:
        err_low = str(_ce).lower()
        if "duplicate" in err_low or "e11000" in err_low:
            return False
    return True


async def release_crisis_delivery_claim(
    bot_id: Any,
    chat_id: int,
    user_id: int,
    *,
    message_id: Optional[int] = None,
    window_s: float = 120.0,
) -> None:
    """Release crisis delivery claim immediately if send failed so standby/peer can deliver 14416 within seconds."""
    bscope = bot_id or 0
    cid = int(chat_id or 0)
    uid = int(user_id or 0)
    if message_id is not None and int(message_id or 0) > 0:
        claim_id = f"crisis:{bscope}:{cid}:{uid}:m{int(message_id)}"
    else:
        bucket = int(time.time() // max(10.0, float(window_s or 120.0)))
        claim_id = f"crisis:{bscope}:{cid}:{uid}:b{bucket}"
    try:
        import nexichat as _nx
        from nexichat.storage_engine.shard_router import mongo_shard_router as _msr

        mongo_db = _msr.get_coordination_async_db() or getattr(_nx, "db", None)
        if mongo_db is not None and "inmemory" not in type(mongo_db).__name__.lower():
            coll = mongo_db["crisis_delivery_claims"]
            if hasattr(coll, "delete_one"):
                res = coll.delete_one({"_id": claim_id})
                if inspect.isawaitable(res):
                    await asyncio.wait_for(res, timeout=2.0)
    except Exception:
        pass


async def send_immediate_crisis_reply(
    client: Any,
    message: Any,
    trigger_text: str,
    *,
    bot_id: Any = 0,
    is_private: bool = True,
    dedup_window_s: float = 120.0,
    user_id: Any = None,
) -> bool:
    """Deliver byte-identical canonical crisis reply immediately (zero delay/split), never suppressed by leader gate and never duplicated (W4-3/W4-4/F4)."""
    from nexichat.ai.safety_guards import get_crisis_support_reply, detect_crisis_language
    chat_id = int(getattr(getattr(message, "chat", None), "id", 0) or 0)
    user_id = int(user_id) if user_id is not None else int(getattr(getattr(message, "from_user", None), "id", 0) or 0)
    _raw_mid = getattr(message, "id", None)
    _msg_id = int(_raw_mid) if isinstance(_raw_mid, int) and not isinstance(_raw_mid, bool) and _raw_mid > 0 else None
    if dedup_window_s > 0:
        claimed = await claim_crisis_delivery(
            bot_id, chat_id, user_id, message_id=_msg_id, window_s=dedup_window_s
        )
        if not claimed:
            return False
    crisis_reply = get_crisis_support_reply(detect_crisis_language(trigger_text))
    sent_ok = False
    try:
        if is_private and chat_id and client is not None:
            from nexichat.utils.tg_compat import get_business_connection_id
            bc_id = get_business_connection_id(message)
            skw: Dict[str, Any] = {"silent_errors": True, "allow_standby": True}
            if bc_id:
                skw["business_connection_id"] = bc_id
            res = await safe_send_message(client, chat_id, crisis_reply, **skw)
            sent_ok = bool(res)
            if not sent_ok:
                res2 = await safe_reply_text(message, crisis_reply, quote=False, allow_standby=True)
                sent_ok = bool(res2)
        else:
            res = await safe_reply_text(message, crisis_reply, quote=True, allow_standby=True)
            sent_ok = bool(res)
    except Exception:
        sent_ok = False
    if sent_ok:
        record_crisis_reply_delivered(bot_id, chat_id, user_id, message_id=_msg_id)
    elif dedup_window_s > 0:
        await release_crisis_delivery_claim(bot_id, chat_id, user_id, message_id=_msg_id, window_s=dedup_window_s)
    return sent_ok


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
    if text:
        from nexichat.ai.safety_guards import detect_self_harm_crisis
        if detect_self_harm_crisis(text):
            # W4-4: Dedup ONLY after a delivered crisis reply for this (bot, chat, user); first crisis always passes
            if is_crisis_reply_deduped(bscope, chat_id, int(user_id or 0)):
                return False
            return True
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
            # N3-21: Do NOT fall back to whole-chat read_fn(chat_id) when targeted max_id failed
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
            logger.warning("mark_as_read failed for chat %s: %s", chat_id, last_err)
        return False
    except Exception as e:
        logger.warning("mark_as_read failed for chat %s: %s", chat_id, e)
        return False


async def run_typing_indicator(
    client: Any,
    chat_id: Any,
    duration_s: float,
    *,
    business_connection_id: Optional[str] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    log_ctx: Optional[Dict[str, Any]] = None,
) -> bool:
    """
    Emit periodic TYPING chat actions across duration_s with a realistic mid-thought pause
    on longer replies (>= 4.0s) so typing looks genuinely human.
    Checks cancel_check() before each TYPING pulse and in short sleep slices so STOP/FORGET
    aborts typing immediately. Returns True if completed, False if cancelled.
    """
    remaining = max(0.0, float(duration_s))
    pause_done = False
    pause_len = float(TIMING_CONFIG.get("typing_pause_s", 1.1))
    initial_total = remaining

    def _cancelled() -> bool:
        try:
            from nexichat.utils.tg_compat import is_instance_leader_for_reply
            if not is_instance_leader_for_reply():
                return True
        except Exception:
            pass
        if cancel_check is None:
            return False
        try:
            if cancel_check():
                if log_ctx:
                    from nexichat.ai.stop_forget_guard import log_stop_forget_event
                    log_stop_forget_event(
                        "typing_cancelled_by_stop",
                        bot_id=log_ctx.get("bot_id", 0),
                        chat_id=log_ctx.get("chat_id", chat_id),
                        user_id=log_ctx.get("user_id", 0),
                        reason="typing_aborted",
                    )
                return True
        except Exception:
            pass
        return False

    async def _sleep_cancelable(dur: float) -> bool:
        left = max(0.0, float(dur))
        while left > 0.0:
            if _cancelled():
                return False
            step = min(0.15, left) if cancel_check is not None else min(0.25, left)
            await asyncio.sleep(step)
            left -= step
        return not _cancelled()

    _refresh_interval_s = 3.8  # Strictly below Telegram's ~5s TYPING expiry (3-4s window, zero flicker)
    while remaining > 0.0:
        if _cancelled():
            return False
        await safe_send_chat_action(
            client,
            chat_id,
            ChatAction.TYPING,
            business_connection_id=business_connection_id,
        )
        pause_s = min(pause_len, 1.5) if pause_len > 0.0 else 0.0
        do_pause = (
            not pause_done
            and initial_total >= 4.0
            and pause_s > 0.0
            and (remaining - max(0.5, _refresh_interval_s - pause_s)) >= 1.5
        )
        if do_pause:
            # Keep chunk + human pause <= _refresh_interval_s so TYPING never expires mid-pause
            chunk = min(max(0.5, _refresh_interval_s - pause_s), remaining)
        else:
            chunk = min(_refresh_interval_s, remaining)
        if not await _sleep_cancelable(chunk):
            return False
        remaining -= chunk
        if do_pause:
            pause_done = True
            if not await _sleep_cancelable(pause_s):
                return False
    return True


def split_human_bubbles(response_text: str) -> List[str]:
    """Split 'part1 || part2' into short casual texting bubbles, or semantically chunk long walls of text."""
    raw = str(response_text or "").strip()
    if not raw:
        return []
    from nexichat.ai.safety_guards import is_canonical_crisis_reply
    if is_canonical_crisis_reply(raw):
        return [raw]
    if "||" not in raw:
        if len(raw) > 220:
            try:
                from nexichat.ai.master_config import get_master_config
                from nexichat.ai.reply_chunker import chunk_natural_reply
                rg = get_master_config().get("reply_generation", {})
                if rg.get("allow_semantic_splitting", True):
                    return chunk_natural_reply(raw, max_chunks=max(1, min(3, int(rg.get("max_response_chunks", 3) or 3))))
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
    candidates = []
    for idx, w in enumerate(words):
        if len(w) >= 5 and len(w) <= 10 and w.isascii() and w.isalpha() and w.islower():
            swap_positions = [i for i in range(1, len(w) - 2) if w[i] != w[i + 1]]
            if swap_positions:
                candidates.append((idx, w, swap_positions))
    if not candidates:
        return None
    import zlib
    seed = zlib.crc32(raw.encode("utf-8"))
    idx, w, swap_positions = candidates[seed % len(candidates)]
    i = swap_positions[(seed >> 8) % len(swap_positions)]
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
            emoji = "👍"
        elif "🔥" in stripped:
            emoji = "🔥"
        else:
            emoji = random.choice(["👍", "👌"])
        if not await _reaction_allowed_by_policy(message, stripped, bot_id=bot_id, is_group=False):
            return False
        _da_bid = int(bot_id or 0)
        _da_uid = int(getattr(getattr(message, "from_user", None), "id", 0) or getattr(getattr(message, "chat", None), "id", 0) or 0)
        _da_now = time.time()
        _da_cre = None
        try:
            from nexichat.ai.telegram_reaction_engine import contextual_reaction_engine as _da_cre
            if _da_uid and _da_cre.manager.check_rate_limit(_da_uid, _da_now, _da_cre.policy, bot_id=_da_bid):
                return False
        except Exception:
            _da_cre = None
        await client.send_reaction(message.chat.id, message.id, emoji)
        if _da_cre is not None and _da_uid:
            try:
                _da_cre.manager.record_sent(
                    user_id=_da_uid,
                    chat_id=int(getattr(getattr(message, "chat", None), "id", 0) or 0),
                    message_id=int(getattr(message, "id", 0) or 0),
                    emoji=emoji,
                    now=_da_now,
                    window_seconds=float(_da_cre.policy.get("window_seconds", 300.0)),
                    bot_id=_da_bid,
                )
            except Exception:
                pass
        await _record_dead_ack_memory(message, stripped, emoji, bot_id=bot_id)
        return True
    except Exception:
        return False


_BOT_SAFE_REACTION_EMOJIS = {
    "👍", "😂", "🔥", "🎉", "👏", "🤩", "🥺", "🤯", "👀", "🤔", "😁",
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
    # 3. Friendly Compliment / Kindness (strictly platonic — no heart/kiss/blush pools)
    elif re.search(r"\b(sweet|dil\s+se|aww+|nice|kind)\b", low):
        pool = ["😊", "👍", "✨"] if is_userbot else ["👍", "🤩"]
        picked = random.choice(pool)
        prob = 0.55
    # 4. Comedy / Mazak / Laugh
    elif re.search(r"\b(haha+|hehe+|lol+|lmao|mazak|funny)\b|😂|🤣", low):
        pool = ["😂", "🤣", "😭"] if is_userbot else ["😂", "😁"]
        picked = random.choice(pool)
        prob = 0.65
    # 5. Morning Wish vs Sleep / Good Night
    elif re.search(r"\b(good\s+morning|gm)\b", low):
        pool = ["☀️", "😊", "✨"] if is_userbot else ["👍", "🤩"]
        picked = random.choice(pool)
        prob = 0.55
    elif re.search(r"\b(good\s+night|gn|so\s+jao|sone\s+ja|sweet\s+dreams)\b", low):
        pool = ["🌙", "😴", "✨"] if is_userbot else ["👍", "🤩"]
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
    # 0. F3: Zero reactions on stop/forget messages and during active stop cooldown (DM + group, both trees)
    try:
        from nexichat.ai.stop_forget_guard import (
            detect_stop_forget_intent,
            is_user_stop_cooldown_active,
            log_stop_forget_event,
        )
        _sf_cid = int(chat_id or 0)
        _sf_uid = int(user_id or 0)
        _sf_bid = int(bot_id or 0)
        if _sf_uid > 0:
            if is_user_stop_cooldown_active(_sf_bid, _sf_cid, _sf_uid) or (
                _sf_bid != 0 and is_user_stop_cooldown_active(0, _sf_cid, _sf_uid)
            ):
                log_stop_forget_event(
                    "reaction_skipped_cooldown",
                    bot_id=_sf_bid,
                    chat_id=_sf_cid,
                    user_id=_sf_uid,
                    reason="stop_cooldown_active",
                )
                return False
            _sf_intent = detect_stop_forget_intent(str(text or ""), is_group=False, is_addressed=True)
            if _sf_intent["stop"] or _sf_intent["forget"]:
                log_stop_forget_event(
                    "reaction_skipped_stop_forget",
                    bot_id=_sf_bid,
                    chat_id=_sf_cid,
                    user_id=_sf_uid,
                    reason=_sf_intent["reason"] or "stop_forget_message",
                )
                return False
    except Exception as _sfe:
        logger.debug("Stop/forget reaction policy check failed closed: %s", _sfe)
        return False
    # 1. Global / per-env REACTIONS_ENABLED + user opt-out via reaction_policy (A3/N3-6: fail closed)
    try:
        from nexichat.ai.reaction_policy import load_reaction_policy
        from nexichat.ai.reaction_manager import detect_reaction_preference_change
        from nexichat.ai.telegram_reaction_engine import contextual_reaction_engine
        rcfg = load_reaction_policy()
        if not rcfg.get("enabled", True):
            return False
        if user_id is not None:
            pref_change = detect_reaction_preference_change(str(text or ""))
            _rx_bid = int(bot_id or 0)
            if pref_change is False:
                await asyncio.wait_for(asyncio.to_thread(contextual_reaction_engine.set_user_reactions_enabled, int(user_id), False, bot_id=_rx_bid), timeout=5.0)
                return False
            elif pref_change is True:
                await asyncio.wait_for(asyncio.to_thread(contextual_reaction_engine.set_user_reactions_enabled, int(user_id), True, bot_id=_rx_bid), timeout=5.0)
            if not contextual_reaction_engine.is_user_reactions_enabled(int(user_id), bot_id=_rx_bid):
                return False
        # Sensitive emotion / crisis / anger / grief / serious / opt-out check (A3)
        low = str(text or "").lower()
        from nexichat.ai.safety_guards import detect_self_harm_crisis
        if detect_self_harm_crisis(str(text or "")) or any(w in low for w in ("suicide", "kill myself", "marna", "marne ka man", "died", "death", "funeral", "hospital", "emergency", "depressed", "crying", "rona aa raha", "breakup", "heartbroken", "stop reacting", "dont react", "don't react", "no reactions")):
            return False
    except Exception as _re:
        logger.debug("Reaction policy check failed closed: %s", _re)
        return False
    # 2. Per-chat /reactions off toggle in database (fail closed on DB error)
    if chat_id is not None:
        try:
            from nexichat.database.reactions import is_reactions_enabled
            try:
                enabled = is_reactions_enabled(chat_id, bot_id=bot_id)
            except TypeError:
                enabled = is_reactions_enabled(chat_id)
            if inspect.isawaitable(enabled):
                enabled = await asyncio.wait_for(enabled, timeout=2.0)
            if enabled is False:
                return False
        except Exception as _de:
            logger.debug("Reaction DB toggle check failed closed: %s", _de)
            return False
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

    # R3-5: Unified per-user reaction budget shared with contextual_reaction_engine
    uid_rx = getattr(getattr(message, "from_user", None), "id", None) or chat_id or 0
    now_wall = time.time()
    _cre = None
    try:
        from nexichat.ai.telegram_reaction_engine import contextual_reaction_engine as _cre
        if uid_rx and _cre.manager.check_rate_limit(int(uid_rx), now_wall, _cre.policy, bot_id=int(bot_id or 0)):
            return None
    except Exception:
        _cre = None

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
        if _cre is not None and uid_rx:
            try:
                _cre.manager.record_sent(
                    user_id=int(uid_rx),
                    chat_id=int(chat_id or 0),
                    message_id=int(getattr(message, "id", 0) or 0),
                    emoji=emoji,
                    now=now_wall,
                    window_seconds=float(_cre.policy.get("window_seconds", 300.0)),
                    bot_id=int(bot_id or 0),
                )
            except Exception:
                pass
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
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Any:
    """Send unquoted messages in Private DM (supporting situational quote-tagging & rare self-edited typos) and single quoted replies in Groups."""
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    bc_id = get_business_connection_id(message)
    _rep_bid = getattr(getattr(client, "me", None), "id", None) or 0
    _rep_uid = getattr(getattr(message, "from_user", None), "id", None) or chat_id
    from nexichat.ai.safety_guards import is_canonical_crisis_reply as _is_crisis_rep
    _is_crisis = _is_crisis_rep(response_text)
    if _is_crisis:
        allow_typo_edit = False
    _should_record_sent = bool(chat_id is not None and response_text and float(TIMING_CONFIG.get("typing_min", 5.5)) >= 0.5)
    if _should_record_sent and not _is_crisis:
        response_text = diversify_if_repeated_reply(_rep_bid, chat_id, _rep_uid, response_text)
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
        def _bubble_cancelled() -> bool:
            if _is_crisis:
                return False
            if cancel_check is not None:
                try:
                    if cancel_check():
                        return True
                except Exception:
                    pass
            if _rep_uid:
                try:
                    from nexichat.ai.stop_forget_guard import is_user_stop_cooldown_active
                    if is_user_stop_cooldown_active(_dm_bot_id or _rep_bid, chat_id, _rep_uid):
                        return True
                except Exception:
                    pass
            return False

        last_sent = None
        confirmed_sent = None
        for idx, bubble in enumerate(bubbles):
            if _bubble_cancelled():
                break
            if idx > 0:
                gap = random.uniform(TIMING_CONFIG["bubble_gap_min"], TIMING_CONFIG["bubble_gap_max"])
                _gap_ok = await run_typing_indicator(
                    client,
                    chat_id,
                    gap,
                    business_connection_id=bc_id,
                    cancel_check=_bubble_cancelled,
                    log_ctx={"bot_id": _dm_bot_id or _rep_bid, "chat_id": chat_id, "user_id": _rep_uid},
                )
                if not _gap_ok or _bubble_cancelled():
                    break
            send_txt = typo_str if (idx == 0 and typo_str) else bubble
            should_quote = (
                idx == 0
                and isinstance(selective_quote_id, int)
                and selective_quote_id > 0
                and (len(bubbles) >= 2 or allow_single_bubble_quote)
            )
            qid = selective_quote_id if should_quote else None
            sent_bubble = await safe_send_message(
                client,
                chat_id,
                send_txt,
                reply_to_message_id=qid,
                business_connection_id=bc_id,
                silent_errors=True,
            )
            if sent_bubble is not None:
                confirmed_sent = sent_bubble
                last_sent = sent_bubble
                if _dm_bot_id is not None:
                    try:
                        from nexichat.healing.userbot_shield import userbot_shield
                        from nexichat.ai.human_realism import mark_bot_sent_dm
                        userbot_shield.mark_bot_sent(_dm_bot_id, chat_id, send_txt)
                        mark_bot_sent_dm(_dm_bot_id, chat_id, send_txt)
                        # U3-12: Do NOT pre-mark corrected text before edit succeeds; reconcile after edit
                        userbot_shield.mark_bot_sent_msg_id(_dm_bot_id, chat_id, getattr(sent_bubble, "id", None))
                    except Exception:
                        logger.debug("Post-delivery DM tracking notice", exc_info=True)
        last_sent = confirmed_sent

        final_visible_text = response_text
        if typo_str and last_sent is not None:
            sent_mid = getattr(last_sent, "id", None)
            edit_succeeded = False
            if isinstance(sent_mid, int) and sent_mid > 0:
                await asyncio.sleep(float(TIMING_CONFIG.get("typo_edit_delay_s", 1.2)))
                edited_ok = await safe_edit_message_by_id(
                    client,
                    chat_id,
                    sent_mid,
                    bubbles[0],
                    business_connection_id=bc_id,
                )
                if edited_ok:
                    edit_succeeded = True
                elif hasattr(last_sent, "edit_text"):
                    try:
                        res = last_sent.edit_text(bubbles[0])
                        if inspect.isawaitable(res):
                            res = await res
                        edit_succeeded = bool(res is not False)
                    except Exception:
                        edit_succeeded = False
            if edit_succeeded:
                if _dm_bot_id is not None:
                    try:
                        from nexichat.healing.userbot_shield import userbot_shield
                        from nexichat.ai.human_realism import mark_bot_sent_dm
                        userbot_shield.mark_bot_sent(_dm_bot_id, chat_id, bubbles[0])
                        mark_bot_sent_dm(_dm_bot_id, chat_id, bubbles[0])
                    except Exception:
                        pass
            else:
                final_visible_text = typo_str
        if last_sent is not None:
            try:
                last_sent._delivered_text = final_visible_text
            except Exception:
                pass
            if _should_record_sent and not _is_crisis:
                record_sent_reply(_dm_bot_id or _rep_bid, chat_id, _rep_uid, final_visible_text)
            if getattr(last_sent, "id", None):
                _CONFIRMED_DELIVERIES.append((_dm_bot_id or _rep_bid, chat_id, int(getattr(last_sent, "id", 0) or 0), time.monotonic()))
        return last_sent

    combined = response_text.replace("||", " ").strip()
    combined = " ".join(combined.split())
    grp_sent = await safe_reply_text(message, combined, quote=True, silent_errors=True)
    if grp_sent is not None:
        if _should_record_sent:
            record_sent_reply(_rep_bid, chat_id, _rep_uid, response_text)
        if getattr(grp_sent, "id", None):
            _CONFIRMED_DELIVERIES.append((_rep_bid, chat_id, int(getattr(grp_sent, "id", 0) or 0), time.monotonic()))
    return grp_sent


_CONFIRMED_DELIVERIES: Deque[Tuple[Any, Any, int, float]] = deque(maxlen=500)


def was_delivery_confirmed(chat_id: Any, message_id: int, *, bot_id: Optional[Any] = None) -> bool:
    """Confirm whether Telegram actually returned a valid message ID on delivery (scoped by bot_id when provided)."""
    cid = chat_id
    mid = int(message_id or 0)
    if mid <= 0:
        return False
    return any(
        (bot_id is None or b == bot_id) and c == cid and m == mid
        for b, c, m, _ in _CONFIRMED_DELIVERIES
    )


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


_REFUSAL_OR_BOUNDARY_STICKER_BLOCK_RE = re.compile(
    r"(?i)(?:\bpossible\s+n[ahi]+\b|\b(?:milna|photo|pic|selfie|call|vc|number|trip|hotel)\b.*\b(?:n[ahi]+|mat|possible)\b|"
    r"\b(?:n[ahi]+|mat|no)\b.*\b(?:milna|photo|pic|selfie|call|vc|number|trip|hotel)\b|"
    r"\bn[ahi]+\s+(?:kar|de|bhej|aa)\s+sakti\b|\bshare\s+n[ahi]+\s+karti\b|\bblock\s+kar\s+dungi\b|\bdur\s+raho\b|\btameez\b|\bsharam\b|"
    r"\bniklo\s+yahan\s+se\b|\bbaat\s+n[ahi]+\s+karni\b|\bmood\s+(?:off|kharab)\b|\bmaafi\b|\b(?:rehne\s+do|gussa|naraz|dimag\s+kharab|chup)\b|"
    r"\bmadad\s+n[ahin]+\b|\bcan(?:'|’)?t\s+help\b|\bcannot\s+help\b|\blimit\s+me\b|\bgandi\s+baat|\bmat\s+(?:bhejo|karo|bolo)\b|"
    r"\binterested\s+n[ahi]+\b|\bbaat\s+band\b|\bchup\s+ho\s+jaungi\b|\bsudhar\s+ja\b|"
    r"\bsorry\b.*\b(?:milna|n[ahi]+|possible|photo|pic|call|is\s+mein|but|mat|busy|baad)\b)"
)


async def maybe_send_spontaneous_sticker(
    client: Any,
    message: Any,
    reply_text: str,
    *,
    bot_id: Any = 0,
) -> bool:
    """
    Occasionally (~12%) follow a mood-rich reply with a learned mood-matched sticker
    (never sends generic random stickers unless mood explicitly matches laugh/sad/love/bye,
    and NEVER attaches stickers to refusals, boundaries, or anger/cooldown replies).
    """
    if not client or not message or not reply_text or get_business_connection_id(message):
        return False
    if _REFUSAL_OR_BOUNDARY_STICKER_BLOCK_RE.search(str(reply_text)):
        return False
    try:
        from nexichat.ai.realism_guard import get_abuse_state
        _u = getattr(message, "from_user", None)
        _uid = int(getattr(_u, "id", 0) or 0)
        if _uid:
            _st = get_abuse_state(bot_id, _uid)
            if float(_st.get("boundary_until") or 0.0) > time.time():
                return False
    except Exception:
        pass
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


async def check_media_abuse_and_safety(
    client: Any,
    message: Any,
    *,
    db_bot_id: Any = None,
    user_id: int = 0,
    caption_text: str = "",
    media_obj: Any = None,
    emoji: str = "",
    set_name: str = "",
    mood: str = "",
    explicit_hint: bool = False,
) -> bool:
    """
    Shared guard for incoming sticker/video/GIF/video_note:
    1. Detect NSFW/explicit metadata or caption -> escalate via handle_explicit_media_turn (1 warn then silence).
    2. Enforce active explicit_media cooldown or text abuse boundary_until (never reply cheerfully!).
    Returns True if handled/blocked so caller stops normal media/sticker delivery.
    """
    try:
        from nexichat.ai.safety_guards import (
            detect_harassment_or_anger,
            detect_self_harm_crisis,
            is_safe_sticker,
            is_safe_sticker_mood,
        )
        from nexichat.ai.realism_guard import (
            _EXPLICIT_SEXUAL_RE,
            get_abuse_state,
            handle_explicit_media_turn,
        )

        fname = str(getattr(media_obj, "file_name", None) or "")
        mtitle = str(getattr(media_obj, "title", None) or "")
        hint_all = " ".join(x for x in (caption_text, fname, mtitle) if x).strip()
        if hint_all and detect_self_harm_crisis(hint_all):
            return False

        is_bad = bool(
            explicit_hint
            or (mood and not is_safe_sticker_mood(mood))
            or not is_safe_sticker(
                media_obj,
                emoji=emoji,
                set_name=set_name or fname,
                mood=mood,
                text_hint=hint_all,
                require_emoji=False,
            )
            or (hint_all and (_EXPLICIT_SEXUAL_RE.search(hint_all) or detect_harassment_or_anger(hint_all)))
        )
        uid = int(user_id or 0)
        exp = handle_explicit_media_turn(db_bot_id, uid, is_explicit_media=is_bad, caption_text=hint_all)
        if exp.get("handled"):
            if exp.get("reply"):
                await send_natural_chat_reply(client, message, exp["reply"], skip_read_wait=True)
            return True
        if uid:
            st = get_abuse_state(db_bot_id, uid)
            if float(st.get("boundary_until") or 0.0) > time.time():
                if int(st.get("explicit_strikes", 0) or 0) < 2:
                    await send_natural_chat_reply(client, message, "tameez se raho, abhi mood nahi hai", skip_read_wait=True)
                return True
    except Exception:
        pass
    return False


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


_DIVERSIFY_EXEMPT_RE = re.compile(
    r"\b(?:bye+|byee+|good\s*night|gn\b|tata|alvida|take\s+care|sorry+|maaf|block\s+kar\s+dungi|"
    r"tameez|limit\s+me|nahi\s+karti|nhi\s+karti|nhi\s+deti|nahi\s+deti|14416|tele-manas|helpline)\b|\?$",
    re.IGNORECASE,
)


def diversify_if_repeated_reply(bot_id: Any, chat_id: Any, user_id: Any, text: str) -> str:
    """If the exact normalized casual reply was sent in the last 5 turns, add a subtle natural Hinglish variation (U3-11)."""
    raw = str(text or "").strip()
    if not raw or not is_recent_duplicate_reply(bot_id, chat_id, user_id, raw):
        return raw
    from nexichat.ai.safety_guards import is_canonical_crisis_reply
    if is_canonical_crisis_reply(raw) or _DIVERSIFY_EXEMPT_RE.search(raw):
        return raw
    low = raw.lower()
    for tail in _HINGLISH_VARIATION_TAILS:
        if not low.endswith(tail.strip()):
            return f"{raw}{tail}"
    return raw


def _compute_typing_duration(response_text: str, *, bot_id: Optional[Any] = None) -> float:
    mult = get_human_timing_multiplier()
    t_min = TIMING_CONFIG["typing_min"] * mult
    t_max = min(TIMING_CONFIG["typing_max"] * mult, 20.0)
    n = len((response_text or "").strip())
    if t_min < 0.5:
        dur = min(max(n * TIMING_CONFIG["typing_char_rate"] * mult, t_min), t_max)
    else:
        # U3-10: Distinct short / medium / long bounded typing bands
        # R3-3: Bounded log-normal human jitter (+/-35%) while keeping short replies like "haan" fast (<3.5s)
        _rg_dur = None
        try:
            from nexichat.ai.realism_guard import compute_human_typing_delay as _rg_typing
            _rg_dur = _rg_typing(response_text, is_fast_test=(t_min < 0.5))
        except Exception:
            _rg_dur = None
        if _rg_dur is not None:
            dur = _rg_dur
        else:
            _jitter = min(1.35, max(0.65, random.lognormvariate(0.0, 0.16)))
            if n <= 20:
                dur = min(max((1.15 * mult + n * 0.07 * mult) * _jitter, 1.0 * mult), t_min, 3.4 * mult)
            elif n <= 90:
                dur = min(max((t_min * 0.75 + (n - 20) * 0.07 * mult) * _jitter, 3.6 * mult), t_max * 0.65, 9.5 * mult)
            else:
                dur = min(max((t_min + (n - 90) * 0.045 * mult) * _jitter, 9.8 * mult), t_max)
    if bot_id is not None and t_min >= 0.5:
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            safety_mult = float(userbot_shield.get_adaptive_safety_status(bot_id).get("recommended_delay_mult", 1.0))
            if safety_mult > 1.0:
                dur = min(dur * safety_mult, TIMING_CONFIG["typing_max"] * 1.5)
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
        from nexichat.ai.safety_guards import is_canonical_crisis_reply
        if is_canonical_crisis_reply(response_text):
            # U3-4: Fast-track crisis helpline delivery — zero read wait, zero typing delay, zero typo-edit
            return await deliver_chat_reply(
                client,
                message,
                response_text,
                allow_typo_edit=False,
                selective_quote_id=selective_quote_id,
                allow_single_bubble_quote=allow_single_bubble_quote,
            )
        _me_id = getattr(getattr(client, "me", None), "id", None)
        _nat_uid = getattr(getattr(message, "from_user", None), "id", None) or chat_id

        def _nat_cancelled() -> bool:
            if not _nat_uid or chat_id is None:
                return False
            try:
                from nexichat.ai.stop_forget_guard import is_user_stop_cooldown_active
                return bool(is_user_stop_cooldown_active(_me_id or 0, chat_id, _nat_uid))
            except Exception:
                return False

        if _nat_cancelled():
            return None
        if not skip_read_wait:
            await asyncio.sleep(random.uniform(TIMING_CONFIG["read_delay_min"], TIMING_CONFIG["read_delay_max"]))
            if _nat_cancelled():
                return None
            await mark_as_read(client, message)
            await asyncio.sleep(random.uniform(TIMING_CONFIG["post_read_min"], TIMING_CONFIG["post_read_max"]))
            if _nat_cancelled():
                return None

        typing_s = _compute_typing_duration(response_text, bot_id=_me_id)
        if chat_id is not None:
            _nat_ok = await run_typing_indicator(
                client,
                chat_id,
                typing_s,
                business_connection_id=get_business_connection_id(message),
                cancel_check=_nat_cancelled,
                log_ctx={"bot_id": _me_id or 0, "chat_id": chat_id, "user_id": _nat_uid or 0},
            )
            if not _nat_ok or _nat_cancelled():
                return None
        return await deliver_chat_reply(
            client,
            message,
            response_text,
            allow_typo_edit=allow_typo_edit,
            selective_quote_id=selective_quote_id,
            allow_single_bubble_quote=allow_single_bubble_quote,
            cancel_check=_nat_cancelled,
        )
    except Exception as e:
        logger.debug("Natural chat reply delivery failed: %s", e)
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
    try:
        from nexichat.ai.stop_forget_guard import (
            detect_stop_forget_intent,
            log_stop_forget_event,
            set_user_stop_cooldown,
        )
        _ed_sf = detect_stop_forget_intent(clean_t, is_group=False, is_addressed=True)
        if _ed_sf["stop"]:
            _ed_cid = getattr(getattr(message, "chat", None), "id", 0) or 0
            _ed_uid = getattr(getattr(message, "from_user", None), "id", 0) or _ed_cid
            chat_turn_coordinator.cancel_user_active_turn(
                bot_id=bot_id,
                chat_id=_ed_cid,
                user_id=_ed_uid,
                reason="edited_stop_intent",
            )
            set_user_stop_cooldown(bot_id, _ed_cid, _ed_uid, reason="edited_stop_intent")
            log_stop_forget_event("stop_intent", bot_id=bot_id, chat_id=_ed_cid, user_id=_ed_uid, reason="edited_stop_intent")
            return True
    except Exception:
        pass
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
        self._user_turn_versions: Dict[Tuple[int, int, int], int] = BoundedDict(max_size=_MAX_TRACKED_CHATS)
        self._active_user_tasks: Dict[Tuple[int, int, int], set] = {}

    @staticmethod
    def _conv_key(key: Tuple[Any, Any]) -> str:
        return f"{key[0]}:{key[1]}"

    @staticmethod
    def _user_turn_key(bot_id: Any, chat_id: Any, user_id: Any) -> Tuple[int, int, int]:
        try:
            bid = 0 if bot_id in (None, "", 0, "0", "main") else int(bot_id)
        except (TypeError, ValueError):
            bid = 0
        try:
            cid = int(chat_id or 0)
        except (TypeError, ValueError):
            cid = 0
        try:
            uid = int(user_id or 0)
        except (TypeError, ValueError):
            uid = 0
        return (bid, cid, uid)

    def get_conversation_version(self, chat_id: Any, *, bot_id: Any = 0) -> int:
        return int(self._versions.get((bot_id or 0, chat_id), 0))

    def get_user_turn_version(self, bot_id: Any, chat_id: Any, user_id: Any) -> int:
        return int(self._user_turn_versions.get(self._user_turn_key(bot_id, chat_id, user_id), 0))

    def cancel_user_active_turn(
        self,
        *,
        bot_id: Any = 0,
        chat_id: Any = 0,
        user_id: Any = 0,
        reason: str = "stop_intent",
    ) -> int:
        """Immediately invalidate turn version, cancel pending bursts, and cancel in-flight generation/typing tasks."""
        ukey = self._user_turn_key(bot_id, chat_id, user_id)
        self._user_turn_versions[ukey] = int(self._user_turn_versions.get(ukey, 0)) + 1
        cancelled = 0
        bscope = ukey[0]
        if chat_id not in (None, 0):
            # Bump chat version for DM or matching chat
            if ukey[1] == ukey[2] or ukey[2] == 0:
                cancelled += self.cancel_chat_pending_burst(chat_id, bot_id=bscope)
                self._versions[(bscope, chat_id)] = int(self._versions.get((bscope, chat_id), 0)) + 1
        if ukey[2] > 0:
            cancelled += self.cancel_user_pending_bursts(ukey[2], bot_id=bscope)
        cur_task = None
        try:
            cur_task = asyncio.current_task()
        except RuntimeError:
            cur_task = None
        tasks = list(self._active_user_tasks.get(ukey, ()))
        for t in tasks:
            if t is not None and t is not cur_task and not t.done():
                t.cancel()
                cancelled += 1
        if cancelled > 0:
            try:
                from nexichat.ai.stop_forget_guard import log_stop_forget_event
                log_stop_forget_event(
                    "typing_cancelled_by_stop",
                    bot_id=ukey[0],
                    chat_id=ukey[1],
                    user_id=ukey[2],
                    reason=str(reason or "stop_intent"),
                )
            except Exception:
                pass
        return cancelled

    def recover_pending_batches(self) -> Dict[str, List[Dict[str, Any]]]:
        """Recover unprocessed pending DM message bursts from SQLite after a restart."""
        try:
            from nexichat.database.pending_message_store import pending_message_store
            return pending_message_store.recover_unprocessed_batches()
        except Exception:
            return {}

    async def replay_recovered_batches(self, client: Any, *, max_batches: int = 20) -> int:
        """Replay recovered pending DM batches after restart and mark processed ONLY after confirmed delivery (A4)."""
        if not client or not hasattr(client, "send_message"):
            return 0
        from nexichat.database.pending_message_store import pending_message_store
        try:
            await asyncio.wait_for(asyncio.to_thread(pending_message_store.prune_stale), timeout=5.0)
        except Exception:
            pass
        batches = await asyncio.wait_for(asyncio.to_thread(self.recover_pending_batches), timeout=5.0)
        if not batches:
            return 0
        from nexichat.ai.engine import generate_conversational_response
        replayed = 0
        now_ts = time.time()
        for conv_key, rows in list(batches.items())[:max_batches]:
            if not rows:
                continue
            parts = str(conv_key).split(":", 1)
            if len(parts) != 2:
                continue
            try:
                b_raw, c_raw = parts
                b_id = 0 if b_raw in ("0", "None", "") else (int(b_raw) if b_raw.lstrip("-").isdigit() else b_raw)
                chat_id = int(c_raw)
            except (ValueError, TypeError):
                continue
            fresh_rows = [r for r in rows if (now_ts - float(r.get("ts", 0.0) or 0.0)) <= 3600.0]
            stale_ids = [int(r["message_id"]) for r in rows if r not in fresh_rows and r.get("message_id")]
            if stale_ids:
                await asyncio.wait_for(asyncio.to_thread(pending_message_store.mark_processed, conv_key, stale_ids), timeout=5.0)
            if not fresh_rows:
                continue
            uid = int(fresh_rows[-1].get("user_id") or chat_id)
            # 9r2(d)/9r3(d): Per-turn forget filtering on pending DM batch; fail-CLOSED on forget-check error
            try:
                from nexichat.database.chatbot import get_dm_forget_ts
                _pb_fgt = await get_dm_forget_ts(uid, bot_id=(b_id or None))
            except Exception:
                continue
            if _pb_fgt > 0.0:
                _kept_rows = []
                _dropped_ids = []
                for _r in fresh_rows:
                    _r_ts_raw = _r.get("ts")
                    _r_ts = 0.0
                    if _r_ts_raw is not None:
                        try:
                            _r_ts = float(_r_ts_raw)
                        except (TypeError, ValueError):
                            _r_ts = 0.0
                    if _r_ts > _pb_fgt:
                        _kept_rows.append(_r)
                    elif _r.get("message_id"):
                        _dropped_ids.append(int(_r["message_id"]))
                if _dropped_ids:
                    await asyncio.wait_for(asyncio.to_thread(pending_message_store.mark_processed, conv_key, _dropped_ids), timeout=5.0)
                fresh_rows = _kept_rows
                if not fresh_rows:
                    continue
            merged_text = "\n".join(str(r.get("text") or "").strip() for r in fresh_rows if str(r.get("text") or "").strip())
            if not merged_text:
                continue
            msg_ids = [int(r["message_id"]) for r in fresh_rows if r.get("message_id")]
            try:
                from nexichat.ai.safety_guards import detect_self_harm_crisis as _rp_crisis
                from nexichat.ai.stop_forget_guard import (
                    detect_stop_forget_intent as _rp_sf,
                    is_user_stop_cooldown_active as _rp_cd,
                )
                if not _rp_crisis(merged_text):
                    _rp_int = _rp_sf(merged_text, is_group=False, is_addressed=True)
                    if _rp_int["stop"] or (_rp_cd(b_id or 0, chat_id, uid) and not _rp_int["resume"]):
                        if msg_ids:
                            await asyncio.wait_for(asyncio.to_thread(pending_message_store.mark_processed, conv_key, msg_ids), timeout=5.0)
                        continue
            except Exception:
                pass
            try:
                reply_text = await asyncio.wait_for(
                    generate_conversational_response(
                        merged_text,
                        user_name="Friend",
                        user_id=uid,
                        bot_id=b_id or None,
                        client=client,
                    ),
                    timeout=20.0,
                )
                if not reply_text:
                    continue
                sent = await safe_send_message(client, chat_id, reply_text, silent_errors=True)
                if sent is not None:
                    await asyncio.wait_for(asyncio.to_thread(pending_message_store.mark_processed, conv_key, msg_ids), timeout=5.0)
                    replayed += 1
            except Exception as ex:
                logger.debug("Replay recovered batch %s failed: %s", conv_key, ex)
        return replayed

    def cancel_user_pending_bursts(self, user_id: Any, *, bot_id: Optional[Any] = None) -> int:
        """Cancel pending bursts for a user (bot-scoped when bot_id given, all scopes when None) and bump version (A28/N3-13/9r2(e))."""
        if user_id is None:
            return 0
        total = 0
        try:
            uid_int = int(user_id)
        except (ValueError, TypeError):
            uid_int = user_id
        scope_b = None
        if bot_id is not None:
            scope_b = 0 if bot_id in ("", 0, "0", "main") else (int(bot_id) if str(bot_id).lstrip("-").isdigit() else bot_id)
        matching_keys = [
            k for k in list(self._batches.keys())
            if (k[1] == uid_int or k[1] == user_id) and (scope_b is None or (k[0] or 0) == scope_b)
        ]
        for k in matching_keys:
            total += self.cancel_chat_pending_burst(k[1], bot_id=k[0])
            self._versions[k] = int(self._versions.get(k, 0)) + 1
        # Also bump version for target scope even if no batch is currently queued
        target_k = (scope_b if scope_b is not None else 0, uid_int)
        self._versions[target_k] = int(self._versions.get(target_k, 0)) + 1
        return total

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
        _turn_uid = int(getattr(getattr(message, "from_user", None), "id", 0) or (chat_id if private_dm else 0) or 0)
        _ukey = self._user_turn_key(bot_id, chat_id, _turn_uid)
        _turn_ver = self.get_user_turn_version(bot_id, chat_id, _turn_uid)

        def _is_turn_cancelled(_crisis: bool = False) -> bool:
            if self.get_user_turn_version(bot_id, chat_id, _turn_uid) != _turn_ver:
                return True
            if not _crisis and _turn_uid > 0:
                try:
                    from nexichat.ai.stop_forget_guard import is_user_stop_cooldown_active
                    if is_user_stop_cooldown_active(bot_id, chat_id, _turn_uid):
                        return True
                except Exception:
                    pass
            return False

        _cur_task = None
        try:
            _cur_task = asyncio.current_task()
        except RuntimeError:
            _cur_task = None
        if _cur_task is not None and _turn_uid > 0:
            self._active_user_tasks.setdefault(_ukey, set()).add(_cur_task)

        try:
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

          from nexichat.ai.safety_guards import detect_self_harm_crisis as _is_crisis_input
          _pre_crisis_in = bool(clean_text and _is_crisis_input(clean_text))

          if private_dm:
              mid_in = int(getattr(message, "id", 0) or 0)
              batch = self._batches.get(key)
              now = time.monotonic()
              if batch is None:
                  batch = {"items": [], "seq": 0, "started_at": now}
                  self._batches[key] = batch

              # Duplicate Telegram update guard (in-memory burst check synchronously first)
              if mid_in > 0 and any(existing_mid == mid_in for existing_mid, _, _ in batch["items"]):
                  return None

              # N3-20: Enforce _max_batch_msgs cap before appending (never drop a crisis item!)
              if len(batch["items"]) >= _max_batch_msgs:
                  _drop_n = max(1, len(batch["items"]) - _max_batch_msgs + 1)
                  _preserved_crisis = [
                      it for it in batch["items"][:_drop_n] if it[1] and _is_crisis_input(it[1])
                  ]
                  batch["items"] = _preserved_crisis + batch["items"][_drop_n:]
              # Append synchronously before any await so edits arriving during SQLite dedup aren't lost
              batch["items"].append((mid_in, clean_text, message))
              batch["seq"] += 1
              my_seq = batch["seq"]
              self._versions[key] = int(self._versions.get(key, 0)) + 1

              if mid_in > 0 and _persist_pending:
                  _already_proc = False
                  try:
                      from nexichat.database.pending_message_store import pending_message_store
                      _already_proc = bool(
                          await asyncio.wait_for(
                              asyncio.to_thread(pending_message_store.is_processed, conv_key_str, mid_in),
                              timeout=5.0,
                          )
                      )
                  except Exception:
                      pass
                  if _already_proc:
                      batch["items"] = [it for it in batch["items"] if it[0] != mid_in]
                      if not batch["items"] and self._batches.get(key) is batch:
                          self._batches.pop(key, None)
                      return None

              if _persist_pending:
                  # Re-read text in case an edit updated this pending item while is_processed ran
                  _enq_text = clean_text
                  for _it_mid, _it_txt, _it_msg in batch["items"]:
                      if _it_mid == mid_in:
                          _enq_text = _it_txt
                          break
                  try:
                      from nexichat.database.pending_message_store import pending_message_store
                      await asyncio.wait_for(asyncio.to_thread(
                          pending_message_store.enqueue,
                          conv_key=conv_key_str,
                          bot_id=bot_id or 0,
                          chat_id=chat_id,
                          sender_id=getattr(getattr(message, "from_user", None), "id", "") or "",
                          message_id=mid_in,
                          text=_enq_text,
                          caption=str(getattr(message, "caption", "") or ""),
                          reply_to_id=int(getattr(message, "reply_to_message_id", 0) or 0),
                          media_type="text",
                          seq_order=my_seq,
                      ), timeout=5.0)
                  except Exception:
                      pass

              # A14: Honor master_config DEBOUNCE_SECONDS / MAX_BATCH_WAIT_SECONDS / MESSAGE_BATCHING_ENABLED
              # while still respecting fast test overrides in TIMING_CONFIG (and NEVER delay crisis turns!)
              _tc_quiet = float(TIMING_CONFIG["debounce_quiet_s"])
              _tc_max = float(TIMING_CONFIG["debounce_max_wait_s"])
              if not _batching_enabled or _pre_crisis_in:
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
            if _is_turn_cancelled(_pre_crisis_in):
                return None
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
            from nexichat.ai.safety_guards import detect_self_harm_crisis as _is_crisis_input
            _crisis_turn = _is_crisis_input(merged_text)
            if not _crisis_turn:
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

            if _is_turn_cancelled(_crisis_turn):
                return None
            _absorb_late_dm_batch()
            if _is_turn_cancelled(_crisis_turn):
                return None

            # 2. Mark messages up to latest_msg.id as SEEN (✓✓) FIRST before typing starts
            latest_id = getattr(latest_msg, "id", None)
            read_ok = await mark_as_read(client, latest_msg, max_id=latest_id if isinstance(latest_id, int) else 0)
            is_angry_dm, is_paused_dm = (
                _get_dm_user_boundary_state(latest_msg, bot_id=bot_id) if private_dm else (False, False)
            )
            _crisis_turn = _crisis_turn or _is_crisis_input(merged_text)
            if private_dm and is_paused_dm and not _crisis_turn and (
                _PAUSE_SEEN_RE.match(merged_text.strip()) or len(merged_text.split()) <= 2
            ):
                _last_chat_activity[key] = time.monotonic()
                return None
            if private_dm and not is_angry_dm and not _crisis_turn and await maybe_handle_dead_ack_dm(client, latest_msg, merged_text, bot_id=bot_id):
                _last_chat_activity[key] = time.monotonic()
                return None
            reacted_this_turn = (
                bool(await maybe_react_dm(client, latest_msg, merged_text, bot_id=bot_id))
                if not is_angry_dm and not _crisis_turn
                else False
            )

            # Master V2: Two-level Message Understanding, Tag Persistence & Contextual Reaction Engine (skipped on crisis)
            if not _crisis_turn:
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
                    contextual_reaction_engine.set_user_reactions_enabled(_uid_turn, _pref_chg, bot_id=int(bot_id or 0))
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
                        bot_id=int(bot_id or 0),
                    ), timeout=5.0)
                if private_dm and not reacted_this_turn and not is_angry_dm and not is_paused_dm:
                    _rx_decision = contextual_reaction_engine.evaluate_turn_reaction(
                        _turn_analysis,
                        user_id=_uid_turn,
                        chat_id=_cid_turn,
                        bot_id=int(bot_id or 0),
                    )
                    if _rx_decision.get("should_react"):
                        reacted_this_turn = await contextual_reaction_engine.send_contextual_reaction(
                            client,
                            _cid_turn,
                            _rx_decision,
                            user_id=_uid_turn,
                            bot_id=int(bot_id or 0),
                        )
              except Exception:
                pass

            # 3. Short natural read-to-think pause while sender sees ✓✓ (skipped immediately for crisis turns — W4-9)
            if not _crisis_turn:
                await asyncio.sleep(random.uniform(TIMING_CONFIG["post_read_min"], TIMING_CONFIG["post_read_max"]) * mult)
            if _is_turn_cancelled(_crisis_turn):
                return None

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
                    effective_text = normalize_hinglish_chat_input(merged_text, addressee_gender="female")
                except Exception:
                    effective_text = merged_text

            reply_text = None
            if private_dm and not is_angry_dm and not is_paused_dm and not _crisis_turn:
                try:
                    from nexichat.ai.userbot_humanizer import maybe_get_playful_hook_reply
                    reply_text = maybe_get_playful_hook_reply(effective_text)
                except Exception:
                    reply_text = None
            if not reply_text:
                _staged_read_msg = None
                _staged_read_max_id = 0
                for regen_count in range(_regen_limit + 1):
                    gen_ver = int(self._versions.get(key, 0))
                    candidate_reply = await response_factory(effective_text, latest_msg)
                    if not private_dm or regen_count >= _regen_limit:
                        reply_text = candidate_reply
                        break
                    if int(self._versions.get(key, 0)) != gen_ver and _absorb_late_dm_batch():
                        # S3-3: Discard superseded draft & stage mark_as_read until final draft commits
                        latest_id = getattr(latest_msg, "id", None)
                        _staged_read_msg = latest_msg
                        _staged_read_max_id = latest_id if isinstance(latest_id, int) else 0
                        try:
                            from nexichat.ai.userbot_humanizer import normalize_hinglish_chat_input
                            effective_text = normalize_hinglish_chat_input(merged_text, addressee_gender="female")
                        except Exception:
                            effective_text = merged_text
                        continue
                    reply_text = candidate_reply
                    break
                if reply_text and _staged_read_msg is not None:
                    read_ok = await mark_as_read(client, _staged_read_msg, max_id=_staged_read_max_id) or read_ok
            def _log_grp_drop(reason: str) -> None:
                if not private_dm:
                    log_gate_reject(
                        logger,
                        "group_turn_drop",
                        bot_id=bot_id or 0,
                        chat_id=chat_id,
                        user_id=getattr(getattr(latest_msg, "from_user", None), "id", 0) or 0,
                        reason=reason,
                        always_log=True,
                    )

            if not reply_text:
                _log_grp_drop("empty_reply")
                return None

            from nexichat.ai.safety_guards import is_canonical_crisis_reply as _is_crisis_turn_reply
            _is_crisis_reply = _is_crisis_turn_reply(reply_text)
            if _is_turn_cancelled(_is_crisis_reply):
                return None

            try:
                if _is_crisis_reply:
                    raise StopIteration  # U3-1: Crisis replies bypass validator/formatting/polish/humanizer
                from nexichat.ai.reply_validator import validate_reply_quality
                _vq = validate_reply_quality(reply_text, turn_analysis=locals().get("_turn_analysis"))
                if _vq.get("sanitized_reply"):
                    reply_text = _vq["sanitized_reply"]
                from nexichat.ai.social_intelligence_v4 import apply_formatting_preferences
                from nexichat.ai.epistemic_temporal_v4 import user_format_preferences
                _user_fmt_pref = await asyncio.wait_for(asyncio.to_thread(user_format_preferences.get_preference, int(locals().get("_uid_turn", 0)), bot_id=int(bot_id or 0)), timeout=5.0)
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
                        bot_id=int(bot_id or 0),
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
                        bot_id=int(bot_id or 0),
                    ), timeout=5.0)
            except (Exception, StopIteration):
                pass

            if _is_crisis_reply:
                pass
            elif private_dm:
                try:
                    from nexichat.ai.userbot_humanizer import humanize_dm_reply
                    reply_text = humanize_dm_reply(
                        reply_text,
                        bot_id=bot_id,
                        chat_id=chat_id,
                        user_id=_turn_uid,
                        user_text=effective_text,
                        is_private=True,
                        is_angry=is_angry_dm,
                        commit_history=False,
                    )
                except Exception:
                    pass
            elif chat_id is not None:
                try:
                    from nexichat.ai.human_realism import (
                        deduplicate_recent_bot_reply,
                        fix_time_mismatched_meal_words,
                        get_recent_group_bot_replies,
                        is_group_member_echo,
                    )
                    from nexichat.database.chatbot import get_recent_group_context
                    reply_text = fix_time_mismatched_meal_words(reply_text, effective_text)
                    _ded = deduplicate_recent_bot_reply(
                        reply_text,
                        get_recent_group_bot_replies(bot_id or "main", chat_id, limit=8),
                        allow_silence_on_dup=False,
                    )
                    if not _ded:
                        _log_grp_drop("recent_bot_dedup")
                        return None
                    _bot_disp = getattr(getattr(client, "me", None), "first_name", None) or "Anshika"
                    if is_group_member_echo(_ded, get_recent_group_context(chat_id, bot_id=bot_id or 0, limit=12), bot_names=(_bot_disp,)):
                        _log_grp_drop("member_echo_blocked")
                        return None
                    reply_text = _ded
                except Exception:
                    pass

            # A16: Enforce reply_validator with recent_bot_replies on final reply text before delivery
            if not _is_crisis_reply:
              try:
                from nexichat.ai.reply_validator import validate_reply_quality as _val_final
                _rk = (str(bot_id or 0), int(chat_id or 0), int(locals().get("_uid_turn", 0) or chat_id or 0))
                _recent_list = [
                    (item[0] if isinstance(item, (tuple, list)) and item else str(item))
                    for item in list(_RECENT_SENT_REPLIES.get(_rk, ()))
                ] if "_RECENT_SENT_REPLIES" in globals() else []
                _vf = _val_final(reply_text, turn_analysis=locals().get("_turn_analysis"), recent_bot_replies=_recent_list)
                if _vf.get("sanitized_reply"):
                    reply_text = _vf["sanitized_reply"]
                elif _vf.get("ok") is False:
                    reply_text = "haan bolo kya hua"
              except Exception:
                logger.debug("reply_validator final gate failed", exc_info=True)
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

            # Parallel natural typing per chat (lag-free!), then serialized global send gap (U3-4 / U3-10)
            _coord_bot_id = bot_id or getattr(getattr(client, "me", None), "id", None)
            typing_s = 0.0 if _is_crisis_reply else _compute_typing_duration(reply_text, bot_id=_coord_bot_id)
            if typing_s > 0.0:
                _typed_ok = await run_typing_indicator(
                    client,
                    chat_id,
                    typing_s,
                    business_connection_id=get_business_connection_id(latest_msg),
                    cancel_check=lambda: _is_turn_cancelled(_is_crisis_reply),
                    log_ctx={"bot_id": bot_id, "chat_id": chat_id, "user_id": _turn_uid},
                )
                if not _typed_ok or _is_turn_cancelled(_is_crisis_reply):
                    _log_grp_drop("typing_cancelled" if not _typed_ok else "turn_cancelled_after_typing")
                    return None
            async with _acquire_global_send_lock(bscope):
                if _is_turn_cancelled(_is_crisis_reply):
                    _log_grp_drop("turn_cancelled_pre_lock")
                    return None
                if private_dm and not _is_crisis_reply:
                    pending_b = self._batches.get(key)
                    if pending_b and pending_b.get("items"):
                        try:
                            from nexichat.ai.stop_forget_guard import detect_stop_forget_intent
                            if any(
                                detect_stop_forget_intent(t, is_group=False, is_addressed=True)["stop"]
                                for _, t, _ in pending_b["items"]
                                if t
                            ):
                                _last_chat_activity[key] = time.monotonic()
                                return None
                        except Exception:
                            pass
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
                    # Prefer a substantive question/text item over an emoji-only trailing message in a burst.
                    if selective_qid is None and isinstance(latest_id, int) and latest_id > 0:
                        dm_q_rate = float(TIMING_CONFIG.get("dm_quote_rate", 0.80))
                        _single_trivial_ack = (
                            len(items) == 1
                            and bool(
                                re.match(
                                    r"^(?:o+|oo+|ooo+|h+n+|h+m+|ok+|okk+|thik|theek|ha+|haa+|haan+|bye+|byy+|hi+|hy+|hey+|k+|kk)[\s!.,👋👌👍🙏😅😂]*$",
                                    str(items[0][1] or "").strip(),
                                    re.IGNORECASE,
                                )
                            )
                        )
                        _rg_q_ok = True
                        try:
                            from nexichat.ai.realism_guard import should_quote_dm_reply as _rg_should_quote
                            _real_q_cnt = sum(
                                1 for _, _it_t, _ in items
                                if "?" in str(_it_t or "") or re.search(r"\b(?:kya|kab|kaha|kahan|kaise|kyu|kyun|kaun|batao)\b", str(_it_t or "").lower())
                            )
                            _rg_q_ok = _rg_should_quote(
                                bot_id,
                                int(getattr(getattr(latest_msg, "from_user", None), "id", 0) or 0),
                                is_catchup=False,
                                has_multi_question=(_real_q_cnt >= 2),
                                is_group=False,
                            )
                        except Exception:
                            _rg_q_ok = True
                        if _rg_q_ok and (not _single_trivial_ack) and dm_q_rate > 0.0 and random.random() < dm_q_rate:
                            _picked_qid = latest_id
                            if len(items) >= 2:
                                _substantive = [
                                    (mid, txt)
                                    for mid, txt, _ in items
                                    if isinstance(mid, int) and mid > 0 and re.search(r"[A-Za-z0-9\u0900-\u097F]{2,}", str(txt or ""))
                                ]
                                _q_subst = [
                                    (mid, txt)
                                    for mid, txt in _substantive
                                    if "?" in str(txt) or re.search(r"\b(kya|kab|kaha|kahan|kaise|kyu|kyun|kaun|batao|bot|nickname)\b", str(txt).lower())
                                ]
                                if _q_subst:
                                    _picked_qid = _q_subst[-1][0]
                                elif _substantive:
                                    _picked_qid = _substantive[-1][0]
                            selective_qid = _picked_qid
                            allow_single_q = True
                gap_s = 0.0 if (is_fast_test or _is_crisis_reply) else float(TIMING_CONFIG.get("global_cross_chat_gap_s", 4.5))
                if gap_s > 0.0:
                    elapsed = time.monotonic() - _last_global_send_ts.get(bscope, 0.0)
                    if elapsed < gap_s:
                        await asyncio.sleep(gap_s - elapsed)
                if private_dm and not _is_crisis_reply:
                    try:
                        from nexichat.ai.human_realism import is_owner_takeover_active
                        if is_owner_takeover_active(bot_id, chat_id):
                            _last_chat_activity[key] = time.monotonic()
                            return None
                    except Exception:
                        pass
                if _is_turn_cancelled(_is_crisis_reply):
                    _log_grp_drop("turn_cancelled_pre_send")
                    return None
                sent_obj = await deliver_chat_reply(
                    client,
                    latest_msg,
                    reply_text,
                    allow_typo_edit=(not _is_crisis_reply),
                    selective_quote_id=selective_qid,
                    allow_single_bubble_quote=allow_single_q,
                    cancel_check=lambda: _is_turn_cancelled(_is_crisis_reply),
                )
                if sent_obj is None:
                    _log_grp_drop("deliver_returned_none")
                else:
                    try:
                        _uid_post = int(getattr(getattr(latest_msg, "from_user", None), "id", 0) or chat_id or 0)
                        if _is_crisis_reply:
                            record_crisis_reply_delivered(bot_id=bot_id, chat_id=chat_id, user_id=_uid_post)
                        if private_dm and not _is_crisis_reply:
                            from nexichat.ai.userbot_humanizer import record_dm_reply_delivered
                            record_dm_reply_delivered(reply_text, bot_id=bot_id, chat_id=chat_id, is_angry=is_angry_dm)
                        from nexichat.ai.pragmatics_engine import (
                            record_curiosity_followup_delivered,
                            resolve_pending_questions,
                        )
                        resolve_pending_questions(_uid_post, chat_id, bot_id=bot_id, reply_text=reply_text)
                        record_curiosity_followup_delivered(_uid_post, reply_text=reply_text, bot_id=bot_id, chat_id=chat_id)
                    except Exception:
                        pass
                if private_dm and sent_obj is not None:
                    handled_ids = [mid for mid, _, _ in items if isinstance(mid, int) and mid > 0]
                    if handled_ids:
                        if _persist_pending:
                            try:
                                from nexichat.database.pending_message_store import pending_message_store
                                await asyncio.wait_for(asyncio.to_thread(pending_message_store.mark_processed, conv_key_str, handled_ids), timeout=5.0)
                            except Exception:
                                pass
                        try:
                            from nexichat.storage_engine.shard_router import mongo_shard_router as _msr_done
                            _p_db = _msr_done.get_coordination_db()
                            if _p_db is not None:
                                from nexichat.database.missed_reply_catchup import mark_pending_done_async
                                for _hid in handled_ids:
                                    await mark_pending_done_async(_p_db, bot_id=bot_id, chat_id=chat_id, message_id=_hid)
                        except Exception:
                            pass
                sent_mid = getattr(sent_obj, "id", None)
                if isinstance(sent_mid, int) and sent_mid > 0 and isinstance(chat_id, int):
                    try:
                        from nexichat.database.chatbot import track_sent_bot_reply
                        _actual_delivered = getattr(sent_obj, '_delivered_text', None) or reply_text
                        track_sent_bot_reply(chat_id, sent_mid, merged_text[:120], _actual_delivered)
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
            if sent_obj is not None and not _is_crisis_reply:
                await maybe_send_spontaneous_sticker(client, latest_msg, reply_text, bot_id=bot_id)
            return reply_text if sent_obj is not None else None
        except asyncio.CancelledError:
            if self.get_user_turn_version(bot_id, chat_id, _turn_uid) != _turn_ver:
                return None
            raise
        finally:
            if _cur_task is not None and _turn_uid > 0:
                _tset = self._active_user_tasks.get(_ukey)
                if _tset is not None:
                    _tset.discard(_cur_task)
                    if not _tset:
                        self._active_user_tasks.pop(_ukey, None)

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
        _media_caption = str(getattr(message, "caption", "") or "")
        _media_crisis = False
        if _media_caption:
            try:
                from nexichat.ai.safety_guards import detect_self_harm_crisis
                _media_crisis = bool(detect_self_harm_crisis(_media_caption))
            except Exception:
                _media_crisis = False
        lock = self._get_lock(key)
        async with lock:
            async with _acquire_global_send_lock(bscope):
                gap_s = 0.0 if (is_fast_test or _media_crisis) else float(TIMING_CONFIG.get("global_cross_chat_gap_s", 4.5))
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
            _persist_vivid_memory,
            _scoped_key,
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
                await _persist_vivid_memory(_scoped_key(user_id, bot_id), user_id, bot_id, mem, time.time())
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

    # W4-2: Crisis check runs BEFORE /ask cooldown so crisis prompts are never throttled
    from nexichat.ai.safety_guards import detect_self_harm_crisis
    if query_text and detect_self_harm_crisis(str(query_text)):
        await send_immediate_crisis_reply(
            client,
            message,
            str(query_text),
            bot_id=bot_id or 0,
            is_private=is_private_chat(message),
        )
        return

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
    response: Optional[str] = None
    try:
        response = str(await ai_fn(clean_query, user_name, **kw) or "mujhe abhi samajh nhi aaya ap firse pucho")
        chunks = [response[i : i + 3950] for i in range(0, len(response), 3950)] or [response]
        if status_msg:
            await safe_edit_text(status_msg, chunks[0], fallback_message=message)
        else:
            await safe_reply_text(message, chunks[0], quote=True)
        for extra in chunks[1:8]:
            await safe_reply_text(message, extra, quote=True)
    except Exception:
        if status_msg:
            await safe_edit_text(
                status_msg,
                "mujhe abhi samajh nhi aaya ap firse pucho 🌸",
                fallback_message=message,
            )
        raise


async def handle_forget_command(client: Any, message: Any, *, bot_id: Optional[Any] = None) -> None:
    """Shared /forget /newchat handler resetting the caller's own DM memory & vivid profile cleanly."""
    uid = message.from_user.id if getattr(message, "from_user", None) else None
    if not uid:
        await safe_reply_text(message, "❌ **Sirf personal users hi apni chat memory reset kar sakte hain.**", quote=True)
        return
    from nexichat.database.store_registry import forget_user_everywhere_async

    receipt = await forget_user_everywhere_async(uid, bot_id=bot_id, client=client)
    if bot_id in (None, "", 0, "0", "main"):
        try:
            from nexichat.storage_engine.user_graph import user_graph_store
            user_graph_store.clear_user(uid)
        except Exception:
            pass
    failed_stores: List[str] = list(receipt.get("failed") or [])
    if failed_stores or not receipt.get("ok"):
        await safe_reply_text(
            message,
            "⚠️ **Kuch memory stores clear nahi ho paaye — please ek baar dobara `/forget` try karo.**",
            quote=True,
        )
        return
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
    sender_id: Any = None,
    shield_bot_id: Optional[Any] = None,
    shield_is_stranger: bool = True,
    shield_stats: Optional[Dict[str, Any]] = None,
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

    # N3-23: Deduplicate broadcast target_ids while preserving order
    deduped_targets = list(dict.fromkeys(target_ids))
    ordered_ids, _skipped_q = prioritize_broadcast_targets(deduped_targets, sender_id=sender_id)
    eff_conc, eff_delay = get_adaptive_broadcast_params(default_concurrency=concurrency)
    _shield = None
    if shield_bot_id is not None:
        from nexichat.healing.userbot_shield import userbot_shield as _shield
    worker_count = 1 if _shield is not None else max(1, min(int(eff_conc), len(ordered_ids) or 1))
    sent = 0
    pinned = 0
    pruned = 0
    skipped_by_shield = 0
    shield_abort_reason = ""
    flood_hits_in_run = 0
    aborted_peer_flood = False
    aborted_shield = False
    target_iter = iter(ordered_ids)
    processed_count = 0

    def _is_peer_flood_err(err: Exception) -> bool:
        nm = type(err).__name__.lower()
        msg_u = str(err).upper()
        return "peerflood" in nm or "PEER_FLOOD" in msg_u

    def _is_bc_flood_wait_err(err: Exception) -> bool:
        try:
            from pyrogram.errors import FloodWait as _PyroFW
            if isinstance(_PyroFW, type) and issubclass(_PyroFW, BaseException):
                return isinstance(err, _PyroFW)
        except Exception:
            pass
        return False

    async def _one(tid: int) -> None:
        nonlocal sent, pinned, pruned, skipped_by_shield, shield_abort_reason
        nonlocal flood_hits_in_run, eff_delay, aborted_peer_flood, aborted_shield, processed_count
        if aborted_peer_flood or aborted_shield:
            return
        processed_count += 1
        if _shield is not None:
            _p_now, _p_rsn, _ = _shield.is_paused(shield_bot_id)
            if _p_now:
                aborted_shield = True
                shield_abort_reason = _p_rsn or "paused"
                skipped_by_shield += 1
                return
            _is_vip = False
            try:
                from nexichat.database.cold_store import has_userbot_acl
                _is_vip = bool(has_userbot_acl(shield_bot_id, tid, "vip"))
            except Exception:
                _is_vip = False
            _ok_sh, _sh_reason = _shield.allow_reply(
                shield_bot_id,
                is_vip=_is_vip,
                is_stranger=bool(shield_is_stranger and not _is_vip),
                user_id=tid,
            )
            if not _ok_sh:
                skipped_by_shield += 1
                if _sh_reason != "user_fair_share_cap":
                    aborted_shield = True
                    shield_abort_reason = str(_sh_reason or "shield_quota")
                return
        transient_retried = False
        try:
            try:
                m = await asyncio.wait_for(send_fn(tid), timeout=25.0)
            except Exception as first_err:
                if _is_peer_flood_err(first_err):
                    aborted_peer_flood = True
                    if _shield is not None:
                        _shield.record_safety_event(shield_bot_id, f"{type(first_err).__name__}: {first_err}")
                        _shield.pause_clone(shield_bot_id, "PeerFlood during broadcast", duration_s=1800.0)
                        shield_abort_reason = "peer_flood"
                    record_broadcast_target_outcome(tid, ok=False, sender_id=sender_id)
                    return
                if _is_bc_flood_wait_err(first_err):
                    wait_s = int(getattr(first_err, "value", 0) or 0)
                    flood_hits_in_run += 1
                    _, eff_delay = record_broadcast_floodwait(wait_s)
                    if _shield is not None:
                        _shield.record_flood_wait(shield_bot_id, max(1, wait_s))
                        _shield.pause_clone(
                            shield_bot_id,
                            f"Broadcast FloodWait ({wait_s}s)",
                            duration_s=max(float(wait_s) + 15.0, 60.0),
                        )
                        aborted_shield = True
                        shield_abort_reason = f"floodwait_{wait_s}s"
                        record_broadcast_target_outcome(tid, ok=False, sender_id=sender_id)
                        return
                    if wait_s > 200:
                        record_broadcast_target_outcome(tid, ok=False, sender_id=sender_id)
                        return
                    await asyncio.sleep(wait_s + 1)
                    if aborted_peer_flood:
                        return
                    m = await asyncio.wait_for(send_fn(tid), timeout=25.0)
                elif is_transient_broadcast_error(first_err):
                    transient_retried = True
                    await asyncio.sleep(0.15)
                    if aborted_peer_flood or aborted_shield:
                        return
                    m = await asyncio.wait_for(send_fn(tid), timeout=25.0)
                else:
                    raise
            if m is not None:
                sent += 1
                record_broadcast_target_outcome(tid, ok=True, sender_id=sender_id, transient_retried=transient_retried)
                if pin or pin_loud:
                    try:
                        await asyncio.wait_for(m.pin(disable_notification=(not pin_loud)), timeout=10.0)
                        pinned += 1
                    except Exception:
                        pass
            else:
                record_broadcast_target_outcome(tid, ok=False, sender_id=sender_id)
            if not aborted_peer_flood and not aborted_shield:
                await asyncio.sleep(eff_delay)
        except Exception as exc:
            if _is_peer_flood_err(exc):
                aborted_peer_flood = True
                if _shield is not None:
                    _shield.record_safety_event(shield_bot_id, f"{type(exc).__name__}: {exc}")
                    _shield.pause_clone(shield_bot_id, "PeerFlood during broadcast", duration_s=1800.0)
                    shield_abort_reason = "peer_flood"
            elif _is_bc_flood_wait_err(exc):
                wait_s = int(getattr(exc, "value", 0) or 0)
                flood_hits_in_run += 1
                _, eff_delay = record_broadcast_floodwait(wait_s)
                if _shield is not None:
                    _shield.record_flood_wait(shield_bot_id, max(1, wait_s))
                    _shield.pause_clone(
                        shield_bot_id,
                        f"Broadcast FloodWait ({wait_s}s)",
                        duration_s=max(float(wait_s) + 15.0, 60.0),
                    )
                    aborted_shield = True
                    shield_abort_reason = f"floodwait_{wait_s}s"
            was_pruned = False
            if prune_fn and type(exc).__name__ in _DEAD_PEER_ERR_NAMES:
                try:
                    await prune_fn(tid)
                    pruned += 1
                    was_pruned = True
                except Exception:
                    pass
            record_broadcast_target_outcome(tid, ok=False, pruned=was_pruned, sender_id=sender_id)

    async def _worker() -> None:
        while not aborted_peer_flood and not aborted_shield:
            try:
                tid = next(target_iter)
            except StopIteration:
                break
            await _one(tid)

    if ordered_ids:
        await asyncio.gather(*(_worker() for _ in range(worker_count)), return_exceptions=True)
    if _shield is not None and (aborted_shield or aborted_peer_flood):
        remaining_unprocessed = max(0, len(ordered_ids) - processed_count)
        skipped_by_shield += remaining_unprocessed
    if isinstance(shield_stats, dict):
        shield_stats["skipped_by_shield"] = int(skipped_by_shield)
        shield_stats["abort_reason"] = str(shield_abort_reason)
        shield_stats["aborted"] = bool(aborted_shield or aborted_peer_flood)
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

    # U3-2 / W4-8: Screen sender's OWN caption/raw_text for crisis (forwarded/third-party reel caption alone != sender crisis)
    _raw_cap = getattr(message, "caption", None)
    _media_caption = _raw_cap.strip() if isinstance(_raw_cap, str) else ""
    def _real_fwd(val: Any) -> bool:
        return val is not None and not isinstance(val, bool) and type(val).__name__ not in ("MagicMock", "AsyncMock", "NonCallableMagicMock")

    _is_forwarded_media = any(
        _real_fwd(getattr(message, attr, None))
        for attr in ("forward_from", "forward_from_chat", "forward_sender_name", "forward_origin", "forward_date")
    )
    _raw_t = raw_text.strip() if isinstance(raw_text, str) else ""
    # W4-8r: Forwarded media text/caption is third-party content, NOT sender's own crisis intent
    _own_media_text = "" if _is_forwarded_media else " ".join(x for x in (_media_caption, _raw_t) if x)
    if _own_media_text:
        from nexichat.ai.safety_guards import detect_crisis_language, detect_self_harm_crisis, get_crisis_support_reply
        if detect_self_harm_crisis(_own_media_text):
            _c_lang = detect_crisis_language(_own_media_text)
            _c_reply = get_crisis_support_reply(_c_lang)
            _sent_ok = await deliver_chat_reply(
                client,
                message,
                _c_reply,
                allow_typo_edit=False,
            )
            if _sent_ok:
                record_crisis_reply_delivered(bot_id=bot_id, chat_id=chat_id, user_id=user_id)
            return True

    if getattr(message, "sticker", None):
        ckey = (bot_id or 0, chat_id)
        min_gap = float(TIMING_CONFIG.get("sticker_min_gap_s", 45.0))
        if not is_private and min_gap > 0:
            min_gap = max(min_gap, 90.0)
        prev_fid, prev_ts = _last_sent_sticker_by_chat.get(ckey, ("", 0.0))
        if not is_private and chat_id is not None and min_gap > 0 and prev_ts > 0 and (time.monotonic() - prev_ts) < min_gap:
            return True

        from config import OWNER_ID
        from nexichat.ai.safety_guards import is_safe_sticker, is_safe_sticker_mood
        from nexichat.database.chatbot import detect_sticker_mood, get_mood_sticker, save_sticker
        reply_hint = (
            (getattr(getattr(message, "reply_to_message", None), "text", None)
             or getattr(getattr(message, "reply_to_message", None), "caption", None)
             or "").strip()
        )
        stk_emoji = getattr(message.sticker, "emoji", None) or ""
        stk_set = getattr(message.sticker, "set_name", None) or ""
        stk_emoji_s = stk_emoji if isinstance(stk_emoji, str) else ""
        stk_set_s = stk_set if isinstance(stk_set, str) else ""
        stk_mood = detect_sticker_mood(reply_hint or stk_emoji_s)
        stk_metadata_safe = is_safe_sticker_mood(stk_mood) and is_safe_sticker(
            message.sticker,
            emoji=stk_emoji_s,
            set_name=stk_set_s,
            mood=stk_mood,
            text_hint=reply_hint,
            require_emoji=False,
        )
        stk_is_safe = stk_metadata_safe and bool(stk_emoji_s.strip())
        # Never auto-save stranger or group stickers (prevents 18+/vulgar sticker poisoning); only owner-curated safe stickers allowed
        if stk_is_safe and user_id and int(user_id) == int(OWNER_ID):
            await save_sticker(
                message.sticker.file_id,
                client=log_client,
                bot_id=db_bot_id,
                mood=stk_mood,
                emoji=stk_emoji_s,
                set_name=stk_set_s,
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
            if await check_media_abuse_and_safety(
                client,
                message,
                db_bot_id=db_bot_id,
                user_id=int(user_id or 0),
                caption_text=reply_hint,
                media_obj=message.sticker,
                emoji=stk_emoji_s,
                set_name=stk_set_s,
                mood=stk_mood,
                explicit_hint=(not stk_metadata_safe),
            ):
                return
            try:
                from nexichat.database.chatbot import record_timeline_event_async
                if user_id and stk_is_safe:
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
            if not stk_is_safe:
                await send_natural_chat_reply(client, message, "ajeeb sa sticker tha, kuch likh ke bolo na", skip_read_wait=True)
                return
            bc_id = get_business_connection_id(message)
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
            _stk_acks = ("haha sahi sticker tha", "hehe cute sticker hai", "mast bheja ye", "acha sticker bheja")
            _prev_ack = _last_sent_sticker_by_chat.get((ckey, "ack"), ("", 0.0))[0]
            _ack_choices = [a for a in _stk_acks if a != _prev_ack] or list(_stk_acks)
            _picked_ack = random.choice(_ack_choices)
            _last_sent_sticker_by_chat[(ckey, "ack")] = (_picked_ack, time.monotonic())
            await send_natural_chat_reply(client, message, _picked_ack, skip_read_wait=True)

        await chat_turn_coordinator.process_media_turn(client, message, _handle_sticker, bot_id=bot_id)
        return True

    if getattr(message, "voice", None) or getattr(message, "audio", None):
        from nexichat.ai.engine import generate_voice_note_reply

        async def _handle_voice():
            # W4-8: Transcribe & screen voice for crisis BEFORE cadence delay so crisis voice notes get immediate support
            from nexichat.ai.safety_guards import is_canonical_crisis_reply
            v_reply = await generate_voice_note_reply(
                client,
                message,
                user_name,
                user_id=user_id,
                bot_id=db_bot_id,
                chat_id=None if is_private else chat_id,
            )
            if is_canonical_crisis_reply(v_reply):
                sent_ok = await deliver_chat_reply(client, message, v_reply, allow_typo_edit=False)
                if sent_ok:
                    record_crisis_reply_delivered(bot_id, chat_id, int(user_id or 0))
                return
            await run_media_cadence(client, message, bot_id=bot_id, text_hint=raw_text)
            await deliver_voice_turn_reply(client, message, v_reply, user_id=user_id, bot_id=bot_id)

        await chat_turn_coordinator.process_media_turn(client, message, _handle_voice, bot_id=bot_id)
        return True

    if getattr(message, "photo", None):
        from nexichat.ai.engine import generate_photo_vision_reply

        async def _handle_photo():
            try:
                from nexichat.ai.realism_guard import handle_explicit_media_turn as _rg_exp_media
                from nexichat.ai.safety_guards import detect_self_harm_crisis as _rg_is_crisis
                _is_exp_flag = bool(getattr(message, "is_explicit_media", False) or getattr(getattr(message, "photo", None), "is_explicit", False))
                _em = _rg_exp_media(db_bot_id, int(user_id or 0), is_explicit_media=_is_exp_flag, caption_text=raw_text or "", is_crisis=bool(raw_text and _rg_is_crisis(raw_text)))
                if _em.get("handled"):
                    if _em.get("reply"):
                        await send_natural_chat_reply(client, message, _em["reply"], skip_read_wait=True)
                    return
            except Exception:
                pass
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

        async def _handle_video():
            if await check_media_abuse_and_safety(
                client,
                message,
                db_bot_id=db_bot_id,
                user_id=int(user_id or 0),
                caption_text=raw_text,
                media_obj=message.video,
            ):
                return
            await deliver_video_or_gif_turn(client, message, get_video_reply(raw_text), bot_id=bot_id, caption_hint=raw_text)

        await chat_turn_coordinator.process_media_turn(
            client,
            message,
            _handle_video,
            bot_id=bot_id,
        )
        return True

    if getattr(message, "video_note", None):
        from nexichat.ai.engine import generate_voice_note_reply, get_video_note_reply
        from nexichat.ai.safety_guards import is_canonical_crisis_reply

        async def _handle_video_note():
            # W4-8r: Screen video_note audio via transcription; deliver crisis reply or owner alert + safe fallback on failure
            vn_reply = await generate_voice_note_reply(
                client,
                message,
                user_name,
                user_id=user_id,
                bot_id=db_bot_id,
                chat_id=None if is_private else chat_id,
                media_label="video note",
            )
            if is_canonical_crisis_reply(vn_reply):
                sent_ok = await deliver_chat_reply(client, message, vn_reply, allow_typo_edit=False)
                if sent_ok:
                    record_crisis_reply_delivered(bot_id, chat_id, int(user_id or 0))
                return
            if "14416" in (vn_reply or ""):
                await deliver_chat_reply(client, message, vn_reply, allow_typo_edit=False)
                return
            if await check_media_abuse_and_safety(
                client,
                message,
                db_bot_id=db_bot_id,
                user_id=int(user_id or 0),
                caption_text=raw_text,
                media_obj=message.video_note,
            ):
                return
            await deliver_video_or_gif_turn(client, message, vn_reply or get_video_note_reply(), bot_id=bot_id, caption_hint="video note")

        await chat_turn_coordinator.process_media_turn(client, message, _handle_video_note, bot_id=bot_id)
        return True

    if getattr(message, "animation", None):
        from nexichat.ai.engine import get_animation_reply

        async def _handle_animation():
            if await check_media_abuse_and_safety(
                client,
                message,
                db_bot_id=db_bot_id,
                user_id=int(user_id or 0),
                caption_text=raw_text,
                media_obj=message.animation,
            ):
                return
            await deliver_video_or_gif_turn(client, message, get_animation_reply(raw_text), bot_id=bot_id, caption_hint=raw_text)

        await chat_turn_coordinator.process_media_turn(
            client,
            message,
            _handle_animation,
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
    return await get_business_connection(clean_cid, bot_id=bot_id)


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
    try:
        conn = await get_business_connection(bc_id, bot_id=bot_id)
    except Exception:
        return False
    if not conn:
        # N3-7: Fail closed when business connection is unknown/unverified
        return False
    if not conn.get("is_enabled", False) or not conn.get("can_reply", False):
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
    conn = await get_business_connection(bc_id, bot_id=bot_id)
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
        _cfg_oid = int(getattr(_cfg, "OWNER_ID", 0) or 0)
        is_privileged = bool(uid and int(uid) > 0 and ((_cfg_oid > 0 and int(uid) == _cfg_oid) or int(uid) in (getattr(_cfg, "SUDOERS", None) or ())))
        if is_privileged:
            cnt = clear_business_owner_takeovers()
        else:
            cnt = 0
            active_bcs = {k[0] for k in list(_business_owner_pause.keys())}
            for bc in active_bcs:
                _me_id = getattr(getattr(client, 'me', None), 'id', None)
                _eff_bid = bot_id if bot_id is not None else (_me_id if isinstance(_me_id, int) and not isinstance(_me_id, bool) else None)
                conn = await get_business_connection(bc, bot_id=_eff_bid)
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


async def maybe_handle_game_crisis(client: Any, message: Any) -> bool:
    """W4-5: Screen game command args + replied message for self-harm crisis BEFORE any gate/cooldown."""
    try:
        from nexichat.ai.safety_guards import detect_self_harm_crisis
        from nexichat.utils.tg_compat import safe_get_me
        parts = []
        raw_txt = (getattr(message, "text", None) or getattr(message, "caption", None) or "").strip()
        if raw_txt:
            parts.append(raw_txt)
        rep = getattr(message, "reply_to_message", None)
        if rep is not None:
            rep_txt = (getattr(rep, "text", None) or getattr(rep, "caption", None) or "").strip()
            if rep_txt:
                parts.append(rep_txt)
        crisis_text = ""
        for p in parts:
            if detect_self_harm_crisis(p):
                crisis_text = p
                break
        if not crisis_text and len(parts) > 1:
            joined = " ".join(parts)
            if detect_self_harm_crisis(joined):
                crisis_text = joined
        if not crisis_text:
            # F5: Silence commands during active stop cooldown (crisis already checked above!)
            try:
                from nexichat.ai.stop_forget_guard import should_silence_command_in_cooldown
                _me_cd = getattr(client, "me", None)
                if _me_cd is None:
                    try:
                        _me_cd = await safe_get_me(client)
                    except Exception:
                        _me_cd = None
                _cd_bid = getattr(_me_cd, "id", 0) or 0
                _cd_cid = getattr(getattr(message, "chat", None), "id", 0) or 0
                _cd_uid = getattr(getattr(message, "from_user", None), "id", 0) or 0
                if _cd_uid and should_silence_command_in_cooldown(_cd_bid, _cd_cid, _cd_uid, raw_txt):
                    return True
            except Exception:
                pass
            return False
        me = None
        try:
            me = await safe_get_me(client)
        except Exception:
            me = None
        chat_type_s = str(getattr(getattr(message, "chat", None), "type", "")).lower()
        is_priv = chat_type_s.endswith("private")
        await send_immediate_crisis_reply(
            client,
            message,
            crisis_text,
            bot_id=getattr(me, "id", 0) or 0,
            is_private=is_priv,
        )
        return True
    except Exception:
        return False


async def maybe_handle_game_callback_crisis(client: Any, query: Any) -> bool:
    """W4-5: Screen game callback message + replied message + callback data for self-harm crisis."""
    try:
        from nexichat.ai.safety_guards import detect_self_harm_crisis
        from nexichat.utils.tg_compat import safe_answer_callback, safe_get_me
        parts = []
        q_data = (getattr(query, "data", None) or "").strip()
        if q_data:
            parts.append(q_data)
        q_msg = getattr(query, "message", None)
        if q_msg is not None:
            m_txt = (getattr(q_msg, "text", None) or getattr(q_msg, "caption", None) or "").strip()
            if m_txt:
                parts.append(m_txt)
            rep = getattr(q_msg, "reply_to_message", None)
            if rep is not None:
                r_txt = (getattr(rep, "text", None) or getattr(rep, "caption", None) or "").strip()
                if r_txt:
                    parts.append(r_txt)
        crisis_text = ""
        for p in parts:
            if detect_self_harm_crisis(p):
                crisis_text = p
                break
        if not crisis_text:
            return False
        try:
            await safe_answer_callback(query, "Please check the support helpline.", show_alert=False)
        except Exception:
            pass
        if q_msg is not None:
            me = None
            try:
                me = await safe_get_me(client)
            except Exception:
                me = None
            chat_type_s = str(getattr(getattr(q_msg, "chat", None), "type", "")).lower()
            is_priv = chat_type_s.endswith("private")
            uid = getattr(getattr(query, "from_user", None), "id", None)
            await send_immediate_crisis_reply(
                client,
                q_msg,
                crisis_text,
                bot_id=getattr(me, "id", 0) or 0,
                is_private=is_priv,
                user_id=uid,
            )
        return True
    except Exception:
        return False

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
  Ye file Telegram ko hi hamara PRIMARY CLOUD DATABASE banati hai!
  
Telegram Database kyu use karte hain?
  1. Telegram har bot/channel/group ko 1000+ GB ka unlimited cloud storage deta hai.
  2. MongoDB free tier sirf 512MB deta hai. Agar MongoDB down ho jaye ya limit
     cross ho jaye, toh bhi Telegram Database hamesha 100% active rehta hai!
  3. Jo bhi naya user bot start karta hai (#NEW_USER), group join karta hai (#NEW_CHAT),
     ya koi naya sawal-jawab learn hota hai (#QA_LEARNED, #REPLY_LEARNED),
     ye turant Telegram database channel/group me post kar deta hai.
  4. Jab bot dobara Koyeb par restart hota hai, toh sync_database_from_telegram()
     chal kar channel se sabhi purani memories ko memory me load kar leta hai!
================================================================================
"""

import re
import io
import gzip
import json
import logging
import asyncio
from datetime import datetime
from typing import Optional, List, Any, Dict, Tuple
from pyrogram import Client
from pyrogram.errors import FloodWait
from pyrogram.types import User, Chat
import config
from nexichat.core.tg_compat import (
    clean_handle,
    is_userbot_me,
    normalize_peer,
    redact_secrets,
    safe_send_message,
    track_task,
)

logger = logging.getLogger(__name__)


def get_db_chats() -> List[str]:
    """
    Return clean list of unique target chats strictly for Telegram DB storage.
    NEVER sends logs to Support Group or Updates Channel.
    """
    raw_targets = []

    # 1. Dedicated Central Database Channel (Primary storage)
    db_channel = getattr(config, "DATABASE_CHANNEL", None)
    if db_channel and str(db_channel).strip():
        raw_targets.append(str(db_channel).strip())

    # 2. Dedicated Central Database Group (Fallback storage if channel is unavailable)
    db_group = getattr(config, "DATABASE_GROUP", None)
    if db_group and str(db_group).strip():
        raw_group = str(db_group).strip()
        raw_targets.append(raw_group)
        if clean_handle(raw_group, "") == "-1004415957871":
            raw_targets.append("chatbotsaved")

    custom_db = getattr(config, "DATABASE_CHAT", None)
    if custom_db and str(custom_db).strip():
        raw_targets.append(str(custom_db).strip())

    # Fallback only if no database target is configured
    if not raw_targets:
        raw_targets.append("Yaarwinprofits")

    # Clean and deduplicate while preserving order
    clean_targets = []
    seen = set()
    for item in raw_targets:
        c = clean_handle(item, "")
        if c and c.lower() not in seen:
            seen.add(c.lower())
            clean_targets.append(c)

    return clean_targets


async def _dispatch_to_chat_ref(
    client: Client,
    chat_target: Any,
    text: Optional[str] = None,
    sticker_file_id: Optional[str] = None,
    allow_text_only_if_sticker_fails: bool = False,
) -> Optional[Tuple[Any, int]]:
    """Dispatch text or sticker to a target chat and return (chat_target, message_id) on success."""
    sent_id = 0
    delivered = False
    try:
        if sticker_file_id:
            try:
                sent_stk = await client.send_sticker(chat_target, sticker_file_id)
                sid = getattr(sent_stk, "id", None)
                if isinstance(sid, int) and sid > 0:
                    sent_id = sid
                delivered = True
            except Exception as st_err:
                if not allow_text_only_if_sticker_fails:
                    raise
                logger.debug(f"Sticker fallback skipped on {chat_target}: {st_err}")
        if text:
            sent_msg = await safe_send_message(client, chat_target, text, disable_web_page_preview=True)
            mid = getattr(sent_msg, "id", None)
            if isinstance(mid, int) and mid > 0:
                sent_id = mid
            delivered = True
    except FloodWait as fw:
        wait_s = int(getattr(fw, "value", 1))
        if wait_s <= 10:
            await asyncio.sleep(wait_s + 1)
            try:
                if text:
                    sent_msg = await safe_send_message(client, chat_target, text, disable_web_page_preview=True)
                    mid = getattr(sent_msg, "id", None)
                    return (chat_target, mid if isinstance(mid, int) else 0)
            except Exception:
                pass
        return None
    except Exception as e:
        logger.debug(f"Dispatch error with client to {chat_target}: {e}")
        return None
    return (chat_target, sent_id) if delivered else None


async def _dispatch_to_chat(
    client: Client,
    chat_target: Any,
    text: Optional[str] = None,
    sticker_file_id: Optional[str] = None,
    allow_text_only_if_sticker_fails: bool = False,
) -> bool:
    """Boolean wrapper over _dispatch_to_chat_ref for backwards compatibility."""
    return (await _dispatch_to_chat_ref(
        client,
        chat_target,
        text=text,
        sticker_file_id=sticker_file_id,
        allow_text_only_if_sticker_fails=allow_text_only_if_sticker_fails,
    )) is not None


async def send_to_telegram_db(
    client: Optional[Client],
    text: str,
    sticker_file_id: Optional[str] = None,
) -> Optional[Tuple[Any, int]]:
    """
    Safely sends a database entry to Telegram central database channel or group.
    Returns (chat_target, message_id) so callers can store lightweight Telegram archive pointers.
    """
    from nexichat import nexichat as main_app

    targets = get_db_chats()
    for target_clean in targets:
        chat_target = normalize_peer(target_clean)

        ref = None

        # Attempt 1: Try with caller client (if provided)
        if client:
            try:
                ref = await _dispatch_to_chat_ref(client, chat_target, text=text, sticker_file_id=sticker_file_id)
            except Exception:
                ref = None

        # Attempt 2: Fallback to main_app so all clones still archive reliably
        if ref is None and main_app and getattr(main_app, "is_connected", False):
            try:
                ref = await _dispatch_to_chat_ref(
                    main_app,
                    chat_target,
                    text=text,
                    sticker_file_id=sticker_file_id,
                    allow_text_only_if_sticker_fails=True,
                )
            except Exception as fe:
                logger.debug(f"Main bot fallback dispatch failed to {chat_target}: {fe}")

        # Attempt 3: Fallback username when default numeric group fails with PeerIdInvalid
        if ref is None and isinstance(chat_target, int) and target_clean == "-1004415957871":
            for fallback_name in ["chatbotsaved", "Yaarwinprofits"]:
                try:
                    if main_app and getattr(main_app, "is_connected", False):
                        ref = await _dispatch_to_chat_ref(
                            main_app,
                            fallback_name,
                            text=text,
                            sticker_file_id=sticker_file_id,
                            allow_text_only_if_sticker_fails=True,
                        )
                        if ref is not None:
                            break
                except Exception:
                    pass

        if ref is not None:
            return ref
    return None


async def fetch_telegram_messages_by_ids(
    chat_target: Any,
    msg_ids: List[int],
    *,
    client: Optional[Client] = None,
) -> List[Any]:
    """
    Retrieve specific stored messages directly from Telegram Cloud DB by exact message IDs.
    Works for BOTH Bot accounts and Userbots (up to 200 messages per RPC call).
    """
    clean_ids = [int(mid) for mid in msg_ids if isinstance(mid, int) and mid > 0]
    if not clean_ids or not chat_target:
        return []

    from nexichat import nexichat as main_app

    target_peer = normalize_peer(chat_target)
    candidates: List[Client] = []
    if client and getattr(client, "get_messages", None):
        candidates.append(client)
    if main_app and main_app is not client and getattr(main_app, "is_connected", False):
        candidates.append(main_app)

    for cli in candidates:
        try:
            fetched: List[Any] = []
            for start in range(0, len(clean_ids), 200):
                chunk = clean_ids[start : start + 200]
                res = await cli.get_messages(target_peer, message_ids=chunk)
                if isinstance(res, list):
                    fetched.extend(m for m in res if m and getattr(m, "empty", False) is not True)
                elif res and getattr(res, "empty", False) is not True:
                    fetched.append(res)
            if fetched:
                return fetched
        except Exception as e:
            logger.debug(f"get_messages from Telegram DB {target_peer} failed: {e}")
    return []


async def upload_memory_snapshot_to_telegram(
    client: Optional[Client],
    snapshot_payload: Dict[str, Any],
    *,
    label: str = "RAM Offload Snapshot",
) -> Optional[Tuple[Any, int]]:
    """
    Upload a gzip-compressed JSON knowledge/memory snapshot directly to Telegram DB channel
    so Koyeb RAM can be freed safely without losing learned chats or Q&A.
    """
    if not snapshot_payload:
        return None

    from nexichat import nexichat as main_app

    raw_bytes = gzip.compress(json.dumps(snapshot_payload, ensure_ascii=False).encode("utf-8"))
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    caption = redact_secrets(
        f"✦ **#DATABASE #MEMORY_SNAPSHOT** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷️ **Label:** {label}\n"
        f"📦 **Items:** `replies={len(snapshot_payload.get('replies', []))}, qa={len(snapshot_payload.get('qa', {}))}, profiles={len(snapshot_payload.get('profiles', []))}`\n"
        f"📅 **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )

    clients_to_try: List[Client] = []
    if main_app and getattr(main_app, "is_connected", False) and hasattr(main_app, "send_document"):
        clients_to_try.append(main_app)
    if client and client is not main_app and hasattr(client, "send_document"):
        clients_to_try.append(client)

    for target_clean in get_db_chats():
        peer = normalize_peer(target_clean)
        for cli in clients_to_try:
            try:
                bio = io.BytesIO(raw_bytes)
                bio.name = f"anshika_memory_{ts}.json.gz"
                sent = await cli.send_document(peer, document=bio, caption=caption)
                mid = getattr(sent, "id", None)
                return (peer, mid if isinstance(mid, int) else 0)
            except Exception as e:
                logger.debug(f"Snapshot upload skipped on {peer}: {e}")
    return None


def _get_bot_source_label(client: Optional[Client]) -> str:
    """Format bot source label for database records."""
    if not client:
        return "Anshika (Central DB)"
    bot_user = getattr(client, "me", None)
    if bot_user:
        uname = bot_user.username
        if uname:
            return f"@{uname}"
        return bot_user.first_name or f"Bot ({bot_user.id})"
    return "VIP Bot"


async def log_user_to_telegram(client: Optional[Client], user: User):
    """Save/log new user to Telegram database channel/group."""
    if not user:
        return
    bot_label = _get_bot_source_label(client)
    text = (
        f"✦ **#DATABASE #NEW_USER** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 **Bot:** {bot_label}\n"
        f"👤 **Name:** {user.first_name or 'User'}\n"
        f"🆔 **ID:** `{user.id}`\n"
        f"🔗 **Username:** @{user.username or 'No Username'}\n"
        f"📅 **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )
    await send_to_telegram_db(client, text)


async def log_chat_to_telegram(client: Optional[Client], chat: Chat):
    """Save/log new group/chat to Telegram database channel/group."""
    if not chat:
        return
    bot_label = _get_bot_source_label(client)
    text = (
        f"✦ **#DATABASE #NEW_CHAT** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 **Bot:** {bot_label}\n"
        f"👥 **Title:** {chat.title or 'Unknown Chat'}\n"
        f"🆔 **ID:** `{chat.id}`\n"
        f"🔗 **Type:** {chat.type}\n"
        f"📅 **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )
    await send_to_telegram_db(client, text)


async def log_qa_to_telegram(client: Optional[Client], question: str, answer: str):
    """Save learned question & answer to Telegram database channel/group."""
    if not question or not answer:
        return
    bot_label = _get_bot_source_label(client)
    q_safe = redact_secrets(question)
    a_safe = redact_secrets(answer)
    text = (
        f"✦ **#DATABASE #QA_LEARNED** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 **Bot:** {bot_label}\n"
        f"❓ **Question:** {q_safe}\n"
        f"💡 **Answer:** {a_safe}\n"
        f"🧠 **Learned By:** AI Collective Memory\n"
        f"📅 **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )
    await send_to_telegram_db(client, text)


async def log_reply_to_telegram(client: Optional[Client], word: str, reply_type: str, content: str):
    """Save learned word-reply to Telegram database channel/group."""
    if not word or not content:
        return
    bot_label = _get_bot_source_label(client)
    w_safe = redact_secrets(word)
    c_safe = redact_secrets(content)
    text = (
        f"✦ **#DATABASE #REPLY_LEARNED** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 **Bot:** {bot_label}\n"
        f"💬 **Trigger:** {w_safe}\n"
        f"🔁 **Type:** {reply_type}\n"
        f"📝 **Content:** {c_safe}\n"
        f"📅 **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )
    await send_to_telegram_db(client, text)


_DM_UPLOAD_BUFFERS: Dict[Tuple[Any, int], Dict[str, Any]] = {}
_DM_UPLOAD_TIMERS: Dict[Tuple[Any, int], asyncio.Task] = {}


def _format_dm_transcript_block(
    user_id: int,
    user_name: str,
    turns: List[Dict[str, Any]],
    *,
    bot_id: Optional[Any] = None,
    bot_label: str = "Anshika",
    topics: Optional[List[str]] = None,
    facts: Optional[List[str]] = None,
    summary: str = "",
) -> str:
    """Format a compact, parseable DM transcript entry for Telegram DB channel backup."""
    safe_name = redact_secrets((user_name or "Friend").replace("\n", " ").strip())[:60]
    bot_id_str = str(bot_id) if bot_id is not None else "main"
    topics_str = ", ".join(topics[:6]) if topics else "general"
    facts_str = "; ".join(redact_secrets(f) for f in (facts or [])[:5]) or "none"
    summary_str = redact_secrets((summary or "").replace("\n", " ").strip())[:240]

    lines = []
    for turn in turns[-12:]:
        speaker = "User" if turn.get("role") == "user" else "Anshika"
        raw_t = str(turn.get("text") or "").replace("\n", " ").strip()
        if not raw_t:
            continue
        lines.append(f"{speaker}: {redact_secrets(raw_t)[:220]}")

    transcript_body = "\n".join(lines)
    if len(transcript_body) > 2600:
        transcript_body = transcript_body[-2600:]

    header = (
        f"✦ **#DATABASE #DM_CHAT** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 **Bot:** {bot_label}\n"
        f"🆔 **BotID:** `{bot_id_str}`\n"
        f"👤 **User:** {safe_name}\n"
        f"🆔 **UserID:** `{user_id}`\n"
        f"🏷️ **Topics:** {topics_str}\n"
        f"📌 **Facts:** {facts_str}\n"
    )
    if summary_str:
        header += f"🧠 **Summary:** {summary_str}\n"
    header += (
        f"💬 **Transcript:**\n"
        f"{transcript_body}\n"
        f"📅 **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )
    return header


async def log_dm_chat_to_telegram(
    client: Optional[Client],
    user_id: int,
    user_name: str,
    turns: List[Dict[str, Any]],
    *,
    bot_id: Optional[Any] = None,
    topics: Optional[List[str]] = None,
    facts: Optional[List[str]] = None,
    summary: str = "",
) -> Optional[Tuple[Any, int]]:
    """Upload a structured user DM chat transcript safely to Telegram DB channel and index msg_id."""
    if not user_id or not turns:
        return None

    bot_label = _get_bot_source_label(client)
    dispatch_client = client
    me = getattr(client, "me", None) if client else None
    if is_userbot_me(me):
        # Use main bot via send_to_telegram_db fallback so ID clones never fail channel write permissions
        dispatch_client = None

    text = _format_dm_transcript_block(
        user_id,
        user_name,
        turns,
        bot_id=bot_id,
        bot_label=bot_label,
        topics=topics,
        facts=facts,
        summary=summary,
    )
    ref = await send_to_telegram_db(dispatch_client, text)
    if ref and ref[1] > 0:
        try:
            from nexichat.database.chatbot import register_dm_telegram_ref
            await register_dm_telegram_ref(user_id, ref[0], ref[1], bot_id=bot_id)
        except Exception:
            pass
    return ref


async def flush_dm_chat_upload(key: Tuple[Any, int]) -> None:
    """Flush one buffered user's DM transcript to Telegram DB channel."""
    timer = _DM_UPLOAD_TIMERS.pop(key, None)
    if timer and not timer.done() and timer is not asyncio.current_task():
        timer.cancel()

    buf = _DM_UPLOAD_BUFFERS.pop(key, None)
    if not buf or not buf.get("turns"):
        return

    bot_id, user_id = key
    try:
        from nexichat.database.chatbot import get_vivid_user_memory
        mem = await get_vivid_user_memory(user_id, bot_id=bot_id)
        await log_dm_chat_to_telegram(
            buf.get("client"),
            user_id,
            buf.get("user_name") or mem.get("name") or "Friend",
            buf["turns"],
            bot_id=bot_id,
            topics=mem.get("topics") or [],
            facts=mem.get("facts") or [],
            summary=mem.get("last_summary") or "",
        )
    except Exception as e:
        logger.debug(f"DM chat upload flush notice: {e}")


async def flush_all_dm_chat_uploads() -> None:
    """Flush all pending DM chat upload buffers cleanly."""
    for key in list(_DM_UPLOAD_BUFFERS.keys()):
        await flush_dm_chat_upload(key)


def queue_dm_chat_upload(
    user_id: int,
    role: str,
    text: str,
    *,
    user_name: str = "",
    bot_id: Optional[Any] = None,
    client: Optional[Client] = None,
    idle_seconds: float = 60.0,
    batch_limit: int = 6,
) -> None:
    """
    Buffer DM turns per (bot_id, user_id) and upload clean transcripts to Telegram DB channel
    every batch_limit turns or after idle_seconds without causing Telegram FloodWait.
    """
    if not user_id or not text or not text.strip():
        return

    key = (bot_id, int(user_id))
    if len(_DM_UPLOAD_BUFFERS) > 300 and key not in _DM_UPLOAD_BUFFERS:
        try:
            oldest = next(iter(_DM_UPLOAD_BUFFERS))
            _DM_UPLOAD_BUFFERS.pop(oldest, None)
        except Exception:
            pass

    buf = _DM_UPLOAD_BUFFERS.setdefault(
        key,
        {"turns": [], "user_name": user_name or "Friend", "client": client},
    )
    if user_name:
        buf["user_name"] = user_name
    if client is not None:
        buf["client"] = client
    buf["turns"].append({"role": role, "text": text.strip()})

    if len(buf["turns"]) >= batch_limit:
        track_task(flush_dm_chat_upload(key), name=f"dm_upload_{user_id}")
        return

    prev_timer = _DM_UPLOAD_TIMERS.pop(key, None)
    if prev_timer and not prev_timer.done():
        prev_timer.cancel()

    async def _delayed_flush(target_key=key, wait_s=idle_seconds):
        try:
            await asyncio.sleep(wait_s)
            await flush_dm_chat_upload(target_key)
        except asyncio.CancelledError:
            return

    try:
        _DM_UPLOAD_TIMERS[key] = track_task(_delayed_flush(), name=f"dm_idle_{user_id}")
    except RuntimeError:
        pass


async def log_sticker_to_telegram(client: Optional[Client], sticker_file_id: str):
    """Save learned sticker to Telegram database channel/group."""
    if not sticker_file_id:
        return
    bot_label = _get_bot_source_label(client)
    text = (
        f"✦ **#DATABASE #STICKER_LEARNED** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 **Bot:** {bot_label}\n"
        f"🎨 **Sticker ID:** `{sticker_file_id}`\n"
        f"📅 **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )
    await send_to_telegram_db(client, text, sticker_file_id=sticker_file_id)


def _strip_header_md(val: str) -> str:
    """Strip only leading closing bold markers left after splitting '**Field:** value'."""
    s = val.strip()
    if s.startswith("**"):
        s = s[2:].strip()
    return s


def _parse_multiline_fields(text: str, field_names: List[str]) -> dict:
    """Parse structured fields (including multiline values) from logged Telegram DB messages."""
    parsed = {}
    current_key = None
    lines = text.split("\n")
    for line in lines:
        line_s = line.strip()
        if line_s.startswith("━") or line_s.startswith("✦"):
            current_key = None
            continue
        if current_key == "transcript":
            meta_prefix = line_s.lstrip("🤖🧠📅*• \t").lower()
            if meta_prefix.startswith(("date:", "**date:", "learned by:", "bot:")):
                current_key = None
            elif line_s:
                parsed[current_key] = (parsed.get(current_key, "") + "\n" + line_s).strip()
            continue
        matched_key = None
        for fname in field_names:
            # Matches e.g. '❓ **Question:** foo' or 'Question: foo' or 'Q: foo'
            m = re.search(rf"(?:^|\*\*|\s){re.escape(fname)}:", line_s, re.IGNORECASE)
            if m:
                matched_key = fname.lower()
                val = _strip_header_md(line_s[m.end():])
                parsed[matched_key] = val
                break
        if matched_key:
            current_key = matched_key
        elif current_key and line_s:
            # Ignore trailing metadata lines only when they appear at line start
            meta_prefix = line_s.lstrip("🤖🧠📅*• \t").lower()
            if meta_prefix.startswith(("learned by:", "date:", "bot:")):
                current_key = None
            else:
                parsed[current_key] = (parsed[current_key] + "\n" + line_s).strip()
    return parsed


def parse_dm_chat_block(msg_text: str) -> Optional[Dict[str, Any]]:
    """Shared parser for #DATABASE #DM_CHAT messages stored in Telegram DB channel."""
    if not msg_text or "#dm_chat" not in msg_text.lower():
        return None
    fields = _parse_multiline_fields(
        msg_text,
        ["bot", "botid", "user", "userid", "topics", "facts", "summary", "transcript"],
    )
    raw_uid = re.sub(r"[^0-9]", "", fields.get("userid") or "")
    if not raw_uid:
        return None
    raw_bid = (fields.get("botid") or "").strip("` ").lower()
    parsed_bid: Optional[Any] = None
    if raw_bid and raw_bid not in ("main", "none"):
        parsed_bid = int(raw_bid) if raw_bid.lstrip("-").isdigit() else raw_bid
    transcript_raw = fields.get("transcript") or ""
    parsed_turns: List[Dict[str, Any]] = []
    for line in transcript_raw.split("\n"):
        s = line.strip()
        low = s.lower()
        if low.startswith("user:"):
            val = s[5:].strip()
            if val:
                parsed_turns.append({"role": "user", "text": val})
        elif low.startswith("anshika:"):
            val = s[8:].strip()
            if val:
                parsed_turns.append({"role": "anshika", "text": val})
    if not parsed_turns:
        return None
    topics_list = [
        t.strip() for t in (fields.get("topics") or "").split(",")
        if t.strip() and t.strip().lower() != "general"
    ]
    facts_list = [
        f.strip() for f in (fields.get("facts") or "").split(";")
        if f.strip() and f.strip().lower() != "none"
    ]
    return {
        "user_id": int(raw_uid),
        "bot_id": parsed_bid,
        "user_name": (fields.get("user") or "Friend").strip(),
        "turns": parsed_turns,
        "topics": topics_list,
        "facts": facts_list,
        "summary": (fields.get("summary") or "").strip(),
    }


async def sync_database_from_telegram(client: Client, limit: int = 200):
    """
    Synchronizes memories from Telegram Database group & channel into RAM:
    Restores Q&A cache, word replies, stickers, and served users/chats.
    Note: Telegram Bot API forbids bot accounts from calling get_chat_history.
    Third-party user clones are never hijacked for central DB syncing.
    """
    if not client:
        return

    from nexichat.database.chatbot import (
        save_qa_pair,
        save_chat_reply,
        save_sticker,
        restore_dm_chat_from_telegram,
    )
    from nexichat.database.users import add_served_user
    from nexichat.database.chats import add_served_chat

    # Telegram forbids bot accounts from calling messages.getHistory (BOT_METHOD_INVALID).
    # Keep test mocks working (MagicMock.me.is_bot is not a bool instance).
    sync_client = client
    me = getattr(client, "me", None)
    if me is not None and isinstance(getattr(me, "is_bot", None), bool) and me.is_bot:
        logger.debug("Telegram Cloud DB history sync skipped: Bot accounts cannot call get_chat_history.")
        return

    qa_count = 0
    replies_count = 0
    stickers_count = 0
    dm_count = 0

    targets = get_db_chats()
    for target in targets:
        try:
            chat_target = normalize_peer(target)
            if not chat_target:
                continue

            history_msgs = []
            async for msg in sync_client.get_chat_history(chat_target, limit=limit):
                history_msgs.append(msg)

            # Process oldest-to-newest so latest entries take precedence
            for msg in reversed(history_msgs):
                # 1. Stickers
                if getattr(msg, "sticker", None) and getattr(msg.sticker, "file_id", None):
                    await save_sticker(msg.sticker.file_id, client=None)
                    stickers_count += 1

                # 2. Text / caption logs
                msg_text = getattr(msg, "text", None) or getattr(msg, "caption", None) or ""
                if msg_text:
                    text_lower = msg_text.lower()

                    # Restoring backed-up DM chat history & user memory
                    if "#dm_chat" in text_lower:
                        parsed_dm = parse_dm_chat_block(msg_text)
                        if parsed_dm:
                            await restore_dm_chat_from_telegram(
                                parsed_dm["user_id"],
                                parsed_dm["user_name"],
                                parsed_dm["turns"],
                                topics=parsed_dm["topics"],
                                facts=parsed_dm["facts"],
                                summary=parsed_dm["summary"],
                                bot_id=parsed_dm["bot_id"],
                            )
                            dm_count += 1

                    # Standard #QA_LEARNED format
                    elif "#qa_learned" in text_lower:
                        fields = _parse_multiline_fields(msg_text, ["question", "answer"])
                        q_match = fields.get("question")
                        a_match = fields.get("answer")
                        if q_match and a_match:
                            await save_qa_pair(q_match, a_match, client=None, source="ai")
                            qa_count += 1

                    # Standard #REPLY_LEARNED format
                    elif "#reply_learned" in text_lower:
                        fields = _parse_multiline_fields(msg_text, ["trigger", "type", "content"])
                        w_match = fields.get("trigger")
                        t_match = fields.get("type") or "text"
                        c_match = fields.get("content")
                        if w_match and c_match:
                            await save_chat_reply(w_match, t_match, c_match, client=None, source="group")
                            replies_count += 1

                    # Manual training pair format (highest priority: manual=3)
                    elif ("q:" in text_lower or "question:" in text_lower) and ("a:" in text_lower or "answer:" in text_lower):
                        fields = _parse_multiline_fields(msg_text, ["q", "question", "a", "answer"])
                        q_match = fields.get("question") or fields.get("q")
                        a_match = fields.get("answer") or fields.get("a")
                        if q_match and a_match:
                            await save_qa_pair(q_match, a_match, client=None, source="manual")
                            qa_count += 1

                    # Manual trigger format (highest priority: manual=3)
                    elif "trigger:" in text_lower and "reply:" in text_lower:
                        fields = _parse_multiline_fields(msg_text, ["trigger", "reply"])
                        w_match = fields.get("trigger")
                        c_match = fields.get("reply")
                        if w_match and c_match:
                            await save_chat_reply(w_match, "text", c_match, client=None, source="manual")
                            replies_count += 1

                    # Track served users from logs (works with or without backticks)
                    elif "#new_user" in text_lower:
                        for line in msg_text.split("\n"):
                            m = re.search(r"id:\s*(?:\*\*)?`?(\d+)`?", line, re.IGNORECASE)
                            if m:
                                await add_served_user(int(m.group(1)))

                    # Track served chats from logs (works with or without backticks)
                    elif "#new_chat" in text_lower:
                        for line in msg_text.split("\n"):
                            m = re.search(r"id:\s*(?:\*\*)?`?(-\d+|\d+)`?", line, re.IGNORECASE)
                            if m:
                                await add_served_chat(int(m.group(1)))
        except Exception as e:
            logger.debug(f"Sync from Telegram DB {target} skipped: {e}")

    logger.info(
        f"Telegram Cloud DB sync finished. Synced {qa_count} QA pairs, {replies_count} replies, {stickers_count} stickers, {dm_count} DM sessions."
    )


async def sync_using_owner_userbot(user_clones: dict) -> bool:
    """
    Safely run Telegram DB channel sync using ONLY the Owner's own ID clone (if connected).
    Never uses third-party user clones for central DB syncing.
    """
    if not isinstance(user_clones, dict) or not user_clones:
        return False
    owner_raw = getattr(config, "OWNER_ID", None)
    if not owner_raw:
        return False
    try:
        owner_id = int(owner_raw)
    except (TypeError, ValueError):
        return False

    owner_client = user_clones.get(owner_id)
    if not owner_client or not getattr(owner_client, "is_connected", False):
        return False

    await sync_database_from_telegram(owner_client, limit=300)
    return True


async def start_periodic_telegram_sync(client: Client, interval_seconds: int = 600):
    """Background task to periodically re-synchronize the database every 10 minutes."""
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            from nexichat.modules.clone import USER_CLONES
            synced_via_owner = await sync_using_owner_userbot(USER_CLONES)
            if not synced_via_owner:
                await sync_database_from_telegram(client)
        except Exception as e:
            logger.debug(f"Periodic Telegram DB sync cycle encountered note: {e}")


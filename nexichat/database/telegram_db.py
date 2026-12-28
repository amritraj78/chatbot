import base64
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
import os
import gzip
import json
import time
import hashlib
import inspect
import logging
import asyncio
import copy
from nexichat.utils.cache_utils import BoundedDict
from datetime import datetime, timedelta, timezone

_IST_TIMEZONE = timezone(timedelta(hours=5, minutes=30))
from typing import Optional, List, Any, Dict, Tuple, Set
from pyrogram import Client
from pyrogram.errors import FloodWait
from pyrogram.types import User, Chat
import config
from nexichat.utils.tg_compat import (
    clean_handle,
    is_userbot_me,
    normalize_peer,
    redact_secrets,
    safe_send_message,
    track_task,
)

logger = logging.getLogger(__name__)

_MAX_TG_DOC_BYTES = 16 * 1024 * 1024


def _doc_size_ok(doc: Any) -> bool:
    fsize = getattr(doc, "file_size", 0)
    return not (isinstance(fsize, int) and fsize > _MAX_TG_DOC_BYTES)


def _safe_gzip_decompress(raw: bytes, max_bytes: int = _MAX_TG_DOC_BYTES) -> bytes:
    """Decompress gzip bytes with a hard output cap to prevent decompression-bomb OOM on Koyeb."""
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
        out = gz.read(max_bytes + 1)
    if len(out) > max_bytes:
        raise ValueError(f"Decompressed payload exceeds {max_bytes} byte safety limit")
    return out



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

    custom_db = getattr(config, "DATABASE_CHAT", None)
    if custom_db and str(custom_db).strip():
        raw_targets.append(str(custom_db).strip())

    # No hardcoded fallback targets (A25): require explicit DATABASE_CHANNEL / DATABASE_GROUP / DATABASE_CHAT

    # Clean and deduplicate while preserving order
    clean_targets = []
    seen = set()
    for item in raw_targets:
        c = clean_handle(item, "")
        if c and c.lower() not in seen:
            seen.add(c.lower())
            clean_targets.append(c)

    return clean_targets


_TG_FLOODWAIT_UNTIL: float = 0.0
_ARCHIVE_TIP_MID_MAX = 256
from nexichat.utils.cache_utils import BoundedDict as _TGBoundedDict
from nexichat.healing.watchdog import register_bounded_cache as _reg_tg_cache

_ARCHIVE_TIP_MID: Dict[str, int] = _reg_tg_cache(_TGBoundedDict(max_size=2000), "tg_archive_tip_mid")


def is_telegram_channel_cooling_down() -> bool:
    """True when Telegram returned a recent FloodWait on DB channel operations."""
    return time.time() < _TG_FLOODWAIT_UNTIL


def _is_floodwait_error(err: Exception) -> bool:
    """C4r4: Only real Pyrogram FloodWait instances count as FloodWait (no class-name or text-regex spoofing)."""
    return isinstance(err, FloodWait)


def _note_telegram_floodwait(err: Exception) -> bool:
    """Record a global FloodWait circuit-breaker so Telegram channel reads/writes never trigger bans."""
    global _TG_FLOODWAIT_UNTIL
    if not _is_floodwait_error(err):
        return False
    wait_s = getattr(err, "value", None)
    if wait_s is None:
        return False
    try:
        cd = min(max(int(wait_s) + 2, 3), 3600)  # Honour full Telegram FloodWait (N4-36)
        _TG_FLOODWAIT_UNTIL = max(_TG_FLOODWAIT_UNTIL, time.time() + cd)
        return True
    except Exception:
        return False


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
                sent_stk = await asyncio.wait_for(client.send_sticker(chat_target, sticker_file_id), timeout=15.0)
                sid = getattr(sent_stk, "id", None)
                if sent_stk is not None and isinstance(sid, int) and sid > 0:
                    sent_id = sid
                    delivered = True
            except Exception as st_err:
                if not allow_text_only_if_sticker_fails:
                    raise
                logger.debug(f"Sticker fallback skipped on {chat_target}: {st_err}")
        if text:
            sent_msg = await safe_send_message(client, chat_target, text, disable_web_page_preview=True)
            mid = getattr(sent_msg, "id", None)
            if sent_msg is not None and isinstance(mid, int) and mid > 0:
                sent_id = mid
                delivered = True
            else:
                # T4-3: Text payload did not land — do not report false success even if sticker landed
                delivered = False
                return None
    except FloodWait as fw:
        _note_telegram_floodwait(fw)
        wait_s = int(getattr(fw, "value", 1))
        if wait_s <= 10:
            await asyncio.sleep(wait_s + 1)
            try:
                if text:
                    sent_msg = await safe_send_message(client, chat_target, text, disable_web_page_preview=True)
                    mid = getattr(sent_msg, "id", None)
                    if sent_msg is not None and isinstance(mid, int) and mid > 0:
                        return (chat_target, mid)
            except Exception:
                pass
        return None
    except Exception as e:
        _note_telegram_floodwait(e)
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
        if ref is None and main_app and main_app is not client and getattr(main_app, "is_connected", False):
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



        if ref is not None:
            if isinstance(ref[1], int) and ref[1] > 0:
                peer_key = str(normalize_peer(ref[0]))
                if len(_ARCHIVE_TIP_MID) >= _ARCHIVE_TIP_MID_MAX and peer_key not in _ARCHIVE_TIP_MID:
                    try:
                        _ARCHIVE_TIP_MID.pop(next(iter(_ARCHIVE_TIP_MID)), None)
                    except Exception:
                        pass
                _ARCHIVE_TIP_MID[peer_key] = max(_ARCHIVE_TIP_MID.get(peer_key, 0), ref[1])
            return ref
    return None


async def fetch_telegram_messages_by_ids(
    chat_target: Any,
    msg_ids: List[int],
    *,
    client: Optional[Client] = None,
    return_none_on_error: bool = False,
    include_empty: bool = False,
) -> Optional[List[Any]]:
    """
    Retrieve specific stored messages directly from Telegram Cloud DB by exact message IDs.
    Works for BOTH Bot accounts and Userbots (up to 200 messages per RPC call).
    """
    clean_ids = [int(mid) for mid in msg_ids if isinstance(mid, int) and mid > 0]
    if not clean_ids or not chat_target:
        return []
    if is_telegram_channel_cooling_down():
        return None if return_none_on_error else []

    from nexichat import nexichat as main_app

    target_peer = normalize_peer(chat_target)
    candidates: List[Client] = []
    if client and getattr(client, "get_messages", None):
        candidates.append(client)
    if main_app and main_app is not client and getattr(main_app, "is_connected", False):
        candidates.append(main_app)

    if not candidates:
        return None if return_none_on_error else []

    had_error = False
    last_fw_err: Optional[Exception] = None
    merged_by_id: Dict[int, Any] = {}
    extra_fetched: List[Any] = []
    remaining_ids = list(dict.fromkeys(clean_ids))
    for cli in candidates:
        if not remaining_ids:
            break
        try:
            for start in range(0, len(remaining_ids), 200):
                chunk = remaining_ids[start : start + 200]
                res = await asyncio.wait_for(cli.get_messages(target_peer, message_ids=chunk), timeout=15.0)
                items = res if isinstance(res, list) else ([res] if res is not None else [])
                for m in items:
                    if m is None:
                        continue
                    is_empty = getattr(m, "empty", False) is True
                    if is_empty and not include_empty:
                        continue
                    mid_val = getattr(m, "id", None)
                    if isinstance(mid_val, int) and not isinstance(mid_val, bool) and mid_val > 0:
                        prev_m = merged_by_id.get(mid_val)
                        # Prefer non-empty message over an earlier empty placeholder
                        if prev_m is None or (getattr(prev_m, "empty", False) is True and not is_empty):
                            merged_by_id[mid_val] = m
                    else:
                        extra_fetched.append(m)
            # C4r: Only stop early once every requested ID has been accounted for; otherwise try remaining candidates.
            remaining_ids = [mid for mid in remaining_ids if mid not in merged_by_id]
        except FloodWait as fw:
            had_error = True
            last_fw_err = fw
            logger.debug(f"get_messages FloodWait on candidate for {target_peer}; trying remaining clients (C4r2): {fw}")
            continue
        except Exception as e:
            had_error = True
            if _is_floodwait_error(e):
                last_fw_err = e
                logger.debug(f"get_messages FloodWait-like error on candidate for {target_peer}; trying remaining clients (C4r2): {e}")
                continue
            logger.debug(f"get_messages from Telegram DB {target_peer} failed: {e}")
    if remaining_ids and last_fw_err is not None:
        _note_telegram_floodwait(last_fw_err)
    ordered_merged = [merged_by_id[mid] for mid in dict.fromkeys(clean_ids) if mid in merged_by_id]
    ordered_merged.extend(extra_fetched)
    if ordered_merged:
        return ordered_merged
    return (None if (return_none_on_error and had_error) else [])


async def delete_telegram_messages_safe(
    client: Optional[Client],
    chat_target: Any,
    msg_ids: List[int],
    *,
    timeout_s: float = 12.0,
) -> int:
    """Safely delete superseded backup messages in Telegram DB channel with timeout & truthful count (S4-14)."""
    clean_ids = [int(m) for m in msg_ids if isinstance(m, int) and not isinstance(m, bool) and m > 0]
    if not clean_ids or not chat_target:
        return 0
    from nexichat import nexichat as main_app
    peer = normalize_peer(chat_target)
    if not peer:
        return 0
    eff_timeout = max(0.5, float(timeout_s))
    for cli in (main_app, client):
        del_fn = getattr(cli, "delete_messages", None)
        if cli and getattr(cli, "is_connected", False) and del_fn:
            try:
                res = del_fn(peer, clean_ids)
                if inspect.isawaitable(res):
                    res = await asyncio.wait_for(res, timeout=eff_timeout)
                if res is False or res is None:
                    return 0
                if res is True:
                    return len(clean_ids)
                if isinstance(res, int):
                    return max(0, min(int(res), len(clean_ids)))
                pts_cnt = getattr(res, "pts_count", None)
                if isinstance(pts_cnt, int) and not isinstance(pts_cnt, bool):
                    return max(0, min(pts_cnt, len(clean_ids)))
                # R3-P0#7: Unknown delete return shape must NOT be reported as full deletion success
                return 0
            except FloodWait as fw:
                _note_telegram_floodwait(fw)
                return 0
            except Exception:
                continue
    return 0


async def _edit_or_send_db_message(
    client: Optional[Client],
    chat_target: Any,
    existing_msg_id: int,
    text: str,
    *,
    allow_fallback_other_chats: bool = True,
) -> Optional[Tuple[Any, int]]:
    """Edit an existing Telegram DB message in place, or send directly to peer before optional fallback."""
    from nexichat import nexichat as main_app

    from nexichat.database.tg_db_schema import enforce_tg_db_payload_limit

    peer = normalize_peer(chat_target)
    if not peer or not text:
        return None
    text = enforce_tg_db_payload_limit(text)

    clients: List[Client] = []
    if main_app and getattr(main_app, "is_connected", False):
        clients.append(main_app)
    if client and client is not main_app and getattr(client, "is_connected", False):
        clients.append(client)

    _rpc_timeout = 15.0
    if isinstance(existing_msg_id, int) and not isinstance(existing_msg_id, bool) and existing_msg_id > 0:
        _missing_confirmed = False
        for cli in clients:
            edit_fn = getattr(cli, "edit_message_text", None)
            if not edit_fn:
                continue
            try:
                # S4-14: Only fall back on synchronous signature TypeError (before RPC invocation), never after awaiting.
                try:
                    res = edit_fn(peer, existing_msg_id, text, disable_web_page_preview=True)
                except TypeError:
                    res = edit_fn(peer, existing_msg_id, text)
                if inspect.isawaitable(res):
                    await asyncio.wait_for(res, timeout=_rpc_timeout)
                return (peer, existing_msg_id)
            except FloodWait as fw:
                _note_telegram_floodwait(fw)
                return None
            except asyncio.TimeoutError:
                # R3-P0#7: Timeout outcome is unknown on Telegram's side — abort rather than falling through to duplicate edit/send
                logger.warning("edit_message_text timed out for peer=%s msg_id=%s; aborting to prevent duplicate send", peer, existing_msg_id)
                return None
            except Exception as err:
                _edit_id = str(getattr(err, "ID", "") or "").upper()
                _edit_cls = type(err).__name__.upper()
                if "MESSAGE_NOT_MODIFIED" in str(err).upper() or _edit_id == "MESSAGE_NOT_MODIFIED":
                    return (peer, existing_msg_id)
                # R5-Reg7: Only fall through to send_message on proven message-missing errors; abort on ambiguous edit errors
                _missing_ids = {"MESSAGE_ID_INVALID", "MESSAGE_NOT_FOUND"}
                _missing_cls = {"MESSAGEIDINVALID", "MESSAGENOTFOUND"}
                if _edit_id in _missing_ids or _edit_cls in _missing_cls:
                    _missing_confirmed = True
                    continue
                logger.warning(
                    "edit_message_text raised ambiguous error (%s) for peer=%s msg_id=%s; aborting without duplicate send",
                    type(err).__name__,
                    peer,
                    existing_msg_id,
                )
                return None
        if not _missing_confirmed:
            logger.warning(
                "edit_message_text unavailable on connected clients for peer=%s msg_id=%s; aborting to prevent duplicate send",
                peer,
                existing_msg_id,
            )
            return None

    # First try sending directly to the requested peer so secondary mirrors never duplicate into primary
    _pre_send_rpc_ids = {
        "CHANNEL_PRIVATE",
        "CHAT_WRITE_FORBIDDEN",
        "PEER_ID_INVALID",
        "USER_IS_BLOCKED",
        "BOT_METHOD_INVALID",
        "AUTH_KEY_UNREGISTERED",
        "CHAT_ADMIN_REQUIRED",
        "USER_BANNED_IN_CHANNEL",
    }
    _pre_send_rpc_cls = {x.replace("_", "") for x in _pre_send_rpc_ids}
    for cli in clients:
        send_fn = getattr(cli, "send_message", None)
        if not send_fn:
            continue
        try:
            # S4-14: Only fall back on synchronous signature TypeError (before RPC invocation), never retry after await.
            try:
                res = send_fn(peer, text, disable_web_page_preview=True)
            except TypeError:
                res = send_fn(peer, text)
            sent = await asyncio.wait_for(res, timeout=_rpc_timeout) if inspect.isawaitable(res) else res
            mid = int(getattr(sent, "id", 0) or 0)
            if mid > 0:
                return (peer, mid)
            # R5-Reg7: send_fn returned without raising but produced mid<=0 — delivery ambiguous, abort instead of resending
            logger.warning("send_message returned non-positive mid (%s) for peer=%s; aborting to prevent duplicate send", mid, peer)
            return None
        except FloodWait as fw:
            _note_telegram_floodwait(fw)
            return None
        except asyncio.TimeoutError:
            # R3-P0#7: Timeout outcome is unknown — abort rather than sending a duplicate via next client
            logger.warning("send_message timed out for peer=%s; aborting to prevent duplicate DB message", peer)
            return None
        except Exception as _send_err:
            # R5-Reg7: Require structured RPC error code/class match (never free-text substring matching)
            _err_id = str(getattr(_send_err, "ID", "") or "").upper()
            _err_cls = type(_send_err).__name__.upper()
            if _err_id in _pre_send_rpc_ids or _err_cls in _pre_send_rpc_cls:
                continue
            logger.warning(
                "send_message raised ambiguous error (%s) for peer=%s; aborting without blind resend to prevent duplicate DB message",
                type(_send_err).__name__,
                peer,
            )
            return None

    if not allow_fallback_other_chats:
        return None
    ref = await send_to_telegram_db(client, text)
    return ref


from collections import OrderedDict as _OrderedDict

_MASTER_INDEX_EVICTED_USERS: "Dict[str, Any]" = _OrderedDict()
_MASTER_INDEX_SPILL_DIRTY: bool = False
_MASTER_INDEX_SPILL_CAP: int = 5000


def _record_master_index_spill_entries(entries: Dict[str, Any]) -> None:
    """Insert/refresh evicted user pointers in LRU order (V4-1)."""
    global _MASTER_INDEX_SPILL_DIRTY
    if not entries:
        return
    for k, v in entries.items():
        ks = str(k)
        _MASTER_INDEX_EVICTED_USERS[ks] = v
        if isinstance(_MASTER_INDEX_EVICTED_USERS, _OrderedDict):
            _MASTER_INDEX_EVICTED_USERS.move_to_end(ks)
    while len(_MASTER_INDEX_EVICTED_USERS) > _MASTER_INDEX_SPILL_CAP:
        if isinstance(_MASTER_INDEX_EVICTED_USERS, _OrderedDict):
            _MASTER_INDEX_EVICTED_USERS.popitem(last=False)
        else:
            _MASTER_INDEX_EVICTED_USERS.pop(next(iter(_MASTER_INDEX_EVICTED_USERS)), None)
    _MASTER_INDEX_SPILL_DIRTY = True


def _persist_master_index_spill() -> bool:
    """Persist LRU-capped evicted #MASTER_INDEX user pointers loudly; retain dirty flag on error (REG-110-3/V4-1)."""
    global _MASTER_INDEX_SPILL_DIRTY
    try:
        from nexichat.database.cold_store import save_evolution_meta
        while len(_MASTER_INDEX_EVICTED_USERS) > _MASTER_INDEX_SPILL_CAP:
            if isinstance(_MASTER_INDEX_EVICTED_USERS, _OrderedDict):
                _MASTER_INDEX_EVICTED_USERS.popitem(last=False)
            else:
                _MASTER_INDEX_EVICTED_USERS.pop(next(iter(_MASTER_INDEX_EVICTED_USERS)), None)
        ok = bool(save_evolution_meta("master_index_spill_users", dict(_MASTER_INDEX_EVICTED_USERS)))
        if not ok:
            _MASTER_INDEX_SPILL_DIRTY = True
            logger.warning("Failed to persist master_index_spill_users (%d entries); retaining dirty flag.", len(_MASTER_INDEX_EVICTED_USERS))
            return False
        _MASTER_INDEX_SPILL_DIRTY = False
        return True
    except Exception as exc:
        _MASTER_INDEX_SPILL_DIRTY = True
        logger.warning("Error persisting master_index_spill_users (%d entries): %s", len(_MASTER_INDEX_EVICTED_USERS), exc)
        return False


def _load_master_index_spill() -> Dict[str, Any]:
    """Restore persisted evicted #MASTER_INDEX user pointers across restarts (REG-110-3/V4-1)."""
    try:
        from nexichat.database.cold_store import load_evolution_meta
        saved = load_evolution_meta("master_index_spill_users")
        if isinstance(saved, dict):
            for k, v in saved.items():
                ks = str(k)
                if ks not in _MASTER_INDEX_EVICTED_USERS:
                    _MASTER_INDEX_EVICTED_USERS[ks] = v
    except Exception as exc:
        logger.warning("Failed to load master_index_spill_users from cold_store: %s", exc)
    return _MASTER_INDEX_EVICTED_USERS


_MASTER_INDEX_FORGOTTEN_USERS: Dict[str, float] = _reg_tg_cache(
    _TGBoundedDict(max_size=2000), "tg_forgotten_users", trim_exempt=True
)
_MASTER_INDEX_FORGOTTEN_LOADED: bool = False


def _load_master_index_forgotten(*, force: bool = False) -> Dict[str, float]:
    """Load persisted /forget user tombstones from cold_store so unloaded-cache /forget never resurrects (C1r)."""
    global _MASTER_INDEX_FORGOTTEN_LOADED
    if _MASTER_INDEX_FORGOTTEN_LOADED and not force:
        return _MASTER_INDEX_FORGOTTEN_USERS
    try:
        from nexichat.database.cold_store import load_evolution_meta
        saved = load_evolution_meta("master_index_forgotten_users")
        if isinstance(saved, dict):
            for k, v in saved.items():
                try:
                    ts_val = float(v or 0.0)
                except (TypeError, ValueError):
                    ts_val = 0.0
                ks = str(k)
                if ts_val >= float(_MASTER_INDEX_FORGOTTEN_USERS.get(ks, 0.0) or 0.0):
                    _MASTER_INDEX_FORGOTTEN_USERS[ks] = ts_val
        _MASTER_INDEX_FORGOTTEN_LOADED = True
    except Exception as exc:
        logger.warning("Failed to load master_index_forgotten_users from cold_store: %s", exc)
    return _MASTER_INDEX_FORGOTTEN_USERS


def _persist_master_index_forgotten() -> bool:
    """Durably persist /forget user tombstones in cold_store (C1r)."""
    try:
        from nexichat.database.cold_store import save_evolution_meta
        ok = bool(save_evolution_meta("master_index_forgotten_users", dict(_MASTER_INDEX_FORGOTTEN_USERS)))
        if not ok:
            logger.warning("Failed to persist master_index_forgotten_users to cold_store.")
        return ok
    except Exception as exc:
        logger.warning("Exception persisting master_index_forgotten_users: %s", exc)
        return False


def get_master_index_user_pointer(user_id: Any) -> Optional[Any]:
    """Look up a user's Telegram DB pointer from live #MASTER_INDEX or LRU spill index (REG-110-3/V4-1/C1r)."""
    uid_key = str(user_id)
    _load_master_index_forgotten()
    if uid_key in _MASTER_INDEX_FORGOTTEN_USERS:
        return None
    users = (_MASTER_INDEX_CACHE or {}).get("users") or {}
    if uid_key in users:
        return users[uid_key]
    if uid_key in _MASTER_INDEX_EVICTED_USERS:
        if isinstance(_MASTER_INDEX_EVICTED_USERS, _OrderedDict):
            _MASTER_INDEX_EVICTED_USERS.move_to_end(uid_key)
        return _MASTER_INDEX_EVICTED_USERS[uid_key]
    _load_master_index_spill()
    if uid_key in _MASTER_INDEX_EVICTED_USERS:
        if isinstance(_MASTER_INDEX_EVICTED_USERS, _OrderedDict):
            _MASTER_INDEX_EVICTED_USERS.move_to_end(uid_key)
        return _MASTER_INDEX_EVICTED_USERS[uid_key]
    return None


def remove_user_pointer_from_master_index(user_id: Any) -> bool:
    """Durably remove & tombstone a user's pointer from live #MASTER_INDEX and spill storage on /forget (V4-1/C1r)."""
    global _MASTER_INDEX_DIRTY, _MASTER_INDEX_SPILL_DIRTY
    uid_key = str(int(user_id))
    _load_master_index_forgotten()
    _MASTER_INDEX_FORGOTTEN_USERS[uid_key] = time.time()
    tombstone_ok = _persist_master_index_forgotten()
    users = (_MASTER_INDEX_CACHE or {}).get("users")
    if isinstance(users, dict) and uid_key in users:
        users.pop(uid_key, None)
        _MASTER_INDEX_DIRTY = True
    elif _MASTER_INDEX_LOAD_STATE == "loaded":
        _MASTER_INDEX_DIRTY = True
    _load_master_index_spill()
    spill_ok = True
    if uid_key in _MASTER_INDEX_EVICTED_USERS:
        _MASTER_INDEX_EVICTED_USERS.pop(uid_key, None)
        _MASTER_INDEX_SPILL_DIRTY = True
        spill_ok = bool(_persist_master_index_spill())
    if not tombstone_ok or not spill_ok:
        logger.error(
            "Durable /forget pointer removal failed for user %s (tombstone_ok=%s, spill_ok=%s) (C1r).",
            uid_key, tombstone_ok, spill_ok,
        )
        return False
    return True


_MASTER_INDEX_PENDING_FLUSH_FORGETS: set = set()


async def remove_user_pointer_from_master_index_async(user_id: Any, client: Optional[Client] = None) -> bool:
    """Durably remove & tombstone a user's master-index pointer and best-effort flush Telegram #MASTER_INDEX (C1r)."""
    uid_key = str(int(user_id))
    _users_before = (_MASTER_INDEX_CACHE or {}).get("users")
    had_live_ptr = (isinstance(_users_before, dict) and uid_key in _users_before) or (uid_key in _MASTER_INDEX_PENDING_FLUSH_FORGETS)
    ok = remove_user_pointer_from_master_index(user_id)
    if not ok:
        return False
    if _MASTER_INDEX_LOAD_STATE == "loaded" and had_live_ptr and _MASTER_INDEX_DIRTY:
        _MASTER_INDEX_PENDING_FLUSH_FORGETS.add(uid_key)
        try:
            ref = await flush_master_index_if_dirty(client, force=True)
            if ref is None:
                logger.error(
                    "#MASTER_INDEX flush failed after /forget for user %s; surfacing failure for retry (C1r2).",
                    user_id,
                )
                return False
            _MASTER_INDEX_PENDING_FLUSH_FORGETS.discard(uid_key)
        except Exception as exc:
            logger.error("#MASTER_INDEX flush raised after /forget for user %s: %s (C1r2).", user_id, exc)
            return False
    return True


_MASTER_INDEX_CACHE: Dict[str, Any] = {}
_MASTER_INDEX_LOC: Tuple[Optional[Any], int] = (None, 0)
_MASTER_INDEX_DIRTY: bool = False
_MASTER_INDEX_NEEDS_RESIGN: bool = False
_MASTER_INDEX_LOOKUP_STATUS: str = "unloaded"
_MASTER_INDEX_LOAD_STATE: str = "not_loaded"
_MASTER_INDEX_RESIGNED_ONCE: bool = False
_LAST_INDEX_FLUSH_TS: float = 0.0
_LAST_INDEX_LOOKUP_FAIL: float = 0.0
_USER_DM_EDIT_STATE: Dict[Tuple[Any, int], Dict[str, Any]] = _reg_tg_cache(_TGBoundedDict(max_size=2000), "tg_dm_edit_state")

_TOPIC_BUCKETS = {
    "greetings": ("hi", "hello", "hey", "morning", "night", "gm", "gn", "namaste", "bye", "kaise ho", "haal"),
    "mood_feelings": ("sad", "udaas", "happy", "khush", "gussa", "sorry", "miss", "pyar", "love", "bore", "alone"),
    "food_hangout": ("chai", "coffee", "khana", "maggi", "pizza", "dinner", "lunch", "bhook", "mausam", "barish", "pahad"),
    "studies_work": ("exam", "padhai", "school", "college", "class", "code", "python", "office", "kaam", "job"),
    "playful_flirt": ("haha", "hehe", "lol", "cute", "sundar", "mazak", "pagal", "bestie", "dost", "gana", "movie"),
}


def classify_reply_topic(text: str) -> str:
    """Classify a learned prompt/reply into a compact topic shard bucket."""
    low = (text or "").lower()
    for bucket, kws in _TOPIC_BUCKETS.items():
        if any(re.search(rf"\b{re.escape(kw)}\b", low) for kw in kws):
            return bucket
    return "general"


def parse_master_index_block(msg_text: str, *, trusted_sender: bool = False) -> Optional[Dict[str, Any]]:
    """Parse JSON payload from a #DATABASE #MASTER_INDEX pinned Telegram message."""
    global _MASTER_INDEX_NEEDS_RESIGN
    if not msg_text or "#master_index" not in msg_text.lower():
        return None
    m = re.search(r"\{[\s\S]*\}", msg_text)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        if isinstance(data, dict):
            # A24 / N4-1 / N4-34: Verify HMAC signature when TG_DB_HMAC_KEY is configured
            hmac_key = (os.getenv("TG_DB_HMAC_KEY") or "").strip()
            sig_m = re.search(r"#SIG:([0-9a-fA-F]{64})", msg_text or "")
            if not hmac_key and not config.is_env_true("TESTING"):
                logger.warning("Rejecting #MASTER_INDEX: TG_DB_HMAC_KEY is required in production (A24).")
                return None
            if hmac_key:
                if not sig_m:
                    if trusted_sender and not (_MASTER_INDEX_RESIGNED_ONCE and _MASTER_INDEX_LOC[1] > 0):
                        logger.warning(
                            "Accepting legacy unsigned #MASTER_INDEX from trusted sender for one-time HMAC re-sign migration (N4-1/N4-34)."
                        )
                        _MASTER_INDEX_NEEDS_RESIGN = True
                    else:
                        logger.warning("Rejecting unsigned #MASTER_INDEX because TG_DB_HMAC_KEY is configured.")
                        return None
                else:
                    from nexichat.utils.crypto_vault import verify_payload
                    if not verify_payload(m.group(0).encode("utf-8"), sig_m.group(1), secret=hmac_key):
                        # Also check TG_DB_HMAC_KEY_LEGACY for zero-downtime key rotation
                        legacy_hmac = (os.getenv("TG_DB_HMAC_KEY_LEGACY") or "").strip()
                        if legacy_hmac and verify_payload(m.group(0).encode("utf-8"), sig_m.group(1), secret=legacy_hmac):
                            logger.warning("Verified #MASTER_INDEX using TG_DB_HMAC_KEY_LEGACY — scheduling re-sign under new TG_DB_HMAC_KEY.")
                            _MASTER_INDEX_NEEDS_RESIGN = True
                        else:
                            logger.warning("Rejecting #MASTER_INDEX with invalid HMAC signature!")
                            return None
            from nexichat.database.tg_db_schema import validate_master_index_schema
            return validate_master_index_schema(data)
    except Exception:
        pass
    return None


def _collect_known_clone_ids() -> Set[int]:
    """Return active bot/user clone IDs so clones cannot spoof main DB trust (N4-2b)."""
    cids: Set[int] = set()
    try:
        from nexichat.modules.clones.clone import CLONES, CLONE_CLIENTS, USER_CLONES
        for container in (CLONES, CLONE_CLIENTS, USER_CLONES):
            if isinstance(container, (set, dict)):
                for k in container:
                    if isinstance(k, int) and k > 0:
                        cids.add(k)
    except Exception:
        pass
    return cids


def _collect_trusted_bot_ids(bot_id: Optional[int] = None, client: Optional[Any] = None) -> Set[int]:
    """Collect strictly trusted main-bot IDs (main app + BOT_TOKEN prefix; never untrusted clone client.me.id) (N4-2b)."""
    ids: Set[int] = set()
    main_app = None
    try:
        from nexichat import nexichat as _main_app
        main_app = _main_app
        mid = getattr(getattr(_main_app, "me", None), "id", None)
        if isinstance(mid, int) and mid > 0:
            ids.add(mid)
    except Exception:
        pass
    try:
        tok = str(os.getenv("BOT_TOKEN", "") or getattr(config, "BOT_TOKEN", "") or "").strip()
        if ":" in tok:
            prefix = tok.split(":", 1)[0].strip()
            if prefix.isdigit() and int(prefix) > 0:
                ids.add(int(prefix))
    except Exception:
        pass
    # Only trust client.me.id when client IS main_app itself (clones passed as client are NOT trusted for main DB)
    if client is not None and main_app is not None and client is main_app:
        cmid = getattr(getattr(client, "me", None), "id", None)
        if isinstance(cmid, int) and cmid > 0:
            ids.add(cmid)
    # Explicit bot_id is trusted only if it is NOT a registered clone ID (and if main IDs are unknown or match)
    if bot_id is not None:
        bid_int = int(bot_id) if isinstance(bot_id, int) else (int(bot_id) if isinstance(bot_id, str) and bot_id.isdigit() else 0)
        if bid_int > 0 and bid_int not in _collect_known_clone_ids():
            if not ids or bid_int in ids:
                ids.add(bid_int)
    return ids


def _is_trusted_db_message_sender(
    msg: Any,
    bot_id: Optional[int] = None,
    *,
    client: Optional[Any] = None,
) -> bool:
    """Verify Telegram DB message came from the main bot, configured OWNER_ID, or a configured DB channel (A24, N4-2b).

    Enforces:
    1. Rejects messages with missing sender metadata.
    2. For sender_chat (channel posts): requires numeric sc_id matching configured DB channel ID (username alone NEVER trusted)
       and rejects group/supergroup/private types; non-empty type must be channel.
    3. Clone IDs and clone client.me.id are NOT trusted for main DB restore/ingest.
    4. is_self=True is trusted ONLY for the configured OWNER_ID or main bot ID, never arbitrary userbot sessions.
    """
    if msg is None:
        return False
    from_user = getattr(msg, "from_user", None)
    if from_user is None:
        sender_chat = getattr(msg, "sender_chat", None)
        if sender_chat is None:
            return False
        sc_id = getattr(sender_chat, "id", None)
        # Numeric ID is mandatory — username alone is NEVER sufficient (N4-2b)
        if not isinstance(sc_id, int) or isinstance(sc_id, bool) or sc_id == 0:
            return False
        sc_type = str(getattr(sender_chat, "type", "") or "").strip().lower()
        chat_obj = getattr(msg, "chat", None)
        chat_type = str(getattr(chat_obj, "type", "") or "").strip().lower()
        # Reject groups/supergroups/private chats; any explicit type must be channel
        if any(bad in sc_type for bad in ("group", "private", "bot")) or any(bad in chat_type for bad in ("group", "private", "bot")):
            return False
        # C3 (N4-2b): Explicit channel type is required; blank or spoofed sender_chat.type must NOT pass.
        if sc_type not in ("channel", "chattype.channel"):
            return False
        if chat_type and chat_type not in ("channel", "chattype.channel"):
            return False
        configured_numeric: Set[int] = set()
        for raw_c in get_db_chats():
            s = str(raw_c).strip()
            if s.lstrip("-").isdigit():
                configured_numeric.add(int(s))
        if sc_id not in configured_numeric:
            return False
        c_id = getattr(chat_obj, "id", None)
        if isinstance(c_id, int) and not isinstance(c_id, bool) and c_id != 0 and c_id != sc_id:
            return False
        return True
    uid = getattr(from_user, "id", None)
    if not isinstance(uid, int) or isinstance(uid, bool) or uid <= 0:
        return False
    owner_id = int(getattr(config, "OWNER_ID", 0) or 0)
    if owner_id > 0 and uid == owner_id:
        return True
    trusted_bots = _collect_trusted_bot_ids(bot_id=bot_id, client=client)
    if uid in trusted_bots:
        return True
    # C3r2: is_self=True is NEVER trusted unless uid matches OWNER_ID or trusted_bots above.
    return False


def format_master_index_block(index_data: Dict[str, Any]) -> str:
    """Render compact #MASTER_INDEX catalog safely under Telegram's 4096-char cap."""
    def _safe_ts(val: Any) -> float:
        try:
            f = float(val or 0)
            return f if (f == f and abs(f) < 1e15) else 0.0
        except (TypeError, ValueError):
            return 0.0

    raw_users = index_data.get("users") if isinstance((index_data or {}).get("users"), dict) else {}
    sorted_users = sorted(
        ((k, v) for k, v in raw_users.items() if isinstance(v, dict)),
        key=lambda kv: _safe_ts(kv[1].get("ts", 0)),
        reverse=True,
    )
    kept_users = dict(sorted_users[:250])
    evicted_users: Dict[str, Any] = dict(sorted_users[250:])

    compact = dict(index_data or {})
    compact.update({
        "v": 5,
        "snap": (index_data or {}).get("snap") or {},
        "snap_hist": ((index_data or {}).get("snap_hist") or [])[-2:],
        "shards": (index_data or {}).get("shards") or {},
        "buckets": (index_data or {}).get("buckets") or {},
        "tl": (index_data or {}).get("tl") or {},
        "stk": (index_data or {}).get("stk") or {},
        "grp": (index_data or {}).get("grp") or {},
        "sl_vault": (index_data or {}).get("sl_vault") or {},
        "users": kept_users,
    })
    payload_str = json.dumps(compact, ensure_ascii=False, separators=(",", ":"), default=str)
    # REG-110-3: Keep full payload up to safe Telegram message limit (3850 chars) before evicting, and log + spill any evictions
    while len(payload_str) > 3850 and compact["users"]:
        oldest_key = list(compact["users"].keys())[-1]
        evicted_val = compact["users"].pop(oldest_key, None)
        if evicted_val is not None:
            evicted_users[oldest_key] = evicted_val
        payload_str = json.dumps(compact, ensure_ascii=False, separators=(",", ":"), default=str)
    if evicted_users:
        _record_master_index_spill_entries(evicted_users)
        _persist_master_index_spill()
        logger.warning(
            "Master index evicted %d oldest user pointer(s) due to cap/size limit (kept=%d, total_spilled=%d)",
            len(evicted_users),
            len(compact["users"]),
            len(_MASTER_INDEX_EVICTED_USERS),
        )

    sig_line = ""
    hmac_key = (os.getenv("TG_DB_HMAC_KEY") or "").strip()
    if hmac_key:
        from nexichat.utils.crypto_vault import sign_payload
        sig_hex = sign_payload(payload_str.encode("utf-8"), secret=hmac_key)
        sig_line = f"\n#SIG:{sig_hex}"
    return (
        f"✦ **#DATABASE #MASTER_INDEX** ✦\n"
        f"📅 `{datetime.now(_IST_TIMEZONE).strftime('%Y-%m-%d %H:%M')}`\n"
        f"```json\n{payload_str}\n```{sig_line}"
    )


def get_master_index_summary() -> Dict[str, Any]:
    """Return lightweight status of the Pinned Telegram #MASTER_INDEX catalog."""
    snap = _MASTER_INDEX_CACHE.get("snap") or {}
    shards = _MASTER_INDEX_CACHE.get("shards") or {}
    buckets = _MASTER_INDEX_CACHE.get("buckets") or {}
    tl_buckets = _MASTER_INDEX_CACHE.get("tl") or {}
    users = _MASTER_INDEX_CACHE.get("users") or {}
    return {
        "index_msg_id": int(_MASTER_INDEX_LOC[1] or 0),
        "snap_msg_id": int(snap.get("msg_id") or 0),
        "shards_count": len(shards),
        "buckets_count": len(buckets),
        "tl_buckets_count": len(tl_buckets),
        "users_count": len(users),
    }


def record_user_pointer_in_index(user_id: int, chat_target: Any, msg_id: int) -> None:
    """Buffer a user's #DM_CHAT pointer in RAM index so next index flush persists it."""
    global _MASTER_INDEX_CACHE, _MASTER_INDEX_DIRTY
    if not user_id or not chat_target or not isinstance(msg_id, int) or msg_id <= 0:
        return
    if not isinstance(_MASTER_INDEX_CACHE.get("users"), dict):
        _MASTER_INDEX_CACHE["users"] = {}
    users = _MASTER_INDEX_CACHE["users"]
    key = str(int(user_id))
    _load_master_index_forgotten()
    if key in _MASTER_INDEX_FORGOTTEN_USERS:
        _MASTER_INDEX_FORGOTTEN_USERS.pop(key, None)
        _persist_master_index_forgotten()
    cur = users.get(key) or {"peer": str(chat_target), "msg_ids": [], "ts": 0}
    mids = [int(x) for x in cur.get("msg_ids", []) if isinstance(x, int)]
    if msg_id not in mids:
        mids.append(msg_id)
    users[key] = {"peer": str(chat_target), "msg_ids": mids[-12:], "ts": int(time.time())}
    if len(users) > 250:
        def _pts(kv):
            try:
                f = float((kv[1] or {}).get("ts", 0) or 0)
                return f if (f == f and abs(f) < 1e15) else 0.0
            except (TypeError, ValueError):
                return 0.0
        _ordered = sorted(users.items(), key=_pts, reverse=True)
        _ev = dict(_ordered[250:])
        if _ev:
            _record_master_index_spill_entries(_ev)
            _persist_master_index_spill()
            logger.warning("Master index RAM cache evicted %d oldest user pointer(s) to spill buffer", len(_ev))
        users.clear()
        users.update(_ordered[:250])
    _MASTER_INDEX_DIRTY = True


async def flush_master_index_if_dirty(client: Optional[Client] = None, *, force: bool = False) -> Optional[Tuple[Any, int]]:
    """Flush buffered #MASTER_INDEX pointer updates to Telegram DB (throttled to 90s unless forced)."""
    global _LAST_INDEX_FLUSH_TS
    if not _MASTER_INDEX_DIRTY:
        return None
    now = time.time()
    if not force and (now - _LAST_INDEX_FLUSH_TS) < 90.0:
        return None
    res = await upsert_master_index(client)
    if res:
        _LAST_INDEX_FLUSH_TS = time.time()
    return res


async def load_master_index_from_telegram(
    client: Optional[Client] = None,
    *,
    force: bool = False,
    _inside_upsert_lock: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Read the Pinned #MASTER_INDEX message from Telegram DB Channel.
    Works for BOTH Bot accounts and Userbots via get_messages(..., pinned=True).
    """
    global _MASTER_INDEX_CACHE, _MASTER_INDEX_LOC, _LAST_INDEX_LOOKUP_FAIL, _MASTER_INDEX_LOAD_STATE
    if _MASTER_INDEX_LOAD_STATE == "loaded" and _MASTER_INDEX_CACHE and not force:
        return _MASTER_INDEX_CACHE
    if not force and (time.time() - _LAST_INDEX_LOOKUP_FAIL) < 60.0:
        return None

    from nexichat import nexichat as main_app
    from nexichat.database.chatbot import tg_archive_db, seed_dm_telegram_ref

    candidates: List[Client] = []
    if client and getattr(client, "get_messages", None):
        candidates.append(client)
    if main_app and main_app is not client and getattr(main_app, "is_connected", False):
        candidates.append(main_app)

    configured_peers = {normalize_peer(c) for c in get_db_chats() if normalize_peer(c)}
    meta_peer = None
    meta_mid = 0
    try:
        meta_doc = await asyncio.wait_for(tg_archive_db.find_one({"_meta": "master_index"}), timeout=6.0)
        if meta_doc:
            _mp = normalize_peer(meta_doc.get("chat_target"))
            if _mp and (not configured_peers or _mp in configured_peers):
                meta_peer = meta_doc.get("chat_target")
                meta_mid = int(meta_doc.get("msg_id") or 0)
    except Exception:
        pass

    found_data = None
    found_loc = (None, 0)

    _had_lookup_error = False
    # 1. Try explicit saved master index message ID first
    if meta_peer and meta_mid > 0:
        msgs = await fetch_telegram_messages_by_ids(meta_peer, [meta_mid], client=client, return_none_on_error=True)
        if msgs is None:
            _had_lookup_error = True
        else:
            for m in msgs:
                if not _is_trusted_db_message_sender(m, client=client):
                    continue
                txt = getattr(m, "text", None) or getattr(m, "caption", None) or ""
                parsed = parse_master_index_block(txt, trusted_sender=True)
                if parsed:
                    found_data = parsed
                    found_loc = (normalize_peer(meta_peer), int(getattr(m, "id", meta_mid) or meta_mid))
                    break
    _saw_untrusted_or_invalid = False
    # 2. Check pinned message across DB targets (works natively for Bots & Userbots!)
    if not found_data:
        for target_clean in get_db_chats():
            peer = normalize_peer(target_clean)
            if not peer:
                continue
            for cli in candidates:
                if not callable(getattr(cli, "get_messages", None)):
                    continue
                try:
                    pinned_msg = await asyncio.wait_for(cli.get_messages(peer, pinned=True), timeout=12.0)
                    if isinstance(pinned_msg, list):
                        pinned_msg = pinned_msg[0] if pinned_msg else None
                    if pinned_msg and getattr(pinned_msg, "empty", False) is not True:
                        txt = getattr(pinned_msg, "text", None) or getattr(pinned_msg, "caption", None) or ""
                        if not _is_trusted_db_message_sender(pinned_msg, client=cli):
                            if "#master_index" in txt.lower():
                                _saw_untrusted_or_invalid = True
                            continue
                        parsed = parse_master_index_block(txt, trusted_sender=True)
                        if parsed:
                            found_data = parsed
                            pid = getattr(pinned_msg, "id", None)
                            found_loc = (peer, pid if isinstance(pid, int) else 0)
                            break
                        elif "#master_index" in txt.lower():
                            _saw_untrusted_or_invalid = True
                except Exception:
                    _had_lookup_error = True
                    continue
            if found_data:
                break

    global _MASTER_INDEX_LOOKUP_STATUS, _MASTER_INDEX_DIRTY, _MASTER_INDEX_NEEDS_RESIGN, _MASTER_INDEX_RESIGNED_ONCE
    if found_data:
        # N4-1: Merge any pre-load buffered local partial-cache updates (users / sl_vault) into the loaded index
        if _MASTER_INDEX_LOAD_STATE != "loaded" and isinstance(_MASTER_INDEX_CACHE, dict) and _MASTER_INDEX_CACHE:
            buf_users = _MASTER_INDEX_CACHE.get("users")
            if isinstance(buf_users, dict) and buf_users:
                merged_users = dict(found_data.get("users") or {})
                for bk, bv in buf_users.items():
                    if not isinstance(bv, dict):
                        continue
                    cur = merged_users.get(bk)
                    if isinstance(cur, dict):
                        mids = list(dict.fromkeys([int(x) for x in (cur.get("msg_ids") or []) + (bv.get("msg_ids") or []) if isinstance(x, int) and x > 0]))[-12:]
                        merged_users[bk] = {
                            "peer": bv.get("peer") or cur.get("peer"),
                            "msg_ids": mids,
                            "ts": max(int(cur.get("ts") or 0), int(bv.get("ts") or 0)),
                        }
                    else:
                        merged_users[bk] = dict(bv)
                found_data["users"] = merged_users
                _MASTER_INDEX_DIRTY = True
            buf_sl = _MASTER_INDEX_CACHE.get("sl_vault")
            if isinstance(buf_sl, dict) and buf_sl and not found_data.get("sl_vault"):
                found_data["sl_vault"] = dict(buf_sl)
                _MASTER_INDEX_DIRTY = True
        # C1r / 9r(8): Strip any durably forgotten users (local SQLite OR Mongo dm_forget on fresh-disk restart)
        _local_forgotten = dict(_load_master_index_forgotten(force=True) or {})
        _mongo_forgotten: Dict[str, float] = {}
        if isinstance(found_data.get("users"), dict) and found_data["users"]:
            try:
                from nexichat.database.chatbot import get_dm_forget_ts
                for _cand_uid in list(found_data["users"].keys()):
                    if str(_cand_uid).isdigit() and str(_cand_uid) not in _local_forgotten:
                        _m_fts = await get_dm_forget_ts(int(_cand_uid), bot_id=None)
                        if _m_fts > 0.0:
                            _mongo_forgotten[str(_cand_uid)] = _m_fts
            except Exception:
                pass
        if (_local_forgotten or _mongo_forgotten) and isinstance(found_data.get("users"), dict):
            _stripped_any = False
            for _fuid in list(_local_forgotten.keys()):
                if _fuid in found_data["users"]:
                    found_data["users"].pop(_fuid, None)
                    _stripped_any = True
            for _fuid, _f_ts in list(_mongo_forgotten.items()):
                _u_entry = found_data["users"].get(_fuid)
                if _u_entry is not None:
                    _u_ts = float(_u_entry.get("ts") or 0.0) if isinstance(_u_entry, dict) else 0.0
                    if _u_ts <= float(_f_ts or 0.0):
                        found_data["users"].pop(_fuid, None)
                        _stripped_any = True
            if _stripped_any:
                _MASTER_INDEX_DIRTY = True
        _MASTER_INDEX_CACHE = found_data
        _MASTER_INDEX_LOC = found_loc
        _MASTER_INDEX_LOOKUP_STATUS = "loaded"
        _MASTER_INDEX_LOAD_STATE = "loaded"
        if _MASTER_INDEX_NEEDS_RESIGN:
            _MASTER_INDEX_DIRTY = True
            _MASTER_INDEX_NEEDS_RESIGN = False
            if not _inside_upsert_lock:
                try:
                    resigned = await upsert_master_index(client)
                    if resigned:
                        _MASTER_INDEX_RESIGNED_ONCE = True
                except Exception:
                    logger.debug("Deferred #MASTER_INDEX HMAC re-sign failed", exc_info=True)
        else:
            _MASTER_INDEX_RESIGNED_ONCE = True
        if found_loc[0] and found_loc[1] > 0:
            try:
                await asyncio.wait_for(tg_archive_db.update_one(
                    {"_meta": "master_index"},
                    {"$set": {"chat_target": str(found_loc[0]), "msg_id": found_loc[1], "updated_at": time.time()}},
                    upsert=True,
                ), timeout=6.0)
            except Exception:
                pass
        _users_map = found_data.get("users") if isinstance(found_data.get("users"), dict) else {}
        for uid_str, uref in _users_map.items():
            if not isinstance(uref, dict):
                continue
            try:
                uid_int = int(uid_str)
                u_peer = uref.get("peer") or found_loc[0]
                u_ids = [int(x) for x in (uref.get("msg_ids") or []) if isinstance(x, int) and x > 0]
                if u_peer and u_ids:
                    seed_dm_telegram_ref(uid_int, u_peer, u_ids)
            except Exception:
                pass
        # V4-1: Also hydrate spill pointers into live DM ref index so evicted users are immediately recallable
        try:
            spill_map = _load_master_index_spill()
            for s_uid_str, s_uref in list((spill_map or {}).items()):
                if s_uid_str in _users_map or not isinstance(s_uref, dict):
                    continue
                try:
                    s_uid_int = int(s_uid_str)
                    s_peer = s_uref.get("peer") or found_loc[0]
                    s_ids = [int(x) for x in (s_uref.get("msg_ids") or []) if isinstance(x, int) and x > 0]
                    if s_peer and s_ids:
                        seed_dm_telegram_ref(s_uid_int, s_peer, s_ids)
                except Exception:
                    pass
        except Exception:
            pass
    else:
        _LAST_INDEX_LOOKUP_FAIL = time.time()
        if _saw_untrusted_or_invalid:
            _MASTER_INDEX_LOOKUP_STATUS = "untrusted"
            _MASTER_INDEX_LOAD_STATE = "load_failed"
        elif _had_lookup_error or (not candidates and client is None):
            _MASTER_INDEX_LOOKUP_STATUS = "error"
            _MASTER_INDEX_LOAD_STATE = "load_failed"
        else:
            _MASTER_INDEX_LOOKUP_STATUS = "not_found"
            _MASTER_INDEX_LOAD_STATE = "not_found"
    return found_data


import weakref as _weakref

_MASTER_INDEX_LOCKS: "_weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = _weakref.WeakKeyDictionary()


def _get_master_index_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _MASTER_INDEX_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _MASTER_INDEX_LOCKS[loop] = lock
    return lock


async def upsert_master_index(
    client: Optional[Client] = None,
    *,
    snapshot_ref: Optional[Dict[str, Any]] = None,
    shard_refs: Optional[Dict[str, Dict[str, Any]]] = None,
    bucket_refs: Optional[Dict[str, Dict[str, Any]]] = None,
    timeline_bucket_refs: Optional[Dict[str, Dict[str, Any]]] = None,
    sticker_vault_ref: Optional[Dict[str, Any]] = None,
    group_vault_ref: Optional[Dict[str, Any]] = None,
    user_ref: Optional[Tuple[int, Any, int]] = None,
) -> Optional[Tuple[Any, int]]:
    """
    Create or edit-in-place the single Pinned #MASTER_INDEX catalog message in Telegram DB
    so bots can locate snapshots, topic shards, 10 user buckets, 10 14-day timeline buckets, sticker/group vaults, and user transcripts directly.
    """
    async with _get_master_index_lock():
        return await _upsert_master_index_unlocked(
            client=client,
            snapshot_ref=snapshot_ref,
            shard_refs=shard_refs,
            bucket_refs=bucket_refs,
            timeline_bucket_refs=timeline_bucket_refs,
            sticker_vault_ref=sticker_vault_ref,
            group_vault_ref=group_vault_ref,
            user_ref=user_ref,
        )


async def _upsert_master_index_unlocked(
    client: Optional[Client] = None,
    *,
    snapshot_ref: Optional[Dict[str, Any]] = None,
    shard_refs: Optional[Dict[str, Dict[str, Any]]] = None,
    bucket_refs: Optional[Dict[str, Dict[str, Any]]] = None,
    timeline_bucket_refs: Optional[Dict[str, Dict[str, Any]]] = None,
    sticker_vault_ref: Optional[Dict[str, Any]] = None,
    group_vault_ref: Optional[Dict[str, Any]] = None,
    user_ref: Optional[Tuple[int, Any, int]] = None,
) -> Optional[Tuple[Any, int]]:
    global _MASTER_INDEX_CACHE, _MASTER_INDEX_LOC, _MASTER_INDEX_DIRTY, _LAST_INDEX_FLUSH_TS, _MASTER_INDEX_LOAD_STATE, _MASTER_INDEX_LOOKUP_STATUS
    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        _expected_tok = instance_leader_lease.fencing_token
        _fenced_ok = bool(instance_leader_lease.check_fencing_token(expected_token=_expected_tok))
    except Exception as _fence_err:
        _MASTER_INDEX_DIRTY = True
        logger.error("Aborting #MASTER_INDEX upsert: fencing check raised %s (N4-4).", _fence_err)
        return None
    if not _fenced_ok:
        _MASTER_INDEX_DIRTY = True
        logger.error("Aborting #MASTER_INDEX upsert: instance lease fenced/unengaged (N4-4).")
        return None
    # N4-1: Partial cache (e.g. users-only or sl_vault-only before full load) MUST trigger a real load
    # and NEVER overwrite a pinned index unless a full load succeeded OR the remote index is provably absent.
    _full_cache_loaded = bool(_MASTER_INDEX_CACHE) and (
        (_MASTER_INDEX_LOAD_STATE == "loaded" and _MASTER_INDEX_LOOKUP_STATUS == "loaded")
        or (
            isinstance(_MASTER_INDEX_CACHE, dict)
            and _MASTER_INDEX_CACHE.get("v") is not None
            and _MASTER_INDEX_LOOKUP_STATUS != "untrusted"
            and int(_MASTER_INDEX_LOC[1] or 0) <= 0
        )
    )
    if not _full_cache_loaded:
        _loaded_idx = None
        try:
            _loaded_idx = await load_master_index_from_telegram(client, force=True, _inside_upsert_lock=True)
        except Exception:
            _MASTER_INDEX_LOAD_STATE = "load_failed"
            _MASTER_INDEX_LOOKUP_STATUS = "error"
        _provably_absent = (
            _MASTER_INDEX_LOAD_STATE == "not_found"
            and _MASTER_INDEX_LOOKUP_STATUS == "not_found"
            and int(_MASTER_INDEX_LOC[1] or 0) <= 0
        )
        if (not _loaded_idx or _MASTER_INDEX_LOAD_STATE != "loaded") and not _provably_absent:
            _MASTER_INDEX_DIRTY = True
            logger.warning(
                "Aborting #MASTER_INDEX upsert: cache not fully loaded (load_state=%s, lookup_status=%s, loc_mid=%s); retaining dirty state (P2.3/N4-1 guard).",
                _MASTER_INDEX_LOAD_STATE,
                _MASTER_INDEX_LOOKUP_STATUS,
                int(_MASTER_INDEX_LOC[1] or 0),
            )
            return None

    from nexichat.storage_engine.mongo_concurrency import get_forget_tombstone_ts_async
    from nexichat.storage_engine.shard_router import mongo_shard_router as _msr_mi

    # Point 2/8: Verify live DB fencing token when coordination DB is active and lease is engaged
    _coord_db = _msr_mi.get_coordination_async_db()
    if _coord_db is not None and "inmemory" not in type(_coord_db).__name__.lower():
        try:
            from nexichat.storage_engine.instance_lease import instance_leader_lease as _ill_mi
            _lease_engaged = bool(
                _ill_mi.is_leader
                or getattr(_ill_mi, "_holder_id", "")
                or getattr(_ill_mi, "_fencing_token", 0) > 0
                or getattr(_ill_mi, "_config_mismatch", False)
                or getattr(_ill_mi, "_index_guard_failed", False)
            )
            if _lease_engaged and not await _ill_mi.verify_fencing_from_db_async(_coord_db, expected_token=_expected_tok):
                _MASTER_INDEX_DIRTY = True
                logger.error("Aborting #MASTER_INDEX upsert: DB lease doc fencing verification failed.")
                return None
        except Exception:
            pass

    # Point 8: Reload remote #MASTER_INDEX before merging when location is known so concurrent writes merge cleanly
    if int(_MASTER_INDEX_LOC[1] or 0) > 0 and client is not None:
        try:
            _local_pre = copy.deepcopy(_MASTER_INDEX_CACHE) if isinstance(_MASTER_INDEX_CACHE, dict) else {}
            _remote_fresh = await load_master_index_from_telegram(client, force=True, _inside_upsert_lock=True)
            if isinstance(_remote_fresh, dict) and _remote_fresh:
                _merged_idx = copy.deepcopy(_remote_fresh)
                # Merge users by newer ts
                _m_users = dict(_merged_idx.get("users") or {})
                for _uk, _uv in (_local_pre.get("users") or {}).items():
                    if not isinstance(_uv, dict):
                        continue
                    _cur = _m_users.get(_uk)
                    if not isinstance(_cur, dict) or int(_uv.get("ts") or 0) >= int(_cur.get("ts") or 0):
                        _m_users[_uk] = dict(_uv)
                _merged_idx["users"] = _m_users
                # Merge dict maps using canonical #MASTER_INDEX keys (buckets, shards, tl, ng_manifest)
                for _mk in ("buckets", "shards", "tl", "ng_manifest"):
                    _rm = dict(_merged_idx.get(_mk) or {})
                    _lm = _local_pre.get(_mk) or {}
                    if isinstance(_lm, dict):
                        for _k, _v in _lm.items():
                            if _k not in _rm:
                                _rm[_k] = _v
                            elif isinstance(_v, dict) and isinstance(_rm[_k], dict):
                                if int(_v.get("ts") or 0) >= int(_rm[_k].get("ts") or 0):
                                    _rm[_k] = _v
                    if _rm:
                        _merged_idx[_mk] = _rm
                for _sk in ("grp", "stk", "sl_vault", "snap"):
                    if _local_pre.get(_sk) and not _merged_idx.get(_sk):
                        _merged_idx[_sk] = _local_pre[_sk]
                _merged_idx["gen"] = max(int(_remote_fresh.get("gen") or 0), int(_local_pre.get("gen") or 0))
                _MASTER_INDEX_CACHE = _merged_idx
        except Exception:
            pass

    _seen_gen = int((_MASTER_INDEX_CACHE or {}).get("gen") or 0)
    _prev_writer = str((_MASTER_INDEX_CACHE or {}).get("writer_id") or "")
    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease as _ill_w
        _cur_writer = str(_ill_w.instance_id)
    except Exception:
        _cur_writer = "local"
    _same_writer_gen = (not _prev_writer) or (_prev_writer == _cur_writer)

    # Preserve sl_vault and any forward-compatible keys across upserts (N4-1) + stamp gen & writer_id (Point 8)
    idx = dict(_MASTER_INDEX_CACHE or {})
    idx.update({
        "v": 5,
        "gen": _seen_gen + 1,
        "writer_id": _cur_writer,
        "snap": dict(_MASTER_INDEX_CACHE.get("snap") or {}),
        "snap_hist": list(_MASTER_INDEX_CACHE.get("snap_hist") or []),
        "shards": dict(_MASTER_INDEX_CACHE.get("shards") or {}),
        "buckets": dict(_MASTER_INDEX_CACHE.get("buckets") or {}),
        "tl": dict(_MASTER_INDEX_CACHE.get("tl") or {}),
        "stk": dict(_MASTER_INDEX_CACHE.get("stk") or {}),
        "grp": dict(_MASTER_INDEX_CACHE.get("grp") or {}),
        "sl_vault": dict(_MASTER_INDEX_CACHE.get("sl_vault") or {}),
        "users": dict(_MASTER_INDEX_CACHE.get("users") or {}),
    })
    obsolete_msgs: Dict[str, List[int]] = {}

    if snapshot_ref:
        idx["snap"] = snapshot_ref
        new_mid = int(snapshot_ref.get("msg_id") or 0)
        new_peer = str(snapshot_ref.get("peer") or "")
        if new_mid > 0 and new_peer:
            hist = [h for h in idx["snap_hist"] if isinstance(h, dict) and h.get("msg_id")]
            if not any(int(h["msg_id"]) == new_mid for h in hist):
                hist.append({"peer": new_peer, "msg_id": new_mid})
            if len(hist) > 2:
                for old_h in hist[:-2]:
                    old_peer = str(old_h.get("peer") or new_peer)
                    old_mid = int(old_h.get("msg_id") or 0)
                    if old_mid > 0 and old_mid != new_mid:
                        obsolete_msgs.setdefault(old_peer, []).append(old_mid)
                hist = hist[-2:]
            idx["snap_hist"] = hist
    if shard_refs:
        idx["shards"].update(shard_refs)
    if bucket_refs:
        for bk, bref in bucket_refs.items():
            old_b = idx["buckets"].get(bk) or {}
            old_mid = int(old_b.get("msg_id") or 0)
            new_mid = int((bref or {}).get("msg_id") or 0)
            if old_mid > 0 and new_mid > 0 and old_mid != new_mid:
                obsolete_msgs.setdefault(str(old_b.get("peer") or bref.get("peer") or ""), []).append(old_mid)
        idx["buckets"].update(bucket_refs)
    if timeline_bucket_refs:
        for bk, tref in timeline_bucket_refs.items():
            old_t = idx["tl"].get(bk) or {}
            old_mid = int(old_t.get("msg_id") or 0)
            new_mid = int((tref or {}).get("msg_id") or 0)
            if old_mid > 0 and new_mid > 0 and old_mid != new_mid:
                obsolete_msgs.setdefault(str(old_t.get("peer") or tref.get("peer") or ""), []).append(old_mid)
        idx["tl"].update(timeline_bucket_refs)
    if sticker_vault_ref:
        idx["stk"] = sticker_vault_ref
    if group_vault_ref:
        idx["grp"] = group_vault_ref
    if user_ref:
        uid, u_peer, u_mid = user_ref
        _u_fts = await get_forget_tombstone_ts_async(int(uid), bot_id=0) if uid else 0.0
        if uid and u_peer and isinstance(u_mid, int) and u_mid > 0 and (_u_fts <= 0.0 or time.time() > _u_fts):
            key = str(int(uid))
            cur = idx["users"].get(key) or {"peer": str(u_peer), "msg_ids": [], "ts": 0}
            mids = [int(x) for x in cur.get("msg_ids", []) if isinstance(x, int)]
            if u_mid not in mids:
                mids.append(u_mid)
            idx["users"][key] = {"peer": str(u_peer), "msg_ids": mids[-12:], "ts": int(time.time())}
            if len(idx["users"]) > 250:
                _u_ordered = sorted(
                    idx["users"].items(),
                    key=lambda kv: float((kv[1] or {}).get("ts", 0)),
                    reverse=True,
                )
                _u_evicted = dict(_u_ordered[250:])
                if _u_evicted:
                    _record_master_index_spill_entries(_u_evicted)
                    _persist_master_index_spill()
                idx["users"] = dict(_u_ordered[:250])

    text = format_master_index_block(idx)
    peer, existing_mid = _MASTER_INDEX_LOC
    if not peer:
        targets = get_db_chats()
        peer = normalize_peer(targets[0]) if targets else None
    if not peer:
        return None

    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        if not instance_leader_lease.check_fencing_token(expected_token=_expected_tok):
            _MASTER_INDEX_DIRTY = True
            logger.error("Aborting #MASTER_INDEX write: fencing token changed/expired mid-flight (expected=%s) (N4-4).", _expected_tok)
            return None
    except Exception as _fence_err:
        _MASTER_INDEX_DIRTY = True
        logger.error("Aborting #MASTER_INDEX write: pre-write fencing check raised %s (N4-4).", _fence_err)
        return None
    was_new = existing_mid <= 0
    ref = await _edit_or_send_db_message(client, peer, existing_mid, text)
    if not ref or ref[1] <= 0:
        return None

    _MASTER_INDEX_CACHE = idx
    _MASTER_INDEX_LOC = ref
    _MASTER_INDEX_DIRTY = False
    _MASTER_INDEX_LOAD_STATE = "loaded"
    _MASTER_INDEX_LOOKUP_STATUS = "loaded"
    _LAST_INDEX_FLUSH_TS = time.time()

    if was_new:
        from nexichat import nexichat as main_app
        for cli in (main_app, client):
            if cli and getattr(cli, "is_connected", False) and hasattr(cli, "pin_chat_message"):
                try:
                    pin_res = cli.pin_chat_message(ref[0], ref[1], disable_notification=True)
                    if inspect.isawaitable(pin_res):
                        await asyncio.wait_for(pin_res, timeout=10.0)
                    break
                except Exception:
                    continue

    try:
        from nexichat.database.chatbot import tg_archive_db
        await asyncio.wait_for(tg_archive_db.update_one(
            {"_meta": "master_index"},
            {"$set": {"chat_target": str(ref[0]), "msg_id": ref[1], "updated_at": time.time()}},
            upsert=True,
        ), timeout=6.0)
    except Exception:
        pass
    if _same_writer_gen:
        for obs_peer, obs_ids in obsolete_msgs.items():
            if obs_peer and obs_ids:
                try:
                    await delete_telegram_messages_safe(client, obs_peer, obs_ids)
                except Exception:
                    pass
    return ref


async def save_topic_shards_to_telegram(
    client: Optional[Client],
    replies_list: List[Dict[str, Any]],
    qa_dict: Dict[str, str],
) -> Dict[str, int]:
    """
    Organize learned chat replies & Q&A into compact topic shard messages in Telegram DB
    (edited in place rather than spamming duplicate posts) so shrunk RAM can lazily reload by topic.
    """
    if not client and not getattr(config, "DATABASE_CHANNEL", None) and not get_db_chats():
        return {}

    if not _MASTER_INDEX_CACHE:
        try:
            await load_master_index_from_telegram(client)
        except Exception:
            pass

    buckets: Dict[str, Dict[str, Any]] = {}
    for r in replies_list[:2000]:
        w = str(r.get("word") or "").strip()
        c = str(r.get("content") or "").strip()
        if not w or not c:
            continue
        topic = classify_reply_topic(f"{w} {c}")
        b = buckets.setdefault(topic, {"r": [], "qa": {}})
        if len(b["r"]) < 104:
            b["r"].append({
                "w": w[:90],
                "c": c[:160],
                "s": r.get("source", "group"),
                "p": int(r.get("priority", 1)),
                "sc": int(r.get("score", 0)),
            })

    for q, a in list(qa_dict.items())[:800]:
        topic = classify_reply_topic(f"{q} {a}")
        b = buckets.setdefault(topic, {"r": [], "qa": {}})
        if len(b["qa"]) < 18:
            b["qa"][str(q)[:90]] = str(a)[:180]

    shards_index = dict(_MASTER_INDEX_CACHE.get("shards") or {})
    updated_refs: Dict[str, Dict[str, Any]] = {}
    targets = get_db_chats()
    default_peer = normalize_peer(targets[0]) if targets else None

    for topic, bdata in buckets.items():
        if not bdata["r"] and not bdata["qa"]:
            continue
        existing = shards_index.get(topic) or {}
        target_peer = existing.get("peer") or default_peer
        existing_mid = int(existing.get("msg_id") or 0)
        existing_pages = [int(p) for p in (existing.get("pages") or []) if isinstance(p, int) and p > 0]
        if not existing_pages and existing_mid > 0:
            existing_pages = [existing_mid]
            if int(existing.get("next_msg_id") or 0) > 0:
                existing_pages.append(int(existing["next_msg_id"]))
        if not target_peer:
            continue

        all_r = list(bdata["r"])
        chunks: List[Dict[str, Any]] = []
        idx_pos = 0
        # Split cleanly into up to 4 pages (Page 1 gets Q&A + up to 24 replies, subsequent pages get 26 replies)
        while (idx_pos < len(all_r) or not chunks) and len(chunks) < 4:
            take = 24 if not chunks else 26
            page_dict: Dict[str, Any] = {
                "r": all_r[idx_pos : idx_pos + take],
                "qa": dict(bdata["qa"]) if not chunks else {},
            }
            p_json = json.dumps(page_dict, ensure_ascii=False, separators=(",", ":"), default=str)
            while len(p_json) > 3050 and len(page_dict["r"]) > 2:
                page_dict["r"].pop()
                p_json = json.dumps(page_dict, ensure_ascii=False, separators=(",", ":"), default=str)
            idx_pos += max(len(page_dict["r"]), 1)
            chunks.append(page_dict)

        # Save pages backwards (Page N -> ... -> Page 1) so every page embeds "next" pointer cleanly
        saved_page_mids: List[Optional[int]] = [None] * len(chunks)
        next_mid = 0
        for p_idx in range(len(chunks) - 1, -1, -1):
            p_obj = chunks[p_idx]
            if next_mid > 0:
                p_obj["next"] = next_mid
            p_json = json.dumps(p_obj, ensure_ascii=False, separators=(",", ":"), default=str)
            page_suffix = "" if p_idx == 0 else f" (PAGE {p_idx + 1})"
            shard_text = (
                f"✦ **#DATABASE #TOPIC_SHARD #{topic.upper()}{page_suffix}** ✦\n"
                f"📅 `{datetime.now(_IST_TIMEZONE).strftime('%Y-%m-%d %H:%M')}`\n"
                f"```json\n{p_json}\n```"
            )
            cur_edit_mid = existing_pages[p_idx] if p_idx < len(existing_pages) else 0
            ref = await _edit_or_send_db_message(client, target_peer, cur_edit_mid, shard_text)
            if ref and ref[1] > 0:
                saved_page_mids[p_idx] = ref[1]
                next_mid = ref[1]

        valid_mids = [m for m in saved_page_mids if isinstance(m, int) and m > 0]
        if valid_mids:
            s_ref: Dict[str, Any] = {
                "peer": str(target_peer),
                "msg_id": valid_mids[0],
                "ts": int(time.time()),
            }
            if len(valid_mids) > 1:
                s_ref["next_msg_id"] = valid_mids[1]
                s_ref["pages"] = valid_mids
            updated_refs[topic] = s_ref

    if updated_refs:
        try:
            if await upsert_master_index(client, shard_refs=updated_refs) is None:
                if isinstance(_MASTER_INDEX_CACHE, dict):
                    _MASTER_INDEX_CACHE.setdefault("shards", {}).update(updated_refs)
                globals()["_MASTER_INDEX_DIRTY"] = True
                logger.error("Aborting shard_refs sync: upsert_master_index returned None; retained refs & dirty state (7r2).")
                return {}
        except Exception as exc:
            if isinstance(_MASTER_INDEX_CACHE, dict):
                _MASTER_INDEX_CACHE.setdefault("shards", {}).update(updated_refs)
            globals()["_MASTER_INDEX_DIRTY"] = True
            logger.error("Aborting shard_refs sync: upsert_master_index raised %s; retained refs & dirty state (7r2).", exc)
            return {}
    return {k: v["msg_id"] for k, v in updated_refs.items()}


_LAST_BUCKET_STATE: Dict[str, Tuple[int, str]] = _reg_tg_cache(_TGBoundedDict(max_size=2000), "tg_last_bucket_state")


def _resolve_user_dm_ref(
    uid_int: int,
    bot_id: Optional[Any],
    user_refs_map: Dict[Any, Dict[str, Any]],
    idx_users: Dict[str, Any],
) -> Tuple[List[int], str]:
    """Collect #DM_CHAT msg_ids & peer across main bot and cloned/ID bot tuple keys."""
    mids: List[int] = []
    peer_out = ""

    def _collect(entry: Any) -> None:
        nonlocal peer_out
        if not isinstance(entry, dict):
            return
        for mid in (entry.get("msg_ids") or []):
            if isinstance(mid, int) and mid > 0 and mid not in mids:
                mids.append(mid)
        p = str(entry.get("chat_target") or entry.get("peer") or "").strip()
        if p and not peer_out:
            peer_out = p

    if bot_id is not None:
        _collect(user_refs_map.get((bot_id, uid_int)))
    _collect(user_refs_map.get(uid_int))
    _collect(user_refs_map.get(str(uid_int)))
    for k, v in user_refs_map.items():
        if isinstance(k, tuple) and len(k) == 2 and k[1] == uid_int:
            _collect(v)
    _collect(idx_users.get(str(uid_int)))
    return (mids[-24:], peer_out if mids else "")


async def _read_bucket_map_from_msg(
    msg: Any,
    *,
    client: Optional[Client] = None,
) -> Optional[Dict[str, Any]]:
    """Decode inline JSON or gzipped .json.gz document payload from one #USER_BUCKET message."""
    if not msg:
        return None
    raw_txt = getattr(msg, "text", None) or getattr(msg, "caption", None) or ""
    match = re.search(r"\{[\s\S]*\}", raw_txt)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

    _doc1 = getattr(msg, "document", None)
    if _doc1 and _doc_size_ok(_doc1):
        from nexichat import nexichat as main_app
        for cli in (client, main_app):
            if cli and hasattr(cli, "download_media"):
                try:
                    dl = cli.download_media(msg, in_memory=True)
                    if inspect.isawaitable(dl):
                        dl = await asyncio.wait_for(dl, timeout=25.0)
                    raw_b = dl.getvalue() if isinstance(dl, io.BytesIO) else (bytes(dl) if isinstance(dl, (bytes, bytearray)) else None)
                    if raw_b:
                        try:
                            txt_js = _safe_gzip_decompress(raw_b).decode("utf-8")
                        except Exception:
                            txt_js = raw_b.decode("utf-8")
                        parsed = json.loads(txt_js)
                        if isinstance(parsed, dict):
                            return parsed
                except Exception:
                    continue
    return None


def _norm_bucket_bot_id(bid: Any) -> Optional[Any]:
    if bid is None or isinstance(bid, bool):
        return None
    if isinstance(bid, int):
        return bid if bid != 0 else None
    s = str(bid).strip()
    if not s or s.lower() == "main":
        return None
    try:
        val = int(s)
        return val if val != 0 else None
    except (TypeError, ValueError):
        return s


def _bucket_owner(rec: Any) -> Optional[Any]:
    if not isinstance(rec, dict):
        return None
    return _norm_bucket_bot_id(rec.get("_b"))


def _find_bucket_key(b_map: Dict[str, Any], uid_int: int, owner_bid: Optional[Any]) -> Optional[str]:
    if owner_bid is not None:
        sk = f"{owner_bid}:{uid_int}"
        if sk in b_map:
            return sk
    pk = str(uid_int)
    if pk in b_map and _bucket_owner(b_map[pk]) == owner_bid:
        return pk
    return None


def _put_bucket_entry(
    b_map: Dict[str, Any],
    uid_int: int,
    owner_bid: Optional[Any],
    new_rec: Dict[str, Any],
    *,
    merge: bool = False,
) -> str:
    rec_copy = dict(new_rec)
    if owner_bid is not None:
        rec_copy["_b"] = owner_bid
    else:
        rec_copy.pop("_b", None)

    ek = _find_bucket_key(b_map, uid_int, owner_bid)
    if ek is not None:
        if merge and isinstance(b_map.get(ek), dict):
            merged_rec = dict(b_map[ek])
            is_full_profile_sync = "i" in rec_copy
            if is_full_profile_sync:
                for state_k in ("ang", "aks", "agr", "psd"):
                    merged_rec.pop(state_k, None)
            merged_rec.update({fk: fv for fk, fv in rec_copy.items() if fv or fk == "_b"})
            b_map[ek] = merged_rec
        else:
            b_map[ek] = rec_copy
        return ek

    pk = str(uid_int)
    if pk not in b_map:
        b_map[pk] = rec_copy
        return pk

    existing_owner = _bucket_owner(b_map[pk])
    if owner_bid is None and existing_owner is not None:
        b_map[f"{existing_owner}:{uid_int}"] = b_map.pop(pk)
        b_map[pk] = rec_copy
        return pk

    sk = f"{owner_bid}:{uid_int}" if owner_bid is not None else pk
    b_map[sk] = rec_copy
    return sk


async def save_user_buckets_to_telegram(
    client: Optional[Client],
    profiles_list: List[Dict[str, Any]],
    user_refs_map: Dict[Any, Dict[str, Any]],
) -> Dict[str, int]:
    """
    Persist cold user profiles & #DM_CHAT pointers across 10 hash buckets (user_id % 10)
    safely merging with existing Telegram bucket contents so offloaded users & clone IDs never vanish.
    """
    if not profiles_list and not user_refs_map:
        return {}
    if not _MASTER_INDEX_CACHE:
        try:
            await load_master_index_from_telegram(client)
        except Exception:
            pass

    idx_users = dict(_MASTER_INDEX_CACHE.get("users") or {})
    buckets_payload: Dict[str, Dict[str, Any]] = {}
    from nexichat.storage_engine.mongo_concurrency import get_forget_tombstone_ts_async, next_bucket_generation_async
    for prof in profiles_list:
        uid = prof.get("user_id")
        if not uid:
            continue
        try:
            uid_int = int(uid)
        except (TypeError, ValueError):
            continue
        _p_fts = await get_forget_tombstone_ts_async(uid_int, bot_id=prof.get("bot_id"))
        _p_ts = float(prof.get("last_seen") or prof.get("updated_at") or 0.0)
        if _p_fts > 0.0 and (_p_ts <= 0.0 or _p_ts <= _p_fts):
            continue
        b_key = str(uid_int % 10)
        b_map = buckets_payload.setdefault(b_key, {})
        prof_bid = _norm_bucket_bot_id(prof.get("bot_id"))
        mids, peer_str = _resolve_user_dm_ref(uid_int, prof_bid, user_refs_map, idx_users)
        rec: Dict[str, Any] = {
            "n": str(prof.get("name") or "Friend")[:24],
            "i": int(prof.get("interactions", 1)),
        }
        if prof.get("topics"):
            rec["t"] = list(prof["topics"])[:5]
        if prof.get("facts"):
            rec["f"] = list(prof["facts"])[:4]
        if prof.get("group_notes"):
            rec["gn"] = list(prof["group_notes"])[:3]
        if prof.get("last_group_chat") and isinstance(prof["last_group_chat"], dict):
            lg = prof["last_group_chat"]
            rec["lg"] = {
                "cid": lg.get("chat_id"),
                "ti": str(lg.get("title") or "")[:36],
                "u": str(lg.get("user_msg") or "")[:70],
                "b": str(lg.get("bot_reply") or "")[:70],
                "ts": round(float(lg.get("ts") or 0.0)),
            }
        if prof.get("last_seen"):
            rec["ls"] = round(float(prof.get("last_seen") or 0.0))
        if prof.get("diary_card"):
            rec["d"] = str(prof["diary_card"])[:140]
        if prof.get("relationship_stage") and prof["relationship_stage"] != "new":
            rec["st"] = prof["relationship_stage"]
        if int(prof.get("engagement_score", 0)) != 0:
            rec["e"] = int(prof["engagement_score"])
        now_b = time.time()
        ang_u = float(prof.get("angry_until", 0.0) or 0.0)
        if ang_u > now_b:
            rec["ang"] = round(ang_u)
        aks_v = int(prof.get("anger_strikes", 0) or 0)
        if aks_v > 0:
            rec["aks"] = aks_v
        agr_v = str(prof.get("anger_reason") or "")
        if agr_v and ang_u > now_b:
            rec["agr"] = agr_v[:24]
        psd_u = float(prof.get("paused_until", 0.0) or 0.0)
        if psd_u > now_b:
            rec["psd"] = round(psd_u)
        mood_v = str(prof.get("mood") or "normal")
        if mood_v and mood_v not in ("chill", "normal"):
            rec["m"] = mood_v[:16]
        arc_v = [str(x)[:16] for x in (prof.get("mood_arc") or []) if x][-3:]
        if arc_v and arc_v != ["normal"]:
            rec["ma"] = arc_v
        sp_v = prof.get("style_pref")
        if isinstance(sp_v, dict) and sp_v.get("lang") and sp_v.get("lang") != "hinglish":
            rec["sp"] = {"lang": str(sp_v.get("lang"))[:12], "len": str(sp_v.get("len") or "short")[:12]}
        if mids:
            rec["mids"] = mids
            if peer_str:
                rec["peer"] = peer_str
        _put_bucket_entry(b_map, uid_int, prof_bid, rec)

    for k, _ref_info in list(user_refs_map.items()):
        if isinstance(k, tuple) and len(k) == 2 and isinstance(k[1], int):
            ref_bid, uid_int = _norm_bucket_bot_id(k[0]), k[1]
        elif isinstance(k, int):
            ref_bid, uid_int = None, k
        else:
            continue
        b_key = str(uid_int % 10)
        b_map = buckets_payload.setdefault(b_key, {})
        existing_k = _find_bucket_key(b_map, uid_int, ref_bid)
        mids, peer_str = _resolve_user_dm_ref(uid_int, ref_bid, user_refs_map, idx_users)
        if existing_k is not None:
            if mids and not b_map[existing_k].get("mids"):
                b_map[existing_k]["mids"] = mids
                if peer_str:
                    b_map[existing_k]["peer"] = peer_str
        elif mids:
            entry: Dict[str, Any] = {"n": "Friend", "mids": mids}
            if peer_str:
                entry["peer"] = peer_str
            _put_bucket_entry(b_map, uid_int, ref_bid, entry)

    existing_buckets = dict(_MASTER_INDEX_CACHE.get("buckets") or {})
    changed_refs: Dict[str, Dict[str, Any]] = {}
    returned_mids: Dict[str, int] = {}
    targets = get_db_chats()
    default_peer = normalize_peer(targets[0]) if targets else None
    from nexichat import nexichat as main_app

    from nexichat.utils.cache_utils import LoopLockRegistry
    _bucket_locks = globals().setdefault("_USER_BUCKET_LOCKS", LoopLockRegistry(max_entries=128))

    for b_key, users_dict in buckets_payload.items():
        if not users_dict:
            continue
        async with _bucket_locks.acquire(f"user_bucket:{b_key}"):
            cur = (dict(_MASTER_INDEX_CACHE.get("buckets") or {}).get(b_key) or existing_buckets.get(b_key) or {})
            target_peer = cur.get("peer") or default_peer
            existing_mid = int(cur.get("msg_id") or 0)
            if not target_peer:
                continue

            # Safely merge with any existing entries already stored in Telegram #USER_BUCKET_{b_key}
            # A7: Abort bucket save if existing bucket fetch/parse fails — NEVER overwrite with empty map!
            merged_users: Dict[str, Any] = {}
            if existing_mid > 0:
                try:
                    old_msgs = await fetch_telegram_messages_by_ids(target_peer, [existing_mid], client=client)
                    if not old_msgs:
                        logger.warning("Aborting user bucket %s save: failed to fetch existing msg %s", b_key, existing_mid)
                        continue
                    if not _is_trusted_db_message_sender(old_msgs[0], client=client):
                        logger.warning("Aborting user bucket %s save: untrusted existing msg %s (N4-2)", b_key, existing_mid)
                        continue
                    old_map = await _read_bucket_map_from_msg(old_msgs[0], client=client)
                    if not isinstance(old_map, dict):
                        logger.warning("Aborting user bucket %s save: failed to parse existing msg %s", b_key, existing_mid)
                        continue
                    merged_users.update(old_map)
                except Exception as _bk_err:
                    logger.warning("Aborting user bucket %s save due to read error: %s", b_key, _bk_err)
                    continue
            for uid_s, new_rec in users_dict.items():
                uid_s_str = str(uid_s)
                try:
                    uid_int_entry = int(uid_s_str.rsplit(":", maxsplit=1)[-1])
                except (TypeError, ValueError):
                    continue
                entry_owner = _bucket_owner(new_rec)
                if entry_owner is None and ":" in uid_s_str:
                    entry_owner = _norm_bucket_bot_id(uid_s_str.split(":", 1)[0])
                _put_bucket_entry(merged_users, uid_int_entry, entry_owner, new_rec, merge=True)

            body_json = json.dumps(merged_users, ensure_ascii=False, separators=(",", ":"), sort_keys=True, default=str)
            body_sig = hashlib.sha256(body_json.encode("utf-8", errors="ignore")).hexdigest()[:24]
            if existing_mid > 0 and _LAST_BUCKET_STATE.get(b_key) == (existing_mid, body_sig):
                returned_mids[b_key] = existing_mid
                continue

            ref = None
            if len(body_json) <= 3200:
                bucket_text = (
                    f"✦ **#DATABASE #USER_BUCKET_{b_key}** ✦\n"
                    f"👥 `users={len(merged_users)}` • `{datetime.now(_IST_TIMEZONE).strftime('%Y-%m-%d %H:%M')}`\n"
                    f"```json\n{body_json}\n```"
                )
                ref = await _edit_or_send_db_message(client, target_peer, existing_mid, bucket_text)
            else:
                gz_bytes = await asyncio.wait_for(asyncio.to_thread(gzip.compress, body_json.encode("utf-8"), compresslevel=6), timeout=15.0)
                caption = (
                    f"✦ **#DATABASE #USER_BUCKET_{b_key}** ✦\n"
                    f"📦 Compressed User Index (`users={len(merged_users)}`)"
                )
                _cli_cands = (main_app,) if (main_app is client) else (main_app, client)
                for cli in _cli_cands:
                    if cli and getattr(cli, "is_connected", False) and hasattr(cli, "send_document"):
                        try:
                            bio = io.BytesIO(gz_bytes)
                            bio.name = f"anshika_bucket_{b_key}.json.gz"
                            sent = await asyncio.wait_for(cli.send_document(normalize_peer(target_peer), document=bio, caption=caption), timeout=25.0)
                            mid = getattr(sent, "id", None)
                            if isinstance(mid, int) and mid > 0:
                                ref = (normalize_peer(target_peer), mid)
                                break
                        except Exception:
                            continue

            if ref and ref[1] > 0:
                if len(_LAST_BUCKET_STATE) >= 512 and b_key not in _LAST_BUCKET_STATE:
                    _LAST_BUCKET_STATE.pop(next(iter(_LAST_BUCKET_STATE)), None)
                _LAST_BUCKET_STATE[b_key] = (ref[1], body_sig)
                _b_gen = await next_bucket_generation_async(f"user_bucket:{b_key}")
                changed_refs[b_key] = {"peer": str(ref[0]), "msg_id": ref[1], "cnt": len(merged_users), "gen": _b_gen, "ts": int(time.time())}
                returned_mids[b_key] = ref[1]

    if changed_refs:
        try:
            if await upsert_master_index(client, bucket_refs=changed_refs) is None:
                if isinstance(_MASTER_INDEX_CACHE, dict):
                    _MASTER_INDEX_CACHE.setdefault("buckets", {}).update(changed_refs)
                globals()["_MASTER_INDEX_DIRTY"] = True
                logger.error("Aborting bucket_refs sync: upsert_master_index returned None; retained refs & dirty state (7r2).")
                return {}
        except Exception as exc:
            if isinstance(_MASTER_INDEX_CACHE, dict):
                _MASTER_INDEX_CACHE.setdefault("buckets", {}).update(changed_refs)
            globals()["_MASTER_INDEX_DIRTY"] = True
            logger.error("Aborting bucket_refs sync: upsert_master_index raised %s; retained refs & dirty state (7r2).", exc)
            return {}
    return returned_mids


async def fetch_user_from_bucket_telegram(
    user_id: int,
    client: Optional[Client] = None,
    *,
    bot_id: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """
    Cold recall by hash bucket (`user_id % 10`): retrieves a forgotten user's profile & #DM_CHAT msg_ids
    even if RAM and MongoDB were wiped and thousands of users exist beyond #MASTER_INDEX top 30.
    """
    if not user_id:
        return None
    idx = await load_master_index_from_telegram(client)
    if not idx:
        return None
    b_key = str(int(user_id) % 10)
    b_ref = (idx.get("buckets") or {}).get(b_key)
    if not b_ref or not b_ref.get("msg_id"):
        return None

    peer = b_ref.get("peer") or _MASTER_INDEX_LOC[0]
    if not peer:
        targets = get_db_chats()
        peer = targets[0] if targets else None
    if not peer:
        return None

    msgs = await fetch_telegram_messages_by_ids(peer, [int(b_ref["msg_id"])], client=client)
    if not msgs or not _is_trusted_db_message_sender(msgs[0], bot_id=bot_id if isinstance(bot_id, int) else None, client=client):
        return None
    bucket_map = await _read_bucket_map_from_msg(msgs[0], client=client)
    if not isinstance(bucket_map, dict):
        return None

    norm_bid = _norm_bucket_bot_id(bot_id)
    rec_key = _find_bucket_key(bucket_map, int(user_id), norm_bid)
    u_rec = bucket_map.get(rec_key) if rec_key is not None else None
    if not isinstance(u_rec, dict):
        return None

    from nexichat.database.chatbot import seed_dm_telegram_ref, _user_vivid_memory, _scoped_key, get_dm_forget_ts
    # 9r(1): Never resurrect or seed a forgotten user's bucket record (bot-scoped tombstone)
    forget_ts = await get_dm_forget_ts(int(user_id), bot_id=bot_id)
    if forget_ts > 0.0 and float(u_rec.get("ts") or 0.0) <= forget_ts:
        return None
    u_peer = u_rec.get("peer") or str(peer)
    mids = [int(x) for x in (u_rec.get("mids") or []) if isinstance(x, int) and x > 0]
    if mids and u_peer:
        seed_dm_telegram_ref(int(user_id), u_peer, mids, bot_id=bot_id)

    lg_raw = u_rec.get("lg")
    last_group_chat = None
    if isinstance(lg_raw, dict):
        last_group_chat = {
            "chat_id": lg_raw.get("cid"),
            "title": str(lg_raw.get("ti") or ""),
            "user_msg": str(lg_raw.get("u") or ""),
            "bot_reply": str(lg_raw.get("b") or ""),
            "ts": float(lg_raw.get("ts") or 0.0),
        }

    now_rest = time.time()
    ang_until = float(u_rec.get("ang") or 0.0)
    psd_until = float(u_rec.get("psd") or 0.0)
    sp_raw = u_rec.get("sp")
    style_pref = {
        "lang": str((sp_raw or {}).get("lang") or "hinglish") if isinstance(sp_raw, dict) else "hinglish",
        "len": str((sp_raw or {}).get("len") or "short") if isinstance(sp_raw, dict) else "short",
        "eng_cnt": 0,
        "hi_cnt": 0,
        "hg_cnt": 0,
    }
    mood_val = str(u_rec.get("m") or "normal")
    mood_arc_val = list(u_rec.get("ma") or [mood_val])[-3:]

    mem_obj = {
        "user_id": int(user_id),
        "name": u_rec.get("n") or "Friend",
        "username": "",
        "interactions": int(u_rec.get("i", 1)),
        "created_at": now_rest,
        "last_seen": float(u_rec.get("ls") or 0.0),
        "topics": list(u_rec.get("t") or []),
        "facts": list(u_rec.get("f") or []),
        "group_notes": list(u_rec.get("gn") or []),
        "last_group_chat": last_group_chat,
        "call_names": [],
        "mood": mood_val,
        "mood_arc": mood_arc_val,
        "chat_vibe": "guarded/strict" if ang_until > now_rest else "warm/friendly",
        "engagement_score": int(u_rec.get("e", 0)),
        "paused_until": psd_until if psd_until > now_rest else 0.0,
        "angry_until": ang_until if ang_until > now_rest else 0.0,
        "anger_strikes": int(u_rec.get("aks", 0) or 0),
        "anger_reason": str(u_rec.get("agr") or "") if ang_until > now_rest else "",
        "relationship_stage": u_rec.get("st") or "new",
        "style_pref": style_pref,
        "ai_life_notes": [],
        "last_distilled_turns": 0,
        "diary_card": u_rec.get("d") or "",
        "last_summary": "",
        "scheduled_events": [],
        "dialogue": [],
    }
    _user_vivid_memory[_scoped_key(int(user_id), bot_id)] = mem_obj
    return mem_obj


async def _read_shard_chain(
    peer: Any,
    shard_ref: Dict[str, Any],
    *,
    client: Optional[Client] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """Follow multi-page shard chain (`next` / `pages`) and parse all replies & Q&A dicts."""
    replies_out: List[Dict[str, Any]] = []
    qa_out: Dict[str, str] = {}
    visited: set = set()
    queue_mids: List[int] = [int(shard_ref["msg_id"])]
    for p in (shard_ref.get("pages") or []):
        if isinstance(p, int) and p > 0 and p not in queue_mids:
            queue_mids.append(p)
    fallback_next = int(shard_ref.get("next_msg_id") or 0)
    if fallback_next > 0 and fallback_next not in queue_mids:
        queue_mids.append(fallback_next)

    idx = 0
    while idx < len(queue_mids) and len(visited) < 6:
        cur_mid = queue_mids[idx]
        idx += 1
        if cur_mid in visited or cur_mid <= 0:
            continue
        visited.add(cur_mid)
        msgs = await fetch_telegram_messages_by_ids(peer, [cur_mid], client=client)
        for m in msgs:
            if not _is_trusted_db_message_sender(m, client=client):
                logger.warning("Skipping untrusted Telegram topic shard msg id=%s (N4-2).", getattr(m, "id", None))
                continue
            txt = getattr(m, "text", None) or getattr(m, "caption", None) or ""
            match = re.search(r"\{[\s\S]*\}", txt)
            if not match:
                continue
            try:
                data = json.loads(match.group(0))
            except Exception:
                continue
            for item in data.get("r") or []:
                w = item.get("w")
                c = item.get("c")
                if w and c:
                    replies_out.append({
                        "word": w,
                        "content": c,
                        "source": item.get("s", "group"),
                        "priority": int(item.get("p", 1)),
                        "score": int(item.get("sc", 0)),
                    })
            for q, a in (data.get("qa") or {}).items():
                if q and a:
                    qa_out[str(q)] = str(a)
            nxt = data.get("next")
            if isinstance(nxt, int) and nxt > 0 and nxt not in visited and nxt not in queue_mids:
                queue_mids.append(nxt)
    return (replies_out, qa_out)


async def fetch_topic_shard_from_telegram(topic: str, client: Optional[Client] = None) -> int:
    """
    On-demand cold recall: download ONLY one topic shard message chain from Telegram DB into RAM
    when Koyeb cache was shrunk or cold after restart. Returns number of hydrated entries.
    """
    if not topic:
        return 0
    idx = await load_master_index_from_telegram(client)
    if not idx:
        return 0
    shard_ref = (idx.get("shards") or {}).get(topic)
    if not shard_ref or not shard_ref.get("msg_id"):
        return 0

    peer = shard_ref.get("peer") or _MASTER_INDEX_LOC[0]
    if not peer:
        targets = get_db_chats()
        peer = targets[0] if targets else None
    if not peer:
        return 0

    replies_out, qa_out = await _read_shard_chain(peer, shard_ref, client=client)
    hydrated = 0
    from nexichat.database.chatbot import save_chat_reply, save_qa_pair
    for item in replies_out:
        await save_chat_reply(
            item["word"],
            "text",
            item["content"],
            client=None,
            source=item.get("source", "group"),
            score=int(item.get("score", 0) or 0),
        )
        hydrated += 1
    for q, a in qa_out.items():
        await save_qa_pair(q, a, client=None, source="ai")
        hydrated += 1
    return hydrated


async def hydrate_cold_store_from_telegram_shards(client: Optional[Client] = None) -> int:
    """
    Index ALL Topic Shard storage messages & pages from Telegram DB channel straight into
    local disk SQLite cold_store (zero RAM bloat, instant 1ms offline lookups across all topics!).
    """
    idx = await load_master_index_from_telegram(client)
    if not idx:
        return 0
    shards = idx.get("shards") or {}
    if not shards:
        return 0

    from nexichat.database.cold_store import flush_to_cold_store
    from nexichat.database.chatbot import normalize_hinglish

    all_replies: List[Dict[str, Any]] = []
    all_qa: Dict[str, str] = {}
    for shard_ref in shards.values():
        if not isinstance(shard_ref, dict) or not shard_ref.get("msg_id"):
            continue
        peer = shard_ref.get("peer") or _MASTER_INDEX_LOC[0]
        if not peer:
            targets = get_db_chats()
            peer = targets[0] if targets else None
        if not peer:
            continue
        try:
            r_list, q_map = await _read_shard_chain(peer, shard_ref, client=client)
            for item in r_list:
                w_low = str(item["word"]).strip().lower()
                item["word_norm"] = normalize_hinglish(w_low) or w_low
            all_replies.extend(r_list)
            all_qa.update(q_map)
        except Exception:
            continue

    if not all_replies and not all_qa:
        return 0
    return flush_to_cold_store(all_replies, all_qa)


async def restore_snapshot_from_telegram(
    client: Optional[Client] = None,
    *,
    snapshot_msg_id: Optional[int] = None,
    chat_target: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Download and decompress the latest #MEMORY_SNAPSHOT (.json.gz) directly into RAM
    from Telegram DB Channel (using Pinned #MASTER_INDEX or explicit msg_id, zero disk writes).
    """
    result = {"restored": False, "replies": 0, "qa": 0, "profiles": 0}
    target_peer = chat_target
    target_mid = int(snapshot_msg_id or 0)

    if target_mid <= 0:
        idx = await load_master_index_from_telegram(client)
        snap = (idx or {}).get("snap") or {}
        target_mid = int(snap.get("msg_id") or 0)
        if not target_peer:
            target_peer = snap.get("peer") or _MASTER_INDEX_LOC[0]

    if not target_peer:
        targets = get_db_chats()
        target_peer = targets[0] if targets else None
    if not target_peer or target_mid <= 0:
        return result

    from nexichat import nexichat as main_app

    msgs = await fetch_telegram_messages_by_ids(target_peer, [target_mid], client=client)
    if not msgs:
        return result
    msg = msgs[0]
    if not _is_trusted_db_message_sender(msg, client=client):
        logger.warning("Rejecting untrusted Telegram #DB_SNAPSHOT msg id=%s (N4-2).", getattr(msg, "id", None))
        return result

    download_clients: List[Client] = []
    if client and hasattr(client, "download_media"):
        download_clients.append(client)
    if main_app and main_app is not client and getattr(main_app, "is_connected", False) and hasattr(main_app, "download_media"):
        download_clients.append(main_app)

    _doc2 = getattr(msg, "document", None)
    if _doc2 and not _doc_size_ok(_doc2):
        return result
    raw_bytes: Optional[bytes] = None
    for cli in download_clients:
        try:
            dl = cli.download_media(msg, in_memory=True)
            if inspect.isawaitable(dl):
                dl = await asyncio.wait_for(dl, timeout=25.0)
            if isinstance(dl, io.BytesIO):
                raw_bytes = dl.getvalue()
            elif isinstance(dl, (bytes, bytearray)):
                raw_bytes = bytes(dl)
            if raw_bytes:
                break
        except Exception as e:
            logger.debug(f"Snapshot in-memory download failed: {e}")

    if not raw_bytes:
        return result

    try:
        _snap_hmac_key = (os.getenv("TG_DB_HMAC_KEY") or "").strip()
        _is_trusted_snap = False
        if raw_bytes.startswith((b"NXE1", b"NXE2")):
            if not _snap_hmac_key:
                logger.warning("Encrypted Telegram snapshot cannot be decrypted without TG_DB_HMAC_KEY")
                return result
            from nexichat.utils.crypto_vault import decrypt_bytes
            raw_bytes, _ = decrypt_bytes(raw_bytes, key_env="TG_DB_HMAC_KEY", secret=_snap_hmac_key, try_legacy=True)
            _is_trusted_snap = True
        try:
            decompressed = _safe_gzip_decompress(raw_bytes).decode("utf-8")
        except Exception:
            decompressed = raw_bytes.decode("utf-8")
        payload = json.loads(decompressed)
        if not isinstance(payload, dict):
            return result

        from nexichat.database.chatbot import hydrate_from_telegram_snapshot
        stats = await hydrate_from_telegram_snapshot(payload, trusted_snapshot=_is_trusted_snap)
        result.update(stats)
        result["restored"] = True
        logger.info(
            f"Restored Telegram cloud snapshot #{target_mid}: "
            f"{result['replies']} replies, {result['qa']} Q&A, {result['profiles']} profiles."
        )
    except Exception as e:
        logger.debug(f"Snapshot parse/hydrate failed: {e}")

    return result


async def save_sticker_vault_to_telegram(
    client: Optional[Client],
    stickers_list: List[str],
    mood_map: Dict[str, str],
) -> Optional[Tuple[Any, int]]:
    """Persist mood-tagged stickers cleanly into one editable #STICKER_VAULT Telegram DB message."""
    if not stickers_list:
        return None
    if not _MASTER_INDEX_CACHE:
        try:
            await load_master_index_from_telegram(client)
        except Exception:
            pass
    from nexichat.ai.safety_guards import is_safe_sticker_mood
    grouped: Dict[str, Any] = {"_v": 2}
    for fid in stickers_list[-60:]:
        if not fid:
            continue
        m = str(mood_map.get(fid) or "general").strip().lower()
        if not is_safe_sticker_mood(m):
            continue
        grouped.setdefault(m, []).append(fid)

    body_json = json.dumps(grouped, ensure_ascii=False, separators=(",", ":"), default=str)
    while len(body_json) > 3100 and any(isinstance(v, list) and v for v in grouped.values()):
        list_keys = [k for k, v in grouped.items() if isinstance(v, list) and v]
        if not list_keys:
            break
        longest_k = max(list_keys, key=lambda k: len(grouped[k]))
        grouped[longest_k].pop(0)
        if not grouped[longest_k]:
            grouped.pop(longest_k)
        body_json = json.dumps(grouped, ensure_ascii=False, separators=(",", ":"), default=str)

    cur = _MASTER_INDEX_CACHE.get("stk") or {}
    targets = get_db_chats()
    target_peer = cur.get("peer") or (normalize_peer(targets[0]) if targets else None)
    existing_mid = int(cur.get("msg_id") or 0)
    if not target_peer:
        return None

    stk_total = sum(len(v) for v in grouped.values() if isinstance(v, list))
    text = (
        f"✦ **#DATABASE #STICKER_VAULT** ✦\n"
        f"🎨 `stickers={stk_total}`\n"
        f"```json\n{body_json}\n```"
    )
    ref = await _edit_or_send_db_message(client, target_peer, existing_mid, text)
    if ref and ref[1] > 0:
        stk_payload = {"peer": str(ref[0]), "msg_id": ref[1]}
        try:
            if await upsert_master_index(client, sticker_vault_ref=stk_payload) is None:
                if isinstance(_MASTER_INDEX_CACHE, dict):
                    _MASTER_INDEX_CACHE["stk"] = stk_payload
                globals()["_MASTER_INDEX_DIRTY"] = True
                logger.error("Aborting sticker_vault sync: upsert_master_index returned None; retained ref & dirty state (7r2).")
                return None
        except Exception as exc:
            if isinstance(_MASTER_INDEX_CACHE, dict):
                _MASTER_INDEX_CACHE["stk"] = stk_payload
            globals()["_MASTER_INDEX_DIRTY"] = True
            logger.error("Aborting sticker_vault sync: upsert_master_index raised %s; retained ref & dirty state (7r2).", exc)
            return None
    return ref


async def restore_sticker_vault_from_telegram(client: Optional[Client] = None) -> int:
    """Hydrate mood-tagged stickers directly from #STICKER_VAULT pointer in Pinned Master Index."""
    idx = await load_master_index_from_telegram(client)
    stk_ref = (idx or {}).get("stk") or {}
    mid = int(stk_ref.get("msg_id") or 0)
    peer = stk_ref.get("peer") or _MASTER_INDEX_LOC[0]
    if not mid or not peer:
        return 0
    msgs = await fetch_telegram_messages_by_ids(peer, [mid], client=client)
    added = 0
    saw_legacy_unsafe = False
    from nexichat.ai.safety_guards import is_safe_sticker_mood
    from nexichat.database.chatbot import _sticker_mood_map, _stickers_cache, save_sticker
    for m in msgs:
        if not _is_trusted_db_message_sender(m, client=client):
            logger.warning("Skipping untrusted Telegram sticker vault msg id=%s (N4-2).", getattr(m, "id", None))
            continue
        txt = getattr(m, "text", None) or getattr(m, "caption", None) or ""
        match = re.search(r"\{[\s\S]*\}", txt)
        if not match:
            continue
        try:
            grouped = json.loads(match.group(0))
        except Exception:
            continue
        if isinstance(grouped, dict) and grouped.get("_v") == 2:
            for mood, fids in grouped.items():
                if mood == "_v" or not isinstance(fids, list):
                    continue
                if not is_safe_sticker_mood(str(mood or "")):
                    if fids:
                        saw_legacy_unsafe = True
                    continue
                for fid in fids:
                    if fid:
                        await save_sticker(str(fid), client=None, mood=str(mood or "general"))
                        added += 1
    if saw_legacy_unsafe and client is not None and _stickers_cache:
        try:
            await save_sticker_vault_to_telegram(client, _stickers_cache, _sticker_mood_map)
        except Exception:
            pass
    return added


async def save_group_vault_to_telegram(
    client: Optional[Client],
    group_culture_map: Dict[Any, Dict[str, Any]],
) -> Optional[Tuple[Any, int]]:
    """Persist Group Culture & Social Friends Graph in #GROUP_VAULT edited-in-place via #MASTER_INDEX."""
    if not group_culture_map:
        return None
    if not _MASTER_INDEX_CACHE:
        try:
            await load_master_index_from_telegram(client)
        except Exception:
            pass

    compact: Dict[str, Any] = {}
    sorted_items = sorted(
        group_culture_map.items(),
        key=lambda kv: int((kv[1] or {}).get("obs_count", 0)),
        reverse=True,
    )[:12]
    for gkey, gdata in sorted_items:
        if not isinstance(gdata, dict):
            continue
        pairs = dict(sorted(
            (gdata.get("pairs") or {}).items(),
            key=lambda kv: int((kv[1] or {}).get("c", 0)) if isinstance(kv[1], dict) else 0,
            reverse=True,
        )[:6])
        compact[str(gkey)] = {
            "speakers": list(gdata.get("speakers") or [])[-8:],
            "topics": list(gdata.get("topics") or [])[-6:],
            "phrases": list(gdata.get("phrases") or [])[-5:],
            "uid_names": dict(list((gdata.get("uid_names") or {}).items())[-12:]),
            "obs_count": int(gdata.get("obs_count", 0)),
            "ts": round(float(gdata.get("ts") or time.time())),
            "pairs": pairs,
        }
        if gdata.get("slogans"):
            compact[str(gkey)]["slogans"] = list(gdata.get("slogans") or [])[-6:]
        if gdata.get("vibe"):
            compact[str(gkey)]["vibe"] = str(gdata.get("vibe"))[:30]
        if gdata.get("mood"):
            compact[str(gkey)]["mood"] = str(gdata.get("mood"))[:24]

    if not compact:
        return None
    body_json = json.dumps(compact, ensure_ascii=False, separators=(",", ":"), default=str)
    while len(body_json) > 3100 and len(compact) > 1:
        oldest_key = list(compact.keys())[-1]
        compact.pop(oldest_key, None)
        body_json = json.dumps(compact, ensure_ascii=False, separators=(",", ":"), default=str)

    cur = _MASTER_INDEX_CACHE.get("grp") or {}
    targets = get_db_chats()
    target_peer = cur.get("peer") or (normalize_peer(targets[0]) if targets else None)
    existing_mid = int(cur.get("msg_id") or 0)
    if not target_peer:
        return None

    text = (
        f"✦ **#DATABASE #GROUP_VAULT** ✦\n"
        f"👥 `groups={len(compact)}`\n"
        f"```json\n{body_json}\n```"
    )
    ref = await _edit_or_send_db_message(client, target_peer, existing_mid, text)
    if ref and ref[1] > 0:
        grp_payload = {"peer": str(ref[0]), "msg_id": ref[1]}
        try:
            if await upsert_master_index(client, group_vault_ref=grp_payload) is None:
                if isinstance(_MASTER_INDEX_CACHE, dict):
                    _MASTER_INDEX_CACHE["grp"] = grp_payload
                globals()["_MASTER_INDEX_DIRTY"] = True
                logger.error("Aborting group_vault sync: upsert_master_index returned None; retained ref & dirty state (7r2).")
                return None
        except Exception as exc:
            if isinstance(_MASTER_INDEX_CACHE, dict):
                _MASTER_INDEX_CACHE["grp"] = grp_payload
            globals()["_MASTER_INDEX_DIRTY"] = True
            logger.error("Aborting group_vault sync: upsert_master_index raised %s; retained ref & dirty state (7r2).", exc)
            return None
    return ref


async def restore_group_vault_from_telegram(client: Optional[Client] = None) -> int:
    """Hydrate _group_culture_memory & friend-pair social graph directly from #GROUP_VAULT."""
    idx = await load_master_index_from_telegram(client)
    grp_ref = (idx or {}).get("grp") or {}
    mid = int(grp_ref.get("msg_id") or 0)
    peer = grp_ref.get("peer") or _MASTER_INDEX_LOC[0]
    if not mid or not peer:
        return 0
    msgs = await fetch_telegram_messages_by_ids(peer, [mid], client=client)
    restored = 0
    from nexichat.database.chatbot import _group_culture_memory
    for m in msgs:
        if not _is_trusted_db_message_sender(m, client=client):
            logger.warning("Skipping untrusted Telegram group vault msg id=%s (N4-2).", getattr(m, "id", None))
            continue
        txt = getattr(m, "text", None) or getattr(m, "caption", None) or ""
        match = re.search(r"\{[\s\S]*\}", txt)
        if not match:
            continue
        try:
            data = json.loads(match.group(0))
        except Exception:
            continue
        if isinstance(data, dict):
            for gk, gv in data.items():
                if not isinstance(gv, dict):
                    continue
                target_key: Any = gk
                if not isinstance(gk, tuple) and "," in str(gk):
                    parts = [p.strip() for p in str(gk).strip("()").split(",")]
                    if len(parts) == 2:
                        try:
                            target_key = (int(parts[0]), int(parts[1]))
                        except Exception:
                            target_key = gk
                elif str(gk).lstrip("-").isdigit():
                    target_key = int(gk)
                existing = _group_culture_memory.get(target_key)
                if not existing or int(gv.get("obs_count", 0)) >= int(existing.get("obs_count", 0)):
                    restored_entry = {
                        "speakers": list(gv.get("speakers") or []),
                        "topics": list(gv.get("topics") or []),
                        "phrases": list(gv.get("phrases") or []),
                        "uid_names": dict(gv.get("uid_names") or {}),
                        "obs_count": int(gv.get("obs_count", 0)),
                        "ts": float(gv.get("ts") or time.time()),
                        "pairs": dict(gv.get("pairs") or {}),
                    }
                    if "slogans" in gv:
                        restored_entry["slogans"] = list(gv.get("slogans") or [])
                    if "vibe" in gv:
                        restored_entry["vibe"] = gv.get("vibe") or "chill"
                    if "mood" in gv:
                        restored_entry["mood"] = gv.get("mood") or "fun"
                    _group_culture_memory[target_key] = restored_entry
                    restored += 1
    return restored




_TG_SL_VAULT_SYNCS: int = 0
_TG_SL_LAST_HASH: str = ""
_TG_SL_LAST_SYNC_TS: float = 0.0
_TG_SL_MIN_SYNC_INTERVAL: float = 180.0
_TG_DB_CLEAN_CYCLES: int = 0
_TG_DB_FLOODWAIT_HITS: int = 0
_TG_DB_PERM_CACHE: Dict[str, Any] = {"checked_ts": 0.0, "healthy": [], "degraded": []}


def tune_telegram_sync_interval(*, hit_floodwait: bool = False) -> float:
    """Self-Improving Adaptive Sync Tuner: relaxes interval on FloodWait, tightens smoothly on clean cycles."""
    global _TG_SL_MIN_SYNC_INTERVAL, _TG_DB_CLEAN_CYCLES, _TG_DB_FLOODWAIT_HITS
    if hit_floodwait:
        _TG_DB_FLOODWAIT_HITS += 1
        _TG_DB_CLEAN_CYCLES = 0
        _TG_SL_MIN_SYNC_INTERVAL = min(600.0, max(180.0, _TG_SL_MIN_SYNC_INTERVAL * 1.5))
    else:
        _TG_DB_CLEAN_CYCLES += 1
        if _TG_DB_CLEAN_CYCLES >= 3 and _TG_SL_MIN_SYNC_INTERVAL > 180.0:
            _TG_SL_MIN_SYNC_INTERVAL = max(180.0, _TG_SL_MIN_SYNC_INTERVAL - 60.0)
            _TG_DB_CLEAN_CYCLES = 0
    return _TG_SL_MIN_SYNC_INTERVAL


async def scrub_dead_master_index_pointers(client: Optional[Client], *, max_check: int = 8) -> int:
    """Self-Healing Dead-Link Scrubber: removes deleted/missing user message pointers from #MASTER_INDEX."""
    if client is None or is_telegram_channel_cooling_down():
        return 0
    idx = _MASTER_INDEX_CACHE or {}
    users_map = idx.get("users")
    if not isinstance(users_map, dict) or not users_map:
        return 0
    peer = _MASTER_INDEX_LOC[0]
    if not peer:
        targets = get_db_chats()
        peer = normalize_peer(targets[0]) if targets else None
    if not peer:
        return 0

    candidates: List[Tuple[str, int]] = []
    for uid_k, uref in list(users_map.items()):
        if not isinstance(uref, dict):
            continue
        for mid in list(uref.get("msg_ids") or []):
            if isinstance(mid, int) and mid > 0:
                candidates.append((uid_k, mid))
                if len(candidates) >= max_check:
                    break
        if len(candidates) >= max_check:
            break
    if not candidates:
        return 0

    mids_to_check = [m for _, m in candidates]
    try:
        try:
            fetched = await fetch_telegram_messages_by_ids(
                peer, mids_to_check, client=client, return_none_on_error=True, include_empty=True
            )
        except TypeError:
            fetched = await fetch_telegram_messages_by_ids(peer, mids_to_check, client=client, return_none_on_error=True)
        if fetched is None or len(fetched) == 0:
            logger.warning("Aborting dead-pointer scrub: Telegram fetch returned no positive proof (%s); preserving all %d candidate pointer(s) (N4-2a).", "error/cooldown" if fetched is None else "empty list", len(candidates))
            return 0
        alive_ids: Set[int] = set()
        confirmed_dead_ids: Set[int] = set()
        for m in fetched:
            mid_val = int(getattr(m, "id", 0) or 0)
            if getattr(m, "empty", False) is True:
                if mid_val > 0:
                    confirmed_dead_ids.add(mid_val)
                continue
            # Apply strict trusted-sender check (N4-2a/b, C3r3 — no MagicMock TESTING backdoor)
            _trusted = _is_trusted_db_message_sender(m, client=client)
            if _trusted:
                if mid_val > 0:
                    alive_ids.add(mid_val)
            elif mid_val > 0:
                # C4r: Present-but-untrusted messages are NOT positively confirmed dead; preserve pointer & warn.
                logger.warning("Dead-pointer scrub saw untrusted non-empty message id=%s; preserving pointer (C4r).", mid_val)
    except Exception:
        return 0

    if not confirmed_dead_ids:
        return 0

    removed = 0
    for uid_k, mid in candidates:
        should_remove = (mid in confirmed_dead_ids and mid not in alive_ids)
        if should_remove:
            uref = users_map.get(uid_k)
            if isinstance(uref, dict) and isinstance(uref.get("msg_ids"), list) and mid in uref["msg_ids"]:
                uref["msg_ids"] = [x for x in uref["msg_ids"] if x != mid]
                removed += 1
    if removed > 0:
        globals()["_MASTER_INDEX_DIRTY"] = True
    return removed


async def check_telegram_db_permissions(client: Optional[Client], *, force: bool = False) -> Dict[str, Any]:
    """Pre-check bot admin/post permissions across DATABASE_CHANNEL & DATABASE_GROUP (cached 10 min)."""
    now = time.time()
    if not force and (now - float(_TG_DB_PERM_CACHE.get("checked_ts", 0.0))) < 600.0:
        return dict(_TG_DB_PERM_CACHE)
    healthy: List[str] = []
    degraded: List[str] = []
    targets = get_db_chats()
    if client is None or not hasattr(client, "get_chat_member"):
        _TG_DB_PERM_CACHE.update({"checked_ts": now, "healthy": [str(t) for t in targets], "degraded": []})
        return dict(_TG_DB_PERM_CACHE)
    for t in targets:
        peer = normalize_peer(t)
        try:
            member = await asyncio.wait_for(client.get_chat_member(peer, "me"), timeout=8.0)
            status_str = str(getattr(member, "status", "") or "").lower()
            priv = getattr(member, "privileges", None)
            can_post = True if priv is None else bool(getattr(priv, "can_post_messages", True) or getattr(priv, "can_manage_chat", True))
            if any(bad in status_str for bad in ("banned", "kicked", "left", "restricted")) or not can_post:
                degraded.append(str(t))
            else:
                healthy.append(str(t))
        except Exception:
            degraded.append(str(t))
    _TG_DB_PERM_CACHE.update({"checked_ts": now, "healthy": healthy, "degraded": degraded})
    return dict(_TG_DB_PERM_CACHE)


async def _upload_sl_vault_to_peer(
    client: Optional[Client],
    target_peer: Any,
    existing_mid: int,
    *,
    gz_bytes: bytes,
    sha12: str,
    users_count: int,
    use_doc: bool,
    allow_fallback_other_chats: bool = True,
) -> Optional[Tuple[Any, int]]:
    if use_doc and client is not None and hasattr(client, "send_document"):
        bio = io.BytesIO(gz_bytes)
        bio.name = "self_learning_vault.json.gz"
        caption = (
            f"✦ **#DATABASE #SELF_LEARNING_VAULT** ✦\n"
            f"🧠 `users={users_count}` | `mode=doc` | `sha256={sha12}`"
        )
        try:
            sent = await asyncio.wait_for(client.send_document(normalize_peer(target_peer), document=bio, caption=caption), timeout=25.0)
            mid = int(getattr(sent, "id", 0) or 0)
            if mid > 0:
                return (str(target_peer), mid)
        except FloodWait as fw:
            _note_telegram_floodwait(fw)
            return None
        except Exception as e:
            logger.debug(f"Telegram #SELF_LEARNING_VAULT doc upload notice: {e}")
            return None

    b64_blob = base64.b64encode(gz_bytes).decode("ascii")
    text = (
        f"✦ **#DATABASE #SELF_LEARNING_VAULT** ✦\n"
        f"🧠 `users={users_count}` | `mode=text` | `sha256={sha12}`\n"
        f"```b64\n{b64_blob}\n```"
    )
    try:
        return await _edit_or_send_db_message(
            client,
            target_peer,
            existing_mid,
            text,
            allow_fallback_other_chats=allow_fallback_other_chats,
        )
    except TypeError:
        return await _edit_or_send_db_message(client, target_peer, existing_mid, text)


async def save_self_learning_vault_to_telegram(
    client: Optional[Client],
    *,
    force: bool = False,
) -> Optional[Tuple[Any, int]]:
    """Save SQLite self-learning state to Telegram Cloud DB with:
    - SHA-256 checksum verification (zero encryption key-loss risk!)
    - Automatic upgrade from 4096-char text to unlimited .json.gz document (>3200 chars)
    - Secondary channel mirror failover (DATABASE_CHANNEL <-> DATABASE_GROUP)
    - Auto-cleanup of old superseded document backups (keeps latest + 1 backup safe)
    - SQLite FloodWait retry queue fallback (zero data loss)
    """
    global _TG_SL_VAULT_SYNCS, _TG_SL_LAST_HASH, _TG_SL_LAST_SYNC_TS, _MASTER_INDEX_DIRTY
    if is_telegram_channel_cooling_down():
        tune_telegram_sync_interval(hit_floodwait=True)
        try:
            from nexichat.database.cold_store import enqueue_tg_retry
            _enq_ok = enqueue_tg_retry("sl_vault_sync", {"force": bool(force)}, idempotency_key="sl_vault_sync")
            if not _enq_ok:
                logger.error("Failed to enqueue sl_vault_sync retry during cooldown; state remains dirty for next sync")
        except Exception:
            pass
        return None
    try:
        from nexichat.database.cold_store import export_self_learning_state
        state = export_self_learning_state(max_users=10000)
    except Exception:
        return None
    if not state.get("users") and (not force or not state.get("metrics")):
        return None

    raw_json = json.dumps(state, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    sha12 = hashlib.sha256(raw_json).hexdigest()[:12]
    if not force and (sha12 == _TG_SL_LAST_HASH or (time.time() - _TG_SL_LAST_SYNC_TS) < _TG_SL_MIN_SYNC_INTERVAL):
        return None

    wire_bytes = await asyncio.wait_for(asyncio.to_thread(gzip.compress, raw_json, compresslevel=6), timeout=15.0)
    b64_len = ((len(wire_bytes) + 2) // 3) * 4
    use_doc = b64_len > 3200

    if not _MASTER_INDEX_CACHE:
        try:
            await load_master_index_from_telegram(client)
        except Exception:
            pass
    cur = (_MASTER_INDEX_CACHE or {}).get("sl_vault") or {}
    targets = get_db_chats()
    target_peer = cur.get("peer") or _MASTER_INDEX_LOC[0] or (normalize_peer(targets[0]) if targets else None)
    existing_mid = int(cur.get("msg_id") or 0)
    if not target_peer:
        return None

    ref = await _upload_sl_vault_to_peer(
        client,
        target_peer,
        0 if use_doc else existing_mid,
        gz_bytes=wire_bytes,
        sha12=sha12,
        users_count=len(state.get("users") or []),
        use_doc=use_doc,
    )
    if not ref or ref[1] <= 0:
        try:
            from nexichat.database.cold_store import enqueue_tg_retry
            _enq_ok = enqueue_tg_retry("sl_vault_sync", {"force": True}, idempotency_key="sl_vault_sync")
            if not _enq_ok:
                logger.error("Failed to enqueue sl_vault_sync retry after upload failure; retaining dirty state")
        except Exception:
            pass
        return None

    # Track superseded doc IDs and auto-clean orphans beyond latest + 1 previous backup
    prev_docs = [int(x) for x in (cur.get("prev_doc_ids") or []) if int(x) > 0]
    if use_doc and existing_mid > 0 and existing_mid != ref[1]:
        prev_docs.insert(0, existing_mid)
    to_delete = prev_docs[1:]
    kept_prev = prev_docs[:1]
    if to_delete:
        try:
            await delete_telegram_messages_safe(client, target_peer, to_delete)
        except Exception:
            pass

    # Mirror to secondary Telegram DB chat if configured (Primary <-> Secondary failover)
    mirror_ref = cur.get("mirror")
    if len(targets) >= 2:
        sec_peer = normalize_peer(targets[1])
        if str(sec_peer) != str(target_peer):
            sec_mid = int((mirror_ref or {}).get("msg_id") or 0)
            m_res = await _upload_sl_vault_to_peer(
                client,
                sec_peer,
                0 if use_doc else sec_mid,
                gz_bytes=wire_bytes,
                sha12=sha12,
                users_count=len(state.get("users") or []),
                use_doc=use_doc,
                allow_fallback_other_chats=False,
            )
            if m_res and m_res[1] > 0:
                prev_m_docs = [int(x) for x in ((mirror_ref or {}).get("prev_doc_ids") or []) if int(x) > 0]
                if use_doc and sec_mid > 0 and sec_mid != m_res[1]:
                    prev_m_docs.insert(0, sec_mid)
                if prev_m_docs[1:]:
                    try:
                        await delete_telegram_messages_safe(client, sec_peer, prev_m_docs[1:])
                    except Exception:
                        pass
                mirror_ref = {"peer": str(m_res[0]), "msg_id": m_res[1], "prev_doc_ids": prev_m_docs[:1]}

    _TG_SL_VAULT_SYNCS += 1
    _TG_SL_LAST_HASH = sha12
    _TG_SL_LAST_SYNC_TS = time.time()
    tune_telegram_sync_interval(hit_floodwait=False)
    _MASTER_INDEX_DIRTY = True
    _MASTER_INDEX_CACHE["sl_vault"] = {
        "peer": str(ref[0]),
        "msg_id": ref[1],
        "sha256": sha12,
        "mode": "doc" if use_doc else "text",
        "prev_doc_ids": kept_prev,
        **({"mirror": mirror_ref} if mirror_ref else {}),
    }
    try:
        await flush_master_index_if_dirty(client, force=True)
    except Exception:
        pass
    return ref


async def _try_restore_sl_vault_from_ref(client: Optional[Client], peer: Any, mid: int) -> Dict[str, Any]:
    if not peer or not mid:
        return {"restored": False, "users": 0, "metrics": 0}
    msgs = await fetch_telegram_messages_by_ids(peer, [mid], client=client)
    for m in msgs:
        if not _is_trusted_db_message_sender(m, client=client):
            logger.warning("Skipping untrusted Telegram #SELF_LEARNING_VAULT msg id=%s (N4-2).", getattr(m, "id", None))
            continue
        txt = getattr(m, "text", None) or getattr(m, "caption", None) or ""
        sha_m = re.search(r"sha256=([0-9a-f]{12})", txt)
        wire_bytes = None
        b64_m = re.search(r"```(?:b64)?\s*([A-Za-z0-9+/=\s]+?)\s*```", txt)
        if b64_m:
            try:
                wire_bytes = base64.b64decode("".join(b64_m.group(1).split()))
            except Exception as e:
                logger.debug(f"Self-learning vault b64 decode notice: {e}")
        elif getattr(m, "document", None) is not None and _doc_size_ok(m.document) and client is not None and hasattr(client, "download_media"):
            try:
                dl = await asyncio.wait_for(client.download_media(m, in_memory=True), timeout=25.0)
                wire_bytes = dl.getvalue() if hasattr(dl, "getvalue") else (bytes(dl) if dl else None)
            except Exception as e:
                logger.debug(f"Self-learning vault doc download notice: {e}")
        if not wire_bytes:
            continue
        try:
            raw_bytes = _safe_gzip_decompress(wire_bytes)
            if sha_m:
                actual_sha = hashlib.sha256(raw_bytes).hexdigest()[:12]
                if actual_sha != sha_m.group(1):
                    logger.warning(f"Telegram #SELF_LEARNING_VAULT checksum mismatch ({actual_sha} != {sha_m.group(1)}) — skipping corrupt payload")
                    return {"restored": False, "corrupt": True, "users": 0, "metrics": 0}
            payload = json.loads(raw_bytes.decode("utf-8"))
            from nexichat.database.cold_store import import_self_learning_state
            from nexichat.database.chatbot import get_dm_forget_ts
            _sl_fmap: Dict[Any, float] = {}
            for _it in list(payload.get("users") or []) + list(payload.get("contacts") or []):
                if isinstance(_it, dict) and _it.get("u"):
                    try:
                        _u_i = int(_it["u"])
                        _b_raw = _it.get("b")
                        _b_norm = "main" if _b_raw in (None, "", 0, "0", "main") else str(_b_raw).strip()
                        if (_u_i, _b_norm) not in _sl_fmap:
                            _sl_fmap[(_u_i, _b_norm)] = await get_dm_forget_ts(
                                _u_i, bot_id=(None if _b_norm == "main" else _b_norm)
                            )
                    except Exception:
                        # 9r4(g): Fail-CLOSED per item on tombstone lookup error
                        try:
                            _u_fail = int(_it["u"])
                            _b_raw_f = _it.get("b")
                            _b_norm_f = "main" if _b_raw_f in (None, "", 0, "0", "main") else str(_b_raw_f).strip()
                            _sl_fmap[(_u_fail, _b_norm_f)] = float("inf")
                        except Exception:
                            pass
            imp = import_self_learning_state(payload, forget_ts_map=_sl_fmap)
            return {"restored": True, "users": imp.get("users", 0), "metrics": imp.get("metrics", 0)}
        except Exception as e:
            logger.debug(f"Self-learning vault restore notice: {e}")
            return {"restored": False, "corrupt": True, "users": 0, "metrics": 0}
    return {"restored": False, "users": 0, "metrics": 0}


async def restore_self_learning_vault_from_telegram(client: Optional[Client] = None) -> Dict[str, Any]:
    """Hydrate SQLite self-learning state from #SELF_LEARNING_VAULT (text or .json.gz) with secondary mirror failover."""
    idx = await load_master_index_from_telegram(client)
    sl_ref = (idx or {}).get("sl_vault") or {}
    mid = int(sl_ref.get("msg_id") or 0)
    peer = sl_ref.get("peer") or _MASTER_INDEX_LOC[0]
    res = await _try_restore_sl_vault_from_ref(client, peer, mid)
    if res.get("restored"):
        return res
    # Secondary mirror failover if primary is missing or corrupt
    mirror = sl_ref.get("mirror") or {}
    if mirror.get("peer") and mirror.get("msg_id"):
        m_res = await _try_restore_sl_vault_from_ref(client, mirror["peer"], int(mirror["msg_id"]))
        if m_res.get("restored"):
            m_res["failover_used"] = True
            # Self-Heal Primary: re-sync healthy restored state back to Primary channel automatically
            try:
                repaired = await save_self_learning_vault_to_telegram(client, force=True)
                m_res["primary_repaired"] = bool(repaired)
            except Exception:
                m_res["primary_repaired"] = False
            return m_res
    return res


async def drain_telegram_retry_queue(client: Optional[Client], *, max_items: int = 10) -> Dict[str, int]:
    """Replay queued FloodWait/failed Telegram DB writes cleanly once cooldown expires."""
    if client is None or is_telegram_channel_cooling_down():
        return {"replayed": 0, "failed": 0}
    from nexichat.database.cold_store import ack_tg_retry, bump_tg_retry_attempt, fetch_tg_retry_batch
    items = fetch_tg_retry_batch(limit=max_items)
    replayed = 0
    failed = 0
    for item in items:
        if is_telegram_channel_cooling_down():
            break
        rid = int(item["id"])
        op = item["op_type"]
        pl = item.get("payload") or {}
        ok = False
        try:
            if op == "sl_vault_sync":
                ok = bool(await save_self_learning_vault_to_telegram(client, force=bool(pl.get("force", True))))
            elif op == "master_index_flush":
                ok = bool(await flush_master_index_if_dirty(client, force=True))
            elif op == "dm_chat_upload" and pl.get("user_id") and pl.get("turns"):
                from nexichat.database.chatbot import get_dm_forget_ts
                _r_uid = int(pl["user_id"])
                _r_bid = pl.get("bot_id")
                try:
                    _r_fgt = await get_dm_forget_ts(_r_uid, bot_id=_r_bid)
                except Exception:
                    ok = False  # 9r3(d): Fail-CLOSED on forget-check error; never replay unverified turns
                else:
                    _raw_turns = list(pl["turns"])
                    if _r_fgt > 0.0:
                        _kept_turns = []
                        for _rt in _raw_turns:
                            if not isinstance(_rt, dict):
                                continue
                            _rt_ts_raw = _rt.get("ts") if _rt.get("ts") is not None else _rt.get("time")
                            if _rt_ts_raw is None:
                                continue  # 9r3(c)(d): drop missing-ts rows after forget
                            try:
                                _rt_ts = float(_rt_ts_raw)
                            except (TypeError, ValueError):
                                continue
                            if _rt_ts > _r_fgt:
                                _kept_turns.append(_rt)
                    else:
                        _kept_turns = _raw_turns
                    if not _kept_turns:
                        ok = True  # 9r(5)/9r3(d): All turns pre-forget or missing-ts; drop & ack
                    else:
                        ok = bool(
                            await log_dm_chat_to_telegram(
                                client,
                                _r_uid,
                                str(pl.get("user_name") or "Friend"),
                                _kept_turns,
                                bot_id=_r_bid,
                                topics=pl.get("topics") or [],
                                facts=pl.get("facts") or [],
                                summary=str(pl.get("summary") or ""),
                            )
                        )
            elif op == "raw_text" and pl.get("text"):
                ok = bool(await send_to_telegram_db(client, str(pl["text"])))
            else:
                ok = True
        except Exception:
            ok = False
        if ok:
            ack_tg_retry(rid)
            replayed += 1
        else:
            bump_tg_retry_attempt(rid, max_attempts=5)
            failed += 1
    return {"replayed": replayed, "failed": failed}


async def ensure_master_index_healthy(client: Optional[Client]) -> bool:
    """Master Index Self-Rebuild & Pin Guard: rebuilds & re-pins #MASTER_INDEX if missing."""
    if client is None or is_telegram_channel_cooling_down():
        return False
    try:
        idx = await load_master_index_from_telegram(client, force=False)
        if idx and _MASTER_INDEX_LOC[1] > 0:
            return True
        rebuilt = await upsert_master_index(client)
        return bool(rebuilt)
    except Exception as e:
        logger.debug(f"Master index pin guard notice: {e}")
        return False


def get_telegram_db_health() -> Dict[str, Any]:
    """Return 100% live Telegram Cloud Database health telemetry for /storage & Self-Heal Pillar 14."""
    now = time.time()
    fw_rem = max(0, int(globals().get("_TG_FLOODWAIT_UNTIL", 0.0) - now))
    idx = _MASTER_INDEX_CACHE or {}
    retry_n = 0
    try:
        from nexichat.database.cold_store import count_tg_retry_queue
        retry_n = count_tg_retry_queue()
    except Exception:
        retry_n = 0
    return {
        "configured_chats": len(get_db_chats()),
        "master_index_loaded": bool(idx),
        "indexed_users": len(idx.get("users") or {}),
        "indexed_shards": len(idx.get("shards") or {}),
        "has_sl_vault": bool((idx.get("sl_vault") or {}).get("msg_id")),
        "sl_vault_mode": str(((idx.get("sl_vault") or {}).get("mode")) or "text"),
        "mirror_enabled": len(get_db_chats()) >= 2,
        "healthy_db_chats": len(_TG_DB_PERM_CACHE.get("healthy") or []) or len(get_db_chats()),
        "degraded_db_chats": list(_TG_DB_PERM_CACHE.get("degraded") or []),
        "local_fts5_ready": True,
        "retry_queue_size": retry_n,
        "sl_vault_syncs": _TG_SL_VAULT_SYNCS,
        "dirty_timeline_buckets": len(_DIRTY_TL_BUCKETS),
        "pending_dm_uploads": len(_DM_UPLOAD_BUFFERS),
        "floodwait_active": fw_rem > 0,
        "floodwait_remaining_s": fw_rem,
        "adaptive_sync_interval_s": int(_TG_SL_MIN_SYNC_INTERVAL),
        "floodwait_hits_total": int(_TG_DB_FLOODWAIT_HITS),
    }


async def restore_from_telegram_master_index(client: Optional[Client] = None) -> Dict[str, Any]:
    """Startup & /syncdb entrypoint: reads Pinned Master Index (works on Bot accounts!) and restores snapshot + stickers + group vault."""
    try:
        idx = await load_master_index_from_telegram(client, force=True)
    except Exception as _idx_err:
        logger.warning("load_master_index_from_telegram raised during restore (%s); falling back to manifest restore (C2r).", _idx_err)
        idx = None
    if not idx:
        ng_restored = 0
        try:
            ng_restored = await restore_nextgen_buckets_from_manifest(client)
        except Exception as _ng_err:
            logger.warning("Manifest-based nextgen restore failed after master-index load miss: %s", _ng_err)
        return {
            "index_found": False,
            "restored": bool(ng_restored > 0),
            "replies": 0,
            "qa": 0,
            "profiles": 0,
            "nextgen_buckets": ng_restored,
        }
    snap_res = await restore_snapshot_from_telegram(client)
    if not snap_res.get("restored"):
        r_count = 0
        for t_name in ("greetings", "general", "mood_feelings"):
            r_count += await fetch_topic_shard_from_telegram(t_name, client=client)
        snap_res["replies"] = r_count
    try:
        await restore_sticker_vault_from_telegram(client)
    except Exception:
        pass
    try:
        await restore_group_vault_from_telegram(client)
    except Exception:
        pass
    try:
        snap_res["cold_hydrated"] = await hydrate_cold_store_from_telegram_shards(client)
    except Exception:
        snap_res["cold_hydrated"] = 0
    try:
        tl_res = await restore_14d_timeline_from_telegram(client)
        snap_res["tl_buckets"] = tl_res.get("buckets", 0)
        snap_res["tl_turns"] = tl_res.get("turns", 0)
    except Exception:
        snap_res["tl_buckets"] = 0
        snap_res["tl_turns"] = 0
    try:
        sl_res = await restore_self_learning_vault_from_telegram(client)
        snap_res["sl_users"] = sl_res.get("users", 0)
        snap_res["sl_metrics"] = sl_res.get("metrics", 0)
    except Exception:
        snap_res["sl_users"] = 0
        snap_res["sl_metrics"] = 0
    try:
        ng_restored = await restore_nextgen_buckets_from_manifest(client)
        snap_res["nextgen_bucket_users"] = ng_restored
    except Exception:
        snap_res["nextgen_bucket_users"] = 0
    snap_res["index_found"] = True
    snap_res["indexed_users"] = len(idx.get("users") or {})
    snap_res["indexed_shards"] = len(idx.get("shards") or {})
    return snap_res


_DIRTY_TL_BUCKETS: Set[int] = set()
from nexichat.utils.cache_utils import BoundedDict as _BoundedDict, LoopLockRegistry as _LoopLockRegistry
from nexichat.healing.watchdog import register_bounded_cache as _reg_cache
_LAST_TL_BUCKET_STATE: Dict[str, Tuple[int, str]] = _reg_cache(_BoundedDict(max_size=2000))
_TL_RECALL_COOLDOWN: Dict[int, float] = _reg_cache(_BoundedDict(max_size=2000))
_TL_RECALL_LOCKS = _LoopLockRegistry(max_per_loop=2000)


def mark_timeline_bucket_dirty(bucket_id: int) -> None:
    """Flag a 0..9 14-day timeline bucket so the next periodic offload syncs it to Telegram DB (leader only)."""
    try:
        from nexichat.utils.tg_compat import is_instance_leader_for_reply
        if not is_instance_leader_for_reply():
            return
    except Exception:
        pass
    _DIRTY_TL_BUCKETS.add(abs(int(bucket_id)) % 10)


def _get_tl_recall_lock(bucket_id: int) -> asyncio.Lock:
    return _TL_RECALL_LOCKS.get_lock(abs(int(bucket_id)) % 10)


async def save_timeline_buckets_to_telegram(
    client: Optional[Client] = None,
    *,
    bucket_ids: Optional[List[int]] = None,
    force: bool = False,
) -> Dict[str, int]:
    """
    Upload changed 14-day DM+Group timeline buckets (#TIMELINE_BUCKET_0..9) as .json.gz
    to Telegram DB Channel, deduplicated by content hash and registered in #MASTER_INDEX['tl'].
    Auto-prunes superseded older #TIMELINE_BUCKET docs to keep the channel crystal clean.
    """
    if is_telegram_channel_cooling_down():
        return {}
    if not _MASTER_INDEX_CACHE:
        try:
            await load_master_index_from_telegram(client)
        except Exception:
            pass

    from nexichat import nexichat as main_app
    from nexichat.database.cold_store import export_14d_timeline_bucket_rows

    if bucket_ids is not None:
        target_buckets = sorted({abs(int(b)) % 10 for b in bucket_ids})
    elif force:
        target_buckets = list(range(10))
    else:
        target_buckets = sorted(_DIRTY_TL_BUCKETS)

    if not target_buckets:
        return {}

    targets = get_db_chats()
    default_peer = normalize_peer(targets[0]) if targets else None
    existing_tl = dict(_MASTER_INDEX_CACHE.get("tl") or {})
    changed_refs: Dict[str, Dict[str, Any]] = {}
    uploaded_mids: Dict[str, int] = {}

    for b_int in target_buckets:
        b_key = str(b_int)
        rows = export_14d_timeline_bucket_rows(b_int)
        if not rows:
            _DIRTY_TL_BUCKETS.discard(b_int)
            continue

        content_json = json.dumps({"v": 1, "b": b_int, "rows": rows}, ensure_ascii=False, separators=(",", ":"), default=str)
        digest = hashlib.sha256(content_json.encode("utf-8")).hexdigest()[:40]
        cur_ref = existing_tl.get(b_key) or {}
        cur_mid = int(cur_ref.get("msg_id") or 0)
        if not force and cur_mid > 0 and _LAST_TL_BUCKET_STATE.get(b_key) == (cur_mid, digest):
            _DIRTY_TL_BUCKETS.discard(b_int)
            uploaded_mids[b_key] = cur_mid
            continue

        target_peer = cur_ref.get("peer") or _MASTER_INDEX_LOC[0] or default_peer
        if not target_peer:
            continue

        def _build_tl_gz(_b=b_int, _rows=rows) -> bytes:
            payload_json = json.dumps(
                {"v": 1, "b": _b, "gen_ts": time.time(), "rows": _rows},
                ensure_ascii=False,
                separators=(",", ":"),
                default=str,
            )
            return gzip.compress(payload_json.encode("utf-8"), compresslevel=6)

        gz_bytes = await asyncio.wait_for(asyncio.to_thread(_build_tl_gz), timeout=15.0)
        caption = (
            f"✦ **#DATABASE #TIMELINE_BUCKET_{b_key}** ✦\n"
            f"🕒 `14d_turns={len(rows)}` • `{datetime.now(_IST_TIMEZONE).strftime('%Y-%m-%d %H:%M')}`"
        )
        sent_ref = None
        hit_floodwait = False
        _tl_cands = (main_app,) if (main_app is client) else (main_app, client)
        for cli in _tl_cands:
            if cli and getattr(cli, "is_connected", False) and hasattr(cli, "send_document"):
                try:
                    bio = io.BytesIO(gz_bytes)
                    bio.name = f"anshika_tl_14d_{b_key}.json.gz"
                    sent = await asyncio.wait_for(cli.send_document(normalize_peer(target_peer), document=bio, caption=caption), timeout=25.0)
                    mid = getattr(sent, "id", None)
                    if isinstance(mid, int) and mid > 0:
                        sent_ref = (normalize_peer(target_peer), mid)
                        break
                except FloodWait as fw:
                    _note_telegram_floodwait(fw)
                    hit_floodwait = True
                    break
                except Exception as e:
                    if _note_telegram_floodwait(e):
                        hit_floodwait = True
                        break
                    continue

        if hit_floodwait:
            break

        if sent_ref and sent_ref[1] > 0:
            _DIRTY_TL_BUCKETS.discard(b_int)
            _LAST_TL_BUCKET_STATE[b_key] = (sent_ref[1], digest)
            changed_refs[b_key] = {
                "peer": str(sent_ref[0]),
                "msg_id": sent_ref[1],
                "cnt": len(rows),
                "ts": int(time.time()),
            }
            uploaded_mids[b_key] = sent_ref[1]

    if changed_refs:
        try:
            if await upsert_master_index(client, timeline_bucket_refs=changed_refs) is None:
                if isinstance(_MASTER_INDEX_CACHE, dict):
                    _MASTER_INDEX_CACHE.setdefault("tl", {}).update(changed_refs)
                globals()["_MASTER_INDEX_DIRTY"] = True
                logger.error("Aborting timeline_bucket_refs sync: upsert_master_index returned None; retained refs & dirty state (7r2).")
                return {}
        except Exception as exc:
            if isinstance(_MASTER_INDEX_CACHE, dict):
                _MASTER_INDEX_CACHE.setdefault("tl", {}).update(changed_refs)
            globals()["_MASTER_INDEX_DIRTY"] = True
            logger.error("Aborting timeline_bucket_refs sync: upsert_master_index raised %s; retained refs & dirty state (7r2).", exc)
            return {}
    return uploaded_mids


async def restore_timeline_bucket_from_telegram(
    bucket_id: int,
    client: Optional[Client] = None,
    *,
    force: bool = False,
) -> int:
    """
    On-demand / startup FloodWait-safe single-flight recall of one 14-day #TIMELINE_BUCKET
    (.json.gz) directly from Telegram DB Channel into local SQLite WAL cold store.
    """
    b_int = abs(int(bucket_id)) % 10
    now_t = time.time()
    if is_telegram_channel_cooling_down():
        return 0
    if not force and (now_t - _TL_RECALL_COOLDOWN.get(b_int, 0.0)) < 180.0:
        return 0

    async with _TL_RECALL_LOCKS.acquire(abs(int(b_int)) % 10):
        now_t = time.time()
        if not force and (now_t - _TL_RECALL_COOLDOWN.get(b_int, 0.0)) < 180.0:
            return 0
        _TL_RECALL_COOLDOWN[b_int] = now_t

        idx = await load_master_index_from_telegram(client, force=force)
        if not idx:
            return 0
        t_ref = (idx.get("tl") or {}).get(str(b_int)) or {}
        mid = int(t_ref.get("msg_id") or 0)
        peer = t_ref.get("peer") or _MASTER_INDEX_LOC[0]
        if not mid or not peer:
            return 0

        msgs = await fetch_telegram_messages_by_ids(peer, [mid], client=client)
        if not msgs or not _is_trusted_db_message_sender(msgs[0], client=client):
            return 0
        parsed = await _read_bucket_map_from_msg(msgs[0], client=client)
        if not isinstance(parsed, dict):
            return 0
        rows = parsed.get("rows") or []
        if not isinstance(rows, list) or not rows:
            return 0

        from nexichat.database.cold_store import import_14d_timeline_bucket_rows
        forget_map: Dict[Tuple[int, str], float] = {}
        try:
            from nexichat.database.chatbot import _DM_FORGET_TIMESTAMPS, _HYDRATED_TL_BUCKETS, tg_archive_db
            for ck, ts_v in list(_DM_FORGET_TIMESTAMPS.items()):
                if isinstance(ck, tuple) and len(ck) == 2:
                    f_bid, f_uid = str(ck[0] or "main"), ck[1]
                else:
                    f_uid, f_bid = ck, "main"
                try:
                    forget_map[(int(f_uid), f_bid)] = max(forget_map.get((int(f_uid), f_bid), 0.0), float(ts_v or 0.0))
                except (TypeError, ValueError):
                    pass
            try:
                cur_fg = tg_archive_db.find({"_meta": "dm_forget"})
                for doc in await asyncio.wait_for(cur_fg.to_list(length=500), timeout=8.0):
                    skey = str(doc.get("scope_key") or "")
                    ts_v = float(doc.get("ts") or 0.0)
                    if ":" in skey and ts_v > 0:
                        bid_p, uid_p = skey.split(":", 1)
                        try:
                            forget_map[(int(uid_p), bid_p or "main")] = max(
                                forget_map.get((int(uid_p), bid_p or "main"), 0.0),
                                ts_v,
                            )
                        except (TypeError, ValueError):
                            pass
            except Exception:
                pass
            _HYDRATED_TL_BUCKETS.add(b_int)
        except Exception:
            pass
        gen_ts = float(parsed.get("gen_ts") or 0.0)
        active_forgets = {
            k: v for k, v in forget_map.items()
            if v > 0.0 and (gen_ts <= 0.0 or v >= gen_ts)
        }
        return import_14d_timeline_bucket_rows(rows, forget_ts_map=active_forgets or None)


async def restore_14d_timeline_from_telegram(
    client: Optional[Client] = None,
    *,
    bucket_ids: Optional[List[int]] = None,
    force: bool = False,
) -> Dict[str, int]:
    """Restore all indexed 14-day #TIMELINE_BUCKET documents from Telegram Master Index."""
    idx = await load_master_index_from_telegram(client)
    tl_map = (idx or {}).get("tl") or {}
    if not tl_map:
        return {"buckets": 0, "turns": 0}

    targets = [int(k) for k in tl_map if str(k).isdigit()] if bucket_ids is None else list(bucket_ids)
    buckets_ok = 0
    turns_ok = 0
    for b in targets:
        cnt = await restore_timeline_bucket_from_telegram(b, client=client, force=force)
        if cnt > 0:
            buckets_ok += 1
            turns_ok += cnt
    return {"buckets": buckets_ok, "turns": turns_ok}


async def upload_memory_snapshot_to_telegram(
    client: Optional[Client],
    snapshot_payload: Dict[str, Any],
    *,
    label: str = "RAM Offload Snapshot",
    update_index: bool = True,
) -> Optional[Tuple[Any, int]]:
    """
    Upload a gzip-compressed JSON knowledge/memory snapshot directly to Telegram DB channel
    so Koyeb RAM can be freed safely without losing learned chats or Q&A, and register in #MASTER_INDEX.
    """
    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        _snap_tok = instance_leader_lease.fencing_token
        _snap_fence_ok = bool(instance_leader_lease.check_fencing_token(expected_token=_snap_tok))
    except Exception as _fence_err:
        logger.error("Aborting #DB_SNAPSHOT upload: fencing check raised %s (N4-4).", _fence_err)
        return None
    if not _snap_fence_ok:
        logger.error("Aborting #DB_SNAPSHOT upload: instance lease fenced/unengaged (N4-4).")
        return None
    if not snapshot_payload:
        return None

    from nexichat import nexichat as main_app

    def _build_snap_bytes() -> bytes:
        raw_json = json.dumps(snapshot_payload, ensure_ascii=False, default=str).encode("utf-8")
        return gzip.compress(raw_json, compresslevel=6)

    raw_bytes = await asyncio.wait_for(asyncio.to_thread(_build_snap_bytes), timeout=15.0)
    _snap_hmac_key = (os.getenv("TG_DB_HMAC_KEY") or "").strip()
    if _snap_hmac_key:
        from nexichat.utils.crypto_vault import encrypt_bytes
        raw_bytes = await asyncio.wait_for(asyncio.to_thread(encrypt_bytes, raw_bytes, secret=_snap_hmac_key), timeout=15.0)
    ts = datetime.now(_IST_TIMEZONE).strftime("%Y%m%d_%H%M%S")
    caption = redact_secrets(
        f"✦ **#DATABASE #MEMORY_SNAPSHOT** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷️ **Label:** {label}\n"
        f"📦 **Items:** `replies={len(snapshot_payload.get('replies', []))}, qa={len(snapshot_payload.get('qa', {}))}, profiles={len(snapshot_payload.get('profiles', []))}`\n"
        f"📅 **Date:** {datetime.now(_IST_TIMEZONE).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} IST\n"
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
                from nexichat.storage_engine.instance_lease import instance_leader_lease
                if not instance_leader_lease.check_fencing_token(expected_token=_snap_tok):
                    logger.error("Aborting #DB_SNAPSHOT upload: fencing token changed/expired mid-flight (expected=%s) (N4-4).", _snap_tok)
                    return None
                bio = io.BytesIO(raw_bytes)
                bio.name = f"anshika_memory_{ts}.json.gz"
                sent = await asyncio.wait_for(cli.send_document(peer, document=bio, caption=caption), timeout=25.0)
                mid = getattr(sent, "id", None)
                mid_int = mid if isinstance(mid, int) else 0
                if mid_int <= 0:
                    continue
                if update_index:
                    snap_payload = {
                        "peer": str(peer),
                        "msg_id": mid_int,
                        "ts": int(time.time()),
                        "replies": len(snapshot_payload.get("replies", [])),
                        "qa": len(snapshot_payload.get("qa", {})),
                    }
                    try:
                        _idx_res = await upsert_master_index(cli, snapshot_ref=snap_payload)
                        if _idx_res is None:
                            if isinstance(_MASTER_INDEX_CACHE, dict):
                                _MASTER_INDEX_CACHE["snap"] = snap_payload
                            globals()["_MASTER_INDEX_DIRTY"] = True
                            logger.error("Aborting snapshot upload: upsert_master_index returned None; retained ref & dirty state (7r2/7r3).")
                            return None
                    except Exception as _idx_err:
                        if isinstance(_MASTER_INDEX_CACHE, dict):
                            _MASTER_INDEX_CACHE["snap"] = snap_payload
                        globals()["_MASTER_INDEX_DIRTY"] = True
                        logger.error("Aborting snapshot upload: upsert_master_index raised %s; retained ref & dirty state (7r2/7r3).", _idx_err)
                        return None
                return (peer, mid_int)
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
        f"📅 **Date:** {datetime.now(_IST_TIMEZONE).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} IST\n"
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
        f"📅 **Date:** {datetime.now(_IST_TIMEZONE).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} IST\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )
    await send_to_telegram_db(client, text)





async def log_qa_to_telegram(client: Optional[Client], question: str, answer: str):
    """Save learned question & answer to Telegram database channel/group."""
    if not question or not answer:
        return
    bot_label = _get_bot_source_label(client)
    q_safe = _sanitize_tg_backup_text(question)
    a_safe = _sanitize_tg_backup_text(answer)
    text = (
        f"✦ **#DATABASE #QA_LEARNED** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 **Bot:** {bot_label}\n"
        f"❓ **Question:** {q_safe}\n"
        f"💡 **Answer:** {a_safe}\n"
        f"🧠 **Learned By:** AI Collective Memory\n"
        f"📅 **Date:** {datetime.now(_IST_TIMEZONE).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} IST\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )
    await send_to_telegram_db(client, text)


async def log_reply_to_telegram(client: Optional[Client], word: str, reply_type: str, content: str):
    """Save learned word-reply to Telegram database channel/group."""
    if not word or not content:
        return
    bot_label = _get_bot_source_label(client)
    w_safe = _sanitize_tg_backup_text(word)
    c_safe = _sanitize_tg_backup_text(content)
    text = (
        f"✦ **#DATABASE #REPLY_LEARNED** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 **Bot:** {bot_label}\n"
        f"💬 **Trigger:** {w_safe}\n"
        f"🔁 **Type:** {reply_type}\n"
        f"📝 **Content:** {c_safe}\n"
        f"📅 **Date:** {datetime.now(_IST_TIMEZONE).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} IST\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )
    await send_to_telegram_db(client, text)


from nexichat.database.tg_transcript_codec import (
    _format_dm_transcript_block,
    _parse_multiline_fields,
    sanitize_facts_list,
    sanitize_topics_list,
    _sanitize_tg_backup_text,
)

_DM_UPLOAD_BUFFERS: Dict[Tuple[Any, int], Dict[str, Any]] = BoundedDict(max_size=500)
_DM_UPLOAD_TIMERS: Dict[Tuple[Any, int], asyncio.Task] = {}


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
    # 9r(5)/9r3(c): Per-turn forget filtering — drop pre-forget & missing-ts rows, keep newer; fail-closed on error
    try:
        from nexichat.database.chatbot import get_dm_forget_ts
        _fgt_ts = await get_dm_forget_ts(int(user_id), bot_id=bot_id)
    except Exception:
        return None
    if _fgt_ts > 0.0:
        _filtered_turns = []
        for _t in turns:
            if not isinstance(_t, dict):
                continue
            _t_ts_raw = _t.get("ts") if _t.get("ts") is not None else _t.get("time")
            if _t_ts_raw is None:
                continue
            try:
                _t_ts = float(_t_ts_raw)
            except (TypeError, ValueError):
                continue
            if _t_ts > _fgt_ts:
                _filtered_turns.append(_t)
        if not _filtered_turns:
            return None
        turns = _filtered_turns

    bot_label = _get_bot_source_label(client)
    dispatch_client = client
    me = getattr(client, "me", None) if client else None
    if is_userbot_me(me):
        # Use main bot via send_to_telegram_db fallback so ID clones never fail channel write permissions
        dispatch_client = None

    from nexichat.storage_engine.mongo_concurrency import normalize_bot_id, occ_update_doc_async
    nbid_es = normalize_bot_id(bot_id)
    key = (bot_id, int(user_id))
    edit_state = _USER_DM_EDIT_STATE.get(key)
    now = time.time()
    if edit_state is None:
        try:
            from nexichat.database.chatbot import _get_user_shard_col, tg_archive_db
            _es_col = _get_user_shard_col("tg_archive", tg_archive_db, int(user_id), is_write=False)
            if _es_col is not None and hasattr(_es_col, "find_one"):
                _es_res = _es_col.find_one({"_meta": "dm_edit_state", "user_id": int(user_id), "bot_id": nbid_es})
                _es_doc = await asyncio.wait_for(_es_res, timeout=3.0) if inspect.isawaitable(_es_res) else _es_res
                if isinstance(_es_doc, dict) and isinstance(_es_doc.get("mid"), int) and _es_doc["mid"] > 0:
                    edit_state = {
                        "peer": _es_doc.get("peer"),
                        "mid": int(_es_doc["mid"]),
                        "turns": list(_es_doc.get("turns") or []),
                        "edits": int(_es_doc.get("edits") or 0),
                        "ts": float(_es_doc.get("ts") or 0.0),
                    }
                    _USER_DM_EDIT_STATE[key] = edit_state
        except Exception:
            pass

    ref = None
    # Edit active rolling #DM_CHAT message in place while <= 24 turns, < 18 edits, < 6h, and <= 3600 chars
    # to prevent channel flooding while still sealing older segments intact without truncation!
    if (
        edit_state
        and isinstance(edit_state.get("mid"), int)
        and edit_state["mid"] > 0
        and edit_state.get("edits", 0) < 18
        and (now - float(edit_state.get("ts", 0))) < 21600
    ):
        merged_turns = list(edit_state.get("turns") or [])
        for t in turns:
            pair = (t.get("role"), t.get("text"))
            last_pair = (merged_turns[-1].get("role"), merged_turns[-1].get("text")) if merged_turns else None
            if pair != last_pair:
                merged_turns.append(t)
        if len(merged_turns) <= 24:
            text_edited = _format_dm_transcript_block(
                user_id,
                user_name,
                merged_turns,
                bot_id=bot_id,
                bot_label=bot_label,
                topics=topics,
                facts=facts,
                summary=summary,
            )
            if len(text_edited) <= 3600:
                edited_ref = await _edit_or_send_db_message(
                    dispatch_client,
                    edit_state["peer"],
                    edit_state["mid"],
                    text_edited,
                )
                if edited_ref and edited_ref[1] == edit_state["mid"]:
                    edit_state["turns"] = merged_turns
                    edit_state["edits"] = int(edit_state.get("edits", 0)) + 1
                    edit_state["ts"] = now
                    ref = edited_ref
                    try:
                        from nexichat.database.chatbot import _get_user_shard_col, tg_archive_db
                        _es_wcol = _get_user_shard_col("tg_archive", tg_archive_db, int(user_id), is_write=True)
                        await occ_update_doc_async(
                            _es_wcol,
                            {"_meta": "dm_edit_state", "user_id": int(user_id), "bot_id": nbid_es},
                            build_merged_fn=lambda rem: {
                                "_meta": "dm_edit_state",
                                "user_id": int(user_id),
                                "bot_id": nbid_es,
                                "peer": str(edit_state["peer"]),
                                "mid": int(edit_state["mid"]),
                                "turns": list(merged_turns)[-24:],
                                "edits": int(edit_state["edits"]),
                                "ts": now,
                            },
                            user_id=int(user_id),
                            bot_id=nbid_es,
                            write_ts=now,
                            enqueue_on_fail=False,
                        )
                    except Exception:
                        pass

    if ref is None:
        # Chunk turns into sealed 12-turn #DM_CHAT segments so long sessions never drop older turns
        chunks = [turns[i : i + 24] for i in range(0, len(turns), 24)] or [turns[-24:]]
        for chunk_turns in chunks:
            text = _format_dm_transcript_block(
                user_id,
                user_name,
                chunk_turns,
                bot_id=bot_id,
                bot_label=bot_label,
                topics=topics,
                facts=facts,
                summary=summary,
            )
            seg_ref = await send_to_telegram_db(dispatch_client, text)
            if seg_ref and isinstance(seg_ref[1], int) and seg_ref[1] > 0:
                ref = seg_ref
                _USER_DM_EDIT_STATE[key] = {
                    "peer": seg_ref[0],
                    "mid": seg_ref[1],
                    "turns": list(chunk_turns),
                    "edits": 0,
                    "ts": now,
                }
                if len(_USER_DM_EDIT_STATE) > 500:
                    try:
                        _USER_DM_EDIT_STATE.pop(next(iter(_USER_DM_EDIT_STATE)), None)
                    except Exception:
                        pass
                from nexichat.database.mongo_concurrency_core import is_main_bot_id as _is_main_bid
                if _is_main_bid(bot_id):
                    record_user_pointer_in_index(user_id, seg_ref[0], seg_ref[1])
                try:
                    from nexichat.database.chatbot import register_dm_telegram_ref
                    await register_dm_telegram_ref(user_id, seg_ref[0], seg_ref[1], bot_id=bot_id)
                except Exception:
                    pass
        return ref

    if ref and isinstance(ref[1], int) and ref[1] > 0:
        from nexichat.database.mongo_concurrency_core import is_main_bot_id as _is_main_bid
        if _is_main_bid(bot_id):
            record_user_pointer_in_index(user_id, ref[0], ref[1])
        try:
            from nexichat.database.chatbot import register_dm_telegram_ref
            await register_dm_telegram_ref(user_id, ref[0], ref[1], bot_id=bot_id)
        except Exception:
            pass
    return ref


async def flush_dm_chat_upload(key: Tuple[Any, int]) -> None:
    """Flush one buffered user's DM transcript to Telegram DB channel safely."""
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
        ref = await log_dm_chat_to_telegram(
            buf.get("client"),
            user_id,
            buf.get("user_name") or mem.get("name") or "Friend",
            buf["turns"],
            bot_id=bot_id,
            topics=mem.get("topics") or [],
            facts=mem.get("facts") or [],
            summary=mem.get("last_summary") or "",
        )
        if not ref:
            # Persist turns into SQLite retry queue (survives restart during FloodWait) + keep in RAM buffer
            try:
                from nexichat.database.cold_store import enqueue_tg_retry
                _enq_ok = enqueue_tg_retry(
                    "dm_chat_upload",
                    {
                        "user_id": int(user_id),
                        "bot_id": bot_id,
                        "user_name": str(buf.get("user_name") or mem.get("name") or "Friend")[:60],
                        "turns": list(buf["turns"])[-12:],
                        "topics": list(mem.get("topics") or [])[:5],
                        "facts": list(mem.get("facts") or [])[:5],
                        "summary": str(mem.get("last_summary") or "")[:200],
                    },
                    idempotency_key=f"dm_upload:{bot_id}:{int(user_id)}",
                )
                if not _enq_ok:
                    logger.error("Failed to enqueue dm_chat_upload retry for (%s, %s); keeping turns in RAM buffer", bot_id, user_id)
            except Exception:
                pass
            cur = _DM_UPLOAD_BUFFERS.setdefault(
                key,
                {"turns": [], "user_name": buf.get("user_name") or "Friend", "client": buf.get("client")},
            )
            cur["turns"] = (list(buf["turns"]) + cur["turns"])[-24:]
    except Exception as e:
        logger.debug(f"DM chat upload flush notice: {e}")
        cur = _DM_UPLOAD_BUFFERS.setdefault(
            key,
            {"turns": [], "user_name": buf.get("user_name") or "Friend", "client": buf.get("client")},
        )
        cur["turns"] = (list(buf["turns"]) + cur["turns"])[-24:]


async def flush_all_dm_chat_uploads(
    client: Optional[Client] = None,
    *,
    max_total_seconds: float = 15.0,
    per_upload_timeout: float = 5.0,
) -> None:
    """Flush all pending DM chat upload buffers and Master Index pointers within a bounded shutdown budget."""
    last_client = client
    deadline = time.monotonic() + max(1.0, float(max_total_seconds or 15.0))
    per_t = max(0.5, float(per_upload_timeout or 5.0))
    try:
        for key in list(_DM_UPLOAD_BUFFERS.keys()):
            remaining = deadline - time.monotonic()
            if remaining <= 0.1:
                logger.warning("DM upload shutdown flush reached time budget; proceeding to Master Index flush.")
                break
            if last_client is None:
                last_client = (_DM_UPLOAD_BUFFERS.get(key) or {}).get("client")
            try:
                await asyncio.wait_for(flush_dm_chat_upload(key), timeout=min(per_t, remaining))
            except asyncio.TimeoutError:
                logger.warning(f"DM upload flush timed out for {key} during shutdown.")
            except Exception as e:
                logger.debug(f"DM upload flush skipped for {key}: {e}")
    finally:
        cur_task = asyncio.current_task()
        for tkey in list(_DM_UPLOAD_TIMERS.keys()):
            tmr = _DM_UPLOAD_TIMERS.pop(tkey, None)
            if tmr and not tmr.done() and tmr is not cur_task:
                tmr.cancel()
    try:
        await asyncio.wait_for(flush_master_index_if_dirty(last_client, force=True), timeout=6.0)
    except Exception:
        pass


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
            try:
                track_task(flush_dm_chat_upload(oldest), name=f"dm_overflow_{oldest[1]}")
            except RuntimeError:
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
    buf["turns"].append({"role": role, "text": text.strip(), "ts": time.time()})

    prev_timer = _DM_UPLOAD_TIMERS.pop(key, None)
    if prev_timer and not prev_timer.done():
        prev_timer.cancel()

    if len(buf["turns"]) >= batch_limit:
        track_task(flush_dm_chat_upload(key), name=f"dm_upload_{user_id}")
        return

    async def _delayed_flush(target_key=key, wait_s=idle_seconds):
        try:
            await asyncio.sleep(wait_s)
            await flush_dm_chat_upload(target_key)
        except asyncio.CancelledError:
            return
        finally:
            cur = asyncio.current_task()
            if _DM_UPLOAD_TIMERS.get(target_key) is cur:
                _DM_UPLOAD_TIMERS.pop(target_key, None)

    try:
        _DM_UPLOAD_TIMERS[key] = track_task(_delayed_flush(), name=f"dm_idle_{user_id}")
    except RuntimeError:
        pass


async def log_sticker_to_telegram(
    client: Optional[Client],
    sticker_file_id: str,
    mood: str = "general",
    *,
    bot_id: Optional[int] = None,
):
    """Save learned sticker (with mood & bot_id scope tag) to Telegram database channel/group."""
    if not sticker_file_id:
        return
    bot_label = _get_bot_source_label(client)
    scope_tag = str(bot_id) if bot_id is not None else "main"
    clean_mood = (mood or "general").strip().lower()
    text = (
        f"✦ **#DATABASE #STICKER_LEARNED #SAFE_V2** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 **Bot:** {bot_label}\n"
        f"🔑 **Bot ID:** `{scope_tag}`\n"
        f"🎭 **Mood:** `{clean_mood}`\n"
        f"🎨 **Sticker ID:** `{sticker_file_id}`\n"
        f"📅 **Date:** {datetime.now(_IST_TIMEZONE).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]} IST\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )
    await send_to_telegram_db(client, text, sticker_file_id=sticker_file_id)





def parse_dm_chat_block(msg_text: str) -> Optional[Dict[str, Any]]:
    """Shared parser for #DATABASE #DM_CHAT messages stored in Telegram DB channel."""
    if not msg_text or "#dm_chat" not in msg_text.lower():
        return None
    fields = _parse_multiline_fields(
        msg_text,
        ["bot", "botid", "user", "userid", "topics", "facts", "summary", "transcript", "date"],
    )
    raw_uid_field = (fields.get("userid") or "").strip("` *")
    if not re.fullmatch(r"\d{1,20}", raw_uid_field):
        return None
    raw_uid = raw_uid_field
    raw_bid = (fields.get("botid") or "").strip("` ").lower()
    parsed_bid: Optional[Any] = None
    if raw_bid and raw_bid not in ("main", "none"):
        parsed_bid = int(raw_bid) if raw_bid.lstrip("-").isdigit() else raw_bid
    parsed_ts = 0.0
    raw_date = (fields.get("date") or "").strip("` ")
    if not raw_date:
        _dm_dt_m = re.search(r"Date:\*?\*?\s*`?(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?)", msg_text)
        if _dm_dt_m:
            raw_date = _dm_dt_m.group(1)
    if raw_date:
        try:
            if len(raw_date) >= 23 and raw_date[19] == ".":
                parsed_ts = datetime.strptime(raw_date[:23], "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=_IST_TIMEZONE).timestamp()
            else:
                parsed_ts = datetime.strptime(raw_date[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=_IST_TIMEZONE).timestamp()
        except Exception:
            parsed_ts = 0.0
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
    topics_list = sanitize_topics_list([
        t.strip() for t in (fields.get("topics") or "").split(",")
        if t.strip() and t.strip().lower() != "general"
    ])
    facts_list = sanitize_facts_list([
        f.strip() for f in (fields.get("facts") or "").split(";")
        if f.strip() and f.strip().lower() != "none"
    ])
    return {
        "user_id": int(raw_uid),
        "bot_id": parsed_bid,
        "user_name": (fields.get("user") or "Friend").strip(),
        "turns": parsed_turns,
        "topics": topics_list,
        "facts": facts_list,
        "summary": (fields.get("summary") or "").strip(),
        "ts": parsed_ts,
    }


async def _ingest_telegram_archive_message(
    msg: Any,
    *,
    to_cold_only: bool = False,
    bot_id: Optional[int] = None,
    client: Optional[Any] = None,
) -> Dict[str, int]:
    """
    Parse one archived Telegram DB storage message (#STICKER_LEARNED, #DM_CHAT, #QA_LEARNED,
    #REPLY_LEARNED, Manual Q:/Trigger:, #NEW_USER, #NEW_CHAT) cleanly into RAM or Cold SQLite.
    """
    counts = {"qa": 0, "replies": 0, "stickers": 0, "dm": 0}
    if not msg or getattr(msg, "empty", False) is True:
        return counts
    if not _is_trusted_db_message_sender(msg, bot_id=bot_id, client=client):
        # Allow a bot/clone to restore strictly its own self-scoped #DM_CHAT block (BotID == from_user.id == client.me.id)
        _self_scoped_dm = False
        _raw_txt = getattr(msg, "text", None) or getattr(msg, "caption", None) or ""
        if "#dm_chat" in _raw_txt.lower():
            _fu_id = getattr(getattr(msg, "from_user", None), "id", None)
            _cli_id = getattr(getattr(client, "me", None), "id", None) if client is not None else None
            if isinstance(_fu_id, int) and not isinstance(_fu_id, bool) and _fu_id > 0 and _fu_id == _cli_id:
                _dm_chk = parse_dm_chat_block(_raw_txt)
                if isinstance(_dm_chk, dict) and _dm_chk.get("bot_id") == _fu_id:
                    _self_scoped_dm = True
        if not _self_scoped_dm:
            logger.warning("Skipping untrusted Telegram DB archive message id=%s (N4-2).", getattr(msg, "id", None))
            return counts

    from nexichat.database.chatbot import (
        save_qa_pair,
        save_chat_reply,
        save_sticker,
        restore_dm_chat_from_telegram,
        normalize_hinglish,
        is_quality_db_reply,
    )
    from nexichat.database.cold_store import upsert_cold_reply, upsert_cold_qa
    from nexichat.database.users import add_served_user
    from nexichat.database.chats import add_served_chat

    # Skip unverified legacy raw sticker messages to keep 18+/stranger stickers purged
    msg_text = getattr(msg, "text", None) or getattr(msg, "caption", None) or ""
    if not msg_text:
        return counts
    if msg_text.startswith(("#NEXTGEN_BRAIN_V1", "#NEXTGEN_BRAIN_B")):
        _ng_res = await ingest_nextgen_brain_message_text_async(msg_text)
        counts["qa"] += int(_ng_res.get("qa_restored", 0))
        return counts
    text_lower = msg_text.lower()

    async def _store_qa(q_str: str, a_str: str, src: str) -> None:
        if to_cold_only:
            if is_quality_db_reply(q_str, a_str, "text"):
                q_norm = re.sub(r"[^\w\s]", "", q_str.strip().lower()).strip() or q_str.strip().lower()
                prio = 3 if src == "manual" else 2
                upsert_cold_qa(q_norm, q_str.strip().lower(), a_str.strip(), priority=prio)
        else:
            await save_qa_pair(q_str, a_str, client=None, source=src)

    async def _store_reply(w_str: str, rtype: str, c_str: str, src: str) -> None:
        if to_cold_only:
            if is_quality_db_reply(w_str, c_str, reply_type=rtype, require_girl_persona=(src == "group")):
                w_low = w_str.strip().lower()
                w_norm = normalize_hinglish(w_low) or w_low
                prio = 3 if src == "manual" else (2 if src == "ai" else 1)
                upsert_cold_reply(w_low, w_norm, c_str.strip(), source=src, priority=prio)
        else:
            await save_chat_reply(w_str, rtype, c_str, client=None, source=src)

    if "#sticker_learned" in text_lower and "#safe_v2" in text_lower:
        fields = _parse_multiline_fields(msg_text, ["bot id", "mood", "sticker id"])
        fid_m = (fields.get("sticker id") or "").strip("` ")
        mood_m = (fields.get("mood") or "general").strip("` ").lower()
        bid_raw = (fields.get("bot id") or "main").strip("` ").lower()
        parsed_bid: Optional[int] = None
        if bid_raw and bid_raw != "main" and bid_raw.lstrip("-").isdigit():
            parsed_bid = int(bid_raw)
        if fid_m and mood_m != "love":
            await save_sticker(fid_m, client=None, bot_id=parsed_bid, mood=mood_m)
            counts["stickers"] += 1
    elif "#dm_chat" in text_lower:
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
                base_ts=parsed_dm.get("ts"),
            )
            counts["dm"] += 1
    elif "#qa_learned" in text_lower:
        fields = _parse_multiline_fields(msg_text, ["question", "answer"])
        q_match = fields.get("question")
        a_match = fields.get("answer")
        if q_match and a_match:
            await _store_qa(q_match, a_match, "ai")
            counts["qa"] += 1
    elif "#reply_learned" in text_lower:
        fields = _parse_multiline_fields(msg_text, ["trigger", "type", "content"])
        w_match = fields.get("trigger")
        t_match = fields.get("type") or "text"
        c_match = fields.get("content")
        if w_match and c_match:
            await _store_reply(w_match, t_match, c_match, "group")
            counts["replies"] += 1
    elif ("q:" in text_lower or "question:" in text_lower) and ("a:" in text_lower or "answer:" in text_lower):
        fields = _parse_multiline_fields(msg_text, ["q", "question", "a", "answer"])
        q_match = fields.get("question") or fields.get("q")
        a_match = fields.get("answer") or fields.get("a")
        if q_match and a_match:
            await _store_qa(q_match, a_match, "manual")
            counts["qa"] += 1
    elif "trigger:" in text_lower and "reply:" in text_lower:
        fields = _parse_multiline_fields(msg_text, ["trigger", "reply"])
        w_match = fields.get("trigger")
        c_match = fields.get("reply")
        if w_match and c_match:
            await _store_reply(w_match, "text", c_match, "manual")
            counts["replies"] += 1
    elif "#new_user" in text_lower:
        for line in msg_text.split("\n"):
            m = re.search(r"id:\s*(?:\*\*)?`?(\d+)`?", line, re.IGNORECASE)
            if m:
                await add_served_user(int(m.group(1)))
    elif "#new_chat" in text_lower:
        for line in msg_text.split("\n"):
            m = re.search(r"id:\s*(?:\*\*)?`?(-\d+|\d+)`?", line, re.IGNORECASE)
            if m:
                await add_served_chat(int(m.group(1)))

    return counts


def _resolve_archive_anchor_mid(chat_target: Optional[Any] = None) -> int:
    """Find highest known message_id in Telegram DB channel from #MASTER_INDEX pointers."""
    anchor = int(_MASTER_INDEX_LOC[1] or 0)
    idx = _MASTER_INDEX_CACHE or {}
    snap_mid = int((idx.get("snap") or {}).get("msg_id") or 0)
    anchor = max(anchor, snap_mid)
    for k in ("stk", "grp"):
        anchor = max(anchor, int((idx.get(k) or {}).get("msg_id") or 0))
    for sref in (idx.get("shards") or {}).values():
        if isinstance(sref, dict):
            anchor = max(anchor, int(sref.get("msg_id") or 0), int(sref.get("next_msg_id") or 0))
    for bref in (idx.get("buckets") or {}).values():
        if isinstance(bref, dict):
            anchor = max(anchor, int(bref.get("msg_id") or 0))
    for uref in (idx.get("users") or {}).values():
        if isinstance(uref, dict):
            for umid in (uref.get("msg_ids") or []):
                if isinstance(umid, int):
                    anchor = max(anchor, umid)
    if anchor <= 0 and chat_target is not None:
        tip_mid = _ARCHIVE_TIP_MID.get(str(normalize_peer(chat_target)), 0)
        if isinstance(tip_mid, int) and tip_mid > 0:
            anchor = tip_mid
    return anchor


def _known_index_meta_mids() -> set:
    """Return known Master Index / JSON vault message IDs so archive scans skip re-fetching them."""
    mids = set()
    loc_mid = int(_MASTER_INDEX_LOC[1] or 0)
    if loc_mid > 0:
        mids.add(loc_mid)
    idx = _MASTER_INDEX_CACHE or {}
    for k in ("snap", "stk", "grp"):
        val = int((idx.get(k) or {}).get("msg_id") or 0)
        if val > 0:
            mids.add(val)
    for group_key in ("shards", "buckets"):
        for ref in (idx.get(group_key) or {}).values():
            if isinstance(ref, dict):
                for fld in ("msg_id", "next_msg_id"):
                    val = int(ref.get(fld) or 0)
                    if val > 0:
                        mids.add(val)
    return mids


async def scan_telegram_archive_by_ids(
    client: Optional[Client],
    *,
    max_batches: int = 4,
    batch_size: int = 40,
    to_cold_only: bool = True,
    force: bool = False,
) -> Dict[str, int]:
    """
    Bot-API compatible incremental historical Telegram DB scanner (`get_messages` by ID ranges):
    - Scans unvisited history backwards down to msg_id 1 without calling Userbot `get_chat_history`.
    - Once caught up, skips idle empty re-scans when anchor_mid has not advanced, and scans only
      newly arrived IDs above high_water_mid.
    """
    totals = {"qa": 0, "replies": 0, "stickers": 0, "dm": 0, "scanned": 0}
    if not client or not hasattr(client, "get_messages"):
        return totals

    if not _MASTER_INDEX_CACHE:
        try:
            await load_master_index_from_telegram(client)
        except Exception:
            pass

    targets = get_db_chats()
    chat_target = _MASTER_INDEX_LOC[0] or (normalize_peer(targets[0]) if targets else None)
    anchor_mid = _resolve_archive_anchor_mid(chat_target)
    if not chat_target or anchor_mid <= 0:
        return totals

    from nexichat.database.chatbot import tg_archive_db

    history_done = False
    high_water_mid = 0
    delta_cur = 0
    delta_top = 0
    cur_mid = anchor_mid
    if not force:
        try:
            cursor_doc = await asyncio.wait_for(tg_archive_db.find_one({"_meta": "scan_cursor", "peer": str(chat_target)}), timeout=6.0)
            if cursor_doc:
                history_done = bool(cursor_doc.get("history_done", False))
                high_water_mid = int(cursor_doc.get("high_water_mid") or 0)
                delta_cur = int(cursor_doc.get("delta_cur") or 0)
                delta_top = int(cursor_doc.get("delta_top") or 0)
                saved_next = int(cursor_doc.get("next_scan_mid") or 0)
                if history_done:
                    cur_mid = 0
                elif 1 <= saved_next <= anchor_mid:
                    cur_mid = saved_next
        except Exception:
            pass

    if history_done and anchor_mid <= high_water_mid and delta_cur <= 0:
        return totals

    if high_water_mid <= 0:
        high_water_mid = anchor_mid

    step = max(10, min(50, int(batch_size)))
    batches_left = max(1, int(max_batches))
    skip_meta_mids = _known_index_meta_mids()

    async def _scan_window(low_bound: int, top_mid: int) -> int:
        nonlocal batches_left
        cursor = top_mid
        while batches_left > 0 and cursor >= low_bound:
            start_id = max(low_bound, cursor - step + 1)
            raw_ids = list(range(start_id, cursor + 1))
            id_batch = [mid for mid in raw_ids if mid not in skip_meta_mids]
            if id_batch:
                msgs = await fetch_telegram_messages_by_ids(chat_target, id_batch, client=client, return_none_on_error=True)
                if msgs is None:
                    # Fetch failed or hit FloodWait: stop without advancing cursor past unscanned IDs (N4-14, A23)
                    break
                totals["scanned"] += len(id_batch)
                for m in msgs:
                    res = await _ingest_telegram_archive_message(m, to_cold_only=to_cold_only, client=client)
                    for k in ("qa", "replies", "stickers", "dm"):
                        totals[k] += res[k]
            batches_left -= 1
            cursor = start_id - 1
        return cursor

    # 1. Scan any newly arrived messages above previous high_water_mid first
    if delta_cur > high_water_mid or anchor_mid > high_water_mid:
        if delta_cur <= high_water_mid:
            delta_cur = anchor_mid
            delta_top = anchor_mid
        elif delta_top <= high_water_mid:
            delta_top = delta_cur
        rem_delta = await _scan_window(high_water_mid + 1, delta_cur)
        if rem_delta <= high_water_mid:
            high_water_mid = max(high_water_mid, delta_top)
            delta_cur = 0
            delta_top = 0
            if anchor_mid > high_water_mid and batches_left > 0:
                delta_cur = anchor_mid
                delta_top = anchor_mid
                rem_delta2 = await _scan_window(high_water_mid + 1, delta_cur)
                if rem_delta2 <= high_water_mid:
                    high_water_mid = anchor_mid
                    delta_cur = 0
                    delta_top = 0
                else:
                    delta_cur = rem_delta2
        else:
            delta_cur = rem_delta

    # 2. Continue historical backwards scan if not yet finished down to msg_id 1
    if not history_done and batches_left > 0 and cur_mid >= 1:
        cur_mid = await _scan_window(1, cur_mid)
        if cur_mid < 1:
            history_done = True
            cur_mid = 0

    try:
        await asyncio.wait_for(tg_archive_db.update_one(
            {"_meta": "scan_cursor", "peer": str(chat_target)},
            {
                "$set": {
                    "next_scan_mid": max(0, int(cur_mid)),
                    "anchor_mid": anchor_mid,
                    "high_water_mid": high_water_mid,
                    "delta_cur": max(0, int(delta_cur)),
                    "delta_top": max(0, int(delta_top)),
                    "history_done": history_done,
                    "updated_at": time.time(),
                }
            },
            upsert=True,
        ), timeout=6.0)
    except Exception:
        pass

    if totals["scanned"] > 0:
        logger.info(
            f"Telegram Bot-API archive range scan complete: scanned={totals['scanned']} IDs, "
            f"qa={totals['qa']}, replies={totals['replies']}, stickers={totals['stickers']}, dm={totals['dm']}."
        )
    return totals


async def sync_database_from_telegram(client: Client, limit: int = 200):
    """
    Synchronizes memories from Telegram Database group & channel:
    - On Userbots: reads recent history directly via get_chat_history.
    - On Bot API accounts: runs Bot-API compatible ID range scanner into Cold SQLite.
    """
    if not client:
        return

    sync_client = client
    me = getattr(client, "me", None)
    if me is not None and isinstance(getattr(me, "is_bot", None), bool) and me.is_bot:
        await scan_telegram_archive_by_ids(sync_client, max_batches=4, batch_size=40, to_cold_only=True)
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

            async def _collect_history(peer: Any) -> List[Any]:
                items: List[Any] = []
                async for msg in sync_client.get_chat_history(peer, limit=limit):
                    items.append(msg)
                return items

            history_msgs = await asyncio.wait_for(_collect_history(chat_target), timeout=25.0)

            # Process oldest-to-newest so latest entries take precedence
            for msg in reversed(history_msgs):
                res = await _ingest_telegram_archive_message(msg, to_cold_only=False, client=sync_client)
                qa_count += res["qa"]
                replies_count += res["replies"]
                stickers_count += res["stickers"]
                dm_count += res["dm"]
        except FloodWait as fw:
            _note_telegram_floodwait(fw)
            logger.debug(f"Sync from Telegram DB {target} hit FloodWait: {fw}")
            break
        except Exception as e:
            if _note_telegram_floodwait(e):
                break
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



_NEXTGEN_MAX_CHUNKS = 64
_NEXTGEN_PENDING_TTL_S = 600.0
_RE_NEXTGEN_BUCKET_HDR = re.compile(r"#NEXTGEN_BRAIN_B(\d+)")
_RE_NEXTGEN_PART_HDR = re.compile(r"P(\d+)/(\d+)")
_RE_NEXTGEN_GEN_HDR = re.compile(r"\bG=([0-9a-fA-F]+)\b")
_RE_NEXTGEN_HASH_HDR = re.compile(r"\bH=([0-9a-fA-F]{8,64})\b")
_NEXTGEN_BRAIN_MSG_REFS: BoundedDict = BoundedDict(max_size=128)
_NEXTGEN_BUCKET_MSG_REFS: BoundedDict = BoundedDict(max_size=512)
_NEXTGEN_BUCKET_MANIFEST: Dict[int, Dict[str, Any]] = {}
_NEXTGEN_MANIFEST_LOADED: bool = False
_NEXTGEN_BUCKET_PENDING: BoundedDict = BoundedDict(max_size=128)
_NEXTGEN_BRAIN_PENDING_CHUNKS: BoundedDict = BoundedDict(max_size=128)
_NEXTGEN_LAST_SYNC_TS: float = 0.0
_NEXTGEN_SAVE_LOCKS: "_weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = _weakref.WeakKeyDictionary()


def _get_nextgen_save_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _NEXTGEN_SAVE_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _NEXTGEN_SAVE_LOCKS[loop] = lock
    return lock


def _ensure_nextgen_manifest_loaded() -> bool:
    """Reload persisted Telegram brain bucket generation manifest from cold_store; never sticky on load error (U4-4/W4-1)."""
    global _NEXTGEN_MANIFEST_LOADED
    if _NEXTGEN_MANIFEST_LOADED:
        return True
    try:
        from nexichat.database.cold_store import load_evolution_meta
        _sentinel = object()
        _se = getattr(load_evolution_meta, "side_effect", None)
        _inspect_target = _se if callable(_se) else load_evolution_meta
        _sig = inspect.signature(_inspect_target)
        _supports_roe = "raise_on_error" in _sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in _sig.parameters.values()
        )
        if _supports_roe:
            raw = load_evolution_meta("nextgen_bucket_manifest", default=_sentinel, raise_on_error=True)
        else:
            raw = load_evolution_meta("nextgen_bucket_manifest", default=_sentinel)
        if raw is _sentinel:
            # No manifest persisted yet (clean cold start), safe to mark loaded
            _NEXTGEN_MANIFEST_LOADED = True
            return True
        if isinstance(raw, dict):
            for k, entry in raw.items():
                if not isinstance(entry, dict):
                    continue
                try:
                    b_id = int(k)
                    mids = [int(m) for m in (entry.get("msg_ids") or []) if int(m) > 0]
                    gen_val = int(entry.get("gen") or 0)
                    gen_hex = str(entry.get("gen_hex") or (f"{gen_val:x}" if gen_val > 0 else "")).strip().lower()
                    _NEXTGEN_BUCKET_MANIFEST[b_id] = {
                        "gen": gen_val,
                        "gen_hex": gen_hex,
                        "peer": entry.get("peer"),
                        "msg_ids": mids,
                        "hash": str(entry.get("hash") or "").strip().lower(),
                        "updated_at": float(entry.get("updated_at") or 0.0),
                    }
                    for p_idx, mid in enumerate(mids, start=1):
                        _NEXTGEN_BUCKET_MSG_REFS[(b_id, p_idx)] = (entry.get("peer"), mid)
                except (TypeError, ValueError):
                    continue
        _NEXTGEN_MANIFEST_LOADED = True
        return True
    except Exception as exc:
        logger.warning("Failed to load nextgen_bucket_manifest (will retry on next cycle): %s", exc)
        return False


def _persist_nextgen_manifest() -> bool:
    """Persist Telegram brain bucket generation manifest to cold_store and return real save status (U4-4/W4-1)."""
    try:
        from nexichat.database.cold_store import save_evolution_meta
        payload = {str(k): v for k, v in _NEXTGEN_BUCKET_MANIFEST.items()}
        ok = bool(save_evolution_meta("nextgen_bucket_manifest", payload))
        if not ok:
            logger.warning("Failed to persist nextgen_bucket_manifest to cold_store (%d buckets).", len(payload))
        return ok
    except Exception as exc:
        logger.warning("Exception persisting nextgen_bucket_manifest: %s", exc)
        return False


async def _delete_tg_msg_ids(client: Optional[Client], peer: Any, msg_ids: List[int]) -> None:
    """Best-effort delete superseded or orphaned Telegram bucket message IDs after/on failed generation flip."""
    ids = [int(m) for m in (msg_ids or []) if int(m or 0) > 0]
    if not ids or client is None or peer is None:
        return
    fn = getattr(client, "delete_messages", None)
    if not callable(fn):
        return
    try:
        res = fn(peer, ids)
        if inspect.isawaitable(res):
            await asyncio.wait_for(res, timeout=8.0)
    except Exception:
        pass


def _expire_stale_pending(store: BoundedDict, now: float) -> None:
    """Evict stale incomplete multi-part ingest slots older than _NEXTGEN_PENDING_TTL_S (U4-17)."""
    stale_keys = [
        k for k, v in list(store.items())
        if isinstance(v, dict) and (now - float(v.get("ts") or 0.0)) > _NEXTGEN_PENDING_TTL_S
    ]
    for k in stale_keys:
        store.pop(k, None)


def ingest_nextgen_brain_message_text(msg_text: str, *, forget_ts_map: Optional[Dict[Any, float]] = None) -> Dict[str, int]:
    """Ingest single/multi-part #NEXTGEN_BRAIN_B<id> buckets or #NEXTGEN_BRAIN_V1 chunks keyed by (bucket, gen, part) with TTL (U4-17/18)."""
    txt = str(msg_text or "").strip()
    now = time.time()
    if txt.startswith("#NEXTGEN_BRAIN_B"):
        try:
            from nexichat.database.nextgen_storage import decode_and_restore_nextgen_bucket_chunks
            _expire_stale_pending(_NEXTGEN_BUCKET_PENDING, now)
            hdr = txt.splitlines()[0]
            bm = _RE_NEXTGEN_BUCKET_HDR.search(hdr)
            pm = _RE_NEXTGEN_PART_HDR.search(hdr)
            gm = _RE_NEXTGEN_GEN_HDR.search(hdr)
            hm = _RE_NEXTGEN_HASH_HDR.search(hdr)
            gen_key = gm.group(1).lower() if gm else "legacy"
            exp_hash = hm.group(1).lower() if hm else ""
            if bm and pm:
                b_id, p_idx, p_tot = int(bm.group(1)), int(pm.group(1)), int(pm.group(2))
                if not (0 <= b_id <= 255 and 1 <= p_idx <= p_tot <= _NEXTGEN_MAX_CHUNKS):
                    return {"users_restored": 0, "qa_restored": 0}
                slot_key = (b_id, gen_key, exp_hash)
                slot = _NEXTGEN_BUCKET_PENDING.get(slot_key)
                if not isinstance(slot, dict) or slot.get("total") != p_tot or (exp_hash and slot.get("hash") and slot.get("hash") != exp_hash):
                    slot = {"total": p_tot, "hash": exp_hash, "parts": {}, "ts": now}
                    _NEXTGEN_BUCKET_PENDING[slot_key] = slot
                slot["ts"] = now
                if exp_hash and not slot.get("hash"):
                    slot["hash"] = exp_hash
                slot["parts"][p_idx] = txt
                if len(slot["parts"]) >= p_tot and all(i in slot["parts"] for i in range(1, p_tot + 1)):
                    ordered = [slot["parts"][i] for i in range(1, p_tot + 1)]
                    _NEXTGEN_BUCKET_PENDING.pop(slot_key, None)
                    return {"users_restored": decode_and_restore_nextgen_bucket_chunks(ordered, forget_ts_map=forget_ts_map), "qa_restored": 0}
                return {"users_restored": 0, "qa_restored": 0}
            return {"users_restored": decode_and_restore_nextgen_bucket_chunks([txt], forget_ts_map=forget_ts_map), "qa_restored": 0}
        except Exception:
            return {"users_restored": 0, "qa_restored": 0}
    if not txt.startswith("#NEXTGEN_BRAIN_V1"):
        return {"users_restored": 0, "qa_restored": 0}
    _expire_stale_pending(_NEXTGEN_BRAIN_PENDING_CHUNKS, now)
    first_line = txt.splitlines()[0]
    m = _RE_NEXTGEN_PART_HDR.search(first_line)
    if not m:
        return {"users_restored": 0, "qa_restored": 0}
    idx, total = int(m.group(1)), int(m.group(2))
    if not (1 <= idx <= total <= _NEXTGEN_MAX_CHUNKS):
        return {"users_restored": 0, "qa_restored": 0}
    gm = _RE_NEXTGEN_GEN_HDR.search(first_line)
    hm = _RE_NEXTGEN_HASH_HDR.search(first_line)
    gen_key = gm.group(1).lower() if gm else "legacy"
    exp_hash = hm.group(1).lower() if hm else ""
    v1_key = (gen_key, exp_hash)
    slot = _NEXTGEN_BRAIN_PENDING_CHUNKS.get(v1_key)
    if not isinstance(slot, dict) or slot.get("total") != total:
        slot = {"total": total, "hash": exp_hash, "parts": {}, "ts": now}
        _NEXTGEN_BRAIN_PENDING_CHUNKS[v1_key] = slot
    slot["ts"] = now
    if exp_hash and not slot.get("hash"):
        slot["hash"] = exp_hash
    slot["parts"][idx] = txt
    if len(slot["parts"]) >= total and all(i in slot["parts"] for i in range(1, total + 1)):
        try:
            from nexichat.database.nextgen_storage import decode_and_restore_nextgen_brain_chunks
            ordered = [slot["parts"][i] for i in range(1, total + 1)]
            res = decode_and_restore_nextgen_brain_chunks(ordered, forget_ts_map=forget_ts_map)
            _NEXTGEN_BRAIN_PENDING_CHUNKS.pop(v1_key, None)
            return res
        except Exception:
            return {"users_restored": 0, "qa_restored": 0}
    return {"users_restored": 0, "qa_restored": 0}


async def _prefetch_nextgen_forget_map_for_chunks(ordered_chunks: List[str]) -> Dict[Any, float]:
    """9r4(g): Async Motor-safe tombstone prefetch for QA/nextgen chunks; fails CLOSED per uid on Mongo error."""
    from nexichat.database.chatbot import get_dm_forget_ts
    from nexichat.storage_engine.telegram_codec import _reassemble_gen_payload, _record_gen_part
    fmap: Dict[Any, float] = {}
    grouped: Dict[str, Dict[str, Any]] = {}
    for seq, raw in enumerate(ordered_chunks or []):
        lines = str(raw or "").strip().splitlines()
        if len(lines) < 2:
            continue
        header = lines[0]
        m = re.search(r"P(\d+)/(\d+)", header)
        idx, total = (int(m.group(1)), int(m.group(2))) if m else (1, 1)
        gm = re.search(r"\bG=([0-9a-fA-F]+)\b", header)
        hm = re.search(r"\bH=([0-9a-fA-F]{8,64})\b", header)
        _record_gen_part(
            grouped,
            gm.group(1).lower() if gm else "legacy",
            idx,
            total,
            hm.group(1).lower() if hm else "",
            "".join(lines[1:]).strip(),
            seq,
        )
    for info in grouped.values():
        decoded = _reassemble_gen_payload(info)
        if not isinstance(decoded, dict):
            continue
        pairs: List[Tuple[int, str]] = []
        for u in decoded.get("users") or []:
            if isinstance(u, dict) and u.get("user_id") is not None:
                try:
                    pairs.append((int(u["user_id"]), "main"))
                except (TypeError, ValueError):
                    pass
        for q in decoded.get("qa") or []:
            if isinstance(q, dict) and q.get("u") is not None:
                try:
                    _qi = int(q["u"])
                    _qb = int(q.get("b", 0) or 0)
                    pairs.append((_qi, "main" if not _qb else str(_qb)))
                except (TypeError, ValueError):
                    pass
        for uid, bkey in pairs:
            if (uid, bkey) in fmap:
                continue
            try:
                fmap[(uid, bkey)] = await get_dm_forget_ts(uid, bot_id=(None if bkey == "main" else bkey))
            except Exception:
                fmap[(uid, bkey)] = float("inf")
    return fmap


async def ingest_nextgen_brain_message_text_async(text: str) -> Dict[str, int]:
    """9r4(g): Async wrapper for ingest_nextgen_brain_message_text that prefetches Mongo tombstones via Motor."""
    txt = str(text or "").strip()
    if not txt:
        return {"users_restored": 0, "qa_restored": 0}
    chunks_to_prefetch = [txt]
    first_line = txt.splitlines()[0]
    pm = _RE_NEXTGEN_PART_HDR.search(first_line)
    gm = _RE_NEXTGEN_GEN_HDR.search(first_line)
    hm = _RE_NEXTGEN_HASH_HDR.search(first_line)
    gen_key = gm.group(1).lower() if gm else "legacy"
    exp_hash = hm.group(1).lower() if hm else ""
    if txt.startswith("#NEXTGEN_BRAIN_B") and pm:
        bm = _RE_NEXTGEN_BUCKET_HDR.search(first_line)
        if bm:
            slot = _NEXTGEN_BUCKET_PENDING.get((int(bm.group(1)), gen_key, exp_hash))
            if isinstance(slot, dict) and isinstance(slot.get("parts"), dict):
                chunks_to_prefetch = list(slot["parts"].values()) + [txt]
    elif txt.startswith("#NEXTGEN_BRAIN_V1") and pm:
        slot = _NEXTGEN_BRAIN_PENDING_CHUNKS.get((gen_key, exp_hash))
        if isinstance(slot, dict) and isinstance(slot.get("parts"), dict):
            chunks_to_prefetch = list(slot["parts"].values()) + [txt]
    fmap = await _prefetch_nextgen_forget_map_for_chunks(chunks_to_prefetch)
    return ingest_nextgen_brain_message_text(txt, forget_ts_map=fmap)


async def restore_nextgen_buckets_from_manifest(client: Optional[Client] = None) -> int:
    """Restore Nextgen user-graph buckets by consulting persisted manifest, fetching msg_ids, and verifying G=/H= & trusted sender (U4-4/W4-1)."""
    _ensure_nextgen_manifest_loaded()
    # Merge any durable manifest entries stored in #MASTER_INDEX["ng_manifest"]
    idx_manifest = (_MASTER_INDEX_CACHE or {}).get("ng_manifest")
    if isinstance(idx_manifest, dict):
        for k, entry in idx_manifest.items():
            if not isinstance(entry, dict):
                continue
            try:
                b_id = int(k)
                cur = _NEXTGEN_BUCKET_MANIFEST.get(b_id) or {}
                if int(entry.get("gen") or 0) > int(cur.get("gen") or 0):
                    _NEXTGEN_BUCKET_MANIFEST[b_id] = dict(entry)
            except (TypeError, ValueError):
                continue
    if not _NEXTGEN_BUCKET_MANIFEST:
        return 0
    try:
        from nexichat.storage_engine.telegram_codec import decode_and_restore_nextgen_bucket_chunks
    except Exception:
        return 0

    total_restored = 0
    for b_id, entry in list(_NEXTGEN_BUCKET_MANIFEST.items()):
        peer = entry.get("peer")
        mids = [int(m) for m in (entry.get("msg_ids") or []) if isinstance(m, int) and m > 0]
        if not peer or not mids:
            continue
        fetched = await fetch_telegram_messages_by_ids(peer, mids, client=client, return_none_on_error=True)
        if not fetched:
            continue
        trusted_texts: List[str] = []
        for m in fetched:
            if not _is_trusted_db_message_sender(m, client=client):
                continue
            txt = getattr(m, "text", None) or getattr(m, "caption", None) or ""
            if txt.startswith("#NEXTGEN_BRAIN_B"):
                trusted_texts.append(txt)
        if not trusted_texts:
            continue
        exp_gen = str(entry.get("gen_hex") or (f"{int(entry.get('gen') or 0):x}" if int(entry.get("gen") or 0) > 0 else "")).strip().lower()
        exp_hash = str(entry.get("hash") or "").strip().lower()
        fmap = await _prefetch_nextgen_forget_map_for_chunks(trusted_texts)
        total_restored += int(
            decode_and_restore_nextgen_bucket_chunks(
                trusted_texts,
                expected_gen=exp_gen or None,
                expected_hash=exp_hash or None,
                forget_ts_map=fmap,
            )
            or 0
        )
    return total_restored


async def save_nextgen_brain_to_telegram(client: Optional[Client] = None, *, force: bool = False) -> Dict[str, int]:
    """Crash-safe locked 16-bucket sharded Telegram DB upload with atomic manifest flip (U4-4/W4-1)."""
    async with _get_nextgen_save_lock():
        return await _save_nextgen_brain_to_telegram_unlocked(client=client, force=force)


async def _save_nextgen_brain_to_telegram_unlocked(client: Optional[Client] = None, *, force: bool = False) -> Dict[str, int]:
    global _NEXTGEN_LAST_SYNC_TS, _MASTER_INDEX_DIRTY
    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        _ng_tok = instance_leader_lease.fencing_token
        _ng_fence_ok = bool(instance_leader_lease.check_fencing_token(expected_token=_ng_tok))
    except Exception as _fence_err:
        logger.error("Aborting nextgen bucket save: fencing check raised %s (N4-4).", _fence_err)
        return {"chunks_saved": 0, "buckets_saved": 0, "fenced": True}
    if not _ng_fence_ok:
        logger.error("Aborting nextgen bucket save: instance lease fenced/unengaged (N4-4).")
        return {"chunks_saved": 0, "buckets_saved": 0, "fenced": True}
    now = time.time()
    if not force and (now - _NEXTGEN_LAST_SYNC_TS) < 90.0:
        return {"chunks_saved": 0, "buckets_saved": 0}
    try:
        from nexichat.database.nextgen_storage import (
            encode_nextgen_brain_chunks,
            encode_nextgen_bucket_chunks,
            user_graph_store,
        )
        from nexichat.storage_engine.telegram_codec import next_monotonic_generation_id
        from nexichat.framework.storage_failover import storage_coordinator
    except Exception:
        return {"chunks_saved": 0, "buckets_saved": 0}

    tg_pair = storage_coordinator.tg_failover.select_active_target()
    if not tg_pair:
        return {"chunks_saved": 0, "buckets_saved": 0}
    tg_role, target = tg_pair

    _ensure_nextgen_manifest_loaded()
    buckets_saved = 0
    dirty_buckets = user_graph_store.peek_dirty_buckets(max_buckets=16 if force else 4) if hasattr(user_graph_store, "peek_dirty_buckets") else user_graph_store.consume_dirty_buckets(max_buckets=16 if force else 4)
    all_buckets_ok = True
    for b_id in dirty_buckets:
        prev_entry = dict(_NEXTGEN_BUCKET_MANIFEST[b_id]) if b_id in _NEXTGEN_BUCKET_MANIFEST else None
        prev_gen = int((prev_entry or {}).get("gen") or 0)
        new_gen, new_gen_hex = next_monotonic_generation_id(min_gen=prev_gen)
        b_chunks = encode_nextgen_bucket_chunks(b_id, gen_id=new_gen_hex)
        if not b_chunks:
            logger.warning("Skipping empty export for dirty Telegram brain bucket %s; keeping bucket dirty.", b_id)
            all_buckets_ok = False
            continue
        # Extract exact chunk-header G= and H= so manifest hash == chunk hash (W4-1)
        hdr0 = b_chunks[0].splitlines()[0]
        gm0 = _RE_NEXTGEN_GEN_HDR.search(hdr0)
        hm0 = _RE_NEXTGEN_HASH_HDR.search(hdr0)
        chunk_gen_hex = gm0.group(1).lower() if gm0 else new_gen_hex
        payload_hash = hm0.group(1).lower() if hm0 else hashlib.sha256("\n".join(b_chunks).encode("utf-8", errors="ignore")).hexdigest()[:12]

        written_refs: List[tuple] = []
        hit_flood = False
        bucket_ok = True
        for p_idx, b_text in enumerate(b_chunks, start=1):
            try:
                from nexichat.storage_engine.instance_lease import instance_leader_lease
                if not instance_leader_lease.check_fencing_token(expected_token=_ng_tok):
                    logger.error("Aborting nextgen bucket %s save: fencing token changed/expired mid-flight (expected=%s) (N4-4).", b_id, _ng_tok)
                    bucket_ok = False
                    break
                ref = await _edit_or_send_db_message(client, target, 0, b_text)
                if ref and isinstance(ref, tuple) and len(ref) == 2 and int(ref[1] or 0) > 0:
                    written_refs.append((ref[0], int(ref[1])))
                    storage_coordinator.tg_failover.record_success(tg_role)
                else:
                    bucket_ok = False
                    break
            except Exception as ex:
                bucket_ok = False
                if "FLOOD" in str(ex).upper():
                    storage_coordinator.tg_failover.record_flood_or_error(tg_role, wait_seconds=120.0, error=str(ex))
                    hit_flood = True
                break
        if bucket_ok and len(written_refs) == len(b_chunks):
            new_peer = written_refs[0][0]
            new_mids = [m for _, m in written_refs]
            old_peer = (prev_entry or {}).get("peer")
            old_mids = [
                int(m)
                for m in ((prev_entry or {}).get("msg_ids") or [])
                if int(m) > 0 and (str(old_peer) != str(new_peer) or int(m) not in new_mids)
            ]
            new_entry = {
                "gen": new_gen,
                "gen_hex": chunk_gen_hex,
                "peer": new_peer,
                "msg_ids": new_mids,
                "hash": payload_hash,
                "updated_at": now,
            }
            _NEXTGEN_BUCKET_MANIFEST[b_id] = new_entry
            if not _persist_nextgen_manifest():
                # W4-1: Manifest persist failed — roll back RAM manifest, do NOT delete old gen, keep bucket dirty!
                if prev_entry is not None:
                    _NEXTGEN_BUCKET_MANIFEST[b_id] = prev_entry
                else:
                    _NEXTGEN_BUCKET_MANIFEST.pop(b_id, None)
                all_buckets_ok = False
                if hasattr(user_graph_store, "mark_bucket_dirty"):
                    user_graph_store.mark_bucket_dirty(b_id)
                logger.warning("Manifest persist failed for bucket %s; keeping old generation intact and bucket dirty (W4-1).", b_id)
                continue
            for p_idx, (rp, rm) in enumerate(written_refs, start=1):
                _NEXTGEN_BUCKET_MSG_REFS[(b_id, p_idx)] = (rp, rm)
            # Mirror compact manifest ref into #MASTER_INDEX and durably flush BEFORE deleting old generation (W4-1/C2r)
            mirror_flushed = False
            if isinstance(_MASTER_INDEX_CACHE, dict) and _MASTER_INDEX_LOAD_STATE == "loaded":
                ng_m = _MASTER_INDEX_CACHE.setdefault("ng_manifest", {})
                if isinstance(ng_m, dict):
                    ng_m[str(b_id)] = dict(new_entry)
                    _MASTER_INDEX_DIRTY = True
                    try:
                        _flush_ref = await upsert_master_index(client)
                        if _flush_ref is not None:
                            mirror_flushed = True
                        else:
                            _MASTER_INDEX_DIRTY = True
                            logger.warning("Manifest mirror flush to #MASTER_INDEX failed for bucket %s; deferring old-generation deletion (W4-1/C2r).", b_id)
                    except Exception as _mf_err:
                        _MASTER_INDEX_DIRTY = True
                        logger.warning("Manifest mirror flush error for bucket %s (%s); deferring old-generation deletion (W4-1/C2r).", b_id, _mf_err)
            else:
                logger.warning("Master index not loaded while saving bucket %s; deferring old-generation deletion until mirror flushes (C2r).", b_id)
            buckets_saved += len(written_refs)
            if hasattr(user_graph_store, "mark_bucket_clean"):
                user_graph_store.mark_bucket_clean(b_id)
            # Delete superseded old generation ONLY AFTER durable manifest flip + mirror flush (works across peer switches too)
            if old_mids and old_peer and mirror_flushed:
                await _delete_tg_msg_ids(client, old_peer, old_mids)
        else:
            all_buckets_ok = False
            if written_refs:
                await _delete_tg_msg_ids(client, written_refs[0][0], [m for _, m in written_refs])
            if hasattr(user_graph_store, "mark_bucket_dirty"):
                user_graph_store.mark_bucket_dirty(b_id)
        if hit_flood:
            break

    chunks_saved = 0
    chunks = encode_nextgen_brain_chunks()
    for idx, chunk_text in enumerate(chunks, start=1):
        prev_peer, prev_mid = _NEXTGEN_BRAIN_MSG_REFS.get(idx, (target, 0))
        use_mid = prev_mid if prev_peer == target else 0
        try:
            ref = await _edit_or_send_db_message(client, target, use_mid, chunk_text)
            if ref and isinstance(ref, tuple) and len(ref) == 2:
                _NEXTGEN_BRAIN_MSG_REFS[idx] = (ref[0], int(ref[1]))
                storage_coordinator.tg_failover.record_success(tg_role)
                chunks_saved += 1
        except Exception as ex:
            if "FLOOD" in str(ex).upper():
                storage_coordinator.tg_failover.record_flood_or_error(tg_role, wait_seconds=120.0, error=str(ex))
                break

    if (buckets_saved > 0 or chunks_saved > 0) and all_buckets_ok:
        _NEXTGEN_LAST_SYNC_TS = now
    return {"chunks_saved": chunks_saved, "buckets_saved": buckets_saved}


async def start_periodic_telegram_sync(client: Client, interval_seconds: int = 600):
    """Background task to periodically re-synchronize & flush Pinned Master Index every 10 minutes."""
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            try:
                from nexichat.ai.load_controller import load_controller as _lc
                for _ in range(3):
                    if not _lc.is_live_traffic_busy():
                        break
                    await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            try:
                await flush_master_index_if_dirty(client, force=False)
                await save_nextgen_brain_to_telegram(client)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            from nexichat.modules.clones.clone import USER_CLONES
            synced_via_owner = await sync_using_owner_userbot(USER_CLONES)
            if not synced_via_owner:
                from nexichat.database.chatbot import _replies_cache
                if len(_replies_cache) < 25:
                    await restore_from_telegram_master_index(client)
                await sync_database_from_telegram(client)
        except asyncio.CancelledError:
            try:
                await flush_master_index_if_dirty(client, force=True)
            except Exception:
                logger.debug("shutdown flush_master_index_if_dirty error", exc_info=True)
            try:
                await save_nextgen_brain_to_telegram(client, force=True)
            except Exception:
                logger.debug("shutdown save_nextgen_brain_to_telegram error", exc_info=True)
            break
        except Exception as e:
            logger.debug(f"Periodic Telegram DB sync cycle encountered note: {e}")

from nexichat.database.tg_transcript_codec import (
    _DM_FILLER_SUMMARY_RE as _DM_FILLER_SUMMARY_RE,
    _strip_header_md as _strip_header_md,
    build_smart_dm_summary as build_smart_dm_summary,
)

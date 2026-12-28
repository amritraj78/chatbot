"""Proactive Human Follow-Ups (Smart Check-ins).

Detects upcoming personal milestones mentioned in private DMs (exams, interviews,
viva, matches, trips, birthdays, results, presentations), schedules a natural
Hinglish follow-up check-in in SQLite, and delivers at most 1 check-in per user
every 24 hours (strictly DM-only, opt-in/toggleable via /checkin on|off|status).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

_IST_CHECKIN_TZ = timezone(timedelta(hours=5, minutes=30))

logger = logging.getLogger(__name__)

CHECKIN_COOLDOWN_SECONDS = 24 * 3600.0

_TIME_OFFSETS: tuple[tuple[re.Pattern[str], float, str], ...] = (
    (re.compile(r"\b(?:parso|day\s+after\s+tomorrow)\b", re.IGNORECASE), 44 * 3600.0, "parso"),
    (re.compile(r"\b(?:kal|tomorrow|tmrw|tmr)\b", re.IGNORECASE), 20 * 3600.0, "kal"),
    (re.compile(r"\b(?:next\s+week|agle\s+hafte)\b", re.IGNORECASE), 7 * 86400.0, "next_week"),
    (re.compile(r"\b(?:aaj\s+sha?am|tonight|this\s+evening|aaj\s+raat)\b", re.IGNORECASE), 6 * 3600.0, "aaj_shaam"),
    (re.compile(r"\b(?:aaj|today)\b", re.IGNORECASE), 8 * 3600.0, "aaj"),
)

_EVENT_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "exam",
        re.compile(r"\b(?:exam|paper|jee|neet|nios|board|test|mock\s+test|viva|practical)\b", re.IGNORECASE),
        "oye {name}, tera exam/paper kaisa gaya aaj? sab badiya raha na?",
    ),
    (
        "interview",
        re.compile(r"\b(?:interview|placement|hr\s+round|job\s+interview|audition)\b", re.IGNORECASE),
        "hey {name}, aaj ka interview kaisa raha? fingers crossed!",
    ),
    (
        "result",
        re.compile(r"\b(?:result|marks|scorecard|rank|merit\s+list)\b", re.IGNORECASE),
        "oye {name}, result aaya kya? kaisa raha bata jaldi!",
    ),
    (
        "match",
        re.compile(r"\b(?:match|tournament|cricket\s+match|football\s+match|bgmi\s+custom)\b", re.IGNORECASE),
        "aur {name}, match kaisa raha aaj? jeete ya nahi?",
    ),
    (
        "trip",
        re.compile(r"\b(?:trip|travel|train|flight|tour|ghumne|manali|goa|shimla)\b", re.IGNORECASE),
        "hey {name}, pahunch gaye kya safely? trip kaisa chal raha hai?",
    ),
    (
        "birthday",
        re.compile(r"\b(?:birthday|bday|janamdin)\b", re.IGNORECASE),
        "happy birthday {name}! aaj kya special plan hai party ka?",
    ),
    (
        "presentation",
        re.compile(r"\b(?:presentation|seminar|project\s+submission|demo\s+day)\b", re.IGNORECASE),
        "hey {name}, presentation/project kaisa gaya aaj?",
    ),
)

_FUTURE_INTENT_RE = re.compile(
    r"\b(?:mera|meri|mere|my|hai|hoga|hogi|going\s+to|gonna|have\s+a|got\s+a|dene\s+ja|ja\s+raha|ja\s+rahi|aane\s+wala)\b",
    re.IGNORECASE,
)
_PAST_OR_CANCEL_RE = re.compile(
    r"(?:\b(?:tha|thi|gaya|gayi|gaye|ho\s+chuka|ho\s+chuki|ho\s+gaya|ho\s+gayi|khatam|"
    r"cancel(?:led|ed)?|postponed|was|were|did|finished|already\s+(?:over|done)|"
    r"(?:is|was|got)\s+(?:over|done)|completed|yesterday)\b|"
    r"\b(?:gaye|aaye|rahe|kar\s+rahe|bol\s+rahe|ja\s+rahe)\s+the\b)",
    re.IGNORECASE,
)


def extract_followup_event(text: str, *, now_ts: float | None = None) -> dict[str, Any] | None:
    """Detect if a DM message mentions an upcoming personal milestone worth checking in on."""
    clean = " ".join((text or "").split()).strip()
    if len(clean) < 10:
        return None
    if _PAST_OR_CANCEL_RE.search(clean):
        return None
    if not _FUTURE_INTENT_RE.search(clean):
        return None

    offset_s = 0.0
    time_label = ""
    for pat, secs, lbl in _TIME_OFFSETS:
        if pat.search(clean):
            offset_s = secs
            time_label = lbl
            break
    if offset_s <= 0:
        return None

    for ev_type, pat, template in _EVENT_RULES:
        if pat.search(clean):
            base_now = now_ts if now_ts is not None else time.time()
            return {
                "event_type": ev_type,
                "time_label": time_label,
                "due_ts": base_now + offset_s,
                "event_text": clean[:180],
                "template": template,
            }
    return None


def format_checkin_message(event_type: str, user_name: str = "Friend") -> str:
    """Build a short, natural Hinglish follow-up check-in message."""
    _name_tokens = (user_name or "").strip().split()
    clean_name = (_name_tokens[0] if _name_tokens else "yaar")[:20]
    for ev_type, _, template in _EVENT_RULES:
        if ev_type == event_type:
            return template.format(name=clean_name)
    return f"hey {clean_name}, kal jo plan tha wo kaisa raha?"


def schedule_proactive_checkin_from_dm(
    user_id: int,
    text: str,
    *,
    user_name: str = "Friend",
    bot_id: int = 0,
    now_ts: float | None = None,
) -> dict[str, Any] | None:
    """Extract and persist a DM follow-up check-in if user has check-ins enabled."""
    if not user_id or not text:
        return None
    ev = extract_followup_event(text, now_ts=now_ts)
    if not ev:
        return None

    from nexichat.database.cold_store import (
        get_checkin_pref,
        schedule_proactive_checkin_row,
    )

    pref = get_checkin_pref(int(user_id), bot_id=int(bot_id or 0))
    if not pref.get("enabled", True):
        return None

    saved = schedule_proactive_checkin_row(
        user_id=int(user_id),
        bot_id=int(bot_id or 0),
        user_name=user_name or "Friend",
        event_type=ev["event_type"],
        event_text=ev["event_text"],
        due_ts=float(ev["due_ts"]),
        created_ts=float(now_ts if now_ts is not None else time.time()),
    )
    if not saved:
        return None
    return ev


def is_ist_checkin_quiet_hours(now_ts: float | None = None) -> bool:
    """Return True during late-night IST quiet hours (23:30-07:00 IST) so proactive check-ins wait for morning (R3-4)."""
    ts = float(now_ts if now_ts is not None else time.time())
    dt = datetime.fromtimestamp(ts, tz=_IST_CHECKIN_TZ)
    mins = dt.hour * 60 + dt.minute
    return mins >= (23 * 60 + 30) or mins < (7 * 60)


async def run_due_proactive_checkins(
    client: Any,
    *,
    bot_id: int = 0,
    now_ts: float | None = None,
    max_per_tick: int = 5,
    respect_quiet_hours: bool = False,
) -> int:
    """Deliver due DM check-ins with strict 24-hour anti-spam cooldown per user."""
    if not client:
        return 0
    from nexichat.database.cold_store import (
        fetch_due_proactive_checkins,
        get_checkin_pref,
        mark_proactive_checkin_sent,
    )
    from nexichat.utils.tg_compat import is_userbot_me, safe_send_message

    me_obj = getattr(client, "me", None)
    eff_bid = int(bot_id or getattr(me_obj, "id", 0) or 0)
    if me_obj is not None and is_userbot_me(me_obj) and eff_bid:
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            paused, _reason, _rem = userbot_shield.is_paused(eff_bid)
            if paused:
                logger.debug(f"Skipping proactive check-ins for shield-paused Userbot {eff_bid}")
                return 0
        except Exception:
            pass

    now = float(now_ts if now_ts is not None else time.time())
    if respect_quiet_hours and is_ist_checkin_quiet_hours(now):
        return 0
    eff_limit = max(1, int(max_per_tick))
    due_rows = await asyncio.wait_for(
        asyncio.to_thread(fetch_due_proactive_checkins, now_ts=now, bot_id=int(bot_id or 0), limit=max(eff_limit * 5, 25)),
        timeout=8.0,
    )
    sent_count = 0

    for row in due_rows:
        if sent_count >= eff_limit:
            break
        row_id = int(row["id"])
        uid = int(row["user_id"])
        try:
            from nexichat.ai.stop_forget_guard import is_user_stop_cooldown_active
            if is_user_stop_cooldown_active(eff_bid, uid, uid) or (
                eff_bid != int(bot_id or 0) and is_user_stop_cooldown_active(int(bot_id or 0), uid, uid)
            ):
                continue
        except Exception:
            pass
        pref = await asyncio.wait_for(asyncio.to_thread(get_checkin_pref, uid, bot_id=int(bot_id or 0)), timeout=6.0)
        if not pref.get("enabled", True):
            try:
                await asyncio.wait_for(asyncio.to_thread(mark_proactive_checkin_sent, row_id, uid, sent_ts=0.0, bot_id=int(bot_id or 0)), timeout=6.0)
            except Exception:
                pass
            continue
        last_sent = float(pref.get("last_sent_ts") or 0.0)
        if last_sent > 0 and (now - last_sent) < CHECKIN_COOLDOWN_SECONDS:
            continue

        msg_text = format_checkin_message(str(row.get("event_type") or ""), str(row.get("user_name") or "yaar"))
        try:
            sent_msg = await asyncio.wait_for(
                safe_send_message(client, uid, msg_text, silent_errors=True),
                timeout=10.0,
            )
            if sent_msg is not None:
                await asyncio.wait_for(asyncio.to_thread(mark_proactive_checkin_sent, row_id, uid, sent_ts=now, bot_id=int(bot_id or 0)), timeout=6.0)
                sent_count += 1
            else:
                # Avoid retrying unreachable/blocked DM forever
                await asyncio.wait_for(asyncio.to_thread(mark_proactive_checkin_sent, row_id, uid, sent_ts=0.0, bot_id=int(bot_id or 0)), timeout=6.0)
        except asyncio.TimeoutError:
            logger.debug(f"Proactive check-in timed out for {uid}; leaving queued for retry.")
        except Exception as e:
            logger.debug(f"Proactive check-in delivery notice for {uid}: {e}")
            try:
                await asyncio.wait_for(asyncio.to_thread(mark_proactive_checkin_sent, row_id, uid, sent_ts=0.0, bot_id=int(bot_id or 0)), timeout=6.0)
            except Exception:
                pass

    return sent_count


async def proactive_checkin_loop(client: Any, *, interval_seconds: int = 900) -> None:
    """Lightweight background loop checking due DM follow-ups every 15 minutes."""
    while True:
        try:
            await asyncio.sleep(max(60, int(interval_seconds)))
            me = getattr(client, "me", None)
            bot_id = int(getattr(me, "id", 0) or 0)
            await run_due_proactive_checkins(client, bot_id=bot_id, respect_quiet_hours=True)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.debug(f"Proactive check-in loop notice: {e}")

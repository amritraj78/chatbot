"""Layer 1 Short-Term & Synchronized Conversation History Helpers (Part 7)."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

def _safe_short_term_window(default: int = 30) -> int:
    try:
        return max(10, int(float(os.getenv("SHORT_TERM_MEMORY_WINDOW", str(default)) or default)))
    except (TypeError, ValueError, OverflowError):
        return default


DEFAULT_SHORT_TERM_WINDOW = _safe_short_term_window(30)


def get_app_timezone() -> timezone:
    """Return configured application timezone (default Asia/Kolkata)."""
    tz_name = (os.getenv("APP_TIMEZONE") or "Asia/Kolkata").strip()
    if ZoneInfo is not None:
        try:
            return ZoneInfo(tz_name)  # type: ignore[return-value]
        except Exception:
            pass
    return timezone(timedelta(hours=5, minutes=30))


def utc_and_local_day(ts: Optional[float] = None) -> Dict[str, Any]:
    """Return consistent UTC timestamp and local Asia/Kolkata day_key."""
    utc_now = datetime.fromtimestamp(float(ts), timezone.utc) if ts is not None else datetime.now(timezone.utc)
    local_dt = utc_now.astimezone(get_app_timezone())
    return {
        "utc_ts": utc_now.timestamp(),
        "utc_iso": utc_now.isoformat(),
        "day_key": local_dt.strftime("%Y-%m-%d"),
        "local_hour": local_dt.hour,
    }


def get_short_term_messages(
    history: List[Dict[str, Any]],
    *,
    window_size: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Slice Layer 1 recent messages using the configurable window (default 30)."""
    win = max(5, int(window_size if window_size is not None else DEFAULT_SHORT_TERM_WINDOW))
    return list((history or [])[-win:])


def filter_duplicate_turns(turns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Deduplicate adjacent identical role+text records cleanly."""
    out: List[Dict[str, Any]] = []
    seen_sig = ""
    for t in turns or []:
        if not isinstance(t, dict):
            continue
        txt = " ".join(str(t.get("text") or "").split())
        if not txt:
            continue
        sig = f"{t.get('role', 'user')}:{txt.lower()}"
        if sig == seen_sig:
            continue
        seen_sig = sig
        out.append(t)
    return out

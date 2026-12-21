"""AI Anti-Scam, Fake-Job & Toxic Raid Shield.

Multi-signal detector for Telegram groups that catches:
1. Crypto / USDT / Airdrop / Investment / Double-money scams
2. Fake Part-Time Job / Telegram Task / WhatsApp HR earning scams
3. Phishing / Fake Telegram Premium / OTP theft links
4. Toxic raid / coordinated spam floods

Includes progressive 3-strike Auto-Warn -> Auto-Mute tracking per (chat_id, user_id).
"""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from typing import Any, Dict, Tuple

_SCAM_CATEGORIES: Dict[str, Tuple[Tuple[re.Pattern, int], ...]] = {
    "crypto_scam": (
        (re.compile(r"\b(?:free\s+usdt|claim\s+airdrop|airdrop\s+live|connect\s+wallet)\b", re.I), 4),
        (re.compile(r"\b(?:double\s+your\s+(?:btc|usdt|crypto|money)|guaranteed\s+profit|100%\s+(?:profit|return|sure))\b", re.I), 4),
        (re.compile(r"\b(?:crypto\s+signal|binance\s+signal|forex\s+signal|investment\s+plan|daily\s+roi)\b", re.I), 3),
        (re.compile(r"\b(?:dm\s+(?:me\s+)?for\s+(?:profit|earning|investment|trading)|invest\s+\d+\s*(?:get|earn)\s+\d+)\b", re.I), 4),
        (re.compile(r"\b(?:usdt|trc20|erc20|seed\s+phrase|recovery\s+phrase|trust\s+wallet)\b", re.I), 2),
    ),
    "fake_job_scam": (
        (re.compile(r"\b(?:part[\s-]?time\s+job|work\s+from\s+home|online\s+earning|daily\s+payout)\b", re.I), 3),
        (re.compile(r"\b(?:earn\s+(?:rs\.?|₹|\$)?\s*\d{3,6}\s*(?:daily|per\s+day|weekly)|daily\s+income\s+\d+)\b", re.I), 4),
        (re.compile(r"\b(?:like\s+youtube\s+video|subscribe\s+and\s+earn|telegram\s+task|prepaid\s+task|review\s+and\s+earn)\b", re.I), 4),
        (re.compile(r"\b(?:whatsapp\s+hr|contact\s+hr|message\s+me\s+for\s+job|no\s+investment\s+required|age\s+18\+\s+earn)\b", re.I), 3),
        (re.compile(r"\b(?:colour\s+trading|color\s+trading|aviator\s+hack|prediction\s+hack|betting\s+hack)\b", re.I), 4),
    ),
    "phishing_scam": (
        (re.compile(r"\b(?:free\s+telegram\s+premium|claim\s+free\s+nitro|your\s+account\s+will\s+be\s+(?:banned|suspended))\b", re.I), 4),
        (re.compile(r"\b(?:send\s+(?:your\s+)?otp|share\s+otp|verify\s+your\s+(?:wallet|account)\s+now)\b", re.I), 4),
        (re.compile(r"\b(?:click\s+(?:here|link)\s+to\s+(?:claim|win|verify)|congratulations\s+you\s+won)\b", re.I), 3),
    ),
    "toxic_raid": (
        (re.compile(r"(?:madarchod|behenchod|bhenchod|bhosdike|chutiye|randi\s+ke|maaki\s+chut|terimaa)", re.I), 4),
        (re.compile(r"(.)\1{14,}"), 2),  # extreme character-flood raid spam
    ),
}

_CATEGORY_LABELS = {
    "crypto_scam": "Crypto / Investment Scam",
    "fake_job_scam": "Fake Job / Task Scam",
    "phishing_scam": "Phishing / OTP Scam",
    "toxic_raid": "Toxic Abuse / Raid Flood",
}

# Bounded in-memory strike tracker: (chat_id, user_id) -> {"strikes": int, "last_ts": float}
_STRIKE_WINDOW_S = 24 * 3600.0
_MAX_STRIKE_ENTRIES = 4000
_STRIKES: OrderedDict = OrderedDict()

# Rapid-fire raid burst tracker: (chat_id, user_id) -> list of timestamps
_BURST_TRACKER: OrderedDict = OrderedDict()
_BURST_WINDOW_S = 8.0
_BURST_THRESHOLD = 6


def analyze_scam_or_raid(
    text: str,
    *,
    chat_id: int = 0,
    user_id: int = 0,
    now_ts: float | None = None,
) -> Dict[str, Any]:
    """Analyze a group message for scams, fake jobs, phishing, or rapid toxic raid bursts."""
    now = now_ts if now_ts is not None else time.time()
    clean = (text or "").strip()

    # 1. Rapid-fire flood / raid burst detection (6+ messages in 8s by same user in same group)
    if chat_id and user_id:
        key = (int(chat_id), int(user_id))
        ts_list = [t for t in _BURST_TRACKER.get(key, []) if (now - t) <= _BURST_WINDOW_S]
        ts_list.append(now)
        _BURST_TRACKER[key] = ts_list[-12:]
        _BURST_TRACKER.move_to_end(key)
        while len(_BURST_TRACKER) > _MAX_STRIKE_ENTRIES:
            _BURST_TRACKER.popitem(last=False)
        if len(ts_list) >= _BURST_THRESHOLD:
            return {
                "flagged": True,
                "category": "toxic_raid",
                "label": _CATEGORY_LABELS["toxic_raid"],
                "score": 5,
                "reason": "rapid_raid_flood",
            }

    if len(clean) < 5:
        return {"flagged": False, "category": "", "label": "", "score": 0}

    best_cat = ""
    best_score = 0
    for cat, rules in _SCAM_CATEGORIES.items():
        score = 0
        for pat, weight in rules:
            if pat.search(clean):
                score += weight
        if score > best_score:
            best_score = score
            best_cat = cat

    # Threshold >= 4 catches high-confidence scams/slurs while avoiding false positives on normal chat
    if best_score >= 4:
        return {
            "flagged": True,
            "category": best_cat,
            "label": _CATEGORY_LABELS.get(best_cat, "Scam / Spam"),
            "score": best_score,
            "reason": best_cat,
        }
    return {"flagged": False, "category": "", "label": "", "score": best_score}


def record_scam_strike(chat_id: int, user_id: int, *, max_strikes: int = 3, now_ts: float | None = None) -> Tuple[int, bool]:
    """Increment progressive strike count for (chat_id, user_id). Returns (strikes, should_mute)."""
    now = now_ts if now_ts is not None else time.time()
    key = (int(chat_id), int(user_id))
    rec = _STRIKES.get(key)
    if rec and (now - float(rec.get("last_ts", 0.0))) <= _STRIKE_WINDOW_S:
        strikes = int(rec.get("strikes", 0)) + 1
    else:
        strikes = 1
    _STRIKES[key] = {"strikes": strikes, "last_ts": now}
    _STRIKES.move_to_end(key)
    while len(_STRIKES) > _MAX_STRIKE_ENTRIES:
        _STRIKES.popitem(last=False)
    should_mute = strikes >= max(1, int(max_strikes))
    if should_mute:
        # Reset after mute so user gets a clean slate after mute expires
        _STRIKES.pop(key, None)
    return strikes, should_mute


def clear_scam_strikes(chat_id: int, user_id: int) -> None:
    _STRIKES.pop((int(chat_id), int(user_id)), None)

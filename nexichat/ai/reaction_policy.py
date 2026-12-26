"""Configurable Contextual Telegram Reaction Policy & Allowlist (Master V2 Part 5)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterable, Any, Dict, FrozenSet, Optional, Set

SUPPORTED_TELEGRAM_REACTIONS: FrozenSet[str] = frozenset({"😂", "🎉", "🙌", "😮", "🤔", "👍", "🔥"})

SENSITIVE_SITUATIONS: FrozenSet[str] = frozenset({
    "serious_discussion", "problem_discussion", "emotional_support", "urgent_request",
})
SENSITIVE_EMOTIONS: FrozenSet[str] = frozenset({
    "sad", "angry", "frustrated", "worried", "disappointed", "embarrassed",
})
BLOCKED_COMFORTS: FrozenSet[str] = frozenset({
    "cautious", "uncomfortable", "boundary_requested", "topic_change_requested",
})


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    low = raw.strip().lower()
    if low in ("1", "true", "yes", "on"):
        return True
    if low in ("0", "false", "no", "off"):
        return False
    return default


def _env_float(name: str, default: float, lo: float, hi: float) -> float:
    import math
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        v = float(raw.strip())
        if not math.isfinite(v):
            return default
        return max(lo, min(hi, v))
    except (TypeError, ValueError, OverflowError):
        return default


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    import math
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        fv = float(raw.strip())
        if not math.isfinite(fv):
            return default
        v = int(fv)
        return max(lo, min(hi, v))
    except (TypeError, ValueError, OverflowError):
        return default


@dataclass
class ReactionPolicy:
    """Configurable guardrails controlling reaction frequency, cooldown, and eligibility."""

    enabled: bool = True
    max_per_turn: int = 1
    max_per_user_window: int = 3
    window_seconds: float = 300.0
    cooldown_seconds: float = 45.0
    min_confidence: float = 0.70

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "max_per_turn": self.max_per_turn,
            "max_per_user_window": self.max_per_user_window,
            "window_seconds": self.window_seconds,
            "cooldown_seconds": self.cooldown_seconds,
            "min_confidence": self.min_confidence,
        }


def load_reaction_policy(overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build active reaction policy from environment defaults merged with optional overrides."""
    base = ReactionPolicy(
        enabled=_env_bool("REACTIONS_ENABLED", True),
        max_per_turn=_env_int("REACTIONS_MAX_PER_TURN", 1, 0, 3),
        max_per_user_window=_env_int("REACTIONS_MAX_PER_WINDOW", 3, 0, 20),
        window_seconds=_env_float("REACTIONS_WINDOW_SECONDS", 300.0, 10.0, 3600.0),
        cooldown_seconds=_env_float("REACTIONS_COOLDOWN_SECONDS", 45.0, 0.0, 600.0),
        min_confidence=_env_float("REACTIONS_MIN_CONFIDENCE", 0.70, 0.0, 1.0),
    ).to_dict()
    if isinstance(overrides, dict):
        base.update(overrides)
    return base


BLOCKED_ROMANTIC_REACTIONS: FrozenSet[str] = frozenset({
    "❤️", "❤", "♥️", "♥", "❤️‍🔥", "❤️‍🩹", "💔", "💘", "💝", "💖", "💗", "💓",
    "💞", "💕", "💟", "❣️", "❣", "🩷", "🧡", "💛", "💚", "💙", "🩵", "💜",
    "🤎", "🖤", "🩶", "🤍", "😍", "🥰", "😘", "😚", "😙", "😗", "💋", "💑",
    "💏", "🫶", "🌹", "🫦",
})


def _normalize_emoji_base(emoji: str) -> str:
    """Strip Unicode variation selectors (FE0E/FE0F), ZWJ, and Fitzpatrick skin-tone modifiers (R5-A)."""
    import unicodedata
    s = unicodedata.normalize("NFC", str(emoji or "").strip())
    out_chars = []
    for ch in s:
        cp = ord(ch)
        if cp in (0xFE0E, 0xFE0F, 0x200D) or (0x1F3FB <= cp <= 0x1F3FF):
            continue
        out_chars.append(ch)
    return "".join(out_chars)


_BLOCKED_ROMANTIC_BASES: FrozenSet[str] = frozenset(
    _normalize_emoji_base(x) for x in BLOCKED_ROMANTIC_REACTIONS if _normalize_emoji_base(x)
)


def is_blocked_romantic_reaction(emoji: str) -> bool:
    s = str(emoji or "").strip()
    if not s:
        return True
    if s in BLOCKED_ROMANTIC_REACTIONS:
        return True
    base = _normalize_emoji_base(s)
    return not base or base in _BLOCKED_ROMANTIC_BASES


def filter_platonic_reactions(emojis: Iterable[str]) -> list:
    """Return ordered list of emojis with all romantic/heart/broken-heart variants hard-blocked (R5-A)."""
    out = []
    seen = set()
    for e in emojis:
        s = str(e).strip()
        if not s or is_blocked_romantic_reaction(s) or s in seen:
            continue
        seen.add(s)
        out.append(s)
    return out


def _strip_blocked_romantic(emojis: Iterable[str]) -> FrozenSet[str]:
    cleaned = frozenset(
        str(e).strip()
        for e in emojis
        if str(e).strip() and not is_blocked_romantic_reaction(str(e).strip())
    )
    return cleaned


def get_allowed_reactions(allowlist: Optional[Set[str]] = None) -> FrozenSet[str]:
    """Return the active allowlist of permitted Telegram reaction emojis (strictly platonic lock)."""
    if allowlist is not None:
        return _strip_blocked_romantic(allowlist)
    env_raw = os.getenv("REACTIONS_ALLOWLIST", "").strip()
    if env_raw:
        parsed = _strip_blocked_romantic(env_raw.split(","))
        if parsed:
            return parsed
    return _strip_blocked_romantic(SUPPORTED_TELEGRAM_REACTIONS)


def validate_reaction_env() -> list:
    """Validate reaction environment variables at startup (A37). Returns list of warning strings."""
    warnings: list = []
    raw_prob = (os.getenv("REACTION_BASE_PROBABILITY") or "").strip()
    if raw_prob:
        try:
            v = float(raw_prob)
            if not (0.0 <= v <= 1.0):
                warnings.append(f"REACTION_BASE_PROBABILITY={raw_prob} out of [0.0, 1.0]; clamped at runtime")
        except ValueError:
            warnings.append(f"REACTION_BASE_PROBABILITY={raw_prob!r} is not a valid float")
    for env_name, lo, hi in (
        ("REACTION_MAX_PER_WINDOW", 1, 100),
        ("REACTION_WINDOW_SECONDS", 10, 86400),
    ):
        raw_v = (os.getenv(env_name) or "").strip()
        if raw_v:
            try:
                iv = int(raw_v)
                if not (lo <= iv <= hi):
                    warnings.append(f"{env_name}={raw_v} out of [{lo}, {hi}]; clamped at runtime")
            except ValueError:
                warnings.append(f"{env_name}={raw_v!r} is not a valid integer")
    return warnings

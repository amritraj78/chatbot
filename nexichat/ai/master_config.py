"""Centralized, Startup-Validated Configuration for the NexiChat AI & Batching Engine (Part 20)."""

from __future__ import annotations

import math
import os
from typing import Any, Dict


def _cfg_int(name: str, default: int, *, low: int, high: int) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(str(raw).strip())
        if not math.isfinite(val):
            return default
        return max(low, min(high, int(val)))
    except (TypeError, ValueError, OverflowError):
        return default


def _cfg_float(name: str, default: float, *, low: float, high: float) -> float:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(str(raw).strip())
        if not math.isfinite(val):
            return default
        return max(low, min(high, val))
    except (TypeError, ValueError, OverflowError):
        return default


def _cfg_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    low = str(raw).strip().lower()
    if low in ("1", "true", "yes", "on"):
        return True
    if low in ("0", "false", "no", "off"):
        return False
    return default


def get_master_config() -> Dict[str, Any]:
    """Build the validated centralized configuration dictionary from environment overrides."""
    debounce_s = _cfg_float("DEBOUNCE_SECONDS", 2.0, low=0.0, high=30.0)
    max_wait_s = _cfg_float("MAX_BATCH_WAIT_SECONDS", 6.0, low=max(debounce_s, 0.5), high=60.0)
    return {
        "timezone": (os.getenv("APP_TIMEZONE") or "Asia/Kolkata").strip() or "Asia/Kolkata",
        "memory": {
            "rolling_days": _cfg_int("MEMORY_ROLLING_DAYS", 14, low=1, high=90),
            "recent_message_limit": _cfg_int("SHORT_TERM_MEMORY_WINDOW", 30, low=10, high=200),
            "daily_summaries": _cfg_bool("MEMORY_DAILY_SUMMARIES", True),
            "long_term_memory": _cfg_bool("MEMORY_LONG_TERM_ENABLED", True),
        },
        "message_batching": {
            "enabled": _cfg_bool("MESSAGE_BATCHING_ENABLED", True),
            "debounce_seconds": debounce_s,
            "max_batch_wait_seconds": max_wait_s,
            "max_batch_messages": _cfg_int("MAX_BATCH_MESSAGES", 12, low=1, high=50),
            "regeneration_limit": _cfg_int("BATCH_REGENERATION_LIMIT", 2, low=0, high=5),
            "persist_pending": _cfg_bool("BATCH_PERSIST_PENDING", True),
        },
        "reply_generation": {
            "adaptive_length": _cfg_bool("ADAPTIVE_REPLY_LENGTH", True),
            "allow_semantic_splitting": _cfg_bool("ALLOW_SEMANTIC_SPLITTING", True),
            "max_response_chunks": _cfg_int("MAX_RESPONSE_CHUNKS", 3, low=1, high=4),
        },
        "ai": {
            "provider": (os.getenv("AI_PRIMARY_PROVIDER") or "auto").strip().lower() or "auto",
            "offline_fallback": _cfg_bool("AI_OFFLINE_FALLBACK", True),
            "timeout_seconds": _cfg_float("AI_TIMEOUT_SECONDS", 30.0, low=3.0, high=120.0),
            "max_retries": _cfg_int("AI_MAX_RETRIES", 2, low=0, high=5),
        },
        "database": {
            "mongodb_enabled": bool((os.getenv("MONGO_URL") or "").strip()),
            "sqlite_enabled": _cfg_bool("SQLITE_ENABLED", True),
        },
    }


def validate_master_config(cfg: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Validate configuration invariants at startup and return a diagnostic summary."""
    conf = cfg if isinstance(cfg, dict) else get_master_config()
    issues = []

    mem = conf.get("memory") or {}
    if int(mem.get("rolling_days", 0)) < 1:
        issues.append("memory.rolling_days must be >= 1")
    if int(mem.get("recent_message_limit", 0)) < 10:
        issues.append("memory.recent_message_limit must be >= 10")

    mb = conf.get("message_batching") or {}
    if float(mb.get("max_batch_wait_seconds", 0.0)) < float(mb.get("debounce_seconds", 0.0)):
        issues.append("message_batching.max_batch_wait_seconds < debounce_seconds")
    if int(mb.get("max_batch_messages", 0)) < 1:
        issues.append("message_batching.max_batch_messages must be >= 1")

    rg = conf.get("reply_generation") or {}
    if not (1 <= int(rg.get("max_response_chunks", 3)) <= 4):
        issues.append("reply_generation.max_response_chunks must be between 1 and 4")

    ai = conf.get("ai") or {}
    if float(ai.get("timeout_seconds", 0.0)) <= 0.0:
        issues.append("ai.timeout_seconds must be > 0")

    return {"valid": len(issues) == 0, "issues": issues, "config": conf}

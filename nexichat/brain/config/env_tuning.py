"""NexiCore v4.0 Config Micro-Module — Clamped Koyeb Env-Var Readers."""

from __future__ import annotations

import os


def _env_float(name: str, default: float, *, low: float, high: float) -> float:
    """Safely read a numeric tuning override from Koyeb Env Vars without ever crashing on bad input."""
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(low, min(high, float(str(raw).strip())))
    except Exception:
        return default


def _env_int(name: str, default: int, *, low: int, high: int) -> int:
    """Safely read an integer tuning override from Koyeb Env Vars without ever crashing on bad input."""
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(low, min(high, int(float(str(raw).strip()))))
    except Exception:
        return default

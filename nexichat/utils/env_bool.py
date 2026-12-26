"""Dependency-free strict boolean parsers for env vars (T4-17) and stored DB settings (T4-19)."""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

logger = logging.getLogger(__name__)

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_FALSY = frozenset({"", "0", "false", "no", "off"})


def is_env_true(name: str, default: bool = False) -> bool:
    """Strictly parse a boolean env var without importing config or loading .env (T4-17)."""
    raw = os.getenv(name)
    if raw is None:
        return bool(default)
    low = str(raw).strip().lower()
    if low in _TRUTHY:
        return True
    if low in _FALSY:
        return False
    logger.warning("Unrecognized boolean env %s=%r; falling back to default=%s", name, raw, default)
    return bool(default)


def parse_stored_bool(val: Any, *, default: Optional[bool] = False) -> Optional[bool]:
    """Strictly parse a DB-stored boolean value so 'false'/'0'/'off' never evaluate True (T4-19)."""
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in _TRUTHY:
            return True
        if low in _FALSY:
            return False
        return default
    return bool(val)

"""Central Configurable Feature Flags for V3-V7 Intelligence & Safe Rollout."""

from __future__ import annotations

import contextlib
import logging
import os
import threading
from typing import Dict, Iterator

_FLAGS_LOCK = threading.Lock()

_DEFAULT_BOOL_FLAGS: Dict[str, tuple[str, bool]] = {
    "strict_realistic_human_girl": ("ANSHIKA_STRICT_REALISTIC_HUMAN_GIRL", True),
    "allow_typo_quirks": ("ANSHIKA_ALLOW_TYPO_QUIRKS", True),
    "allow_bubble_split": ("ANSHIKA_ALLOW_BUBBLE_SPLIT", True),
    "pragmatics_and_subtext": ("ANSHIKA_PRAGMATICS_ENABLED", True),
    "multi_topic_coverage": ("ANSHIKA_MULTI_TOPIC_COVERAGE", True),
    "curiosity_budget_enabled": ("ANSHIKA_CURIOSITY_BUDGET", True),
    "phrase_aging_enabled": ("ANSHIKA_PHRASE_AGING", True),
    "group_turn_awareness": ("ANSHIKA_GROUP_TURN_AWARENESS", True),
    "memory_freshness_validation": ("ANSHIKA_MEMORY_FRESHNESS", True),
    "style_drift_guard": ("ANSHIKA_STYLE_DRIFT_GUARD", True),
    "completeness_validation": ("ANSHIKA_COMPLETENESS_VALIDATION", True),
    "candidate_ranking": ("ANSHIKA_CANDIDATE_RANKING", True),
    "conversation_initiative": ("ANSHIKA_CONVERSATION_INITIATIVE", False),
}

_RUNTIME_OVERRIDES: Dict[str, bool] = {}


def _env_bool(env_name: str, default_val: bool) -> bool:
    raw = os.getenv(env_name)
    if raw is None or not raw.strip():
        return default_val
    low = raw.strip().lower()
    if low in ("1", "true", "yes", "on"):
        return True
    if low in ("0", "false", "no", "off"):
        return False
    logging.getLogger(__name__).warning(
        "Unrecognized boolean env %s=%r; falling back to default=%s (S3-23)", env_name, raw, default_val
    )
    return default_val


def get_feature_flags() -> Dict[str, bool]:
    """Return current effective V3-V7 feature flags (env defaults + runtime overrides)."""
    with _FLAGS_LOCK:
        out = {k: _env_bool(env_key, dflt) for k, (env_key, dflt) in _DEFAULT_BOOL_FLAGS.items()}
        out.update(_RUNTIME_OVERRIDES)
        return out


def is_feature_enabled(name: str, default: bool = True) -> bool:
    """Check whether a named capability flag is currently enabled."""
    key = str(name or "").strip().lower()
    with _FLAGS_LOCK:
        if key in _RUNTIME_OVERRIDES:
            return bool(_RUNTIME_OVERRIDES[key])
        if key in _DEFAULT_BOOL_FLAGS:
            env_key, dflt = _DEFAULT_BOOL_FLAGS[key]
            return _env_bool(env_key, dflt)
        logging.getLogger(__name__).warning("Unknown feature flag %r; failing closed to False (S3-23)", key)
        return False


def set_feature_flag(name: str, enabled: bool) -> bool:
    """Set a runtime feature flag override safely and return previous value."""
    key = str(name or "").strip().lower()
    prev = is_feature_enabled(key)
    with _FLAGS_LOCK:
        _RUNTIME_OVERRIDES[key] = bool(enabled)
    return prev


def reset_feature_flags(name: str | None = None) -> None:
    """Clear all runtime overrides or a single named flag."""
    with _FLAGS_LOCK:
        if name is None:
            _RUNTIME_OVERRIDES.clear()
        else:
            _RUNTIME_OVERRIDES.pop(str(name).strip().lower(), None)


@contextlib.contextmanager
def feature_flag_override(**overrides: bool) -> Iterator[Dict[str, bool]]:
    """Temporarily override feature flags in a scope and restore prior state cleanly."""
    prev_state: Dict[str, tuple[bool, bool]] = {}
    with _FLAGS_LOCK:
        for k, v in overrides.items():
            key = str(k).strip().lower()
            had = key in _RUNTIME_OVERRIDES
            prev_val = _RUNTIME_OVERRIDES.get(key, False)
            prev_state[key] = (had, prev_val)
            _RUNTIME_OVERRIDES[key] = bool(v)
    try:
        yield get_feature_flags()
    finally:
        with _FLAGS_LOCK:
            for key, (had, prev_val) in prev_state.items():
                if had:
                    _RUNTIME_OVERRIDES[key] = prev_val
                else:
                    _RUNTIME_OVERRIDES.pop(key, None)

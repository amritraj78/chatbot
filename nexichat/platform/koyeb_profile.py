"""Single canonical Koyeb Free-Tier (0.1 vCPU / 512 MB RAM) lifetime resource profile.

Centralizes tuning knobs that were previously hardcoded across keepalive.py,
cold_store.py, __init__.py, __main__.py, and mplugin/chat/chatbot.py so idle CPU
stays near 0% and RSS memory stays safely below Koyeb's 512 MB OOM limit.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, Tuple


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, *, low: int, high: int) -> int:
    try:
        val = int((os.getenv(name) or str(default)).strip())
        return max(low, min(high, val))
    except (TypeError, ValueError):
        return default


def is_free_tier_mode() -> bool:
    """True on Koyeb/Render/Fly free tiers or when FREE_TIER_MODE is enabled (default True)."""
    explicit = os.getenv("FREE_TIER_MODE")
    if explicit is not None and explicit.strip():
        return _env_bool("FREE_TIER_MODE", True)
    # Default True for lifetime free-tier safety unless explicitly opted out via FREE_TIER_MODE=0
    return True


@dataclass(frozen=True)
class KoyebFreeTierProfile:
    """Immutable resource budget for lifetime free-tier hosting."""

    free_tier: bool
    web_threads: int
    sqlite_cache_size_kb: int
    sqlite_mmap_size: int
    mongo_max_pool_size: int
    mongo_max_idle_ms: int
    gc_thresholds: Tuple[int, int, int]
    ram_yield_mb: float
    ram_soft_trim_mb: float
    userbot_catchup_pending_s: int
    userbot_catchup_idle_s: int
    userbot_catchup_dialog_limit: int
    userbot_catchup_max_chats: int
    userbot_catchup_delay_s: float
    graph_flush_base_s: int
    graph_flush_idle_max_s: int

    def to_dict(self) -> Dict[str, object]:
        return {
            "free_tier": self.free_tier,
            "web_threads": self.web_threads,
            "sqlite_cache_size_kb": self.sqlite_cache_size_kb,
            "sqlite_mmap_size": self.sqlite_mmap_size,
            "mongo_max_pool_size": self.mongo_max_pool_size,
            "gc_thresholds": list(self.gc_thresholds),
            "ram_yield_mb": self.ram_yield_mb,
            "ram_soft_trim_mb": self.ram_soft_trim_mb,
            "userbot_catchup_pending_s": self.userbot_catchup_pending_s,
            "userbot_catchup_idle_s": self.userbot_catchup_idle_s,
            "userbot_catchup_dialog_limit": self.userbot_catchup_dialog_limit,
            "userbot_catchup_max_chats": self.userbot_catchup_max_chats,
            "graph_flush_base_s": self.graph_flush_base_s,
            "graph_flush_idle_max_s": self.graph_flush_idle_max_s,
        }


def get_active_profile() -> KoyebFreeTierProfile:
    """Build active resource profile from environment with safe Koyeb free-tier caps."""
    ft = is_free_tier_mode()
    return KoyebFreeTierProfile(
        free_tier=ft,
        web_threads=_env_int("WEB_THREADS", 2 if ft else 4, low=1, high=8),
        sqlite_cache_size_kb=_env_int("SQLITE_CACHE_KB", 2000 if ft else 4000, low=512, high=16000),
        sqlite_mmap_size=0 if ft else _env_int("SQLITE_MMAP_BYTES", 0, low=0, high=64 * 1024 * 1024),
        mongo_max_pool_size=_env_int("MONGO_MAX_POOL_SIZE", 2 if ft else 4, low=1, high=16),
        mongo_max_idle_ms=_env_int("MONGO_MAX_IDLE_MS", 30000 if ft else 45000, low=5000, high=120000),
        gc_thresholds=(500, 8, 8) if ft else (700, 10, 10),
        ram_yield_mb=float(_env_int("RAM_YIELD_MB", 340 if ft else 600, low=128, high=4096)),
        ram_soft_trim_mb=float(_env_int("RAM_SOFT_TRIM_MB", 360 if ft else 768, low=128, high=4096)),
        userbot_catchup_pending_s=_env_int("USERBOT_CATCHUP_PENDING_S", 180 if ft else 90, low=60, high=1800),
        userbot_catchup_idle_s=_env_int("USERBOT_CATCHUP_IDLE_S", 900 if ft else 600, low=120, high=3600),
        userbot_catchup_dialog_limit=_env_int("USERBOT_CATCHUP_DIALOG_LIMIT", 120 if ft else 250, low=20, high=500),
        userbot_catchup_max_chats=_env_int("USERBOT_CATCHUP_MAX_CHATS", 15 if ft else 30, low=5, high=100),
        userbot_catchup_delay_s=4.5 if ft else 3.5,
        graph_flush_base_s=_env_int("NEXI_FLUSH_INTERVAL_SECONDS", 20 if ft else 12, low=5, high=120),
        graph_flush_idle_max_s=_env_int("NEXI_FLUSH_IDLE_MAX_SECONDS", 120 if ft else 60, low=20, high=300),
    )


def get_web_threads() -> int:
    return get_active_profile().web_threads


def get_sqlite_cache_kb() -> int:
    return get_active_profile().sqlite_cache_size_kb


def get_koyeb_mongo_pool_size() -> int:
    return get_active_profile().mongo_max_pool_size


def get_gc_thresholds() -> Tuple[int, int, int]:
    return get_active_profile().gc_thresholds


def should_yield_background_job(*, rss_mb: float | None = None, live_busy: bool | None = None) -> bool:
    """Return True when background maintenance should defer to protect live replies & 512MB RAM."""
    prof = get_active_profile()
    if live_busy is None:
        try:
            from nexichat.ai.load_controller import load_controller
            live_busy = bool(load_controller.is_live_traffic_busy())
        except Exception:
            live_busy = False
    if live_busy:
        return True
    if rss_mb is None:
        try:
            from nexichat.healing.watchdog import get_process_rss_mb
            rss_mb = float(get_process_rss_mb() or 0.0)
        except Exception:
            rss_mb = 0.0
    return float(rss_mb or 0.0) >= prof.ram_yield_mb

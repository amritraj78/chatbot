"""Koyeb Free-Tier Lifetime Hosting Profile & Adaptive Resource Governor."""

from nexichat.platform.koyeb_profile import (
    KoyebFreeTierProfile,
    get_active_profile,
    get_gc_thresholds,
    get_koyeb_mongo_pool_size,
    get_sqlite_cache_kb,
    get_web_threads,
    is_free_tier_mode,
    should_yield_background_job,
)

__all__ = [
    "KoyebFreeTierProfile",
    "get_active_profile",
    "get_gc_thresholds",
    "get_koyeb_mongo_pool_size",
    "get_sqlite_cache_kb",
    "get_web_threads",
    "is_free_tier_mode",
    "should_yield_background_job",
]

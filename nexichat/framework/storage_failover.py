"""NexiCore v3.0 — Resilient Multi-Cluster MongoDB Atlas & Dual Telegram Channel/Group Failover Coordinator.

Designed for 100% free-tier lifetime hosting (e.g., Koyeb 0.1 vCPU / 512 MB RAM):
- Tier 0 (Hot): Bounded RAM caches + local SQLite WAL (sub-ms reads).
- Tier 1 (Primary Persistent): Multi-cluster MongoDB Atlas Free M0 pool (supports 1..10+ clusters via
  MONGO_URL, comma-separated MONGO_URLS, or MONGO_URL_1..MONGO_URL_15 -> up to ~5 GB free with zero
  Telegram FloodWait risk and automatic circuit-breaker failover).
- Tier 2 (Cold Cloud Mirror): Dual Telegram Channel (primary) + Telegram Group (secondary) backup
  with automatic FloodWait/error switching so snapshots never crash or stall.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class MongoClusterSlot:
    slot_id: str
    uri: str
    max_mb: float = 460.0
    used_mb: float = 0.0
    failures: int = 0
    total_reads: int = 0
    total_writes: int = 0
    open_until: float = 0.0
    last_error: str = ""

    def is_available(self, now: Optional[float] = None) -> bool:
        t = time.monotonic() if now is None else now
        return t >= self.open_until

    def has_write_capacity(self) -> bool:
        return self.used_mb < self.max_mb

    def masked_uri(self) -> str:
        if "@" in self.uri:
            tail = self.uri.split("@", 1)[1]
            return f"mongodb+srv://***@{tail[:40]}"
        return self.uri[:32]


class MongoClusterPool:
    """Manages 1..10+ free MongoDB Atlas M0 clusters with circuit-breaker & capacity-aware routing."""

    def __init__(self, uris: Optional[List[str]] = None, *, base_cooldown_s: float = 30.0) -> None:
        self._base_cooldown_s = max(5.0, float(base_cooldown_s))
        self._slots: List[MongoClusterSlot] = []
        raw_uris = uris if uris is not None else self.discover_env_uris()
        for idx, uri in enumerate(raw_uris, start=1):
            clean = str(uri or "").strip()
            if clean:
                self._slots.append(MongoClusterSlot(slot_id=f"mongo_{idx}", uri=clean))

    @staticmethod
    def discover_env_uris() -> List[str]:
        found: List[str] = []
        seen = set()

        import re as _re

        def _push_single(val: str) -> None:
            # Never split single-URI env vars on commas — replica-set seed lists contain commas (N4-3)
            u = str(val or "").strip()
            if u and u not in seen:
                seen.add(u)
                found.append(u)

        def _push_multi(val: str) -> None:
            # Split MONGO_URLS only on newlines/semicolons/whitespace or commas preceding a new mongodb:// scheme
            raw = str(val or "").strip()
            if not raw:
                return
            for part in _re.split(r"[\n;\s]+|,(?=\s*mongodb(?:\+srv)?://)", raw):
                _push_single(part)

        _push_single(os.environ.get("MONGO_URL", ""))
        _push_multi(os.environ.get("MONGO_URLS", ""))
        for idx in range(1, 16):
            _push_single(os.environ.get(f"MONGO_URL_{idx}", ""))
        return found

    def slot_count(self) -> int:
        return len(self._slots)

    def select_write_slot(self, now: Optional[float] = None) -> Optional[MongoClusterSlot]:
        t = time.monotonic() if now is None else now
        healthy = [s for s in self._slots if s.is_available(t) and s.has_write_capacity()]
        if healthy:
            return min(healthy, key=lambda s: (s.failures, s.used_mb))
        fallback = [s for s in self._slots if s.is_available(t)]
        return min(fallback, key=lambda s: (s.failures, s.used_mb)) if fallback else None

    def select_shard_slot(self, user_id: int, now: Optional[float] = None) -> Optional[MongoClusterSlot]:
        """Deterministic hash-sharding (user_id % N) across all free clusters with automatic healthy failover."""
        if not self._slots:
            return None
        t = time.monotonic() if now is None else now
        idx = abs(int(user_id)) % len(self._slots)
        primary = self._slots[idx]
        if primary.is_available(t) and primary.has_write_capacity():
            return primary
        return self.select_write_slot(now=t)

    def select_read_slots(self, now: Optional[float] = None) -> List[MongoClusterSlot]:
        t = time.monotonic() if now is None else now
        healthy = [s for s in self._slots if s.is_available(t)]
        return sorted(healthy, key=lambda s: (s.failures, s.used_mb))

    def record_success(self, slot_id: str, *, is_write: bool = False, used_mb: Optional[float] = None) -> None:
        for s in self._slots:
            if s.slot_id == slot_id:
                s.failures = 0
                s.open_until = 0.0
                s.last_error = ""
                if is_write:
                    s.total_writes += 1
                else:
                    s.total_reads += 1
                if used_mb is not None and used_mb >= 0.0:
                    s.used_mb = float(used_mb)
                return

    def record_failure(self, slot_id: str, error: str = "", *, now: Optional[float] = None) -> float:
        t = time.monotonic() if now is None else now
        for s in self._slots:
            if s.slot_id == slot_id:
                s.failures += 1
                s.last_error = str(error or "unknown")[:160]
                cooldown = min(600.0, self._base_cooldown_s * (2 ** min(4, s.failures - 1)))
                s.open_until = t + cooldown
                return cooldown
        return 0.0

    def get_snapshot(self, now: Optional[float] = None) -> Dict[str, Any]:
        t = time.monotonic() if now is None else now
        healthy_count = sum(1 for s in self._slots if s.is_available(t))
        return {
            "total_clusters": len(self._slots),
            "healthy_clusters": healthy_count,
            "total_free_capacity_mb": round(sum(s.max_mb for s in self._slots), 1),
            "used_mb": round(sum(s.used_mb for s in self._slots), 1),
            "slots": [
                {
                    "id": s.slot_id,
                    "available": s.is_available(t),
                    "used_mb": round(s.used_mb, 1),
                    "failures": s.failures,
                    "writes": s.total_writes,
                    "reads": s.total_reads,
                }
                for s in self._slots
            ],
        }


@dataclass
class TelegramTargetState:
    role: str  # "channel" | "group"
    target: str
    failures: int = 0
    flood_until: float = 0.0
    switches_to: int = 0
    last_error: str = ""

    def is_available(self, now: Optional[float] = None) -> bool:
        t = time.monotonic() if now is None else now
        return bool(self.target) and t >= self.flood_until


class TelegramBackupFailover:
    """Dual Telegram Channel (primary) + Group (secondary) failover coordinator for FloodWait resilience."""

    @staticmethod
    def _clean_target(raw: Any) -> str:
        """Normalize Telegram DB target without mangling numeric IDs, invite links, or t.me/c/ links (V4-13)."""
        import re as _re
        val = str(raw or "").strip()
        if not val:
            return ""
        # Numeric chat/channel IDs (-100..., -123, 123) pass through intact
        if _re.fullmatch(r"-?\d+", val):
            return val
        m_link = _re.match(r"^(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/(.+)$", val, flags=_re.IGNORECASE)
        if m_link:
            tail = m_link.group(1).strip().strip("/")
            # Preserve private invite links (t.me/+hash, t.me/joinchat/hash) verbatim as canonical https://t.me/...
            if tail.startswith("+") or tail.lower().startswith("joinchat/"):
                return f"https://t.me/{tail}"
            # Convert private channel/post links t.me/c/<id>(/<msg>)? -> -100<id>
            m_priv = _re.match(r"^c/(\d+)(?:/\d+)?(?:[?#].*)?$", tail, flags=_re.IGNORECASE)
            if m_priv:
                return f"-100{m_priv.group(1)}"
            # Public username link: strip trailing /post_id or ?query
            uname = _re.split(r"[/?#]", tail, maxsplit=1)[0].strip().lstrip("@")
            return uname
        return val.lstrip("@").strip()

    def __init__(self, channel: Optional[str] = None, group: Optional[str] = None) -> None:
        # U4-5: Delegate default target discovery to telegram_db.get_db_chats() so DATABASE_CHANNEL /
        # DATABASE_GROUP / DATABASE_CHAT and @name/t.me/ normalization stay unified across both modules.
        if channel is None and group is None:
            env_has_override = any(k in os.environ for k in ("DATABASE_CHANNEL", "DATABASE_GROUP", "DATABASE_CHAT"))
            if env_has_override:
                ch_raw = os.environ.get("DATABASE_CHANNEL", "") or os.environ.get("DATABASE_CHAT", "")
                grp_raw = os.environ.get("DATABASE_GROUP", "")
            else:
                resolved: List[str] = []
                try:
                    from nexichat.database.telegram_db import get_db_chats
                    resolved = [self._clean_target(t) for t in (get_db_chats() or []) if self._clean_target(t)]
                except Exception:
                    resolved = []
                ch_raw = resolved[0] if len(resolved) >= 1 else ""
                grp_raw = resolved[1] if len(resolved) >= 2 else ""
        else:
            ch_raw = channel if channel is not None else (os.environ.get("DATABASE_CHANNEL", "") or os.environ.get("DATABASE_CHAT", ""))
            grp_raw = group if group is not None else os.environ.get("DATABASE_GROUP", "")
        self._channel = TelegramTargetState(role="channel", target=self._clean_target(ch_raw))
        self._group = TelegramTargetState(role="group", target=self._clean_target(grp_raw))
        self._failover_events: int = 0

    def select_active_target(self, now: Optional[float] = None) -> Optional[Tuple[str, str]]:
        t = time.monotonic() if now is None else now
        if self._channel.is_available(t):
            return ("channel", self._channel.target)
        if self._group.is_available(t):
            self._group.switches_to += 1
            return ("group", self._group.target)
        return None

    def record_flood_or_error(
        self,
        role: str,
        *,
        wait_seconds: float = 60.0,
        error: str = "",
        now: Optional[float] = None,
    ) -> Optional[Tuple[str, str]]:
        t = time.monotonic() if now is None else now
        state = self._channel if role == "channel" else self._group
        state.failures += 1
        state.last_error = str(error or "FloodWait")[:160]
        state.flood_until = t + max(5.0, float(wait_seconds))
        self._failover_events += 1
        return self.select_active_target(now=t)

    def record_success(self, role: str) -> None:
        state = self._channel if role == "channel" else self._group
        state.failures = 0
        state.flood_until = 0.0
        state.last_error = ""

    def get_snapshot(self, now: Optional[float] = None) -> Dict[str, Any]:
        t = time.monotonic() if now is None else now
        if self._channel.is_available(t):
            active_role = "channel"
        elif self._group.is_available(t):
            active_role = "group"
        else:
            active_role = "none"
        return {
            "active_role": active_role,
            "channel_ready": self._channel.is_available(t),
            "group_ready": self._group.is_available(t),
            "failover_events": self._failover_events,
        }


@dataclass
class ResilientStorageCoordinator:
    """Unified 3-tier storage coordinator (Hot RAM/SQLite -> MongoDB Cluster Pool -> Dual TG Channel/Group)."""

    mongo_pool: MongoClusterPool = field(default_factory=MongoClusterPool)
    tg_failover: TelegramBackupFailover = field(default_factory=TelegramBackupFailover)

    def primary_backend(self) -> str:
        if self.mongo_pool.select_write_slot() is not None:
            return "mongodb_pool"
        if self.tg_failover.select_active_target() is not None:
            return "telegram_dual_mirror"
        return "sqlite_ram_local"

    def get_snapshot(self) -> Dict[str, Any]:
        return {
            "primary_backend": self.primary_backend(),
            "mongodb_pool": self.mongo_pool.get_snapshot(),
            "telegram_failover": self.tg_failover.get_snapshot(),
        }


storage_coordinator = ResilientStorageCoordinator()

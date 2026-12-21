"""NexiCore v3.0 — Resilient Multi-Cluster MongoDB Atlas & Dual Telegram Channel/Group Failover Coordinator.

Designed for 100% free-tier lifetime hosting (e.g., Koyeb 0.1 vCPU / 512 MB RAM):
- Tier 0 (Hot): Bounded RAM caches + local SQLite WAL (sub-ms reads).
- Tier 1 (Primary Persistent): Multi-cluster MongoDB Atlas Free M0 pool (supports 1..10+ clusters via
  MONGO_URL, comma-separated MONGO_URLS, or MONGO_URL_1..MONGO_URL_10 -> up to ~5 GB free with zero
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

        def _push(val: str) -> None:
            for part in str(val or "").split(","):
                u = part.strip()
                if u and u not in seen:
                    seen.add(u)
                    found.append(u)

        _push(os.environ.get("MONGO_URL", ""))
        _push(os.environ.get("MONGO_URLS", ""))
        for idx in range(1, 16):
            _push(os.environ.get(f"MONGO_URL_{idx}", ""))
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

    def __init__(self, channel: Optional[str] = None, group: Optional[str] = None) -> None:
        ch = channel if channel is not None else os.environ.get("DATABASE_CHANNEL", "Yaarwinprofits")
        grp = group if group is not None else os.environ.get("DATABASE_GROUP", "-1004415957871")
        self._channel = TelegramTargetState(role="channel", target=str(ch or "").strip())
        self._group = TelegramTargetState(role="group", target=str(grp or "").strip())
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
        active = self.select_active_target(now=t)
        return {
            "active_role": active[0] if active else "none",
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

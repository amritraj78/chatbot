"""NexiClones v2.0 — Typed Clone & Userbot Fleet Models and Koyeb-Safe Policies."""

from __future__ import annotations

import os
from nexichat.utils.tg_compat import safe_env_int
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict


class CloneKind(str, Enum):
    BOT_CLONE = "bot"
    USERBOT_CLONE = "userbot"


class CloneStatus(str, Enum):
    ONLINE = "online"
    DEGRADED = "degraded"
    PAUSED_SHIELD = "paused_shield"
    ISOLATED = "isolated"
    OFFLINE = "offline"


@dataclass(frozen=True)
class FleetPolicy:
    """Central architectural invariants for Bot Clones & ID Userbots on Koyeb 0.1 vCPU."""

    bot_workers: int = field(default_factory=lambda: safe_env_int("CLONE_PYROGRAM_WORKERS", 8, low=1, high=12))
    userbot_workers: int = field(default_factory=lambda: safe_env_int("CLONE_PYROGRAM_WORKERS", 8, low=1, high=12))
    bot_reply_markup_allowed: bool = True
    userbot_reply_markup_allowed: bool = False
    max_reconnect_retries: int = 3
    auto_isolate_revoked: bool = True
    in_memory_sessions: bool = True

    def can_attach_reply_markup(self, kind: CloneKind) -> bool:
        return self.bot_reply_markup_allowed if kind == CloneKind.BOT_CLONE else self.userbot_reply_markup_allowed

    def get_worker_budget(self, kind: CloneKind) -> int:
        return self.bot_workers if kind == CloneKind.BOT_CLONE else self.userbot_workers


@dataclass
class CloneProfile:
    """Normalized runtime profile for any managed Bot Clone or ID Userbot."""

    clone_id: Any
    kind: CloneKind
    username: str = ""
    owner_id: int = 0
    status: CloneStatus = CloneStatus.ONLINE
    workers: int = 2
    started_ts: float = field(default_factory=time.time)
    replies_sent: int = 0
    reconnects: int = 0
    last_error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "clone_id": self.clone_id,
            "kind": self.kind.value,
            "username": self.username,
            "owner_id": self.owner_id,
            "status": self.status.value,
            "workers": self.workers,
            "uptime_s": round(max(0.0, time.time() - self.started_ts), 1),
            "replies_sent": self.replies_sent,
            "reconnects": self.reconnects,
            "last_error": self.last_error,
        }


default_fleet_policy = FleetPolicy()

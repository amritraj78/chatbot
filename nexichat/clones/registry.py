"""NexiClones v2.0 — Unified Live Registry for Bot Clones & ID Userbot Clones."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from nexichat.clones.models import (
    CloneKind,
    CloneProfile,
    CloneStatus,
    FleetPolicy,
    default_fleet_policy,
)


class CloneFleetRegistry:
    """Thread-safe fleet inventory synced seamlessly with legacy CLONE_CLIENTS & USER_CLONES."""

    def __init__(self, policy: Optional[FleetPolicy] = None) -> None:
        self.policy: FleetPolicy = policy or default_fleet_policy
        self._lock = threading.RLock()
        self._profiles: Dict[Tuple[str, str], CloneProfile] = {}
        self._synced_keys: set[Tuple[str, str]] = set()
        self._isolated_at: Dict[Tuple[str, str], float] = {}

    @staticmethod
    def _key(kind: CloneKind, clone_id: Any) -> Tuple[str, str]:
        return (kind.value, str(clone_id))

    def register_profile(self, profile: CloneProfile) -> CloneProfile:
        with self._lock:
            self._profiles[self._key(profile.kind, profile.clone_id)] = profile
        return profile

    def get_profile(self, kind: CloneKind, clone_id: Any) -> Optional[CloneProfile]:
        with self._lock:
            return self._profiles.get(self._key(kind, clone_id))

    def mark_isolated(self, kind: CloneKind, clone_id: Any, reason: str = "") -> bool:
        with self._lock:
            key = self._key(kind, clone_id)
            self._isolated_at[key] = time.time()
            prof = self._profiles.get(key)
            if prof is None:
                prof = CloneProfile(
                    clone_id=clone_id,
                    kind=kind,
                    status=CloneStatus.ISOLATED,
                    workers=self.policy.get_worker_budget(kind),
                    last_error=str(reason)[:140],
                )
                self._profiles[self._key(kind, clone_id)] = prof
                return True
            prof.status = CloneStatus.ISOLATED
            prof.last_error = str(reason)[:140]
            return True

    def list_profiles(self, *, kind: Optional[CloneKind] = None) -> List[CloneProfile]:
        with self._lock:
            items = list(self._profiles.values())
        if kind is not None:
            items = [p for p in items if p.kind == kind]
        return sorted(items, key=lambda p: (p.kind.value, str(p.clone_id)))

    def sync_from_live_dicts(self) -> Dict[str, int]:
        """Synchronize live CLONE_CLIENTS and USER_CLONES dicts without mutating them."""
        bot_live = 0
        user_live = 0
        try:
            from nexichat.modules.clones.clone import CLONE_CLIENTS, USER_CLONES

            with self._lock:
                live_keys: set[Tuple[str, str]] = set()
                for cid, cli in list(CLONE_CLIENTS.items()):
                    connected = bool(getattr(cli, "is_connected", False))
                    if connected:
                        bot_live += 1
                    key = self._key(CloneKind.BOT_CLONE, cid)
                    live_keys.add(key)
                    prof = self._profiles.get(key)
                    if prof is None:
                        prof = CloneProfile(
                            clone_id=cid,
                            kind=CloneKind.BOT_CLONE,
                            username=str(getattr(getattr(cli, "me", None), "username", "") or ""),
                            workers=self.policy.bot_workers,
                        )
                        self._profiles[key] = prof
                        self._synced_keys.add(key)
                    if prof.status != CloneStatus.ISOLATED:
                        prof.status = CloneStatus.ONLINE if connected else CloneStatus.OFFLINE

                for uid, ucli in list(USER_CLONES.items()):
                    connected = bool(getattr(ucli, "is_connected", False))
                    if connected:
                        user_live += 1
                    key = self._key(CloneKind.USERBOT_CLONE, uid)
                    live_keys.add(key)
                    prof = self._profiles.get(key)
                    if prof is None:
                        prof = CloneProfile(
                            clone_id=uid,
                            kind=CloneKind.USERBOT_CLONE,
                            username=str(getattr(getattr(ucli, "me", None), "username", "") or ""),
                            workers=self.policy.userbot_workers,
                        )
                        self._profiles[key] = prof
                        self._synced_keys.add(key)
                    if prof.status != CloneStatus.ISOLATED:
                        prof.status = CloneStatus.ONLINE if connected else CloneStatus.OFFLINE

                now_ts = time.time()
                stale_keys = [
                    k for k in list(self._profiles.keys())
                    if k not in live_keys
                    and (
                        self._profiles[k].status != CloneStatus.ISOLATED
                        or (now_ts - float(self._isolated_at.get(k, getattr(self._profiles[k], 'registered_at', getattr(self._profiles[k], 'started_ts', now_ts))))) > 86400.0
                    )
                ]
                for sk in stale_keys:
                    self._profiles.pop(sk, None)
                    self._synced_keys.discard(sk)
                    self._isolated_at.pop(sk, None)
        except Exception as _sync_err:
            logging.getLogger(__name__).debug('CloneRegistry sync error: %s', _sync_err)
            return {"bot_live": bot_live, "userbot_live": user_live, "partial": True}
        return {"bot_live": bot_live, "userbot_live": user_live, "partial": False}

    def get_fleet_snapshot(self) -> Dict[str, Any]:
        live = self.sync_from_live_dicts()
        with self._lock:
            bots = [p for p in self._profiles.values() if p.kind == CloneKind.BOT_CLONE]
            users = [p for p in self._profiles.values() if p.kind == CloneKind.USERBOT_CLONE]
            isolated = sum(1 for p in self._profiles.values() if p.status == CloneStatus.ISOLATED)
        return {
            "total_tracked": len(bots) + len(users),
            "bot_clones_tracked": len(bots),
            "bot_clones_live": live["bot_live"],
            "userbots_tracked": len(users),
            "userbots_live": live["userbot_live"],
            "isolated": isolated,
            "worker_budget": {
                "bot": self.policy.bot_workers,
                "userbot": self.policy.userbot_workers,
            },
            "userbot_reply_markup_allowed": self.policy.userbot_reply_markup_allowed,
        }


clone_fleet_registry = CloneFleetRegistry()

"""NexiOffline v2.0 — Layered Offline Reply Providers & Circuit-Breaker Registry."""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass
class OfflineContext:
    """Normalized request payload passed through the NexiOffline v2.0 pipeline."""

    user_text: str
    user_name: str = "Friend"
    user_id: int = 0
    bot_id: Optional[Any] = None
    is_group: bool = False
    secretary_prompt: str = ""
    recent_bot_replies: Optional[List[str]] = None
    vivid_context: str = ""
    mode: str = "auto"


class OfflineReplyProvider(ABC):
    """Base contract for a single priority-ordered offline reply provider."""

    name: str = "base"
    priority: int = 100
    description: str = ""

    @abstractmethod
    def resolve(self, ctx: OfflineContext) -> Optional[str]:
        """Attempt to produce an offline reply for ctx, or return None to pass to next tier."""


class SecretaryOfflineProvider(OfflineReplyProvider):
    """Tier 1 (Priority 10): Owner Secretary Mode offline responder."""

    name = "secretary"
    priority = 10
    description = "Handles active Owner Secretary Mode notices offline."

    def resolve(self, ctx: OfflineContext) -> Optional[str]:
        if not ctx.secretary_prompt:
            return None
        from nexichat.ai.engine import _build_secretary_offline_reply

        return _build_secretary_offline_reply(
            ctx.secretary_prompt,
            ctx.user_name,
            ctx.recent_bot_replies or [],
        )


class AccurateFactOfflineProvider(OfflineReplyProvider):
    """Tier 2 (Priority 20): Deterministic IST time/date, arithmetic & identity facts."""

    name = "accurate_fact"
    priority = 20
    description = "Resolves exact IST time/date, safe math, and bot identity facts offline."

    def resolve(self, ctx: OfflineContext) -> Optional[str]:
        from nexichat.ai.offline_evolution import resolve_accurate_offline_fact_reply

        return resolve_accurate_offline_fact_reply(ctx.user_text, user_name=ctx.user_name)


class EvolvedVaultOfflineProvider(OfflineReplyProvider):
    """Tier 3 (Priority 30): Self-evolved distilled online->offline knowledge vault."""

    name = "evolved_vault"
    priority = 30
    description = "Retrieves high-confidence distilled replies from the offline evolution vault."

    def resolve(self, ctx: OfflineContext) -> Optional[str]:
        from nexichat.ai.offline_evolution import retrieve_evolved_offline_reply

        return retrieve_evolved_offline_reply(
            ctx.user_text,
            user_id=ctx.user_id if ctx.user_id else None,
            recent_bot_replies=ctx.recent_bot_replies or [],
            bot_id=int(ctx.bot_id or 0),
            scope="group" if ctx.is_group else "dm",
        )


class SmartContextualOfflineProvider(OfflineReplyProvider):
    """Tier 4 (Priority 40): Context, mood & Hinglish intent aware offline responder."""

    name = "smart_contextual"
    priority = 40
    description = "Generates natural mood/intent-matched Hinglish replies using user context."

    def resolve(self, ctx: OfflineContext) -> Optional[str]:
        from nexichat.ai.engine import _generate_smart_offline_reply

        vc = ctx.vivid_context
        vivid_dict = vc if isinstance(vc, dict) else None
        ctx_list = [{"role": "system", "content": str(vc)[:300]}] if (isinstance(vc, str) and vc.strip()) else None
        return _generate_smart_offline_reply(
            ctx.user_text,
            user_name=ctx.user_name,
            user_context=ctx_list,
            exclude_replies=ctx.recent_bot_replies or [],
            vivid_mem=vivid_dict,
        )


class ModularComposerOfflineProvider(OfflineReplyProvider):
    """Tier 5 (Priority 50): Guaranteed zero-empty-reply modular Hinglish composer."""

    name = "modular_composer"
    priority = 50
    description = "Composes a varied, non-repetitive Hinglish fallback when upper tiers miss."

    def resolve(self, ctx: OfflineContext) -> Optional[str]:
        from nexichat.ai.engine import _compose_modular_offline_reply

        return _compose_modular_offline_reply(
            ctx.user_text,
            user_name=ctx.user_name,
            exclude_replies=ctx.recent_bot_replies or [],
        )


class OfflineProviderRegistry:
    """Thread-safe provider registry with per-provider telemetry & error circuit breaker."""

    def __init__(self, quarantine_threshold: int = 5, quarantine_cooldown_s: float = 300.0) -> None:
        self._lock = threading.RLock()
        self._quarantine_threshold = max(2, int(quarantine_threshold))
        self._quarantine_cooldown_s = max(1.0, float(quarantine_cooldown_s))
        self._providers: Dict[str, OfflineReplyProvider] = {}
        self._stats: Dict[str, Dict[str, Any]] = {}

    def register(self, provider: OfflineReplyProvider) -> None:
        with self._lock:
            self._providers[provider.name] = provider
            self._stats.setdefault(
                provider.name,
                {
                    "priority": provider.priority,
                    "hits": 0,
                    "misses": 0,
                    "errors": 0,
                    "consecutive_errors": 0,
                    "quarantined": False,
                    "quarantined_until": 0.0,
                    "last_hit_ts": 0.0,
                },
            )

    def ordered_providers(self, *, include_quarantined: bool = False) -> List[OfflineReplyProvider]:
        with self._lock:
            items = sorted(self._providers.values(), key=lambda p: (p.priority, p.name))
            if include_quarantined:
                return items
            now_m = time.monotonic()
            eligible: List[OfflineReplyProvider] = []
            for p in items:
                st = self._stats.get(p.name, {})
                if not st.get("quarantined", False):
                    eligible.append(p)
                elif st.get("quarantined_until", 0.0) > 0.0 and now_m >= st["quarantined_until"]:
                    eligible.append(p)
            return eligible

    def record_hit(self, name: str) -> None:
        with self._lock:
            st = self._stats.get(name)
            if st is not None:
                st["hits"] += 1
                st["consecutive_errors"] = 0
                st["quarantined"] = False
                st["quarantined_until"] = 0.0
                st["last_hit_ts"] = time.time()

    def record_miss(self, name: str) -> None:
        with self._lock:
            st = self._stats.get(name)
            if st is not None:
                st["misses"] += 1
                st["consecutive_errors"] = 0
                st["quarantined"] = False
                st["quarantined_until"] = 0.0

    def record_error(self, name: str) -> bool:
        with self._lock:
            st = self._stats.get(name)
            if st is None:
                return False
            st["errors"] += 1
            st["consecutive_errors"] += 1
            if st["consecutive_errors"] >= self._quarantine_threshold:
                st["quarantined"] = True
                st["quarantined_until"] = time.monotonic() + self._quarantine_cooldown_s
                return True
            return False

    def reset_quarantined(self) -> int:
        with self._lock:
            restored = 0
            for st in self._stats.values():
                if st.get("quarantined"):
                    st["quarantined"] = False
                    st["quarantined_until"] = 0.0
                    st["consecutive_errors"] = 0
                    restored += 1
            return restored

    def snapshot(self) -> List[Dict[str, Any]]:
        with self._lock:
            out: List[Dict[str, Any]] = []
            for p in sorted(self._providers.values(), key=lambda x: (x.priority, x.name)):
                st = dict(self._stats.get(p.name, {}))
                st["name"] = p.name
                st["description"] = p.description
                out.append(st)
            return out


def build_default_provider_registry(quarantine_threshold: int = 5) -> OfflineProviderRegistry:
    """Construct the standard 5-tier NexiOffline v2.0 provider waterfall."""
    reg = OfflineProviderRegistry(quarantine_threshold=quarantine_threshold)
    reg.register(SecretaryOfflineProvider())
    reg.register(AccurateFactOfflineProvider())
    reg.register(EvolvedVaultOfflineProvider())
    reg.register(SmartContextualOfflineProvider())
    reg.register(ModularComposerOfflineProvider())
    return reg

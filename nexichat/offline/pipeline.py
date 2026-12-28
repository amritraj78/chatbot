"""NexiOffline v2.0 — 4-Stage Deterministic Offline Reply Pipeline."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Dict

from nexichat.offline.policy import OfflinePolicy, default_offline_policy
from nexichat.offline.providers import (
    OfflineContext,
    OfflineProviderRegistry,
    build_default_provider_registry,
)


@dataclass
class OfflineResult:
    """Structured output of the 4-stage NexiOffline v2.0 pipeline."""

    reply: str
    provider_name: str
    intent: str
    question_type: str
    latency_ms: float
    quality_refined: bool = False
    fallback_used: bool = False


class OfflineReplyPipeline:
    """
    4-Stage Offline Reply Pipeline:
      1. Intent & Question Classification
      2. Priority-Ordered Provider Waterfall (with per-provider circuit breaker)
      3. Quality Refinement & Policy Constraint Enforcement
      4. Serving Telemetry & Evolution Feedback Recording
    """

    def __init__(
        self,
        registry: OfflineProviderRegistry | None = None,
        policy: OfflinePolicy = default_offline_policy,
    ) -> None:
        self.registry = registry or build_default_provider_registry(
            quarantine_threshold=policy.provider_quarantine_threshold
        )
        self.policy = policy
        self._lock = threading.RLock()
        self._total_requests = 0
        self._total_resolved = 0
        self._total_fallbacks = 0
        self._avg_latency_ms = 0.0

    def process(self, ctx: OfflineContext) -> OfflineResult:
        """Run all stages synchronously with Stage 0 crisis protection (U3-16)."""
        t0 = time.perf_counter()
        # Stage 0 (U3-16): Crisis check outranks secretary/fact/vault and bypasses word-cap truncation
        try:
            from nexichat.ai.safety_guards import detect_crisis_language, detect_self_harm_crisis, get_crisis_support_reply
            if detect_self_harm_crisis(ctx.user_text):
                _c_lang = getattr(ctx, "lang", None) or getattr(ctx, "language", None) or detect_crisis_language(ctx.user_text)
                _c_reply = get_crisis_support_reply(_c_lang)
                _lat = round((time.perf_counter() - t0) * 1000.0, 2)
                return OfflineResult(
                    reply=_c_reply,
                    provider_name="crisis_support",
                    intent="crisis",
                    question_type="none",
                    quality_refined=False,
                    latency_ms=_lat,
                    fallback_used=False,
                )
        except Exception:
            pass
        intent = "general"
        qtype = "none"

        # Stage 1: Intent & Question Classification
        try:
            from nexichat.ai.offline_evolution import detect_offline_intent, detect_question_type

            intent = str(detect_offline_intent(ctx.user_text) or "general")
            qtype = str(detect_question_type(ctx.user_text) or "none")
        except Exception:
            pass

        # Stage 2: Priority Waterfall Resolution
        raw_reply = ""
        chosen_provider = "none"
        for provider in self.registry.ordered_providers():
            try:
                candidate = provider.resolve(ctx)
                if candidate and str(candidate).strip():
                    raw_reply = str(candidate).strip()
                    chosen_provider = provider.name
                    self.registry.record_hit(provider.name)
                    break
                self.registry.record_miss(provider.name)
            except Exception:
                self.registry.record_error(provider.name)

        fallback_used = False
        if not raw_reply:
            fallback_used = True
            chosen_provider = "emergency_fallback"
            raw_reply = f"haan {ctx.user_name or 'yaar'}, sun rahi hu — thoda aur batao na"

        # Stage 3: Quality Refinement & Policy Enforcement
        refined_reply = raw_reply
        quality_refined = False
        try:
            from nexichat.ai.offline_evolution import improve_offline_reply_quality

            improved = improve_offline_reply_quality(raw_reply)
            if improved and str(improved).strip():
                if str(improved).strip() != raw_reply:
                    quality_refined = True
                refined_reply = str(improved).strip()
        except Exception:
            pass

        refined_reply = self.policy.enforce_reply_constraints(refined_reply) or raw_reply

        # Stage 4: Telemetry & Offline Evolution Serving Hook
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        # U3-16 / T3-5: Served feedback is recorded only after confirmed delivery by caller

        with self._lock:
            self._total_requests += 1
            if not fallback_used:
                self._total_resolved += 1
            else:
                self._total_fallbacks += 1
            n = self._total_requests
            self._avg_latency_ms = round(((self._avg_latency_ms * (n - 1)) + latency_ms) / n, 2)

        return OfflineResult(
            reply=refined_reply,
            provider_name=chosen_provider,
            intent=intent,
            question_type=qtype,
            latency_ms=latency_ms,
            quality_refined=quality_refined,
            fallback_used=fallback_used,
        )

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "total_requests": self._total_requests,
                "total_resolved": self._total_resolved,
                "total_fallbacks": self._total_fallbacks,
                "avg_latency_ms": self._avg_latency_ms,
            }

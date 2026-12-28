"""NexiOffline v2.0 — Central Offline Mode Architecture Engine & Dashboard."""

from __future__ import annotations

from typing import Any, Dict

from nexichat.offline.pipeline import OfflineReplyPipeline, OfflineResult
from nexichat.offline.policy import OfflinePolicy, default_offline_policy
from nexichat.offline.providers import (
    OfflineContext,
    OfflineProviderRegistry,
    build_default_provider_registry,
)

OFFLINE_FRAMEWORK_VERSION = "2.0.0"


class OfflineFrameworkEngine:
    """
    Unified orchestrator for NexiOffline v2.0:
      - Enforces immutable OfflinePolicy (Koyeb Free Tier 512 MB safe, text-only, memory-aware).
      - Supervises the 5-tier OfflineProviderRegistry and 4-stage OfflineReplyPipeline.
      - Bridges live offline_evolution vault telemetry, outage tracking, and self-healing.
    """

    def __init__(
        self,
        policy: OfflinePolicy = default_offline_policy,
        registry: OfflineProviderRegistry | None = None,
    ) -> None:
        self.policy = policy
        self.registry = registry or build_default_provider_registry(
            quarantine_threshold=policy.provider_quarantine_threshold
        )
        self.pipeline = OfflineReplyPipeline(registry=self.registry, policy=self.policy)

    def resolve_reply(self, ctx: OfflineContext) -> OfflineResult:
        """Process an offline reply request through the 4-stage NexiOffline pipeline."""
        return self.pipeline.process(ctx)

    def run_self_heal(self) -> Dict[str, Any]:
        """Run offline evolution self-heal + unquarantine any recovered offline providers."""
        restored = self.registry.reset_quarantined()
        evo_heal: Dict[str, Any] = {}
        try:
            from nexichat.ai.offline_evolution import run_offline_brain_self_heal

            evo_heal = run_offline_brain_self_heal() or {}
        except Exception:
            evo_heal = {}
        return {
            "providers_restored": restored,
            "evolution_heal": evo_heal,
        }

    def get_snapshot(self) -> Dict[str, Any]:
        """Return full health & architecture snapshot for /health and /offlineframework."""
        providers = self.registry.snapshot()
        healthy_providers = sum(1 for p in providers if not p.get("quarantined", False))
        violations = self.policy.validate()

        evo_status: Dict[str, Any] = {}
        try:
            from nexichat.ai.offline_evolution import get_offline_evolution_status

            evo_status = get_offline_evolution_status() or {}
        except Exception:
            evo_status = {}

        grade = "A+" if (not violations and healthy_providers == len(providers)) else ("A" if not violations else "B")
        return {
            "version": OFFLINE_FRAMEWORK_VERSION,
            "grade": grade,
            "policy": self.policy.to_dict(),
            "policy_violations": violations,
            "providers_total": len(providers),
            "providers_healthy": healthy_providers,
            "providers": providers,
            "pipeline": self.pipeline.stats(),
            "evolution": {
                "generation": int(evo_status.get("generation", 1)),
                "vault_entries": int(evo_status.get("vault_size", evo_status.get("vault_entries", 0))),
                "accuracy_pct": float(evo_status.get("accuracy_pct", 100.0)),
                "auto_evolve": bool(evo_status.get("auto_mode", evo_status.get("auto_evolve", True))),
                "api_outages_handled": int(evo_status.get("outage_events", evo_status.get("api_outages_handled", 0))),
            },
        }

    def format_report(self) -> str:
        """Format a clean Telegram Markdown dashboard for /offlineframework."""
        snap = self.get_snapshot()
        pol = snap["policy"]
        pipe = snap["pipeline"]
        evo = snap["evolution"]

        tier_lines = []
        for p in snap["providers"]:
            icon = "🟢" if not p.get("quarantined") else "🔴"
            tier_lines.append(
                f"  {icon} **T{p['priority']} `{p['name']}`** — hits `{p['hits']}`, errs `{p['errors']}`"
            )
        tiers_block = "\n".join(tier_lines) if tier_lines else "  (no providers registered)"

        return (
            f"🛰️ **NexiOffline v{snap['version']} — Offline Mode Structure Framework**\n"
            f"🏆 **Grade:** `{snap['grade']}` | "
            f"**Providers:** `{snap['providers_healthy']}/{snap['providers_total']} healthy`\n\n"
            f"🧱 **5-Tier Offline Waterfall:**\n{tiers_block}\n\n"
            f"🧠 **Offline Brain & Evolution:**\n"
            f"  • Gen `v{evo['generation']}` | Vault: `{evo['vault_entries']}/{pol['max_vault_entries']}` | Accuracy: `{evo['accuracy_pct']:.1f}%`\n"
            f"  • Auto-Evolve: `{'ON' if evo['auto_evolve'] else 'OFF'}` | Outages Survived: `{evo['api_outages_handled']}`\n\n"
            f"⚡ **4-Stage Pipeline Telemetry:**\n"
            f"  • Served: `{pipe['total_requests']}` | Resolved: `{pipe['total_resolved']}` | Avg Latency: `{pipe['avg_latency_ms']} ms`\n"
            f"🛡️ **Policy:** Text-Only=`{pol['text_only_mode']}` | Chat-Memory=`{pol['preserve_per_user_chat_memory']}` | MaxWords=`{pol['max_reply_words']}`"
        )


offline_engine = OfflineFrameworkEngine()
offline_pipeline = offline_engine.pipeline
offline_registry = offline_engine.registry


def get_offline_framework_snapshot() -> Dict[str, Any]:
    return offline_engine.get_snapshot()


def format_offline_framework_report() -> str:
    return offline_engine.format_report()


def run_offline_framework_heal() -> Dict[str, Any]:
    return offline_engine.run_self_heal()

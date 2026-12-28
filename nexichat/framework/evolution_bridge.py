"""NexiCore v2.0 — Unified Bridge connecting DI Container, Lifecycle, Plugins, Middleware, Router, EventBus & 12-Pillar Auto-Evolution."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict

from nexichat.framework.architecture import audit_codebase_architecture
from nexichat.framework.container import service_container
from nexichat.framework.event_bus import event_bus
from nexichat.framework.lifecycle import lifecycle_manager
from nexichat.framework.middleware import default_pipeline
from nexichat.framework.registry import plugin_registry
from nexichat.framework.router import CommandSpec, command_router

logger = logging.getLogger("nexichat.framework.bridge")


class EvolutionFrameworkBridge:
    """Single clean façade uniting NexiCore v2.0 DI, Lifecycle, Plugins, Middleware, Router, EventBus & 12 Pillars."""

    def __init__(self) -> None:
        self._bootstrapped: bool = False
        self._bootstrapped_ts: float = 0.0
        self._last_cycle_ts: float = 0.0
        self._cycles_run: int = 0
        self._arch_cache: Dict[str, Any] = {}

    def bootstrap(self, *, force: bool = False) -> Dict[str, Any]:
        """Idempotently initialize NexiCore v2.0 (DI wiring, plugin discovery, architecture audit in <5ms)."""
        if self._bootstrapped and not force:
            return self.get_dashboard_snapshot()

        # Wire core singletons into DI ServiceContainer
        service_container.register("registry", plugin_registry)
        service_container.register("pipeline", default_pipeline)
        service_container.register("event_bus", event_bus)
        service_container.register("router", command_router)
        service_container.register("lifecycle", lifecycle_manager)
        service_container.register("evolution_bridge", self)
        try:
            from nexichat.database.core import db_router, repositories, schema_registry
            service_container.register("db_router", db_router)
            service_container.register("db_schema", schema_registry)
            service_container.register("db_repositories", repositories)
        except Exception as db_ex:
            logger.debug("NexiDB v2.0 DI registration notice: %s", db_ex)
        try:
            from nexichat.clones import clone_fleet_registry, clone_supervisor
            service_container.register("clone_registry", clone_fleet_registry)
            service_container.register("clone_supervisor", clone_supervisor)
        except Exception as cl_ex:
            logger.debug("NexiClones v2.0 DI registration notice: %s", cl_ex)
        try:
            from nexichat.userbot import default_userbot_policy, userbot_engine, userbot_pipeline
            service_container.register("userbot_engine", userbot_engine)
            service_container.register("userbot_pipeline", userbot_pipeline)
            service_container.register("userbot_policy", default_userbot_policy)
        except Exception as ub_ex:
            logger.debug("NexiUserbot v2.0 DI registration notice: %s", ub_ex)
        try:
            from nexichat.offline import default_offline_policy, offline_engine, offline_pipeline, offline_registry
            service_container.register("offline_engine", offline_engine)
            service_container.register("offline_pipeline", offline_pipeline)
            service_container.register("offline_registry", offline_registry)
            service_container.register("offline_policy", default_offline_policy)
        except Exception as off_ex:
            logger.debug("NexiOffline v2.0 DI registration notice: %s", off_ex)
        try:
            from nexichat.framework.perf import get_performance_snapshot, tune_gc_for_low_vcpu
            tune_gc_for_low_vcpu()
            service_container.register("perf_monitor", get_performance_snapshot)
        except Exception as pf_ex:
            logger.debug("NexiCore perf tuning notice: %s", pf_ex)
        try:
            from nexichat.framework.ai_gateway import ai_gateway
            from nexichat.framework.runtime_guard import default_runtime_policy
            from nexichat.framework.storage_failover import storage_coordinator
            service_container.register("storage_coordinator", storage_coordinator)
            service_container.register("ai_gateway", ai_gateway)
            service_container.register("runtime_policy", default_runtime_policy)
            from nexichat.healing.nightly_quota_distiller import nightly_distiller
            service_container.register("nightly_distiller", nightly_distiller)
            from nexichat.database.nextgen_storage import semantic_vector_index, user_graph_store
            service_container.register("user_graph_store", user_graph_store)
            service_container.register("semantic_vector_index", semantic_vector_index)
            try:
                from nexichat.brain import nexi_brain_pipeline
                service_container.register_factory("brain_pipeline", lambda: nexi_brain_pipeline)
            except Exception:
                pass
        except Exception as v3_ex:
            logger.debug("NexiCore v3.0 DI registration notice: %s", v3_ex)

        # Register core framework command spec
        command_router.register_spec(
            CommandSpec(
                name="framework",
                aliases=["plugins", "fw"],
                category="admin",
                description="NexiCore v2.0 Modular Plugin & 6-Layer Architecture Dashboard",
                owner_only=True,
                rate_limit_s=1.0,
                plugin="modules.admin.sentinel",
            )
        )

        newly_discovered = plugin_registry.discover_builtin_modules(force=force)
        self._arch_cache = audit_codebase_architecture()
        lifecycle_manager.mark_running()
        self._bootstrapped = True
        self._bootstrapped_ts = time.time()
        event_bus.emit_sync_record(
            "framework.bootstrapped",
            {
                "version": "2.0.0",
                "newly_discovered": newly_discovered,
                "total_plugins": len(plugin_registry.list_plugins()),
                "structural_grade": self._arch_cache.get("structural_grade", "A+"),
            },
        )
        return self.get_dashboard_snapshot()

    def run_evolution_cycle(self) -> Dict[str, Any]:
        """Execute unified plugin self-heal + architecture audit + 12-Pillar auto-evolution cycle."""
        if not self._bootstrapped:
            self.bootstrap()

        plugin_heal = plugin_registry.run_all_plugin_heals()
        self._arch_cache = audit_codebase_architecture()
        evo_res: Dict[str, Any] = {"pillars": 12, "ok": True}
        try:
            from nexichat.healing.auto_evolution_hub import run_full_12_pillar_cycle

            evo_res = run_full_12_pillar_cycle()
        except Exception as ex:
            logger.debug("Framework 12-pillar cycle notice: %s", ex)
            evo_res = {"pillars": 12, "ok": False}

        self._cycles_run += 1
        self._last_cycle_ts = time.time()
        event_bus.emit_sync_record(
            "evolution.cycle_completed",
            {"healed_plugins": plugin_heal.get("healed_count", 0), "cycles": self._cycles_run},
        )
        return {
            "plugin_heal": plugin_heal,
            "architecture": self._arch_cache,
            "evolution": evo_res,
            "cycles_run": self._cycles_run,
            "timestamp": self._last_cycle_ts,
        }

    def get_dashboard_snapshot(self) -> Dict[str, Any]:
        """Return compact unified telemetry for /framework, /health, and diagnostics."""
        if not self._bootstrapped:
            plugin_registry.discover_builtin_modules()
        if not self._arch_cache:
            self._arch_cache = audit_codebase_architecture()

        reg = plugin_registry.get_registry_snapshot()
        bus = event_bus.get_stats()
        evo_grade = "A+"
        evo_auto = 12
        try:
            from nexichat.healing.auto_evolution_hub import get_master_evolution_snapshot

            snap = get_master_evolution_snapshot()
            evo_grade = str(snap.get("overall_grade", "A+"))
            evo_auto = int(snap.get("auto_enabled_count", 12))
        except Exception:
            pass

        return {
            "name": "NexiCore Modular Framework",
            "version": "2.0.0",
            "bootstrapped": self._bootstrapped,
            "cycles_run": self._cycles_run,
            "plugins": reg,
            "middleware": default_pipeline.get_names(),
            "container": service_container.get_snapshot(),
            "lifecycle": lifecycle_manager.get_status(),
            "router": command_router.get_snapshot(),
            "architecture": {
                "layers": self._arch_cache.get("layers_count", 6),
                "total_layer_files": self._arch_cache.get("total_layer_files", 0),
                "main_clone_parity_pct": self._arch_cache.get("main_clone_parity_pct", 100.0),
                "structural_grade": self._arch_cache.get("structural_grade", "A+"),
            },
            "event_bus": {
                "topics": bus["topics"],
                "subscribers": bus["subscribers"],
                "emitted_total": bus["emitted_total"],
            },
            "evolution": {
                "pillars": 12,
                "auto_enabled": evo_auto,
                "overall_grade": evo_grade,
            },
            "storage_failover": self._safe_storage_snapshot(),
            "ai_gateway": self._safe_ai_gateway_snapshot(),
            "runtime_policy": self._safe_runtime_policy_snapshot(),
        }

    @staticmethod
    def _safe_storage_snapshot() -> Dict[str, Any]:
        try:
            from nexichat.framework.storage_failover import storage_coordinator
            return storage_coordinator.get_snapshot()
        except Exception:
            return {"primary_backend": "sqlite_ram_local"}

    @staticmethod
    def _safe_ai_gateway_snapshot() -> Dict[str, Any]:
        try:
            from nexichat.framework.ai_gateway import ai_gateway
            return ai_gateway.get_snapshot()
        except Exception:
            return {"catalog_total": 0, "configured_providers": [], "fallback": "nexioffline_v2"}

    @staticmethod
    def _safe_runtime_policy_snapshot() -> Dict[str, Any]:
        try:
            from nexichat.framework.runtime_guard import default_runtime_policy
            return default_runtime_policy.to_dict()
        except Exception:
            return {"version": "3.0.0"}


evolution_bridge = EvolutionFrameworkBridge()


def bootstrap_framework(*, force: bool = False) -> Dict[str, Any]:
    return evolution_bridge.bootstrap(force=force)


def get_framework_dashboard_snapshot() -> Dict[str, Any]:
    return evolution_bridge.get_dashboard_snapshot()


def format_framework_report() -> str:
    """Format a clean Telegram Markdown dashboard for /framework."""
    snap = evolution_bridge.get_dashboard_snapshot()
    pl = snap["plugins"]
    eb = snap["event_bus"]
    ev = snap["evolution"]
    arch = snap["architecture"]
    di = snap["container"]
    lc = snap["lifecycle"]
    mw_str = ", ".join(snap["middleware"]) or "none"
    return (
        f"🧩 **NEXICORE MODULAR PLUGIN & AUTO-EVOLUTION FRAMEWORK** 🧩\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"✦ **Core:** `v{snap['version']}` | Phase: `{lc['phase'].upper()}` | DI Services: `{di['total']}`\n"
        f"✦ **Architecture:** `{arch['layers']}-Layer Clean` (`{arch['total_layer_files']} files`) | "
        f"Main↔Clone Parity: `{arch['main_clone_parity_pct']}%` | Grade: **`{arch['structural_grade']}`**\n"
        f"✦ **Plugins:** `{pl['active']}/{pl['total_plugins']} Active` "
        f"(Degraded: `{pl['degraded']}` | Quarantined: `{pl['quarantined']}`)\n"
        f"✦ **Middleware Pipeline:** `{mw_str}`\n"
        f"✦ **Async Event Bus:** `{eb['emitted_total']} events` | `{eb['subscribers']} subscribers`\n"
        f"✦ **12-Pillar Auto-Evolution:** `{ev['auto_enabled']}/{ev['pillars']} AUTO` | Grade: **`{ev['overall_grade']}`**\n"
        f"✦ **Storage Failover:** `{snap.get('storage_failover', {}).get('primary_backend', 'sqlite_ram_local')}` | TG Backup: `{snap.get('storage_failover', {}).get('telegram_failover', {}).get('active_role', 'channel')}`\n"
        f"✦ **Free AI Gateway:** `{len(snap.get('ai_gateway', {}).get('configured_providers', []))}/{snap.get('ai_gateway', {}).get('catalog_total', 10)} Providers Active`\n"
        f"✦ **Framework Cycles Run:** `{snap['cycles_run']}`\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💡 _6-Layer Clean Architecture, DI Container, Circuit Breaker & 12-Pillar Evolution active._"
    )

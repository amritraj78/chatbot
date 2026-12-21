"""NexiCore v2.0 — 6-Layer Structural, DI, Lifecycle, Plugin, Middleware, Router & Auto-Evolution Framework."""

from nexichat.framework.architecture import (
    CLEAN_ARCHITECTURE_LAYERS,
    ArchitectureLayer,
    audit_codebase_architecture,
)
from nexichat.framework.container import ServiceContainer, service_container
from nexichat.framework.event_bus import AsyncEventBus, event_bus
from nexichat.framework.evolution_bridge import (
    EvolutionFrameworkBridge,
    bootstrap_framework,
    evolution_bridge,
    format_framework_report,
    get_framework_dashboard_snapshot,
)
from nexichat.framework.lifecycle import LifecycleManager, LifecyclePhase, lifecycle_manager
from nexichat.framework.middleware import (
    BaseMiddleware,
    MiddlewareContext,
    MiddlewarePipeline,
    RateLimitMiddleware,
    SafeErrorBoundaryMiddleware,
    TelemetryMiddleware,
    default_pipeline,
    framework_command,
)
from nexichat.framework.perf import get_performance_snapshot, measure_event_loop_lag_ms, tune_gc_for_low_vcpu
from nexichat.framework.plugin_base import NexiPlugin, PluginMeta, PluginState
from nexichat.framework.registry import PluginRegistry, plugin_registry
from nexichat.framework.router import CommandRouter, CommandSpec, command_router
from nexichat.framework.ai_gateway import (
    FREE_AI_PROVIDER_CATALOG,
    FreeAIGatewayRegistry,
    FreeAIProviderSpec,
    ai_gateway,
)
from nexichat.framework.runtime_guard import NexiCorePolicy, default_runtime_policy
from nexichat.framework.storage_failover import (
    MongoClusterPool,
    MongoClusterSlot,
    ResilientStorageCoordinator,
    TelegramBackupFailover,
    storage_coordinator,
)

__all__ = [
    "CLEAN_ARCHITECTURE_LAYERS",
    "ArchitectureLayer",
    "AsyncEventBus",
    "BaseMiddleware",
    "CommandRouter",
    "FREE_AI_PROVIDER_CATALOG",
    "FreeAIGatewayRegistry",
    "FreeAIProviderSpec",
    "MongoClusterPool",
    "MongoClusterSlot",
    "NexiCorePolicy",
    "ResilientStorageCoordinator",
    "TelegramBackupFailover",
    "ai_gateway",
    "default_runtime_policy",
    "storage_coordinator",
    "CommandSpec",
    "EvolutionFrameworkBridge",
    "LifecycleManager",
    "LifecyclePhase",
    "MiddlewareContext",
    "MiddlewarePipeline",
    "NexiPlugin",
    "PluginMeta",
    "PluginRegistry",
    "PluginState",
    "RateLimitMiddleware",
    "SafeErrorBoundaryMiddleware",
    "ServiceContainer",
    "TelemetryMiddleware",
    "audit_codebase_architecture",
    "bootstrap_framework",
    "command_router",
    "default_pipeline",
    "event_bus",
    "evolution_bridge",
    "format_framework_report",
    "framework_command",
    "get_framework_dashboard_snapshot",
    "get_performance_snapshot",
    "measure_event_loop_lag_ms",
    "tune_gc_for_low_vcpu",
    "lifecycle_manager",
    "plugin_registry",
    "service_container",
]

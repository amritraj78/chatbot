"""NexiOffline v2.0 — Modular Offline Mode Architecture Framework."""

from nexichat.offline.engine import (
    OFFLINE_FRAMEWORK_VERSION,
    OfflineFrameworkEngine,
    format_offline_framework_report,
    get_offline_framework_snapshot,
    offline_engine,
    offline_pipeline,
    offline_registry,
    run_offline_framework_heal,
)
from nexichat.offline.pipeline import OfflineReplyPipeline, OfflineResult
from nexichat.offline.policy import OfflineModeKind, OfflinePolicy, default_offline_policy
from nexichat.offline.providers import (
    AccurateFactOfflineProvider,
    EvolvedVaultOfflineProvider,
    ModularComposerOfflineProvider,
    OfflineContext,
    OfflineProviderRegistry,
    OfflineReplyProvider,
    SecretaryOfflineProvider,
    SmartContextualOfflineProvider,
    build_default_provider_registry,
)

__all__ = [
    "OFFLINE_FRAMEWORK_VERSION",
    "OfflineModeKind",
    "OfflinePolicy",
    "default_offline_policy",
    "OfflineContext",
    "OfflineReplyProvider",
    "SecretaryOfflineProvider",
    "AccurateFactOfflineProvider",
    "EvolvedVaultOfflineProvider",
    "SmartContextualOfflineProvider",
    "ModularComposerOfflineProvider",
    "OfflineProviderRegistry",
    "build_default_provider_registry",
    "OfflineReplyPipeline",
    "OfflineResult",
    "OfflineFrameworkEngine",
    "offline_engine",
    "offline_pipeline",
    "offline_registry",
    "get_offline_framework_snapshot",
    "format_offline_framework_report",
    "run_offline_framework_heal",
]

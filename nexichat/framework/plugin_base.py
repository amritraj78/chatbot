"""NexiCore Framework — Unified Plugin Base Class, Metadata & Auto-Circuit-Breaker."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

logger = logging.getLogger("nexichat.framework.plugin")


class PluginState(str, Enum):
    REGISTERED = "registered"
    ACTIVE = "active"
    DISABLED = "disabled"
    DEGRADED = "degraded"
    QUARANTINED = "quarantined"


@dataclass
class PluginMeta:
    """Declarative metadata for any NexiCore plugin or discovered legacy module."""

    name: str
    version: str = "1.0.0"
    category: str = "general"
    commands: List[str] = field(default_factory=list)
    description: str = ""
    author: str = "Amrit Raj (@Villanns)"
    auto_heal: bool = True
    enabled: bool = True
    is_legacy: bool = False
    module_path: str = ""


class NexiPlugin:
    """Base contract for modular NexiChat plugins with built-in telemetry & self-healing."""

    MAX_CONSECUTIVE_ERRORS: int = 5

    def __init__(self, meta: PluginMeta):
        self.meta: PluginMeta = meta
        self.state: PluginState = PluginState.ACTIVE if meta.enabled else PluginState.DISABLED
        self._calls: int = 0
        self._errors: int = 0
        self._consecutive_errors: int = 0
        self._heals: int = 0
        self._total_latency_ms: float = 0.0
        self._last_error: str = ""
        self._last_called_ts: float = 0.0
        self._loaded_ts: float = time.time()

    @property
    def name(self) -> str:
        return self.meta.name

    async def on_load(self, app: Any = None) -> None:
        """Called when the plugin is loaded or re-enabled."""
        self.state = PluginState.ACTIVE if self.meta.enabled else PluginState.DISABLED
        self._loaded_ts = time.time()

    async def on_unload(self) -> None:
        """Called when the plugin is disabled or unloaded."""
        self.state = PluginState.DISABLED

    def register_handlers(self, app: Any) -> int:
        """Optional hook to attach Pyrogram/Kurigram handlers dynamically. Returns count attached."""
        return 0

    def health_check(self) -> Dict[str, Any]:
        """Return lightweight health metrics for this plugin."""
        avg_ms = round(self._total_latency_ms / self._calls, 2) if self._calls > 0 else 0.0
        return {
            "name": self.meta.name,
            "version": self.meta.version,
            "category": self.meta.category,
            "state": self.state.value,
            "enabled": self.meta.enabled,
            "auto_heal": self.meta.auto_heal,
            "is_legacy": self.meta.is_legacy,
            "calls": self._calls,
            "errors": self._errors,
            "consecutive_errors": self._consecutive_errors,
            "heals": self._heals,
            "avg_ms": avg_ms,
            "last_error": self._last_error,
        }

    def record_call(self, latency_ms: float = 0.0, *, ok: bool = True, error: Optional[Exception] = None) -> None:
        """Track invocation latency, errors, and automatic quarantine circuit-breaking."""
        self._calls += 1
        self._total_latency_ms += max(0.0, float(latency_ms))
        self._last_called_ts = time.time()
        if ok:
            self._consecutive_errors = 0
            if self.state == PluginState.DEGRADED and self.meta.enabled:
                self.state = PluginState.ACTIVE
            return

        self._errors += 1
        self._consecutive_errors += 1
        self._last_error = f"{type(error).__name__}: {error}"[:160] if error else "unknown_error"
        if self._consecutive_errors >= self.MAX_CONSECUTIVE_ERRORS:
            self.state = PluginState.QUARANTINED
            logger.warning(
                "Plugin '%s' quarantined after %d consecutive errors (%s)",
                self.meta.name,
                self._consecutive_errors,
                self._last_error,
            )
        elif self._consecutive_errors >= 2 and self.state == PluginState.ACTIVE:
            self.state = PluginState.DEGRADED

    def self_heal(self) -> Dict[str, Any]:
        """Autonomous self-healing hook: resets transient error streaks and restores healthy state."""
        healed = False
        prev_state = self.state.value
        if self.meta.auto_heal and self.state in (PluginState.DEGRADED, PluginState.QUARANTINED):
            self._consecutive_errors = 0
            self._last_error = ""
            self.state = PluginState.ACTIVE if self.meta.enabled else PluginState.DISABLED
            self._heals += 1
            healed = True
        return {
            "name": self.meta.name,
            "healed": healed,
            "prev_state": prev_state,
            "new_state": self.state.value,
            "heals": self._heals,
        }

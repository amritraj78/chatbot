"""NexiCore v2.0 — Ordered Startup, Background Service & Graceful Shutdown Orchestrator."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Dict, List, Tuple

logger = logging.getLogger("nexichat.framework.lifecycle")


class LifecyclePhase(str, Enum):
    INIT = "init"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    STOPPED = "stopped"


@dataclass
class _HookEntry:
    name: str
    fn: Callable[[], Any]
    priority: int = 50


class LifecycleManager:
    """Manages ordered startup hooks, tracked services, and error-isolated graceful shutdown."""

    def __init__(self) -> None:
        self.phase: LifecyclePhase = LifecyclePhase.INIT
        self._startup_hooks: List[_HookEntry] = []
        self._shutdown_hooks: List[_HookEntry] = []
        self._started_at: float = 0.0
        self._last_errors: List[str] = []

    def register_startup_hook(self, name: str, fn: Callable[[], Any], *, priority: int = 50) -> None:
        self._startup_hooks = [h for h in self._startup_hooks if h.name != name]
        self._startup_hooks.append(_HookEntry(name=name, fn=fn, priority=int(priority)))
        self._startup_hooks.sort(key=lambda h: (h.priority, h.name))

    def register_shutdown_hook(self, name: str, fn: Callable[[], Any], *, priority: int = 50) -> None:
        self._shutdown_hooks = [h for h in self._shutdown_hooks if h.name != name]
        self._shutdown_hooks.append(_HookEntry(name=name, fn=fn, priority=int(priority)))
        self._shutdown_hooks.sort(key=lambda h: (h.priority, h.name))

    async def run_startup(self) -> Dict[str, Any]:
        self.phase = LifecyclePhase.STARTING
        executed: List[str] = []
        errors: List[Tuple[str, str]] = []
        for hook in list(self._startup_hooks):
            try:
                res = hook.fn()
                if asyncio.iscoroutine(res):
                    await res
                executed.append(hook.name)
            except Exception as ex:
                msg = f"{hook.name}: {type(ex).__name__}: {ex}"[:160]
                errors.append((hook.name, msg))
                self._last_errors.append(msg)
                logger.warning("Lifecycle startup hook failed (%s): %s", hook.name, ex)
        self._last_errors = self._last_errors[-20:]
        self.phase = LifecyclePhase.RUNNING
        self._started_at = time.time()
        return {"phase": self.phase.value, "executed": executed, "errors": errors}

    async def run_shutdown(self) -> Dict[str, Any]:
        self.phase = LifecyclePhase.STOPPING
        executed: List[str] = []
        errors: List[Tuple[str, str]] = []
        for hook in list(self._shutdown_hooks):
            try:
                res = hook.fn()
                if asyncio.iscoroutine(res):
                    await res
                executed.append(hook.name)
            except Exception as ex:
                msg = f"{hook.name}: {type(ex).__name__}: {ex}"[:160]
                errors.append((hook.name, msg))
                self._last_errors.append(msg)
                logger.debug("Lifecycle shutdown hook notice (%s): %s", hook.name, ex)
        self._last_errors = self._last_errors[-20:]
        self.phase = LifecyclePhase.STOPPED
        return {"phase": self.phase.value, "executed": executed, "errors": errors}

    def mark_running(self) -> None:
        self.phase = LifecyclePhase.RUNNING
        if self._started_at <= 0.0:
            self._started_at = time.time()

    def get_status(self) -> Dict[str, Any]:
        return {
            "phase": self.phase.value,
            "startup_hooks": len(self._startup_hooks),
            "shutdown_hooks": len(self._shutdown_hooks),
            "uptime_s": round(max(0.0, time.time() - self._started_at), 1) if self._started_at > 0 else 0.0,
            "recent_errors": list(self._last_errors[-3:]),
        }


lifecycle_manager = LifecycleManager()

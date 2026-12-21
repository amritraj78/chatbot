"""NexiCore v2.0 — Lightweight Thread-Safe Service Container (Dependency Injection)."""

from __future__ import annotations

import threading
from typing import Any, Callable, Dict, List, Optional


class ServiceContainer:
    """Central DI registry replacing ad-hoc cross-module imports with clean service resolution."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._instances: Dict[str, Any] = {}
        self._factories: Dict[str, Callable[[], Any]] = {}

    def register(self, name: str, instance: Any) -> Any:
        key = str(name).strip().lower()
        with self._lock:
            self._instances[key] = instance
            self._factories.pop(key, None)
        return instance

    def register_factory(self, name: str, factory: Callable[[], Any]) -> None:
        key = str(name).strip().lower()
        with self._lock:
            self._factories[key] = factory
            self._instances.pop(key, None)

    def resolve(self, name: str, default: Any = None) -> Any:
        key = str(name).strip().lower()
        with self._lock:
            if key in self._instances:
                return self._instances[key]
            factory = self._factories.get(key)
        if factory is None:
            return default
        inst = factory()
        with self._lock:
            self._instances[key] = inst
        return inst

    def has(self, name: str) -> bool:
        key = str(name).strip().lower()
        with self._lock:
            return key in self._instances or key in self._factories

    def unregister(self, name: str) -> bool:
        key = str(name).strip().lower()
        with self._lock:
            removed = key in self._instances or key in self._factories
            self._instances.pop(key, None)
            self._factories.pop(key, None)
            return removed

    def list_services(self) -> List[str]:
        with self._lock:
            return sorted(set(self._instances.keys()) | set(self._factories.keys()))

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "total": len(set(self._instances.keys()) | set(self._factories.keys())),
                "instantiated": len(self._instances),
                "lazy_factories": len(self._factories),
                "services": self.list_services(),
            }


service_container = ServiceContainer()

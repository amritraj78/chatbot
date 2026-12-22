"""Unified Async AIProvider Interface, Exponential Backoff, Circuit Breaker & Manager (Part 12)."""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


class ProviderNormalizedError(RuntimeError):
    """Normalized provider exception with no sensitive API keys."""

    def __init__(self, provider: str, code: str, message: str) -> None:
        self.provider = provider
        self.code = code
        super().__init__(f"[{provider}:{code}] {message}")


class AIProvider(ABC):
    """Common async contract implemented by all online and offline AI providers."""

    name: str = "base"

    @abstractmethod
    async def generate_reply(self, messages: List[Dict[str, str]], context: Optional[Dict[str, Any]] = None) -> str:
        """Generate a normalized text or structured JSON response."""
        raise NotImplementedError

    @abstractmethod
    async def generate_summary(self, messages: List[Dict[str, str]]) -> str:
        """Generate a concise daily conversation summary."""
        raise NotImplementedError

    @abstractmethod
    async def health_check(self) -> Dict[str, Any]:
        """Probe provider availability cleanly without mutating user data."""
        raise NotImplementedError


@dataclass
class ProviderRuntimeState:
    failures: int = 0
    successes: int = 0
    cooldown_until: float = 0.0
    last_error: str = ""


class ProviderManager:
    """Orchestrates priority order, bounded retries, exponential backoff, circuit breakers, and usage tracking."""

    def __init__(self, providers: Optional[List[AIProvider]] = None) -> None:
        self._providers: List[AIProvider] = list(providers or [])
        self._states: Dict[str, ProviderRuntimeState] = {}

    def register(self, provider: AIProvider) -> None:
        self._providers.append(provider)
        self._states.setdefault(provider.name, ProviderRuntimeState())

    def get_usage_report(self) -> Dict[str, Dict[str, Any]]:
        now = time.monotonic()
        return {
            name: {
                "failures": st.failures,
                "successes": st.successes,
                "circuit_open": st.cooldown_until > now,
                "last_error": st.last_error,
            }
            for name, st in self._states.items()
        }

    def _is_circuit_open(self, name: str) -> bool:
        st = self._states.get(name)
        return bool(st and st.cooldown_until > time.monotonic())

    def _record_success(self, name: str) -> None:
        st = self._states.setdefault(name, ProviderRuntimeState())
        st.successes += 1
        st.failures = 0
        st.cooldown_until = 0.0
        st.last_error = ""

    def _record_failure(self, name: str, err: str) -> None:
        st = self._states.setdefault(name, ProviderRuntimeState())
        st.failures += 1
        st.last_error = str(err)[:120]
        if st.failures >= 3:
            st.cooldown_until = time.monotonic() + min(120.0, 15.0 * st.failures)

    async def generate_with_fallback(
        self,
        messages: List[Dict[str, str]],
        context: Optional[Dict[str, Any]] = None,
        *,
        max_retries_per_provider: int = 1,
    ) -> Dict[str, Any]:
        """Try active providers in configured order with bounded exponential backoff."""
        errors: List[str] = []
        for prov in self._providers:
            if self._is_circuit_open(prov.name):
                continue
            for attempt in range(max(1, int(max_retries_per_provider) + 1)):
                try:
                    out = await prov.generate_reply(messages, context=context)
                    if out and str(out).strip():
                        self._record_success(prov.name)
                        return {"provider": prov.name, "text": str(out).strip(), "errors": errors}
                except Exception as ex:
                    errors.append(f"{prov.name}:{type(ex).__name__}")
                    self._record_failure(prov.name, str(ex))
                    if attempt < max_retries_per_provider:
                        await asyncio.sleep(min(1.5, 0.25 * (2 ** attempt)))
        raise ProviderNormalizedError("manager", "all_failed", "; ".join(errors) or "no providers configured")

"""NexiCore v3.0 — Multi-Provider Free AI Gateway Registry & Circuit Breaker.

Supports zero-cost sign-up AI providers alongside Groq & Gemini using OpenAI-compatible or native APIs:
1. Groq (GROQ_API_KEY / GROQ_API_KEYS)
2. Google Gemini (GEMINI_API_KEY / GEMINI_API_KEYS)
3. Cerebras Cloud (CEREBRAS_API_KEY)
4. SambaNova Cloud (SAMBANOVA_API_KEY)
5. Mistral AI (MISTRAL_API_KEY)
6. OpenRouter :free tier (OPENROUTER_API_KEY)
7. GitHub Models (GITHUB_MODELS_TOKEN)
8. Cloudflare Workers AI (CF_WORKERS_AI_TOKEN)
9. Hugging Face Inference (HF_API_KEY)
10. Cohere Trial (COHERE_API_KEY)
Fallback: NexiOffline v2.0 (100% local, zero-cost, never fails).
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class FreeAIProviderSpec:
    name: str
    env_vars: Tuple[str, ...]
    base_url: str
    default_model: str
    protocol: str = "openai_compat"  # "openai_compat" | "gemini" | "cloudflare" | "cohere"
    priority: int = 50


FREE_AI_PROVIDER_CATALOG: Tuple[FreeAIProviderSpec, ...] = (
    FreeAIProviderSpec(
        name="groq",
        env_vars=("GROQ_API_KEY", "GROQ_API_KEYS"),
        base_url="https://api.groq.com/openai/v1/chat/completions",
        default_model="llama-3.3-70b-versatile",
        priority=10,
    ),
    FreeAIProviderSpec(
        name="gemini",
        env_vars=("GEMINI_API_KEY", "GEMINI_API_KEYS"),
        base_url="https://generativelanguage.googleapis.com/v1beta",
        default_model="gemini-2.5-flash",
        protocol="gemini",
        priority=20,
    ),
    FreeAIProviderSpec(
        name="nvidia_nim",
        env_vars=("NVIDIA_API_KEY", "NVIDIA_API_KEYS"),
        base_url="https://integrate.api.nvidia.com/v1/chat/completions",
        default_model="meta/llama-3.3-70b-instruct",
        priority=22,
    ),
    FreeAIProviderSpec(
        name="cerebras",
        env_vars=("CEREBRAS_API_KEY", "CEREBRAS_API_KEYS"),
        base_url="https://api.cerebras.ai/v1/chat/completions",
        default_model="llama-3.3-70b",
        priority=25,
    ),
    FreeAIProviderSpec(
        name="sambanova",
        env_vars=("SAMBANOVA_API_KEY", "SAMBANOVA_API_KEYS"),
        base_url="https://api.sambanova.ai/v1/chat/completions",
        default_model="Meta-Llama-3.3-70B-Instruct",
        priority=30,
    ),
    FreeAIProviderSpec(
        name="mistral",
        env_vars=("MISTRAL_API_KEY", "MISTRAL_API_KEYS"),
        base_url="https://api.mistral.ai/v1/chat/completions",
        default_model="mistral-small-latest",
        priority=35,
    ),
    FreeAIProviderSpec(
        name="openrouter_free",
        env_vars=("OPENROUTER_API_KEY", "OPENROUTER_API_KEYS"),
        base_url="https://openrouter.ai/api/v1/chat/completions",
        default_model="meta-llama/llama-3.3-70b-instruct:free",
        priority=40,
    ),
    FreeAIProviderSpec(
        name="github_models",
        env_vars=("GITHUB_MODELS_TOKEN", "GITHUB_TOKEN"),
        base_url="https://models.inference.ai.azure.com/chat/completions",
        default_model="gpt-4o-mini",
        priority=45,
    ),
    FreeAIProviderSpec(
        name="cloudflare_ai",
        env_vars=("CLOUDFLARE_AI_ACCOUNTS", "CF_AI_ACCOUNTS", "CF_WORKERS_AI_TOKENS", "CF_WORKERS_AI_TOKEN", "CLOUDFLARE_API_TOKEN"),
        base_url="https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/meta/llama-3.1-8b-instruct-fast",
        default_model="@cf/meta/llama-3.1-8b-instruct-fast",
        protocol="cloudflare",
        priority=55,
    ),
    FreeAIProviderSpec(
        name="huggingface",
        env_vars=("HF_API_KEY", "HUGGINGFACE_API_KEY"),
        base_url="https://router.huggingface.co/v1/chat/completions",
        default_model="Qwen/Qwen2.5-72B-Instruct",
        priority=60,
    ),
    FreeAIProviderSpec(
        name="cohere",
        env_vars=("COHERE_API_KEY",),
        base_url="https://api.cohere.com/v2/chat",
        default_model="command-r-08-2024",
        protocol="cohere",
        priority=65,
    ),
)


@dataclass
class ProviderHealth:
    failures: int = 0
    successes: int = 0
    open_until: float = 0.0
    avg_latency_ms: float = 0.0
    last_error: str = ""


class FreeAIGatewayRegistry:
    """Health-aware, latency-ranked free AI provider registry with circuit breaker failover."""

    def __init__(self, catalog: Tuple[FreeAIProviderSpec, ...] = FREE_AI_PROVIDER_CATALOG) -> None:
        self._catalog: Dict[str, FreeAIProviderSpec] = {p.name: p for p in catalog}
        self._health: Dict[str, ProviderHealth] = {p.name: ProviderHealth() for p in catalog}

    def list_catalog(self) -> List[FreeAIProviderSpec]:
        return sorted(self._catalog.values(), key=lambda p: p.priority)

    def get_configured_keys(self, provider_name: str) -> List[str]:
        spec = self._catalog.get(provider_name)
        if spec is None:
            return []
        keys: List[str] = []
        seen = set()
        for env_key in spec.env_vars:
            raw = os.environ.get(env_key, "")
            for part in str(raw or "").split(","):
                val = part.strip()
                if spec.protocol == "cloudflare" and ":" in val:
                    val = val.split(":", 1)[1].strip()
                if val and val not in seen:
                    seen.add(val)
                    keys.append(val)
        return keys

    def select_ordered_providers(self, *, now: Optional[float] = None, require_key: bool = True) -> List[FreeAIProviderSpec]:
        t = time.monotonic() if now is None else now
        eligible: List[FreeAIProviderSpec] = []
        for spec in self.list_catalog():
            h = self._health[spec.name]
            if t < h.open_until:
                continue
            if require_key and not self.get_configured_keys(spec.name):
                continue
            eligible.append(spec)
        return sorted(eligible, key=lambda s: (self._health[s.name].failures, s.priority, self._health[s.name].avg_latency_ms))

    def record_success(self, provider_name: str, *, latency_ms: float = 0.0) -> None:
        h = self._health.get(provider_name)
        if h is None:
            return
        h.successes += 1
        h.failures = 0
        h.open_until = 0.0
        h.last_error = ""
        if latency_ms > 0.0:
            h.avg_latency_ms = latency_ms if h.avg_latency_ms <= 0.0 else (h.avg_latency_ms * 0.7 + latency_ms * 0.3)

    def record_failure(
        self,
        provider_name: str,
        *,
        error: str = "",
        cooldown_s: Optional[float] = None,
        now: Optional[float] = None,
    ) -> float:
        h = self._health.get(provider_name)
        if h is None:
            return 0.0
        t = time.monotonic() if now is None else now
        h.failures += 1
        h.last_error = str(error or "rate_limit")[:160]
        wait_s = float(cooldown_s) if cooldown_s is not None else min(300.0, 15.0 * (2 ** min(4, h.failures - 1)))
        h.open_until = t + max(5.0, wait_s)
        return wait_s

    def get_snapshot(self, now: Optional[float] = None) -> Dict[str, Any]:
        t = time.monotonic() if now is None else now
        configured = [s.name for s in self.list_catalog() if self.get_configured_keys(s.name)]
        available = [s.name for s in self.select_ordered_providers(now=t, require_key=True)]
        return {
            "catalog_total": len(self._catalog),
            "configured_providers": configured,
            "available_providers": available,
            "fallback": "nexioffline_v2",
        }


ai_gateway = FreeAIGatewayRegistry()

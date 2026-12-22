"""Local Hardware-Aware Ollama Model Recommendation & Health Inspector (Part 13)."""

from __future__ import annotations

import os
from typing import Any, Dict

from nexichat.ai.ollama_provider import OllamaProvider


def select_recommended_local_model(*, available_ram_mb: int = 512) -> str:
    """Choose a conservative small model tag when hardware RAM is tight; never downloads automatically."""
    configured = (os.getenv("OLLAMA_MODEL") or "").strip()
    if configured:
        return configured
    if int(available_ram_mb) <= 1024:
        return "qwen2.5:0.5b"
    if int(available_ram_mb) <= 4096:
        return "qwen2.5:1.5b"
    return "llama3.2:3b"


async def probe_local_ai_status() -> Dict[str, Any]:
    """Check whether external/local Ollama inference is ready or offline."""
    prov = OllamaProvider()
    health = await prov.health_check()
    health["recommended_low_ram_model"] = select_recommended_local_model()
    return health

"""Groq AIProvider Adapter (Part 12)."""

from __future__ import annotations

import os
from typing import Optional

from nexichat.ai.openai_provider import OpenAIProvider


class GroqProvider(OpenAIProvider):
    """Unified AIProvider interface for Groq LPU Chat Completions."""

    name = "groq"

    def __init__(self, *, api_key: Optional[str] = None, model: Optional[str] = None, timeout_s: float = 8.0) -> None:
        key = (api_key or os.getenv("GROQ_API_KEY") or "").strip()
        mdl = (model or os.getenv("GROQ_MODEL") or "llama-3.3-70b-versatile").strip()
        super().__init__(
            api_key=key,
            base_url="https://api.groq.com/openai/v1/chat/completions",
            model=mdl,
            timeout_s=timeout_s,
            provider_name="groq",
        )

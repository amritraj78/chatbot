"""OpenAI / OpenAI-Compatible Provider Implementation (Part 12)."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional

import requests

from nexichat.ai.provider_manager import AIProvider, ProviderNormalizedError

_HTTP_SESSION = requests.Session()


class OpenAIProvider(AIProvider):
    """Lightweight async OpenAI Chat Completions provider reading credentials solely from env."""

    name = "openai"

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        base_url: str = "https://api.openai.com/v1/chat/completions",
        model: Optional[str] = None,
        timeout_s: float = 10.0,
        provider_name: str = "openai",
    ) -> None:
        self.name = provider_name
        self._api_key = (api_key or os.getenv("OPENAI_API_KEY") or "").strip()
        self.base_url = base_url.strip()
        self.model = (model or os.getenv("OPENAI_MODEL") or "gpt-4o-mini").strip()
        self.timeout_s = float(timeout_s)

    def _post_sync(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        resp = _HTTP_SESSION.post(
            self.base_url,
            headers={"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=self.timeout_s,
        )
        if resp.status_code == 429:
            raise ProviderNormalizedError(self.name, "rate_limit", "HTTP 429 rate limited")
        if resp.status_code >= 400:
            raise ProviderNormalizedError(self.name, f"http_{resp.status_code}", "upstream error")
        return resp.json()

    async def generate_reply(self, messages: List[Dict[str, str]], context: Optional[Dict[str, Any]] = None) -> str:
        if not self._api_key:
            raise ProviderNormalizedError(self.name, "missing_key", "API key not configured")
        max_tokens = int((context or {}).get("max_tokens") or 220)
        try:
            body = await asyncio.wait_for(
                asyncio.to_thread(
                    self._post_sync,
                    {"model": self.model, "messages": messages, "temperature": 0.7, "max_tokens": max_tokens},
                ),
                timeout=max(1.0, float(getattr(self, "timeout_s", getattr(self, "timeout", 15.0)) or 15.0)) + 5.0,
            )
        except asyncio.TimeoutError as exc:
            raise ProviderNormalizedError(self.name, "timeout", "OpenAI-compatible request timed out") from exc
        choices = body.get("choices") if isinstance(body, dict) else None
        first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        msg = first.get("message") if isinstance(first.get("message"), dict) else {}
        txt = str(msg.get("content") or "").strip()
        if not txt:
            raise ProviderNormalizedError(self.name, "empty_response", "no content")
        return txt

    async def generate_summary(self, messages: List[Dict[str, str]]) -> str:
        summary_msgs = list(messages) + [{"role": "user", "content": "Summarize key points in <=35 words."}]
        return await self.generate_reply(summary_msgs, context={"max_tokens": 90})

    async def health_check(self) -> Dict[str, Any]:
        return {"provider": self.name, "configured": bool(self._api_key), "model": self.model}

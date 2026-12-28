"""Lightweight Local / Remote Ollama AIProvider Adapter (Part 13)."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional

import requests

from nexichat.ai.provider_manager import AIProvider, ProviderNormalizedError

_OLLAMA_SESSION = requests.Session()


class OllamaProvider(AIProvider):
    """
    Lightweight HTTP integration for Ollama offline/local inference.
    Checks health cleanly without auto-downloading large weights on 512MB Koyeb containers.
    """

    name = "ollama"

    def __init__(
        self,
        *,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout_s: float = 12.0,
    ) -> None:
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL") or "").strip().rstrip("/")
        self.model = (model or os.getenv("OLLAMA_MODEL") or "qwen2.5:1.5b").strip()
        self.timeout_s = float(timeout_s)

    def _validate_base_url(self) -> None:
        import urllib.parse
        parsed = urllib.parse.urlparse(self.base_url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in ("http", "https") or not host:
            raise ValueError("Invalid Ollama base URL")
        if host not in ("127.0.0.1", "localhost", "::1"):
            from nexichat.utils.http_safety import validate_outbound_url
            validate_outbound_url(self.base_url)

    def _check_sync(self) -> Dict[str, Any]:
        if not self.base_url:
            return {"provider": self.name, "available": False, "reason": "OLLAMA_BASE_URL not configured", "model": self.model}
        try:
            self._validate_base_url()
            resp = _OLLAMA_SESSION.get(f"{self.base_url}/api/tags", timeout=min(3.0, self.timeout_s), allow_redirects=False)
            if resp.status_code != 200:
                return {"provider": self.name, "available": False, "reason": f"HTTP {resp.status_code}", "model": self.model}
            models = [m.get("name") for m in (resp.json().get("models") or []) if isinstance(m, dict)]
            return {"provider": self.name, "available": True, "installed_models": models, "model": self.model}
        except Exception as ex:
            return {"provider": self.name, "available": False, "reason": type(ex).__name__, "model": self.model}

    def _chat_sync(self, messages: List[Dict[str, str]]) -> str:
        self._validate_base_url()
        resp = _OLLAMA_SESSION.post(
            f"{self.base_url}/api/chat",
            json={"model": self.model, "messages": messages, "stream": False},
            timeout=self.timeout_s,
            allow_redirects=False,
        )
        if resp.status_code >= 400:
            raise ProviderNormalizedError(self.name, f"http_{resp.status_code}", "Ollama endpoint error")
        body = resp.json()
        msg = body.get("message") if isinstance(body, dict) and isinstance(body.get("message"), dict) else {}
        txt = str(msg.get("content") or "").strip()
        if not txt:
            raise ProviderNormalizedError(self.name, "empty_response", "empty Ollama output")
        return txt

    async def generate_reply(self, messages: List[Dict[str, str]], context: Optional[Dict[str, Any]] = None) -> str:
        if not self.base_url:
            raise ProviderNormalizedError(self.name, "unavailable", "Ollama URL not configured")
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._chat_sync, messages),
                timeout=max(1.0, float(getattr(self, "timeout_s", getattr(self, "timeout", 15.0)) or 15.0)) + 5.0,
            )
        except asyncio.TimeoutError as exc:
            raise ProviderNormalizedError(self.name, "timeout", "Ollama request timed out") from exc

    async def generate_summary(self, messages: List[Dict[str, str]]) -> str:
        msgs = list(messages) + [{"role": "user", "content": "Summarize key points in <=35 words."}]
        return await self.generate_reply(msgs)

    async def health_check(self) -> Dict[str, Any]:
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._check_sync), timeout=10.0)
        except asyncio.TimeoutError:
            return {"provider": self.name, "configured": True, "reachable": False, "error": "timeout"}

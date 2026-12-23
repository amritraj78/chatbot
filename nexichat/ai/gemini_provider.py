"""Google Gemini AIProvider Adapter (Part 12)."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional

import requests

from nexichat.ai.provider_manager import AIProvider, ProviderNormalizedError

_GEMINI_SESSION = requests.Session()


class GeminiProvider(AIProvider):
    """Unified AIProvider interface for Google Gemini API."""

    name = "gemini"

    def __init__(self, *, api_key: Optional[str] = None, model: str = "gemini-2.5-flash", timeout_s: float = 10.0) -> None:
        self._api_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
        self.model = model
        self.timeout_s = float(timeout_s)

    def _call_sync(self, prompt_text: str, max_tokens: int) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        resp = _GEMINI_SESSION.post(
            url,
            headers={"Content-Type": "application/json", "x-goog-api-key": self._api_key},
            json={
                "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
                "generationConfig": {"maxOutputTokens": max_tokens, "thinkingConfig": {"thinkingBudget": 0}},
            },
            timeout=self.timeout_s,
        )
        if resp.status_code == 429:
            raise ProviderNormalizedError(self.name, "rate_limit", "HTTP 429 rate limited")
        if resp.status_code >= 400:
            raise ProviderNormalizedError(self.name, f"http_{resp.status_code}", "Gemini upstream error")
        body = resp.json()
        if not isinstance(body, dict):
            return ""
        cands = body.get("candidates")
        first = cands[0] if isinstance(cands, list) and cands and isinstance(cands[0], dict) else {}
        content = first.get("content")
        parts = content.get("parts") if isinstance(content, dict) and isinstance(content.get("parts"), list) else []
        return "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()

    async def generate_reply(self, messages: List[Dict[str, str]], context: Optional[Dict[str, Any]] = None) -> str:
        if not self._api_key:
            raise ProviderNormalizedError(self.name, "missing_key", "GEMINI_API_KEY not configured")
        joined = "\n".join(f"{m.get('role', 'user')}: {m.get('content', '')}" for m in messages[-20:])
        max_tokens = int((context or {}).get("max_tokens") or 220)
        try:
            txt = await asyncio.wait_for(
                asyncio.to_thread(self._call_sync, joined, max_tokens),
                timeout=max(1.0, float(getattr(self, "timeout_s", getattr(self, "timeout", 15.0)) or 15.0)) + 5.0,
            )
        except asyncio.TimeoutError as exc:
            raise ProviderNormalizedError(self.name, "timeout", "Gemini request timed out") from exc
        if not txt:
            raise ProviderNormalizedError(self.name, "empty_response", "empty Gemini output")
        return txt

    async def generate_summary(self, messages: List[Dict[str, str]]) -> str:
        msgs = list(messages) + [{"role": "user", "content": "Summarize key discussion points in <=35 words."}]
        return await self.generate_reply(msgs, context={"max_tokens": 90})

    async def health_check(self) -> Dict[str, Any]:
        return {"provider": self.name, "configured": bool(self._api_key), "model": self.model}

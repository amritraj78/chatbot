"""Unified Online -> Ollama -> History-Grounded Offline Failover Chain (Parts 12 & 13)."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from nexichat.ai.gemini_provider import GeminiProvider
from nexichat.ai.groq_provider import GroqProvider
from nexichat.ai.offline_fallback import generate_grounded_offline_reply
from nexichat.ai.ollama_provider import OllamaProvider
from nexichat.ai.openai_provider import OpenAIProvider
from nexichat.ai.provider_manager import ProviderManager, ProviderNormalizedError


def build_default_provider_manager() -> ProviderManager:
    """Assemble configured AI providers in configurable priority order without hardcoded keys."""
    mgr = ProviderManager()
    priority_csv = (os.getenv("AI_PROVIDER_PRIORITY") or "groq,gemini,openai,ollama").lower()
    for name in [p.strip() for p in priority_csv.split(",") if p.strip()]:
        if name == "groq" and os.getenv("GROQ_API_KEY"):
            mgr.register(GroqProvider())
        elif name == "gemini" and os.getenv("GEMINI_API_KEY"):
            mgr.register(GeminiProvider())
        elif name == "openai" and os.getenv("OPENAI_API_KEY"):
            mgr.register(OpenAIProvider())
        elif name == "ollama" and os.getenv("OLLAMA_BASE_URL"):
            mgr.register(OllamaProvider())
    return mgr


async def resolve_with_provider_fallback(
    user_id: int,
    user_text: str,
    messages: List[Dict[str, str]],
    *,
    provider_manager: Optional[ProviderManager] = None,
    user_name: str = "Friend",
    chat_id: int = 0,
    include_dm: bool = True,
    bot_id: Optional[Any] = None,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute online -> local Ollama -> 14-day history-grounded offline fallback safely."""
    mgr = provider_manager or build_default_provider_manager()
    try:
        online_res = await mgr.generate_with_fallback(messages, context=context)
        return {"provider": online_res["provider"], "text": online_res["text"], "offline": False}
    except ProviderNormalizedError:
        offline_hit = generate_grounded_offline_reply(
            user_id,
            user_text,
            user_name=user_name,
            chat_id=chat_id,
            include_dm=include_dm,
            bot_id=bot_id,
        )
        if offline_hit and offline_hit.get("text"):
            return {"provider": offline_hit.get("source", "offline"), "text": offline_hit["text"], "offline": True}
        return {"provider": "offline_minimal", "text": "haan bolo kya baat hai", "offline": True}

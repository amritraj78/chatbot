"""Smart AI provider quota routing for live user chats vs background surplus jobs."""

from __future__ import annotations

from typing import List, Optional, Tuple


def rank_ai_providers(
    *,
    has_gemini: bool,
    gemini_avail: bool,
    gemini_used: float,
    has_groq: bool,
    groq_avail: bool,
    groq_used: float,
    has_nvidia: bool,
    nvidia_used: float,
    has_cf: bool,
    cf_used: float,
    extra_providers: Optional[List[Tuple[str, float]]] = None,
    call_purpose: str = "live",
) -> List[Tuple[float, int, str]]:
    """
    Order active AI providers cleanly by workload purpose:
    - 'live': prefer low-latency Groq/Gemini while quota is healthy, then fallback cleanly.
    - 'background': burn Cloudflare/NVIDIA surplus first so live Groq/Gemini stays fast for chats.
    """
    purpose = (call_purpose or "live").strip().lower()
    ranked: List[Tuple[float, int, str]] = []

    if purpose == "background":
        bg_surplus: List[Tuple[float, int, str]] = []
        if has_cf:
            bg_surplus.append((cf_used, 0, "cloudflare_ai"))
        if has_nvidia:
            bg_surplus.append((nvidia_used, 1, "nvidia"))
        for extra_idx, (pname, p_used) in enumerate(extra_providers or (), start=2):
            bg_surplus.append((p_used, extra_idx, pname))
        # S3-13: Exclude live-chat providers (groq/gemini) from background jobs when
        # healthy non-live surplus providers exist so background work never starves live chats.
        healthy_bg_surplus = any(used < 95.0 for used, _, _ in bg_surplus)
        ranked.extend(bg_surplus)
        if not healthy_bg_surplus:
            if has_groq:
                ranked.append(((groq_used + 35.0) if groq_avail else 999.0, 20, "groq"))
            if has_gemini:
                ranked.append(((gemini_used + 35.0) if gemini_avail else 999.0, 21, "gemini"))
        ranked.sort(key=lambda item: (item[0], item[1]))
        return ranked

    # Live user conversations: prioritize speed + quota balance, avoiding slow Cloudflare when Groq/Gemini are healthy
    fast_live_healthy = (has_gemini and gemini_avail and gemini_used < 85.0) or (
        has_groq and groq_avail and groq_used < 85.0
    )
    if has_gemini:
        ranked.append((gemini_used if gemini_avail else 999.0, 0, "gemini"))
    if has_groq:
        ranked.append((groq_used if groq_avail else 999.0, 1, "groq"))
    if has_nvidia:
        ranked.append((nvidia_used + (12.0 if fast_live_healthy else 0.0), 2, "nvidia"))
    if has_cf:
        ranked.append((cf_used + (45.0 if fast_live_healthy else 0.0), 3, "cloudflare_ai"))
    for extra_idx, (pname, p_used) in enumerate(extra_providers or (), start=4):
        ranked.append((p_used + (15.0 if fast_live_healthy else 0.0), extra_idx, pname))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return ranked


def rank_distill_provider_order(call_purpose: str = "background") -> Tuple[str, ...]:
    """Return provider preference order for background memory summarization."""
    if (call_purpose or "background").strip().lower() == "live":
        return ("groq", "gemini", "nvidia", "cloudflare_ai")
    return ("cloudflare_ai", "nvidia", "groq", "gemini")

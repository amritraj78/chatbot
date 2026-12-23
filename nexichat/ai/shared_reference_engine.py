"""Inside Joke & Shared Reference Retrieval Engine with Anti-Overuse Cooldown (Master V3 #7)."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

_WORD_RE = re.compile(r"[a-zA-Z0-9\u0900-\u097F]{3,}")
_STOPWORDS = frozenset({
    "hai", "haan", "kya", "nahi", "nhi", "the", "and", "for", "you", "with",
    "that", "this", "arey", "yaar", "acha", "achha", "theek", "tum", "aap",
})


class SharedReferenceEngine:
    """Retrieves relevant recurring topics, jokes, or preferences from 14-day history with provenance & cooldown."""

    def __init__(self, *, reuse_cooldown_s: float = 600.0) -> None:
        self._reuse_cooldown_s = max(30.0, float(reuse_cooldown_s))
        self._last_surfaced: Dict[Tuple[int, str], float] = {}

    def clear_user(self, user_id: int) -> None:
        uid = int(user_id or 0)
        for k in [key for key in self._last_surfaced if key[0] == uid]:
            self._last_surfaced.pop(k, None)

    def _tokens(self, text: str) -> set[str]:
        return {w.lower() for w in _WORD_RE.findall(str(text or "")) if w.lower() not in _STOPWORDS}

    def find_relevant_references(
        self,
        user_id: int,
        current_text: str,
        history_entries: Sequence[Dict[str, Any]],
        *,
        max_results: int = 2,
        now_ts: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """Match current turn against 14-day history with confidence scores, provenance, and overuse cooldown."""
        now = float(now_ts if now_ts is not None else time.time())
        uid = int(user_id or 0)
        cur_toks = self._tokens(current_text)
        if not cur_toks or not history_entries:
            return []

        scored: List[Dict[str, Any]] = []
        for idx, entry in enumerate(history_entries):
            if not isinstance(entry, dict):
                continue
            htxt = str(entry.get("text") or "").strip()
            if not htxt:
                continue
            htoks = self._tokens(htxt)
            overlap = cur_toks & htoks
            if not overlap:
                continue
            ref_key = f"ref:{sorted(overlap)[0]}"
            last_used = self._last_surfaced.get((uid, ref_key), 0.0)
            if last_used and (now - last_used) < self._reuse_cooldown_s:
                continue
            conf = round(min(0.95, 0.45 + 0.20 * len(overlap)), 3)
            scored.append({
                "reference_key": ref_key,
                "excerpt": htxt[:140],
                "source_message_id": int(entry.get("message_id") or idx + 1),
                "matched_tokens": sorted(overlap)[:5],
                "confidence": conf,
            })

        scored.sort(key=lambda x: x["confidence"], reverse=True)
        selected = scored[: max(1, int(max_results))]
        for item in selected:
            self._last_surfaced[(uid, item["reference_key"])] = now
        if len(self._last_surfaced) > 3000:
            for old_k in list(self._last_surfaced.keys())[:500]:
                self._last_surfaced.pop(old_k, None)
        return selected


shared_reference_engine = SharedReferenceEngine()

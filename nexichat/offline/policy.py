"""NexiOffline v2.0 — Immutable Offline Mode Policy & Invariants."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Dict, List


class OfflineModeKind(str, Enum):
    """Operational modes for the offline reply engine."""

    AUTO = "auto"
    MANUAL_OFFLINE = "manual_offline"
    API_OUTAGE_FALLBACK = "api_outage_fallback"


@dataclass(frozen=True)
class OfflinePolicy:
    """
    Immutable policy governing NexiOffline v2.0 behavior on Koyeb Free Tier
    (0.1 vCPU / 512 MB RAM):
      - Strictly text-only replies (no TTS/voice synthesis).
      - Preserves per-user chat memory & mood awareness even offline.
      - Caps vault size and reply verbosity to keep latency sub-millisecond.
    """

    text_only_mode: bool = True
    preserve_per_user_chat_memory: bool = True
    auto_distill_online_replies: bool = True
    reject_time_contradictions: bool = True
    max_vault_entries: int = 1200
    max_reply_words: int = 32
    provider_quarantine_threshold: int = 5

    def validate(self) -> List[str]:
        """Return a list of policy invariant violations (empty list means valid)."""
        errors: List[str] = []
        if not self.text_only_mode:
            errors.append("text_only_mode must remain True")
        if not self.preserve_per_user_chat_memory:
            errors.append("preserve_per_user_chat_memory must remain True")
        if self.max_vault_entries < 100 or self.max_vault_entries > 5000:
            errors.append("max_vault_entries must be within [100, 5000] for Koyeb 512 MB RAM")
        if self.max_reply_words < 8 or self.max_reply_words > 80:
            errors.append("max_reply_words must be within [8, 80]")
        if self.provider_quarantine_threshold < 2:
            errors.append("provider_quarantine_threshold must be >= 2")
        return errors

    def enforce_reply_constraints(self, text: str) -> str:
        """Apply word-cap and whitespace cleanup to any offline reply."""
        clean = " ".join(str(text or "").split()).strip()
        if not clean:
            return ""
        words = clean.split()
        if len(words) > self.max_reply_words:
            clean = " ".join(words[: self.max_reply_words]).rstrip(",;:-")
        return clean

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


default_offline_policy = OfflinePolicy()

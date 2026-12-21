"""NexiUserbot v2.0 — Hard Safety, Continuity & Realism Policies for Telegram + Instagram Userbots."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict


class UserbotPlatform(str, Enum):
    TELEGRAM = "telegram"
    INSTAGRAM = "instagram"


@dataclass(frozen=True)
class UserbotPolicy:
    """Immutable safety & UX invariants enforced across all Userbot accounts."""

    reply_markup_allowed: bool = False
    owner_manual_reply_mutes_userbot: bool = False
    text_only_mode: bool = True
    respect_instagram_challenge_pause: bool = True
    preserve_seen_typing_cadence: bool = True
    max_dm_chars: int = 240

    def enforce_safe_send_kwargs(self, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        """Return a sanitized copy of send kwargs guaranteeing reply_markup is never attached on userbots."""
        clean = dict(kwargs or {})
        if not self.reply_markup_allowed:
            clean.pop("reply_markup", None)
        return clean

    def to_dict(self) -> Dict[str, Any]:
        return {
            "reply_markup_allowed": self.reply_markup_allowed,
            "owner_manual_reply_mutes_userbot": self.owner_manual_reply_mutes_userbot,
            "text_only_mode": self.text_only_mode,
            "respect_instagram_challenge_pause": self.respect_instagram_challenge_pause,
            "preserve_seen_typing_cadence": self.preserve_seen_typing_cadence,
            "max_dm_chars": self.max_dm_chars,
        }


default_userbot_policy = UserbotPolicy()

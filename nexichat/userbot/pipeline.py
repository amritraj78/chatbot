"""NexiUserbot v2.0 — 4-Stage Userbot DM Processing Pipeline (Normalize -> Shield -> Humanize -> Pace)."""

from __future__ import annotations

from typing import Any, Dict, Iterable, Optional

from nexichat.userbot.policy import UserbotPolicy, default_userbot_policy


class UserbotMessagePipeline:
    """Unified 4-stage DM processing pipeline for Telegram ID Userbots & Instagram Userbot."""

    def __init__(self, policy: Optional[UserbotPolicy] = None) -> None:
        self.policy: UserbotPolicy = policy or default_userbot_policy
        self._processed_total: int = 0
        self._quarantined_skips: int = 0

    def normalize_input(self, text: str, *, addressee_gender: str = "male") -> str:
        """Stage 1: Normalize Hinglish shorthand/typos cleanly."""
        out = str(text or "").strip()
        try:
            from nexichat.ai.userbot_humanizer import normalize_hinglish_chat_input

            out = str(normalize_hinglish_chat_input(out, addressee_gender=addressee_gender))
        except Exception:
            pass
        try:
            from nexichat.ai.runtime.human_naturalness import normalize_extra_hinglish

            out = normalize_extra_hinglish(out)
        except Exception:
            pass
        return out

    def check_peer_gate(self, bot_id: Any, peer_user_id: int) -> Dict[str, Any]:
        """Stage 2: Check peer quarantine & adaptive anti-ban pace multiplier."""
        quarantined = False
        pace_mult = 1.0
        try:
            from nexichat.healing.userbot_evolution import (
                get_userbot_adaptive_pace_multiplier,
                is_userbot_peer_quarantined,
            )

            quarantined = bool(is_userbot_peer_quarantined(bot_id, int(peer_user_id)))
            pace_mult = float(get_userbot_adaptive_pace_multiplier(bot_id) or 1.0)
        except Exception:
            pass
        if quarantined:
            self._quarantined_skips += 1
        return {"allowed": not quarantined, "quarantined": quarantined, "pace_multiplier": round(pace_mult, 2)}

    def humanize_output(
        self,
        reply_text: str,
        *,
        user_text: str = "",
        recent_texts: Iterable[str] = (),
    ) -> str:
        """Stage 3: Flatten robotic lists, condense walls, vary openers, and enforce persona guard."""
        text = str(reply_text or "").strip()
        if not text:
            return ""
        try:
            from nexichat.ai.userbot_humanizer import (
                condense_long_dm_wall,
                diversify_overused_cliches,
                flatten_ai_lists_in_dm,
            )

            text = flatten_ai_lists_in_dm(text, user_text=user_text)
            text = condense_long_dm_wall(text, user_text=user_text, max_chars=self.policy.max_dm_chars)
            text = diversify_overused_cliches(text, recent_texts=recent_texts)
        except Exception:
            pass
        try:
            from nexichat.ai.runtime.human_naturalness import polish_human_girl_reply

            text = polish_human_girl_reply(text, user_text=user_text, recent_replies=recent_texts)
        except Exception:
            pass
        self._processed_total += 1
        return text

    def compute_typing_delay(self, base_delay_s: float, reply_text: str = "", pace_multiplier: float = 1.0) -> float:
        """Stage 4: Compute natural human typing delay honoring seen/typing cadence & pace multiplier."""
        delay = max(0.2, float(base_delay_s or 1.0))
        try:
            from nexichat.healing.userbot_shield import enhance_typing_delay

            delay = float(enhance_typing_delay(delay, reply_text=reply_text))
        except Exception:
            pass
        return round(min(25.0, delay * max(0.5, float(pace_multiplier or 1.0))), 2)

    def sanitize_send_kwargs(self, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        return self.policy.enforce_safe_send_kwargs(kwargs)

    def get_stats(self) -> Dict[str, int]:
        return {
            "processed_total": self._processed_total,
            "quarantined_skips": self._quarantined_skips,
        }


userbot_pipeline = UserbotMessagePipeline()

"""Contextual Telegram Reaction Decision, Policy & Safe Execution Engine (Master V2 Part 5)."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, Optional, Set

from nexichat.ai.reaction_manager import ReactionManager
from nexichat.ai.reaction_policy import (
    SUPPORTED_TELEGRAM_REACTIONS,
    load_reaction_policy,
)
from nexichat.ai.reaction_selector import select_reaction_candidate

logger = logging.getLogger(__name__)


class ContextualReactionEngine:
    """Composes ReactionPolicy, ReactionSelector, and ReactionManager to execute safe Pyrogram reactions."""

    def __init__(self, policy: Optional[Dict[str, Any]] = None) -> None:
        self.policy: Dict[str, Any] = load_reaction_policy(policy)
        self.manager = ReactionManager()

    def set_user_reactions_enabled(self, user_id: int, enabled: bool, *, bot_id: int = 0) -> None:
        self.manager.set_user_enabled(user_id, enabled, bot_id=int(bot_id or 0))

    def is_user_reactions_enabled(self, user_id: int, *, bot_id: int = 0) -> bool:
        return self.manager.is_user_enabled(user_id, bot_id=int(bot_id or 0))

    def clear_user_state(self, user_id: int, *, bot_id: Optional[int] = None) -> None:
        self.manager.clear_user_state(user_id, bot_id=bot_id)

    def evaluate_turn_reaction(
        self,
        turn_analysis: Dict[str, Any],
        *,
        user_id: int,
        chat_id: int,
        bot_id: int = 0,
        now_ts: Optional[float] = None,
        allowlist: Optional[Set[str]] = None,
    ) -> Dict[str, Any]:
        """Independently decide whether a contextual reaction is justified for this logical turn."""
        now = float(now_ts if now_ts is not None else time.time())
        if not self.policy.get("enabled", True) or int(self.policy.get("max_per_turn", 1)) <= 0:
            return {"should_react": False, "emoji": "", "target_message_id": 0, "reason": "disabled_globally"}

        uid = int(user_id or 0)
        cid = int(chat_id or 0)
        bid = int(bot_id or 0)
        if uid and not self.manager.is_user_enabled(uid, bot_id=bid):
            return {"should_react": False, "emoji": "", "target_message_id": 0, "reason": "user_opted_out"}

        candidate = select_reaction_candidate(
            turn_analysis,
            min_confidence=float(self.policy.get("min_confidence", 0.70)),
            allowlist=allowlist,
        )
        target_mid = int(candidate.get("target_message_id") or 0)
        if target_mid > 0 and self.manager.has_reacted(cid, target_mid, bot_id=bid):
            return {"should_react": False, "emoji": "", "target_message_id": target_mid, "reason": "duplicate_reaction"}

        if not candidate.get("eligible"):
            return {
                "should_react": False,
                "emoji": "",
                "target_message_id": target_mid,
                "reason": str(candidate.get("reason") or "ineligible"),
            }

        rate_block = self.manager.check_rate_limit(uid, now, self.policy, bot_id=bid)
        if rate_block:
            return {"should_react": False, "emoji": "", "target_message_id": target_mid, "reason": rate_block}

        return {
            "should_react": True,
            "emoji": str(candidate["emoji"]),
            "target_message_id": target_mid,
            "confidence": float(candidate.get("confidence", 0.0)),
            "reason": "approved",
        }

    async def send_contextual_reaction(
        self,
        client: Any,
        chat_id: int,
        decision: Dict[str, Any],
        *,
        user_id: int = 0,
        bot_id: int = 0,
        now_ts: Optional[float] = None,
    ) -> bool:
        """Execute Telegram reaction safely; API errors never raise or block the textual reply."""
        if not decision or not decision.get("should_react"):
            return False
        uid = int(user_id or 0)
        bid = int(bot_id or 0)
        if uid and not self.manager.is_user_enabled(uid, bot_id=bid):
            return False
        emoji = str(decision.get("emoji") or "").strip()
        target_mid = int(decision.get("target_message_id") or 0)
        if not emoji or target_mid <= 0 or client is None or not hasattr(client, "send_reaction"):
            return False
        now = float(now_ts if now_ts is not None else time.time())
        try:
            await asyncio.wait_for(
                client.send_reaction(chat_id=chat_id, message_id=target_mid, emoji=emoji),
                timeout=4.0,
            )
            self.manager.record_sent(
                user_id=int(user_id or 0),
                chat_id=int(chat_id),
                message_id=target_mid,
                emoji=emoji,
                now=now,
                window_seconds=float(self.policy.get("window_seconds", 300.0)),
                bot_id=bid,
            )
            return True
        except Exception as exc:
            logger.debug("Contextual Telegram reaction skipped safely (%s)", type(exc).__name__)
            return False


__all__ = [
    "ContextualReactionEngine",
    "SUPPORTED_TELEGRAM_REACTIONS",
    "contextual_reaction_engine",
]

contextual_reaction_engine = ContextualReactionEngine()

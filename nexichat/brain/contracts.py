"""NexiCore v4.0 — Clean Micro-Kernel Contracts for Plug-and-Play Brain Stages.

Every brain capability (UserGraph signals, 3-Level Pyramid Memory, IST Daily Routine,
Routine Cooldown Lock, Offline Vector Recall) implements a tiny, isolated stage contract.
Editing or disabling one stage can NEVER break or crash any other stage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class BrainTurnInput:
    """Immutable-style input envelope passed into NexiBrainPipeline stages."""

    user_id: int
    user_text: str
    user_name: str = ""
    rel_stage: str = "new"
    lang: str = "hinglish"
    is_group: bool = False
    bot_id: int = 0
    chat_id: int = 0
    group_title: Optional[str] = None
    recent_bot_replies: List[str] = field(default_factory=list)
    now_ts: Optional[float] = None


@dataclass
class BrainTurnOutput:
    """Aggregated safe output produced by NexiBrainPipeline."""

    context_hint: str = ""
    offline_candidate: Optional[str] = None
    locked_topics: List[str] = field(default_factory=list)
    stages_executed: List[str] = field(default_factory=list)
    stages_skipped: List[str] = field(default_factory=list)


@dataclass
class BrainStageSpec:
    """Declarative plug-and-play stage descriptor with automatic fault quarantine."""

    name: str
    phase: str  # "pre_reply" | "offline_recall" | "post_reply"
    handler: Callable[..., Any]
    description: str = ""
    enabled: bool = True
    max_consecutive_errors: int = 3
    consecutive_errors: int = 0
    quarantined: bool = False
    last_error: str = ""

    def to_status(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "phase": self.phase,
            "enabled": self.enabled,
            "quarantined": self.quarantined,
            "errors": self.consecutive_errors,
            "description": self.description,
        }


def send_stage_isolation_alert_async(stage_name: str, error_text: str) -> None:
    """Best-effort one-time owner alert when a brain pipeline stage is isolated (Point 14)."""
    try:
        from config import OWNER_ID
        import nexichat as _nx
        app = getattr(_nx, "nexichat", None)
        if app is not None and OWNER_ID:
            from nexichat.utils.tg_compat import track_task
            msg = f"⚠️ NexiBrainPipeline isolated faulty stage `{stage_name}`: {error_text[:160]}"
            track_task(app.send_message(int(OWNER_ID), msg), name="pipeline_isolation_alert")
    except Exception:
        pass

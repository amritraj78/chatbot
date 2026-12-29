"""NexiUserbot v2.0 — Multi-Platform Userbot Structure Framework (Policy, Pipeline, Adapters, Engine)."""

from nexichat.userbot.adapters import (
    BaseUserbotAdapter,
    InstagramUserbotAdapter,
    TelegramUserbotAdapter,
)
from nexichat.userbot.catchup_policy import UserbotCatchupPolicy, userbot_catchup_policy
from nexichat.userbot.engine import (
    UserbotFrameworkEngine,
    format_userbot_framework_report,
    get_userbot_framework_snapshot,
    userbot_engine,
)
from nexichat.userbot.pipeline import UserbotMessagePipeline, userbot_pipeline
from nexichat.userbot.policy import UserbotPlatform, UserbotPolicy, default_userbot_policy

__all__ = [
    "BaseUserbotAdapter",
    "InstagramUserbotAdapter",
    "TelegramUserbotAdapter",
    "UserbotCatchupPolicy",
    "UserbotFrameworkEngine",
    "UserbotMessagePipeline",
    "UserbotPlatform",
    "UserbotPolicy",
    "default_userbot_policy",
    "format_userbot_framework_report",
    "get_userbot_framework_snapshot",
    "userbot_catchup_policy",
    "userbot_engine",
    "userbot_pipeline",
]

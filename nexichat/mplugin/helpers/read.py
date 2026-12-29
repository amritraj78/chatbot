"""Canonical single-source re-export shim for cloned bot help/read templates.

All help strings live in `nexichat.modules.helpers.read` so main bot and
cloned bots stay 100% consistent with zero duplicated copy drift.
"""

from nexichat.modules.helpers.read import (
    ABOUT_READ,
    ADMIN_READ,
    AI_CHATBOT_READ,
    CHATBOT_READ,
    HELP_GAMES_READ,
    HELP_GROUP_READ,
    HELP_READ,
    SOURCE_READ,
    START,
    TOOLS_DATA_READ,
    bot_name,
    bot_username,
)

__all__ = [
    "ABOUT_READ",
    "ADMIN_READ",
    "AI_CHATBOT_READ",
    "CHATBOT_READ",
    "HELP_GAMES_READ",
    "HELP_GROUP_READ",
    "HELP_READ",
    "SOURCE_READ",
    "START",
    "TOOLS_DATA_READ",
    "bot_name",
    "bot_username",
]

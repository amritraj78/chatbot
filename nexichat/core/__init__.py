# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
Core architectural package for VIP Reaction & AI Chatbot.
Provides diagnostics, keep-alive daemons, Kurigram compatibility, and system banners.
"""

from nexichat.core.diagnostics import (
    validate_environment,
    explain_telegram_login_error,
    find_available_port,
    is_port_available,
    report_exception_to_owner,
    get_system_health_report,
)
from nexichat.core.banner import (
    log_startup_banner,
    get_startup_banner,
)

__all__ = [
    "validate_environment",
    "explain_telegram_login_error",
    "find_available_port",
    "is_port_available",
    "report_exception_to_owner",
    "get_system_health_report",
    "start_flask_server",
    "run_koyeb_keepalive",
    "configure_telegram_menu_button",
    "set_main_event_loop",
    "log_startup_banner",
    "get_startup_banner",
    "start_instagram_bot",
    "stop_instagram_bot",
    "InstagramUserbot",
    "InstagramChatbotClient",
]


def __getattr__(name: str):
    if name in (
        "start_flask_server",
        "run_koyeb_keepalive",
        "configure_telegram_menu_button",
        "set_main_event_loop",
    ):
        from nexichat.core import keepalive
        return getattr(keepalive, name)
    if name in ("start_instagram_bot", "stop_instagram_bot", "InstagramUserbot", "InstagramChatbotClient"):
        from nexichat.core import instagram_bot
        return getattr(instagram_bot, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

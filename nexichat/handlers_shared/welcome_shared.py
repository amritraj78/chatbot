"""Shared welcome panel, markup, and bounded sliding-window rate limiters."""

from __future__ import annotations

import time

from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from nexichat.healing.watchdog import register_bounded_cache
from nexichat.utils.cache_utils import BoundedDict

WELCOME_CMD_RATE_BUCKETS: BoundedDict = register_bounded_cache(
    BoundedDict(max_size=1024), "welcome_cmd_rate_buckets"
)
WELCOME_RATE_BUCKETS: BoundedDict = register_bounded_cache(
    BoundedDict(max_size=1024), "welcome_rate_buckets"
)
WELCOME_RATE_MAX_PER_WINDOW = 5
WELCOME_RATE_WINDOW_S = 30.0


def format_welcome_panel(chat_title: str, mode: str) -> str:
    if mode == "auto":
        status_icon = "⚡ AUTO (Smart Anti-Raid)"
    elif mode == "on":
        status_icon = "🟢 ENABLED"
    else:
        status_icon = "🔴 DISABLED"
    return (
        f"🌸 **ᴡᴇʟᴄᴏᴍᴇ sᴇᴛᴛɪɴɢs**\n\n"
        f"• **ɢʀᴏᴜᴘ:** {chat_title}\n"
        f"• **ᴍᴏᴅᴇ:** `{status_icon}`\n\n"
        f"⚙️ **ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/welcome auto` - Smart Auto Welcome (Recommended)\n"
        f"• `/welcome on` - Turn Welcome ON\n"
        f"• `/welcome off` - Turn Welcome OFF"
    )


def welcome_panel_markup(mode: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⚡ Auto ✓" if mode == "auto" else "⚡ Auto", callback_data="wlc_auto"),
            InlineKeyboardButton("🟢 ON ✓" if mode == "on" else "🟢 ON", callback_data="wlc_on"),
            InlineKeyboardButton("🔴 OFF ✓" if mode == "off" else "🔴 OFF", callback_data="wlc_off"),
        ],
        [
            InlineKeyboardButton("✖️ Close", callback_data="CLOSE"),
        ],
    ])


def allow_welcome_cmd(chat_id: int, user_id: int, now: float | None = None) -> bool:
    """Per-(chat, user) sliding-window rate limit for /welcome command."""
    t = time.monotonic() if now is None else float(now)
    key = (int(chat_id), int(user_id))
    hist = [ts for ts in WELCOME_CMD_RATE_BUCKETS.get(key, ()) if (t - ts) < 30.0]
    if len(hist) >= 5:
        WELCOME_CMD_RATE_BUCKETS[key] = hist
        return False
    hist.append(t)
    WELCOME_CMD_RATE_BUCKETS[key] = hist
    return True


def allow_welcome_send(chat_id: int, now: float | None = None) -> bool:
    """Per-chat sliding-window rate limit against join-raid FloodWait storms."""
    t = time.monotonic() if now is None else float(now)
    cid = int(chat_id)
    hist = [ts for ts in WELCOME_RATE_BUCKETS.get(cid, ()) if (t - ts) < WELCOME_RATE_WINDOW_S]
    if len(hist) >= WELCOME_RATE_MAX_PER_WINDOW:
        WELCOME_RATE_BUCKETS[cid] = hist
        return False
    hist.append(t)
    WELCOME_RATE_BUCKETS[cid] = hist
    return True

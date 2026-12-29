"""Shared reaction panel, markup, and lean pooled HTTP session for main bot and clone bots."""

from __future__ import annotations

import threading
from typing import Optional

import requests
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from nexichat.platform.koyeb_profile import is_free_tier_mode

_SESSION_LOCK = threading.Lock()
_SHARED_REACTION_SESSION: Optional[requests.Session] = None


def get_shared_reaction_session() -> requests.Session:
    """Return one lean pooled requests.Session shared by main bot & clones (saves sockets/RAM on Koyeb)."""
    global _SHARED_REACTION_SESSION
    if _SHARED_REACTION_SESSION is None:
        with _SESSION_LOCK:
            if _SHARED_REACTION_SESSION is None:
                sess = requests.Session()
                ft = is_free_tier_mode()
                adapter = HTTPAdapter(
                    pool_connections=4 if ft else 12,
                    pool_maxsize=8 if ft else 20,
                    max_retries=Retry(total=1, backoff_factor=0.1),
                )
                sess.mount("https://", adapter)
                sess.mount("http://", adapter)
                _SHARED_REACTION_SESSION = sess
    return _SHARED_REACTION_SESSION


def format_reaction_panel(chat_title: str, enabled: bool, emojis: list) -> str:
    status_text = "🟢 **ENABLED**" if enabled else "🔴 **DISABLED**"
    emojis_str = " ".join(emojis)
    return (
        f"✨ **Reactions Settings for {chat_title}** ✨\n\n"
        f"**Status:** {status_text}\n"
        f"**Active Emojis:** {emojis_str}\n\n"
        f"**Commands:**\n"
        f"• `/reactions on` - Turn reactions ON\n"
        f"• `/reactions off` - Turn reactions OFF\n"
        f"• `/setreactions 👍 🔥 😊` - Set custom emojis\n"
        f"• `/resetreactions` - Reset to default emojis"
    )


def reaction_panel_markup(
    enabled: bool,
    *,
    button_cls=None,
    markup_cls=None,
):
    btn = button_cls or InlineKeyboardButton
    markup = markup_cls or InlineKeyboardMarkup
    return markup([
        [
            btn("🟢 Enable" if not enabled else "✅ Enabled", callback_data="rxn_on"),
            btn("🔴 Disable" if enabled else "🛑 Disabled", callback_data="rxn_off"),
        ],
        [
            btn("⚡ Auto Mode", callback_data="rxn_auto"),
            btn("🔄 Reset Emojis", callback_data="rxn_reset"),
            btn("✖️ Close", callback_data="CLOSE"),
        ],
    ])

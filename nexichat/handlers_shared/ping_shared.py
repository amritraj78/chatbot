"""Shared /ping image list, caption builder, and bounded cooldown helpers."""

from __future__ import annotations

from nexichat.healing.watchdog import register_bounded_cache
from nexichat.utils.cache_utils import BoundedDict

PING_COOLDOWN_S = 5.0

PING_IMAGES: tuple[str, ...] = (
    "https://graph.org/file/210751796ff48991b86a3.jpg",
    "https://graph.org/file/7b4924be4179f70abcf33.jpg",
    "https://graph.org/file/f6d8e64246bddc26b4f66.jpg",
    "https://graph.org/file/63d3ec1ca2c965d6ef210.jpg",
    "https://graph.org/file/9f12dc2a668d40875deb5.jpg",
    "https://graph.org/file/0f89cd8d55fd9bb5130e1.jpg",
    "https://graph.org/file/e5eb7673737ada9679b47.jpg",
    "https://graph.org/file/2e4dfe1fa5185c7ff1bfd.jpg",
    "https://graph.org/file/36af423228372b8899f20.jpg",
    "https://graph.org/file/c698fa9b221772c2a4f3a.jpg",
    "https://graph.org/file/61b08f41855afd9bed0ab.jpg",
    "https://graph.org/file/744b1a83aac76cb3779eb.jpg",
    "https://graph.org/file/814cd9a25dd78480d0ce1.jpg",
    "https://graph.org/file/e8b472bcfa6680f6c6a5d.jpg",
)


def make_ping_cooldown_cache(name: str, max_size: int = 1000) -> BoundedDict:
    """Create a watchdog-registered bounded cooldown dict for /ping."""
    return register_bounded_cache(BoundedDict(max_size=max_size), name)


def format_ping_caption(
    ms: float,
    owner_handle: str,
    *,
    is_privileged: bool = False,
    cpu: str = "Online",
    ram: str = "Normal",
    disk: str = "Normal",
    uptime: str = "",
) -> str:
    """Build identical /ping status cards for main bot and clone/userbot."""
    if is_privileged:
        return (
            f"🌸 **ᴀɴsʜɪᴋᴀ ᴀɪ ᴄʜᴀᴛʙᴏᴛ**\n"
            f"ᴠ2.0\n\n"
            f"• **sᴛᴀᴛᴜs:** ᴏɴʟɪɴᴇ & ᴀᴄᴛɪᴠᴇ 🥀\n"
            f"• **ᴘɪɴɢ:** `{ms}` ms\n"
            f"• **ᴄᴘᴜ:** {cpu}\n"
            f"• **ʀᴀᴍ:** {ram}\n"
            f"• **ᴅɪsᴋ:** {disk}\n"
            f"• **ᴜᴘᴛɪᴍᴇ:** {uptime}\n\n"
            f"👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{owner_handle}) 💖"
        )
    return (
        f"🌸 **ᴀɴsʜɪᴋᴀ ᴀɪ ᴄʜᴀᴛʙᴏᴛ**\n"
        f"ᴠ2.0\n\n"
        f"• **sᴛᴀᴛᴜs:** ᴏɴʟɪɴᴇ & ᴀᴄᴛɪᴠᴇ 🥀\n"
        f"• **ᴘɪɴɢ:** `{ms}` ms\n\n"
        f"👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{owner_handle}) 💖"
    )

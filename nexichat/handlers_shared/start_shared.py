"""Shared /start caption and panel-opener helpers for main bot and clone bots."""

from __future__ import annotations

from typing import Any, Callable


def build_start_caption(first_name: str) -> str:
    """Return canonical Anshika v2.0 /start welcome caption."""
    safe_name = first_name or "Friend"
    return (
        f"🌸 **ᴀɴsʜɪᴋᴀ ᴀɪ ᴄʜᴀᴛʙᴏᴛ**\n"
        f"ᴠ2.0\n\n"
        f"ʜᴇʏ {safe_name} 👋\n\n"
        f"ɪ ᴀᴍ ᴀɴsʜɪᴋᴀ, ᴀ ʜɪɢʜ-ᴘᴇʀғᴏʀᴍᴀɴᴄᴇ ᴀɪ ᴄʜᴀᴛʙᴏᴛ ᴅᴇsɪɢɴᴇᴅ ᴛᴏ ᴄʜᴀᴛ, ʀᴇᴀᴄᴛ ᴀɴᴅ ᴇɴᴛᴇʀᴛᴀɪɴ ʏᴏᴜʀ ɢʀᴏᴜᴘs:\n\n"
        f"• 🌸 **sᴡᴇᴇᴛ ɪɴᴅɪᴀɴ ɢɪʀʟ ᴄʜᴀᴛ** (ᴛᴇxᴛ, sᴛɪᴄᴋᴇʀs, ᴍᴇᴅɪᴀ)\n"
        f"• ⚡ **ᴀᴜᴛᴏ-ʀᴇᴀᴄᴛɪᴏɴs** (ɢʀᴏᴜᴘs & ᴄʜᴀɴɴᴇʟs)\n"
        f"• 🧠 **ᴘᴇʀsɪsᴛᴇɴᴛ ᴅᴍ ᴍᴇᴍᴏʀʏ ʀᴇᴄᴀʟʟ**\n"
        f"• 🎮 **ғᴜɴ ɢᴀᴍᴇs, ʀᴏᴀsᴛs & sʜᴀʏᴀʀɪs**\n"
        f"• 👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns)\n\n"
        f"ᴊᴜsᴛ ᴀᴅᴅ ᴍᴇ ᴛᴏ ʏᴏᴜʀ ɢʀᴏᴜᴘ ᴀɴᴅ ɢʀᴀɴᴛ ᴀᴅᴍɪɴ ᴘᴇʀᴍɪssɪᴏɴs!"
    )


def maybe_register_panel_opener(
    sent: Any,
    message: Any,
    client: Any,
    register_fn: Callable[..., Any],
) -> None:
    """Register inline panel owner so unauthorized users cannot click another user's buttons."""
    if not sent or not getattr(message, "from_user", None):
        return
    chat_id = getattr(getattr(sent, "chat", None), "id", 0)
    msg_id = getattr(sent, "id", 0)
    bot_id = getattr(getattr(client, "me", None), "id", 0) or 0
    register_fn(chat_id, msg_id, message.from_user.id, bot_id=bot_id)

"""Single-source-of-truth chat command handlers shared between main bot (modules/) and clones (mplugin/)."""

from __future__ import annotations

import asyncio
from typing import Any, Callable, Optional

from pyrogram.enums import ChatAction
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from nexichat.utils.tg_compat import (
    escape_md,
    is_userbot_me,
    safe_edit_text,
    safe_get_me,
    safe_reply_text,
)


TEXT_ONLY_VOICE_NOTICE = (
    "abhi strict text-only mode ON hai ji — main voice notes ya calls nahi karti, yahi text me baat kar lete hain 🌸"
)


def build_chat_fun_kb(kind: str) -> InlineKeyboardMarkup:
    lbl = "🔁 Next Shayari" if kind == "shayari" else "😂 Next Joke"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(lbl, callback_data=f"chat_fun_{kind}"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ]
        ]
    )


async def safe_chat_fun_kb(client: Any, kind: str) -> Optional[InlineKeyboardMarkup]:
    try:
        if is_userbot_me(await safe_get_me(client)):
            return None
    except Exception:
        pass
    return build_chat_fun_kb(kind)


_UNSET = object()


async def run_love_command(
    client: Any,
    message: Any,
    *,
    calc_fn: Callable[[str, str], str],
    me_pre: Any = None,
    name1: Optional[str] = None,
    name2: Optional[str] = None,
    reply_markup: Any = _UNSET,
) -> None:
    """Shared /love and /crush handler eliminating duplication between modules/ and mplugin/."""
    if name1 is None or name2 is None:
        if len(getattr(message, "command", []) or []) < 3:
            await safe_reply_text(
                message,
                "❤️ **Usage:** `/love <Name1> <Name2>`\n\n"
                "**Example:** `/love Rahul Anshika`",
                quote=True,
            )
            return
        name1 = escape_md(message.command[1])
        name2 = escape_md(message.command[2])

    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass

    status_msg = await safe_reply_text(message, "❤️ **ᴄᴀʟᴄᴜʟᴀᴛɪɴɢ ʟᴏᴠᴇ...** 🔮", quote=True)
    await asyncio.sleep(0.7)
    result = calc_fn(name1, name2)
    if reply_markup is _UNSET:
        me_obj = me_pre if me_pre is not None else await safe_get_me(client)
        kb = None if (me_obj and is_userbot_me(me_obj)) else InlineKeyboardMarkup(
            [[InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")]]
        )
    else:
        kb = reply_markup
    if status_msg:
        await safe_edit_text(status_msg, result, reply_markup=kb, fallback_message=message)
    else:
        await safe_reply_text(message, result, reply_markup=kb, quote=True)


async def run_fun_text_command(
    client: Any,
    message: Any,
    *,
    kind: str,
    status_text: str,
    fetch_fn: Callable[[], str],
) -> None:
    """Shared /shayari and /joke handler eliminating duplication between modules/ and mplugin/."""
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, status_text, quote=True)
    await asyncio.sleep(0.6)
    content = fetch_fn()
    kb = await safe_chat_fun_kb(client, kind)
    if status_msg:
        await safe_edit_text(status_msg, content, reply_markup=kb, fallback_message=message)
    else:
        await safe_reply_text(message, content, reply_markup=kb, quote=True)


async def prepare_love_result(
    client: Any,
    message: Any,
    *,
    name1: str,
    name2: str,
    calc_fn: Callable[[str, str], str],
    me_pre: Any = None,
):
    """Run typing indicator, status message, and love calculation; returns (status_msg, result, kb)."""
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "❤️ **ᴄᴀʟᴄᴜʟᴀᴛɪɴɢ ʟᴏᴠᴇ...** 🔮", quote=True)
    await asyncio.sleep(0.7)
    result = calc_fn(name1, name2)
    me_obj = me_pre if me_pre is not None else await safe_get_me(client)
    kb = None if (me_obj and is_userbot_me(me_obj)) else InlineKeyboardMarkup(
        [[InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")]]
    )
    return status_msg, result, kb


async def run_setname_command(
    message: Any,
    *,
    get_arg_fn: Callable[[Any], str],
    is_abusive_fn: Callable[[str], bool],
    nick_link_re: Any,
    save_fn: Callable[..., Any],
    bot_id: Optional[Any] = None,
) -> None:
    """Shared /setname handler eliminating duplication between modules/ and mplugin/."""
    new_name = get_arg_fn(message)
    if not new_name:
        await safe_reply_text(
            message,
            "🏷️ **Usage:** `/setname <your nickname>`\n\n"
            "**Example:** `/setname Vicky`",
        )
        return

    if not getattr(message, "from_user", None):
        await safe_reply_text(message, "❌ **Only personal users can set a nickname.**")
        return

    clean_nick = " ".join(str(new_name).split()).strip()
    if len(clean_nick) < 2 or len(clean_nick) > 25 or is_abusive_fn(clean_nick) or nick_link_re.search(clean_nick):
        await safe_reply_text(
            message,
            "❌ **Please enter a clean, short nickname (2-25 characters, without links or inappropriate words).**",
        )
        return

    if bot_id is not None:
        await save_fn(message.from_user.id, clean_nick, bot_id=bot_id)
    else:
        await save_fn(message.from_user.id, clean_nick)
    await safe_reply_text(
        message,
        f"🌸 **Maine yaad kar liya ji!** 🥰\nAb se main aapko **{escape_md(clean_nick)}** bulaungi! ✨",
    )

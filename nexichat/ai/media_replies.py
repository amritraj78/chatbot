"""In-memory Telegram media download & high-level voice/photo reply handlers."""

from __future__ import annotations

import asyncio
import inspect
import io
from typing import Any, Optional, Union

from nexichat.utils.tg_compat import redact_secrets


async def _download_media_bytes_in_memory(client: Any, message: Any, max_bytes: int = 3_500_000) -> Optional[bytes]:
    """Download Telegram media bytes purely in memory (zero disk writes for Koyeb eco-micro)."""
    if not client or not message or not hasattr(client, "download_media"):
        return None
    media_obj = getattr(message, "voice", None) or getattr(message, "audio", None) or getattr(message, "photo", None)
    fsize = getattr(media_obj, "file_size", 0) or 0
    if isinstance(fsize, int) and fsize > max_bytes:
        return None
    try:
        dl = client.download_media(message, in_memory=True)
        if inspect.isawaitable(dl):
            dl = await asyncio.wait_for(dl, timeout=15.0)
        if isinstance(dl, io.BytesIO):
            raw = dl.getvalue()
        elif isinstance(dl, (bytes, bytearray)):
            raw = bytes(dl)
        else:
            return None
        return raw if 0 < len(raw) <= max_bytes else None
    except Exception:
        return None


async def generate_voice_note_reply(
    client: Any,
    message: Any,
    user_name: str = "Friend",
    *,
    user_id: Optional[int] = None,
    bot_id: Optional[Union[int, str]] = None,
    chat_id: Optional[int] = None,
) -> str:
    """Actually listen to a voice note via Groq Whisper and reply in context (zero disk writes)."""
    import nexichat.ai.engine as _eng

    try:
        if await _eng.get_chatbot_mode() != "database":
            audio_bytes = await _eng._download_media_bytes_in_memory(client, message, max_bytes=3_500_000)
            if audio_bytes:
                transcript = await _eng.transcribe_voice_via_groq(audio_bytes)
                if transcript:
                    if _eng.is_abusive(transcript):
                        return _eng.get_abuse_refusal()
                    return await _eng.generate_conversational_response(
                        transcript,
                        user_name,
                        is_question_mode=False,
                        client=client,
                        user_id=user_id,
                        bot_id=bot_id,
                        chat_id=chat_id,
                        quoted_context="User sent a voice note",
                    )
    except Exception as e:
        _eng.logger.debug(f"Voice note smart listen notice: {redact_secrets(e)}")
    fallback_v = _eng.get_voice_reply()
    if user_id:
        try:
            is_grp_v = bool(chat_id and chat_id != user_id)
            if not is_grp_v:
                await _eng.save_dm_message(user_id, "user", "[Voice note sent (could not listen)]", user_name=user_name, bot_id=bot_id, client=client, upload_to_channel=True)
                await _eng.save_dm_message(user_id, "anshika", fallback_v, user_name=user_name, bot_id=bot_id, client=client, upload_to_channel=True)
            else:
                await _eng.save_group_interaction_memory(user_id, "[Voice note sent]", fallback_v, user_name=user_name, chat_id=chat_id, bot_id=bot_id)
        except Exception:
            pass
    return fallback_v


async def generate_photo_vision_reply(
    client: Any,
    message: Any,
    user_name: str = "Friend",
    *,
    user_id: Optional[int] = None,
    bot_id: Optional[Union[int, str]] = None,
    chat_id: Optional[int] = None,
) -> str:
    """Look at a sent photo via Gemini Vision (with or without caption) and react naturally."""
    import nexichat.ai.engine as _eng

    caption = (getattr(message, "caption", None) or "").strip()

    async def _log_photo_turn(user_tag: str, bot_rep: str, include_vivid: bool = False) -> None:
        if not user_id:
            return
        is_grp_photo = bool(chat_id and chat_id != user_id)
        if not is_grp_photo:
            await _eng.save_dm_message(user_id, "user", user_tag, user_name=user_name, bot_id=bot_id, client=client, upload_to_channel=True)
            await _eng.save_dm_message(user_id, "anshika", bot_rep, user_name=user_name, bot_id=bot_id, client=client, upload_to_channel=True)
            if include_vivid:
                await _eng.update_vivid_user_memory(user_id, "user", f"photo: {caption or bot_rep[:60]}", user_name=user_name, bot_id=bot_id)
                await _eng.update_vivid_user_memory(user_id, "anshika", bot_rep, bot_id=bot_id)
        else:
            await _eng.save_group_interaction_memory(user_id, user_tag, bot_rep, user_name=user_name, chat_id=chat_id, bot_id=bot_id)

    try:
        if await _eng.get_chatbot_mode() != "database":
            img_bytes = await _eng._download_media_bytes_in_memory(client, message, max_bytes=3_500_000)
            if img_bytes:
                rel_s = "new"
                if user_id:
                    mem = await _eng.get_vivid_user_memory(user_id, bot_id=bot_id, client=client)
                    rel_s = _eng.get_relationship_stage(mem)
                from nexichat.ai.vision_engine import react_to_image_multimodal

                is_grp_img = bool(chat_id and chat_id != user_id)
                vision_reply = await react_to_image_multimodal(
                    img_bytes,
                    caption=caption,
                    user_name=user_name,
                    is_group=is_grp_img,
                    allow_casual_tum=(rel_s == "close_bestie"),
                )
                if vision_reply:
                    tag = f"[Photo shared{(': ' + caption) if caption else ''} | visual note: {vision_reply[:70]}]"
                    await _log_photo_turn(tag, vision_reply, include_vivid=True)
                    if user_id:
                        try:
                            from nexichat.ai.semantic_memory import record_semantic_turn

                            await asyncio.wait_for(
                                asyncio.to_thread(
                                    record_semantic_turn,
                                    user_id,
                                    f"photo shared: {caption or vision_reply}",
                                    scope="group" if is_grp_img else "dm",
                                    chat_id=int(chat_id or 0),
                                ),
                                timeout=8.0,
                            )
                        except Exception:
                            pass
                    return vision_reply
    except Exception as e:
        _eng.logger.debug(f"Photo vision reply notice: {redact_secrets(e)}")

    if len(caption) > 1:
        return await _eng.generate_conversational_response(
            f"[User sent a photo with caption]: {caption}",
            user_name,
            is_question_mode=False,
            client=client,
            user_id=user_id,
            bot_id=bot_id,
            chat_id=chat_id,
        )
    fallback_p = _eng.get_photo_reply()
    try:
        await _log_photo_turn("[Photo shared]", fallback_p, include_vivid=False)
    except Exception:
        pass
    return fallback_p

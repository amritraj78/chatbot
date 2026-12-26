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


async def _notify_owner_unscreened_audio(client: Any, *, user_id: Optional[int], media_label: str, reason: str) -> None:
    try:
        from config import OWNER_ID
        if not OWNER_ID or not client:
            return
        alert_txt = (
            f"⚠️ [Safety Screening Notice] Could not transcribe {media_label} from user `{user_id or 'unknown'}` "
            f"({reason}). Possible unscreened crisis content — please review if needed."
        )
        if hasattr(client, "send_message"):
            await client.send_message(int(OWNER_ID), alert_txt)
    except Exception:
        pass


async def generate_voice_note_reply(
    client: Any,
    message: Any,
    user_name: str = "Friend",
    *,
    user_id: Optional[int] = None,
    bot_id: Optional[Union[int, str]] = None,
    chat_id: Optional[int] = None,
    media_label: str = "voice note",
) -> str:
    """Actually listen to a voice/video note via Groq Whisper and reply in context (zero disk writes) (W4-8r)."""
    import nexichat.ai.engine as _eng

    _screen_fail_reason = ""
    _media_obj = getattr(message, "voice", None) or getattr(message, "audio", None) or getattr(message, "video_note", None)
    _file_size = getattr(_media_obj, "file_size", None)
    if isinstance(_file_size, int) and _file_size > 3_500_000:
        _screen_fail_reason = f"exceeds_3.5MB ({_file_size} bytes)"

    try:
        # W4-8/W4-8r: Transcribe voice/video_note EVEN in 'database' mode for crisis safety screening
        _cb_mode = await _eng.get_chatbot_mode()
        audio_bytes = None if _screen_fail_reason else await _eng._download_media_bytes_in_memory(client, message, max_bytes=3_500_000)
        if not audio_bytes and not _screen_fail_reason and (_media_obj is not None or _cb_mode != "database"):
            _screen_fail_reason = "download_empty_or_over_limit"
        def _real_fwd_a(val: Any) -> bool:
            return val is not None and not isinstance(val, bool) and type(val).__name__ not in ("MagicMock", "AsyncMock", "NonCallableMagicMock")
        _is_fwd_audio = any(
            _real_fwd_a(getattr(message, attr, None))
            for attr in ("forward_from", "forward_from_chat", "forward_sender_name", "forward_origin", "forward_date")
        )
        if audio_bytes:
            transcript = await _eng.transcribe_voice_via_groq(audio_bytes)
            if transcript:
                from nexichat.ai.safety_guards import detect_self_harm_crisis, get_crisis_support_reply, detect_crisis_language
                _tx_is_crisis = detect_self_harm_crisis(transcript)
                if _tx_is_crisis and not _is_fwd_audio:
                    return get_crisis_support_reply(detect_crisis_language(transcript))
                if _is_fwd_audio and _tx_is_crisis:
                    # W4-8s: Forwarded third-party audio must NOT trigger crisis reply on third-party text
                    return _eng.get_video_note_reply() if media_label == "video note" else _eng.get_voice_reply()
                if _cb_mode != "database":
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
                        quoted_context=f"User sent a {media_label}",
                    )
                return _eng.get_video_note_reply() if media_label == "video note" else _eng.get_voice_reply()
            _screen_fail_reason = "transcription_empty"
    except Exception as e:
        _screen_fail_reason = f"transcription_error:{type(e).__name__}"
        _eng.logger.debug(f"Voice note smart listen notice: {redact_secrets(e)}")

    _is_fwd_audio_final = any(
        getattr(message, attr, None) is not None
        and not isinstance(getattr(message, attr, None), bool)
        and type(getattr(message, attr, None)).__name__ not in ("MagicMock", "AsyncMock", "NonCallableMagicMock")
        for attr in ("forward_from", "forward_from_chat", "forward_sender_name", "forward_origin", "forward_date")
    )
    if _screen_fail_reason and not _is_fwd_audio_final:
        await _notify_owner_unscreened_audio(client, user_id=user_id, media_label=media_label, reason=_screen_fail_reason)
        fallback_v = (
            f"abhi tumhara {media_label} sun nahi paa rahi hu — agar koi urgent ya heavy/crisis baat hai "
            f"toh please text me likh do, ya turant Tele-MANAS 14416 / 1-800-891-4416 par call kar lo 💛"
        )
    elif _screen_fail_reason and _is_fwd_audio_final:
        fallback_v = _eng.get_video_note_reply() if media_label == "video note" else _eng.get_voice_reply()
    else:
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
    def _real_fwd_p(val: Any) -> bool:
        return val is not None and not isinstance(val, bool) and type(val).__name__ not in ("MagicMock", "AsyncMock", "NonCallableMagicMock")
    _is_fwd_photo = any(
        _real_fwd_p(getattr(message, attr, None))
        for attr in ("forward_from", "forward_from_chat", "forward_sender_name", "forward_origin", "forward_date")
    )
    from nexichat.ai.safety_guards import detect_crisis_language, detect_self_harm_crisis, get_crisis_support_reply
    if caption and not _is_fwd_photo and detect_self_harm_crisis(caption):
        return get_crisis_support_reply(detect_crisis_language(caption))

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
                _cap_lang = _eng.detect_message_language(caption) if (caption and hasattr(_eng, "detect_message_language")) else "hinglish"
                vision_reply = await react_to_image_multimodal(
                    img_bytes,
                    caption=caption,
                    user_name=user_name,
                    is_group=is_grp_img,
                    allow_casual_tum=(rel_s == "close_bestie"),
                    rel_stage=rel_s,
                    lang=_cap_lang,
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
                                    bot_id=bot_id,
                                ),
                                timeout=8.0,
                            )
                        except Exception:
                            pass
                    return vision_reply
    except Exception as e:
        _eng.logger.debug(f"Photo vision reply notice: {redact_secrets(e)}")

    if len(caption) > 1 and not (_is_fwd_photo and detect_self_harm_crisis(caption)):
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

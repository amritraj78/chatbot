"""Low-level voice transcription (Groq Whisper) & photo vision (Gemini) API callers."""

from __future__ import annotations

import asyncio
import base64
import time
from typing import Optional

from nexichat.utils.tg_compat import redact_secrets


async def transcribe_voice_via_groq(
    audio_bytes: bytes,
    *,
    filename: str = "voice.ogg",
) -> Optional[str]:
    """Transcribe a short user voice note using Groq Whisper-large-v3-turbo (zero disk writes)."""
    import config
    import nexichat.ai.engine as _eng

    if not audio_bytes or len(audio_bytes) > 3_500_000:
        return None
    keys = getattr(config, "GROQ_API_KEYS", []) or ([getattr(config, "GROQ_API_KEY", "")] if getattr(config, "GROQ_API_KEY", None) else [])
    if not keys:
        return None

    loop = asyncio.get_running_loop()
    for _, api_key in _eng._iter_rotated_keys("groq", keys):
        if _eng.is_key_model_cooling_down(api_key, "whisper-large-v3-turbo"):
            continue
        headers = {"Authorization": f"Bearer {api_key}"}

        def _post(k_headers=headers):
            return _eng._ai_session.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers=k_headers,
                files={"file": (filename, audio_bytes, "audio/ogg")},
                data={"model": "whisper-large-v3-turbo", "response_format": "json"},
                timeout=8.0,
            )

        try:
            resp = await loop.run_in_executor(None, _post)
            if resp.status_code == 200:
                txt = str((resp.json() or {}).get("text") or "").strip()
                if len(txt) >= 2:
                    try:
                        await _eng.track_api_call("groq", success=True, api_key=api_key)
                    except Exception:
                        pass
                    return txt[:300]
            elif resp.status_code == 429:
                cd_s, _ = _eng._parse_rate_limit_cooldown(resp, default_s=60.0)
                _eng.set_key_model_cooldown(api_key, "whisper-large-v3-turbo", cd_s)
            elif resp.status_code in (401, 403):
                _eng.set_key_cooldown(api_key, 86400.0)
        except Exception as e:
            _eng.logger.debug(f"Groq Whisper transcription notice: {redact_secrets(e)}")
    return None


async def react_to_image_via_gemini(
    image_bytes: bytes,
    *,
    caption: str = "",
    user_name: str = "Friend",
    mime_type: str = "image/jpeg",
    allow_casual_tum: bool = False,
) -> Optional[str]:
    """Use Gemini Vision multimodal API to actually look at a sent photo and give a casual girl reaction."""
    import config
    import nexichat.ai.engine as _eng

    if not image_bytes or len(image_bytes) > 3_500_000:
        return None
    keys = getattr(config, "GEMINI_API_KEYS", []) or ([getattr(config, "GEMINI_API_KEY", "")] if getattr(config, "GEMINI_API_KEY", None) else [])
    if not keys:
        return None

    b64 = base64.b64encode(image_bytes).decode("ascii")
    ask_txt = (
        f"Look at this photo sent by {user_name}. "
        + (f"Caption: '{caption}'. " if caption else "No caption was included. ")
        + "React like a real 17-year-old Indian girl friend in 3-10 casual lowercase Hinglish words without '!' or ending '.', naturally mentioning what is visibly in the photo."
    )
    sys_prompt = _eng.get_base_system_prompt()
    loop = asyncio.get_running_loop()

    for _, api_key in _eng._iter_rotated_keys("gemini", keys):
        if _eng.is_key_cooling_down(api_key):
            continue
        headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
        for model in _eng.rank_models("gemini", ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-flash-lite-latest"]):
            if _eng.is_model_dead("gemini", model) or _eng.is_key_model_cooling_down(api_key, model):
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            payload = {
                "system_instruction": {"parts": [{"text": sys_prompt}]},
                "contents": [{
                    "role": "user",
                    "parts": [
                        {"text": ask_txt},
                        {"inline_data": {"mime_type": mime_type, "data": b64}},
                    ],
                }],
                "generationConfig": {"temperature": 0.8, "maxOutputTokens": 80},
            }
            try:
                t0 = time.monotonic()
                resp = await loop.run_in_executor(
                    None,
                    lambda m_url=url, mp=payload, mh=headers: _eng._exec_post_guarded(m_url, mp, mh, 7.0),
                )
                if resp.status_code == 200:
                    _eng.reset_key_strikes(api_key)
                    _eng.record_model_latency("gemini", model, time.monotonic() - t0)
                    cands = (resp.json() or {}).get("candidates", [])
                    if isinstance(cands, list) and cands and isinstance(cands[0], dict):
                        _content = cands[0].get("content")
                        parts = _content.get("parts") if isinstance(_content, dict) and isinstance(_content.get("parts"), list) else []
                        raw_out = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                        if raw_out and not _eng.is_abusive(raw_out):
                            cleaned = _eng.clean_modern_girl_reply(
                                raw_out,
                                max_words=15,
                                single_line=True,
                                apply_emoji_moderation=True,
                                return_none_on_invalid=True,
                                allow_casual_tum=allow_casual_tum,
                            )
                            if cleaned:
                                try:
                                    await _eng.track_api_call("gemini", success=True, api_key=api_key)
                                except Exception:
                                    pass
                                return cleaned
                elif resp.status_code == 429:
                    cd_s, _ = _eng._parse_rate_limit_cooldown(resp, default_s=45.0)
                    _eng.set_key_model_cooldown(api_key, model, cd_s)
                    continue
                elif resp.status_code in (401, 403):
                    _eng.set_key_cooldown(api_key, 86400.0)
                    break
                elif resp.status_code in (404, 410):
                    _eng.mark_model_dead("gemini", model)
                    continue
            except Exception as e:
                _eng.logger.debug(f"Gemini Vision photo notice: {redact_secrets(e)}")
    return None

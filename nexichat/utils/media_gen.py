# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Student Friendly Guide)
================================================================================
Is file ka kya kaam hai?
  Ye file Voice Note (.mp3) aur AI Images (.jpg) generate karti hai:
  1. generate_voice_file(text): Google TTS endpoint se sweet girl voice note banati hai.
  2. generate_ai_image(prompt): Pollinations free AI se high-quality artwork image banati hai.
  3. Dynamic CACHE_DIR: Temp files ko ./cache me rakhti hai jise sentinel auto-clean karta hai.
================================================================================
"""

import os
import re
import uuid
import ipaddress
import urllib.parse
import logging
import requests
from xml.sax.saxutils import escape as _xml_escape
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from typing import Optional

logger = logging.getLogger(__name__)

_media_session = requests.Session()
_media_adapter = HTTPAdapter(pool_connections=15, pool_maxsize=15, max_retries=Retry(total=1, backoff_factor=0.2))
_media_session.mount("https://", _media_adapter)
_media_session.mount("http://", _media_adapter)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_DIR = os.path.join(BASE_DIR, "cache")
os.makedirs(CACHE_DIR, exist_ok=True)

def _safe_download_bytes(
    url: str,
    *,
    headers: Optional[dict] = None,
    timeout: float = 10.0,
    min_bytes: int = 500,
    max_bytes: int = 5_000_000,
    allow_redirects: bool = True,
    reject_text_types: bool = False,
    resolve_dns: bool = False,
) -> Optional[bytes]:
    """Stream-download HTTP response with SSRF validation, strict RAM cap, and optional redirect blocking (N4-21)."""
    from nexichat.utils.http_safety import validate_outbound_url
    validate_outbound_url(url, resolve_dns=resolve_dns)
    resp = _media_session.get(
        url,
        headers=headers or {},
        timeout=timeout,
        stream=True,
        allow_redirects=allow_redirects,
    )
    try:
        if getattr(resp, "status_code", 0) != 200:
            return None
        raw_headers = getattr(resp, "headers", None)
        if hasattr(raw_headers, "get"):
            if reject_text_types:
                ctype = raw_headers.get("content-type", "")
                if isinstance(ctype, str) and any(
                    bad in ctype.lower() for bad in ("text/html", "application/json", "text/plain")
                ):
                    logger.warning(f"Media endpoint returned non-binary content-type: {ctype}")
                    return None
            clen_raw = raw_headers.get("content-length")
            if clen_raw is not None:
                try:
                    if int(clen_raw) > max_bytes:
                        return None
                except (TypeError, ValueError):
                    pass
        data = b""
        if hasattr(resp, "iter_content"):
            buf = bytearray()
            saw_chunk = False
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                saw_chunk = True
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    return None
            if saw_chunk:
                data = bytes(buf)
        if not data:
            raw_content = getattr(resp, "content", b"")
            if isinstance(raw_content, (bytes, bytearray)):
                data = bytes(raw_content)
        if min_bytes < len(data) <= max_bytes:
            return data
        return None
    finally:
        close_fn = getattr(resp, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:
                pass



def clean_tts_text(text: str) -> str:
    """
    Clean and naturalize text for sweet, realistic human girl speech.
    Removes bot artifacts, links, user tags, markdown, and emojis.
    Softens punctuation and texting abbreviations so the speech flows naturally like talking into a phone mic.
    """
    if not text:
        return "Haanji, sun rahi hoon main!"
    # Strip URLs, mentions, bot markers
    t = re.sub(r"https?://\S+", "", text)
    t = re.sub(r"@\w+", "", t)
    for ch in ["*", "_", "`", "~", "#", "|", ">", "[", "]", "(", ")"]:
        t = t.replace(ch, " ")
    # Retain Latin letters, Devanagari Hindi, and essential punctuation
    t = re.sub(r"[^\w\s,\.\?\!\'\-\u0900-\u097F]", " ", t)
    # Soften harsh punctuation to natural breath pauses
    t = re.sub(r"[!]+", ", ", t)
    t = re.sub(r"\.{2,}", ", ", t)
    t = re.sub(r"\?+", "? ", t)
    # Convert texting shorthand to natural spoken words
    t = re.sub(r"\byrr\b", "yaar", t, flags=re.I)
    t = re.sub(r"\bhnn\b", "haan", t, flags=re.I)
    t = re.sub(r"\bmsg\b", "message", t, flags=re.I)
    t = re.sub(r"\bpls\b", "please", t, flags=re.I)
    words = [w for w in t.split() if w]
    cleaned = " ".join(words)
    return cleaned[:220]


def hinglish_to_hindi(text: str) -> str:
    """
    Transliterate Roman Hinglish to pure Devanagari Hindi using Google's official input tools.
    This enables Google TTS female voice to pronounce words with a 100% natural, sweet Indian girl accent!
    """
    if not text:
        return text
    # If already mostly Devanagari Hindi, keep as is
    if re.search(r"[\u0900-\u097F]", text):
        return text
    try:
        url = f"https://inputtools.google.com/request?text={urllib.parse.quote(text)}&itc=hi-t-i0-und&num=1"
        r = _media_session.get(url, timeout=3.5)
        try:
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list) and len(data) > 1 and data[0] == "SUCCESS":
                    translit = "".join(item[1][0] for item in data[1] if item and len(item) > 1 and item[1])
                    if translit and len(translit) > 1:
                        return translit
        finally:
            if callable(getattr(r, "close", None)):
                r.close()
    except Exception:
        pass
    return text


def generate_voice_file(text: str, lang: str = "hi", voice: str = "Aditi") -> Optional[str]:
    """
    Generate an audio voice file in a natural, sweet Indian girl voice (Amazon Polly Aditi/Raveena).
    Unlike robotic Google TTS, Amazon Polly Aditi is recorded by a real human Indian female voice artist.
    Uses conversational prosody (rate: 95%, pitch: +2%) so it sounds like a real girl speaking into a phone,
    not reading a script.
    """
    cleaned = clean_tts_text(text)
    if not cleaned:
        cleaned = "Haanji, boliye kya kehna chahte hain aap!"

    # 1. Primary: Natural Indian Female Voice via Amazon Polly (Aditi & Raveena)
    polly_url = "https://streamlabs.com/polly/speak"
    polly_headers = {
        "Referer": "https://streamlabs.com",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"
    }

    # Wrap in gentle speech SSML with escaped XML text for natural cadence
    ssml_text = f'<speak><prosody rate="95%" pitch="+2%">{_xml_escape(cleaned)}</prosody></speak>'

    for polly_voice in dict.fromkeys([voice, "Aditi", "Raveena"]):
        for payload_text in [ssml_text, cleaned]:
            try:
                r = _media_session.post(polly_url, headers=polly_headers, data={"text": payload_text, "voice": polly_voice}, timeout=6)
                try:
                    if r.status_code == 200:
                        data = r.json()
                        if isinstance(data, dict) and data.get("speak_url") and data.get("success") is not False:
                            speak_url = str(data.get("speak_url") or "").strip()
                            parsed_speak = urllib.parse.urlparse(speak_url)
                            host_l = (parsed_speak.hostname or "").lower()
                            if parsed_speak.scheme != "https" or not host_l or host_l == "localhost" or host_l.endswith(".local"):
                                continue
                            try:
                                ip_obj = ipaddress.ip_address(host_l)
                                if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
                                    continue
                            except ValueError:
                                pass
                            audio_bytes = _safe_download_bytes(
                                speak_url,
                                headers={
                                    "User-Agent": polly_headers["User-Agent"],
                                    "Referer": "https://streamlabs.com",
                                },
                                timeout=10,
                                min_bytes=500,
                                max_bytes=5_000_000,
                                allow_redirects=False,
                                resolve_dns=True,
                            )
                            if audio_bytes and 500 < len(audio_bytes) <= 5_000_000:
                                file_name = f"voice_{uuid.uuid4().hex[:16]}.mp3"
                                file_path = os.path.join(CACHE_DIR, file_name)
                                with open(file_path, "wb") as f:
                                    f.write(audio_bytes)
                                return file_path
                finally:
                    close_fn = getattr(r, "close", None)
                    if callable(close_fn):
                        close_fn()
            except Exception as pe:
                logger.debug(f"Polly voice ({polly_voice}) attempt: {pe}")

    # 2. Secondary Fallback: Google Transliterated Hindi TTS
    try:
        spoken_text = hinglish_to_hindi(cleaned)[:200]
        encoded_text = urllib.parse.quote(spoken_text)
        safe_lang = urllib.parse.quote(str(lang or "hi").strip()[:16], safe="")
        url = f"https://translate.google.com/translate_tts?ie=UTF-8&q={encoded_text}&tl={safe_lang}&client=tw-ob"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        audio_bytes = _safe_download_bytes(
            url,
            headers=headers,
            timeout=8,
            min_bytes=500,
            max_bytes=5_000_000,
            allow_redirects=True,
        )
        if audio_bytes:
            file_name = f"voice_{uuid.uuid4().hex[:16]}.mp3"
            file_path = os.path.join(CACHE_DIR, file_name)
            with open(file_path, "wb") as f:
                f.write(audio_bytes)
            return file_path
    except Exception as e:
        logger.error(f"Fallback TTS generation error: {e}")

    return None


def generate_ai_image(prompt: str) -> Optional[str]:
    """
    Generate an AI image using Pollinations.ai (free high-quality FLUX/SD, zero API key).
    Returns the file path of the generated .jpg image file.
    """
    if not prompt or len(prompt.strip()) < 2:
        prompt = "cute aesthetic girl holding flowers, masterpiece, 4k"

    encoded_prompt = urllib.parse.quote(prompt.strip()[:500])
    url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=768&height=768&nologo=true&seed={uuid.uuid4().int % 100000}"

    try:
        img_bytes = _safe_download_bytes(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=25,
            min_bytes=2000,
            max_bytes=10_000_000,
            allow_redirects=True,
            reject_text_types=True,
        )
        _valid_img_magic = bool(
            img_bytes
            and (
                img_bytes.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n"))
                or (img_bytes.startswith(b"RIFF") and img_bytes[8:12] == b"WEBP")
            )
        )
        if _valid_img_magic and 2000 < len(img_bytes) <= 10_000_000:
            file_name = f"image_{uuid.uuid4().hex[:16]}.jpg"
            file_path = os.path.join(CACHE_DIR, file_name)
            with open(file_path, "wb") as f:
                f.write(img_bytes)
            return file_path
    except Exception as e:
        logger.error(f"AI image generation error: {e}")

    return None

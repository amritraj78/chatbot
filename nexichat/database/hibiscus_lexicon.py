"""Quality gates & persona toxicity filters for collective reply/Q&A persistence."""

from __future__ import annotations

import re

_TOXIC_WORD_RE = re.compile(
    r"\b(priya|amrit|safone|rahul|farzii|mannat|jxtttvibes|kanhaiya|krrish|vinxvine|maahi)\b",
    re.IGNORECASE,
)

_TOXIC_PHRASES = (
    "as an ai",
    "i am an ai",
    "i'm an ai",
    "i am a chatbot",
    "i'm a chatbot",
    "language model",
    "virtual assistant",
    "artificial intelligence",
    "cannot assist",
    "how can i assist",
    "created by amrit",
    "maine is baare me search kiya",
    "maine is baare me pata lagaya",
    "abstracttext",
    "wikipedia",
    "convert currencies",
    "bus aur hell",
    "rhyme scheme",
    "what are u finding for",
    "kidnap kiya",
    "call kyu kiya",
    "local game ranking",
    "guessed the word in record time",
    "climb the mini-game leaderboard",
    "we need to obey",
    "we must obey",
    "strict length rule",
    "constraints:",
    "words per reply",
    "75% to 80%",
    "plain text with zero emojis",
    "emoji rule",
    "character prompt",
    "system prompt",
    "internal thought",
    "thinking process",
    "anshika_character_prompt",
    "maximum 3 to 12",
    "openai",
    "chatgpt",
    "gemini api",
    "groq api",
    "http 429",
    "rate limit reached",
    "traceback",
    "paisa ka need",
    "paise chahiye",
    "paise bhej",
    "send me money",
    "sochne do thoda",
    "thoda time toh do",
    "dekh nhi hi nahi",
    "dekh nahi hi nahi",
    "arey beta",
    "kar saktai",
    "help kar saktai",
    "saktai",
    "arey chill, bindaas",
)

_QUALITY_SPAM_RE = re.compile(
    r"(https?://|t\.me/|www\.|@\w{3,}|usdt|crypto|binance|aviator|betting|"
    r"join\s+channel|dm\s+for\s+paid|otp\s+send|\b(?:gpay|phonepe|paytm|upi)\b|\b\d{10,}\b)",
    re.IGNORECASE,
)

_MASCULINE_GROUP_SLANG_RE = re.compile(
    r"\b(bro+|bhai+|bhaiya|laund[ae]|ladka\s+hu|karunga|bolunga|jaunga|aaunga|rahunga|"
    r"khelunga|dekhunga|bhejunga|likhunga|sochunga|padhunga|sununga|so\s+jaunga|gaya\s+tha|"
    r"(?:[a-z]+\s+)?rah?a\s+h[ou]+n?|baitha\s+hu|thak\s+g(?:aya|ya)|"
    r"(?:karta|padhta|rehta|sochta|samajhta|jaanta|janta|dekhta|bolta|sunta|sakta|chahta|batata|puchta)\s+h[ou]+n?|"
    r"saktai|arey\s+beta|chal\s+be|nikal\s+be|mc|bc|bkl)\b",
    re.IGNORECASE,
)

_GREETING_SET = {"hi", "hii", "hiii", "hello", "helo", "hey", "heyy", "namaste", "hola", "sup"}
_SAD_MOOD_RE = re.compile(r"\b(sad\s+the|abhi\s+sad|udaas\s+the|ro\s+rahe|mood\s+off|mood\s+kharab|depressed)\b", re.IGNORECASE)
_REPEAT_CHAR6_RE = re.compile(r"(.)\1{5,}")
_ALPHA_WORD_RE = re.compile(r"[A-Za-z\u0900-\u0CFF]{2,}")
_PUNCT_STRIP_RE = re.compile(r"[^\w\s]")


def is_girl_persona_appropriate(text: str) -> bool:
    """Reject masculine first-person verbs and bro-slang when learning passive group replies."""
    if not text:
        return False
    return not bool(_MASCULINE_GROUP_SLANG_RE.search(text))


def is_toxic_or_canned_reply(text: str, allow_short: bool = False) -> bool:
    """Check if the text is robotic, search engine dump, contains third-party names, or mentions Priya / AI assistant."""
    if not text:
        return True
    cleaned = text.strip()
    if not allow_short and len(cleaned.split()) < 3:
        return True
    lower = cleaned.lower()
    if _TOXIC_WORD_RE.search(lower):
        return True
    return any(marker in lower for marker in _TOXIC_PHRASES)


def is_quality_db_reply(
    prompt: str,
    reply: str,
    reply_type: str = "text",
    *,
    require_girl_persona: bool = False,
) -> bool:
    """
    Strict quality gate before persisting replies into chatai / qa_memory / Telegram DB:
    Blocks toxic/AI-canned lines, URLs/handles, spam/promo, error dumps, gibberish, and command echoes.
    """
    if not prompt or not reply:
        return False
    p = str(prompt).strip()
    r = str(reply).strip()
    if not p or not r:
        return False

    if p.startswith(("/", "!", ".")) or len(p) < 2 or len(p) > 200:
        return False

    if reply_type != "text":
        return bool(r)

    if is_toxic_or_canned_reply(r):
        return False
    if r.startswith(("/", "!", ".")) or len(r) > 350 or len(r.split()) > 60:
        return False
    if p.lower() == r.lower():
        return False
    if _QUALITY_SPAM_RE.search(p) or _QUALITY_SPAM_RE.search(r):
        return False
    if require_girl_persona and not is_girl_persona_appropriate(r):
        return False
    if _REPEAT_CHAR6_RE.search(r):
        return False
    p_low_clean = _PUNCT_STRIP_RE.sub("", p.lower()).strip()
    if p_low_clean in _GREETING_SET and _SAD_MOOD_RE.search(r):
        return False
    if len(_ALPHA_WORD_RE.findall(r)) < 2:
        return False
    return True

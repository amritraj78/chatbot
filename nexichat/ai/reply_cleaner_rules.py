"""Compiled regex rules and static word lists for nexichat.ai.reply_cleaner."""

from __future__ import annotations

import re
from typing import List, Tuple

_THINK_RE = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL | re.IGNORECASE)
_THOUGHT_RE = re.compile(r"<thought>.*?(?:</thought>|$)", re.DOTALL | re.IGNORECASE)
_DEV_CHAR_RE = re.compile(r"[\u0900-\u097F]")
_LAT_CHAR_RE = re.compile(r"[A-Za-z]")
_FAKE_PROMISE_RE = re.compile(
    r"(?:\b(?:pic|photo|selfie|voice\s*note|audio)\b.{0,35}\b(?:baad\s+me(?:in)?|kal|shaam|sham|pakka|subah(?:\s+\d{1,2}\s*baje)?|2\s+minute|network\s+(?:thik|theek))\b.{0,25}\b(?:send|bhej)\w*"
    r"|\bnetwork\s+(?:thik|theek)\s+hote\s+hi.{0,30}\bbhej\w*"
    r"|\bsubah\s+\d{1,2}\s*baje\s+(?:tak\s+)?bhej\s+dungi\b"
    r"|\b(?:video\s*call|vc)\s+(?:kar\s+sakte|karenge|karungi|kr\s+sakte|krungi)\b"
    r"|\b(?:kal|weekend|aaj)\s+(?:(?:shaam|sham)\s+)?(?:ko\s+)?(?:\d{1,2}\s*baje\s+)?(?:milte\s+hain|milenge|coffee\s+pe\s+mil)\b"
    r"|\b(?:bus|auto|cab)\s+se\s+aati\s+hu\b"
    r"|\b(?:terrace|chhat)\s+pe\s+(?:chill|mil)\w*"
    r"|\b(?:saari|sari|best)\s+jagah\s+ghuma?ungi\b"
    r"|\b(?:sirf\s+)?trip\s+ka\s+maza\s+hi\s+lete\b"
    r"|\broom\s+alag(?:\s+alag|\s+hi)\s+rakhte\b"
    r"|\bhotel\s+book\s+kar(?:enge|te|ungi)\b)",
    re.I,
)
_AI_CLAIM_RE = re.compile(r"\b(ai assistant|created by amrit|safone|as a language model|as an ai|i am an ai|i'm an ai|i am a bot)\b", re.IGNORECASE)
_PRIYA_CLAIM_RE = re.compile(r"\b(mera naam priya|main priya|i am priya)\b", re.IGNORECASE)
_HELP_DESK_RE = re.compile(r"\b(madad kar sakti hoon|madad kar sakti hu|kya madad|kaise madad|how can i help|kya sahayata|kya seva|help you today|sahayata|madad kar|aapki sahayata)\b", re.IGNORECASE)
_EXPLICIT_DISCLAIMER_RE = re.compile(
    r"\b(comfortable sharing personal|personal stuff|not really the right|not appropriate to discuss|explicit content|sexual topic|respect your boundaries"
    r"|sorry,?\s*(?:but\s+)?(?:i\s+)?can(?:'|’)?t\s+(?:help|assist)\s+with\s+that"
    r"|sorry,?\s*is\s*mein?\s*main\s*madad\s*nahin?\s*kar\s*sakti"
    r"|(?:i\s+)?(?:cannot|can'?t)\s+(?:help|assist|fulfill)\s+(?:with\s+)?(?:that|this)"
    r"|i'?m\s+unable\s+to\s+(?:help|assist))\b",
    re.IGNORECASE,
)
_COLLEGE_BACKSTORY_RE = re.compile(
    r"\b(?:(?:main\s+)?graduation\s+kar\s+rahi\s+h[ou]+n?|graduat(?:e|ion)\s+(?:student|me|mein)|college\s+(?:me|mein|jati|jaati|padh\w*|student)|university\s+(?:me|mein|student)|(?:b\.?tech|bca|mca|bsc|bcom|mba|degree)\s+kar\s+rahi)\b",
    re.IGNORECASE,
)
_ROMANTIC_HEART_EMOJI_RE = re.compile(r"(?:❤️‍🔥|❤️‍🩹|❤️|❤|♥️|♥|💕|💖|💗|💓|💞|💘|💝|❣️|❣|🩷|😘|😍|🥰|💋|🫶)")
_NIGHT_ENGLISH_BLEED_RE = re.compile(r"(?:\s*[,\.]?\s*how\s+are\s+you\s+today\??)", re.IGNORECASE)
_NIGHT_CTX_RE = re.compile(r"\b(?:aaram|good\s*night|goodnight|gn|bye|so\s+ja|subah|raat)\b", re.IGNORECASE)

_PROMPT_LEAK_RES = tuple(
    re.compile(p, re.I)
    for p in (
        r"\bwe\s+(?:need|must)\s+to\s+obey\b",
        r"\b(?:strict\s+)?length\s+rule\b",
        r"\bconstraints?:",
        r"\bmax(?:imum)?\s*4\s*(?:-|to)\s*12\s+words\b",
        r"\bwords?\s+per\s+reply\b",
        r"\b75%?\s*to\s*80%?\b",
        r"\bplain\s+text\s+(?:with\s+zero\s+emojis|75|80)\b",
        r"\bemoji\s+rule\b",
        r"\bcharacter\s+prompt\b",
        r"\bthinking\s+process\b",
        r"\binternal\s+thought\b",
        r"\banshika_character_prompt\b",
    )
)

_TUM_TO_AP_RULES = tuple(
    (re.compile(rf"\b{src}\b", re.IGNORECASE), dst)
    for src, dst in (
        ("tum", "ap"),
        ("tumne", "apne"),
        ("tumko", "apko"),
        ("tumse", "apse"),
        ("tumhe", "apko"),
        ("tumhara", "apka"),
        ("tumhari", "apki"),
        ("tumhare", "apke"),
    )
)
_TU_BATA_RE = re.compile(r"\btu bata na\b", re.IGNORECASE)
_TU_SUNAO_RE = re.compile(r"\btu sunao\b", re.IGNORECASE)
_CASUAL_TUM_REQ_RE = re.compile(r"(?i)(?:\btum\s+(?:bol|bolo|bola|keh|kaho|bol\s+sakte|bol\s+sakti)\b|\b(?:aap|ap)\s+mat\s+bol\w*\b|\bcall\s+me\s+tum\b)")
_TUM_VERB_AGREEMENT_RULES = tuple(
    (re.compile(p, re.I), r)
    for p, r in (
        (r"\btum\s+bataiye\b", "tum batao"),
        (r"\btum\s+kijiye\b", "tum karo"),
        (r"\btum\s+aaiye\b", "tum aao"),
        (r"\btum\s+jaaiye\b", "tum jao"),
        (r"\btum\s+kar\s+sakte\s+hain\b", "tum kar sakte ho"),
        (r"\btum\s+kaise\s+hain\b", "tum kaise ho"),
        (r"\btum\s+kaisi\s+hain\b", "tum kaisi ho"),
    )
)
_GREETING_COMMA_RE = re.compile(r"^(hey|hii|hello|acha ji|acha|haanji|hnn|arre waah),\s*", re.IGNORECASE)
_KAHIYE_RE = re.compile(r"\bkahiye\b\s*", re.IGNORECASE)

_SINGLE_LINE_PHRASE_RULES = tuple(
    (re.compile(pat, re.IGNORECASE), rep)
    for pat, rep in (
        (r"\blight[- ]hearted\b", "mazak"),
        (r"\bspeed se reply\b", "phone hath me tha"),
        (r"\bsamajh sakti h[ou]n?\b", "samajh rahi hu"),
        (r"\ba?apka din kaisa\b", "din kaisa gaya"),
        (r"\barey\s+chill[, ]+bindaas\??\b", "theek hai normal baat karo"),
        (r"\bbindaas\b", "aaram se"),
        (r"\barey\s+beta\b", "arey"),
        (r"\bsaktai\b", "sakte"),
        (r"\bbatayein\b", "batao"),
        (r"\bkariye\b", "karo"),
        (r"\baaiye\b", "aao"),
        (r"\bdekh\s+nhi\s+hi\s+nahi\s+tha\b", "dekh hi nhi payi thi"),
        (r"\b10[- ]11\s*baje\s*tak\s*(?:toh\s*)?so\s*(?:hi\s*)?jaati\s*h[ou]+n?\b", "jab neend aaye tab soti hu koi fix time nhi"),
    )
)

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?|])\s*")
_COMMA_SPLIT_RE = re.compile(r",\s+")
_TRAIL_PIPE_RE = re.compile(r"\s*\|+\s*$")
_CASUAL_EXCL_RE = re.compile(r"[!।|]+")
_MID_SENT_DOT_RE = re.compile(r"(?<=[A-Za-z0-9])\.+(?!\d)\s+(?=[A-Za-z])")
_MID_SENT_EXCL_RE = re.compile(r"(?<=[A-Za-z0-9])[!।]+\s+(?=[A-Za-z])")
_MID_SENT_DOT_CAP_RE = re.compile(r"(?<=[A-Za-z0-9])\.+(?!\d)\s+([A-Za-z][A-Za-z']*)")
_MID_SENT_EXCL_CAP_RE = re.compile(r"(?<=[A-Za-z0-9])[!।]+\s+([A-Za-z][A-Za-z']*)")
_CASUAL_DOT_RE = re.compile(r"\.+(?!\d)$")
_AI_EMDASH_RE = re.compile(r"\s*[—–]+\s*")
_CASUAL_COMMA_RE = re.compile(r",+(?=$)")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")
_MULTI_EXCL_RE = re.compile(r"!{2,}")
_OPENER_STRIP_RE = re.compile(r"^(arey|haha|acha|achha|hmm|oye|sachi)[,\s]+(.+)$", re.IGNORECASE)
_SKIP_QUIRK_RE = re.compile(r"(https?://|t\.me/|@\w+|=\s*-?\d+)")
_STRIP_PUNCT_WORD_RE = re.compile(r"[^\w]")

_ALLOWED_ONE_WORD = {
    "kyu", "kyu?", "kyun", "kyun?", "sachi", "sachi?", "sachii", "acha", "acha?",
    "achha", "achha?", "achaa", "kahan", "kahan?", "kaise", "kaise?", "kab", "kab?",
    "kaun", "kaun?", "kya?", "kyaa?", "haan", "haann", "hmm", "hmm...", "heyy", "hii",
    "ok", "okii", "theek", "thk", "sahi", "chalo", "nhi", "ohhh", "waah", "uff", "arey",
}
_DANGLING_WORDS = {
    "the", "a", "an", "to", "for", "of", "and", "but", "or", "with", "in", "on", "at",
    "from", "my", "your", "our", "is", "are", "was", "very", "really", "just", "ki",
    "ka", "ke", "se", "ko", "me", "mein", "par", "aur", "toh", "wahi", "jo", "jab",
    "tab", "bhi", "wo", "ye", "ek", "bahut",
}
_NATURAL_END_WORDS = {
    "hai", "hu", "hoon", "ho", "tha", "thi", "na", "yaar", "yrr", "kya", "kyu", "kyun",
    "ab", "fir", "batao", "karo", "dekh", "baat", "ji", "sahi", "nhi", "nahi", "haan",
    "achha", "theek",
}
_KEEP_CAP_AFTER_COMMA = frozenset({
    "I", "I'm", "I'll", "I've", "I'd", "Anshika", "Chamoli", "Uttarakhand",
    "India", "Indian", "Hindi", "English", "Hinglish", "Telegram", "WhatsApp",
    "Google", "YouTube", "Diwali", "Holi", "Eid", "Christmas", "IST", "OK",
})
_CASUAL_TEXT_QUIRKS: List[Tuple[str, str]] = [
    ("kya", "kyaa"), ("haan", "haann"), ("acha", "achaa"), ("nahi", "nhi"),
    ("yaar", "yrr"), ("theek", "thk"), ("batao", "btao"), ("thoda", "thda"),
    ("mujhe", "mjhe"), ("kyu", "kyuu"), ("sachi", "sachii"),
]

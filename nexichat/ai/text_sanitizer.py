"""Emoji moderation, meta-silence filters & duplicate/gender text sanitizers."""

from __future__ import annotations

import random
import re

EMOJI_PATTERN = re.compile(
    r"(?:[\U0001F1E6-\U0001F1FF]{2}|"
    r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u231A-\u23FA\u2B50-\u2B55]"
    r"(?:[\ufe00-\ufe0f\U0001F3FB-\U0001F3FF])?"
    r"(?:\u200d[\U0001F300-\U0001FAFF\u2600-\u27BF\u231A-\u23FA\u2B50-\u2B55][\ufe00-\ufe0f\U0001F3FB-\U0001F3FF]?)*)"
)

_META_SILENCE_RE = re.compile(
    r"^(?:[\(\[]\s*)?(?:"
    r"कोई\s*जवाब\s*नहीं|कोई\s*उत्तर\s*नहीं|चुप|खामोश|"
    r"no\s*reply|no\s*response|stay\s*silent|silent|silence|chup|ignored|seen\s*only|"
    r"do\s*not\s*reply|don'?t\s*reply|nothing\s*to\s*say"
    r")(?:\s*[\)\]])?[\s\.!]*$",
    re.IGNORECASE,
)

_USER_SILENCE_REQUEST_RE = re.compile(
    r"\b(?:reply\s*mat\s*kr?na|reply\s*mat\s*karo|chup\s*chap\s*off|offline\s*ho\s*jao?|"
    r"mat\s*bolo\s*ab|ab\s*reply\s*mat|seen\s*kr?ke\s*so\s*jao|don'?t\s*reply|stop\s*replying)\b",
    re.IGNORECASE,
)

_GOODBYE_TURN_RE = re.compile(
    r"\b(?:good\s*night|goodnight|gn\b|shubh\s*ratri|bye+|byee+|tata|alvida|"
    r"offline\s*ho\s*rah[ia]|so\s*jaati\s*h[ou]+n?|sone\s*ja\s*rah[ia]|"
    r"baad\s*mein?\s*(?:milte|baat\s*kar)|take\s*care|tc\b|kal\s*milte)\b",
    re.IGNORECASE,
)

_DRY_ACK_AFTER_BYE_RE = re.compile(
    r"^(?:hm+|hmm+|hmmm+|ok+|okk+|okii+|ha+|haa+|haan+|hn+|hnn+|k|kk|"
    r"bye+|byee+|by+|good\s*night|goodnight|gn8?|gn\s*sd|sd|sweet\s*dreams|"
    r"tc|take\s*care|thk|theek(?:\s*hai)?|so\s*jao?|subh\s*ratri|shubh\s*ratri|"
    r"sleep\s*well|rest\s*well|kal\s*milte(?:\s*hai)?|ok+\s*gn|hm+\s*gn|"
    r"ha+\s*bye+|hm+\s*good\s*night|hm+\s*bye+|ok+\s*bye+|acha+\s*bye+|ok+\s*bye+\s*tc|"
    r"good\s*night\s*(?:sweet\s*dreams|sd|take\s*care|tc)|"
    r"👍|🙏|❤️|👌|👋|😴|🌙|✨|💤|\s|\.|!)+$",
    re.IGNORECASE,
)

_SLEEP_TRAP_RE = re.compile(
    r"^(?:so\s*g(?:ye|aye|ayi|yi)(?:\s+(?:ho|kya|na)){0,3}\??|so\s*gaye\??|uth\s*gayi\??|"
    r"sone\s*(?:ja|j[ao])(?:\s*rahi)?(?:\s*ho)?\??|so\s*ja+\s*na+\??|"
    r"neend\s*(?:nhi|nahi)\s*a+yi\??|abhi\s*(?:nhi|nahi)\s*so(?:yi|ye)\??|"
    r"jag\s*rahi\s*ho\??|online\s*ho\??|hm+|hmm+|bye+|good\s*night|sweet\s*dreams|gn8?|ok+)[\s\?\.!]*$",
    re.IGNORECASE,
)

_BOT_GOODNIGHT_LOCK_RE = re.compile(
    r"\b(?:good\s*night|goodnight|gn\b|offline\s*ho\s*rah[ia]|so\s*jaati\s*h[ou]+n?|"
    r"sone\s*ja\s*rah[ia]|sweet\s*dreams|ab\s*so\s*rah[ia])\b",
    re.IGNORECASE,
)

_MULTI_WS_RE = re.compile(r"\s+")
_PUNCT_SPACE_RE = re.compile(r"\s+([?.!,])")
_DOUBLE_NEG_RE = re.compile(r"\b(?:nhi|nahi|nh)\s+hi\s+(nhi|nahi|nh)\b", re.IGNORECASE)
_DUP_NEG_WORD_RE = re.compile(r"\b(nhi|nahi)\s+\1\b", re.IGNORECASE)
_WEIRD_MOON_EMOJI_RE = re.compile(r"(?:👍🏻?\s*🌚+|🌚+)")
_LLM_META_TAIL_RE = re.compile(r"(?:[\.\!\?\s]*(?:oops,?\s*i'?m\s+done|end\s+of\s+response|\[end\]|<\|eot_id\|>))[\.\!\s]*$", re.IGNORECASE)
_ROBOTIC_ASSISTANT_RULES = (
    (re.compile(r"\bhow\s+can\s+i\s+(?:assist|help)\s+you(?:\s+today)?\??", re.IGNORECASE), "batao kya baat hai"),
    (re.compile(r"\b(?:please\s+)?feel\s+free\s+to\s+(?:ask|reach\s+out|let\s+me\s+know)[^.!?]*[.!?]?", re.IGNORECASE), ""),
    (re.compile(r"\blet\s+me\s+know\s+if\s+you\s+(?:need|have)\s+(?:anything\s+else|any\s+other\s+questions?)[^.!?]*[.!?]?", re.IGNORECASE), ""),
    (re.compile(r"^(?:certainly|absolutely|of\s+course)[!,.\s]+", re.IGNORECASE), "haan "),
    (re.compile(r"\bi\s+understand\s+your\s+(?:concern|frustration)[,.\s]*", re.IGNORECASE), "samajh sakti hu yaar "),
)
_WORD_SCAN_RE = re.compile(r"\S+")
_ALNUM_ASCII_RE = re.compile(r"[^a-z0-9]")
_ALNUM_INDIC_RE = re.compile(r"[^a-z0-9\u0900-\u097F]")

_DEVANAGARI_SLIP_MAP = {
    "समझ गया": "samajh gayi", "समझ गई": "samajh gayi", "ठीक है": "theek hai",
    "ऐसा नहीं कर सकती": "aisa nahi kar sakti", "कोई बात नहीं": "koi baat nahi", "अच्छा ठीक है": "achha theek hai",
    "तुम्हें": "tumhe", "तुम्हारा": "tumhara", "तुम्हारी": "tumhari", "तुम्हारे": "tumhare", "तुम": "tum",
    "आप": "aap", "मैं": "main", "क्या": "kya", "क्यों": "kyun", "कैसे": "kaise", "कर": "kar",
    "रहे": "rahe", "रहा": "raha", "रही": "rahi", "हूँ": "hu", "हूं": "hu", "हो": "ho", "हैं": "hain", "है": "hai",
    "अच्छा": "achha", "यार": "yaar", "बस": "bas", "अभी": "abhi", "मेरा": "mera", "मेरी": "meri",
    "तेरा": "tera", "तेरी": "teri", "हाँ": "haan", "हां": "haan", "नहीं": "nahi", "नही": "nahi",
    "अगली": "agli", "अगले": "agle", "अगला": "agla", "चाहिए": "chahiye", "कल": "kal", "आज": "aaj",
}
_DEV_CHAR_CHECK_RE = re.compile(r"[\u0900-\u097F]")
_LAT_CHAR_CHECK_RE = re.compile(r"[A-Za-z]")
_TUMHE_KYA_KAR_RE = re.compile(r"\btumhe\s+(kya\s+kar\s+rahe\s+ho)\b", re.IGNORECASE)

_SLASH_PAIR_RE = re.compile(r"(?<![/:.])\b([A-Za-z]{3,16})/([A-Za-z]{3,16})\b(?!/)")
_SKIP_SLASH_WORDS = frozenset({"http", "https", "com", "org", "net", "amp"})

_FEMALE_SELF_VERB_RULES = (
    (re.compile(r"\bsamajh\s+g(?:aya|ya)\b", re.IGNORECASE), "samajh gayi"),
    (re.compile(r"\b([a-z]{2,18})\s+g(?:aya|ya)\s+h[ou]+n?\b", re.IGNORECASE), r"\1 gayi hu"),
    (re.compile(r"\b(main|mai|me)\s+(thak|so|aa|ja|bhool|ruk|ban)\s+g(?:aya|ya)\b", re.IGNORECASE), r"\1 \2 gayi"),
    (re.compile(r"\b([a-z]{2,18})\s+ra?ha\s+h(?:u+n?|oo+n?)\b", re.IGNORECASE), r"\1 rahi hu"),
    (re.compile(r"\bra?ha\s+h(?:u+n?|oo+n?)\b", re.IGNORECASE), "rahi hu"),
    (re.compile(r"\b(kar|padh|reh|soch|samajh|jaan|jan|dekh|bol|sun|likh|bhej|chah|sak|paa|bat|puch|maan|man|kha|pi|rakh)ta\s+h(?:[ou]+n?)?\b", re.IGNORECASE), r"\1ti hu"),
    (re.compile(r"\b(kar|bol|ja|dekh|bhej|soch|likh|aa|kha|pi|rakh|padh|sun|mil|d|l|samjh|bata)unga\b", re.IGNORECASE), r"\1ungi"),
    (re.compile(r"\b(main|mai|maine|tabhi\s+toh?|isliye)\s+bola\b", re.IGNORECASE), r"\1 boli"),
    (re.compile(r"\bkhila\s+denge\b", re.IGNORECASE), "khila dungi"),
    (re.compile(r"\b(busy|free|online|offline|bimar|tired|pareshan|ready|khush|udaas|late|rude|mean|quiet|moody|angry|sad|upset|akela|bored)\s+tha\b", re.IGNORECASE), r"\1 thi"),
    (re.compile(r"(?<!\bphone\s)(?<!\bmobile\s)(?<!\bfone\s)\b(silent)\s+tha\b", re.IGNORECASE), r"\1 thi"),
    (re.compile(r"\b(aay|gay|baith|soy|uth|thak)a\s+tha\b", re.IGNORECASE), r"\1i thi"),
    (re.compile(r"\b(main|mai)\s+((?:[a-z]{2,14}\s+){0,2}(?:ja|aa|kar|soch|dekh|bol|padh|reh|kha|pi|sun))\s+raha\s+tha\b", re.IGNORECASE), r"\1 \2 rahi thi"),
    (re.compile(r"(?<!\bmain\s)(?<!\bmai\s)\b(kahan|kidhar|kyun?|kab|kaise)((?:\s+[a-z]{2,14}){0,2}\s+(?:ja|aa|dekh|kar|padh|bol|sun|kha|pi|soch|reh))\s+rahi\s+h(?:[ou]+n?)?(?!\s*(?:main|mai)\b)(?=[?\s!.,]*$|(?:\s+(?:fir|phir|ab|abhi|kya|yaar|bhai|ji)\b))", re.IGNORECASE), r"\1\2 rahe ho"),
    (re.compile(r"(?<!\bmain\s)(?<!\bmai\s)\b(ja|aa|dekh|kar|padh|bol|sun|kha|pi)\s+rahi\s+h(?:[ou]+n?)?\s+(kya)\b", re.IGNORECASE), r"\1 rahe ho \2"),
    (re.compile(r"\bdekh(?:a)?\s+(?:nhi|nahi)(?:\s+hi\s+(?:nhi|nahi))?\s+tha\b", re.IGNORECASE), "dekh hi nhi payi thi"),
    (re.compile(r"\b(?:blushing|blush)\s+ho\s+rahi\s+h[ou]+n?\b", re.IGNORECASE), "aise mat bolo"),
    (re.compile(r"\bbestu+(?:\s+ji)?\b", re.IGNORECASE), "yaar"),
    (re.compile(r"\bover[- ]flattery\b", re.IGNORECASE), "itni tareef"),
    (re.compile(r"\bsaktai\b", re.IGNORECASE), "sakte"),
    (re.compile(r"\b(arey|arre|oye)\s+beta\b", re.IGNORECASE), r"\1"),
    (re.compile(r"\b(arey|arre|oye)\s+pagli\b", re.IGNORECASE), r"\1 pagal"),
    (re.compile(r"\bthodi\s+sa\b", re.IGNORECASE), "thoda sa"),
    (re.compile(r"\bchalna[- ]firna\s+ho\s+gayi\s+thi\b", re.IGNORECASE), "chalna-firna ho gaya tha"),
    (re.compile(r"\bAashika\b"), "Anshika"),
    (re.compile(r"\bAnshika\s+(?:Sharma|Bisht|Verma|Singh)\b", re.IGNORECASE), "Anshika"),
)


def moderate_emojis(text: str) -> str:
    """Keep ~75% plain text and cap remaining messages to 1 single trailing emoji."""
    if not text:
        return text
    emojis = EMOJI_PATTERN.findall(text)
    if not emojis:
        return text
    if random.random() < 0.75:
        cleaned = EMOJI_PATTERN.sub("", text)
        cleaned = _MULTI_WS_RE.sub(" ", cleaned).strip()
        cleaned = _PUNCT_SPACE_RE.sub(r"\1", cleaned)
        return cleaned or text
    chosen_emoji = emojis[0]
    cleaned = EMOJI_PATTERN.sub("", text)
    cleaned = _MULTI_WS_RE.sub(" ", cleaned).strip()
    cleaned = _PUNCT_SPACE_RE.sub(r"\1", cleaned)
    return f"{cleaned} {chosen_emoji}" if cleaned else chosen_emoji


def _truncate_preserving_paragraphs(text: str, max_words: int) -> str:
    """Truncate multi-line answers up to max_words while keeping paragraph breaks intact."""
    if max_words <= 0:
        return ""
    count = 0
    end_idx = len(text)
    for m in _WORD_SCAN_RE.finditer(text):
        count += 1
        if count == max_words:
            end_idx = m.end()
            break
    return text[:end_idx].strip()


def is_meta_silence_reply(text: str) -> bool:
    """Return True if the model emitted meta-text like '(कोई जवाब नहीं)' or '(no reply)'."""
    if not text:
        return False
    stripped = str(text).strip()
    return True if not stripped else bool(_META_SILENCE_RE.match(stripped))


def _fix_glued_and_duplicate_phrases(text: str) -> str:
    """Fix glued duplicates like 'tik hai, chill karotheek hai, chill karo' or repeated bubbles."""
    if not text:
        return text
    t = text.strip()
    n = len(t)
    if n >= 14:
        for split_idx in range(max(6, n // 2 - 4), min(n - 5, n // 2 + 5)):
            left = t[:split_idx].strip(" ,.!|")
            right = t[split_idx:].strip(" ,.!|")
            if left and right:
                l_norm = _ALNUM_ASCII_RE.sub("", left.lower())
                r_norm = _ALNUM_ASCII_RE.sub("", right.lower())
                if l_norm and r_norm and (
                    l_norm == r_norm
                    or (len(l_norm) >= 8 and (l_norm in r_norm or r_norm in l_norm))
                    or (len(l_norm) >= 10 and len(r_norm) >= 10 and sum(a == b for a, b in zip(l_norm, r_norm, strict=False)) / max(len(l_norm), len(r_norm)) >= 0.78)
                ):
                    return right if len(right) >= len(left) else left
    if "||" in t:
        parts = [p.strip() for p in t.split("||") if p.strip()]
        deduped = []
        seen_norms = []
        for p in parts:
            pn = _ALNUM_INDIC_RE.sub("", p.lower())
            if pn and any(pn == sn or (len(pn) >= 8 and (pn in sn or sn in pn)) for sn in seen_norms):
                continue
            deduped.append(p)
            seen_norms.append(pn)
        if deduped:
            t = " || ".join(deduped)
    return t


_HINGLISH_NATURAL_RULES = (
    (re.compile(r"\bchill\s+mode\b", re.IGNORECASE), "relax mode"),
    (re.compile(r"\bchill\s+maar\w*\b", re.IGNORECASE), "relax kar"),
    (re.compile(r"\bchill\s+out\b", re.IGNORECASE), "relax kar"),
    (re.compile(r"\bchill\s+champ\b", re.IGNORECASE), "cool champ"),
    (re.compile(r"\bhum\s+dono\s+chill\b", re.IGNORECASE), "hum dono relax karein"),
    (re.compile(r"\bchill\s+(?:karte|karenge|kar\s+rahe|kar\s+rahi)\b", re.IGNORECASE), "aaram se baat karte"),
    (re.compile(r"\bchill\s+karo?\b", re.IGNORECASE), "aaram karo"),
    (re.compile(r"\bchill\b", re.IGNORECASE), "relax"),
    (re.compile(r"\bdinner\b", re.IGNORECASE), "raat ka khana"),
    (re.compile(r"\blunch\b", re.IGNORECASE), "dopahar ka khana"),
    (re.compile(r"\bbreakfast\b", re.IGNORECASE), "nashta"),
    (re.compile(r"\bvibe(?:s)?\b", re.IGNORECASE), "mahaul"),
    (re.compile(r"\bawesome\b", re.IGNORECASE), "zabardast"),
    (re.compile(r"\bcomforting\b", re.IGNORECASE), "halki aur achi"),
    (re.compile(r"\bzyada\s+stress\s+mat\s+lena\b", re.IGNORECASE), "zyada tension mat lena"),
)


def _sanitize_gender_and_script_slips(
    text: str,
    *,
    prefer_roman_hinglish: bool = False,
    replace_cliches: bool = False,
) -> str:
    """Fix male self-reference verbs, AI-English buzzwords, and Devanagari slips in Roman Hinglish chats."""
    if not text:
        return text
    t = text.strip()
    if t in _DEVANAGARI_SLIP_MAP:
        return _DEVANAGARI_SLIP_MAP[t]
    _is_mixed_roman = bool(
        _DEV_CHAR_CHECK_RE.search(t)
        and len(_LAT_CHAR_CHECK_RE.findall(t)) >= len(_DEV_CHAR_CHECK_RE.findall(t))
    )
    if prefer_roman_hinglish or _is_mixed_roman:
        for dev, rom in _DEVANAGARI_SLIP_MAP.items():
            if dev in t:
                t = t.replace(dev, rom)
        t = _TUMHE_KYA_KAR_RE.sub(r"tum \1", t)
    for pat, repl in _FEMALE_SELF_VERB_RULES:
        t = pat.sub(repl, t)
    for pat, repl in _ROBOTIC_ASSISTANT_RULES:
        t = pat.sub(repl, t)
    if replace_cliches:
        for pat, repl in _HINGLISH_NATURAL_RULES:
            t = pat.sub(repl, t)
    t = _DOUBLE_NEG_RE.sub(r"hi \1", t)
    t = _DUP_NEG_WORD_RE.sub(r"\1", t)
    t = _SLASH_PAIR_RE.sub(lambda m: m.group(0) if (m.group(1).lower() in _SKIP_SLASH_WORDS or m.group(2).lower() in _SKIP_SLASH_WORDS) else f"{m.group(1)} ya {m.group(2)}", t)
    t = _LLM_META_TAIL_RE.sub("", _WEIRD_MOON_EMOJI_RE.sub("", t)).strip()
    return t

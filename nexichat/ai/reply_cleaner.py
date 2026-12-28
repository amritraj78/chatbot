"""Girl reply sanitizer, punctuation/length balancer & casual human texting quirks."""

from __future__ import annotations

import random
import re
from typing import List, Optional, Set, Tuple

from nexichat.ai.knowledge_bank import GIRL_FALLBACK_REPLIES
from nexichat.ai.safety_guards import (
    _DOUBLE_GREETING_RE,
    _MALE_GF_CLAIM_RE,
    _MONEY_SOLICIT_RE,
    _PHONE_LEAK_RE,
    _ROMANTIC_LOVE_LEAK_RE,
    _STRANGER_PERSONAL_LEAK_RE,
    is_canonical_crisis_reply,
)
from nexichat.ai.text_sanitizer import (
    EMOJI_PATTERN,
    _fix_glued_and_duplicate_phrases,
    _sanitize_gender_and_script_slips,
    _truncate_preserving_paragraphs,
    is_meta_silence_reply,
    moderate_emojis,
)

_THINK_RE = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL | re.IGNORECASE)
_THOUGHT_RE = re.compile(r"<thought>.*?(?:</thought>|$)", re.DOTALL | re.IGNORECASE)
_DEV_CHAR_RE = re.compile(r"[\u0900-\u097F]")
_LAT_CHAR_RE = re.compile(r"[A-Za-z]")
_FAKE_PROMISE_RE = re.compile(r"(?:\b(?:pic|photo|selfie|voice\s*note|audio)\b.{0,35}\b(?:baad\s+me(?:in)?|kal|shaam|sham|pakka|subah(?:\s+\d{1,2}\s*baje)?|2\s+minute|network\s+(?:thik|theek))\b.{0,25}\b(?:send|bhej)\w*|\bnetwork\s+(?:thik|theek)\s+hote\s+hi.{0,30}\bbhej\w*|\bsubah\s+\d{1,2}\s*baje\s+(?:tak\s+)?bhej\s+dungi\b|\b(?:video\s*call|vc)\s+(?:kar\s+sakte|karenge|karungi|kr\s+sakte|krungi)\b|\b(?:kal|weekend|aaj)\s+(?:(?:shaam|sham)\s+)?(?:ko\s+)?(?:\d{1,2}\s*baje\s+)?(?:milte\s+hain|milenge|coffee\s+pe\s+mil)\b|\b(?:bus|auto|cab)\s+se\s+aati\s+hu\b|\b(?:terrace|chhat)\s+pe\s+(?:chill|mil)\w*|\b(?:saari|sari|best)\s+jagah\s+ghuma?ungi\b|\b(?:sirf\s+)?trip\s+ka\s+maza\s+hi\s+lete\b|\broom\s+alag(?:\s+alag|\s+hi)\s+rakhte\b|\bhotel\s+book\s+kar(?:enge|te|ungi)\b)", re.I)
_AI_CLAIM_RE = re.compile(r"\b(ai assistant|created by amrit|safone|as a language model|as an ai|i am an ai|i'm an ai|i am a bot)\b", re.IGNORECASE)
_PRIYA_CLAIM_RE = re.compile(r"\b(mera naam priya|main priya|i am priya)\b", re.IGNORECASE)
_HELP_DESK_RE = re.compile(r"\b(madad kar sakti hoon|madad kar sakti hu|kya madad|kaise madad|how can i help|kya sahayata|kya seva|help you today|sahayata|madad kar|aapki sahayata)\b", re.IGNORECASE)
_EXPLICIT_DISCLAIMER_RE = re.compile(r"\b(comfortable sharing personal|personal stuff|not really the right|not appropriate to discuss|explicit content|sexual topic|respect your boundaries|sorry,?\s*(?:but\s+)?(?:i\s+)?can(?:'|’)?t\s+(?:help|assist)\s+with\s+that|sorry,?\s*is\s*mein?\s*main\s*madad\s*nahin?\s*kar\s*sakti|(?:i\s+)?(?:cannot|can'?t)\s+(?:help|assist|fulfill)\s+(?:with\s+)?(?:that|this)|i'?m\s+unable\s+to\s+(?:help|assist))\b", re.IGNORECASE)
_COLLEGE_BACKSTORY_RE = re.compile(r"\b(?:(?:main\s+)?graduation\s+kar\s+rahi\s+h[ou]+n?|graduat(?:e|ion)\s+(?:student|me|mein)|college\s+(?:me|mein|jati|jaati|padh\w*|student)|university\s+(?:me|mein|student)|(?:b\.?tech|bca|mca|bsc|bcom|mba|degree)\s+kar\s+rahi)\b", re.IGNORECASE)
_ROMANTIC_HEART_EMOJI_RE = re.compile(r"(?:❤️‍🔥|❤️‍🩹|❤️|❤|♥️|♥|💕|💖|💗|💓|💞|💘|💝|❣️|❣|🩷|😘|😍|🥰|💋|🫶)")
_NIGHT_ENGLISH_BLEED_RE = re.compile(r"(?:\s*[,\.]?\s*how\s+are\s+you\s+today\??)", re.IGNORECASE)

_PROMPT_LEAK_RES = tuple(re.compile(p, re.I) for p in (r"\bwe\s+(?:need|must)\s+to\s+obey\b", r"\b(?:strict\s+)?length\s+rule\b", r"\bconstraints?:", r"\bmax(?:imum)?\s*4\s*(?:-|to)\s*12\s+words\b", r"\bwords?\s+per\s+reply\b", r"\b75%?\s*to\s*80%?\b", r"\bplain\s+text\s+(?:with\s+zero\s+emojis|75|80)\b", r"\bemoji\s+rule\b", r"\bcharacter\s+prompt\b", r"\bthinking\s+process\b", r"\binternal\s+thought\b", r"\banshika_character_prompt\b"))

_TUM_TO_AP_RULES = tuple((re.compile(rf"\b{src}\b", re.IGNORECASE), dst) for src, dst in (
    ("tum", "ap"), ("tumne", "apne"), ("tumko", "apko"), ("tumse", "apse"),
    ("tumhe", "apko"), ("tumhara", "apka"), ("tumhari", "apki"), ("tumhare", "apke"),
))
_TU_BATA_RE = re.compile(r"\btu bata na\b", re.IGNORECASE)
_TU_SUNAO_RE = re.compile(r"\btu sunao\b", re.IGNORECASE)
_CASUAL_TUM_REQ_RE = re.compile(r"(?i)(?:\btum\s+(?:bol|bolo|bola|keh|kaho|bol\s+sakte|bol\s+sakti)\b|\b(?:aap|ap)\s+mat\s+bol\w*\b|\bcall\s+me\s+tum\b)")
_TUM_VERB_AGREEMENT_RULES = tuple((re.compile(p, re.I), r) for p, r in ((r"\btum\s+bataiye\b", "tum batao"), (r"\btum\s+kijiye\b", "tum karo"), (r"\btum\s+aaiye\b", "tum aao"), (r"\btum\s+jaaiye\b", "tum jao"), (r"\btum\s+kar\s+sakte\s+hain\b", "tum kar sakte ho"), (r"\btum\s+kaise\s+hain\b", "tum kaise ho"), (r"\btum\s+kaisi\s+hain\b", "tum kaisi ho")))
def detect_casual_tum_request(user_text: str) -> bool: return bool(user_text and _CASUAL_TUM_REQ_RE.search(str(user_text)))
_GREETING_COMMA_RE = re.compile(r"^(hey|hii|hello|acha ji|acha|haanji|hnn|arre waah),\s*", re.IGNORECASE)
_KAHIYE_RE = re.compile(r"\bkahiye\b\s*", re.IGNORECASE)

_SINGLE_LINE_PHRASE_RULES = tuple((re.compile(pat, re.IGNORECASE), rep) for pat, rep in (
    (r"\blight[- ]hearted\b", "mazak"), (r"\bspeed se reply\b", "phone hath me tha"),
    (r"\bsamajh sakti h[ou]n?\b", "samajh rahi hu"), (r"\ba?apka din kaisa\b", "din kaisa gaya"),
    (r"\barey\s+chill[, ]+bindaas\??\b", "theek hai normal baat karo"), (r"\bbindaas\b", "aaram se"),
    (r"\barey\s+beta\b", "arey"), (r"\bsaktai\b", "sakte"), (r"\bbatayein\b", "batao"),
    (r"\bkariye\b", "karo"), (r"\baaiye\b", "aao"),
    (r"\bdekh\s+nhi\s+hi\s+nahi\s+tha\b", "dekh hi nhi payi thi"),
    (r"\b10[- ]11\s*baje\s*tak\s*(?:toh\s*)?so\s*(?:hi\s*)?jaati\s*h[ou]+n?\b", "jab neend aaye tab soti hu koi fix time nhi"),
))

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?|])\s*")
_COMMA_SPLIT_RE = re.compile(r",\s+")
_TRAIL_PIPE_RE = re.compile(r"\s*\|+\s*$")
_CASUAL_EXCL_RE = re.compile(r"[!।|]+")
_MID_SENT_DOT_RE = re.compile(r"(?<=[A-Za-z0-9])\.+(?!\d)\s+(?=[A-Za-z])")
_MID_SENT_EXCL_RE = re.compile(r"(?<=[A-Za-z0-9])[!।]+\s+(?=[A-Za-z])")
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
_DANGLING_WORDS = {"the", "a", "an", "to", "for", "of", "and", "but", "or", "with", "in", "on", "at", "from", "my", "your", "our", "is", "are", "was", "very", "really", "just", "ki", "ka", "ke", "se", "ko", "me", "mein", "par", "aur", "toh", "wahi", "jo", "jab", "tab", "bhi", "wo", "ye", "ek", "bahut"}
_NATURAL_END_WORDS = {"hai", "hu", "hoon", "ho", "tha", "thi", "na", "yaar", "yrr", "kya", "kyu", "kyun", "ab", "fir", "batao", "karo", "dekh", "baat", "ji", "sahi", "nhi", "nahi", "haan", "achha", "theek"}
_KEEP_CAP_AFTER_COMMA = frozenset({
    "I", "I'm", "I'll", "I've", "I'd", "Anshika", "Chamoli", "Uttarakhand",
    "India", "Indian", "Hindi", "English", "Hinglish", "Telegram", "WhatsApp",
    "Google", "YouTube", "Diwali", "Holi", "Eid", "Christmas", "IST", "OK",
})


def _lower_after_comma(match: re.Match[str]) -> str:
    word = match.group(1)
    if word in _KEEP_CAP_AFTER_COMMA or (word.isupper() and len(word) >= 2):
        return f", {word}"
    if word[0].isupper() and (len(word) == 1 or word[1:].islower()):
        return f", {word[0].lower()}{word[1:]}"
    return f", {word}"
_CASUAL_TEXT_QUIRKS: List[Tuple[str, str]] = [("kya", "kyaa"), ("haan", "haann"), ("acha", "achaa"), ("nahi", "nhi"), ("yaar", "yrr"), ("theek", "thk"), ("batao", "btao"), ("thoda", "thda"), ("mujhe", "mjhe"), ("kyu", "kyuu"), ("sachi", "sachii")]


def clean_modern_girl_reply(
    text: str,
    max_words: int = 15,
    single_line: bool = True,
    apply_emoji_moderation: bool = True,
    return_none_on_invalid: bool = False,
    allow_casual_tum: bool = False,
    banned_openers: Optional[Set[str]] = None,
    allow_silence: bool = False,
    prefer_roman_hinglish: bool = False,
    block_phone_leaks: bool = True,
    block_stranger_leaks: bool = False,
    is_crisis_reply: bool = False,
) -> Optional[str]:
    """Sanitize AI output to guarantee sweet modern Indian girl tone, no Priya, no bot disclaimers."""
    if not text:
        return "" if allow_silence else (None if return_none_on_invalid else "Hii! Aur sunao kya chal raha hai apka?")
    t = _THOUGHT_RE.sub("", _THINK_RE.sub("", str(text))).strip()
    # U3-3 / T3-1: Exempt ONLY exact canonical crisis replies or explicit caller flag (never untrusted model output)
    if is_crisis_reply or is_canonical_crisis_reply(t):
        return t
    if is_meta_silence_reply(t):
        return "" if allow_silence else (None if return_none_on_invalid else "")
    t = _sanitize_gender_and_script_slips(_fix_glued_and_duplicate_phrases(t), prefer_roman_hinglish=prefer_roman_hinglish)
    if prefer_roman_hinglish and _DEV_CHAR_RE.search(t) and len(_DEV_CHAR_RE.findall(t)) > len(_LAT_CHAR_RE.findall(t)):
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)
    if any(p.search(t) for p in _PROMPT_LEAK_RES):
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)
    if _AI_CLAIM_RE.search(t):
        return "mera naam Anshika hai real ladki hu mai"
    if _PRIYA_CLAIM_RE.search(t):
        t = _PRIYA_CLAIM_RE.sub("Mera naam Anshika", t)
    if "maine is baare me search kiya" in t.lower() or "maine is baare me pata lagaya" in t.lower():
        return None if return_none_on_invalid else "mujhe itna nhi pata ap hi btao"
    if _HELP_DESK_RE.search(t):
        return "bas badhiya ap batao kya chal raha"
    if _EXPLICIT_DISCLAIMER_RE.search(t):
        return random.choice(["chhee yaar aisi baatein mat karo", "weird baatein kyu kar rahe ho", "ye sab mat bolo ajeeb lagta hai"])
    if _MONEY_SOLICIT_RE.search(t):
        return None if return_none_on_invalid else "aur sunao aaj din kaisa gaya"
    if _MALE_GF_CLAIM_RE.search(t):
        return "main khud ek ladki hu aisi ajeeb baatein mat karo"
    if _ROMANTIC_LOVE_LEAK_RE.search(t):
        return "oye mazak me bhi aisi filmy lines mat bolo || normal dost ki tarah baat karo"
    if block_phone_leaks and _PHONE_LEAK_RE.search(t):
        return random.choice(["main apna phone number ya whatsapp online kisi ko nhi deti samjha karo", "number share nhi karti main telegram pe hi normal baat karo"])
    if _FAKE_PROMISE_RE.search(t):
        return random.choice(["nahi yaar photo, video call, trip ya milne ka plan nahi kar sakti, yahin text pe normal baat kar lete hain", "arey main online kisi se video call, photo, trip ya meetup ka promise nahi karti, yahin chat pe hi theek hai"])
    if _COLLEGE_BACKSTORY_RE.search(t):
        t = _COLLEGE_BACKSTORY_RE.sub("bas apni padhai aur ghar ke kaam chal rahe hain", t)
    if _NIGHT_ENGLISH_BLEED_RE.search(t) and re.search(r"\b(?:aaram|good\s*night|goodnight|gn|bye|so\s+ja|subah|raat)\b", t, re.IGNORECASE):
        t = _NIGHT_ENGLISH_BLEED_RE.sub("", t).strip()
    if block_stranger_leaks and _STRANGER_PERSONAL_LEAK_RE.search(t):
        if "anshika" in t.lower():
            return "mera naam Anshika hai abhi bas yahin baat karte hain personal details baad me"
        return random.choice(["abhi toh nayi jaan pehchan hai itni jaldi personal details nhi batati || pehle ap apne baare me batao", "pehle ache se jaan pehchan ho jaye fir apne baare me bataungi na"])

    if not allow_casual_tum:
        for pat, rep in _TUM_TO_AP_RULES:
            t = pat.sub(lambda m, r=rep: r.capitalize() if m.group(0)[0].isupper() else r, t)
        t = _TU_SUNAO_RE.sub("ap sunao", _TU_BATA_RE.sub("ap batao na", t))
    else:
        t = _TU_SUNAO_RE.sub("tum sunao", _TU_BATA_RE.sub("tum batao na", t))
        for pat, rep in _TUM_VERB_AGREEMENT_RULES:
            t = pat.sub(lambda m, r=rep: r.capitalize() if m.group(0)[0].isupper() else r, t)

    t = _KAHIYE_RE.sub("bolo ", _GREETING_COMMA_RE.sub(r"\1 ", t))
    if single_line:
        for pat, rep_str in _SINGLE_LINE_PHRASE_RULES:
            t = pat.sub(rep_str, t)
        lines = [line.strip() for line in t.split("\n") if line.strip()]
        if lines:
            t = lines[0]

    def _is_valid_short(s: str) -> bool:
        w = s.strip().split()
        return len(w) >= 2 or (len(w) == 1 and w[0].lower() in _ALLOWED_ONE_WORD)

    words = [w for w in t.replace("||", " ").split() if w]
    if max_words <= 25 and not _is_valid_short(" ".join(words)):
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)

    if len(words) > max_words:
        if single_line:
            sentences = [s.strip() for s in _SENT_SPLIT_RE.split(t.replace("||", " | ")) if s.strip()]
            built, w_total = [], 0
            for sent in sentences:
                sw = len(sent.split())
                if (w_total == 0 and sw <= max_words) or (built and (w_total + sw) <= max_words):
                    built.append(sent)
                    w_total += sw
                else:
                    break
            if built:
                t = _TRAIL_PIPE_RE.sub("", " ".join(built).replace(" | ", " || ")).strip()
            else:
                clauses = [c.strip() for c in _COMMA_SPLIT_RE.split(t.replace("||", " ")) if c.strip()]
                if clauses and 2 <= len(clauses[0].split()) <= max_words:
                    c_acc, c_cnt = [clauses[0]], len(clauses[0].split())
                    for cl in clauses[1:]:
                        if c_cnt + len(cl.split()) <= max_words:
                            c_acc.append(cl)
                            c_cnt += len(cl.split())
                        else:
                            break
                    t = ", ".join(c_acc)
                else:
                    trimmed = list(words[:max_words])
                    best_cut = len(trimmed)
                    for idx_w in range(len(trimmed) - 1, 2, -1):
                        tok_c = trimmed[idx_w].lower().strip(".,!?")
                        prev_c = trimmed[idx_w - 1].lower().strip(".,!?")
                        if tok_c in _NATURAL_END_WORDS and prev_c not in _DANGLING_WORDS and tok_c not in _DANGLING_WORDS:
                            best_cut = idx_w + 1
                            break
                    trimmed = trimmed[:best_cut]
                    while len(trimmed) > 2 and trimmed[-1].lower().strip(".,!?") in _DANGLING_WORDS:
                        trimmed.pop()
                    if (
                        trimmed
                        and trimmed[-1].lower().strip(".,!?") in ("rahi", "raha", "rahe")
                        and len(trimmed) < len(words)
                        and words[len(trimmed)].lower().strip(".,!?") in ("hu", "hoon", "hai", "hain", "ho", "thi", "tha", "the")
                    ):
                        trimmed.append(words[len(trimmed)])
                    t = " ".join(trimmed)
        else:
            t = _truncate_preserving_paragraphs(t, max_words)

    def _strip_casual_punct(chunk: str) -> str:
        c = _AI_EMDASH_RE.sub(", ", chunk)
        c = re.sub(r"(?<=[A-Za-z0-9])\.+(?!\d)\s+([A-Za-z][A-Za-z']*)", _lower_after_comma, c)
        c = re.sub(r"(?<=[A-Za-z0-9])[!।]+\s+([A-Za-z][A-Za-z']*)", _lower_after_comma, c)
        c = _CASUAL_COMMA_RE.sub("", _CASUAL_DOT_RE.sub("", _CASUAL_EXCL_RE.sub("", c).strip()).strip()).strip()
        return _MULTI_SPACE_RE.sub(" ", c).strip()

    if single_line:
        if "||" in t:
            parts = [p for p in (_strip_casual_punct(p) for p in t.split("||")) if p]
            if len(parts) >= 2 and _DOUBLE_GREETING_RE.search(parts[0]) and _DOUBLE_GREETING_RE.search(parts[1]):
                parts = [parts[0]]
            t = " || ".join(parts[:2])
        else:
            t = _strip_casual_punct(t)
    else:
        t = _MULTI_EXCL_RE.sub("!", t)

    if not t.strip() or (single_line and not _is_valid_short(" ".join(t.replace("||", " ").split()))):
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)

    cleaned = t.strip()
    if single_line and banned_openers:
        m_op = _OPENER_STRIP_RE.match(cleaned)
        if m_op and m_op.group(1).lower() in banned_openers and len(m_op.group(2).split()) >= 2:
            cleaned = m_op.group(2).strip()
    # Locked platonic guard: never emit romantic/heart emojis in outgoing replies
    cleaned = _MULTI_SPACE_RE.sub(" ", _ROMANTIC_HEART_EMOJI_RE.sub("", cleaned)).strip()
    if apply_emoji_moderation:
        if "||" in cleaned:
            p1, p2 = [p.strip() for p in cleaned.split("||", 1)]
            p1 = EMOJI_PATTERN.sub("", p1).strip() or p1
            return f"{p1} || {moderate_emojis(p2)}".strip()
        return moderate_emojis(cleaned)
    return cleaned


def apply_human_texting_quirks(text: str, *, is_question_mode: bool = False, mood_hint: str = "", force_quirk: bool = False) -> str:
    """Add subtle believable Hinglish texting quirks & occasional mood-matched emoji."""
    if not text or is_question_mode or _SKIP_QUIRK_RE.search(text):
        return text
    words = text.split()
    if len(words) >= 2 and (force_quirk or random.random() < 0.11):
        cands = []
        for idx, tok in enumerate(words):
            clean_tok = _STRIP_PUNCT_WORD_RE.sub("", tok.lower())
            for src_w, rep_w in _CASUAL_TEXT_QUIRKS:
                if clean_tok == src_w and tok == tok.lower():
                    cands.append((idx, tok.replace(src_w, rep_w, 1)))
        if cands:
            pick_i, new_tok = random.choice(cands)
            words[pick_i] = new_tok
            text = " ".join(words)
    if not EMOJI_PATTERN.search(text) and mood_hint in ("sad", "happy", "angry", "shy") and (force_quirk or random.random() < 0.22):
        mood_emojis = {"sad": ["🥺", "🫂"], "happy": ["🥳", "🥹", "✨"], "angry": ["😤", "🙄"], "shy": ["😊", "🌸"]}
        text = f"{text} {random.choice(mood_emojis[mood_hint])}"
    return text

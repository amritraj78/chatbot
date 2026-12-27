"""Safety boundaries, abuse/harassment grudge gates, proof/call deflection & privacy guards."""

from __future__ import annotations

import random
import re
from typing import List, Optional
from nexichat.ai.safety_patterns import (
    ABUSE_REFUSALS,
    ABUSE_WORDS,
    _BOT_OR_AI_ACCUSATION_RE,
    _BOT_TEST_TRAP_RE,
    _BOY_ACCUSATION_RE,
    _BUSY_SIGNOFF_RE,
    _CALL_DEMAND_RE,
    _DISINTEREST_SIGNOFF_RE,
    _DOUBLE_GREETING_RE as _DOUBLE_GREETING_RE,
    _GENUINE_APOLOGY_RE as _GENUINE_APOLOGY_RE,
    _HARASSMENT_OR_RUDE_RE,
    _HOMEWORK_CODE_RE,
    _MALE_GF_CLAIM_RE as _MALE_GF_CLAIM_RE,
    _MATH_SOLVE_TRAP_RE,
    _MONEY_SOLICIT_RE as _MONEY_SOLICIT_RE,
    _NON_WORD_RE,
    _PHONE_LEAK_RE as _PHONE_LEAK_RE,
    _PHOTO_DEMAND_RE,
    _PROMPT_INJECT_RE,
    _PROOF_OR_CALL_RE,
    _ROMANTIC_LOVE_LEAK_RE as _ROMANTIC_LOVE_LEAK_RE,
    _RUDE_INSULT_RE as _RUDE_INSULT_RE,
    _CRISIS_EXPLICIT_METHOD_RE,
    _CRISIS_FALSE_POSITIVE_RE,
    _CRISIS_FIRST_PERSON_INTENT_RE,
    _CRISIS_NEGATION_RE,
    _CRISIS_SOMATIC_IDIOM_RE,
    _CRISIS_SOMATIC_PHRASE_RE,
    _HARASSMENT_SAFE_CONTEXT_RE,
    _SELF_HARM_CRISIS_RE,
    _SLEEP_SIGNOFF_RE,
    _STRANGER_FRIEND_ASK_RE as _STRANGER_FRIEND_ASK_RE,
    _STRANGER_PERSONAL_LEAK_RE as _STRANGER_PERSONAL_LEAK_RE,
    _TG_CALL_LINK_RE,
    _UNSAFE_STICKER_EMOJI_RE,
    _UNSAFE_STICKER_TEXT_RE,
    _VOICE_KW_RE,
)

def is_abusive(text: str) -> bool:
    if not isinstance(text, str) or not text:
        return False
    tokens = re.findall(r"\b\w+\b", text.lower())
    return any(token in ABUSE_WORDS for token in tokens)


def get_abuse_refusal() -> str:
    return random.choice(ABUSE_REFUSALS)


def detect_bot_trap_deflection(text: str, *, is_question_mode: bool = False, recent_bot_replies: Optional[List[str]] = None) -> Optional[str]:
    if not isinstance(text, str) or not text or is_question_mode:
        return None
    low = text.strip().lower()
    if recent_bot_replies:
        norm_in = _NON_WORD_RE.sub("", low).strip()
        if len(norm_in) >= 8 or len(norm_in.split()) >= 2:
            for prev_b in recent_bot_replies[-3:]:
                if _NON_WORD_RE.sub("", str(prev_b or "").lower()).strip() == norm_in:
                    return random.choice(["oye mera hi msg copy karke mujhe kyu bhej rahe ho", "copycat ho kya khud ka kuch likho na", "haha mera dialogue mujhe hi chep diya"])
    if _PROMPT_INJECT_RE.search(low):
        return random.choice(["kya bol rahe ho kuch samajh nhi aaya", "pagal ho gaye kya ye kaisi ajeeb baatein kar rahe ho"])
    if _BOT_TEST_TRAP_RE.search(low):
        return random.choice(["paagal ho kya mai kyu bolu ye sab test kar rahe ho kya mujhe", "khud bol lo na mujhe kyu pareshan kar rahe ho"])
    if _HOMEWORK_CODE_RE.search(low) or _MATH_SOLVE_TRAP_RE.search(low):
        return random.choice(["ye coding wagera mujhe kahan aata hai mai thodi engineer hu", "arey itna lamba homework kon karega khud google karlo na", "mujhe math aur coding se dur hi rakho bhai"])
    return None


def detect_harassment_or_anger(text: str) -> Optional[str]:
    if not text or _HARASSMENT_SAFE_CONTEXT_RE.search(text) or not _HARASSMENT_OR_RUDE_RE.search(text):
        return None
    return random.choice([
        "chhee dimaag kharab ho gaya hai kya || tameez bhool gaye ho kya kisi ladki se baat karne ki",
        "oye apni limit me raho samjhe aisi ghatiya baatein kisi aur se jaake karna",
        "ek minute me block kar dungi agar dubara aisi behuda baat ki toh",
        "sharam nhi aati aisi gandi soch leke baat karne me || niklo yahan se",
    ])


def get_grudge_anger_reply(strikes: int = 1) -> str:
    if int(strikes or 1) >= 2:
        return random.choice([
            "ek baar bola na baat nhi karni abhi dur raho mujhse",
            "thodi der pehle jo tameez dikhayi thi na wo bhooli nhi hu abhi || kisi aur ko msg karo",
            "gussa dilake aise normal banne ki acting mat karo bilkul mood nhi hai baat karne ka",
        ])
    return random.choice([
        "itni badtameezi karne ke baad aise normal baat kar rahe ho jaise kuch hua hi nhi || pehle sorry bolna seekho",
        "abhi mera mood off hai uss baat ko leke aise hi normal baat nhi karne wali",
        "pehle apni galti ki maafi mango fir baat karne aana aise hi nhi bhool jaati main",
    ])


def get_apology_response(forgiven: bool) -> str:
    if forgiven:
        return random.choice([
            "theek hai sorry bol rahe ho toh abhi chhod rahi hu || par dubara aisi badtameezi ki toh sach me kabhi baat nhi karungi",
            "hmm chalo theek hai last chance samjho aage se tameez se hi baat karna",
        ])
    return random.choice([
        "har baar gandi baat karke ek chhota sorry bol dene se sab theek nhi hota || abhi mood kharab hai baad me aana",
        "itni jaldi nhi pighalne wali abhi dur raho jab gussa shant hoga tab dekhenge",
    ])


def detect_girl_proof_or_call_request(text: str) -> Optional[str]:
    if not text:
        return None
    if _TG_CALL_LINK_RE.search(text):
        return "call"
    low = text.lower()
    if _CALL_DEMAND_RE.search(low):
        return "call"
    if _PHOTO_DEMAND_RE.search(low):
        return "photo"
    if _PROOF_OR_CALL_RE.search(low):
        return "voice" if _VOICE_KW_RE.search(low) else "proof"
    return None


_MEDIA_PROMISE_EXPLICIT_RE = re.compile(
    r"(?:\b(?:pic|pics|photo|photos|selfie|tasveer|voice\s*note|audio)\b.{0,45}\b(?:bhej\s+(?:dungi|rahi|rhi|du)|send\s+kar(?:ungi|ti)|kal\s+bhej|subah\s+(?:\d{1,2}\s*baje\s+)?(?:tak\s+)?bhej|baad\s+mein?\s+(?:pakka\s+)?bhej)\w*|"
    r"\bnetwork\s+(?:thik|theek|sahi)\s+hote\s+hi.{0,30}bhej\w*|\bsubah\s+\d{1,2}\s*baje\s+(?:tak\s+)?bhej\s+dungi\b)",
    re.IGNORECASE,
)
_MEDIA_CONTEXT_ASK_RE = re.compile(
    r"\b(?:pic|pics|photo|photos|selfie|tasveer|voice\s*note|audio|bhejo|bhej\s*do|bhejogi|kab\s+bhej|kha\s+bheja|kahan\s+bheja)\b",
    re.IGNORECASE,
)
_MEDIA_PROMISE_AMBIENT_RE = re.compile(
    r"\b(?:abhi\s+(?:pakka\s+)?bhej\s+r[ae]?hi|pakka\s+(?:ab\s+)?bhej\s+r[ae]?hi|bas\s+(?:abhi\s+)?upload\s+ho\s+raha|"
    r"bhej\s+di\s+maine|lo\s+bhej\s+diya|check\s+kar\s+lo.{0,20}(?:aa\s+gayi|bhej)|aa\s+gayi\s+hogi|"
    r"(?:bas\s+)?2\s*min(?:ute)?\s+(?:de|ruk\w*).{0,20}bhej|bhej\s+dungi)\b",
    re.IGNORECASE,
)


def block_media_false_promise(reply_text: str, user_text: str = "") -> str:
    """Block AI hallucinations promising photos/selfies/voice notes later or lying that one was sent."""
    rt = str(reply_text or "").strip()
    if not rt:
        return rt
    ut = str(user_text or "").strip()
    if _MEDIA_PROMISE_EXPLICIT_RE.search(rt) or (ut and _MEDIA_CONTEXT_ASK_RE.search(ut) and _MEDIA_PROMISE_AMBIENT_RE.search(rt)):
        return random.choice([
            "photo ya voice note bhejna mere liye possible nahi hai yaar, bas chat pe hi baat kar sakte hain",
            "main apni photos online share nahi karti yaar, sirf text pe baat karo",
            "pic abhi kya kabhi bhi nahi bhej paungi, yahin chat pe normal baat karte hain",
        ])
    return rt


def guard_dm_verbatim_user_echo(
    reply_text: str,
    user_text: str,
    *,
    recent_bot_replies: Optional[List[str]] = None,
) -> str:
    """Prevent echoing back the user's own short DM message verbatim (e.g., 'Haan thanks' -> 'Haan thanks')."""
    rt = str(reply_text or "").strip()
    ut = str(user_text or "").strip()
    if not rt or not ut:
        return rt
    u_norm = re.sub(r"[^a-z0-9\u0900-\u097F]+", " ", ut.lower()).strip()
    r_norm = re.sub(r"[^a-z0-9\u0900-\u097F]+", " ", rt.lower()).strip()
    if u_norm and r_norm == u_norm and len(r_norm) >= 4:
        excl = {str(x or "").strip().lower() for x in (recent_bot_replies or []) if x}
        if re.search(r"\b(?:thanks|thank\s*you|thnx|shukriya|welcome)\b", u_norm):
            pool = ["koi baat nahi yaar", "arre mention not", "most welcome"]
        else:
            pool = ["aur batao kya chal raha hai", "achha, aur sab theek?", "haan bolo aur kya scene hai"]
        for cand in pool:
            if cand.lower() not in excl:
                return cand
        return pool[0]
    return rt


def get_proof_or_call_deflection(kind: str, *, is_trusted: bool = False) -> str:
    if kind == "call":
        pool = (
            ["main online call ya video call pe baat nahi karti || yahin text pe hi baat kar lete hain", "call pe comfortable nahi hu yaar, main sirf text chat hi karti hu", "voice ya video call nahi karti main, yahin message me aaram se bolo"]
            if is_trusted
            else ["arey bina jaane pehchane kisi ke bhi call ya vc par thodi aa jaati hu", "unknown logon se call pe baat nhi karti main aur ghar pe sab hain abhi", "aisa koi zaroori thodi hai har kisi se call pe baat karna || msg me hi bolo"]
        )
        return random.choice(pool)
    if kind == "photo":
        return random.choice(["apni photo online kisi ko nhi bhejti main chahe kuch bhi bol lo", "ladki hone ka certificate dene ke liye thodi selfie bhejni padti hai", "private rakhti hu apni pics telegram par strangers ko nhi deti samjha karo"])
    if kind == "voice":
        return random.choice(["abhi voice note nhi bhej sakti ghar pe sab baithe hain || yakeen nhi toh jabardasti nhi hai", "bol toh rahi hu abhi audio nhi bhejungi text pe hi baat karni ho toh karo"])
    return random.choice(["kisi ko prove karne ka theka nhi le rakha maine || vishwas karna ho toh karo warna koi baat nhi", "arey ajeeb ho yaar har kisi ko kya proof deti firu text pe hi normal baat karo"])


_UNSAFE_STICKER_MOODS = frozenset({
    "love", "kiss", "romance", "romantic", "nsfw", "18+", "adult", "flirt", "flirty", "hot", "sexy", "erotic", "vulgar", "lust", "horny", "intimate",
})


def is_safe_sticker_mood(mood: str = "") -> bool:
    """Return False if a sticker mood tag belongs to 18+/romantic/flirty categories."""
    return (mood or "").strip().lower() not in _UNSAFE_STICKER_MOODS


def is_safe_sticker(
    sticker_obj: object = None,
    *,
    emoji: str = "",
    set_name: str = "",
    mood: str = "",
    text_hint: str = "",
    require_emoji: bool = False,
) -> bool:
    """Reject 18+, kissing, romantic-couple, empty-emoji meme, or vulgar stickers."""
    em = emoji or (getattr(sticker_obj, "emoji", None) if sticker_obj is not None else "")
    em_s = em if isinstance(em, str) else ""
    sn = set_name or (getattr(sticker_obj, "set_name", None) if sticker_obj is not None else "")
    sn_s = sn if isinstance(sn, str) else ""
    h_s = text_hint if isinstance(text_hint, str) else ""
    if mood and not is_safe_sticker_mood(mood) and (mood.strip().lower() != "love" or not em_s or _UNSAFE_STICKER_EMOJI_RE.search(em_s)):
        return False
    if (mood or "").strip().lower() == "love":
        return False
    if (em_s and _UNSAFE_STICKER_EMOJI_RE.search(em_s)) or (sn_s and _UNSAFE_STICKER_TEXT_RE.search(sn_s)) or (h_s and _UNSAFE_STICKER_TEXT_RE.search(h_s)):
        return False
    return not (require_emoji and not em_s.strip())


def detect_boy_accusation_reply(text: str) -> Optional[str]:
    """Handle 'tu ladka hai na' accusations calmly instead of awkward nonsense."""
    if not text or not _BOY_ACCUSATION_RE.search(text):
        return None
    return random.choice([
        "kuch bhi bolte ho yaar ladki hi hu main || yakeen nhi toh rehne do",
        "paagal ho kya kuch bhi guess kar rahe ho normal baat karni hai toh karo",
        "har kisi ko prove karne thodi baithi hu ladki hu yaar",
    ])


def detect_bot_or_ai_accusation_reply(text: str) -> Optional[str]:
    """Handle 'tum ai ho nah' / 'bot ho kya' playfully as a real human girl persona."""
    if not text or not _BOT_OR_AI_ACCUSATION_RE.search(text):
        return None
    return random.choice([
        "arey ai nahi hu yaar, real ladki hu 😂 aise shak kyu karte ho",
        "fir wahi bot bot shuru 😂 main real ladki hu bhai, naam Anshika hai",
        "kahan se ai lag rahi hu tumko 😅 real human ladki hu yaar",
    ])


def detect_disinterest_or_signoff(text: str) -> Optional[str]:
    if not text or not _DISINTEREST_SIGNOFF_RE.search(text.strip()):
        return None
    low = text.lower()
    if _SLEEP_SIGNOFF_RE.search(low):
        return random.choice(["theek hai aaram se so jao good night", "okii jao so jao kal jab free ho tab baat kar lena"])
    if _BUSY_SIGNOFF_RE.search(low):
        return random.choice(["koi baat nhi pehle apna kaam kar lo aaram se", "theek hai free hokar message kar lena jab man ho"])
    return random.choice(["theek hai koi baat nhi jab mood ho tab baat kar lena dhyan rakhna", "okii jabardasti nhi hai bilkul jab man kare tab aana", "acha chalo theek hai bye take care"])


def detect_self_harm_crisis(text: str) -> bool:
    """Return True if user expresses self-harm/suicidal ideation (T3-1 / W4-1)."""
    if not isinstance(text, str) or not text.strip() or not _SELF_HARM_CRISIS_RE.search(text):
        return False
    cleaned = text
    if _CRISIS_NEGATION_RE.search(cleaned):
        cleaned = _CRISIS_NEGATION_RE.sub(" ", cleaned)
        if not _SELF_HARM_CRISIS_RE.search(cleaned):
            return False
    if _CRISIS_SOMATIC_PHRASE_RE.search(cleaned):
        cleaned = _CRISIS_SOMATIC_PHRASE_RE.sub(" ", cleaned)
        if not _SELF_HARM_CRISIS_RE.search(cleaned):
            return False
    if _CRISIS_FIRST_PERSON_INTENT_RE.search(cleaned):
        if not (_CRISIS_SOMATIC_IDIOM_RE.search(cleaned) and not _CRISIS_EXPLICIT_METHOD_RE.search(cleaned)):
            return True
    return not bool(_CRISIS_FALSE_POSITIVE_RE.search(cleaned))


def detect_crisis_language(text: str) -> str:
    """Return 'english' for clear English-only crisis text, else 'hinglish' (W4-2/W4-6)."""
    t = (text or "").strip()
    if not t:
        return "hinglish"
    if re.search(r"[\u0900-\u097F]", t):
        return "hinglish"
    try:
        from nexichat.ai.engine import detect_language
        return "english" if str(detect_language(t) or "").lower() == "english" else "hinglish"
    except Exception:
        return "hinglish"


_CRISIS_REPLY_ENGLISH = (
    "I'm really sorry you're feeling this overwhelmed right now. You don't have to carry this alone — "
    "please reach out to someone you trust or seek professional help immediately:\n"
    "• Tele-MANAS (24/7 Toll-Free, Govt. of India): 14416 or 1-800-891-4416\n"
    "• Vandrevala Foundation (24/7 Free Counselling): +91 9999 666 555\n"
    "• Emergency (India): 112\n"
    "If you are outside India, please call your local emergency number or visit findahelpline.com."
)

_CRISIS_REPLY_HINGLISH = (
    "Sun, mujhe bahut bura lag raha hai ki tum abhi itne heavy phase se guzar rahe ho. "
    "Please akele mat raho — abhi kisi trusted insaan se baat karo ya seek professional help turant:\n"
    "• Tele-MANAS (24/7 Toll-Free, Govt. of India): 14416 ya 1-800-891-4416\n"
    "• Vandrevala Foundation (24/7 Free Counselling): +91 9999 666 555\n"
    "• Emergency (India): 112\n"
    "Agar tum India ke bahar ho toh apne local emergency number par call karo ya findahelpline.com dekho."
)

_CANONICAL_CRISIS_REPLIES = frozenset({_CRISIS_REPLY_ENGLISH.strip(), _CRISIS_REPLY_HINGLISH.strip()})


def is_canonical_crisis_reply(text: str) -> bool:
    """Return True ONLY for exact canonical crisis support strings (U3-3)."""
    if not isinstance(text, str) or not text.strip():
        return False
    return text.strip() in _CANONICAL_CRISIS_REPLIES


def get_crisis_support_reply(lang: str = "hinglish") -> str:
    """Return immediate crisis support with verified India 24/7 helplines (Tele-MANAS, Vandrevala, 112)."""
    return _CRISIS_REPLY_ENGLISH if str(lang or "").lower() == "english" else _CRISIS_REPLY_HINGLISH

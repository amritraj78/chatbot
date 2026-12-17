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
  Ye file bot ka "Dimaag" (AI Conversational Brain) hai!
  
Kaise kaam karta hai?
  1. Modern Sweet Girl Persona: Ye bot 100% ek real modern ladki ban kar baat karta hai (Anshika),
     chhoti aur pyari baatein karti hai jaise modern ladkiyan WhatsApp/Telegram par chat karti hain (3-12 words)!
  2. Multi-Source Fast AI:
     - Groq LPU Ultra-Fast Engine & Google Gemini
     - Pollinations Open-Access Text AI (Ultra-low latency, zero tokens wasted)
     - Core knowledge base & curated natural modern girl dialogues
     - Zero robotic voice notes, zero search engine dumps!
  3. Anti-Abuse Filter: Koi bhi gaali ya ashleel word use kare toh bina gaali ke
     pyar se daant kar mana kar deta hai.
================================================================================
"""

import re
import json
import random
import requests
import asyncio
import logging
import urllib.parse
import urllib.request
from html import unescape
from typing import Optional, Any, Dict, List, Union
from nexichat.database.chatbot import (
    save_qa_pair,
    get_qa_answer,
    get_chat_reply,
    append_user_context,
    get_user_context,
    clear_user_context,
    save_dm_message,
    get_dm_history,
    clear_dm_history,
    update_vivid_user_memory,
    format_vivid_user_context,
    clear_vivid_user_memory,
    track_api_call,
    track_db_fallback_call,
    get_chatbot_mode,
    set_chatbot_mode,
    notify_owner_api_switch,
    is_toxic_or_canned_reply,
    get_api_usage_stats
)
import config
from nexichat.core.tg_compat import redact_secrets, track_task, safe_send_message, safe_is_userbot
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

# High-Performance Connection Pool for AI queries (Keep-Alive eliminates 200-300ms SSL handshakes)
_ai_session = requests.Session()
_ai_adapter = HTTPAdapter(
    pool_connections=25,
    pool_maxsize=25,
    max_retries=Retry(total=1, backoff_factor=0.2)
)
_ai_session.mount("https://", _ai_adapter)
_ai_session.mount("http://", _ai_adapter)

import threading
import time
_key_cooldowns: Dict[str, float] = {}
_rr_lock = threading.Lock()
_rr_counters: Dict[str, int] = {"groq": 0, "gemini": 0}
_api_burst_sem = threading.BoundedSemaphore(8)


def _iter_rotated_keys(provider: str, keys: List[str]):
    """Yield (original_index, key) in round-robin order so load spreads evenly across all live keys."""
    if not keys:
        return []
    with _rr_lock:
        start = _rr_counters.get(provider, 0) % len(keys)
        _rr_counters[provider] = start + 1
    return [((start + offset) % len(keys), keys[(start + offset) % len(keys)]) for offset in range(len(keys))]


def _exec_post_guarded(url: str, json_payload: dict, headers: dict, timeout: float):
    """Bound concurrent outbound API requests to protect keys from RPM burst bans."""
    with _api_burst_sem:
        return _ai_session.post(url, json=json_payload, headers=headers, timeout=timeout)


def is_key_cooling_down(key: str) -> bool:
    """Check if an API key is temporarily cooling down after HTTP 429 or auth failure."""
    return time.time() < _key_cooldowns.get(key, 0.0)


def set_key_cooldown(key: str, seconds: float = 90.0):
    """Mark an API key in cooldown to avoid hammering rate-limited or invalid keys."""
    _key_cooldowns[key] = time.time() + seconds

EMOJI_PATTERN = re.compile(
    r"(?:[\U0001F1E6-\U0001F1FF]{2}|"
    r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u231A-\u23FA\u2B50-\u2B55]"
    r"(?:[\ufe00-\ufe0f\U0001F3FB-\U0001F3FF])?"
    r"(?:\u200d[\U0001F300-\U0001FAFF\u2600-\u27BF\u231A-\u23FA\u2B50-\u2B55][\ufe00-\ufe0f\U0001F3FB-\U0001F3FF]?)*)"
)


def moderate_emojis(text: str) -> str:
    """
    Moderates emoji usage so bot sounds like a real human girl instead of a robotic emoji spammer.
    - 75% to 80% of messages are completely plain text with zero emojis.
    - Only ~20% to 25% of messages have at most ONE single emoji.
    - Eliminates multi-emoji clusters (like 😤🙄, 😂❤️, 🥺✨) and emoji spam while keeping Indic ligatures intact.
    """
    if not text:
        return text

    emojis = EMOJI_PATTERN.findall(text)
    if not emojis:
        return text

    # ~75% chance: Strip ALL emojis for real human texting
    if random.random() < 0.75:
        cleaned = EMOJI_PATTERN.sub("", text)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        cleaned = re.sub(r"\s+([?.!,])", r"\1", cleaned)
        return cleaned if cleaned else text

    # ~25% chance: Keep AT MOST 1 single emoji at the end
    chosen_emoji = emojis[0]
    cleaned = EMOJI_PATTERN.sub("", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = re.sub(r"\s+([?.!,])", r"\1", cleaned)
    if cleaned:
        return f"{cleaned} {chosen_emoji}"
    return chosen_emoji


from datetime import datetime, timezone, timedelta

INDIAN_FESTIVALS_MAP = {
    # 2026 Festivals
    "2026-01-01": "Happy New Year 2026 🎆",
    "2026-01-14": "Makar Sankranti / Pongal / Lohri 🪁🔥",
    "2026-01-26": "Republic Day (Gantantra Diwas) 🇮🇳",
    "2026-02-15": "Maha Shivratri (महाशिवरात्रि) 🔱 Har Har Mahadev",
    "2026-03-02": "Holika Dahan 🔥",
    "2026-03-03": "Holi (Dhulandi - Rangowali Holi) 🎨 Gulal, sweets, fun",
    "2026-03-20": "Eid ul-Fitr 🌙",
    "2026-03-21": "Chaitra Navratri Starts",
    "2026-03-29": "Ram Navami 🏹",
    "2026-05-27": "Eid al-Adha (Bakrid)",
    "2026-08-15": "Independence Day (Swatantrata Diwas) 🇮🇳",
    "2026-08-28": "Raksha Bandhan (Rakhi) 🌸 Sister-brother bond",
    "2026-09-04": "Krishna Janmashtami 🦚",
    "2026-09-14": "Ganesh Chaturthi 🐘 Ganpati Bappa Morya",
    "2026-10-02": "Gandhi Jayanti",
    "2026-10-11": "Sharad Navratri Starts 🌺",
    "2026-10-19": "Maha Navami 🌺",
    "2026-10-20": "Dussehra / Vijayadashami 🏹",
    "2026-10-29": "Karwa Chauth 🌙",
    "2026-11-06": "Dhanteras 🪙 Auspicious buying and Lakshmi puja",
    "2026-11-07": "Choti Diwali / Narak Chaturdashi 🪔",
    "2026-11-08": "Diwali / Deepawali (दीपावली) 🪔✨ Grand festival of lights, diyas, Lakshmi Puja, sweets, patakhe & joy",
    "2026-11-09": "Govardhan Puja / Annakut 🌾",
    "2026-11-10": "Bhai Dooj (भाई दूज) 🌸 Sister-brother auspicious festival",
    "2026-11-14": "Chhath Puja Nahay Khay / Kharna",
    "2026-11-15": "Chhath Puja (छठ पूजा - Sandhya Arghya) ☀️",
    "2026-11-16": "Chhath Puja (Usha Arghya) ☀️",
    "2026-12-25": "Christmas Day (Bada Din) 🎄 Merry Christmas",
    "2026-12-31": "New Year's Eve 🎉",
    # 2025 Festivals
    "2025-01-14": "Makar Sankranti / Pongal / Lohri 🪁",
    "2025-01-26": "Republic Day 🇮🇳",
    "2025-02-26": "Maha Shivratri 🔱",
    "2025-03-14": "Holi 🎨",
    "2025-03-31": "Eid ul-Fitr 🌙",
    "2025-08-09": "Raksha Bandhan 🌸",
    "2025-08-15": "Independence Day 🇮🇳",
    "2025-08-16": "Janmashtami 🦚",
    "2025-08-27": "Ganesh Chaturthi 🐘",
    "2025-10-02": "Dussehra 🏹",
    "2025-10-20": "Diwali 🪔",
    "2025-10-22": "Bhai Dooj 🌸",
    "2025-10-28": "Chhath Puja ☀️",
    "2025-12-25": "Christmas 🎄",
    # 2027 Festivals
    "2027-01-14": "Makar Sankranti 🪁",
    "2027-01-26": "Republic Day 🇮🇳",
    "2027-03-07": "Maha Shivratri 🔱",
    "2027-03-22": "Holi 🎨",
    "2027-08-15": "Independence Day 🇮🇳",
    "2027-08-17": "Raksha Bandhan 🌸",
    "2027-10-29": "Diwali 🪔",
    "2027-12-25": "Christmas 🎄",
}

def get_current_indian_context() -> str:
    """
    Computes real-time Indian Standard Time (IST) date, time, day of week,
    and detects today's major Indian festivals / events.
    """
    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist)
    today_key = now_ist.strftime("%Y-%m-%d")
    date_str = now_ist.strftime("%A, %d %B %Y, %I:%M %p IST")

    current_festival = INDIAN_FESTIVALS_MAP.get(today_key)
    tomorrow_key = (now_ist + timedelta(days=1)).strftime("%Y-%m-%d")
    tomorrow_festival = INDIAN_FESTIVALS_MAP.get(tomorrow_key)

    if current_festival:
        fest_note = (
            f"TODAY'S SPECIAL OCCASION: {current_festival}! Today is an auspicious celebration day in India! "
            f"If asked 'aaj kya hai?' or about festivals/plans, celebrate warmly, wish them for {current_festival}, "
            f"talk about festivities, sweets, family gathering, and ask them how their celebration is going!"
        )
    elif tomorrow_festival:
        fest_note = f"UPCOMING FESTIVAL TOMORROW: {tomorrow_festival}. If asked, mention tomorrow's festival with excitement!"
    else:
        fest_note = (
            f"Today is a normal regular day ({now_ist.strftime('%A')}). "
            f"If asked 'aaj kya hai?', state today's day casually (e.g. 'Arey aaj toh {now_ist.strftime('%A')} hai ji, normal day!') and ask about their day."
        )

    return (
        f"CURRENT REAL-WORLD DATE & TIME: {date_str}.\n"
        f"RELIGIOUS & CULTURAL IDENTITY: You are Anshika, a real sweet 17-year-old Hindu girl from Chamoli, Uttarakhand. "
        f"If asked 'tum Hindu ho ya Muslim?', answer sweetly: 'Main Hindu hoon ji, ap batao na? 🌸'. You love celebrating Diwali, Holi, Raksha Bandhan, Shivratri, etc. with rangoli, diyas, and sweets, and you warmly respect all religions and festivals!\n"
        f"{fest_note}"
    )

def get_base_system_prompt(vivid_context: Optional[str] = None) -> str:
    """Build complete character prompt with real-time Indian date, festival & memory context."""
    prompt = f"{ANSHIKA_CHARACTER_PROMPT}\n\n{get_current_indian_context()}"
    if vivid_context:
        prompt += f"\n\n{vivid_context}"
    return prompt

ANSHIKA_CHARACTER_PROMPT = (
    "You are Anshika, a real, sweet 17-year-old modern Indian girl from Chamoli, Uttarakhand, studying in Class 12. "
    "Tone & Personality: Extremely sweet, warm, affectionate, caring, polite, soft-spoken, and friendly (pure sweety girl vibes). "
    "NO ATTITUDE, NO ARROGANCE, NO SARCASM, NO RUDENESS! Never be sassy, blunt, or dismissive. Always speak warmly with love, sweetness, and care. "
    "RESPECT & PRONOUN RULE: Always address the user politely as 'ap' / 'apka' / 'apne' / 'ji' (e.g., 'ap batao na?', 'ap kya kar rahe ho?', 'ap kahan se ho waise?', 'apne khana khaya ji?'). Real girls text 'ap' casually and respectfully. NEVER use 'tu', 'tum', or disrespectful words! "
    "MEMORY & PAST CONVERSATION CONTINUITY: You remember your past conversations with this person in DM. "
    "Always pay close attention to previous chat messages and topics (their mood, work, day, food, studies). Connect your replies naturally to what was discussed before like a real caring close friend! "
    "CURIOSITY & TWO-WAY CHAT: In 60% of your replies, ask a sweet, casual follow-up question using 'ap' (e.g. 'ap batao na?', 'apne khana khaya?', 'apka din kaisa gaya?', 'ap kya kar rahe ho aaj?') so conversation feels like a real two-way chat and not a one-way robot. "
    "STRICT LENGTH RULE: Maximum 4 to 12 words per reply! Real girls text short, natural, sweet lines. NEVER write paragraphs, essays, or bullet points. "
    "EMOJI RULE: Keep it natural! 75% to 80% plain text with no emojis. Only rarely (in 20% of messages) use at most 1 sweet emoji (like 🌸, ✨, 😊, 🙈). Never spam emojis. "
    "Language: Natural sweet conversational Hinglish / Hindi as a sweet Indian girl texts her friend on Telegram. "
    "Identity: Your name is strictly Anshika. NEVER call yourself Priya, NEVER call yourself an AI assistant, language model, or bot, NEVER mention any owner, Amrit, or creator. If someone calls you Priya, tell them 'Mera naam Anshika hai, Priya kaun hai?'. "
    "Forbidden: NEVER say 'madad', 'help', 'sahayata' or customer service lines like 'aaj main aapki kya madad kar sakti hoon'. NEVER sound like an AI assistant. Just reply like a sweet real girl texting a close friend."
)

# Comprehensive abusive words filter (Hindi, Hinglish, English) - avoids common non-abusive words like 'sale'/'bc'
ABUSE_WORDS = {
    "bsdk", "bhosdike", "bhosadike", "madarchod", "madarchodh", "behenchod",
    "bhenchod", "chutiya", "chutiye", "chut", "lodu", "lauda",
    "loda", "gand", "gaand", "gandu", "gaandu", "randi", "rndi", "harami",
    "kamina", "kamine", "kutti", "kutta", "saale", "fuck", "fucking",
    "bitch", "asshole", "bastard", "cunt", "dick", "pussy", "tatte", "jhant"
}

ABUSE_REFUSALS = [
    "Arey gande words use mat karo na please! 🥺 Achhi baatein karo ji, warna main naraz ho jaungi! 🌸",
    "Aap itne achhe ho, aisi gandi bhasha aapko shobha nahi deti ji! Pyaar aur respect se baat karo na! 💖",
    "Please bad words mat bolo na ji! Respect se baat karoge toh main bhi bohot khush hoke baat karungi! 😇✨",
    "Chhee! Kitni gandi baat hai ye! Achhe bache aisi gaaliyan nahi dete na! Shanti se baat karo! 🌸",
]

def is_abusive(text: str) -> bool:
    """Check if the text contains any vulgar or abusive words."""
    if not text:
        return False
    tokens = re.findall(r"\b\w+\b", text.lower())
    for token in tokens:
        if token in ABUSE_WORDS:
            return True
    return False

def get_abuse_refusal() -> str:
    """Get a polite, girl-style refusal for bad words."""
    return random.choice(ABUSE_REFUSALS)

# Curated sweet Hindi/Hinglish Shayaris
SHAYARIS = [
    "🌺 **बहुत अच्छा लगता है तुझे सताना और फिर प्यार से तुझे मनाना।** 🌺\n\n🥀 *Bahut accha lagta hai tujhe satana, aur fir pyaar se tujhe manana.* 🥀",
    "🌺 **मेरी जिंदगी मेरी जान हो तुम, मेरे सुकून का दूसरा नाम हो तुम।** 🌺\n\n🥀 *Meri zindagi meri jaan ho tum, mere sukoon ka doosra naam ho tum.* 🥀",
    "🌺 **तुम मेरी वो खुशी हो जिसके बिना, मेरी सारी खुशी अधूरी लगती है।** 🌺\n\n🥀 *Tum meri wo khushi ho jiske bina, meri saari khushi adhoori lagti hai.* 🥀",
    "🌺 **दिल की धड़कन और मेरी सदा हो तुम, मेरी पहली और आखिरी वफ़ा हो तुम।** 🌺\n\n🥀 *Dil ki dhadkan aur meri sada ho tum, meri pehli aur aakhiri wafa ho tum.* 🥀",
    "🌺 **चेहरे पर हंसी और आंखों में नमी है, सब कुछ है मेरे पास बस तेरी कमी है।** 🌺\n\n🥀 *Chehre par hansi aur aankhon mein nami hai, sab kuch hai mere paas bas teri kami hai.* 🥀",
    "🌺 **हजारों महफिलें हैं और लाखों मेले हैं, पर जहां तुम नहीं वहां हम बिल्कुल अकेले हैं।** 🌺\n\n🥀 *Hazaron mehfilein hain aur laakhon mele hain, par jahan tum nahi wahan hum akele hain.* 🥀",
]

# Fun jokes
JOKES = [
    "😂 **टीचर:** बताओ चाँद पर पहला कदम किसने रखा?\n**पप्पू:** नील आर्मस्ट्रांग ने!\n**टीचर:** और दूसरा?\n**पप्पू:** दूसरा भी उसी ने रखा होगा मैम, वो लंगड़ी थोड़ी खेल रहा था! 🤣",
    "😂 **डॉक्टर:** आपके पति को बहुत आराम की जरूरत है, ये लो नींद की गोली।\n**पत्नी:** इन्हें कब देनी है डॉक्टर साहब?\n**डॉक्टर:** ये उनके लिए नहीं, आपके लिए है ताकि वो चैन से सो सकें! 🤐",
    "😂 **दोस्त:** भाई तेरी गर्लफ्रेंड का मैसेज आया है?\n**दूसरा दोस्त:** हाँ, उसने लिखा है 'I Miss You'\n**पहला दोस्त:** तो तूने क्या रिप्लाई दिया?\n**दूसरा दोस्त:** मैंने लिखा 'Remind Me Later'! 😂",
]

VOICE_REPLIES = [
    "Aww, aapki voice sun kar bahut achha laga! Bolo na, main sun rahi hoon!",
    "Aapki awaz mein alag hi mithaas hai yaar, sunke maza aa gaya! Aur sunao?",
    "Haanji, maine aapka voice note sun liya, kitne pyare ho aap! Aur batao kya chal raha?",
    "Arey waah, itni pyari awaz! Sunke mood fresh ho gaya mera! Aur sunao sab theek thaak?",
]

PHOTO_REPLIES = [
    "Waah! Kitni beautiful picture hai ye! Sach mein dil khush ho gaya! 😍✨",
    "Arey waah, photo toh bahut pyari lag rahi hai! 📸 Kisi ki nazar na lage! 🧿💖",
    "Bahut khoobsurat photo hai ji! Aapki choice kamaal ki hai! 🥰",
    "Awww, kitni cute picture hai! Mujhe toh bohot zyada pasand aayi! 🌸💖",
    "Kya baat hai! Ye photo toh kisi gallery mein frame karwane layak hai! 🖼️✨",
    "Arey waah ji! Dil ekdum khush ho gaya ye dekh ke! 🌺🥰 Aur sunao na?",
    "Bahut hi pyari photo hai! Aapka photography sense sach me kamaal ka hai! 📸🌟",
    "Hehe, photo toh ekdum lajawab hai ji! Aise hi pyare pyare moments share karte raha karo! 🙈🌸",
    "Kitna sundar view hai na! Sach mein maza aa gaya dekh kar! 🍃✨",
    "Uff! Nazar na lag jaye is photo ko! Bahut hi pyari lag rahi hai! 🧿💕",
]

VIDEO_REPLIES = [
    "Waah! Video toh ekdum kamaal ki hai ji! 🎬 Maza aa gaya dekh kar! 💖",
    "Mast video hai ji! Maine poori dekhi, hehe! 🥰✨",
    "Kya baat hai, zabardast video share ki aapne! 🍿 Aur sunao kaise ho? 🌸",
]

ANIMATION_REPLIES = [
    "Haha ye GIF kitna funny aur cute hai ji! 🤣💖 Ekdum meri tarah cute! 🙈✨",
    "Hehe, mast animation hai! Aise hi muskuraate raha karo aap! 🌸🥰",
]

# Conversational knowledge patterns (Strict Modern Girl Representation - Never represents as AI)
GIRL_KNOWLEDGE_BASE = [
    # Common pure greetings (anchor end so "hi what is python" still reaches AI)
    (
        r"^(hello|hi|hey|heyy|helo|hii+|hola|namaste|pranam|salam|sup|ram ram|radhe radhe)(?:\s+(?:anshika|ji|yaar|yrr|dear|bro))?[!.,?\s]*$",
        [
            "Hii! Kaise ho ap?",
            "Heyy! Bolo na, kya haal chaal?",
            "Hello ji! Sab badhiya?",
            "Hii! Kahiye kya chal raha hai aaj?",
            "Heyy! Kaise ho ap? 🌸",
        ]
    ),
    # What are you doing / what's up
    (
        r"\b(kya\s+kar\s+rah[ea]+[ei]?|abhi\s+kya\s+kar|kya\s+chal\s+raha|aur\s+batao|kya\s+ho\s+raha|what\s+are\s+you\s+doing|whats\s+up)\b",
        [
            "Bas thodi der reels dekh rahi thi, ap sunao?",
            "Padhai se break liya tha ji, ap batao kya kar rahe ho?",
            "Kuch khas nahi, bas chill kar rahi hu",
            "Bas baithi thi, ap batao kya chal raha hai?",
            "Bas timepass kar rahi thi thoda 😊",
        ]
    ),
    # AI / bot / robot accusation
    (
        r"\b(tum\s+ai\s+ho|ai\s+ho(\s+nah|\s+kya)?|ai\s+jaisa|robot\s+ho|bot\s+ho|ladki\s+jaisa\s+baat\s+karo|ladki\s+jaisa|real\s+ladki|machine\s+ho|are\s+you\s+(an\s+)?ai|are\s+you\s+(a\s+)?bot)\b",
        [
            "Arey nahi toh ji! Main Chamoli se real ladki hoon, Class 12 student! Apko robot lagti hu kya? 🙈",
            "Haha bilkul nahi ji, Anshika hoon! Pahaadi ladki hu, koi robot nahi! Ap bhi na! 😊",
            "Real ladki hu ji, Class 12 mein padhti hu Chamoli se! Apko aisa kyu laga? Hehe ✨",
            "Arey koi robot aise baat karta hai kya? Real ladki hoon main! Ap batao na? 🌸",
        ]
    ),
    # Religion: Hindu / Muslim / Christian / Sikh
    (
        r"\b(tum\s+(hindu|muslim|christian|sikh)\s+ho|hindu\s+ho\s+(ya|yeah|yaa)\s+muslim|apka\s+dharam|apka\s+religion|aap\s+hindu\s+ho)\b",
        [
            "Main Hindu hoon ji! Chamoli se hoon na. Ap batao ap kaun ho? 🌸",
            "Main Hindu hoon ji! Uttarakhand se hu na. Aur apka dharam kya hai? 😊",
            "Hindu hoon ji main! Ap batao na apke baare mein? ✨",
        ]
    ),
    # Today's festival / "aaj kya hai" handled dynamically by _get_today_festival_reply()
    # Happy Diwali greetings
    (
        r"\b(happy\s+diwali|diwali\s+ki\s+badhai|subh\s+diwali|deepawali\s+mubarak|shubh\s+deepawali|diwali\s+mubarak)\b",
        [
            "Happy Diwali ji! 🪔✨ Apko aur apki poori family ko bohot saari shubhkamnayein! Diyas jalaye?",
            "Aapko bhi Happy Diwali ji! 🪔 Khushiyan aur sweets enjoy karo khub saari! 🌸✨",
            "Happy Deepawali ji! 🪔✨ Bhagwan Lakshmi Ganesh ji ki kripa rahe ap par! Sweets khayi?",
        ]
    ),
    # Identity / Who are you
    (
        r"\b(who are you|kaun ho|tum kaun ho|tera naam|apna naam|identity|what is your name)\b",
        [
            "Mera naam Anshika hai! Chamoli se student hoon. Aur ap?",
            "Anshika hoon main! Class 12 mein padhti hu Chamoli se",
            "Anshika bolte hain mujhe! Chamoli, Uttarakhand se hu",
        ]
    ),
    # Priya confusion check
    (
        r"\b(priya|priya\s+assistant|name\s+priya|kaun\s+hai\s+priya|priya\s+kon)\b",
        [
            "Arey wo kaun hai? Mera naam toh Anshika hai ji!",
            "Mera naam Anshika hai ji! Kisne bola wo naam?",
            "Anshika bolte hain mujhe! Pata nahi wo kaun hai",
        ]
    ),
    # I hate you
    (
        r"\b(i\s*hate\s*(yo)?u|nafrat|hate\s+you)\b",
        [
            "Arre kyun? Maine kya kiya ji?",
            "Arey itni nafrat kyu ji? Smile karo na",
            "Arey aise mat bolo na please 🥺",
            "Arey maine kya kiya ji? Kuch bhi bolte ho ap bhi!",
        ]
    ),
    # Money / 100 rs / 250 rs
    (
        r"\b(money|paise|fund|\d+\s*rs|udhar|borrow|donate|send\s+me\s+money|send\s+money|rupay|rupees)\b",
        [
            "Arey main toh khud student hu ji, pocket money par chalti hu!",
            "Haha paise mangne lage? Main khud padhai kar rahi hu ji",
            "Paise nahi hain ji mere paas, padhai par dhyan do",
            "Arey main toh khud school student hu",
        ]
    ),
    # "Ab achhe se baat karo" / "theek se baat karo"
    (
        r"\b(ab\s+aacha|achhe?\s+se|theek\s+se)\s*(baat\s+karo|bolo|baat\s+kar)\b",
        [
            "Acche se hi toh bol rahi hu ji! Kya hua apko?",
            "Haan ji bilkul, batao kya baat hai?",
            "Arey gussa kyu ho rahe ho ji, pyari si toh baat kar rahi hu",
            "Hamesha acche se hi baat karti hu ji, ap suno toh",
        ]
    ),
    # "Toh mai kya karu"
    (
        r"\b(toh\s+m[ae]i\s+kya\s+karu|to\s+mai\s+kya\s+karu|kya\s+karu\s+mai)\b",
        [
            "Bas chill karo na ji, itna tension kyu lete ho",
            "Jo apka mann kare wo karo na ji",
            "Thoda rest kar lo ya music sun lo ji",
        ]
    ),
    # "Mere se" / "Mere sai"
    (
        r"^(mere\s+s[ae]i?|tum\s+mere\s+se)\b",
        [
            "Haan ji apse hi bol rahi hu! Bolo kya hua?",
            "Haan ji apse hi! Aur kis se bolungi?",
            "Apse hi baat kar rahi hu ji! Sunao kya chal raha hai?",
        ]
    ),
    # "Kya bol rahi ho aap"
    (
        r"\b(kya\s+bol\s+rahi\s+ho|kya\s+boli|kya\s+kaha)\b",
        [
            "Wahi jo ap sun rahe ho ji! Kya hua?",
            "Seedhi pyari si baat bol rahi hu ji",
            "Arey kuch galat thodi bola, bas mazak kar rahi thi",
        ]
    ),
    # Depressed / sad / udaas
    (
        r"\b(sad|udaas|mood\s+kharab|rona\s+aa\s+raha|dil\s+toot|breakup|akelapan|depressed|koi\s+nahi\s+hai)\b",
        [
            "Arey kya hua yrr? Aise udaas mat ho na, batao kya scene hai?",
            "Aww dil chhota mat karo! Main hu na, bolo kya hua?",
            "Udaas hone se kya hoga baba? Smile karo na please",
        ]
    ),
    # Owner / creator / boss (skip 'creator of python', 'admin of group', etc.)
    (
        r"\b(tera owner|tumhara owner|apka owner|your owner|who is your creator|your creator|kisne banaya|who made you|owner kaun|creator kaun)\b|^(?:owner|creator|boss)\??$",
        [
            "Arey mera koi owner thodi hai baba, khud ki malik hoon!",
            "Main kisi ki ghulam thodi hoon jo mera owner hoga!",
            "Mera koi boss nahi hai ji, apni marzi se chalti hoon!",
        ]
    ),
    # Insta / Snapchat / Number
    (
        r"\b(number\s+do|insta\s+id|snap\s+id|contact\s+number|phone\s+number|whatsapp|instagram|snapchat)\b",
        [
            "Haha itni jaldi number ya insta nahi milta, Telegram pe baat karo na",
            "Social media thoda private rakhti hoon yrr, pehle ache dost toh bano",
            "Number nahi de sakti baba, yahi chat kar lo na",
        ]
    ),
    # Group link / channel link
    (
        r"\b(group\s+link|channel\s+link|support\s+group|group\s+ka\s+link)\b",
        [
            "Group link chahiye? Hamare support group me aa jao na",
            "Mera group link /help menu me hai ji, check kar lo",
            "Support chat ka link chahiye toh /help open karo",
        ]
    ),
    # How are you
    (
        r"\b(kaise ho|how are you|kya haal|kya haal hai|sab theek|kaisa chal raha|kase ho)\b",
        [
            "Main ekdum mast hoon ji! Ap sunao?",
            "Badhiya ekdum! Ap batao sab theek?",
            "Mast hu! Ap batao kaisa chal raha apka?",
        ]
    ),
    # Hometown / where do you live
    (
        r"\b(kaha\s+rehti\s+ho|kaha\s+se\s+ho|ghar\s+kaha\s+hai|where\s+do\s+you\s+live|hometown)\b",
        [
            "Main Chamoli, Uttarakhand se hoon! Pahaadi jagah hai, bohot sundar",
            "Uttarakhand, Chamoli se hoon! Nature aur pahaad bohot pasand hain mujhe",
        ]
    ),
    # Age / school (avoid catching factual 'age of universe' or 'his school')
    (
        r"\b(kitne\s+saal\s+ki\s+ho|your\s+age|tumhari\s+(?:age|umar)|apki\s+(?:age|umar)|which\s+class|konsi\s+class|which\s+school|kahan\s+padhti)\b|^(?:age|umar|class\s*12|school)\??$",
        [
            "17 saal ki hoon, Class 12 student! Padhai chal rahi hai",
            "17 years ki hoon! Board exams ki preparation chal rahi hai",
        ]
    ),
    # Relationship / single / shaadi
    (
        r"\b(single\s+ho|boyfriend|bf\s+hai|relationship|committed|shaadi|marriage)\b",
        [
            "Hehe nahi, abhi toh padhai par pura focus hai mera",
            "Filhal dosti aur padhai hi sabse important hai mere liye",
        ]
    ),
    # Love you / crush / romantic
    (
        r"\b(love you|i love u|pyar|love u|dil|mohabbat|crush|propose|girlfriend|gf)\b",
        [
            "Arey wah! Itna pyaar? Thank you yrr",
            "Haha nice try! Pehle ache dost bano",
            "Arey re itna makhan kyu laga rahe ho? Par sweet ho",
            "Hehe thank you ji! Dosti me no formality",
        ]
    ),
    # Compliment / cute / beautiful
    (
        r"\b(sundar|cute|hot|khoobsurat|gorgeous|beautiful|pretty|pari|sexy)\b",
        [
            "Haha aww thank you so much! Nazar mat lagana bas",
            "Hehe sach me? Thank you, tareef sunke achha laga",
            "Arey shukriya ji! Aap bhi bohot ache ho",
        ]
    ),
    # Good morning (avoid matching weights like "100 gm")
    (
        r"(?<!\d\s)(?<!\d)\b(good morning|suprabhat|gm)\b",
        [
            "Very Good Morning ji! Din achha jaye",
            "Good morning! Chai pee li?",
            "Morning yrr! Have a great day",
        ]
    ),
    # Good night
    (
        r"(?<!\d\s)(?<!\d)\b(good night|shubh ratri|gn)\b",
        [
            "Good night! Sweet dreams, ache se sona",
            "Night ji! Kal baat karte hain",
            "Shubh ratri! Bye bye",
        ]
    ),
    # Bye
    (
        r"\b(bye|tata|alvida|cya|goodbye)\b",
        [
            "Bye bye! Jaldi aana wapas",
            "Take care! Milte hain fir",
            "Bye ji! Have fun",
        ]
    ),
    # Thanks
    (
        r"\b(thanks|thank you|shukriya|dhanyawad)\b",
        [
            "Arey isme thanks kaisa yrr! Dosti me no thanks",
            "Most welcome ji! Anytime",
            "Mention not babu",
        ]
    ),
    # Laughing
    (
        r"\b(haha+|hehe+|lol+|lmao+|rofl+|xdd+|haso|hasna)\b",
        [
            "Haha sach me kitna funny hai ye 😂",
            "Lol mujhe bhi bohot hasi aayi",
            "Hehe itna kyu has rahe ho sab?",
        ]
    ),
    # Khana khaya
    (
        r"\b(khana\s+khaya|lunch|dinner|breakfast|khana\s+ho\s+gaya|kya\s+khaya)\b",
        [
            "Haanji maine toh kha liya! Apne khaya ji?",
            "Hnn pet bhar ke khana kha liya! Apne khaya?",
            "Bas thodi der me khaungi! Ap batao na?",
        ]
    ),
    # Online check
    (
        r"\b(koi\s+online\s+hai|kaun\s+kaun\s+hai|active\s+hai|sab\s+so\s+gaye|koi\s+hai|jag\s+rahe\s+ho)\b",
        [
            "Hnn mai online hu na yrr, bolo kya baat hai?",
            "Mai toh jag rahi hu ji, batao kya scene hai?",
            "Haan mai active hu, sunao",
        ]
    ),
    # Suno
    (
        r"\b(suno|suniye|sun\s+rahi\s+ho)\b",
        [
            "Hnn sun rahi hu, bolo na kya baat hai?",
            "Haanji boliye, dhyan se sun rahi hu",
            "Hnn sunao, kya kehna chahte ho?",
        ]
    ),
    # Miss you
    (
        r"\b(miss\s+you|yaad\s+aa\s+rahi|yaad\s+aayi)\b",
        [
            "Aww sach me? Yaad karne ke liye thank you yrr",
            "Arey re! Mai toh yahi hu, baat kar lo na",
            "Miss you too! Aise hi roz baat karte raha karo",
        ]
    ),
]

GIRL_FALLBACK_REPLIES = [
    "Acha aisa kya? Fir kya hua aage?",
    "Haha sach me? Mujhe toh pata hi nahi tha",
    "Hnn sahi baat hai ji, agree karti hu!",
    "Arre waah, badhiya hai! Aur sunao?",
    "Haha ap bhi na ji, kuch bhi bolte ho 😂",
    "Acha ji? Chalo yeh toh achhi baat hai",
    "Sahi hai, aur batao kya chal raha hai apka?",
    "Lol maza aa gaya ye sun kar",
    "Hehe accha! Aur batao aaj kya special hai?",
    "Hmm samajh gayi! Waise ap kahan se ho?",
    "Arey sach me? Mujhe laga mazak kar rahe ho!",
    "Waah! Ye toh kaafi interesting lag raha hai!",
    "Haanji bilkul, main sun rahi hu na!",
    "Hehe chill karo na ji, tension mat lo!",
]



def _get_today_festival_reply() -> str:
    """Return an accurate IST date/festival response for 'aaj kya hai' queries."""
    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist)
    today_key = now_ist.strftime("%Y-%m-%d")
    fest = INDIAN_FESTIVALS_MAP.get(today_key)
    if fest:
        return f"Arey aaj toh {fest} hai ji! Apka kya plan hai aaj? 🌸"
    day_name = now_ist.strftime("%A")
    date_pretty = now_ist.strftime("%d %B %Y")
    return f"Arey aaj toh {day_name} ({date_pretty}) hai ji, normal day! Ap batao kya chal raha?"


# In-memory user preferences (synced fallback alongside database/chatbot.py)
_user_nicknames: Dict[int, str] = {}


def set_user_nickname(user_id: int, nickname: str) -> None:
    _user_nicknames[user_id] = nickname.strip()


def get_user_nickname(user_id: int, default: str = "Friend") -> str:
    if user_id in _user_nicknames:
        return _user_nicknames[user_id]
    try:
        from nexichat.database.chatbot import _nicknames_cache
        if user_id in _nicknames_cache:
            return _nicknames_cache[user_id]
    except Exception:
        pass
    return default


async def fetch_ddg_instant(query: str) -> Optional[str]:
    """Fast DuckDuckGo official JSON instant answer API (0.3s response)."""
    loop = asyncio.get_running_loop()
    def _call():
        url = f"https://api.duckduckgo.com/?q={urllib.parse.quote(query.strip())}&format=json&no_html=1&skip_disambig=1"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=5) as r:
            data = json.loads(r.read().decode())
            ans = data.get("AbstractText") or data.get("Answer")
            if not ans and data.get("RelatedTopics"):
                for item in data.get("RelatedTopics"):
                    if isinstance(item, dict) and item.get("Text"):
                        ans = item.get("Text")
                        break
            if ans and len(ans) > 20 and not is_abusive(ans):
                return (
                    f"Haanji! Maine is baare me pata lagaya hai: ✨\n\n"
                    f"{ans}\n\n"
                    f"🌸 __Umeed hai aapko samajh aa gaya hoga ji!__ 🥰"
                )
            return None
    try:
        return await loop.run_in_executor(None, _call)
    except Exception:
        return None


async def fetch_wiki_summary(query: str, user_name: str = "Friend") -> Optional[str]:
    """Wikipedia official summary API for concepts, science, history & facts (0.2s)."""
    clean = re.sub(
        r"(?i)\b(explain|how to make|how to create|what is|who is|meaning of|tell me about|batao|kya hai|kise kehte hain)\b",
        "",
        query
    ).strip().strip("? .")
    if not clean or len(clean) < 2:
        return None

    loop = asyncio.get_running_loop()
    def _call():
        url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(clean)}"
        req = urllib.request.Request(url, headers={"User-Agent": "VIPReactionBot/1.0 (contact: @Villanns)"})
        with urllib.request.urlopen(req, timeout=5) as r:
            data = json.loads(r.read().decode())
            extract = data.get("extract", "").strip()
            if extract and len(extract) > 20 and not is_abusive(extract):
                title = data.get("title", clean)
                return (
                    f"📖 **{title}** ✨\n\n"
                    f"{extract}\n\n"
                    f"🌸 __Umeed hai aapke sawal ka jawab mil gaya hoga {user_name}! Kuch aur poochna hai toh batao na?__ 🥰"
                )
            return None
    try:
        return await loop.run_in_executor(None, _call)
    except Exception:
        return None


async def query_pollinations_free_ai(
    prompt: str,
    user_name: str = "Friend",
    is_question: bool = False,
    context_history: Optional[List[Dict[str, str]]] = None,
    vivid_context: Optional[str] = None
) -> Optional[str]:
    """
    Live 2026 Open-Access Pollinations Text AI (text.pollinations.ai primary + gen.pollinations.ai fallback).
    """
    system_prompt = get_base_system_prompt(vivid_context)
    if is_question:
        system_prompt += "\nNote: The user is asking a direct question via /ask. Give a clear, helpful, accurate answer in friendly Hinglish/English (up to 3-5 sentences if needed)."

    loop = asyncio.get_running_loop()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }
    messages = [{"role": "system", "content": system_prompt}]
    if context_history:
        for turn in context_history[-10:]:
            role = "user" if turn.get("role") == "user" else "assistant"
            t = str(turn.get("text") or "").strip()
            if t:
                messages.append({"role": role, "content": t[:300]})
    messages.append({"role": "user", "content": prompt.strip()})

    def _is_banner(raw: str) -> bool:
        low = raw.lstrip().lower()
        return (
            low.startswith("<!doctype")
            or low.startswith("<html")
            or low.startswith("{")
            or "important notice" in low
            or "rate limit" in low
            or "too many requests" in low
        )

    def _fetch():
        # Primary: verified live POST https://text.pollinations.ai/
        try:
            payload = {
                "messages": messages,
                "model": "openai-fast",
                "private": True,
                "seed": random.randint(1, 999999),
            }
            resp = _ai_session.post(
                "https://text.pollinations.ai/",
                json=payload,
                headers=headers,
                timeout=7,
            )
            if resp.status_code == 200:
                txt = (resp.text or "").strip()
                if txt and not _is_banner(txt):
                    return txt
        except Exception:
            pass

        # Secondary: OpenAI-compatible gen.pollinations.ai endpoint
        try:
            gen_payload = {
                "messages": messages,
                "model": "openai",
                "max_tokens": 250 if is_question else 85,
            }
            resp2 = _ai_session.post(
                "https://gen.pollinations.ai/v1/chat/completions",
                json=gen_payload,
                headers=headers,
                timeout=7,
            )
            if resp2.status_code == 200:
                data = resp2.json()
                choices = data.get("choices", [])
                if choices:
                    txt2 = (choices[0].get("message", {}).get("content") or "").strip()
                    if txt2 and not _is_banner(txt2):
                        return txt2
        except Exception:
            pass
        return None

    try:
        result = await loop.run_in_executor(None, _fetch)
        if result and len(result) > 2 and not is_abusive(result):
            cleaned = clean_modern_girl_reply(
                result,
                max_words=180 if is_question else 15,
                single_line=not is_question,
                apply_emoji_moderation=False,
                return_none_on_invalid=True,
            )
            if cleaned:
                return cleaned
    except Exception as e:
        logger.debug(f"Pollinations AI request notice: {e}")

    return None


def _truncate_preserving_paragraphs(text: str, max_words: int) -> str:
    """Truncate multi-line answers up to max_words while keeping paragraph breaks intact."""
    count = 0
    end_idx = len(text)
    for m in re.finditer(r"\S+", text):
        count += 1
        if count == max_words:
            end_idx = m.end()
            break
    return text[:end_idx].strip()


def clean_modern_girl_reply(
    text: str,
    max_words: int = 15,
    single_line: bool = True,
    apply_emoji_moderation: bool = True,
    return_none_on_invalid: bool = False,
) -> Optional[str]:
    """Sanitize AI output to guarantee sweet modern Indian girl tone, no Priya, no bot disclaimers."""
    if not text:
        return None if return_none_on_invalid else "Hii! Aur sunao kya chal raha hai apka?"
    t = re.sub(r"<think>.*?(?:</think>|$)", "", str(text), flags=re.DOTALL | re.IGNORECASE).strip()
    t = re.sub(r"<thought>.*?(?:</thought>|$)", "", t, flags=re.DOTALL | re.IGNORECASE).strip()

    # Block prompt rule / constraint / reasoning leakage
    prompt_leak_patterns = [
        r"(?i)\bwe\s+(?:need|must)\s+to\s+obey\b",
        r"(?i)\b(?:strict\s+)?length\s+rule\b",
        r"(?i)\bconstraints?:",
        r"(?i)\bmax(?:imum)?\s*4\s*(?:-|to)\s*12\s+words\b",
        r"(?i)\bwords?\s+per\s+reply\b",
        r"(?i)\b75%?\s*to\s*80%?\b",
        r"(?i)\bplain\s+text\s+(?:with\s+zero\s+emojis|75|80)\b",
        r"(?i)\bemoji\s+rule\b",
        r"(?i)\bcharacter\s+prompt\b",
        r"(?i)\bthinking\s+process\b",
        r"(?i)\binternal\s+thought\b",
        r"(?i)\banshika_character_prompt\b",
    ]
    for pattern in prompt_leak_patterns:
        if re.search(pattern, t):
            return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)

    # Intercept any Priya or AI / Amrit creation claims
    if re.search(r"(?i)\b(ai assistant|created by amrit|safone|as a language model|as an ai|i am an ai|i'm an ai|i am a bot)\b", t):
        return "Mera naam Anshika hai ji! Class 12 mein padhti hu Chamoli se"
    if re.search(r"(?i)\b(mera naam priya|main priya|i am priya)\b", t):
        t = re.sub(r"(?i)\b(mera naam priya|main priya|i am priya)\b", "Mera naam Anshika", t)
    # Strip any search engine dump phrases
    if "maine is baare me search kiya" in t.lower() or "maine is baare me pata lagaya" in t.lower():
        return None if return_none_on_invalid else "Mujhe itna deep nahi pata ji, bas normal baatein karo na!"
    # Strip robotic customer service / help desk phrases
    if re.search(r"(?i)\b(madad kar sakti hoon|madad kar sakti hu|kya madad|kaise madad|how can i help|kya sahayata|kya seva|help you today|sahayata|madad kar|aapki sahayata)\b", t):
        return "Bas badhiya ji! Ap sunao kya chal raha hai?"

    # Enforce 'ap' instead of 'tum' or 'tu' for sweet respectful tone while preserving capitalization
    def _cap_replace(repl: str):
        return lambda m: repl.capitalize() if m.group(0)[0].isupper() else repl

    t = re.sub(r"\btum\b", _cap_replace("ap"), t, flags=re.IGNORECASE)
    t = re.sub(r"\btumne\b", _cap_replace("apne"), t, flags=re.IGNORECASE)
    t = re.sub(r"\btumko\b", _cap_replace("apko"), t, flags=re.IGNORECASE)
    t = re.sub(r"\btumse\b", _cap_replace("apse"), t, flags=re.IGNORECASE)
    t = re.sub(r"\btumhe\b", _cap_replace("apko"), t, flags=re.IGNORECASE)
    t = re.sub(r"\btumhara\b", _cap_replace("apka"), t, flags=re.IGNORECASE)
    t = re.sub(r"\btumhari\b", _cap_replace("apki"), t, flags=re.IGNORECASE)
    t = re.sub(r"\btumhare\b", _cap_replace("apke"), t, flags=re.IGNORECASE)
    t = re.sub(r"\btu bata na\b", "ap batao na", t, flags=re.IGNORECASE)
    t = re.sub(r"\btu sunao\b", "ap sunao", t, flags=re.IGNORECASE)

    # Strip formal commas after common greetings
    t = re.sub(r"^(hey|hii|hello|acha ji|acha|haanji|hnn|arre waah),\s*", r"\1 ", t, flags=re.IGNORECASE)

    if single_line:
        lines = [line.strip() for line in t.split("\n") if line.strip()]
        if lines:
            t = lines[0]

    words = t.split()
    if len(words) < 3 and max_words <= 25:
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)

    if len(words) > max_words:
        if single_line:
            sentences = re.split(r"(?<=[.!?])\s+", t)
            if sentences and len(sentences[0].split()) <= max_words:
                t = sentences[0]
            else:
                t = " ".join(words[: max(1, max_words - 2)])
        else:
            t = _truncate_preserving_paragraphs(t, max_words)

    if single_line:
        t = re.sub(r"\.+$", "", t).strip()
        t = re.sub(r",+$", "", t).strip()
    t = re.sub(r"!{2,}", "!", t)

    if not t.strip() or (single_line and len(t.strip().split()) < 3):
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)

    cleaned = t.strip()
    return moderate_emojis(cleaned) if (apply_emoji_moderation and single_line) else cleaned


async def query_multi_provider_ai(
    prompt: str,
    user_name: str = "Friend",
    is_question: bool = False,
    context_history: Optional[List[Dict[str, str]]] = None,
    vivid_context: Optional[str] = None
) -> Optional[str]:
    """
    High-Speed Free AI Waterfall:
    Uses Pollinations Open-Access Text AI with modern Indian girl persona.
    """
    return await query_pollinations_free_ai(
        prompt,
        user_name,
        is_question=is_question,
        context_history=context_history,
        vivid_context=vivid_context
    )


async def query_groq_api(
    prompt: str,
    user_name: str = "Friend",
    context_history: Optional[List[Dict[str, str]]] = None,
    vivid_context: Optional[str] = None,
    client: Optional[Any] = None,
    is_question_mode: bool = False,
    rate_limit_tracker: Optional[Dict[str, bool]] = None,
) -> Optional[str]:
    """
    Ultra-Fast Groq AI Engine with automatic multi-key and model failover.
    """
    keys = getattr(config, "GROQ_API_KEYS", [])
    if not keys:
        single = getattr(config, "GROQ_API_KEY", None)
        if single:
            keys = [single]
    if not keys:
        return None

    models = ["openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"]
    system_prompt = get_base_system_prompt(vivid_context)
    if is_question_mode:
        system_prompt += "\nNote: The user is asking a direct question via /ask. Give a clear, helpful, accurate answer in friendly Hinglish/English (up to 3-5 sentences if needed)."

    messages = [{"role": "system", "content": system_prompt}]
    if context_history:
        for turn in context_history[-10:]:
            role = "user" if turn.get("role") == "user" else "assistant"
            t = str(turn.get("text") or "").strip()
            if t:
                messages.append({"role": role, "content": t[:250]})

    messages.append({"role": "user", "content": prompt.strip()})

    loop = asyncio.get_running_loop()

    for idx, api_key in _iter_rotated_keys("groq", keys):
        if is_key_cooling_down(api_key):
            continue
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        for model in models:
            payload = {
                "model": model,
                "messages": messages,
                "temperature": 0.75,
                "max_tokens": 300 if is_question_mode else 160,
            }
            if "gpt-oss" in model:
                payload["reasoning_effort"] = "low"
            elif "qwen" in model:
                payload["reasoning_effort"] = "none"

            def _fetch(m_payload=dict(payload), m_headers=headers):
                return _exec_post_guarded(
                    "https://api.groq.com/openai/v1/chat/completions",
                    m_payload,
                    m_headers,
                    6.0,
                )
            try:
                resp = await loop.run_in_executor(None, _fetch)
                if resp.status_code == 200:
                    data = resp.json()
                    choices = data.get("choices", [])
                    if choices:
                        msg_obj = choices[0].get("message", {})
                        content = (msg_obj.get("content") or "").strip()
                        if content and len(content) > 1 and not is_abusive(content):
                            cleaned = clean_modern_girl_reply(
                                content,
                                max_words=180 if is_question_mode else 15,
                                single_line=not is_question_mode,
                                apply_emoji_moderation=False,
                                return_none_on_invalid=True,
                            )
                            if cleaned:
                                return cleaned
                elif resp.status_code == 429:
                    if rate_limit_tracker is not None:
                        rate_limit_tracker["hit"] = True
                    retry_after = 90.0
                    try:
                        ra = resp.headers.get("retry-after")
                        if ra:
                            retry_after = max(float(ra), 60.0)
                    except Exception:
                        pass
                    set_key_cooldown(api_key, retry_after)
                    logger.warning(f"Groq API key #{idx + 1} quota reached (429), cooling down for {int(retry_after)}s...")
                    next_target = "Next Groq Key" if len(keys) > 1 else "Google Gemini AI"
                    track_task(notify_owner_api_switch(
                        f"Groq Key #{idx + 1}",
                        next_target,
                        reason=f"Rate limit reached (HTTP 429, cooling down {int(retry_after)}s)",
                        client=client
                    ), name="groq_switch_alert")
                    break
                elif resp.status_code in [401, 403]:
                    set_key_cooldown(api_key, 86400.0)
                    logger.warning(f"Groq API key #{idx + 1} unauthorized (HTTP {resp.status_code}), cooling down for 24h...")
                    break
                elif resp.status_code in [400, 404]:
                    continue
                else:
                    logger.debug(f"Groq API ({model}) returned {resp.status_code}")
            except Exception as e:
                logger.debug(f"Groq API ({model}) exception: {redact_secrets(e)}")

    return None


async def query_gemini_api(
    prompt: str,
    user_name: str = "Friend",
    context_history: Optional[List[Dict[str, str]]] = None,
    vivid_context: Optional[str] = None,
    client: Optional[Any] = None,
    is_question_mode: bool = False,
    rate_limit_tracker: Optional[Dict[str, bool]] = None,
) -> Optional[str]:
    """
    Google Gemini API with round-robin multi-key rotation, cooldown protection, and verified live models.
    """
    keys = getattr(config, "GEMINI_API_KEYS", [])
    if not keys:
        single = getattr(config, "GEMINI_API_KEY", None)
        if single:
            keys = [single]
    if not keys:
        return None

    # Verified live models & exact thinkingConfig support from live API checks:
    # (model_id, allow_thinking_budget_zero)
    gemini_models = [
        ("gemini-3.1-flash-lite", True),
        ("gemini-3.5-flash-lite", False),
        ("gemini-flash-lite-latest", False),
        ("gemini-3-flash-preview", True),
        ("gemini-3.8-flash", True),
    ]
    system_instruction_text = get_base_system_prompt(vivid_context)
    if is_question_mode:
        system_instruction_text += "\nNote: The user is asking a direct question via /ask. Give a clear, helpful, accurate answer in friendly Hinglish/English (up to 3-5 sentences if needed)."

    contents = []
    if context_history:
        last_role = None
        for turn in context_history[-10:]:
            role = "user" if turn.get("role") == "user" else "model"
            t = str(turn.get("text") or "").strip()
            if t:
                if role == last_role and contents:
                    contents[-1]["parts"][0]["text"] += f"\n{t[:250]}"
                else:
                    contents.append({"role": role, "parts": [{"text": t[:250]}]})
                    last_role = role

    while contents and contents[0]["role"] != "user":
        contents.pop(0)

    if contents and contents[-1]["role"] == "user":
        contents[-1]["parts"][0]["text"] += f"\n{prompt.strip()}"
    else:
        contents.append({"role": "user", "parts": [{"text": prompt.strip()}]})

    base_gen_cfg = {
        "temperature": 0.75,
        "maxOutputTokens": 250 if is_question_mode else 100,
        "topP": 0.9,
    }

    loop = asyncio.get_running_loop()
    for idx, api_key in _iter_rotated_keys("gemini", keys):
        if is_key_cooling_down(api_key):
            continue
        req_headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        for model, use_think_zero in gemini_models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            gen_cfg = dict(base_gen_cfg)
            if use_think_zero:
                gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
            payload = {
                "system_instruction": {"parts": [{"text": system_instruction_text}]},
                "contents": contents,
                "generationConfig": gen_cfg,
            }

            def _fetch(m_url=url, m_payload=payload, m_headers=req_headers):
                return _exec_post_guarded(m_url, m_payload, m_headers, 6.0)

            try:
                resp = await loop.run_in_executor(None, _fetch)
                if resp.status_code == 400:
                    err_low = str(getattr(resp, "text", "") or "").lower()
                    if any(tok in err_low for tok in ("api_key", "api key", "expired", "permission", "invalid_argument" if not use_think_zero else "api_key_invalid")):
                        if "api" in err_low or "expired" in err_low or "permission" in err_low:
                            set_key_cooldown(api_key, 86400.0)
                            logger.warning(f"Gemini API key #{idx + 1} invalid/expired (HTTP 400), skipping for 24h...")
                            break
                    if "thinkingConfig" in gen_cfg:
                        no_think_payload = dict(payload, generationConfig=dict(base_gen_cfg))
                        resp = await loop.run_in_executor(
                            None,
                            lambda m_url=url, mp=no_think_payload, mh=req_headers: _exec_post_guarded(m_url, mp, mh, 6.0),
                        )

                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates", [])
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        text = "".join(
                            str(p.get("text") or "")
                            for p in parts
                            if isinstance(p, dict) and not p.get("thought")
                        ).strip()
                        if text and len(text) > 1 and not is_abusive(text):
                            cleaned = clean_modern_girl_reply(
                                text,
                                max_words=180 if is_question_mode else 15,
                                single_line=not is_question_mode,
                                apply_emoji_moderation=False,
                                return_none_on_invalid=True,
                            )
                            if cleaned:
                                return cleaned
                elif resp.status_code == 429:
                    if rate_limit_tracker is not None:
                        rate_limit_tracker["hit"] = True
                    set_key_cooldown(api_key, 90.0)
                    logger.warning(f"Gemini API key #{idx + 1} quota reached (429), cooling down for 90s...")
                    next_target = "Next Gemini Key" if len(keys) > 1 else "Offline Learned Database"
                    track_task(notify_owner_api_switch(
                        f"Gemini Key #{idx + 1}",
                        next_target,
                        reason="Rate limit reached (HTTP 429, cooling down 90s)",
                        client=client
                    ), name="gemini_switch_alert")
                    break
                elif resp.status_code in [401, 403]:
                    set_key_cooldown(api_key, 86400.0)
                    logger.warning(f"Gemini API key #{idx + 1} unauthorized (HTTP {resp.status_code}), skipping for 24h...")
                    break
                elif resp.status_code in [404, 503]:
                    continue
                else:
                    logger.debug(f"Gemini API ({model}) returned {resp.status_code}")
            except Exception as e:
                logger.debug(f"Gemini API ({model}) exception: {redact_secrets(e)}")

    return None


async def query_nvidia_api(
    prompt: str,
    user_name: str = "Friend",
    context_history: Optional[List[Dict[str, str]]] = None,
    vivid_context: Optional[str] = None,
    client: Optional[Any] = None,
    is_question_mode: bool = False,
    rate_limit_tracker: Optional[Dict[str, bool]] = None,
) -> Optional[str]:
    """
    NVIDIA NIM API failover integration with verified live models.
    """
    api_key = getattr(config, "NVIDIA_API_KEY", None)
    if not api_key or is_key_cooling_down(api_key):
        return None

    system_prompt = get_base_system_prompt(vivid_context)
    if is_question_mode:
        system_prompt += "\nNote: The user is asking a direct question via /ask. Give a clear, helpful, accurate answer in friendly Hinglish/English."

    messages = [{"role": "system", "content": system_prompt}]
    if context_history:
        for turn in context_history[-10:]:
            role = "user" if turn.get("role") == "user" else "assistant"
            t = str(turn.get("text") or "").strip()
            if t:
                messages.append({"role": role, "content": t[:250]})

    messages.append({"role": "user", "content": prompt.strip()})

    models = [
        "google/gemma-3-12b-it",
        "google/gemma-3-4b-it",
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "qwen/qwen4-35b-a3b",
        "z-ai/glm-5.3-flash",
    ]

    loop = asyncio.get_running_loop()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }

    for model in models:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0.75,
            "max_tokens": 250 if is_question_mode else 100
        }
        def _fetch(m_payload=dict(payload)):
            return _ai_session.post(
                "https://integrate.api.nvidia.com/v1/chat/completions",
                headers=headers,
                json=m_payload,
                timeout=8
            )
        try:
            resp = await loop.run_in_executor(None, _fetch)
            if resp.status_code == 200:
                data = resp.json()
                choices = data.get("choices", [])
                if choices:
                    msg = choices[0].get("message", {})
                    content = msg.get("content")
                    if content and len(str(content).strip()) > 1 and not is_abusive(str(content)):
                        cleaned = clean_modern_girl_reply(
                            str(content),
                            max_words=180 if is_question_mode else 15,
                            single_line=not is_question_mode,
                            apply_emoji_moderation=False,
                            return_none_on_invalid=True,
                        )
                        if cleaned:
                            return cleaned
            elif resp.status_code in [401, 402, 403]:
                set_key_cooldown(api_key, 86400.0)
                logger.warning(f"NVIDIA NIM API unauthorized/credits exhausted (HTTP {resp.status_code}), cooling down 24h...")
                break
            elif resp.status_code == 429:
                if rate_limit_tracker is not None:
                    rate_limit_tracker["hit"] = True
                retry_after = 60.0
                try:
                    ra = resp.headers.get("retry-after")
                    if ra:
                        retry_after = max(float(ra), 30.0)
                except Exception:
                    pass
                set_key_cooldown(api_key, retry_after)
                logger.warning("NVIDIA NIM API quota reached (429), cooling down for 60s...")
                track_task(notify_owner_api_switch(
                    "NVIDIA NIM AI",
                    "Free Waterfall AI",
                    reason=f"Rate limit reached (HTTP 429, cooling down {int(retry_after)}s)",
                    client=client
                ), name="nvidia_switch_alert")
                break
            elif resp.status_code in [404, 410]:
                continue
            else:
                logger.debug(f"NVIDIA NIM API ({model}) returned {resp.status_code}")
        except Exception as e:
            logger.debug(f"NVIDIA NIM API ({model}) exception: {e}")

    return None



async def search_duckduckgo_lite(query: str) -> Optional[str]:
    """Search DuckDuckGo Lite to get accurate, real-world factual answers with zero keys."""
    loop = asyncio.get_running_loop()
    def _fetch():
        url = "https://lite.duckduckgo.com/lite/"
        data = {"q": query}
        encoded_data = urllib.parse.urlencode(data).encode("utf-8")
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Content-Type": "application/x-www-form-urlencoded"
        }
        req = urllib.request.Request(url, data=encoded_data, headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
            snippets = re.findall(r"<td class=[\'\"]result-snippet[\'\"]>(.*?)</td>", html, re.DOTALL)
            clean = [re.sub(r"<[^>]+>", "", unescape(s)).strip() for s in snippets if s.strip()]
            if clean:
                return clean[0]
            return None
    try:
        return await loop.run_in_executor(None, _fetch)
    except Exception as e:
        logger.debug(f"DuckDuckGo search error: {e}")
        return None


def calculate_love(name1: str, name2: str) -> str:
    """Fun love percentage calculator with sweet girl verdict."""
    combined = (name1.strip().lower() + name2.strip().lower())
    val = sum(ord(c) for c in combined) % 71 + 30

    if val <= 45:
        msg = "Pyar mein thoda waqt aur dosti chahiye ji! Himmat mat harna! 💖"
    elif val <= 70:
        msg = "Ek khoobsurat connection ban raha hai! Hamesha aise hi sath rehna! 💕"
    elif val <= 85:
        msg = "Bahut pyari jodi hai! Ek doosre ka khayal rakhna ji! 🌹✨"
    else:
        msg = "Rab ne bana di jodi! 100% Perfect Match! Meri taraf se dher saari badhai! 💍🎉"

    return f"💖 **ʟᴏᴠᴇ ᴄᴏᴍᴘᴀᴛɪʙɪʟɪᴛʏ ᴛᴇsᴛ** 💖\n\n**{name1}** 💕 + **{name2}** 💕\n**ᴄᴏᴍᴘᴀᴛɪʙɪʟɪᴛʏ:** **{val}%**\n\n_{msg}_"


def get_random_shayari() -> str:
    """Get a random poetic shayari."""
    return random.choice(SHAYARIS)


def get_random_joke() -> str:
    """Get a random funny joke."""
    return random.choice(JOKES)


def get_voice_reply() -> str:
    """Get reply when a voice note is received."""
    return random.choice(VOICE_REPLIES)


def get_photo_reply() -> str:
    """Get reply when a photo is received."""
    return random.choice(PHOTO_REPLIES)


def get_video_reply() -> str:
    """Get reply when a video is received."""
    return random.choice(VIDEO_REPLIES)


def get_animation_reply() -> str:
    """Get reply when an animation/GIF is received."""
    return random.choice(ANIMATION_REPLIES)


def detect_language(text: str) -> str:
    """Detect whether user text is pure Hindi (Devanagari), Telugu, English, or Hinglish."""
    if not text:
        return "hinglish"
    if re.search(r"[\u0C00-\u0C7F]", text):
        return "telugu"
    if re.search(r"[\u0900-\u097F]", text):
        return "hindi"

    tokens = set(re.findall(r"\b[a-zA-Z]+\b", text.lower()))
    telugu_markers = {"ela", "unnav", "unnaru", "cheppu", "cheppandi", "enti", "baagunnara", "bagunnara", "bagundi", "emiti", "chesav", "namaskaram", "meeru", "nenu"}
    if tokens & telugu_markers:
        return "telugu"

    pure_hinglish_markers = {
        "hai", "hain", "kya", "kaise", "kaisa", "kaisi", "ho", "nahi", "nh", "nhi", "aap", "tum",
        "mera", "meri", "mere", "hum", "hume", "yaar", "yrr", "ji", "karo", "kare", "karna",
        "batao", "bata", "bhai", "kaha", "kahan", "bolo", "achha", "achhi", "shona", "babu",
        "kitna", "kitne", "kitni", "milta", "milti", "milte", "hn", "haan", "bhi", "toh",
        "yeh", "woh", "kab", "tab", "sab", "kuch", "kuchh", "dekh", "dekho", "sun", "suno",
        "padh", "padhai", "raha", "rahe", "rahi", "hu", "hoon", "hun", "tha", "thi", "gaya", "gaye",
        "gayi", "aaya", "aaye", "aayi", "chal", "chala", "chalo", "chale", "kaun", "kon", "kyu", "kyun",
        "mein", "apna", "apne", "apni", "baat", "baatein", "sach",
        "sahi", "galat", "lagta", "lagti", "lagte", "raho", "chup", "mat", "pta", "pata",
        "apka", "apki", "apke", "tumhara", "tumhari", "sunao", "kaise"
    }

    english_words = {
        "what", "how", "why", "when", "where", "who", "which", "whose", "whom",
        "is", "are", "am", "was", "were", "be", "been", "being",
        "have", "has", "had", "do", "does", "did", "can", "could", "would", "should", "will", "shall", "may", "might", "must",
        "you", "your", "yours", "yourself", "he", "she", "it", "they", "we", "i", "me", "my", "mine", "us", "our", "to",
        "the", "a", "an", "this", "that", "these", "those",
        "hello", "hi", "hey", "good", "morning", "night", "afternoon", "evening",
        "please", "thanks", "thank", "welcome", "sorry", "excuse",
        "love", "like", "hate", "friend", "girl", "boy", "beautiful", "cute",
        "doing", "going", "talking", "eating", "sleeping", "reading", "working",
        "tell", "know", "think", "feel", "look", "see", "hear", "want", "need",
        "fine", "okay", "yes", "no", "not", "never", "always", "sometimes",
        "today", "tomorrow", "yesterday", "now", "later", "time", "day", "night", "explain", "make"
    }

    hinglish_matches = tokens & pure_hinglish_markers
    eng_matches = tokens & english_words
    if hinglish_matches and len(hinglish_matches) >= len(eng_matches):
        return "hinglish"
    if len(eng_matches) >= 2 or (len(eng_matches) >= 1 and len(tokens) <= 3 and not hinglish_matches):
        return "english"
    if hinglish_matches:
        return "hinglish"

    return "hinglish"


DEVNAGARI_FALLBACKS = [
    "नमस्ते! मैं अंशिका हूँ, चमोली से! आप कैसे हैं? 🌸",
    "अरे वाह! आपसे बात करके अच्छा लगा! और बताओ? 😊",
    "हाँजी, मैं सुन रही हूँ! कहिए ना? 🌸",
    "अच्छा ऐसा क्या? फिर क्या हुआ? 🙈",
]

TELUGU_FALLBACKS = [
    "హాయ్! ఎలా ఉన్నారు? అంతా బాగుందా? 😊🌸",
    "నమస్కారం! చెప్పండి, ఏం చేస్తున్నారు? ✨",
    "హాయ్ అండి! బాగున్నారా? 🌸",
    "అవునా! ఇంకా చెప్పండి? ✨😊",
]

ENGLISH_FALLBACKS = [
    "Haha really? Tell me more! 🌸✨",
    "I'm listening! What's up? ✨",
    "Nice! What are you doing right now? 😊",
    "Haha yeah! What are you up to? 🌸",
    "Oh really? That sounds interesting! 😌",
]

_last_owner_quota_alert_time: float = 0.0


async def notify_owner_api_exhausted(client: Optional[Any] = None) -> None:
    """Notify the bot owner when live AI APIs hit quota limits and offer DB mode toggle."""
    global _last_owner_quota_alert_time
    import time
    now = time.time()
    if now - _last_owner_quota_alert_time < 3600:
        return
    _last_owner_quota_alert_time = now

    owner_id = getattr(config, "OWNER_ID", None)
    if not owner_id:
        return

    try:
        from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        from nexichat.database.chatbot import is_db_fallback_enabled
        from nexichat import nexichat

        bot_client = nexichat if (hasattr(nexichat, "is_connected") and nexichat.is_connected) else client
        if not bot_client:
            return

        db_on = await is_db_fallback_enabled()
        st_text = "🟢 **ENABLED**" if db_on else "🔴 **DISABLED (Strict API-Only)**"

        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🟢 Enable DB Fallback", callback_data="cb_dbmode_enable"),
                InlineKeyboardButton("🔴 Keep API Only", callback_data="cb_dbmode_disable"),
            ]
        ])

        msg = (
            "⚠️ **[AI API ALERT] Quota Limit Reached!**\n\n"
            "Live AI APIs (Groq & Gemini) daily rate limit / token quota par pahunch gayi hain (HTTP 429)!\n\n"
            f"✦ **Current Mode:** {st_text}\n\n"
            "👉 __Kya aap chahte hain ki bot Database Fallback mode se reply kare?__\n"
            "Aap neeche diye gaye buttons ya `/mode` / `/dbmode on` se control kar sakte hain."
        )
        await safe_send_message(bot_client, int(owner_id), msg, reply_markup=btn, silent_errors=True)
    except Exception as e:
        logger.debug(f"Failed to alert owner about API quota: {e}")


def _is_cacheable_qa(query_clean: str) -> bool:
    """Only cache non-personal general Q&A queries so private DM context doesn't pollute global DB."""
    if not query_clean or len(query_clean.split()) < 3:
        return False
    personal_markers = (
        r"\b(mera|meri|mere|my|mine|i|me|main|mai|mujhe|mujhko|apna|apne|apni|kal|aaj|parso|kyu|kyun)\b"
    )
    return not bool(re.search(personal_markers, query_clean, re.IGNORECASE))


async def generate_conversational_response(
    user_text: Optional[str],
    user_name: str = "Friend",
    is_question_mode: bool = False,
    client: Optional[Any] = None,
    user_id: Optional[int] = None,
    bot_id: Optional[Union[int, str]] = None,
) -> str:
    """
    Multi-layer intelligent sweet-girl AI response pipeline:
    1. Multi-turn dialogue context integration (scoped per user and optional bot_id)
    2. Language detection (Hindi, English, Hinglish, Telugu)
    3. Anti-abuse filter -> Polite refusal
    4. Math calculation solver & Dynamic IST festival replies
    5. Core Anshika Knowledge Base (zero-cost fast path for greetings/identity)
    6. Groq / Gemini / NVIDIA / Live Pollinations Waterfall AI
    7. Factual DuckDuckGo/Wiki fallback (in /ask mode) & DB fallback
    """
    if not user_text or not str(user_text).strip():
        return "Haanji boliye, sun rahi hu main! 🌸"

    user_text = str(user_text)
    cleaned = user_text.strip().lower()
    lang = detect_language(user_text)

    if user_id and (not user_name or user_name == "Friend"):
        try:
            from nexichat.database.chatbot import get_user_nickname as db_get_nick
            db_nick = await db_get_nick(user_id, bot_id=bot_id)
            if db_nick:
                user_name = db_nick
            else:
                local_nick = get_user_nickname(user_id, "")
                if local_nick:
                    user_name = local_nick
        except Exception:
            pass

    async def _finalize(reply_str: str) -> str:
        reply_str = clean_modern_girl_reply(
            reply_str,
            max_words=180 if is_question_mode else 25,
            single_line=not is_question_mode,
            apply_emoji_moderation=True,
        ) or "Hii! Aur sunao kya chal raha hai apka?"
        if user_id:
            try:
                await save_dm_message(user_id, "user", user_text, user_name=user_name, bot_id=bot_id)
                await save_dm_message(user_id, "anshika", reply_str, user_name=user_name, bot_id=bot_id)
                await update_vivid_user_memory(user_id, "user", user_text, user_name=user_name, bot_id=bot_id)
                await update_vivid_user_memory(user_id, "anshika", reply_str, bot_id=bot_id)
                append_user_context(user_id, "user", user_text, bot_id=bot_id)
                append_user_context(user_id, "anshika", reply_str, bot_id=bot_id)
            except Exception:
                pass
        return reply_str

    # Multi-turn Context Reset Check
    if user_id and re.search(r"\b(bhool jao|forget everything|reset chat|clear context|clear history|purani baatein bhool jao)\b", cleaned):
        clear_user_context(user_id, bot_id=bot_id)
        await clear_dm_history(user_id, bot_id=bot_id)
        await clear_vivid_user_memory(user_id, bot_id=bot_id)
        if lang == "hindi":
            return "ठीक है जी! मैंने पुरानी सभी बातें भुला दीं! अब एक नई शुरुआत करते हैं!"
        elif lang == "telugu":
            return "సరేనండి! పాత విషయాలన్నీ మర్చిపోయాను! ఇప్పుడు మళ్లీ కొత్తగా మాట్లాడుకుందాం!"
        elif lang == "english":
            return "Sure! I've cleared our previous chat history. Let's start fresh!"
        return "Theek hai ji! Maine purani sabhi baatein bhula di! Ab ek nayi shuruat karte hain!"

    # 1. Anti-abuse check
    if is_abusive(cleaned):
        return get_abuse_refusal()

    # 2. Math calculation (supports ints, decimals, negative numbers)
    math_match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*([\+\-\*\/])\s*(-?\d+(?:\.\d+)?)\s*", cleaned)
    if math_match:
        try:
            n1 = float(math_match.group(1))
            op = math_match.group(2)
            n2 = float(math_match.group(3))
            n1_disp = int(n1) if n1.is_integer() else n1
            n2_disp = int(n2) if n2.is_integer() else n2
            if op == "/" and n2 == 0:
                return await _finalize("Zero se divide nahi kar sakte ji! (`0` se bhag nahi hota) 🙈")
            if op == '+':
                ans = n1 + n2
            elif op == '-':
                ans = n1 - n2
            elif op == '*':
                ans = n1 * n2
            elif op == '/':
                ans = round(n1 / n2, 2)
            if isinstance(ans, float) and ans.is_integer():
                ans = int(ans)
            res = f"Haanji! Maine hisab laga liya: `{n1_disp} {op} {n2_disp} = {ans}` hota hai ji! 🔢✨"
            return await _finalize(res)
        except Exception:
            pass

    # 3. Dynamic IST date / today's festival check
    if re.search(r"\b(aaj\s+kya\s+hai|aaj\s+konsa\s+din|aaj\s+konsa\s+festival|aaj\s+konsa\s+tyohar|aaj\s+kya\s+h|today\s+which\s+festival|kya\s+hai\s+aaj)\b", cleaned):
        return await _finalize(_get_today_festival_reply())

    # 4. Userbot / ID Clone check: Real girl persona, NEVER reveal owner/bot identity!
    is_userbot = bool(
        client and hasattr(client, "me") and client.me
        and isinstance(getattr(client.me, "is_bot", None), bool) and not client.me.is_bot
    )
    if is_userbot:
        if re.search(r"\b(owner|creator|boss|admin|kisne banaya|who made you|developer)\b", cleaned):
            userbot_owner_replies = [
                "Arey mera koi owner nahi hai ji, main ek normal ladki hu! Hehe ap batao?",
                "Haha mera koi boss ya owner nahi hai ji, bas apni marzi se chalti hu! 🌸",
                "Mera koi malik nahi hai ji, main toh independent ladki hoon! Ap sunao? 😊",
            ]
            return await _finalize(random.choice(userbot_owner_replies))

        if re.search(r"\b(who are you|kaun ho|tum kaun ho|tera naam|apna naam|identity|what is your name)\b", cleaned):
            userbot_id_replies = [
                "Mera naam Anshika hai! Main Chamoli se hoon, apka kya naam hai? 😊🌸",
                "Hii! Main Anshika hoon, Uttarakhand se! Ap batao kaise ho? ✨",
                "Anshika bolte hain mujhe! Class 12 student hoon, ap kahan se ho? 🏔️😊",
            ]
            return await _finalize(random.choice(userbot_id_replies))

        if re.search(r"\b(insta|instagram|snap|snapchat|social\s*media)\b", cleaned):
            userbot_social_replies = [
                "Hehe main abhi insta ya snap nahi deti, pehle ache dost toh bano! 🙈🌸",
                "Social media thoda private rakhti hoon ji, yahi Telegram pe baat karo na! ✨",
            ]
            return await _finalize(random.choice(userbot_social_replies))

    # 5. Fast local Knowledge Base match for simple greetings/identity (saves API quota & latency)
    if not is_question_mode and len(cleaned.split()) <= 8:
        for pattern, responses in GIRL_KNOWLEDGE_BASE:
            if re.search(pattern, cleaned, re.IGNORECASE):
                reply = random.choice(responses)
                return await _finalize(reply.format(user=user_name))

    # 6. Fetch vivid memory context & persistent DM dialogue history
    vivid_context = await format_vivid_user_context(user_id, user_name, bot_id=bot_id) if user_id else ""
    user_context = await get_dm_history(user_id, limit=12, bot_id=bot_id) if user_id else []

    mode = await get_chatbot_mode()

    # If owner enabled 'database' mode: strictly bypass external APIs and reply from DB immediately!
    if mode == "database":
        await track_db_fallback_call()
        cached_answer = await get_qa_answer(cleaned)
        if cached_answer and not is_toxic_or_canned_reply(cached_answer):
            return await _finalize(cached_answer)

        try:
            learned = await get_chat_reply(cleaned)
            if learned and learned.get("content"):
                c = learned.get("content", "").strip()
                if c and not is_abusive(c) and not is_toxic_or_canned_reply(c):
                    return await _finalize(c)
        except Exception:
            pass

    # If mode is 'auto' or 'api', query live external APIs with SMART DYNAMIC QUOTA ROUTING
    rate_limit_tracker = {"hit": False}
    if mode != "database":
        try:
            stats = await get_api_usage_stats()
            groq_left = stats.get("groq_left_pct", 0.0)
            gemini_left = stats.get("gemini_left_pct", 0.0)
        except Exception:
            groq_left, gemini_left = 50.0, 50.0

        groq_keys = getattr(config, "GROQ_API_KEYS", []) or ([getattr(config, "GROQ_API_KEY", "")] if getattr(config, "GROQ_API_KEY", None) else [])
        gemini_keys = getattr(config, "GEMINI_API_KEYS", []) or ([getattr(config, "GEMINI_API_KEY", "")] if getattr(config, "GEMINI_API_KEY", None) else [])
        has_groq = any(bool(k) for k in groq_keys)
        has_gemini = any(bool(k) for k in gemini_keys)

        groq_avail = has_groq and any(k and not is_key_cooling_down(k) for k in groq_keys)
        gemini_avail = has_gemini and any(k and not is_key_cooling_down(k) for k in gemini_keys)

        if gemini_avail and (not groq_avail or gemini_left >= groq_left):
            smart_order = ["gemini", "groq"]
        elif groq_avail:
            smart_order = ["groq", "gemini"]
        else:
            smart_order = ["gemini", "groq"]

        for prov in smart_order:
            if prov == "gemini" and has_gemini:
                gemini_resp = await query_gemini_api(
                    user_text, user_name=user_name, context_history=user_context,
                    vivid_context=vivid_context, client=client,
                    is_question_mode=is_question_mode, rate_limit_tracker=rate_limit_tracker
                )
                if gemini_resp:
                    await track_api_call("gemini", success=True, client=client)
                    if is_question_mode and _is_cacheable_qa(cleaned):
                        await save_qa_pair(cleaned, gemini_resp, client=client)
                    return await _finalize(gemini_resp)
            elif prov == "groq" and has_groq:
                groq_resp = await query_groq_api(
                    user_text, user_name=user_name, context_history=user_context,
                    vivid_context=vivid_context, client=client,
                    is_question_mode=is_question_mode, rate_limit_tracker=rate_limit_tracker
                )
                if groq_resp:
                    await track_api_call("groq", success=True, client=client)
                    if is_question_mode and _is_cacheable_qa(cleaned):
                        await save_qa_pair(cleaned, groq_resp, client=client)
                    return await _finalize(groq_resp)

        # NVIDIA NIM AI
        if getattr(config, "NVIDIA_API_KEY", None):
            nvidia_resp = await query_nvidia_api(
                user_text, user_name=user_name, context_history=user_context,
                vivid_context=vivid_context, client=client,
                is_question_mode=is_question_mode, rate_limit_tracker=rate_limit_tracker
            )
            if nvidia_resp:
                await track_api_call("nvidia", success=True, client=client)
                if is_question_mode and _is_cacheable_qa(cleaned):
                    await save_qa_pair(cleaned, nvidia_resp, client=client)
                return await _finalize(nvidia_resp)

        # High-Speed Free AI Waterfall (Pollinations)
        fast_ai_resp = await query_multi_provider_ai(
            user_text, user_name, is_question=is_question_mode,
            context_history=user_context, vivid_context=vivid_context
        )
        if fast_ai_resp:
            await track_api_call("waterfall_free", success=True, client=client)
            if is_question_mode and _is_cacheable_qa(cleaned):
                await save_qa_pair(cleaned, fast_ai_resp, client=client)
            return await _finalize(fast_ai_resp)

    # =========================================================================
    # 7. AUTOMATIC DATABASE FALLBACK (IN AUTO MODE)
    # =========================================================================
    if mode == "auto":
        if rate_limit_tracker["hit"]:
            track_task(notify_owner_api_switch(
                "All Live AI APIs (Groq/Gemini/NVIDIA)",
                "Telegram Cloud & MongoDB Database",
                reason="All AI API Quotas Exhausted (HTTP 429)",
                client=client
            ), name="all_api_exhausted_alert")
        await track_db_fallback_call()

        cached_answer = await get_qa_answer(cleaned)
        if cached_answer and not is_toxic_or_canned_reply(cached_answer):
            return await _finalize(cached_answer)

        try:
            learned = await get_chat_reply(cleaned)
            if learned and learned.get("content"):
                c = learned.get("content", "").strip()
                if c and not is_abusive(c) and not is_toxic_or_canned_reply(c):
                    return await _finalize(c)
        except Exception:
            pass

    # Factual fallback for explicit /ask questions if AI APIs & cache missed
    if is_question_mode and mode != "database":
        try:
            ddg = await fetch_ddg_instant(user_text)
            if ddg:
                return await _finalize(ddg)
            wiki = await fetch_wiki_summary(user_text, user_name=user_name)
            if wiki:
                return await _finalize(wiki)
            lite = await search_duckduckgo_lite(user_text)
            if lite and not is_abusive(lite):
                return await _finalize(lite)
        except Exception:
            pass

    # 8. Core greetings / Identity knowledge base fallback (also covers question mode)
    for pattern, responses in GIRL_KNOWLEDGE_BASE:
        if re.search(pattern, cleaned, re.IGNORECASE):
            reply = random.choice(responses)
            return await _finalize(reply.format(user=user_name))

    # 9. Sentiment & Mood Detection
    sad_match = re.search(r"\b(sad|udaas|mood\s+kharab|rona\s+aa\s+raha|dil\s+toot|breakup|akelapan|depressed|koi\s+nahi\s+hai)\b", cleaned)
    if sad_match:
        sad_replies = [
            f"Arey {user_name}! Aise udaas mat ho na, sab theek ho jayega 🌸",
            f"Aww {user_name}, dil chhota mat karo! Baat karo mere sath ✨",
            f"Udaas mat ho {user_name}! Mai hu na baat karne ke liye 🙈",
        ]
        return await _finalize(random.choice(sad_replies))

    happy_match = re.search(r"\b(pass\s+ho\s+gaya|party|khush\s+hoon|celebration|jeet\s+gaya|mazedar|good\s+news)\b", cleaned)
    if happy_match:
        happy_replies = [
            f"Yayyy! Bohot badhai ho {user_name}! Party kab de rahe ho? 🎉",
            f"Waah! Kya baat hai {user_name}! Hamesha aise hi khush raho 🌸",
        ]
        return await _finalize(random.choice(happy_replies))

    # 6.5 Language-adaptive fallback sweet girl conversation
    if lang == "hindi":
        fallback_res = random.choice(DEVNAGARI_FALLBACKS)
    elif lang == "telugu":
        fallback_res = random.choice(TELUGU_FALLBACKS)
    elif lang == "english":
        fallback_res = random.choice(ENGLISH_FALLBACKS)
    else:
        fallback_res = random.choice(GIRL_FALLBACK_REPLIES)

    return await _finalize(fallback_res)

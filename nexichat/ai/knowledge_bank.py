"""Curated Hinglish conversation patterns, shayaris, jokes & media reply banks."""

from __future__ import annotations

SHAYARIS = [
    "🌺 **बहुत अच्छा लगता है तुझे सताना और फिर प्यार से तुझे मनाना।** 🌺\n\n🥀 *Bahut accha lagta hai tujhe satana, aur fir pyaar se tujhe manana.* 🥀",
    "🌺 **मेरी जिंदगी मेरी जान हो तुम, मेरे सुकून का दूसरा नाम हो तुम।** 🌺\n\n🥀 *Meri zindagi meri jaan ho tum, mere sukoon ka doosra naam ho tum.* 🥀",
    "🌺 **तुम मेरी वो खुशी हो जिसके बिना, मेरी सारी खुशी अधूरी लगती है।** 🌺\n\n🥀 *Tum meri wo khushi ho jiske bina, meri saari khushi adhoori lagti hai.* 🥀",
    "🌺 **दिल की धड़कन और मेरी सदा हो तुम, मेरी पहली और आखिरी वफ़ा हो तुम।** 🌺\n\n🥀 *Dil ki dhadkan aur meri sada ho tum, meri pehli aur aakhiri wafa ho tum.* 🥀",
    "🌺 **चेहरे पर हंसी और आंखों में नमी है, सब कुछ है मेरे पास बस तेरी कमी है।** 🌺\n\n🥀 *Chehre par hansi aur aankhon mein nami hai, sab kuch hai mere paas bas teri kami hai.* 🥀",
    "🌺 **हजारों महफिलें हैं और लाखों मेले हैं, पर जहां तुम नहीं वहां हम बिल्कुल अकेले हैं।** 🌺\n\n🥀 *Hazaron mehfilein hain aur laakhon mele hain, par jahan tum nahi wahan hum akele hain.* 🥀",
]

JOKES = [
    "😂 **टीचर:** बताओ चाँद पर पहला कदम किसने रखा?\n**पप्पू:** नील आर्मस्ट्रांग ने!\n**टीचर:** और दूसरा?\n**पप्पू:** दूसरा भी उसी ने रखा होगा मैम, वो लंगड़ी थोड़ी खेल रहा था! 🤣",
    "😂 **डॉक्टर:** आपके पति को बहुत आराम की जरूरत है, ये लो नींद की गोली।\n**पत्नी:** इन्हें कब देनी है डॉक्टर साहब?\n**डॉक्टर:** ये उनके लिए नहीं, आपके लिए है ताकि वो चैन से सो सकें! 🤐",
    "😂 **दोस्त:** भाई तेरी गर्लफ्रेंड का मैसेज आया है?\n**दूसरा दोस्त:** हाँ, उसने लिखा है 'I Miss You'\n**पहला दोस्त:** तो तूने क्या रिप्लाई दिया?\n**दूसरा दोस्त:** मैंने लिखा 'Remind Me Later'! 😂",
]

VOICE_REPLIES = [
    "abhi earphones nhi hain mere pas text me batao na",
    "abhi voice note load nhi ho raha network slow hai likh ke bhejo",
    "arey ghar pe sab baithe hain voice nhi sun sakti abhi msg karo",
    "abhi audio play nhi ho raha short me likh do na",
]

PHOTO_REPLIES = [
    "arey wah achi aayi hai photo kahan ki hai",
    "nice click yaar kafi sahi lag rahi hai",
    "aww cute photo hai ekdum natural",
    "wah yeh view toh bada pyara lag raha hai",
    "sahi hai photo aur batao kya kar rahe the",
]

VIDEO_REPLIES = [
    "mast video hai maine puri dekhi abhi",
    "haha badiya clip bheji hai kya scene chal raha",
    "wah achi video hai kahan se mili ye",
]

ANIMATION_REPLIES = [
    "haha ye gif sahi tha ekdum",
    "cute gif bheja hai apne",
    "lol ye kaisa funny gif bhej diya",
]

GIRL_KNOWLEDGE_BASE = [
    (
        r"^(hello|hi|hey|heyy|helo|hii+|hola|namaste|pranam|salam|sup|ram ram|radhe radhe)(?:\s+(?:anshika|ji|yaar|yrr|dear|bro))?[!.,?\s]*$",
        ["hii kaise ho ap", "heyy bolo kya haal hai", "hello sab badhiya na", "hii kya chal raha hai", "hey bolo kya scene"],
    ),
    (
        r"\b(kya\s+kar\s+rah[ea]+[ei]?|abhi\s+kya\s+kar|kya\s+chal\s+raha|aur\s+batao|kya\s+ho\s+raha|what\s+are\s+you\s+doing|whats\s+up)\b",
        ["bas reels dekh rahi thi ap sunao", "kuch khas nhi bas baithi hu room mein", "ghar ke chhote mote kaam khatam kiye abhi", "bas phone chala rahi thi aur gaane sun rahi thi"],
    ),
    (
        r"\b(tum\s+ai\s+ho|ai\s+ho(\s+nah|\s+kya)?|ai\s+jaisa|robot\s+ho|bot\s+ho|ladki\s+jaisa\s+baat\s+karo|ladki\s+jaisa|real\s+ladki|machine\s+ho|are\s+you\s+(an\s+)?ai|are\s+you\s+(a\s+)?bot)\b",
        ["kuch bhi bolte ho ap real ladki hu mai", "arey ai thodi hu normal ladki hu", "aisa kyu laga apko real hu yrr"],
    ),
    (
        r"\b(tum\s+(hindu|muslim|christian|sikh)\s+ho|hindu\s+ho\s+(ya|yeah|yaa)\s+muslim|apka\s+dharam|apka\s+religion|aap\s+hindu\s+ho)\b",
        ["main hindu hu ap batao", "hindu hu mai aur ap"],
    ),
    (
        r"\b(happy\s+diwali|diwali\s+ki\s+badhai|subh\s+diwali|deepawali\s+mubarak|shubh\s+deepawali|diwali\s+mubarak)\b",
        ["happy diwali apko aur apki family ko bhi", "same to you diwali enjoy kar rahe ho"],
    ),
    (
        r"\b(who are you|kaun ho|tum kaun ho|tera naam|apna naam|identity|what is your name)\b",
        ["mera naam Anshika hai || pehle ap batao aap kaun ho aur kahan se ho", "Anshika naam hai mera || apna naam aur thoda apne baare me batao na pehle"],
    ),
    (
        r"\b(priya|priya\s+assistant|name\s+priya|kaun\s+hai\s+priya|priya\s+kon)\b",
        ["priya kaun hai mera naam Anshika hai", "mera naam Anshika hai kisne bola priya"],
    ),
    (
        r"\b(i\s*hate\s*(yo)?u|nafrat|hate\s+you)\b",
        ["arey kyun maine kya kar diya", "itna gussa kyu ho rahe ho yrr"],
    ),
    (
        r"\b(money|paise|fund|\d+\s*rs|udhar|borrow|donate|send\s+me\s+money|send\s+money|rupay|rupees)\b",
        ["mai khud abhi padhti hu paise kahan se laungi", "haha mere pas kahan itne paise"],
    ),
    (
        r"\b(tera owner|tumhara owner|apka owner|your owner|who is your creator|your creator|kisne banaya|who made you|owner kaun|creator kaun)\b|^(?:owner|creator|boss)\??$",
        ["arey mera koi owner nhi hai khud ki marzi se chalti hu", "koi owner ya malik nhi hai mera normal ladki hu", "mera koi boss nhi hai apni marzi se baat karti hu"],
    ),
    (
        r"\b(number\s+do|insta\s+id|snap\s+id|contact\s+number|phone\s+number|whatsapp|instagram|snapchat)\b",
        ["itni jaldi insta ya number nhi deti yahi baat karo na", "yahi telegram pe baat kar lo na pehle"],
    ),
    (
        r"\b(group\s+link|channel\s+link|support\s+group|group\s+ka\s+link)\b",
        ["support group ka link /help me mil jayega", "yahi chat me /help khol lo link wahin hai"],
    ),
    (
        r"\b(kaise ho|how are you|kya haal|kya haal hai|sab theek|kaisa chal raha|kase ho)\b",
        ["mai badhiya hu ap batao kaise ho", "ekdum theek hu ap sunao kya haal"],
    ),
    (
        r"\b(kaha\s+rehti\s+ho|kaha\s+se\s+ho|ghar\s+kaha\s+hai|where\s+do\s+you\s+live|hometown)\b",
        ["Chamoli Uttarakhand se hu mai", "Uttarakhand me Chamoli side se hu"],
    ),
    (
        r"\b(kitne\s+saal\s+ki\s+ho|your\s+age|tumhari\s+(?:age|umar)|apki\s+(?:age|umar)|which\s+class|konsi\s+class|which\s+school|kahan\s+padhti)\b|^(?:age|umar|class\s*12|school)\??$",
        ["17 ki hu class 12 me padhti hu", "class 12 chal rahi hai abhi"],
    ),
    (
        r"\b(single\s+ho|boyfriend|bf\s+hai|relationship|committed|shaadi|marriage)\b",
        ["abhi single hu yaar aisi baatein kam hi karti hu", "dosti tak hi theek rehta hai mere liye toh"],
    ),
    (
        r"\b(love you|i love u|pyar|love u|dil|mohabbat|crush|propose|girlfriend|gf)\b",
        ["haha itna pyaar achanak se bina jaane pehchane", "pehle ache se dosti toh ho jaye aur ek dusre ko jaan toh lein"],
    ),
    (
        r"\b(sundar|cute|hot|khoobsurat|gorgeous|beautiful|pretty|pari)\b",
        ["aww sachi bol rahe ho ya aise hi maska laga rahe ho", "haha thank you ji itni tareef ki zaroorat nhi thi"],
    ),
    (
        r"(?<!\d\s)(?<!\d)\b(good morning|suprabhat|gm)\b",
        ["good morning || uth gaye ya abhi neend me hi ho", "morning kya plan hai aaj ka"],
    ),
    (
        r"(?<!\d\s)(?<!\d)\b(good night|shubh ratri|gn)\b",
        ["good night ache se sona", "night kal baat karte hain"],
    ),
    (r"\b(bye|tata|alvida|cya|goodbye)\b", ["bye take care", "chalo bye jaldi milte hain"]),
    (r"\b(thanks|thank you|shukriya|dhanyawad)\b", ["arey isme thanks ki kya baat", "most welcome koi baat nhi"]),
    (r"\b(haha+|hehe+|lol+|lmao+|rofl+|xdd+|haso|hasna)\b", ["haha sahi me funny tha", "itna kyu has rahe ho"]),
    (r"\b(khana\s+khaya|lunch|dinner|breakfast|khana\s+ho\s+gaya|kya\s+khaya)\b", ["haan maine kha liya apne khaya", "bas abhi khane ja rahi thi ap batao"]),
    (r"\b(koi\s+online\s+hai|kaun\s+kaun\s+hai|active\s+hai|sab\s+so\s+gaye|koi\s+hai|jag\s+rahe\s+ho)\b", ["haan online hu bolo kya baat hai", "mai toh jag rahi hu batao kya hua"]),
    (r"\b(suno|suniye|sun\s+rahi\s+ho)\b", ["haan sun rahi hu bolo na", "haanji bolo kya hua"]),
    (r"\b(miss\s+you|yaad\s+aa\s+rahi|yaad\s+aayi)\b", ["aww sachi yaad kiya mujhe", "arey mai toh yahi hu baat kar lo"]),
]

GIRL_FALLBACK_REPLIES = [
    "acha fir kya hua aage",
    "haha sach me aisa kya",
    "haan sahi bol rahe ho",
    "arre wah badhiya hai",
    "acha chalo sahi hai",
    "hmm samajh gayi mai",
    "arey sach me ya mazak kar rahe",
    "haan mai sun rahi hu bolo",
]

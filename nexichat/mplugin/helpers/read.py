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
  Ye file bot ke sare texts, help menus, messages aur templates ko
  aesthetic Small Caps font aur clean borderless layout me provide karti hai.
================================================================================
"""

from config import OWNER_USERNAME, SUPPORT_GRP, UPDATE_CHNL
from nexichat import nexichat
from nexichat.core.tg_compat import clean_handle

_OWNER_HANDLE = clean_handle(OWNER_USERNAME, "Villanns")
_SUPPORT_HANDLE = clean_handle(SUPPORT_GRP, "amrit_feel")
_UPDATE_HANDLE = clean_handle(UPDATE_CHNL, "privatethink")

bot_name = getattr(nexichat, "name", "VIP REACTION BOT")
bot_username = getattr(nexichat, "username", "anishikabot")

START = """🌸 **ᴀɴsʜɪᴋᴀ ᴀɪ ᴄʜᴀᴛʙᴏᴛ**
ᴠ2.0

ʜᴇʏ {} 👋

ɪ ᴀᴍ ᴀɴsʜɪᴋᴀ, ᴀ ʜɪɢʜ-ᴘᴇʀғᴏʀᴍᴀɴᴄᴇ ᴀɪ ᴄʜᴀᴛʙᴏᴛ ᴅᴇsɪɢɴᴇᴅ ᴛᴏ ᴄʜᴀᴛ, ʀᴇᴀᴄᴛ ᴀɴᴅ ᴇɴᴛᴇʀᴛᴀɪɴ ʏᴏᴜʀ ɢʀᴏᴜᴘs:

• 🌸 **sᴡᴇᴇᴛ ɪɴᴅɪᴀɴ ɢɪʀʟ ᴄʜᴀᴛ** (ᴛᴇxᴛ, sᴛɪᴄᴋᴇʀs, ᴍᴇᴅɪᴀ)
• ⚡ **ᴀᴜᴛᴏ-ʀᴇᴀᴄᴛɪᴏɴs** (ɢʀᴏᴜᴘs & ᴄʜᴀɴɴᴇʟs)
• 🧠 **ᴘᴇʀsɪsᴛᴇɴᴛ ᴅᴍ ᴍᴇᴍᴏʀʏ ʀᴇᴄᴀʟʟ**
• 🎮 **ғᴜɴ ɢᴀᴍᴇs, ʟᴏᴠᴇ ᴛᴇsᴛs & sʜᴀʏᴀʀɪs**
• 👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns)

✦ **ᴛᴏᴛᴀʟ ᴜsᴇʀs:** `{}`
✦ **ᴛᴏᴛᴀʟ ᴄʜᴀᴛs:** `{}`
✦ **ᴜᴘᴛɪᴍᴇ:** `{}`

ᴊᴜsᴛ ᴀᴅᴅ ᴍᴇ ᴛᴏ ʏᴏᴜʀ ɢʀᴏᴜᴘ ᴀɴᴅ ɢʀᴀɴᴛ ᴀᴅᴍɪɴ ᴘᴇʀᴍɪssɪᴏɴs!"""

HELP_READ = f"""🌸 **ʜᴇʟᴘ & ᴄᴏᴍᴍᴀɴᴅs**
ᴠ2.0

ᴄʟɪᴄᴋ ᴏɴ ᴛʜᴇ ʙᴜᴛᴛᴏɴs ʙᴇʟᴏᴡ ᴛᴏ ᴇxᴘʟᴏʀᴇ ᴀʟʟ ғᴇᴀᴛᴜʀᴇs:

• ⚡ **ʀᴇᴀᴄᴛɪᴏɴs:** ᴀᴜᴛᴏ ᴇᴍᴏᴊɪ ʀᴇᴀᴄᴛs
• 🌸 **ᴀɪ ᴄʜᴀᴛʙᴏᴛ:** sᴡᴇᴇᴛ ɢɪʀʟ ᴄʜᴀᴛ
• 🎮 **ɢᴀᴍᴇs:** ғᴜɴ & ʟᴏᴠᴇ ᴛᴇsᴛs
• 👥 **ɢʀᴏᴜᴘ:** ᴡᴇʟᴄᴏᴍᴇ & ᴛᴀɢᴀʟʟ
• 🛠️ **ᴛᴏᴏʟs:** ᴘɪɴɢ, sᴛᴀᴛs & ᴄʟᴏɴᴇ
• 👑 **ᴏᴡɴᴇʀ:** ᴄᴏɴᴛʀᴏʟ & ᴅʙ sᴡɪᴛᴄʜ

💡 **ᴄᴏᴍᴍᴀɴᴅ ᴘʀᴇғɪx:** ᴀʟʟ ᴄᴏᴍᴍᴀɴᴅs ᴜsᴇ `/`"""

TOOLS_DATA_READ = f"""⚙️ **ᴜᴛɪʟɪᴛʏ ᴛᴏᴏʟs**

• `/start` - ᴡᴇʟᴄᴏᴍᴇ ᴍᴇssᴀɢᴇ & ᴍᴇɴᴜ
• `/help` - ғᴜʟʟ ʜᴇʟᴘ ɢᴜɪᴅᴇ
• `/ping` - ᴄʜᴇᴄᴋ ʙᴏᴛ ʟᴀᴛᴇɴᴄʏ
• `/speedtest` - sᴇʀᴠᴇʀ sᴘᴇᴇᴅ ᴛᴇsᴛ
• `/id` - ɢᴇᴛ ᴜsᴇʀ, ᴄʜᴀᴛ & ᴍᴇssᴀɢᴇ ɪᴅ
• `/stats` - ᴠɪᴇᴡ sᴇʀᴠᴇᴅ ᴜsᴇʀs & ᴄʜᴀᴛs
• `/link &lt;chat_id&gt;` - ɢᴇᴛ ɪɴᴠɪᴛᴇ ʟɪɴᴋ
• `/storage` - sᴇʀᴠᴇʀ ᴅɪsᴋ & ʀᴀᴍ ʜᴇᴀʟᴛʜ 💾
• `/panel` - ᴍᴀsᴛᴇʀ ʟɪᴠᴇ ᴄᴏɴᴛʀᴏʟ ᴘᴀɴᴇʟ 🎛️
• `/dbstats` - ʀᴀᴍ, sǫʟɪᴛᴇ & ᴛɢ-ᴅʙ sᴛᴀᴛs 🧠
• `/inspect &lt;id&gt;` / `/teach` - 14ᴅ ᴍᴇᴍᴏʀʏ & ᴛʀᴀɪɴᴇʀ 🔍
• `/syncdb` / `/cleandb` - ᴅʙ sʏɴᴄ & ǫᴜᴀʟɪᴛʏ ᴄʟᴇᴀɴ 🔄
• `/exportdb` - ᴅᴏᴡɴʟᴏᴀᴅ ᴅʙ ʙᴀᴄᴋᴜᴘ 📁
• `/broadcast` - ɢʟᴏʙᴀʟ ʙʀᴏᴀᴅᴄᴀsᴛ (ᴏᴡɴᴇʀ)

📡 **ᴅᴇᴠᴇʟᴏᴘᴇʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{_OWNER_HANDLE}) 💞"""

CHATBOT_READ = f"""⚡ **ᴀᴜᴛᴏ ʀᴇᴀᴄᴛɪᴏɴs**

ʜɪɢʜ-sᴘᴇᴇᴅ ᴀᴜᴛᴏ-ʀᴇᴀᴄᴛɪᴏɴ sʏsᴛᴇᴍ ɪɴ ɢʀᴏᴜᴘs, ᴄʜᴀɴɴᴇʟs ᴀɴᴅ ᴘʀɪᴠᴀᴛᴇ ᴄʜᴀᴛs!

• `/reactions` - ᴠɪᴇᴡ ᴄᴜʀʀᴇɴᴛ sᴇᴛᴛɪɴɢs
• `/reactions on` - ᴛᴜʀɴ ʀᴇᴀᴄᴛɪᴏɴs ᴏɴ
• `/reactions off` - ᴛᴜʀɴ ʀᴇᴀᴄᴛɪᴏɴs ᴏғғ
• `/setreactions 👍 ❤️ 🔥` - sᴇᴛ ᴄᴜsᴛᴏᴍ ʀᴇᴀᴄᴛɪᴏɴs
• `/resetreactions` - ʀᴇsᴇᴛ ᴛᴏ ᴅᴇғᴀᴜʟᴛ
• `/clone &lt;token&gt;` - ᴄʟᴏɴᴇ ʏᴏᴜʀ ᴏᴡɴ ʙᴏᴛ
• `/cloned` - ʟɪsᴛ ᴀʟʟ ᴄʟᴏɴᴇᴅ ʙᴏᴛs
• `/delclone &lt;token&gt;` - ᴅᴇʟᴇᴛᴇ ʙᴏᴛ ᴄʟᴏɴᴇ
• `/idclone &lt;session&gt;` - ᴄʟᴏɴᴇ ʏᴏᴜʀ ɪᴅ
• `/idclones` - ʟɪsᴛ ᴀʟʟ ɪᴅ ᴄʟᴏɴᴇs
• `/delidclone` - ᴅᴇʟᴇᴛᴇ ʏᴏᴜʀ ɪᴅ ᴄʟᴏɴᴇ

📡 **ᴅᴇᴠᴇʟᴏᴘᴇʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{_OWNER_HANDLE}) 💞"""

AI_CHATBOT_READ = f"""🌸 **ᴀɪ ɢɪʀʟ ᴄʜᴀᴛ & ᴍᴇᴍᴏʀʏ**

ᴍᴇᴇᴛ ᴀɴsʜɪᴋᴀ, ʏᴏᴜʀ sᴡᴇᴇᴛ ᴄᴏᴍᴘᴀɴɪᴏɴ!
ᴍᴀɪɴ ᴇᴋ ʀᴇᴀʟ sᴄʜᴏᴏʟ ɢɪʀʟ (ᴀɴsʜɪᴋᴀ) ᴋɪ ᴛᴀʀᴀʜ ᴄʜᴀᴛ ᴋᴀʀᴛɪ ʜᴏᴏɴ, ᴛᴇxᴛ, sᴛɪᴄᴋᴇʀs, ᴘʜᴏᴛᴏs ᴀᴜʀ ᴠɪᴅᴇᴏs ᴋᴀ ɴᴀᴛᴜʀᴀʟ ʜɪɴɢʟɪsʜ ᴍᴇɪɴ ʀᴇᴘʟʏ ᴋᴀʀᴛɪ ʜᴏᴏɴ!

• `/chatbot` - ᴏᴘᴇɴ ᴛᴏɢɢʟᴇ ᴍᴇɴᴜ
• `/chatbot on` - ᴇɴᴀʙʟᴇ ɪɴ ᴄʜᴀᴛ
• `/chatbot off` - ᴅɪsᴀʙʟᴇ ɪɴ ᴄʜᴀᴛ
• `/ask &lt;query&gt;` - ᴀsᴋ ᴀɴʏᴛʜɪɴɢ
• `/love &lt;name1&gt; &lt;name2&gt;` - ʟᴏᴠᴇ ᴄᴀʟᴄᴜʟᴀᴛᴏʀ %
• `/shayri` - sᴡᴇᴇᴛ ʜɪɴᴅɪ sʜᴀʏᴀʀɪ
• `/joke` - ғᴜɴɴʏ ᴊᴏᴋᴇs
• `/draw &lt;prompt&gt;` - ᴀɪ ɪᴍᴀɢᴇ ɢᴇɴᴇʀᴀᴛᴏʀ 🎨
• `/setname &lt;nick&gt;` - sᴇᴛ ʏᴏᴜʀ ɴɪᴄᴋɴᴀᴍᴇ
• `/forget` - ʀᴇsᴇᴛ ʏᴏᴜʀ ᴏᴡɴ ᴅᴍ ᴍᴇᴍᴏʀʏ 🧹
• `/mode` / `/dbmode` - ᴀᴘɪ / ᴅᴀᴛᴀʙᴀsᴇ sᴡɪᴛᴄʜ (ᴏᴡɴᴇʀ) 🗄️
• `/api` - ʟɪᴠᴇ ᴀɪ ǫᴜᴏᴛᴀ ᴅᴀsʜʙᴏᴀʀᴅ 📊

💡 **ᴅᴍ ᴍᴇᴍᴏʀʏ:** ᴍᴀɪɴ ᴀᴀᴘᴋɪ ᴘᴜʀᴀɴɪ sᴀʙʜɪ ʙᴀᴀᴛᴇɪɴ ʏᴀᴀᴅ ʀᴀᴋʜᴛɪ ʜᴏᴏɴ! 🥰
📡 **ᴅᴇᴠᴇʟᴏᴘᴇʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{_OWNER_HANDLE}) 💞"""

SOURCE_READ = f"""🌟 **ᴘʀᴏᴊᴇᴄᴛ & ᴄᴏᴘʏʀɪɢʜᴛ**

• **ᴘʀᴏᴊᴇᴄᴛ:** ᴠɪᴘ ʀᴇᴀᴄᴛɪᴏɴ & ᴀɴsʜɪᴋᴀ ᴄʜᴀᴛʙᴏᴛ
• **ᴄᴏᴘʏʀɪɢʜᴛ:** © 2026 [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{_OWNER_HANDLE}). ᴀʟʟ ʀɪɢʜᴛs ʀᴇsᴇʀᴠᴇᴅ.
• **ʀᴇᴘᴏ:** [ANSHIKA-CHATBOT](https://github.com/amritraj78/chatbot)
• **sᴜᴘᴘᴏʀᴛ:** [ᴀᴍʀɪᴛ ғᴇᴇʟ](https://t.me/{_SUPPORT_HANDLE})
• **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{_OWNER_HANDLE})
• **ʟɪᴄᴇɴsᴇ:** ᴘʀᴏᴘʀɪᴇᴛᴀʀʏ (ᴄᴏᴘʏʀɪɢʜᴛ ᴘʀᴏᴛᴇᴄᴛᴇᴅ)"""

ADMIN_READ = f"""👑 **ᴏᴡɴᴇʀ & ᴀᴅᴍɪɴ**

• `/gcast &lt;msg&gt;` - ɢʟᴏʙᴀʟ ʙʀᴏᴀᴅᴄᴀsᴛ
• `/stats` - sᴇʀᴠᴇᴅ ᴜsᴇʀs & ᴄʜᴀᴛs
• `/storage` - sᴇʀᴠᴇʀ ᴅɪsᴋ & ʀᴀᴍ ʜᴇᴀʟᴛʜ 💾
• `/panel` - ᴍᴀsᴛᴇʀ ʟɪᴠᴇ ᴄᴏɴᴛʀᴏʟ ᴘᴀɴᴇʟ 🎛️
• `/dbstats` - ʀᴀᴍ, sǫʟɪᴛᴇ & ᴛɢ-ᴅʙ sᴛᴀᴛs 🧠
• `/inspect &lt;id&gt;` / `/teach` - 14ᴅ ᴍᴇᴍᴏʀʏ & ᴛʀᴀɪɴᴇʀ 🔍
• `/syncdb` / `/cleandb` - ᴅʙ sʏɴᴄ & ǫᴜᴀʟɪᴛʏ ᴄʟᴇᴀɴ 🔄
• `/exportdb` - ᴅᴏᴡɴʟᴏᴀᴅ ᴅʙ ʙᴀᴄᴋᴜᴘ 📁
• `/ping` - ᴄʜᴇᴄᴋ ʙᴏᴛ ʟᴀᴛᴇɴᴄʏ
• `/speedtest` - sᴇʀᴠᴇʀ sᴘᴇᴇᴅ ᴛᴇsᴛ
• `/id` - ɢᴇᴛ ᴜsᴇʀ, ᴄʜᴀᴛ & ᴍsɢ ɪᴅ
• `/clone &lt;token&gt;` - ᴍᴀᴋᴇ ᴄʟᴏɴᴇ ʙᴏᴛ
• `/cloned` - ʟɪsᴛ ᴀʟʟ ᴄʟᴏɴᴇ ʙᴏᴛs
• `/delclone` - ᴅᴇʟᴇᴛᴇ ᴄʟᴏɴᴇ ʙᴏᴛ
• `/idclone &lt;session&gt;` - ᴍᴀᴋᴇ ɪᴅ ᴄʟᴏɴᴇ
• `/idclones` - ʟɪsᴛ ᴀʟʟ ɪᴅ ᴄʟᴏɴᴇs
• `/delidclone` - ᴅᴇʟᴇᴛᴇ ɪᴅ ᴄʟᴏɴᴇ
• `/mode` / `/dbmode [on/off]` - ᴛᴏɢɢʟᴇ ᴅʙ / ᴀᴘɪ ᴍᴏᴅᴇ 🗄️
• `/api` - ʟɪᴠᴇ ᴀɪ ǫᴜᴏᴛᴀ ᴅᴀsʜʙᴏᴀʀᴅ 📊

📡 **ᴅᴇᴠᴇʟᴏᴘᴇʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{_OWNER_HANDLE}) 💞"""

HELP_GAMES_READ = f"""🎮 **ɢᴀᴍᴇs & ғᴜɴ**

ғᴜɴ, ɢᴀᴍᴇs & ʟᴏᴠᴇ ᴄᴏᴍᴍᴀɴᴅs:

• `/dice` - ᴅɪᴄᴇ ᴍᴀᴛᴄʜ ᴠs ᴀɴsʜɪᴋᴀ 🎲
• `🎲 🎯 🏀 ⚽ 🎰` - sᴇɴᴅ ᴀɴɪᴍᴀᴛᴇᴅ ᴇᴍᴏᴊɪ
• `/toss` - ᴄᴏɪɴ ᴛᴏss (ʜᴇᴀᴅs / ᴛᴀɪʟs) 🪙
• `/truth` - sᴘɪᴄʏ ᴛʀᴜᴛʜ ǫᴜᴇsᴛɪᴏɴs 🤫
• `/dare` - ғᴜɴ ᴅᴀʀᴇ ᴄʜᴀʟʟᴇɴɢᴇs 🎯
• `/flirt` - sᴡᴇᴇᴛ ʀᴏᴍᴀɴᴛɪᴄ ғʟɪʀᴛs 💖
• `/roast` - ғᴜɴɴʏ ʀᴏᴀsᴛs 🔥
• `/love &lt;name1&gt; &lt;name2&gt;` - ʟᴏᴠᴇ % ᴛᴇsᴛ 🔮
• `/couples` - ᴛᴏᴅᴀʏ's ɢʀᴏᴜᴘ ᴄᴏᴜᴘʟᴇ 💑
• `/propose` - ᴘʀᴏᴘᴏsᴇ sᴏᴍᴇᴏɴᴇ 💍
• `/shayri` - sᴡᴇᴇᴛ ʜɪɴᴅɪ sʜᴀʏᴀʀɪ 🌺
• `/joke` - ғᴜɴɴʏ ʜɪɴᴅɪ ᴊᴏᴋᴇs 😂
• `/quote` - ɪɴsᴘɪʀᴀᴛɪᴏɴᴀʟ ǫᴜᴏᴛᴇs 🌟

📡 **ᴅᴇᴠᴇʟᴏᴘᴇʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{_OWNER_HANDLE}) 💞"""

HELP_GROUP_READ = f"""👥 **ɢʀᴏᴜᴘ & ᴡᴇʟᴄᴏᴍᴇ**

ɢʀᴏᴜᴘ ᴍᴀɴᴀɢᴇᴍᴇɴᴛ & ᴡᴇʟᴄᴏᴍᴇ:

• `/welcome` - ᴄʜᴇᴄᴋ ᴡᴇʟᴄᴏᴍᴇ sᴛᴀᴛᴜs
• `/welcome on` - ᴇɴᴀʙʟᴇ ᴡᴇʟᴄᴏᴍᴇ ᴄᴀʀᴅ
• `/welcome off` - ᴅɪsᴀʙʟᴇ ᴡᴇʟᴄᴏᴍᴇ ᴄᴀʀᴅ
• `/tagall &lt;text&gt;` - ᴛᴀɢ ᴀʟʟ ᴍᴇᴍʙᴇʀs 📢
• `/cancel` - sᴛᴏᴘ ᴛᴀɢɢɪɴɢ 🛑
• `/afk [reason]` - sᴇᴛ ᴀғᴋ sᴛᴀᴛᴜs 💤
• `/security` - sᴇᴄᴜʀɪᴛʏ sʜɪᴇʟᴅ 🛡️
• `/antilink` - ᴛᴏɢɢʟᴇ ᴀɴᴛɪ-ʟɪɴᴋ 🚫
• `/antispam` - ᴛᴏɢɢʟᴇ ᴀɴᴛɪ-sᴘᴀᴍ ⚔️
• `/profile` or `/me` - ᴠɪᴇᴡ ʏᴏᴜʀ ᴠɪᴘ ᴄᴀʀᴅ

📡 **ᴅᴇᴠᴇʟᴏᴘᴇʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{_OWNER_HANDLE}) 💞"""

ABOUT_READ = f"""ℹ️ **ᴀʙᴏᴜᴛ ᴛʜɪs ʙᴏᴛ**

🌸 **ᴠɪᴘ ʀᴇᴀᴄᴛɪᴏɴ & ᴀɴsʜɪᴋᴀ ᴄʜᴀᴛʙᴏᴛ**
ᴀɴ ᴀʟʟ-ɪɴ-ᴏɴᴇ ᴛᴇʟᴇɢʀᴀᴍ ʙᴏᴛ ᴄᴏᴍʙɪɴɪɴɢ ɪɴsᴛᴀɴᴛ ᴇᴍᴏᴊɪ ʀᴇᴀᴄᴛɪᴏɴs, ᴀ ʟᴏᴠɪɴɢ ɢɪʀʟ ᴘᴇʀsᴏɴᴀ, ɢᴀᴍᴇs & ᴀɪ ᴛᴏᴏʟs!

• **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{_OWNER_HANDLE}) 👑
• **sᴜᴘᴘᴏʀᴛ:** [ᴀᴍʀɪᴛ ғᴇᴇʟ](https://t.me/{_SUPPORT_HANDLE}) 👥
• **ᴜᴘᴅᴀᴛᴇs:** [ᴘʀɪᴠᴀᴛᴇ ᴛʜɪɴᴋ](https://t.me/{_UPDATE_HANDLE}) 📢
• **ʟᴀɴɢᴜᴀɢᴇ:** Python 3 🐍
• **ғʀᴀᴍᴇᴡᴏʀᴋ:** Kurigram (Pyrogram) ⚡
• **ᴅᴀᴛᴀʙᴀsᴇ:** MongoDB & Telegram DB 🧠

✨ **ᴛʜᴀɴᴋ ʏᴏᴜ ғᴏʀ ᴜsɪɴɢ ᴏᴜʀ ʙᴏᴛ!**"""

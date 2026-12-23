<img src="https://user-images.githubusercontent.com/73097560/115834477-dbab4500-a447-11eb-908a-139a6edaec5c.gif">

<h1 align="center">
  <b><a href="https://t.me/Reactions_rebot" target="_blank">VIP REACTION & AI CHATBOT</a></b>
</h1>

<p align="center">🩷 Advanced Auto-Reaction & AI Conversational Telegram Bot by Amrit Raj 🩷</p>

<p align="center">
  <a href="https://t.me/amrit_feel"><img src="https://img.shields.io/badge/Support-Group-blue?style=for-the-badge&logo=telegram"></a>
  <a href="https://t.me/privatethink"><img src="https://img.shields.io/badge/Updates-Channel-red?style=for-the-badge&logo=telegram"></a>
  <a href="https://t.me/Villanns"><img src="https://img.shields.io/badge/Telegram-@Villanns-blue?style=for-the-badge&logo=telegram"></a>
  <a href="https://instagram.com/ex_amrit"><img src="https://img.shields.io/badge/Instagram-@ex__amrit-E4405F?style=for-the-badge&logo=instagram&logoColor=white"></a>
  <a href="https://snapchat.com/add/ex_amrit"><img src="https://img.shields.io/badge/Snapchat-@ex__amrit-FFFC00?style=for-the-badge&logo=snapchat&logoColor=black"></a>
</p>

<img src="https://user-images.githubusercontent.com/73097560/115834477-dbab4500-a447-11eb-908a-139a6edaec5c.gif">

### ✨ FEATURES

<details><summary>Tap On Me For Bot Features</summary>

- ⚡ **Auto-Reactions**: Reacts instantly to messages, photos, videos, stickers in groups, channels, and private chats.
- 🎨 **Custom Emojis**: Set custom reaction emojis per chat using `/setreactions 👍 ❤️ 🔥`.
- 🤖 **AI Chatbot**: Intelligent conversational engine (Hinglish/English) powered by Groq, Google Gemini, NVIDIA NIM, and Pollinations multi-provider waterfall.
- 💬 **Interactive Chatbot Toggle**: Enable/disable chatbot with inline buttons or `/chatbot on|off`.
- 🧠 **Self-Learning**: Learns replies from group chats automatically.
- 💖 **Love Compatibility Calculator**: Test love match percentage with `/love <name1> <name2>`.
- 🌹 **Shayari Generator**: Beautiful romantic and inspirational shayaris with `/shayri`.
- 😂 **Joke Generator**: Hilarious Hindi/English jokes with `/joke`.
- 🤖 **Bot Cloning**: Users can clone their own copy of the bot via `/clone <bot_token>`.
- 📢 **Broadcast**: Sudoers can broadcast messages to all served users and groups via `/broadcast`.
- 🚀 **Zero-Config Database**: Operates seamlessly in-memory or with MongoDB.
- ☁️ **Koyeb & Docker Ready**: Optimized Dockerfile with dynamic PORT health checks.

</details>

<img src="https://user-images.githubusercontent.com/73097560/115834477-dbab4500-a447-11eb-908a-139a6edaec5c.gif">

### ⚙️ ENVIRONMENT VARIABLES

<details><summary>Tap On Me For Environment Variables</summary>

* `BOT_TOKEN` - (Required) Get from [@BotFather](https://t.me/BotFather)
* `OWNER_ID` - (Required) Your Telegram numeric User ID (e.g. `123456789`)
* `OWNER_USERNAME` - (Optional) Your Telegram username without @ (default: `Villanns`)
* `SUPPORT_GRP` - (Optional) Support group username without @ (default: `amrit_feel`)
* `UPDATE_CHNL` - (Optional) Updates channel username without @ (default: `privatethink`)
* `MONGO_URL` - (Optional) MongoDB connection URI (leave empty for built-in in-memory + SQLite + Telegram DB)
* `GROQ_API_KEY` / `GROQ_API_KEYS` - (Optional) Groq API key(s) for fast conversational inference
* `GEMINI_API_KEY` / `GEMINI_API_KEYS` - (Optional) Google AI Gemini key(s)
* `NVIDIA_API_KEY` - (Optional) NVIDIA NIM API key
* `INSTAGRAM_BOT_ENABLED` - (Optional) Enable optional Instagram DM AI userbot (`True`/`False`)
* `PORT` - (Optional) Web port for health checks (default: `8000`)

</details>

<img src="https://user-images.githubusercontent.com/73097560/115834477-dbab4500-a447-11eb-908a-139a6edaec5c.gif">

### 🕹️ COMMANDS

<details><summary>Tap On Me For Command List</summary>

```
/start - Start the bot & welcome menu
/help - Interactive help menu
/reactions - Check reaction status or toggle (/reactions on|off)
/setreactions <emojis> - Set custom reaction emojis for this chat
/resetreactions - Reset emojis back to default
/chatbot - Interactive chatbot toggle menu (/chatbot on|off)
/ask <query> - Ask AI any question directly
/setname <nick> - Set your custom nickname
/forget or /forget_memory or /clear_history - Clear your personal 14-day DM history & local intelligence state
/memory_status - Inspect your saved 14-day memory, relationship tier & topic boundaries
/ai_info - View AI transparency info, active personality profile & privacy controls
/couples - Group couple of the day game 💍
/propose - Propose to group member with Accept/Reject buttons 💕
/afk <reason> - Set AFK status & auto-notify mentions 😴
/tagall <msg> - Safe batch mention for group members 📢
/cancel - Cancel active tagall process 🛑
/security - Anti-link & anti-spam group protection settings 🛡️
/voice <text> - Generate girl voice note (TTS)
/draw <prompt> - Generate AI artwork/images (Free, no API key)
/welcome <on|off> - Toggle interactive welcome & goodbye cards in groups
/profile or /me - View your VIP profile card
/storage - Server disk & RAM health monitor + cache cleaner (Owner)
/panel - Live master control panel (Owner)
/dbstats - Inspect RAM, SQLite Cold Store & Telegram Cloud DB stats (Owner)
/dbsync or /syncdb - Sync & hydrate database from Telegram Cloud DB (Owner)
/cleandb - Purge low-quality DB entries & curate SQLite Cold Store (Owner)
/inspect <user_id> - Inspect 14-day user memory summary (Owner)
/teach <trigger> | <reply> - Teach top-priority manual trigger & reply (Owner)
/learn <q> | <a> - Save top-priority manual Q&A pair (Owner)
/mode or /dbmode - Switch AI / Database reply mode (Owner)
/api - Live AI API health & daily quota dashboard (Owner)
/exportdb - Download full database JSON backup (Owner)
/truth - Fun spicy truth questions
/dare - Exciting dares & challenges
/flirt - Sweet romantic flirts
/roast - Friendly roasts
/toss - Coin toss (heads/tails)
/roll or /dice - Interactive dice match vs Anshika 🎲
/quote - Motivational quotes
/love <name1> <name2> - Calculate love compatibility percentage
/shayri - Get romantic or motivational shayari
/joke - Get a funny joke
/clone <token> - Clone your own reaction & chatbot
/cloned - List all active cloned bots
/delclone <token> - Delete your cloned bot
/idclone <session> - Connect your Telegram ID as an AI userbot
/idclones - List your active ID clones
/delidclone - Remove your ID clone
/ping - Check latency & server response time
/stats - View served users & groups
/id - Get user, chat, and message ID
/broadcast - Broadcast a message to all users and chats (Owner only)
```

</details>

<img src="https://user-images.githubusercontent.com/73097560/115834477-dbab4500-a447-11eb-908a-139a6edaec5c.gif">

### 🚀 KOYEB 24/7 FREE TIER DEPLOYMENT

<p align="center">
  <a href="https://app.koyeb.com/deploy?type=git&repository=github.com/amritraj78/chatbot&branch=main&name=chatbot">
    <img src="https://www.koyeb.com/static/images/deploy/button.svg" alt="Deploy to Koyeb" width="220">
  </a>
</p>

<details><summary><b>Step-by-Step Koyeb Free Deployment (Click to Expand)</b></summary>

1. Click the **Deploy to Koyeb** button above or fork this repository to your **GitHub** account.
2. Sign up on [Koyeb.com](https://www.koyeb.com/) (Free Tier - no credit card required for standard free tier).
3. Click **"Create Web Service"** and select **GitHub**.
4. Choose your repository: `chatbot` (branch: `main`).
5. Under **Builder**, select **Dockerfile** (or **Buildpack**).
6. Under **Environment Variables**, add:
   - `BOT_TOKEN`: Your Telegram Bot Token from [@BotFather](https://t.me/BotFather)
   - `OWNER_ID`: Your Telegram numeric User ID (`123456789`)
   - `PORT`: `8000`
   - `KOYEB_PUBLIC_URL`: Your Koyeb app public URL (e.g., `https://your-app.koyeb.app`) *(Keeps free tier alive 24/7)*
   - `MONGO_URL`: *(Optional)* Leave empty for built-in in-memory database + Telegram backup
   - `GEMINI_API_KEY`: *(Optional)* Free Google Gemini key for smart AI
7. Under **Health Checks**:
   - Protocol: `HTTP`
   - Path: `/health`
   - Port: `8000`
8. Click **"Deploy"**! Your bot is now active 24/7 for life with automated keep-alive and 90% storage sentinel alerts!

</details>

<img src="https://user-images.githubusercontent.com/73097560/115834477-dbab4500-a447-11eb-908a-139a6edaec5c.gif">

### 💻 LOCAL / VPS / TERMUX RUN

<details><summary>Run Locally or on VPS</summary>

```bash
git clone https://github.com/amritraj78/chatbot && cd chatbot
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your BOT_TOKEN and OWNER_ID
bash start
```

</details>

<img src="https://user-images.githubusercontent.com/73097560/115834477-dbab4500-a447-11eb-908a-139a6edaec5c.gif">

### 📚 DOCUMENTATION

- [Installation Guide](docs/INSTALLATION.md)
- [Configuration Reference](docs/CONFIGURATION.md)
- [Database Schema & Migrations](docs/DATABASE_SCHEMA.md)
- [Online AI Provider Setup](docs/AI_PROVIDER_SETUP.md)
- [Offline & Ollama AI Setup](docs/OFFLINE_AI_SETUP.md)
- [14-Day Memory & Personality System](docs/MEMORY_SYSTEM.md)
- [Telegram & Userbot Integration](docs/TELEGRAM_INTEGRATION.md)
- [Testing & Verification Guide](docs/TESTING.md)
- [Security & Privacy Architecture](docs/SECURITY.md)
- [Deployment Runbook](docs/DEPLOYMENT.md)

<img src="https://user-images.githubusercontent.com/73097560/115834477-dbab4500-a447-11eb-908a-139a6edaec5c.gif">

### 👑 CREATOR & SUPPORT

- **Developer:** [Amrit Raj](https://t.me/Villanns) 👑
- **Instagram:** [@ex_amrit](https://instagram.com/ex_amrit) 📸
- **Snapchat:** [@ex_amrit](https://snapchat.com/add/ex_amrit) 👻
- **Support Group:** [Amrit Feel](https://t.me/amrit_feel) 👥
- **Updates Channel:** [Private Think](https://t.me/privatethink) 📢
- **Database Group:** [Chatbot Saved](https://t.me/<your_database_chat>) ☁️
- **Database Channel:** [Yaarwin Profits](https://t.me/your_backup_channel) 📈

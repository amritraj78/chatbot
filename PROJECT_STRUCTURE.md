# 📁 Project Structure Guide (Kaunsi File Kahan Milegi?)

Is repo ko clean, logical folders me organize kiya gaya hai taaki aapko ya kisi bhi developer ko koi bhi feature, command, AI setting, database, ya clone code 2 second me mil jaye.

---

## 🏠 Root Folder (`/`)
Yahan sirf main configuration aur deployment files rakhi gayi hain:

- `config.py` — Saari settings (Owner ID, API keys, Database Channel/Group, modes).
- `start` — Startup script (Koyeb / Docker / Heroku isi ko run karta hai).
- `Dockerfile` / `Procfile` / `app.json` — Cloud hosting & container deployment files.
- `requirements.txt` — Python libraries ki list.
- `sample.env` — Environment variables ka template.
- `README.md` — Main project overview.
- `PROJECT_STRUCTURE.md` — Ye guide file.
- `docs/` — Documentation (`DEPLOYMENT.md`, `INSTALLATION.md`, `CONFIGURATION.md`, `DATABASE_SCHEMA.md`, `AI_PROVIDER_SETUP.md`, `OFFLINE_AI_SETUP.md`, `MEMORY_SYSTEM.md`, `TELEGRAM_INTEGRATION.md`, `TESTING.md`, `SECURITY.md`).
- `scripts/` — Utility & CI scripts (`safe_check.py`, `secret_scan.py`, `docs_check.py`, `benchmark_v3_quality.py`, `generate_session.py`, `manage.sh`).
- `tests/` — Automated unittest suite (900+ tests covering core, AI, storage, clones, security & CI parity).

---

## ⚙️ Main Codebase (`nexichat/`)

```text
nexichat/
├── __init__.py               # Bot startup bootstrap, MongoDB/In-Memory DB init & globals
├── __main__.py               # Entry point (python3 -m nexichat)
│
├── ai/                       # 🧠 AI Brain, Persona, Chat Flow & Micro-Modules
│   ├── engine.py             # Main AI reply generator (Groq/Gemini/NVIDIA/OpenRouter waterfall)
│   ├── persona_prompts.py    # Real-time IST Indian life simulator, festivals & system prompt
│   ├── safety_guards.py      # Abuse/harassment grudge gates, call-link & privacy boundaries
│   ├── knowledge_bank.py     # Curated Hinglish patterns, shayaris, jokes & media reply banks
│   ├── offline_bank.py       # Offline natural conversational bank & anti-repeat selectors
│   ├── text_sanitizer.py     # Emoji moderation, meta-silence & Devanagari slip sanitizers
│   ├── reply_cleaner.py      # Clean modern girl reply post-processor & texting quirks
│   ├── media_vision.py       # Groq Whisper voice transcription & Gemini Vision API callers
│   ├── media_replies.py      # In-memory voice & photo reply handlers
│   ├── voice_policy.py       # Strict Text-Only policy guard (outgoing voice disabled)
│   ├── chat_flow.py          # Human-like DM/Group chat pacing, debounce & reply flow
│   ├── self_learning.py      # Autonomous self-learning, owner style mirroring & feedback loop
│   ├── persona_analyzer.py   # Full chat history & mood/intent/style analyzer
│   ├── personality_engine.py # 8 configurable personality presets & consistency builder
│   ├── relationship_engine.py # 5-level relationship progression with anti-spam guard
│   ├── comfort_engine.py     # Separate per-topic comfort & boundary state engine
│   ├── boundary_manager.py   # Prompt-level & hard-guard boundary enforcement
│   ├── emotion_detector.py   # Confidence-scored Hinglish/Hindi/English emotion detection
│   ├── emotional_intelligence.py # Temporal emotional decay & anti-manipulation filter
│   ├── conversation_history.py # Short-term sliding window & Asia/Kolkata day keys
│   ├── daily_summarizer.py   # Idempotent per-day highlights preserving source_msg_ids
│   ├── history_retrieval.py  # Hybrid 14-day cross-date retrieval & clarification guard
│   ├── memory_manager.py     # User-facing memory inspection & complete wipe controller
│   ├── daily_situation_engine.py # Real-time IST daily context cues
│   ├── adaptive_reply_length.py # 5-bucket adaptive response length planner
│   ├── language_detector.py  # Hinglish/Hindi/English detection & script matching
│   ├── texting_style_engine.py # Natural texting rhythm, harmonizer & style drift guard
│   ├── decision_engine.py    # Pre-reply structured reasoning & JSON validation envelope
│   ├── feature_flags.py      # Central V3-V7 feature flag toggles & compatibility modes
│   ├── pragmatics_engine.py  # Subtext, coverage matrix, threads, curiosity & social context
│   ├── quality_evaluator.py  # Completeness validator, candidate ranker & benchmark suite
│   ├── provider_manager.py   # Unified AIProvider ABC, backoff & circuit breaker manager
│   ├── ollama_provider.py    # Lightweight HTTP Ollama client (no heavy local runtime)
│   └── offline_fallback.py   # 14-day history-grounded & boundary-safe offline responder
│
├── healing/                  # 🩺 Self-Healing, Shields, Clone Fleet Brain & Diagnostics
│   ├── watchdog.py           # 15-Pillar Self-Healing Watchdog (RAM, DB, clones, web, IG)
│   ├── api_shield.py         # AI API key rotation, quota routing & rate-limit shield
│   ├── userbot_shield.py     # Userbot FloodWait, spam & ban protection shield
│   ├── broadcast_evolution.py # Broadcast AUTO Anti-Flood Pacer, Smart Prioritizer & Transient Self-Healer
│   ├── userbot_evolution.py  # Userbot AUTO Owner Style DNA, FloodWait Pacer, Dead-Peer Quarantine & Contact Tiering
│   ├── clone_brain.py        # Clone Fleet zombie detection, backoff & adaptive quality brain
│   └── diagnostics.py        # Env checks, Telegram login error helper & health reports
│
├── database/                 # 💾 All Databases (MongoDB + SQLite + Telegram Cloud)
│   ├── chatbot.py            # Q&A, learned replies, 14-day DM memory & user profiles
│   ├── cold_store.py         # Local SQLite + FTS5 Cold Storage engine
│   ├── telegram_db.py        # Telegram Channel/Group Cloud Sync & Auto-Repair DB
│   ├── chats.py              # Active groups/chats tracking
│   ├── users.py              # Active users tracking
│   ├── reactions.py          # Per-chat reaction toggle & custom emojis
│   ├── sudoers.py            # Sudo users management
│   └── clonestats.py         # Cloned bots & ID clones statistics
│
├── web/                      # 🌐 Web Dashboard & KeepAlive Server
│   ├── keepalive.py          # Koyeb/Render HTTP KeepAlive & API server
│   └── webapp_html.py        # Interactive Mini WebApp HTML/CSS/JS dashboard
│
├── integrations/             # 🔗 External Platforms
│   └── instagram_bot.py      # Instagram Auto-Reply Userbot
│
├── utils/                    # 🛠️ Shared Utilities & Helpers
│   ├── secret_guard.py       # Zero-leak API key/token redaction shield for all logs & errors
│   ├── tg_compat.py          # Safe Telegram reply/edit/task wrappers & compatibility
│   ├── cache_utils.py        # Bounded LRU caches & loop-safe locks
│   ├── banner.py             # Startup terminal banner
│   ├── fonts.py              # Stylish text font converters
│   ├── media_gen.py          # Image/media generation helpers
│   └── reaction_utils.py     # Smart contextual emoji reaction picker
│
├── modules/                  # 🤖 Main Bot Commands (4 Clean Categories)
│   ├── chat/                 # chatbot.py, reaction.py, afk.py, games.py, welcome.py
│   ├── admin/                # broadcast.py, invite.py, must_join.py, security.py, sentinel.py, sudoers.py, tagall.py
│   ├── clones/               # clone.py (/clone, /idclone, /delclone, /clonehealth)
│   ├── system/               # start.py, callback.py, ping.py, stats.py, speedtest.py
│   └── helpers/              # inline.py (buttons), read.py (help texts), __init__.py (is_admins)
│
└── mplugin/                  # 🧬 Cloned Bots & ID-Clone Userbot Plugins (Same 4 Categories!)
    ├── chat/                 # chatbot.py, reaction.py, afk.py, games.py, welcome.py
    ├── admin/                # broadcast.py, invite.py, security.py, sentinel.py, sudoers.py, tagall.py
    ├── clones/               # clone.py
    ├── system/               # start.py, callback.py, ping.py, stats.py, speedtest.py
    └── helpers/              # cowner.py, inline.py, read.py
```

---

## 🔍 Quick Lookup (Kya Badalna Ho To Kahan Jayein?)
- **Owner ID / API Keys / Database Channel badalna ho** → `config.py`
- **AI ka bolne ka style / persona / prompt badalna ho** → `nexichat/ai/engine.py`
- **Typing speed / DM reply timing / human flow dekhna ho** → `nexichat/ai/chat_flow.py`
- **Self-Learning / Owner Style Learning dekhna ho** → `nexichat/ai/self_learning.py`
- **Self-Healing Watchdog / Auto-Repair dekhna ho** → `nexichat/healing/watchdog.py`
- **Userbot Safety / Anti-Ban Shield dekhna ho** → `nexichat/healing/userbot_shield.py`
- **Userbot AUTO Self-Evolution / Owner Style DNA dekhna ho** → `nexichat/healing/userbot_evolution.py`
- **Clone Fleet Self-Healing & Quality Brain dekhna ho** → `nexichat/healing/clone_brain.py`
- **Telegram Cloud DB / Auto-Repair Sync dekhna ho** → `nexichat/database/telegram_db.py`
- **Local SQLite Database dekhna ho** → `nexichat/database/cold_store.py`
- **Main Bot ke commands** → `nexichat/modules/{chat,admin,clones,system}/`
- **Cloned Bots / Userbot ke commands** → `nexichat/mplugin/{chat,admin,clones,system}/`
- **WebApp Dashboard UI badalna ho** → `nexichat/web/webapp_html.py`
- **Session String banana ho** → `scripts/generate_session.py`

### Flagship AI Modules (`nexichat/ai/`)
- `semantic_memory.py`, `human_realism.py`, `self_evolution.py`: Lightweight 128-dim local SQLite semantic vector search, mood detection, and relationship evolution (`stranger` -> `bestie`).
- `scam_shield.py`: Multi-signal AI Anti-Scam (crypto, fake jobs, phishing) & rapid toxic raid burst detector with progressive 3-strike Auto-Warn -> Auto-Mute.
- `vision_engine.py`: 3-Tier Multimodal Vision Waterfall (Groq Vision -> Gemini Vision -> OpenRouter Vision) for memes, food pics, screenshots, and photos.
- `proactive_checkin.py`: Opt-in DM milestone follow-up scheduler (`/checkin on|off|status`) with strict 24-hour anti-spam cooldown.
- `live_grounding.py`: Real-time async web grounding for weather, cricket/IPL scores, news, exam dates, and prices with 5-minute TTL cache.

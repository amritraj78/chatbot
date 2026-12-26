# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT - TELEGRAM WEB APP (MINI APP)
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
# ---------------------------------------------------------------------------------

WEBAPP_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
  <title>Anshika • Mini App</title>
  <!-- Telegram WebApp JS SDK -->
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <style>
    :root {
      --bg-color: #0b0f19;
      --card-bg: rgba(23, 32, 51, 0.75);
      --card-border: rgba(244, 114, 182, 0.18);
      --text-color: #f3f4f6;
      --text-muted: #9ca3af;
      --primary-color: #ec4899;
      --primary-gradient: linear-gradient(135deg, #f43f5e 0%, #ec4899 50%, #8b5cf6 100%);
      --bubble-anshika: rgba(30, 41, 59, 0.9);
      --bubble-user: linear-gradient(135deg, #ec4899, #8b5cf6);
    }

    * {
      box-sizing: border-box;
      margin: 0;
      padding: 0;
      -webkit-tap-highlight-color: transparent;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
    }

    body {
      background-color: var(--bg-color);
      color: var(--text-color);
      min-height: 100vh;
      display: flex;
      flex-direction: column;
      overflow-x: hidden;
      background-image: 
        radial-gradient(circle at 10% 10%, rgba(236, 72, 153, 0.12) 0%, transparent 40%),
        radial-gradient(circle at 90% 90%, rgba(139, 92, 246, 0.12) 0%, transparent 40%);
    }

    .app-container {
      max-width: 520px;
      margin: 0 auto;
      width: 100%;
      display: flex;
      flex-direction: column;
      height: 100vh;
      height: 100dvh;
      position: relative;
    }

    /* Header Profile Card */
    .profile-card {
      background: var(--card-bg);
      backdrop-filter: blur(16px);
      -webkit-backdrop-filter: blur(16px);
      border-bottom: 1px solid var(--card-border);
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 12px;
      flex-shrink: 0;
    }

    .profile-header {
      display: flex;
      align-items: center;
      gap: 14px;
    }

    .avatar-wrapper {
      position: relative;
      width: 58px;
      height: 58px;
      flex-shrink: 0;
    }

    .avatar {
      width: 100%;
      height: 100%;
      border-radius: 50%;
      background: var(--primary-gradient);
      padding: 2.5px;
      box-shadow: 0 4px 14px rgba(236, 72, 153, 0.35);
    }

    .avatar img {
      width: 100%;
      height: 100%;
      border-radius: 50%;
      object-fit: cover;
      background: #1e293b;
    }

    .online-badge {
      position: absolute;
      bottom: 2px;
      right: 2px;
      width: 13px;
      height: 13px;
      background: #10b981;
      border: 2px solid var(--bg-color);
      border-radius: 50%;
      animation: pulse 2s infinite;
    }

    @keyframes pulse {
      0%, 100% { opacity: 1; transform: scale(1); }
      50% { opacity: 0.7; transform: scale(1.15); }
    }

    .profile-info {
      flex: 1;
    }

    .profile-name-row {
      display: flex;
      align-items: center;
      gap: 6px;
    }

    .profile-name {
      font-size: 19px;
      font-weight: 700;
      letter-spacing: -0.3px;
    }

    .flower-badge {
      font-size: 16px;
    }

    .reset-btn {
      margin-left: auto;
      background: rgba(255, 255, 255, 0.08);
      border: 1px solid rgba(255, 255, 255, 0.14);
      color: var(--text-muted);
      font-size: 11px;
      font-weight: 600;
      padding: 4px 10px;
      border-radius: 12px;
      cursor: pointer;
      transition: all 0.2s ease;
    }

    .reset-btn:hover, .reset-btn.confirming {
      background: rgba(236, 72, 153, 0.22);
      border-color: rgba(236, 72, 153, 0.55);
      color: #f9a8d4;
    }

    .voice-call-btn, .mic-btn {
      background: rgba(255, 255, 255, 0.08);
      border: 1px solid rgba(255, 255, 255, 0.14);
      color: var(--text-color);
      font-size: 11px;
      font-weight: 600;
      padding: 4px 10px;
      border-radius: 12px;
      cursor: pointer;
      transition: all 0.2s ease;
    }

    .voice-call-btn.active, .mic-btn.active {
      background: linear-gradient(135deg, #10b981, #059669);
      border-color: rgba(16, 185, 129, 0.7);
      color: #ffffff;
      box-shadow: 0 0 12px rgba(16, 185, 129, 0.45);
    }

    .mic-btn {
      width: 40px;
      height: 40px;
      border-radius: 50%;
      padding: 0;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 16px;
      flex-shrink: 0;
    }

    .call-status-bar {
      display: none;
      padding: 6px 14px;
      background: rgba(16, 185, 129, 0.14);
      border-bottom: 1px solid rgba(16, 185, 129, 0.25);
      color: #a7f3d0;
      font-size: 12px;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      flex-shrink: 0;
    }

    .call-status-bar.active {
      display: flex;
    }

    .retry-btn {
      display: inline-block;
      margin-top: 6px;
      background: rgba(236, 72, 153, 0.22);
      border: 1px solid rgba(236, 72, 153, 0.45);
      color: #f9a8d4;
      font-size: 11px;
      font-weight: 600;
      padding: 3px 9px;
      border-radius: 10px;
      cursor: pointer;
    }

    .profile-tagline {
      font-size: 12.5px;
      color: var(--text-muted);
      margin-top: 2px;
    }

    .profile-status {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-size: 11px;
      font-weight: 600;
      color: #10b981;
      background: rgba(16, 185, 129, 0.12);
      padding: 2px 8px;
      border-radius: 12px;
      margin-top: 4px;
    }

    .chips-row {
      display: flex;
      gap: 6px;
      overflow-x: auto;
      padding-bottom: 2px;
      scrollbar-width: none;
    }
    .chips-row::-webkit-scrollbar { display: none; }

    .chip {
      font-size: 11px;
      font-weight: 500;
      background: rgba(255, 255, 255, 0.06);
      border: 1px solid rgba(255, 255, 255, 0.08);
      color: var(--text-muted);
      padding: 3px 9px;
      border-radius: 10px;
      white-space: nowrap;
    }

    /* Chat Area */
    .chat-container {
      flex: 1;
      overflow-y: auto;
      padding: 16px 14px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }

    .chat-container::-webkit-scrollbar { width: 4px; }
    .chat-container::-webkit-scrollbar-thumb { background: rgba(255,255,255,0.1); border-radius: 4px; }

    .msg-row {
      display: flex;
      align-items: flex-end;
      gap: 8px;
      max-width: 86%;
      animation: fadeIn 0.25s ease-out;
    }

    @keyframes fadeIn {
      from { opacity: 0; transform: translateY(6px); }
      to { opacity: 1; transform: translateY(0); }
    }

    .msg-row.anshika {
      align-self: flex-start;
    }

    .msg-row.user {
      align-self: flex-end;
      flex-direction: row-reverse;
    }

    .msg-avatar {
      width: 28px;
      height: 28px;
      border-radius: 50%;
      background: var(--primary-gradient);
      padding: 1.5px;
      flex-shrink: 0;
      margin-bottom: 2px;
    }

    .msg-avatar img {
      width: 100%;
      height: 100%;
      border-radius: 50%;
      object-fit: cover;
    }

    .msg-bubble {
      padding: 10px 14px;
      border-radius: 18px;
      font-size: 14px;
      line-height: 1.45;
      word-break: break-word;
      box-shadow: 0 2px 8px rgba(0, 0, 0, 0.15);
    }

    .msg-row.anshika .msg-bubble {
      background: var(--bubble-anshika);
      color: var(--text-color);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-bottom-left-radius: 4px;
    }

    .msg-row.user .msg-bubble {
      background: var(--bubble-user);
      color: #ffffff;
      border-bottom-right-radius: 4px;
    }

    .msg-time {
      font-size: 10px;
      color: rgba(255, 255, 255, 0.55);
      margin-top: 4px;
      text-align: right;
    }

    /* Typing Indicator */
    .typing-indicator {
      display: none;
      align-self: flex-start;
      background: var(--bubble-anshika);
      padding: 10px 16px;
      border-radius: 18px;
      border-bottom-left-radius: 4px;
      border: 1px solid rgba(255, 255, 255, 0.08);
      gap: 4px;
      align-items: center;
      margin-left: 36px;
    }

    .typing-indicator.active {
      display: flex;
    }

    .typing-dot {
      width: 6px;
      height: 6px;
      background: var(--primary-color);
      border-radius: 50%;
      animation: typingBounce 1.4s infinite ease-in-out both;
    }

    .typing-dot:nth-child(1) { animation-delay: -0.32s; }
    .typing-dot:nth-child(2) { animation-delay: -0.16s; }

    @keyframes typingBounce {
      0%, 80%, 100% { transform: scale(0); opacity: 0.4; }
      40% { transform: scale(1); opacity: 1; }
    }

    /* Quick Suggestions */
    .suggestions-container {
      padding: 0 14px 10px 14px;
      display: flex;
      gap: 7px;
      overflow-x: auto;
      scrollbar-width: none;
      flex-shrink: 0;
    }
    .suggestions-container::-webkit-scrollbar { display: none; }

    .sugg-pill {
      background: rgba(236, 72, 153, 0.12);
      border: 1px solid rgba(236, 72, 153, 0.3);
      color: #fbcfe8;
      font-size: 12px;
      padding: 6px 12px;
      border-radius: 14px;
      cursor: pointer;
      white-space: nowrap;
      transition: all 0.2s ease;
    }

    .sugg-pill:active {
      transform: scale(0.95);
      background: rgba(236, 72, 153, 0.25);
    }

    /* Input Bar */
    .input-bar {
      padding: 10px 14px 14px 14px;
      background: var(--card-bg);
      backdrop-filter: blur(16px);
      -webkit-backdrop-filter: blur(16px);
      border-top: 1px solid var(--card-border);
      display: flex;
      align-items: center;
      gap: 8px;
      flex-shrink: 0;
    }

    .chat-input {
      flex: 1;
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid rgba(255, 255, 255, 0.12);
      border-radius: 22px;
      padding: 11px 16px;
      color: #ffffff;
      font-size: 14px;
      outline: none;
      transition: border 0.2s ease;
    }

    .chat-input:focus {
      border-color: var(--primary-color);
    }

    .send-btn {
      width: 42px;
      height: 42px;
      border-radius: 50%;
      background: var(--primary-gradient);
      border: none;
      color: white;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: 0 4px 12px rgba(236, 72, 153, 0.4);
      transition: transform 0.15s ease;
      flex-shrink: 0;
    }

    .send-btn:active {
      transform: scale(0.92);
    }

    .send-btn svg {
      width: 18px;
      height: 18px;
      fill: currentColor;
      margin-left: 2px;
    }

    /* Bottom Quick Action Bar */
    .quick-actions {
      display: flex;
      justify-content: space-around;
      padding: 8px 12px;
      background: rgba(11, 15, 25, 0.95);
      border-top: 1px solid rgba(255, 255, 255, 0.05);
      font-size: 11px;
    }

    .qa-btn {
      color: var(--text-muted);
      text-decoration: none;
      display: flex;
      align-items: center;
      gap: 4px;
      padding: 4px 8px;
      border-radius: 8px;
      transition: color 0.2s;
    }

    .qa-btn:hover, .qa-btn:active {
      color: #f472b6;
    }
  </style>
</head>
<body>
  <div class="app-container">
    <!-- Profile Card Header -->
    <div class="profile-card">
      <div class="profile-header">
        <div class="avatar-wrapper">
          <div class="avatar">
            <img src="https://graph.org/file/210751796ff48991b86a3.jpg" alt="Anshika" onerror="this.src='https://api.dicebear.com/7.x/bottts/svg?seed=Anshika&backgroundColor=ec4899';">
          </div>
          <div class="online-badge" title="Active"></div>
        </div>
        <div class="profile-info">
          <div class="profile-name-row">
            <h1 class="profile-name">Anshika</h1>
            <span class="flower-badge">🌸</span>
            <button type="button" class="voice-call-btn" id="voiceCallBtn" data-action="toggleVoiceCall">📞 Call</button>
            <button type="button" class="reset-btn" id="resetChatBtn" data-action="resetWebAppChat">🧹 Reset</button>
            <button type="button" class="reset-btn" id="ownerAdminBtn" style="display:none" data-action="openOwnerAdmin">⚙️</button>
          </div>
          <div class="profile-tagline">__PERSONA_TAGLINE__</div>
          <div class="profile-status">● Active & Ready to Chat</div>
        </div>
      </div>
      <div class="chips-row">
        <span class="chip" id="vibeChip">✨ New Friend</span>
        <span class="chip" id="moodChip">💭 normal</span>
        <span class="chip" id="topicChip">💬 general chat</span>
        <span class="chip">🏔️ Mountains</span>
      </div>
    </div>

    <div class="call-status-bar" id="callStatusBar">
      <span id="callStatusText">📞 Live Audio Mode active — speak or type cleanly!</span>
      <button type="button" class="reset-btn" data-action="toggleVoiceCall">End</button>
    </div>

    <!-- Live Chat Messages -->
    <div class="chat-container" id="chatContainer">
      <div class="msg-row anshika">
        <div class="msg-avatar">
          <img src="https://graph.org/file/210751796ff48991b86a3.jpg" alt="Anshika" onerror="this.src='https://api.dicebear.com/7.x/bottts/svg?seed=Anshika&backgroundColor=ec4899';">
        </div>
        <div class="msg-bubble">
          Hii! Main Anshika hoon... Abhi phone chala rahi thi. Aap batao kaun ho aur kaise ho? 😊🌸
          <div class="msg-time" id="initTime">Just now</div>
        </div>
      </div>

      <div class="typing-indicator" id="typingIndicator">
        <div class="typing-dot"></div>
        <div class="typing-dot"></div>
        <div class="typing-dot"></div>
      </div>
    </div>

    <!-- Quick Suggestion Chips -->
    <div class="suggestions-container">
      <div class="sugg-pill" data-action="sendSuggestion" data-arg="Kaise ho aap? 😊">Kaise ho? 😊</div>
      <div class="sugg-pill" data-action="sendSuggestion" data-arg="Aaj kya kar rahi ho? 🌸">Aaj kya kar rahi ho? 🌸</div>
      <div class="sugg-pill" data-action="sendSuggestion" data-arg="Ek pyari si shayari sunao 🌙">Shayari sunao 🌙</div>
      <div class="sugg-pill" data-action="sendSuggestion" data-arg="Ek funny joke sunao 😂">Joke sunao 😂</div>
      <div class="sugg-pill" data-action="sendSuggestion" data-arg="Aaj mausam kaisa hai wahan? ☁️">Mausam kaisa hai? ☁️</div>
    </div>

    <!-- Input Bar -->
    <div class="input-bar">
      <button type="button" class="mic-btn" id="micBtn" title="Speak message" data-action="toggleMicInput">🎙️</button>
      <input type="text" id="chatInput" class="chat-input" placeholder="Type or tap mic to talk..." autocomplete="off">
      <button class="send-btn" id="sendBtn" data-action="sendMessage">
        <svg viewBox="0 0 24 24"><path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z"/></svg>
      </button>
    </div>

    <!-- Quick Actions Footer -->
    <div class="quick-actions">
      <a href="https://t.me/amrit_feel" target="_blank" class="qa-btn">💬 Support Group</a>
      <a href="https://t.me/privatethink" target="_blank" class="qa-btn">📢 Updates Channel</a>
      <a href="https://t.me/Villanns" target="_blank" class="qa-btn">👑 Creator</a>
      <a href="https://t.me/anishikabot?startgroup=true" target="_blank" class="qa-btn">➕ Add Bot</a>
    </div>

    <!-- Owner Admin Modal (Verified via Telegram initData HMAC on backend) -->
    <div id="ownerAdminModal" style="display:none;position:fixed;inset:0;background:rgba(2,6,23,0.82);backdrop-filter:blur(8px);z-index:99;align-items:center;justify-content:center;padding:16px;">
      <div style="width:100%;max-width:360px;background:#0f172a;border:1px solid rgba(236,72,153,0.35);border-radius:18px;padding:16px;color:#f8fafc;box-shadow:0 18px 40px rgba(0,0,0,0.5);">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <strong style="font-size:15px;">👑 Owner Control Center</strong>
          <button type="button" class="reset-btn" data-action="closeOwnerAdmin">✕</button>
        </div>
        <div id="ownerAdminStats" style="font-size:12px;color:#cbd5e1;line-height:1.5;margin-bottom:12px;">Loading live telemetry...</div>
        <div style="font-size:11px;color:#94a3b8;margin-bottom:6px;">Reply Source Mode:</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px;">
          <button type="button" class="reset-btn" data-action="applyOwnerControl" data-arg="set_mode" data-val="auto">🤖 Auto</button>
          <button type="button" class="reset-btn" data-action="applyOwnerControl" data-arg="set_mode" data-val="database">🗄️ DB Only</button>
          <button type="button" class="reset-btn" data-action="applyOwnerControl" data-arg="set_mode" data-val="api">⚡ Strict API</button>
        </div>
        <div style="font-size:11px;color:#94a3b8;margin-bottom:6px;">Business Secretary Mode:</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <button type="button" class="reset-btn" data-action="applyOwnerControl" data-arg="set_secretary" data-val="anshika">🌸 Anshika</button>
          <button type="button" class="reset-btn" data-action="applyOwnerControl" data-arg="set_secretary" data-val="assistant">💼 Assistant</button>
          <button type="button" class="reset-btn" data-action="applyOwnerControl" data-arg="resume_secretary" data-val="">▶️ Resume</button>
        </div>
      </div>
    </div>
  </div>

  <script nonce="__CSP_NONCE__">
    // Initialize Telegram WebApp
    const tg = window.Telegram?.WebApp;
    let userName = "Friend";
    let userId = null;

    if (tg) {
      try {
        tg.ready();
        tg.expand();
        if (tg.enableClosingConfirmation) tg.enableClosingConfirmation();
        if (tg.initDataUnsafe?.user) {
          userName = tg.initDataUnsafe.user.first_name || "Friend";
          userId = tg.initDataUnsafe.user.id || null;
        }
      } catch (e) {
        console.log("Telegram SDK init note:", e);
      }
    }

    const chatContainer = document.getElementById('chatContainer');
    const chatInput = document.getElementById('chatInput');
    const sendBtn = document.getElementById('sendBtn');
    const typingIndicator = document.getElementById('typingIndicator');

    function getCurrentTime() {
      const now = new Date();
      return now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    }

    document.getElementById('initTime').textContent = getCurrentTime();
    const BOT_SCOPE_ID = '__BOT_SCOPE_ID__';
    const CHAT_STORE_KEY = 'anshika_webapp_chat_v1_' + BOT_SCOPE_ID + '_' + String(userId || 'guest');

    async function loadWebAppProfile() {
      try {
        const res = await fetch('/api/profile', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ init_data: tg?.initData || '' })
        });
        if (!res.ok) return;
        const prof = await res.json();
        const vibeEl = document.getElementById('vibeChip');
        const moodEl = document.getElementById('moodChip');
        const topicEl = document.getElementById('topicChip');
        if (vibeEl && prof.stage_label) vibeEl.textContent = prof.stage_label;
        if (moodEl && prof.mood) moodEl.textContent = '💭 ' + prof.mood;
        if (topicEl && Array.isArray(prof.topics) && prof.topics.length) {
          topicEl.textContent = '💬 ' + prof.topics.slice(0, 2).join(', ');
        }
        const adminBtn = document.getElementById('ownerAdminBtn');
        if (adminBtn && prof.is_owner) adminBtn.style.display = 'inline-block';
      } catch (_) {}
    }

    async function refreshOwnerAdmin() {
      const statsEl = document.getElementById('ownerAdminStats');
      if (!statsEl) return;
      try {
        const res = await fetch('/api/admin/status', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ init_data: tg?.initData || '' })
        });
        const d = await res.json();
        if (!res.ok || !d.authorized) {
          statsEl.textContent = 'Access denied (Owner/Sudo required).';
          return;
        }
        statsEl.innerHTML =
          `• <b>Mode:</b> ${escapeHtml(d.chatbot_mode)}<br>` +
          `• <b>Secretary:</b> ${escapeHtml(d.secretary_mode)} (${escapeHtml(d.business_connections || 0)} conn)<br>` +
          `• <b>DB Priority:</b> ${escapeHtml(d.db_priority)}<br>` +
          `• <b>RAM:</b> ${escapeHtml(d.ram_mb || 0)} MB | FTS5: ${d.fts5_enabled ? 'ON' : 'OFF'}<br>` +
                    `• <b>Leader Lease:</b> ${d.leader_lease && d.leader_lease.is_leader ? 'ACTIVE' : 'STANDBY'} | ``<b>Shield:</b> ${escapeHtml((d.userbot_shield && d.userbot_shield.tracked_clones) || 0)} tracked / ${escapeHtml((d.userbot_shield && d.userbot_shield.paused_count) || 0)} paused`;
      } catch (_) {
        statsEl.textContent = 'Could not load owner status.';
      }
    }

    function openOwnerAdmin() {
      const modal = document.getElementById('ownerAdminModal');
      if (modal) modal.style.display = 'flex';
      refreshOwnerAdmin();
    }

    function closeOwnerAdmin() {
      const modal = document.getElementById('ownerAdminModal');
      if (modal) modal.style.display = 'none';
    }

    async function applyOwnerControl(action, value) {
      const statsEl = document.getElementById('ownerAdminStats');
      try {
        const res = await fetch('/api/admin/control', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action, value, init_data: tg?.initData || '' })
        });
        if (!res.ok) {
          let errText = 'Action failed.';
          try {
            const d = await res.json();
            if (d && d.error) errText = String(d.error);
          } catch (_) {}
          if (statsEl) statsEl.textContent = errText;
          return;
        }
        await refreshOwnerAdmin();
      } catch (_) {
        if (statsEl) statsEl.textContent = 'Network error while applying control.';
      }
    }

    function restoreSessionHistory() {
      try {
        const saved = JSON.parse(sessionStorage.getItem(CHAT_STORE_KEY) || '[]');
        if (Array.isArray(saved) && saved.length) {
          saved.slice(-20).forEach(item => {
            if (item && item.text && item.sender) appendMessage(item.text, item.sender, false);
          });
        }
      } catch (_) {}
    }

    function saveHistoryTurn(text, sender) {
      try {
        const parsed = JSON.parse(sessionStorage.getItem(CHAT_STORE_KEY) || '[]');
        const saved = Array.isArray(parsed) ? parsed : [];
        saved.push({ text, sender });
        sessionStorage.setItem(CHAT_STORE_KEY, JSON.stringify(saved.slice(-20)));
      } catch (_) {}
    }

    async function loadWebAppCloudHistory() {
      try {
        const existingSaved = JSON.parse(sessionStorage.getItem(CHAT_STORE_KEY) || '[]');
        const hasInitData = Boolean(tg?.initData);
        if (!hasInitData && Array.isArray(existingSaved) && existingSaved.length > 0) return;
        const res = await fetch('/api/history', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ init_data: tg?.initData || '' })
        });
        if (!res.ok) return;
        const hist = await res.json();
        if (hist && hist.authenticated && Array.isArray(hist.messages)) {
          if (hist.messages.length === 0) {
            if (Array.isArray(existingSaved) && existingSaved.length > 0) {
              sessionStorage.removeItem(CHAT_STORE_KEY);
              resetChatRowsToGreeting('Hii! Main Anshika hoon! Nayi shuruat karte hain. Aap batao kaise ho? 😊🌸');
            }
            return;
          }
          if (!Array.isArray(existingSaved) || existingSaved.length === 0) {
            hist.messages.slice(-20).forEach(m => {
              if (m && m.text && m.role) {
                if (m.role === 'anshika' && String(m.text).includes('||')) {
                  String(m.text).split('||').map(s => s.trim()).filter(Boolean).forEach(p => {
                    appendMessage(p, 'anshika', true);
                  });
                } else {
                  appendMessage(m.text, m.role, true);
                }
              }
            });
          }
        }
      } catch (_) {}
    }

    loadWebAppProfile();
    restoreSessionHistory();
    loadWebAppCloudHistory();

    function scrollToBottom() {
      setTimeout(() => {
        chatContainer.scrollTop = chatContainer.scrollHeight;
      }, 50);
    }

    function appendMessage(text, sender, persist = true) {
      const row = document.createElement('div');
      row.className = `msg-row ${sender}`;

      if (sender === 'anshika') {
        row.innerHTML = `
          <div class="msg-avatar">
            <img src="https://graph.org/file/210751796ff48991b86a3.jpg" alt="Anshika" onerror="this.src='https://api.dicebear.com/7.x/bottts/svg?seed=Anshika&backgroundColor=ec4899';">
          </div>
          <div class="msg-bubble">
            ${escapeHtml(text)}
            <div class="msg-time">${getCurrentTime()}</div>
          </div>
        `;
      } else {
        row.innerHTML = `
          <div class="msg-bubble">
            ${escapeHtml(text)}
            <div class="msg-time">${getCurrentTime()}</div>
          </div>
        `;
      }

      chatContainer.insertBefore(row, typingIndicator);
      scrollToBottom();
      if (persist) saveHistoryTurn(text, sender);
    }

    let chatGeneration = 0;
    const activeReplyTimers = new Set();

    function invalidatePendingReplyTimers() {
      chatGeneration += 1;
      activeReplyTimers.forEach((tid) => clearTimeout(tid));
      activeReplyTimers.clear();
      if (typingIndicator) typingIndicator.classList.remove('active');
    }

    function appendAnshikaReply(replyText, expectedGen = chatGeneration) {
      if (expectedGen !== chatGeneration) return;
      const parts = String(replyText || '').split('||').map(s => s.trim()).filter(Boolean);
      if (parts.length <= 1) {
        appendMessage(parts[0] || String(replyText || ''), 'anshika');
        return;
      }
      let idx = 0;
      const pushNext = () => {
        if (expectedGen !== chatGeneration) {
          if (typingIndicator) typingIndicator.classList.remove('active');
          return;
        }
        appendMessage(parts[idx], 'anshika');
        idx += 1;
        if (idx < parts.length) {
          typingIndicator.classList.add('active');
          scrollToBottom();
          const delayMs = Math.min(1200, Math.max(420, parts[idx].length * 24));
          const tid = setTimeout(() => {
            activeReplyTimers.delete(tid);
            if (expectedGen !== chatGeneration) {
              if (typingIndicator) typingIndicator.classList.remove('active');
              return;
            }
            typingIndicator.classList.remove('active');
            pushNext();
          }, delayMs);
          activeReplyTimers.add(tid);
        }
      };
      pushNext();
    }

    function escapeHtml(string) {
      const div = document.createElement('div');
      div.innerText = string;
      return div.innerHTML;
    }

    let isSending = false;
    let lastFailedText = '';
    let resetConfirmTimer = null;
    let liveCallActive = false;
    let speechRec = null;
    let micListening = false;
    let activeTtsAudio = null;

    function _fallbackBrowserSpeak(spoken) {
      if (!liveCallActive || !('speechSynthesis' in window)) return;
      try {
        window.speechSynthesis.cancel();
        const utt = new SpeechSynthesisUtterance(spoken);
        utt.lang = 'en-IN';
        utt.pitch = 1.15;
        utt.rate = 1.02;
        const voices = window.speechSynthesis.getVoices() || [];
        const preferred = voices.find(v => /hi-in|en-in/i.test(v.lang) && /female|aditi|heera|kalpana|google/i.test(v.name))
          || voices.find(v => /hi-in|en-in/i.test(v.lang));
        if (preferred) utt.voice = preferred;
        utt.onend = () => {
          if (liveCallActive && !micListening && !isSending) startMicOnce(true);
        };
        window.speechSynthesis.speak(utt);
      } catch (_) {}
    }

    async function speakAnshikaReply(rawText) {
      // Strictly text-only mode: no /api/tts or robotic browser speech synthesis.
      return;
    }

    function toggleVoiceCall() {
      liveCallActive = !liveCallActive;
      const btn = document.getElementById('voiceCallBtn');
      const bar = document.getElementById('callStatusBar');
      const statusText = document.getElementById('callStatusText');
      if (btn) btn.classList.toggle('active', liveCallActive);
      if (btn) btn.textContent = liveCallActive ? '🔊 Live' : '📞 Call';
      if (bar) bar.classList.toggle('active', liveCallActive);
      if (liveCallActive) {
        if (statusText) statusText.textContent = '📞 Live Girl Voice Call active — Anshika (Aditi voice) speaks aloud!';
        startMicOnce(true);
      } else {
        stopMicInput();
        try { if (activeTtsAudio) { activeTtsAudio.pause(); activeTtsAudio = null; } } catch (_) {}
        try { window.speechSynthesis?.cancel(); } catch (_) {}
      }
    }

    function stopMicInput() {
      micListening = false;
      const micBtn = document.getElementById('micBtn');
      if (micBtn) micBtn.classList.remove('active');
      try { speechRec?.stop(); } catch (_) {}
    }

    function toggleMicInput() {
      if (micListening) {
        stopMicInput();
      } else {
        startMicOnce(false);
      }
    }

    function startMicOnce(silentIfMissing) {
      const RecCls = window.SpeechRecognition || window.webkitSpeechRecognition;
      const statusBar = document.getElementById('callStatusBar');
      const statusText = document.getElementById('callStatusText');
      if (!RecCls) {
        if (!silentIfMissing && statusBar && statusText) {
          statusBar.classList.add('active');
          statusText.textContent = 'ℹ️ Voice mic not supported in this browser; type cleanly & use Call mode for audio!';
        }
        return;
      }
      try {
        speechRec = new RecCls();
        speechRec.lang = 'en-IN';
        speechRec.interimResults = false;
        speechRec.maxAlternatives = 1;
        micListening = true;
        const micBtn = document.getElementById('micBtn');
        if (micBtn) micBtn.classList.add('active');
        speechRec.onresult = (evt) => {
          const transcript = evt?.results?.[0]?.[0]?.transcript?.trim() || '';
          stopMicInput();
          if (transcript) {
            chatInput.value = transcript;
            sendMessage();
          }
        };
        speechRec.onerror = () => stopMicInput();
        speechRec.onend = () => stopMicInput();
        speechRec.start();
      } catch (_) {
        stopMicInput();
      }
    }

    function resetChatRowsToGreeting(greetingText) {
      invalidatePendingReplyTimers();
      Array.from(chatContainer.querySelectorAll('.msg-row')).forEach(el => el.remove());
      appendMessage(greetingText, 'anshika', true);
    }

    async function resetWebAppChat() {
      const btn = document.getElementById('resetChatBtn');
      if (!btn) return;
      if (!btn.classList.contains('confirming')) {
        btn.classList.add('confirming');
        btn.textContent = 'Sure?';
        clearTimeout(resetConfirmTimer);
        resetConfirmTimer = setTimeout(() => {
          btn.classList.remove('confirming');
          btn.textContent = '🧹 Reset';
        }, 3000);
        return;
      }
      clearTimeout(resetConfirmTimer);
      btn.classList.remove('confirming');
      btn.textContent = '⏳...';
      try {
        sessionStorage.removeItem(CHAT_STORE_KEY);
      } catch (_) {}
      let freshMsg = 'theek hai sab purani baatein bhool gayi nayi shuruat karte hain 🌸';
      if (tg?.initData) {
        try {
          const res = await fetch('/api/forget', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ init_data: tg.initData })
          });
          if (res.ok) {
            const d = await res.json();
            if (d && d.reply) freshMsg = d.reply;
          }
        } catch (_) {}
      }
      resetChatRowsToGreeting(freshMsg);
      loadWebAppProfile();
      btn.textContent = '🧹 Reset';
    }

    function appendRetryBubble(errMsg, failedText) {
      lastFailedText = failedText || '';
      const row = document.createElement('div');
      row.className = 'msg-row anshika retry-error-row';
      row.innerHTML = `
        <div class="msg-avatar">
          <img src="https://graph.org/file/210751796ff48991b86a3.jpg" alt="Anshika" onerror="this.src='https://api.dicebear.com/7.x/bottts/svg?seed=Anshika&backgroundColor=ec4899';">
        </div>
        <div class="msg-bubble">
          ${escapeHtml(errMsg)}
          <div><button type="button" class="retry-btn" data-action="retryLastMessage">🔄 Retry</button></div>
          <div class="msg-time">${getCurrentTime()}</div>
        </div>
      `;
      chatContainer.insertBefore(row, typingIndicator);
      scrollToBottom();
    }

    function retryLastMessage(btnEl) {
      if (isSending || !lastFailedText) return;
      if (btnEl) btnEl.disabled = true;
      const errRow = btnEl ? btnEl.closest('.retry-error-row') : null;
      if (errRow) errRow.remove();
      sendMessage(true);
    }

    function sendSuggestion(text) {
      if (isSending) return;
      if (tg?.HapticFeedback) tg.HapticFeedback.impactOccurred('light');
      chatInput.value = text;
      sendMessage();
    }

    async function sendMessage(isRetry = false) {
      if (isSending) return;
      const text = (isRetry ? lastFailedText : chatInput.value).trim();
      if (!text) return;

      isSending = true;
      const sendBtn = document.getElementById('sendBtn');
      if (sendBtn) sendBtn.disabled = true;

      if (tg?.HapticFeedback) tg.HapticFeedback.impactOccurred('light');

      if (!isRetry) {
        appendMessage(text, 'user');
        chatInput.value = '';
      }
      chatInput.focus();

      typingIndicator.classList.add('active');
      scrollToBottom();

      try {
        const response = await fetch('/api/chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            message: text,
            user_name: userName,
            user_id: userId,
            init_data: tg?.initData || ''
          })
        });

        let data = null;
        try {
          data = await response.json();
        } catch (_) {
          data = null;
        }
        typingIndicator.classList.remove('active');

        if (!response.ok) {
          const errMsg = (data && (data.reply || data.error)) || "thoda ruk jao yaar network busy lag raha 🌸";
          appendRetryBubble(errMsg, text);
        } else if (data && data.reply) {
          lastFailedText = '';
          appendAnshikaReply(data.reply);
          speakAnshikaReply(data.reply);
          if (tg?.HapticFeedback) tg.HapticFeedback.notificationOccurred('success');
        } else {
          appendAnshikaReply("main ekdum mast hu yrr ap sunao");
        }
      } catch (err) {
        typingIndicator.classList.remove('active');
        appendRetryBubble("arey lagta hai connection slow hai thoda fir se bolo na", text);
      } finally {
        isSending = false;
        if (sendBtn) sendBtn.disabled = false;
      }
    }

    chatInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.isComposing) {
        e.preventDefault();
        sendMessage();
      }
    });

    // B1: Delegated click handler (zero inline onclick attributes)
    document.addEventListener('click', function(ev) {
      const el = ev.target && ev.target.closest ? ev.target.closest('[data-action]') : null;
      if (!el) return;
      const act = el.getAttribute('data-action');
      if (act === 'toggleVoiceCall') toggleVoiceCall();
      else if (act === 'resetWebAppChat') resetWebAppChat();
      else if (act === 'openOwnerAdmin') openOwnerAdmin();
      else if (act === 'closeOwnerAdmin') closeOwnerAdmin();
      else if (act === 'toggleMicInput') toggleMicInput();
      else if (act === 'sendMessage') sendMessage();
      else if (act === 'retryLastMessage') retryLastMessage(el);
      else if (act === 'sendSuggestion') sendSuggestion(el.getAttribute('data-arg') || '');
      else if (act === 'applyOwnerControl') applyOwnerControl(el.getAttribute('data-arg') || '', el.getAttribute('data-val') || '');
    });
  </script>
</body>
</html>
"""

WEBAPP_HTML = WEBAPP_HTML.replace("__PERSONA_TAGLINE__", "Friendly Hinglish Companion")

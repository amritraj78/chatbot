# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT - TELEGRAM WEB APP (MINI APP)
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
# ---------------------------------------------------------------------------------

WEBAPP_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">
  <meta name="description" content="Chat naturally with Anshika in Hinglish inside Telegram Mini App.">
  <meta name="theme-color" content="#12100f">
  <title>Anshika • Friendly Hinglish Chat</title>
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <style>
    :root {
      --bg: #12100f;
      --bg-elev: #191615;
      --surface: rgba(25, 22, 21, 0.88);
      --surface-solid: #1e1a18;
      --surface-soft: #26211f;
      --hairline: rgba(245, 238, 230, 0.08);
      --hairline-strong: rgba(245, 238, 230, 0.14);
      --ink: #f5eee6;
      --ink-muted: #a69b91;
      --ink-faint: #7d736a;
      --accent: #d97b6d;
      --accent-soft: rgba(217, 123, 109, 0.13);
      --accent-hover: rgba(217, 123, 109, 0.22);
      --bubble-user-a: #c8695b;
      --bubble-user-b: #a54e45;
      --bubble-anshika: #231f1d;
      --ok: #6bbf8a;
      --ok-soft: rgba(107, 191, 138, 0.14);
      --warn: #e0a96d;
      --warn-soft: rgba(224, 169, 109, 0.16);
      --danger: #e07b7b;
      --font-display: "Iowan Old Style", "Palatino Linotype", "Book Antiqua", Georgia, serif;
      --font-sans: "Inter", "SF Pro Text", "Segoe UI", system-ui, -apple-system, BlinkMacSystemFont, sans-serif;
      --radius-lg: 20px;
      --radius-md: 14px;
      --radius-pill: 999px;
      --shadow-shell: 0 24px 64px rgba(0, 0, 0, 0.52);
    }

    *, *::before, *::after {
      box-sizing: border-box;
      margin: 0;
      padding: 0;
      -webkit-tap-highlight-color: transparent;
    }

    html, body {
      height: 100%;
      background: var(--bg);
      color: var(--ink);
      font-family: var(--font-sans);
      -webkit-font-smoothing: antialiased;
      text-rendering: optimizeLegibility;
    }

    body {
      display: flex;
      justify-content: center;
      overflow: hidden;
      background-image:
        radial-gradient(640px 420px at 14% 8%, rgba(217, 123, 109, 0.10), transparent 65%),
        radial-gradient(560px 420px at 88% 92%, rgba(196, 152, 114, 0.08), transparent 68%);
    }

    button, input {
      font-family: inherit;
      color: inherit;
    }

    button:focus-visible, input:focus-visible, a:focus-visible {
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }

    .app-container {
      width: 100%;
      max-width: 540px;
      height: 100vh;
      height: 100dvh;
      display: flex;
      flex-direction: column;
      background: linear-gradient(180deg, rgba(24, 21, 20, 0.96) 0%, rgba(18, 16, 15, 0.98) 100%);
      position: relative;
      overflow: hidden;
    }

    @media (min-width: 600px) {
      body {
        padding: 16px;
        align-items: center;
      }
      .app-container {
        height: min(860px, calc(100dvh - 32px));
        border: 1px solid var(--hairline-strong);
        border-radius: 26px;
        box-shadow: var(--shadow-shell);
      }
    }

    /* Header */
    .profile-card {
      background: var(--surface);
      backdrop-filter: blur(18px);
      -webkit-backdrop-filter: blur(18px);
      border-bottom: 1px solid var(--hairline);
      padding: calc(14px + env(safe-area-inset-top, 0px)) 16px 12px;
      display: flex;
      flex-direction: column;
      gap: 11px;
      flex-shrink: 0;
      z-index: 10;
    }

    .profile-header {
      display: flex;
      align-items: center;
      gap: 12px;
    }

    .avatar-wrapper {
      position: relative;
      width: 50px;
      height: 50px;
      flex-shrink: 0;
    }

    .avatar {
      width: 100%;
      height: 100%;
      border-radius: 50%;
      overflow: hidden;
      background: var(--surface-soft);
      border: 1px solid var(--hairline-strong);
      box-shadow: 0 6px 18px rgba(0, 0, 0, 0.32);
    }

    .avatar img {
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }

    .online-badge {
      position: absolute;
      bottom: 1px;
      right: 1px;
      width: 12px;
      height: 12px;
      border-radius: 50%;
      background: var(--ok);
      border: 2px solid var(--bg-elev);
    }

    .profile-info {
      flex: 1;
      min-width: 0;
    }

    .profile-name-row {
      display: flex;
      align-items: center;
      gap: 6px;
      min-width: 0;
    }

    .profile-name {
      font-family: var(--font-display);
      font-size: 21px;
      font-weight: 600;
      letter-spacing: -0.02em;
      line-height: 1.1;
      color: var(--ink);
    }

    .profile-subline {
      display: flex;
      align-items: center;
      gap: 7px;
      margin-top: 3px;
      min-width: 0;
    }

    .profile-tagline {
      font-size: 12px;
      color: var(--ink-muted);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .profile-status {
      font-size: 11px;
      font-weight: 600;
      color: var(--ok);
      white-space: nowrap;
      display: inline-flex;
      align-items: center;
      gap: 4px;
      flex-shrink: 0;
    }

    .profile-status::before {
      content: "";
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--ok);
    }

    .header-actions {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-shrink: 0;
    }

    .icon-pill-btn {
      background: rgba(245, 238, 230, 0.06);
      border: 1px solid var(--hairline-strong);
      color: var(--ink);
      font-size: 11.5px;
      font-weight: 600;
      height: 30px;
      padding: 0 10px;
      border-radius: var(--radius-pill);
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 4px;
      transition: background 0.18s ease, border-color 0.18s ease, transform 0.12s ease;
      white-space: nowrap;
    }

    .icon-pill-btn:hover {
      background: rgba(245, 238, 230, 0.11);
      border-color: rgba(245, 238, 230, 0.22);
    }

    .icon-pill-btn:active {
      transform: scale(0.95);
    }

    .icon-pill-btn.confirming {
      background: var(--warn-soft);
      border-color: rgba(224, 169, 109, 0.45);
      color: var(--warn);
    }

    .icon-pill-btn.active {
      background: var(--ok-soft);
      border-color: rgba(107, 191, 138, 0.45);
      color: var(--ok);
    }

    .icon-pill-btn.square {
      width: 30px;
      padding: 0;
    }

    .chips-row {
      display: flex;
      gap: 6px;
      overflow-x: auto;
      scrollbar-width: none;
      padding-bottom: 1px;
    }
    .chips-row::-webkit-scrollbar { display: none; }

    .chip {
      font-size: 11px;
      font-weight: 500;
      background: rgba(245, 238, 230, 0.04);
      border: 1px solid var(--hairline);
      color: var(--ink-muted);
      padding: 4px 10px;
      border-radius: var(--radius-pill);
      white-space: nowrap;
      flex-shrink: 0;
    }

    /* Call / Voice status bar */
    .call-status-bar {
      display: none;
      padding: 8px 16px;
      background: var(--ok-soft);
      border-bottom: 1px solid rgba(107, 191, 138, 0.22);
      color: #bce5ca;
      font-size: 12px;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      flex-shrink: 0;
    }

    .call-status-bar.active {
      display: flex;
    }

    /* Message Feed */
    .chat-container {
      flex: 1;
      overflow-y: auto;
      padding: 18px 14px 14px;
      display: flex;
      flex-direction: column;
      gap: 10px;
      scroll-behavior: smooth;
    }

    .chat-container::-webkit-scrollbar { width: 4px; }
    .chat-container::-webkit-scrollbar-thumb {
      background: rgba(245, 238, 230, 0.14);
      border-radius: 4px;
    }

    .msg-row {
      display: flex;
      align-items: flex-end;
      gap: 8px;
      max-width: 84%;
      animation: msgIn 0.22s cubic-bezier(0.22, 1, 0.36, 1);
    }

    @keyframes msgIn {
      from { opacity: 0; transform: translateY(8px) scale(0.985); }
      to { opacity: 1; transform: translateY(0) scale(1); }
    }

    .msg-row.anshika { align-self: flex-start; }
    .msg-row.user { align-self: flex-end; flex-direction: row-reverse; }

    .msg-avatar {
      width: 26px;
      height: 26px;
      border-radius: 50%;
      overflow: hidden;
      background: var(--surface-soft);
      border: 1px solid var(--hairline-strong);
      flex-shrink: 0;
      margin-bottom: 2px;
    }

    .msg-avatar img {
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }

    .msg-bubble {
      padding: 10px 14px 8px;
      border-radius: 18px;
      font-size: 14.5px;
      line-height: 1.48;
      word-break: break-word;
      box-shadow: 0 2px 10px rgba(0, 0, 0, 0.18);
      position: relative;
    }

    .msg-row.anshika .msg-bubble {
      background: var(--bubble-anshika);
      color: var(--ink);
      border: 1px solid var(--hairline);
      border-bottom-left-radius: 6px;
    }

    .msg-row.user .msg-bubble {
      background: linear-gradient(145deg, var(--bubble-user-a), var(--bubble-user-b));
      color: #fffaf7;
      border-bottom-right-radius: 6px;
    }

    .msg-time {
      font-size: 10px;
      font-variant-numeric: tabular-nums;
      color: rgba(245, 238, 230, 0.46);
      margin-top: 4px;
      text-align: right;
    }

    .msg-row.user .msg-time {
      color: rgba(255, 250, 247, 0.68);
    }

    .retry-btn {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      margin-top: 7px;
      background: var(--accent-soft);
      border: 1px solid rgba(217, 123, 109, 0.36);
      color: #f4b7ad;
      font-size: 11.5px;
      font-weight: 600;
      padding: 4px 10px;
      border-radius: var(--radius-pill);
      cursor: pointer;
      transition: background 0.18s ease;
    }

    .retry-btn:hover { background: var(--accent-hover); }

    /* Typing indicator */
    .typing-indicator {
      display: none;
      align-self: flex-start;
      background: var(--bubble-anshika);
      border: 1px solid var(--hairline);
      padding: 12px 15px;
      border-radius: 18px;
      border-bottom-left-radius: 6px;
      gap: 5px;
      align-items: center;
      margin-left: 34px;
    }

    .typing-indicator.active { display: flex; }

    .typing-dot {
      width: 6px;
      height: 6px;
      background: var(--accent);
      border-radius: 50%;
      animation: typingPulse 1.3s infinite ease-in-out both;
    }

    .typing-dot:nth-child(1) { animation-delay: -0.28s; }
    .typing-dot:nth-child(2) { animation-delay: -0.14s; }

    @keyframes typingPulse {
      0%, 80%, 100% { transform: scale(0.65); opacity: 0.35; }
      40% { transform: scale(1); opacity: 1; }
    }

    /* Prompt chips */
    .suggestions-container {
      padding: 4px 14px 10px;
      display: flex;
      gap: 7px;
      overflow-x: auto;
      scrollbar-width: none;
      flex-shrink: 0;
    }
    .suggestions-container::-webkit-scrollbar { display: none; }

    .sugg-pill {
      background: rgba(245, 238, 230, 0.045);
      border: 1px solid var(--hairline-strong);
      color: var(--ink);
      font-size: 12px;
      font-weight: 500;
      padding: 7px 13px;
      border-radius: var(--radius-pill);
      cursor: pointer;
      white-space: nowrap;
      flex-shrink: 0;
      transition: background 0.16s ease, border-color 0.16s ease, transform 0.12s ease;
    }

    .sugg-pill:hover {
      background: var(--accent-soft);
      border-color: rgba(217, 123, 109, 0.35);
    }

    .sugg-pill:active { transform: scale(0.95); }

    /* Composer */
    .input-bar {
      padding: 10px 12px 10px;
      background: var(--surface);
      backdrop-filter: blur(18px);
      -webkit-backdrop-filter: blur(18px);
      border-top: 1px solid var(--hairline);
      display: flex;
      align-items: center;
      gap: 8px;
      flex-shrink: 0;
    }

    .mic-btn {
      width: 40px;
      height: 40px;
      border-radius: 50%;
      background: rgba(245, 238, 230, 0.06);
      border: 1px solid var(--hairline-strong);
      color: var(--ink-muted);
      font-size: 15px;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      transition: background 0.18s ease, color 0.18s ease, border-color 0.18s ease;
    }

    .mic-btn:hover { color: var(--ink); background: rgba(245, 238, 230, 0.11); }
    .mic-btn.active {
      background: var(--ok-soft);
      border-color: rgba(107, 191, 138, 0.55);
      color: var(--ok);
    }

    .chat-input {
      flex: 1;
      min-width: 0;
      background: #141211;
      border: 1px solid var(--hairline-strong);
      border-radius: var(--radius-pill);
      padding: 11px 16px;
      color: var(--ink);
      font-size: 14px;
      outline: none;
      transition: border-color 0.18s ease, background 0.18s ease;
    }

    .chat-input::placeholder { color: var(--ink-faint); }
    .chat-input:focus {
      border-color: rgba(217, 123, 109, 0.55);
      background: #171413;
    }

    .send-btn {
      width: 42px;
      height: 42px;
      border-radius: 50%;
      background: linear-gradient(145deg, var(--bubble-user-a), var(--bubble-user-b));
      border: none;
      color: #fffaf7;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      box-shadow: 0 6px 16px rgba(165, 78, 69, 0.34);
      transition: transform 0.14s ease, opacity 0.18s ease;
    }

    .send-btn:hover:not(:disabled) { transform: scale(1.04); }
    .send-btn:active:not(:disabled) { transform: scale(0.94); }
    .send-btn:disabled { opacity: 0.52; cursor: default; }

    .send-btn svg {
      width: 17px;
      height: 17px;
      fill: currentColor;
      margin-left: 2px;
    }

    /* Footer Links */
    .quick-actions {
      display: flex;
      justify-content: space-around;
      align-items: center;
      padding: 8px 10px calc(8px + env(safe-area-inset-bottom, 0px));
      background: rgba(16, 14, 13, 0.96);
      border-top: 1px solid var(--hairline);
      flex-shrink: 0;
    }

    .qa-btn {
      color: var(--ink-faint);
      text-decoration: none;
      font-size: 11px;
      font-weight: 500;
      padding: 4px 8px;
      border-radius: 8px;
      transition: color 0.18s ease, background 0.18s ease;
      white-space: nowrap;
    }

    .qa-btn:hover, .qa-btn:active {
      color: var(--ink);
      background: rgba(245, 238, 230, 0.05);
    }

    /* Owner Control Center Modal */
    .modal-backdrop {
      display: none;
      position: fixed;
      inset: 0;
      background: rgba(10, 8, 7, 0.78);
      backdrop-filter: blur(10px);
      -webkit-backdrop-filter: blur(10px);
      z-index: 99;
      align-items: center;
      justify-content: center;
      padding: 16px;
    }

    .modal-backdrop.open { display: flex; }

    .modal-sheet {
      width: 100%;
      max-width: 390px;
      background: var(--surface-solid);
      border: 1px solid var(--hairline-strong);
      border-radius: var(--radius-lg);
      padding: 18px;
      color: var(--ink);
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.62);
      display: flex;
      flex-direction: column;
      gap: 14px;
    }

    .modal-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
    }

    .modal-title {
      font-family: var(--font-display);
      font-size: 18px;
      font-weight: 600;
      letter-spacing: -0.015em;
    }

    .telemetry-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
    }

    .stat-tile {
      background: var(--surface-soft);
      border: 1px solid var(--hairline);
      border-radius: 12px;
      padding: 9px 11px;
    }

    .stat-tile.span-2 {
      grid-column: span 2;
    }

    .stat-label {
      font-size: 10.5px;
      color: var(--ink-faint);
      text-transform: uppercase;
      letter-spacing: 0.05em;
      margin-bottom: 3px;
    }

    .stat-value {
      font-size: 12.5px;
      font-weight: 600;
      color: var(--ink);
      word-break: break-word;
    }

    .stat-value.ok { color: var(--ok); }
    .stat-value.warn { color: var(--warn); }

    .ctrl-section-label {
      font-size: 11px;
      color: var(--ink-muted);
      margin-bottom: 6px;
      font-weight: 500;
    }

    .ctrl-row {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
    }

    @media (max-width: 390px) {
      .profile-tagline { display: none; }
      .icon-pill-btn { padding: 0 8px; font-size: 11px; }
    }
  </style>
</head>
<body>
  <main class="app-container">
    <header class="profile-card">
      <div class="profile-header">
        <div class="avatar-wrapper">
          <div class="avatar">
            <img class="anshika-avatar" src="https://graph.org/file/210751796ff48991b86a3.jpg" alt="Anshika">
          </div>
          <div class="online-badge" aria-hidden="true"></div>
        </div>
        <div class="profile-info">
          <div class="profile-name-row">
            <h1 class="profile-name">Anshika</h1>
            <span aria-hidden="true">🌸</span>
          </div>
          <div class="profile-subline">
            <span class="profile-status">Active</span>
            <span class="profile-tagline">__PERSONA_TAGLINE__</span>
          </div>
        </div>
        <div class="header-actions">
          <button type="button" class="icon-pill-btn" id="voiceCallBtn" data-action="toggleVoiceCall" title="Voice input mode">Voice</button>
          <button type="button" class="icon-pill-btn" id="resetChatBtn" data-action="resetWebAppChat" title="Reset chat memory">Reset</button>
          <button type="button" class="icon-pill-btn square" id="ownerAdminBtn" style="display:none" data-action="openOwnerAdmin" aria-label="Owner settings">⚙️</button>
        </div>
      </div>
      <div class="chips-row">
        <span class="chip" id="vibeChip">✨ New Friend</span>
        <span class="chip" id="moodChip">💭 normal</span>
        <span class="chip" id="topicChip">💬 general chat</span>
        <span class="chip">🏔️ Mountains</span>
      </div>
    </header>

    <div class="call-status-bar" id="callStatusBar" role="status">
      <span id="callStatusText">Voice-to-Text active — speak into your mic to send messages.</span>
      <button type="button" class="icon-pill-btn" data-action="toggleVoiceCall">End</button>
    </div>

    <section class="chat-container" id="chatContainer" aria-live="polite" aria-label="Conversation with Anshika">
      <div class="msg-row anshika">
        <div class="msg-avatar">
          <img class="anshika-avatar" src="https://graph.org/file/210751796ff48991b86a3.jpg" alt="Anshika">
        </div>
        <div class="msg-bubble">
          Hii! Main Anshika hoon, abhi phone chala rahi thi. Aap batao kaun ho aur kaise ho?
          <div class="msg-time" id="initTime">Just now</div>
        </div>
      </div>

      <div class="typing-indicator" id="typingIndicator" aria-label="Anshika is typing">
        <div class="typing-dot"></div>
        <div class="typing-dot"></div>
        <div class="typing-dot"></div>
      </div>
    </section>

    <div class="suggestions-container" aria-label="Quick prompts">
      <button type="button" class="sugg-pill" data-action="sendSuggestion" data-arg="Kaise ho aap?">Kaise ho?</button>
      <button type="button" class="sugg-pill" data-action="sendSuggestion" data-arg="Aaj kya kar rahi ho?">Aaj kya kar rahi ho?</button>
      <button type="button" class="sugg-pill" data-action="sendSuggestion" data-arg="Ek pyari si shayari sunao">Shayari sunao</button>
      <button type="button" class="sugg-pill" data-action="sendSuggestion" data-arg="Ek funny joke sunao">Joke sunao</button>
      <button type="button" class="sugg-pill" data-action="sendSuggestion" data-arg="Aaj mausam kaisa hai wahan?">Mausam kaisa hai?</button>
    </div>

    <div class="input-bar">
      <button type="button" class="mic-btn" id="micBtn" title="Speak message" aria-label="Speak message" data-action="toggleMicInput">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"></path>
          <path d="M19 10v2a7 7 0 0 1-14 0v-2"></path>
          <line x1="12" x2="12" y1="19" y2="22"></line>
        </svg>
      </button>
      <input type="text" id="chatInput" class="chat-input" placeholder="Message Anshika..." autocomplete="off" enterkeyhint="send">
      <button type="button" class="send-btn" id="sendBtn" aria-label="Send message" data-action="sendMessage">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z"/></svg>
      </button>
    </div>

    <nav class="quick-actions" aria-label="Links">
      <a href="https://t.me/amrit_feel" target="_blank" rel="noopener noreferrer" class="qa-btn">Support</a>
      <a href="https://t.me/privatethink" target="_blank" rel="noopener noreferrer" class="qa-btn">Updates</a>
      <a href="https://t.me/Villanns" target="_blank" rel="noopener noreferrer" class="qa-btn">Creator</a>
      <a href="https://t.me/anishikabot?startgroup=true" target="_blank" rel="noopener noreferrer" class="qa-btn">Add to Group</a>
    </nav>

    <!-- Owner Control Center (Verified via Telegram initData HMAC on backend) -->
    <div id="ownerAdminModal" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="ownerAdminTitle">
      <div class="modal-sheet">
        <div class="modal-head">
          <h2 class="modal-title" id="ownerAdminTitle">Owner Control Center</h2>
          <button type="button" class="icon-pill-btn square" data-action="closeOwnerAdmin" aria-label="Close">✕</button>
        </div>
        <div id="ownerAdminStats" class="telemetry-grid">
          <div class="stat-tile span-2"><div class="stat-value">Loading live telemetry...</div></div>
        </div>
        <div>
          <div class="ctrl-section-label">Reply Source Mode</div>
          <div class="ctrl-row">
            <button type="button" class="icon-pill-btn" data-action="applyOwnerControl" data-arg="set_mode" data-val="auto">Auto</button>
            <button type="button" class="icon-pill-btn" data-action="applyOwnerControl" data-arg="set_mode" data-val="database">DB Only</button>
            <button type="button" class="icon-pill-btn" data-action="applyOwnerControl" data-arg="set_mode" data-val="api">Strict API</button>
          </div>
        </div>
        <div>
          <div class="ctrl-section-label">Business Secretary Mode</div>
          <div class="ctrl-row">
            <button type="button" class="icon-pill-btn" data-action="applyOwnerControl" data-arg="set_secretary" data-val="anshika">Anshika</button>
            <button type="button" class="icon-pill-btn" data-action="applyOwnerControl" data-arg="set_secretary" data-val="assistant">Assistant</button>
            <button type="button" class="icon-pill-btn" data-action="applyOwnerControl" data-arg="resume_secretary" data-val="">Resume</button>
          </div>
        </div>
      </div>
    </div>
  </main>

  <script nonce="__CSP_NONCE__">
    const AVATAR_URL = 'https://graph.org/file/210751796ff48991b86a3.jpg';
    const AVATAR_FALLBACK = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 80 80'%3E%3Crect width='80' height='80' rx='40' fill='%23c8695b'/%3E%3Ctext x='50%25' y='54%25' text-anchor='middle' dominant-baseline='middle' font-family='Georgia,serif' font-size='36' fill='%23fffaf7'%3EA%3C/text%3E%3C/svg%3E";

    function bindAvatarFallback(imgEl) {
      if (!imgEl || imgEl.dataset.fallbackBound) return;
      imgEl.dataset.fallbackBound = '1';
      imgEl.addEventListener('error', () => {
        if (imgEl.src !== AVATAR_FALLBACK) imgEl.src = AVATAR_FALLBACK;
      });
    }
    document.querySelectorAll('.anshika-avatar').forEach(bindAvatarFallback);

    const tg = window.Telegram?.WebApp;
    let userName = "Friend";
    let userId = null;

    if (tg) {
      try {
        tg.ready();
        tg.expand();
        if (tg.setHeaderColor) tg.setHeaderColor('#12100f');
        if (tg.setBackgroundColor) tg.setBackgroundColor('#12100f');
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

    function escapeHtml(value) {
      const div = document.createElement('div');
      div.innerText = value === null || value === undefined ? '' : String(value);
      return div.innerHTML;
    }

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
        if (adminBtn && prof.is_owner) adminBtn.style.display = 'inline-flex';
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
          statsEl.innerHTML = '<div class="stat-tile span-2"><div class="stat-value warn">Access denied (Owner/Sudo required).</div></div>';
          return;
        }
        const leaseActive = Boolean(d.leader_lease && d.leader_lease.is_leader);
        const leaseClass = leaseActive ? 'ok' : 'warn';
        const shieldTracked = (d.userbot_shield && d.userbot_shield.tracked_clones) || 0;
        const shieldPaused = (d.userbot_shield && d.userbot_shield.paused_count) || 0;
        statsEl.innerHTML =
          `<div class="stat-tile"><div class="stat-label">Mode</div><div class="stat-value">${escapeHtml(d.chatbot_mode)}</div></div>` +
          `<div class="stat-tile"><div class="stat-label">Leader Lease:</div><div class="stat-value ${leaseClass}">${leaseActive ? 'ACTIVE' : 'STANDBY'}</div></div>` +
          `<div class="stat-tile"><div class="stat-label">Secretary</div><div class="stat-value">${escapeHtml(d.secretary_mode)} (${escapeHtml(d.business_connections || 0)} conn)</div></div>` +
          `<div class="stat-tile"><div class="stat-label">RAM / FTS5</div><div class="stat-value">${escapeHtml(d.ram_mb || 0)} MB · ${d.fts5_enabled ? 'FTS5 ON' : 'FTS5 OFF'}</div></div>` +
          `<div class="stat-tile span-2"><div class="stat-label">Shield</div><div class="stat-value">${escapeHtml(shieldTracked)} tracked / ${escapeHtml(shieldPaused)} paused</div></div>` +
          `<div class="stat-tile span-2"><div class="stat-label">DB Priority</div><div class="stat-value">${escapeHtml(d.db_priority)}</div></div>`;
      } catch (_) {
        statsEl.innerHTML = '<div class="stat-tile span-2"><div class="stat-value warn">Could not load owner status.</div></div>';
      }
    }

    function openOwnerAdmin() {
      const modal = document.getElementById('ownerAdminModal');
      if (modal) modal.classList.add('open');
      refreshOwnerAdmin();
    }

    function closeOwnerAdmin() {
      const modal = document.getElementById('ownerAdminModal');
      if (modal) modal.classList.remove('open');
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
          if (statsEl) statsEl.innerHTML = `<div class="stat-tile span-2"><div class="stat-value warn">${escapeHtml(errText)}</div></div>`;
          return;
        }
        await refreshOwnerAdmin();
      } catch (_) {
        if (statsEl) statsEl.innerHTML = '<div class="stat-tile span-2"><div class="stat-value warn">Network error while applying control.</div></div>';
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
              resetChatRowsToGreeting('Hii! Main Anshika hoon! Nayi shuruat karte hain. Aap batao kaise ho?');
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
      }, 45);
    }

    function appendMessage(text, sender, persist = true) {
      const row = document.createElement('div');
      row.className = `msg-row ${sender}`;

      if (sender === 'anshika') {
        row.innerHTML =
          '<div class="msg-avatar"><img class="anshika-avatar" src="' + AVATAR_URL + '" alt="Anshika"></div>' +
          '<div class="msg-bubble">' + escapeHtml(text) + '<div class="msg-time">' + getCurrentTime() + '</div></div>';
        bindAvatarFallback(row.querySelector('.anshika-avatar'));
      } else {
        row.innerHTML =
          '<div class="msg-bubble">' + escapeHtml(text) + '<div class="msg-time">' + getCurrentTime() + '</div></div>';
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

    let isSending = false;
    let lastFailedText = '';
    let resetConfirmTimer = null;
    let liveCallActive = false;
    let speechRec = null;
    let micListening = false;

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
      if (btn) btn.textContent = liveCallActive ? 'Listening' : 'Voice';
      if (bar) bar.classList.toggle('active', liveCallActive);
      if (liveCallActive) {
        if (statusText) statusText.textContent = 'Voice-to-Text active — speak into your mic to send messages.';
        startMicOnce(true);
      } else {
        stopMicInput();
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
          statusText.textContent = 'Voice mic is not supported in this browser — please type below.';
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
          btn.textContent = 'Reset';
        }, 3000);
        return;
      }
      clearTimeout(resetConfirmTimer);
      btn.classList.remove('confirming');
      btn.textContent = '...';
      try {
        sessionStorage.removeItem(CHAT_STORE_KEY);
      } catch (_) {}
      let freshMsg = 'theek hai sab purani baatein bhool gayi, nayi shuruat karte hain';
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
      btn.textContent = 'Reset';
    }

    function appendRetryBubble(errMsg, failedText) {
      lastFailedText = failedText || '';
      const row = document.createElement('div');
      row.className = 'msg-row anshika retry-error-row';
      row.innerHTML =
        '<div class="msg-avatar"><img class="anshika-avatar" src="' + AVATAR_URL + '" alt="Anshika"></div>' +
        '<div class="msg-bubble">' + escapeHtml(errMsg) +
        '<div><button type="button" class="retry-btn" data-action="retryLastMessage">Retry</button></div>' +
        '<div class="msg-time">' + getCurrentTime() + '</div></div>';
      bindAvatarFallback(row.querySelector('.anshika-avatar'));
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
          const errMsg = (data && (data.reply || data.error)) || 'thoda ruk jao yaar, network busy lag raha hai';
          appendRetryBubble(errMsg, text);
        } else if (data && data.reply) {
          lastFailedText = '';
          appendAnshikaReply(data.reply);
          speakAnshikaReply(data.reply);
          if (tg?.HapticFeedback) tg.HapticFeedback.notificationOccurred('success');
        } else {
          appendAnshikaReply('main theek hu yrr, aap sunao');
        }
      } catch (_) {
        typingIndicator.classList.remove('active');
        appendRetryBubble('lagta hai connection slow hai, ek baar fir se bolo na', text);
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

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeOwnerAdmin();
    });

    const ownerModalEl = document.getElementById('ownerAdminModal');
    if (ownerModalEl) {
      ownerModalEl.addEventListener('click', (ev) => {
        if (ev.target === ownerModalEl) closeOwnerAdmin();
      });
    }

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

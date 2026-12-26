"""Telegram Markdown dashboards for API health, quota breakdown & reply mode switching."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List


_SC_TRANS = str.maketrans("abcdefghijklmnopqrstuvwxyz", "ᴀʙᴄᴅᴇғɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ")


def _sc(text: object) -> str:
    """Render display labels uniformly in small-caps Unicode (ʟᴀsᴛ aesthetic)."""
    return str(text or "").lower().translate(_SC_TRANS)


def _build_live_shield_and_surplus_block(max_left_pct: float) -> str:
    """Format live API Survival Shield, Self-Heal, Surplus Quota & Nightly Distiller block."""
    try:
        from nexichat.healing.api_shield import evaluate_surplus_quota, get_api_shield_stats
        from nexichat.healing.nightly_quota_distiller import get_nightly_distiller_snapshot
        from nexichat.healing.watchdog import get_self_heal_status

        sh, he, nd = get_api_shield_stats(), get_self_heal_status(), get_nightly_distiller_snapshot()
        sur = evaluate_surplus_quota(max_left_pct)
        sur_badge = f"🟢 {_sc('ready')} (`{sur['budget_jobs']}` {_sc('jobs/hr')})" if sur["allowed"] else f"🟡 {_sc('standby')} (`{_sc(sur['reason'])}`)"
        nd_line = f"  • {_sc('nightly distiller')}: `{_sc(nd['last_run_window'])}` (`{nd['facts_distilled_total']}` {_sc('facts')} • `{nd['junk_deleted_total']}` {_sc('junk pruned')})"
        return (
            f"\n\n🛡️ **{_sc('api survival shield & surplus quota')}:**\n"
            f"  • {_sc('zero-token saves')}: `{sh['zero_token_saves']}` | {_sc('compact prompts')}: `{sh['compact_prompts_used']}`\n"
            f"  • {_sc('spam throttles')}: `{sh['budget_throttles']}` | {_sc('self-healed circuits')}: `{he['circuits_recovered']}`\n"
            f"  • {_sc('surplus utilization')}: {sur_badge}\n"
            f"  • {_sc('surplus done')}: `{sh['surplus_jobs_completed']}` (`{sh['surplus_offline_enriched']}` {_sc('offline brain')} • `{sh['surplus_digests_built']}` {_sc('digests')})\n"
            f"{nd_line}"
        )
    except Exception:
        return ""


async def format_api_usage_dashboard(live_check: bool = True) -> str:
    """Format an interactive, clean markdown dashboard with real-time live health and quota metrics."""
    import config
    import nexichat.database.chatbot as _cb

    IST = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(IST).strftime("%I:%M:%S %p")

    stats = await _cb.get_api_usage_stats()
    raw_mode = await _cb.get_chatbot_mode()
    mode = str(raw_mode or "auto").strip().lower()
    mode_labels = {
        "auto": "🤖 ᴀᴜᴛᴏ (sᴍᴀʀᴛ ʙᴀʟᴀɴᴄɪɴɢ + ᴅʙ ғᴀʟʟʙᴀᴄᴋ)",
        "database": "🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ (ᴛᴇʟᴇɢʀᴀᴍ + ᴍᴏɴɢᴏ)",
        "api": "⚡ sᴛʀɪᴄᴛ ᴀᴘɪ ᴏɴʟʏ",
    }
    mode_display = mode_labels.get(mode, mode.upper())

    live_data = await _cb.check_live_ai_apis() if live_check else {}
    groq_info = live_data.get("groq", {})
    gemini_info = live_data.get("gemini", {})
    cf_info = live_data.get("cloudflare", {}) if live_check else (getattr(_cb, "_cf_live_health_cache", None) or {})
    waterfall_info = live_data.get("waterfall", {})
    nvidia_info = live_data.get("nvidia", {})
    mongo_info = live_data.get("mongo", {})

    groq_keys = getattr(config, "GROQ_API_KEYS", [])
    groq_key_count = len([k for k in groq_keys if k])
    gemini_keys = getattr(config, "GEMINI_API_KEYS", [])
    gemini_key_count = len([k for k in gemini_keys if k])
    cf_accounts = getattr(_cb, "_get_cloudflare_account_pairs", list)()
    cf_account_count = len(cf_accounts)

    gemini_status = gemini_info.get("status", f"🟢 {_sc('online')}")
    gemini_pool = f"🟢 {gemini_info.get('active', gemini_key_count)} / {gemini_key_count} {_sc('keys online')}" if gemini_key_count > 0 else f"⚪ {_sc('no keys')}"

    groq_status = groq_info.get("status", f"🟢 {_sc('online')}")
    groq_pool = f"🟢 {groq_info.get('active', groq_key_count)} / {groq_key_count} {_sc('keys online')}" if groq_key_count > 0 else f"⚪ {_sc('no keys')}"

    nv_count = int(stats.get("nvidia_keys", 0) or (1 if getattr(config, "NVIDIA_API_KEY", None) else 0))
    nv_calls = int(stats.get("nvidia_calls", 0) or 0)
    nv_quota = int(stats.get("nvidia_quota", 0) or 0)
    nv_used_pct = float(stats.get("nvidia_used_pct", 0.0) or 0.0)
    nv_left_pct = float(stats.get("nvidia_left_pct", 100.0) or 0.0)
    nv_status = nvidia_info.get("status", f"🟢 {_sc('online')}" if nv_count > 0 else f"⚪ {_sc('standby')}")
    nv_pool = f"🟢 {nvidia_info.get('active', nv_count)} / {nv_count} {_sc('keys online')}" if nv_count > 0 else f"⚪ {_sc('no keys')}"

    if cf_account_count <= 0:
        cf_issue = getattr(_cb, "_get_cloudflare_config_issue", lambda: "CONFIGURATION MISSING")()
        cf_status = f"⚪ {_sc('configuration missing')}"
        cf_pool = f"⚪ {_sc('not configured')} (`{cf_issue}`)" if cf_issue else f"⚪ {_sc('no accounts')}"
    elif cf_info:
        cf_status = cf_info.get("status", f"⏳ {_sc('not tested')}")
        cf_act = int(cf_info.get("active", 0) or 0)
        pool_icon = "🟢" if cf_act > 0 else "🔴"
        cf_pool = f"{pool_icon} {cf_act} / {cf_account_count} {_sc('accounts online')}"
    else:
        cf_status = f"⏳ {_sc('not tested')}"
        cf_pool = f"⏳ {cf_account_count} {_sc('accounts configured')}"

    cf_model_name = str(stats.get("cloudflare_model") or getattr(config, "CLOUDFLARE_AI_MODEL", None) or "@cf/meta/llama-3.3-70b-instruct-fp8-fast").strip()
    cf_ok_calls = int(stats.get("cloudflare_calls", 0) or 0)
    cf_quota = int(stats.get("cloudflare_quota", 0) or 0)
    cf_used_pct = float(stats.get("cloudflare_used_pct", 0.0) or 0.0)
    cf_left_pct = float(stats.get("cloudflare_left_pct", 100.0) or 0.0)
    cf_err_calls = int(stats.get("cloudflare_failed_calls", 0) or 0)
    cf_last_ts = float(stats.get("cloudflare_last_success_ts", 0.0) or 0.0)
    cf_last_ok_str = f"`{datetime.fromtimestamp(cf_last_ts, IST).strftime('%I:%M:%S %p')} {_sc('ist')}`" if cf_last_ts > 0 else f"`{_sc('n/a')}`"
    cf_last_err_raw = str(stats.get("cloudflare_last_error", "") or "").strip()
    cf_last_err_str = f"`{cf_last_err_raw[:80]}`" if cf_last_err_raw else f"`{_sc('n/a')}`"
    cf_tokens_val = int(stats.get("cloudflare_tokens", 0) or 0)
    cf_neurons_val = float(stats.get("cloudflare_neurons", 0.0) or 0.0)
    cf_tokens_str = f"`{cf_tokens_val}` {_sc('tokens')}" if (stats.get("cloudflare_has_token_data") and cf_tokens_val > 0) else f"`{_sc('n/a')}`"
    cf_neurons_str = f"`{cf_neurons_val:.1f}/{stats.get('cloudflare_neurons_quota', 0)}`" if cf_neurons_val > 0 else f"`0/{stats.get('cloudflare_neurons_quota', 0)}`"

    groq_left = stats.get("groq_left_pct", 0)
    gemini_left = stats.get("gemini_left_pct", 0)
    pool_candidates = []
    if gemini_key_count > 0:
        pool_candidates.append((gemini_left, f"{_sc('google gemini ai')} ({gemini_left}% {_sc('left')})"))
    if groq_key_count > 0:
        pool_candidates.append((groq_left, f"{_sc('groq ai engine')} ({groq_left}% {_sc('left')})"))
    if nv_count > 0:
        pool_candidates.append((nv_left_pct, f"{_sc('nvidia nim ai')} ({nv_left_pct}% {_sc('left')})"))
    if cf_account_count > 0:
        pool_candidates.append((cf_left_pct, f"{_sc('cloudflare workers ai')} ({cf_left_pct}% {_sc('left')})"))
    if pool_candidates:
        pool_candidates.sort(key=lambda x: x[0], reverse=True)
        active_priority = f"{pool_candidates[0][1]} • {_sc('all apis balanced')}"
    else:
        active_priority = _sc("free pollinations waterfall")

    mongo_status = mongo_info.get("status", f"🔴 {_sc('offline')}")
    try:
        from nexichat import nexichat

        tg_status = f"🟢 {_sc('online')} (>1000ɢʙ)" if getattr(nexichat, "is_connected", False) else f"🟡 {_sc('standby')}"
    except Exception:
        tg_status = f"🟡 {_sc('standby')}"

    slot_health = {}
    try:
        from nexichat.ai.engine import get_key_model_health_summary

        slot_health = get_key_model_health_summary()
    except Exception:
        slot_health = {}

    gem_slots_line = f"\n  • {_sc('model slots ready')}: `{slot_health['gemini_ready_slots']} / {slot_health['gemini_total_slots']}`" if slot_health.get("gemini_total_slots") else ""
    groq_slots_line = ""
    if slot_health.get("groq_total_slots"):
        groq_hint = f" ({_sc('min req rem')}: `{int(slot_health['groq_min_req_rem'])}`)" if slot_health.get("groq_min_req_rem") is not None else ""
        groq_slots_line = f"\n  • {_sc('model slots ready')}: `{slot_health['groq_ready_slots']} / {slot_health['groq_total_slots']}`{groq_hint}"

    per_key = _cb.get_per_key_usage_breakdown()
    per_key_sections: List[str] = []
    for prov_k, title_lbl in (
        ("gemini", _sc("gemini keys")),
        ("groq", _sc("groq keys")),
        ("nvidia", _sc("nvidia keys")),
        ("cloudflare", _sc("cloudflare accounts")),
    ):
        items = per_key.get(prov_k) or []
        if not items:
            continue
        lines = [f"🔑 **{title_lbl}:**"]
        for it in items[:12]:
            st_em = "❄️" if it["cooling"] else ("⚠️" if it["used_pct"] >= 80.0 else "🟢")
            lbl = it.get("account_mask", it["mask"]) if prov_k == "cloudflare" else it["mask"]
            lines.append(f"  {st_em} `#{it['index']} {lbl}`: `{it['used']}/{it['limit']}` (`{it['remaining']}` {_sc('left')} • `{it['used_pct']}%`)")
        if len(items) > 12:
            lines.append(f"  _...{_sc('and')} {len(items) - 12} {_sc('more keys')}_")
        per_key_sections.append("\n".join(lines))
    per_key_block = ("\n\n" + "\n".join(per_key_sections)) if per_key_sections else ""

    tot_q = int(stats.get("total_daily_quota", 0) or 0)
    tot_rem = int(stats.get("total_remaining_quota", 0) or 0)
    tot_left_p = float(stats.get("total_left_pct", 100.0) or 0.0)
    tot_pool_line = (
        f"🔋 **{_sc('total daily quota pool')}:** `{tot_rem} / {tot_q}` {_sc('left')} (`{tot_left_p}%` {_sc('left')})\n"
        if tot_q > 0 else ""
    )

    _wf_default = f"🔴 {_sc('offline')}"
    _wf_status = waterfall_info.get("status", _wf_default)
    _cf_list_trim = _sc("list trimmed cleanly for telegram limit")

    text_out = (
        f"📊 **{_sc('live ai api usage & health')}**\n\n"
        f"👑 **{_sc('creator')}:** {_sc('amrit raj')} (@Villanns)\n"
        f"📅 **{_sc('date (utc)')}:** `{stats.get('date', 0)}`\n"
        f"⚙️ **{_sc('active mode')}:** {mode_display}\n"
        f"🔄 **{_sc('smart priority')}:** 🟢 {active_priority}\n"
        f"{tot_pool_line}"
        f"⏱️ **{_sc('last checked')}:** `{now_ist}` {_sc('ist (live)')}\n\n"
        f"✦ **{_sc('google gemini ai')}:** ({_sc('multi-key balanced')})\n"
        f"  • {_sc('live status')}: {gemini_status}\n"
        f"  • {_sc('active pool')}: {gemini_pool}{gem_slots_line}\n"
        f"  • {_sc('used today')}: `{stats.get('gemini_calls', 0)}` / `{stats.get('gemini_quota', 0)}` {_sc('requests')} (`{max(0, stats.get('gemini_quota', 0) - stats.get('gemini_calls', 0))}` {_sc('left')})\n"
        f"  • {_sc('quota')}: `{stats.get('gemini_used_pct', 0)}%` {_sc('used')}  |  `{stats.get('gemini_left_pct', 0)}%` {_sc('left')}\n\n"
        f"✦ **{_sc('groq ai engine')}:** ({_sc('llama / qwen lpu')} ⚡)\n"
        f"  • {_sc('live status')}: {groq_status}\n"
        f"  • {_sc('active pool')}: {groq_pool}{groq_slots_line}\n"
        f"  • {_sc('used today')}: `{stats.get('groq_calls', 0)}` / `{stats.get('groq_quota', 0)}` {_sc('requests')} (`{max(0, stats.get('groq_quota', 0) - stats.get('groq_calls', 0))}` {_sc('left')})\n"
        f"  • {_sc('quota')}: `{stats.get('groq_used_pct', 0)}%` {_sc('used')}  |  `{stats.get('groq_left_pct', 0)}%` {_sc('left')}\n\n"
        f"✦ **{_sc('nvidia nim ai')}:**\n"
        f"  • {_sc('live status')}: {nv_status} | {_sc('pool')}: {nv_pool}\n"
        f"  • {_sc('used today')}: `{nv_calls}` / `{nv_quota}` {_sc('requests')} (`{max(0, nv_quota - nv_calls)}` {_sc('left')})\n"
        f"  • {_sc('quota')}: `{nv_used_pct}%` {_sc('used')}  |  `{nv_left_pct}%` {_sc('left')}\n\n"
        f"✦ **{_sc('cloudflare workers ai')}:**\n"
        f"  • {_sc('live status')}: {cf_status}\n"
        f"  • {_sc('active pool')}: {cf_pool}\n"
        f"  • {_sc('model')}: `{cf_model_name}`\n"
        f"  • {_sc('used today')}: `{cf_ok_calls}` / `{cf_quota}` {_sc('requests')} (`{cf_err_calls}` {_sc('failed')})\n"
        f"  • {_sc('quota')}: `{cf_used_pct}%` {_sc('used')}  |  `{cf_left_pct}%` {_sc('left')} | {_sc('neurons')}: {cf_neurons_str}\n"
        f"  • {_sc('last success')}: {cf_last_ok_str} | {_sc('last error')}: {cf_last_err_str}\n"
        f"  • {_sc('token usage')}: {cf_tokens_str}\n\n"
        f"✦ **{_sc('free waterfall ai')}:** {_wf_status} (`{stats.get('waterfall_calls', 0)}` {_sc('requests')})\n"
        f"✦ **{_sc('total ai queries')}:** `{stats.get('total_calls', 0)}` {_sc('requests')}\n\n"
        f"✦ **{_sc('extra provider pools')}:**\n"
        f"  • {_sc('cerebras keys')}: `{len([k for k in getattr(config, 'CEREBRAS_API_KEYS', []) if k])}` (`{stats.get('cerebras_calls', 0)}` {_sc('req')}) | "
        f"{_sc('mistral keys')}: `{len([k for k in getattr(config, 'MISTRAL_API_KEYS', []) if k])}` (`{stats.get('mistral_calls', 0)}` {_sc('req')}) | "
        f"{_sc('openrouter keys')}: `{len([k for k in getattr(config, 'OPENROUTER_API_KEYS', []) if k])}` (`{stats.get('openrouter_calls', 0)}` {_sc('req')})\n\n"
        f"✦ **{_sc('database fallback status')}:**\n"
        f"  • {_sc('mongodb atlas')}: {mongo_status}\n"
        f"  • {_sc('telegram cloud')}: {tg_status}\n"
        f"  • {_sc('db fallback triggers')}: `{stats.get('db_fallback_calls', 0)}`"
        f"{_build_live_shield_and_surplus_block(max(stats.get('gemini_left_pct', 0), stats.get('groq_left_pct', 0)))}"
        f"{per_key_block}"
    )
    if len(text_out) > 3950:
        text_out = text_out[:3900].rstrip() + f"\n_...({_cf_list_trim})_"
    return text_out


async def format_mode_dashboard():
    """Format the interactive mode control dashboard and buttons for owner/sudoers."""
    import nexichat.database.chatbot as _cb
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    raw_mode = await _cb.get_chatbot_mode()
    mode = str(raw_mode or "auto").strip().lower()
    auto_check, db_check, api_check = (" ✅" if mode == "auto" else ""), (" ✅" if mode == "database" else ""), (" ✅" if mode == "api" else "")

    btn = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"🤖 ᴀᴜᴛᴏ ᴍᴏᴅᴇ (ᴀᴘɪ + ᴅʙ){auto_check}", callback_data="cb_mode_auto")],
        [InlineKeyboardButton(f"🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ (ᴛᴇʟᴇɢʀᴀᴍ + ᴍᴏɴɢᴏ){db_check}", callback_data="cb_mode_database")],
        [InlineKeyboardButton(f"⚡ sᴛʀɪᴄᴛ ᴀᴘɪ ᴏɴʟʏ{api_check}", callback_data="cb_mode_api")],
        [InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")],
    ])

    mode_descriptions = {
        "auto": "🟢 **ᴀᴜᴛᴏ ᴍᴏᴅᴇ (ʀᴇᴄᴏᴍᴍᴇɴᴅᴇᴅ)**: ʟɪᴠᴇ ᴀɪ ᴀᴘɪs (ɢᴇᴍɪɴɪ / ɢʀᴏǫ / ɴᴠɪᴅɪᴀ / ᴄʟᴏᴜᴅғʟᴀʀᴇ -> ғʀᴇᴇ ᴡᴀᴛᴇʀғᴀʟʟ) ǫᴜᴏᴛᴀ-ʙᴀʟᴀɴᴄᴇᴅ ᴜsᴇᴅ ғɪʀsᴛ. ᴡʜᴇɴ ᴀᴘɪ ǫᴜᴏᴛᴀs ʜɪᴛ ʟɪᴍɪᴛ, ᴀᴜᴛᴏᴍᴀᴛɪᴄᴀʟʟʏ sᴡɪᴛᴄʜᴇs ᴛᴏ ᴛᴇʟᴇɢʀᴀᴍ ᴄʟᴏᴜᴅ & ᴍᴏɴɢᴏᴅʙ ᴅᴀᴛᴀʙᴀsᴇ!",
        "database": "🗄️ **ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ ᴍᴏᴅᴇ**: ᴢᴇʀᴏ ᴀᴘɪ ᴄʀᴇᴅɪᴛ ᴜsᴀɢᴇ. sᴛʀɪᴄᴛʟʏ sᴇᴀʀᴄʜᴇs ᴀɴᴅ ʀᴇᴘʟɪᴇs ғʀᴏᴍ ᴛᴇʟᴇɢʀᴀᴍ ᴄʟᴏᴜᴅ ᴄʜᴀɴɴᴇʟ ᴀɴᴅ ᴍᴏɴɢᴏᴅʙ ᴅᴀᴛᴀʙᴀsᴇ!",
        "api": "⚡ **sᴛʀɪᴄᴛ ᴀᴘɪ ᴏɴʟʏ ᴍᴏᴅᴇ**: sᴛʀɪᴄᴛʟʏ ʀᴇᴘʟɪᴇs ғʀᴏᴍ ʟɪᴠᴇ ᴀɪ ᴀᴘɪs. ɴᴇᴠᴇʀ ᴜsᴇs ᴅᴀᴛᴀʙᴀsᴇ ғᴀʟʟʙᴀᴄᴋ.",
    }

    text = (
        f"⚙️ **ᴄʜᴀᴛʙᴏᴛ ʀᴇᴘʟʏ sᴏᴜʀᴄᴇ ᴄᴏɴᴛʀᴏʟ**\n\n"
        f"✦ **ᴄᴜʀʀᴇɴᴛ ᴀᴄᴛɪᴠᴇ ᴍᴏᴅᴇ:** `{mode.upper()}`\n\n"
        f"{mode_descriptions.get(mode, '')}\n\n"
        f"✦ **ʀᴇᴘʟʏ ᴏᴘᴛɪᴏɴs:**\n"
        f"• **ᴀᴜᴛᴏ (ᴀᴘɪ + ᴅʙ ғᴀʟʟʙᴀᴄᴋ)** - ᴀᴘɪs ғɪʀsᴛ, ᴀᴜᴛᴏ ᴅʙ ғᴀʟʟʙᴀᴄᴋ ᴡʜᴇɴ ǫᴜᴏᴛᴀ ᴇɴᴅs\n"
        f"• **ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ** - 100% ғʀᴇᴇ ᴛᴇʟᴇɢʀᴀᴍ ᴄʟᴏᴜᴅ + ᴍᴏɴɢᴏᴅʙ ᴀɴsᴡᴇʀs\n"
        f"• **sᴛʀɪᴄᴛ ᴀᴘɪ ᴏɴʟʏ** - ᴇxᴛᴇʀɴᴀʟ ᴀᴘɪs ᴏɴʟʏ\n\n"
        f"ᴛᴀᴘ ᴀɴʏ ʙᴜᴛᴛᴏɴ ʙᴇʟᴏᴡ ᴛᴏ ᴄʜᴀɴɢᴇ ʀᴇᴘʟʏ sᴏᴜʀᴄᴇ ɪɴsᴛᴀɴᴛʟʏ:"
    )
    return text, btn

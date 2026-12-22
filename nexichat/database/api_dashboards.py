"""Telegram Markdown dashboards for API health, quota breakdown & reply mode switching."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List


def _build_live_shield_and_surplus_block(max_left_pct: float) -> str:
    """Format live API Survival Shield, Self-Heal circuit recovery, and Surplus Quota utilization block."""
    try:
        from nexichat.healing.api_shield import evaluate_surplus_quota, get_api_shield_stats
        from nexichat.healing.watchdog import get_self_heal_status

        sh = get_api_shield_stats()
        he = get_self_heal_status()
        sur = evaluate_surplus_quota(max_left_pct)
        sur_badge = f"🟢 ʀᴇᴀᴅʏ (`{sur['budget_jobs']}` jobs/hr)" if sur["allowed"] else f"🟡 sᴛᴀɴᴅʙʏ (`{sur['reason']}`)"
        return (
            f"\n\n🛡️ **ᴀᴘɪ sᴜʀᴠɪᴠᴀʟ sʜɪᴇʟᴅ & sᴜᴘʟᴜs ǫᴜᴏᴛᴀ:**\n"
            f"  • Zero-Token Saves: `{sh['zero_token_saves']}` | Compact Prompts: `{sh['compact_prompts_used']}`\n"
            f"  • Spam Throttles: `{sh['budget_throttles']}` | Self-Healed Circuits: `{he['circuits_recovered']}`\n"
            f"  • Surplus Utilization: {sur_badge}\n"
            f"  • Surplus Done: `{sh['surplus_jobs_completed']}` (`{sh['surplus_offline_enriched']}` offline brain • `{sh['surplus_digests_built']}` digests)"
        ).replace("sᴜᴘʟᴜs", "sᴜʀᴘʟᴜs")
    except Exception:
        return ""


async def format_api_usage_dashboard(live_check: bool = True) -> str:
    """Format an interactive, clean markdown dashboard with real-time live health and quota metrics."""
    import config
    import nexichat.database.chatbot as _cb

    IST = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(IST).strftime("%I:%M:%S %p")

    stats = await _cb.get_api_usage_stats()
    mode = await _cb.get_chatbot_mode()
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
    cf_accounts = getattr(_cb, "_get_cloudflare_account_pairs", lambda: [])()
    cf_account_count = len(cf_accounts)

    gemini_status = gemini_info.get("status", "🟢 ᴏɴʟɪɴᴇ")
    gemini_pool = f"🟢 {gemini_info.get('active', gemini_key_count)} / {gemini_key_count} Keys Online" if gemini_key_count > 0 else "⚪ ɴᴏ ᴋᴇʏs"

    groq_status = groq_info.get("status", "🟢 ᴏɴʟɪɴᴇ")
    groq_pool = f"🟢 {groq_info.get('active', groq_key_count)} / {groq_key_count} Keys Online" if groq_key_count > 0 else "⚪ ɴᴏ ᴋᴇʏs"

    if cf_account_count <= 0:
        cf_issue = getattr(_cb, "_get_cloudflare_config_issue", lambda: "CONFIGURATION MISSING")()
        cf_status = "⚪ CONFIGURATION MISSING"
        cf_pool = f"⚪ Not Configured (`{cf_issue}`)" if cf_issue else "⚪ ɴᴏ ᴀᴄᴄᴏᴜɴᴛs"
    elif cf_info:
        cf_status = cf_info.get("status", "⏳ NOT TESTED")
        cf_act = int(cf_info.get("active", 0) or 0)
        pool_icon = "🟢" if cf_act > 0 else "🔴"
        cf_pool = f"{pool_icon} {cf_act} / {cf_account_count} Accounts Online"
    else:
        cf_status = "⏳ NOT TESTED"
        cf_pool = f"⏳ {cf_account_count} Account(s) Configured (Tap Refresh to test)"

    cf_model_name = str(stats.get("cloudflare_model") or getattr(config, "CLOUDFLARE_AI_MODEL", None) or "@cf/meta/llama-3.3-70b-instruct-fp8-fast").strip()
    cf_ok_calls = int(stats.get("cloudflare_calls", 0) or 0)
    cf_err_calls = int(stats.get("cloudflare_failed_calls", 0) or 0)
    cf_last_ts = float(stats.get("cloudflare_last_success_ts", 0.0) or 0.0)
    cf_last_ok_str = f"`{datetime.fromtimestamp(cf_last_ts, IST).strftime('%I:%M:%S %p')} ɪsᴛ`" if cf_last_ts > 0 else "`N/A`"
    cf_last_err_raw = str(stats.get("cloudflare_last_error", "") or "").strip()
    cf_last_err_str = f"`{cf_last_err_raw[:80]}`" if cf_last_err_raw else "`N/A`"
    cf_tokens_val = int(stats.get("cloudflare_tokens", 0) or 0)
    cf_tokens_str = f"`{cf_tokens_val}` tokens" if (stats.get("cloudflare_has_token_data") and cf_tokens_val > 0) else "`N/A`"

    groq_left = stats["groq_left_pct"]
    gemini_left = stats["gemini_left_pct"]
    if gemini_key_count > 0 and (groq_key_count == 0 or gemini_left >= groq_left):
        active_priority = f"Google Gemini AI ({gemini_left}% left)"
    elif groq_key_count > 0:
        active_priority = f"Groq AI Engine ({groq_left}% left)"
    elif getattr(config, "NVIDIA_API_KEY", None):
        active_priority = "NVIDIA NIM AI Engine"
    elif cf_account_count > 0:
        active_priority = f"Cloudflare Workers AI ({cf_account_count} Accounts)"
    else:
        active_priority = "Free Pollinations Waterfall"

    mongo_status = mongo_info.get("status", "🔴 ᴏғғʟɪɴᴇ")
    try:
        from nexichat import nexichat

        tg_status = "🟢 ᴏɴʟɪɴᴇ (>1000ɢʙ)" if getattr(nexichat, "is_connected", False) else "🟡 sᴛᴀɴᴅʙʏ"
    except Exception:
        tg_status = "🟡 sᴛᴀɴᴅʙʏ"

    slot_health = {}
    try:
        from nexichat.ai.engine import get_key_model_health_summary

        slot_health = get_key_model_health_summary()
    except Exception:
        slot_health = {}

    gem_slots_line = f"\n  • Model Slots Ready: `{slot_health['gemini_ready_slots']} / {slot_health['gemini_total_slots']}`" if slot_health.get("gemini_total_slots") else ""
    groq_slots_line = ""
    if slot_health.get("groq_total_slots"):
        groq_hint = f" (min req rem: `{int(slot_health['groq_min_req_rem'])}`)" if slot_health.get("groq_min_req_rem") is not None else ""
        groq_slots_line = f"\n  • Model Slots Ready: `{slot_health['groq_ready_slots']} / {slot_health['groq_total_slots']}`{groq_hint}"

    per_key = _cb.get_per_key_usage_breakdown()
    per_key_sections: List[str] = []
    for prov_k, title_lbl in (("gemini", "Gemini Keys"), ("groq", "Groq Keys"), ("nvidia", "NVIDIA Keys"), ("cloudflare", "Cloudflare Accounts")):
        items = per_key.get(prov_k) or []
        if not items:
            continue
        lines = [f"🔑 **{title_lbl}:**"]
        for it in items[:12]:
            st_em = "❄️" if it["cooling"] else ("⚠️" if it["used_pct"] >= 80.0 else "🟢")
            if prov_k == "cloudflare":
                lines.append(f"  {st_em} `#{it['index']} {it.get('account_mask', it['mask'])}`: `{it['used']}` calls today")
            else:
                lines.append(f"  {st_em} `#{it['index']} {it['mask']}`: `{it['used']}/{it['limit']}` (`{it['remaining']}` left • `{it['used_pct']}%`)")
        if len(items) > 12:
            lines.append(f"  _...and {len(items) - 12} more keys_")
        per_key_sections.append("\n".join(lines))
    per_key_block = ("\n\n" + "\n".join(per_key_sections)) if per_key_sections else ""

    text_out = (
        f"📊 **ʟɪᴠᴇ ᴀɪ ᴀᴘɪ ᴜsᴀɢᴇ & ʜᴇᴀʟᴛʜ**\n\n"
        f"👑 **ᴄʀᴇᴀᴛᴏʀ:** ᴀᴍʀɪᴛ ʀᴀᴊ (@Villanns)\n"
        f"📅 **ᴅᴀᴛᴇ (ᴜᴛᴄ):** `{stats['date']}`\n"
        f"⚙️ **ᴀᴄᴛɪᴠᴇ ᴍᴏᴅᴇ:** {mode_display}\n"
        f"🔄 **sᴍᴀʀᴛ ᴘʀɪᴏʀɪᴛʏ:** 🟢 {active_priority}\n"
        f"⏱️ **ʟᴀsᴛ ᴄʜᴇᴄᴋᴇᴅ:** `{now_ist}` ɪsᴛ (ʟɪᴠᴇ)\n\n"
        f"✦ **ɢᴏᴏɢʟᴇ ɢᴇᴍɪɴɪ ᴀɪ:** (ᴍᴜʟᴛɪ-ᴋᴇʏ ʙᴀʟᴀɴᴄᴇᴅ)\n"
        f"  • Live Status: {gemini_status}\n"
        f"  • Active Pool: {gemini_pool}{gem_slots_line}\n"
        f"  • Used Today: `{stats['gemini_calls']}` / `{stats['gemini_quota']}` requests (`{max(0, stats['gemini_quota'] - stats['gemini_calls'])}` left)\n"
        f"  • Quota: `{stats['gemini_used_pct']}%` used  |  `{stats['gemini_left_pct']}%` left\n\n"
        f"✦ **ɢʀᴏǫ ᴀɪ ᴇɴɢɪɴᴇ:** (ʟʟᴀᴍᴀ / ǫᴡᴇɴ ʟᴘᴜ ⚡)\n"
        f"  • Live Status: {groq_status}\n"
        f"  • Active Pool: {groq_pool}{groq_slots_line}\n"
        f"  • Used Today: `{stats['groq_calls']}` / `{stats['groq_quota']}` requests (`{max(0, stats['groq_quota'] - stats['groq_calls'])}` left)\n"
        f"  • Quota: `{stats['groq_used_pct']}%` used  |  `{stats['groq_left_pct']}%` left\n\n"
        f"✦ **ɴᴠɪᴅɪᴀ ɴɪᴍ ᴀɪ:** {nvidia_info.get('status', '⚪ sᴛᴀɴᴅʙʏ')} (`{stats['nvidia_calls']}` requests)\n"
        f"✦ **ᴄʟᴏᴜᴅғʟᴀʀᴇ ᴡᴏʀᴋᴇʀs ᴀɪ (CLOUDFLARE WORKERS AI):**\n"
        f"  • Live Status: {cf_status}\n"
        f"  • Active Pool: {cf_pool}\n"
        f"  • Model: `{cf_model_name}`\n"
        f"  • Requests: `{cf_ok_calls}` success | `{cf_err_calls}` failed\n"
        f"  • Last Success: {cf_last_ok_str} | Last Error: {cf_last_err_str}\n"
        f"  • Token Usage: {cf_tokens_str}\n"
        f"✦ **ғʀᴇᴇ ᴡᴀᴛᴇʀғᴀʟʟ ᴀɪ:** {waterfall_info.get('status', '🔴 ᴏғғʟɪɴᴇ')} (`{stats['waterfall_calls']}` requests)\n"
        f"✦ **ᴛᴏᴛᴀʟ ᴀɪ ǫᴜᴇʀɪᴇs:** `{stats['total_calls']}` requests\n\n"
        f"✦ **ᴇxᴛʀᴀ ᴘʀᴏᴠɪᴅᴇʀ ᴘᴏᴏʟs:**\n"
        f"  • Cerebras Keys: `{len([k for k in getattr(config, 'CEREBRAS_API_KEYS', []) if k])}` | "
        f"Mistral Keys: `{len([k for k in getattr(config, 'MISTRAL_API_KEYS', []) if k])}` | "
        f"OpenRouter Keys: `{len([k for k in getattr(config, 'OPENROUTER_API_KEYS', []) if k])}`\n\n"
        f"✦ **ᴅᴀᴛᴀʙᴀsᴇ ғᴀʟʟʙᴀᴄᴋ sᴛᴀᴛᴜs:**\n"
        f"  • MongoDB Atlas: {mongo_status}\n"
        f"  • Telegram Cloud: {tg_status}\n"
        f"  • DB Fallback Triggers: `{stats['db_fallback_calls']}`"
        f"{_build_live_shield_and_surplus_block(max(stats['gemini_left_pct'], stats['groq_left_pct']))}"
        f"{per_key_block}"
    )
    if len(text_out) > 3950:
        text_out = text_out[:3900].rstrip() + "\n_...(list trimmed cleanly for Telegram limit)_"
    return text_out


async def format_mode_dashboard():
    """Format the interactive mode control dashboard and buttons for owner/sudoers."""
    import nexichat.database.chatbot as _cb
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    mode = await _cb.get_chatbot_mode()
    auto_check = " ✅" if mode == "auto" else ""
    db_check = " ✅" if mode == "database" else ""
    api_check = " ✅" if mode == "api" else ""

    btn = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"🤖 ᴀᴜᴛᴏ ᴍᴏᴅᴇ (ᴀᴘɪ + ᴅʙ){auto_check}", callback_data="cb_mode_auto")],
        [InlineKeyboardButton(f"🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ (ᴛᴇʟᴇɢʀᴀᴍ + ᴍᴏɴɢᴏ){db_check}", callback_data="cb_mode_database")],
        [InlineKeyboardButton(f"⚡ sᴛʀɪᴄᴛ ᴀᴘɪ ᴏɴʟʏ{api_check}", callback_data="cb_mode_api")],
        [InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")],
    ])

    mode_descriptions = {
        "auto": "🟢 **ᴀᴜᴛᴏ ᴍᴏᴅᴇ (ʀᴇᴄᴏᴍᴍᴇɴᴅᴇᴅ)**: ʟɪᴠᴇ ᴀɪ ᴀᴘɪs (ɢʀᴏǫ -> ɢᴇᴍɪɴɪ -> ɴᴠɪᴅɪᴀ ɴɪᴍ -> ғʀᴇᴇ ᴡᴀᴛᴇʀғᴀʟʟ) ᴜsᴇᴅ ғɪʀsᴛ. ᴡʜᴇɴ ᴀᴘɪ ǫᴜᴏᴛᴀs ʜɪᴛ ʟɪᴍɪᴛ, ᴀᴜᴛᴏᴍᴀᴛɪᴄᴀʟʟʏ sᴡɪᴛᴄʜᴇs ᴛᴏ ᴛᴇʟᴇɢʀᴀᴍ ᴄʟᴏᴜᴅ & ᴍᴏɴɢᴏᴅʙ ᴅᴀᴛᴀʙᴀsᴇ!",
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

#!/usr/bin/env python3
# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT - PYROGRAM V2 STRING SESSION GENERATOR
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
# ---------------------------------------------------------------------------------
"""
Interactive CLI Script to generate a secure Pyrogram v2 (64-bit) String Session
for VIP Reaction Bot ID Clone feature.
"""

import asyncio
import os
import sys

# Official credentials or custom from environment
DEFAULT_API_ID = int(os.getenv("API_ID") or 0)
DEFAULT_API_HASH = (os.getenv("API_HASH") or "").strip()

BANNER = r"""
╔═══════════════════════════════════════════════════════════════════════════╗
║            VIP REACTION BOT - PYROGRAM V2 SESSION GENERATOR               ║
║              Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.║
╠═══════════════════════════════════════════════════════════════════════════╣
║  • Framework  : Kurigram / Pyrogram v2 (64-Bit Clean Session)             ║
║  • Target     : VIP Reaction & AI Chatbot ID Clone Engine                 ║
║  • Security   : 100% In-Memory (No Session File Saved on Disk)           ║
╚═══════════════════════════════════════════════════════════════════════════╝
"""


async def generate_session():
    print(BANNER)
    print("ℹ️  This script generates a genuine Pyrogram v2 String Session.")
    print("   The session string will also be sent directly to your Telegram 'Saved Messages'!\n")

    try:
        from pyrogram import Client
    except ImportError:
        print("❌ Kurigram/Pyrogram is not installed! Run: pip install kurigram")
        sys.exit(1)

    while True:
        prompt_id = f"Enter API_ID [Press Enter for env: {DEFAULT_API_ID}]: " if DEFAULT_API_ID > 0 else "Enter API_ID (from https://my.telegram.org): "
        api_id_in = input(prompt_id).strip()
        if not api_id_in and DEFAULT_API_ID > 0:
            api_id = DEFAULT_API_ID
            break
        if api_id_in.isdigit() and int(api_id_in) > 0:
            api_id = int(api_id_in)
            break
        print("❌ API_ID must be a positive integer. Try again.")

    while True:
        prompt_hash = "Enter API_HASH [Press Enter for env]: " if DEFAULT_API_HASH else "Enter API_HASH (from https://my.telegram.org): "
        api_hash_in = input(prompt_hash).strip()
        api_hash = api_hash_in or DEFAULT_API_HASH
        if api_hash:
            break
        print("❌ API_HASH is required. Get it from https://my.telegram.org.")

    print("\n⏳ Initializing in-memory client...")
    print("📲 You will be asked for your phone number (+countrycode number) and OTP code.")
    print("🔒 If you have 2-Step Verification (Two-Factor Password), enter it when prompted.\n")

    client = Client(
        name=":memory:",
        api_id=api_id,
        api_hash=api_hash,
        in_memory=True
    )

    async with client:
        session_str = await client.export_session_string()
        me = await client.get_me()

        user_tag = f"@{me.username}" if me.username else me.first_name
        saved_msg = (
            f"✦ **VIP REACTION BOT - PYROGRAM V2 SESSION** ✦\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 **Account:** {me.first_name} ({user_tag})\n"
            f"🆔 **User ID:** `{me.id}`\n"
            f"🔑 **String Session:**\n`{session_str}`\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"⚠️ **SECURITY WARNING:** Never share this session string with anyone!\n\n"
            f"🚀 **How to activate ID Clone:** Send this command in bot Private DM:\n"
            f"`/idclone {session_str}`"
        )

        try:
            await client.send_message("me", saved_msg)
            sent_to_saved = True
        except Exception:
            sent_to_saved = False

        print("\n" + "═" * 70)
        print("🎉 SUCCESS! String Session generated successfully!")
        print(f"👤 Account : {me.first_name} (ID: {me.id} | {user_tag})")
        if sent_to_saved:
            print("📬 Delivery: Sent to your Telegram 'Saved Messages'! Copy it from there for DM `/idclone`.")
        else:
            print(f"\n🔑 YOUR STRING SESSION:\n\n{session_str}\n")
        print("🔒 Keep your session secret and send `/idclone <session>` ONLY in Bot DM.")
        print("═" * 70 + "\n")


if __name__ == "__main__":
    try:
        asyncio.run(generate_session())
    except (KeyboardInterrupt, SystemExit):
        print("\n🛑 Session generation cancelled by user.")
    except Exception as e:
        print(f"\n❌ Error during session generation: {e}")

#!/usr/bin/env python3
"""
Interactive CLI Script to generate a Pyrogram v2 (64-bit) String Session
for VIP Reaction Bot ID Clone feature (N4-40 hardened).
"""

import asyncio
import sys
import getpass
import os


def _parse_default_api_id() -> int:
    raw = (os.getenv("API_ID") or "").strip()
    try:
        val = int(raw) if raw else 0
        return val if val > 0 else 0
    except ValueError:
        return 0


DEFAULT_API_ID = _parse_default_api_id()
DEFAULT_API_HASH = (os.getenv("API_HASH") or "").strip()

BANNER = r"""
╔═══════════════════════════════════════════════════════════════════════════╗
║            VIP REACTION BOT - PYROGRAM V2 SESSION GENERATOR               ║
╠═══════════════════════════════════════════════════════════════════════════╣
║  • Framework  : Kurigram / Pyrogram v2 (64-Bit Clean Session)             ║
║  • Security   : 100% In-Memory (No Session File Saved on Disk)            ║
╚═══════════════════════════════════════════════════════════════════════════╝
"""


async def generate_session(*, reveal: bool = False) -> int:
    print(BANNER)
    print("ℹ️  This script generates a Pyrogram v2 String Session in memory.")

    try:
        from pyrogram import Client
    except ImportError:
        print("❌ Kurigram/Pyrogram is not installed! Run: pip install kurigram")
        return 1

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
        prompt_hash = "Enter API_HASH [hidden, Press Enter for env]: " if DEFAULT_API_HASH else "Enter API_HASH [hidden] (from https://my.telegram.org): "
        api_hash_in = getpass.getpass(prompt_hash).strip()
        api_hash = api_hash_in or DEFAULT_API_HASH
        if api_hash:
            break
        print("❌ API_HASH is required. Get it from https://my.telegram.org.")

    print("\n⏳ Initializing in-memory client...")
    client = Client(
        name=":memory:",
        api_id=api_id,
        api_hash=api_hash,
        in_memory=True,
    )

    async with client:
        session_str = await client.export_session_string()
        me = await client.get_me()
        user_tag = f"@{me.username}" if me.username else (me.first_name or "User")

        print("\n" + "═" * 70)
        print("🎉 SUCCESS! String Session generated!")
        print(f"👤 Account : {me.first_name} (ID: {me.id} | {user_tag})")
        print("⚠️  For security, the session is NOT automatically sent to Saved Messages.")
        send_opt = input("Send session to Telegram Saved Messages? [y/N]: ").strip().lower()
        if send_opt in ("y", "yes"):
            try:
                await client.send_message(
                    "me",
                    f"🔑 **Pyrogram v2 Session** (delete this message immediately after running `/idclone`):\n`{session_str}`",
                )
                print("📬 Sent to Saved Messages — delete that message immediately after using `/idclone`.")
            except Exception as exc:
                print(f"⚠️ Could not send to Saved Messages: {exc}")
                if reveal:
                    print(f"\n🔑 YOUR STRING SESSION (clear terminal scrollback after copying):\n\n{session_str}\n")
                else:
                    masked = "***redacted***"
                    print(f"\n🔒 Session generated (masked: {masked}). Re-run with --reveal to print to stdout, or write to a 0600 file.")
        else:
            if reveal:
                print(f"\n🔑 YOUR STRING SESSION (clear terminal scrollback after copying):\n\n{session_str}\n")
            else:
                import os as _os, tempfile as _tf
                fd, spath = _tf.mkstemp(prefix="nexichat_session_", suffix=".txt")
                _os.chmod(spath, 0o600)
                with _os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(session_str + "\n")
                masked = "***redacted***"
                print(f"\n🔒 Session saved with 0600 permissions to: {spath} (preview: {masked})")
                print("   Delete this file after running `/idclone`. Pass `--reveal` only if you want stdout output.")
        print("🔒 Send `/idclone <session>` ONLY in Bot Private DM.")
        print("═" * 70 + "\n")
    return 0


if __name__ == "__main__":
    try:
        rc = asyncio.run(generate_session(reveal=('--reveal' in sys.argv or '--print' in sys.argv)))
        raise SystemExit(rc)
    except KeyboardInterrupt:
        print("\n🛑 Session generation cancelled by user.")
        raise SystemExit(130)
    except SystemExit:
        raise
    except Exception as e:
        print(f"\n❌ Error during session generation: {e}")
        raise SystemExit(1)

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
  Ye module Instagram AI Userbot ko manage karta hai!
  
Kaise kaam karta hai?
  1. Login & Session Caching:
     - User ke credentials se login karta hai aur session settings ko 
       `cache/ig_session.json` me safely cache kar leta hai.
     - Agli baar restart hone par cached session reuse hota hai, jisse bar bar
       Instagram login / 2FA checkpoint trigger na ho.
  2. Safety Delays & Anti-Ban Rate Limiter:
     - Har 15-20 seconds ke interval par unread DMs poll karta hai.
     - Reply bhejne se pehle 2-4 seconds ka natural human delay rakhta hai.
     - Instagram checkpoint / challenge ya rate-limit hone par clear logs deta hai.
  3. AI Brain Integration:
     - Naye incoming text message ko seedha Anshika AI (`generate_conversational_response`)
       se connect karta hai aur sweet & friendly reply bhejta hai.
================================================================================
"""

import os
import json
import time
import uuid
import random
import asyncio
import logging
from collections import deque
from typing import Optional, Dict, Any, Set, Deque, List

try:
    from nexichat.modules.helpers.ai import (
        generate_conversational_response,
        _generate_smart_offline_reply,
    )
except ImportError:
    generate_conversational_response = None
    _generate_smart_offline_reply = None

try:
    from nexichat.core.chat_flow import split_human_bubbles
except ImportError:
    def split_human_bubbles(response_text: str):
        raw = str(response_text or "").strip()
        if "||" not in raw:
            return [raw] if raw else []
        parts = [p.strip() for p in raw.split("||") if p and p.strip()]
        return [parts[0], " ".join(parts[1:]).strip()] if len(parts) > 1 else [raw.replace("||", " ").strip()]

import config

LOGGER = logging.getLogger("nexichat.instagram")




try:
    from instagram_private_api import (
        Client,
        ClientCompatPatch,
        ClientError,
        ClientLoginError,
        ClientLoginRequiredError,
        ClientCookieExpiredError,
        ClientCheckpointRequiredError,
        ClientChallengeRequiredError,
        ClientThrottledError,
        ClientSentryBlockError,
    )
    INSTAGRAM_LIBRARY_AVAILABLE = True
except ImportError:
    INSTAGRAM_LIBRARY_AVAILABLE = False
    Client = object

    class ClientError(Exception):
        pass

    class ClientLoginError(ClientError):
        pass

    class ClientLoginRequiredError(ClientError):
        pass

    class ClientCookieExpiredError(ClientError):
        pass

    class ClientCheckpointRequiredError(ClientError):
        pass

    class ClientChallengeRequiredError(ClientError):
        pass

    class ClientThrottledError(ClientError):
        pass

    class ClientSentryBlockError(ClientError):
        pass


SESSION_FILE_PATH = os.path.join("cache", "ig_session.json")


class InstagramChatbotClient(Client):
    """
    Subclassed Instagram Private API Client providing direct messaging,
    thread fetching, and session serialization helpers.
    """

    def send_direct_text(
        self,
        text: str,
        thread_id: Optional[str] = None,
        recipient_user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Sends a direct text message to a specific thread or user ID
        via Instagram's internal mobile broadcast endpoint.
        """
        client_context = str(uuid.uuid4())
        params = {
            "client_context": client_context,
            "action": "send_item",
            "text": str(text),
            "_uuid": getattr(self, "uuid", str(uuid.uuid4())),
        }
        if thread_id:
            params["thread_ids"] = f"[{thread_id}]"
        elif recipient_user_id:
            params["recipient_users"] = f"[[{recipient_user_id}]]"
        else:
            raise ValueError("Either thread_id or recipient_user_id must be provided")

        return self._call_api("direct_v2/threads/broadcast/text/", params=params)

    def get_inbox_threads(self, cursor: Optional[str] = None) -> Dict[str, Any]:
        """
        Fetches direct message inbox threads from Instagram.
        """
        query = {"cursor": cursor} if cursor else None
        return self._call_api("direct_v2/inbox/", query=query)

    def get_thread_detail(
        self, thread_id: str, cursor: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Fetches detailed messages from a specific conversation thread.
        """
        query = {"cursor": cursor} if cursor else None
        return self._call_api(f"direct_v2/threads/{thread_id}/", query=query)


def _extract_ig_item_context(msg_item: Dict[str, Any]) -> str:
    """Extract clean human context & caption/creator hints from Instagram DMs, reels, posts, or likes."""
    if not isinstance(msg_item, dict):
        return ""
    item_type = str(msg_item.get("item_type", "") or "")
    text_piece = str(msg_item.get("text", "") or "").strip()
    if item_type == "text" and text_piece:
        return text_piece

    if item_type in ("clip", "media_share", "felix_share", "reel_share", "xma_media_share"):
        media_obj = None
        if isinstance(msg_item.get("clip"), dict):
            media_obj = msg_item["clip"].get("clip") or msg_item["clip"]
        elif isinstance(msg_item.get("media_share"), dict):
            media_obj = msg_item["media_share"]
        elif isinstance(msg_item.get("felix_share"), dict):
            media_obj = msg_item["felix_share"].get("video") or msg_item["felix_share"]
        elif isinstance(msg_item.get("reel_share"), dict):
            media_obj = msg_item["reel_share"]
        cap_txt = ""
        if isinstance(media_obj, dict):
            cap = media_obj.get("caption")
            if isinstance(cap, dict):
                cap_txt = str(cap.get("text") or "").strip()
            elif isinstance(cap, str):
                cap_txt = cap.strip()
            if not cap_txt:
                cap_txt = str(media_obj.get("title") or media_obj.get("text") or "").strip()
        cap_clean = " ".join(cap_txt.split())[:75] if cap_txt else ""
        if text_piece and cap_clean:
            return f"{text_piece} (reel caption: {cap_clean})"
        if cap_clean:
            return f"ye reel dekho: {cap_clean}"
        return text_piece or "ye reel dekho kaisi hai"

    if item_type in ("media", "raven_media"):
        return text_piece or "photo bheji hai kaisi lagi"
    if item_type == "voice_media":
        return text_piece or "voice note bheja hai"
    if item_type == "like":
        return "❤️"
    return ""


class InstagramUserbot:
    """
    Controller that coordinates Instagram authentication, session caching,
    and background DM polling with AI auto-reply.
    """

    def __init__(
        self,
        username: Optional[str] = None,
        password: Optional[str] = None,
        poll_interval: Optional[float] = None,
        session_file: str = SESSION_FILE_PATH,
    ):
        self.username = username or getattr(config, "INSTAGRAM_USERNAME", None)
        self.password = password or getattr(config, "INSTAGRAM_PASSWORD", None)
        if poll_interval is not None:
            self.poll_interval = float(poll_interval)
        else:
            self.poll_interval = float(getattr(config, "INSTAGRAM_POLL_INTERVAL", 15))
        self.session_file = session_file
        self.client: Optional[InstagramChatbotClient] = None
        self.is_running = False
        self._stop_requested = False
        self.seen_message_ids: Set[str] = set()
        self._seen_order: Deque[str] = deque()
        self._sender_turn_times: Dict[str, List[float]] = {}
        self._worker_task: Optional[asyncio.Task] = None

    def _is_sender_flooded(self, sender_id: str, now_ts: Optional[float] = None, *, max_turns: int = 5, window_s: float = 60.0) -> bool:
        """Protect AI APIs & IG account from spam bursts by capping per-sender turns per 60s."""
        if not sender_id:
            return False
        now = float(now_ts if now_ts is not None else time.time())
        hist = [t for t in self._sender_turn_times.get(sender_id, []) if (now - t) < window_s]
        if len(hist) >= max_turns:
            self._sender_turn_times[sender_id] = hist
            return True
        hist.append(now)
        self._sender_turn_times[sender_id] = hist
        if len(self._sender_turn_times) > 500:
            self._sender_turn_times.clear()
        return False

    def _mark_seen(self, item_id: str) -> None:
        if item_id and item_id not in self.seen_message_ids:
            self.seen_message_ids.add(item_id)
            self._seen_order.append(item_id)
            while len(self._seen_order) > 3000:
                oldest = self._seen_order.popleft()
                self.seen_message_ids.discard(oldest)

    def _ensure_cache_dir(self) -> None:
        directory = os.path.dirname(self.session_file)
        if directory and not os.path.exists(directory):
            os.makedirs(directory, exist_ok=True)

    def save_session_callback(self, client: InstagramChatbotClient) -> None:
        """
        Callback invoked when a fresh login succeeds. Saves session settings.
        """
        try:
            self._ensure_cache_dir()
            settings = client.settings
            with open(self.session_file, "w", encoding="utf-8") as f:
                json.dump(settings, f, indent=2)
            try:
                os.chmod(self.session_file, 0o600)
            except OSError:
                pass
            LOGGER.info(f"💾 [Instagram] Session successfully cached to '{self.session_file}'.")
        except Exception as ex:
            LOGGER.warning(f"⚠️ [Instagram] Could not save session settings: {ex}")

    def load_cached_settings(self) -> Optional[Dict[str, Any]]:
        """
        Loads cached session settings from disk if available.
        """
        if os.path.exists(self.session_file):
            try:
                with open(self.session_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict) and "cookie" in data:
                        return data
            except Exception as ex:
                LOGGER.warning(f"⚠️ [Instagram] Failed to read session cache: {ex}")
        return None

    def login(self) -> bool:
        """
        Authenticates with Instagram. Uses cached session first,
        falling back to fresh credentials if expired.
        """
        if not INSTAGRAM_LIBRARY_AVAILABLE:
            LOGGER.error("❌ [Instagram] instagram_private_api library is not installed.")
            return False

        if not self.username or not self.password:
            LOGGER.warning("⚠️ [Instagram] Username or password not configured in .env.")
            return False

        cached_settings = self.load_cached_settings()
        if cached_settings:
            try:
                LOGGER.info("🔑 [Instagram] Attempting login with cached session settings...")
                self.client = InstagramChatbotClient(
                    self.username,
                    self.password,
                    settings=cached_settings,
                )
                LOGGER.info(f"✅ [Instagram] Reconnected successfully using cached session for @{self.username}!")
                return True
            except (ClientCookieExpiredError, ClientLoginRequiredError) as ex:
                LOGGER.info(f"ℹ️ [Instagram] Cached session expired ({ex}). Proceeding with fresh login...")
            except Exception as ex:
                LOGGER.warning(f"⚠️ [Instagram] Cached session login failed: {ex}. Retrying with fresh login...")

        try:
            LOGGER.info(f"🔐 [Instagram] Logging in to Instagram as @{self.username}...")
            self.client = InstagramChatbotClient(
                self.username,
                self.password,
                on_login=self.save_session_callback,
            )
            # In case on_login was not called by constructor, save explicitly:
            self.save_session_callback(self.client)
            LOGGER.info(f"✅ [Instagram] Logged in successfully as @{self.username}!")
            return True

        except (ClientCheckpointRequiredError, ClientChallengeRequiredError) as cp_err:
            LOGGER.error(
                "🚨 [Instagram CHECKPOINT REQUIRED]\n"
                f"Instagram flagged this login from your IP: {cp_err}\n"
                "👉 ACTION REQUIRED: Please open your Instagram mobile app or email/SMS "
                "and approve 'This was me' or provide the verification code."
            )
            return False
        except ClientLoginError as login_err:
            LOGGER.error(f"❌ [Instagram Login Failed] Incorrect username or password: {login_err}")
            return False
        except (ClientThrottledError, ClientSentryBlockError) as block_err:
            LOGGER.error(f"⚠️ [Instagram Blocked] Rate limit or temporary block by Instagram: {block_err}")
            return False
        except Exception as general_err:
            LOGGER.error(f"❌ [Instagram Login Error] Unexpected error during authentication: {general_err}")
            return False

    async def _seed_existing_messages(self) -> None:
        """
        Pre-seeds seen message IDs from the existing inbox on startup
        so historical messages are not repeatedly replied to.
        """
        if not self.client:
            return
        try:
            inbox_data = await asyncio.to_thread(self.client.get_inbox_threads)
            threads = inbox_data.get("inbox", {}).get("threads", [])
            for thread in threads:
                for item in thread.get("items", []):
                    item_id = str(item.get("item_id", ""))
                    if item_id:
                        self._mark_seen(item_id)
            LOGGER.info(
                f"📥 [Instagram] Seeded {len(self.seen_message_ids)} existing inbox messages. "
                "Only new incoming messages will receive AI replies."
            )
        except Exception as ex:
            LOGGER.warning(f"⚠️ [Instagram] Inbox pre-seeding notice: {ex}")

    async def worker_loop(self) -> None:
        """
        Background loop polling for unread Direct Messages and sending AI replies.
        """
        LOGGER.info(f"🚀 [Instagram] Auto-reply userbot started for @{self.username} (Poll: {self.poll_interval}s).")

        await self._seed_existing_messages()

        while self.is_running:
            try:
                # Add human jitter to the poll interval in production mode
                if self.poll_interval < 5:
                    sleep_time = max(0.01, float(self.poll_interval))
                else:
                    jitter = random.uniform(-2.0, 2.0)
                    sleep_time = max(5.0, self.poll_interval + jitter)
                await asyncio.sleep(sleep_time)


                if not self.is_running or not self.client:
                    break

                inbox = await asyncio.wait_for(asyncio.to_thread(self.client.get_inbox_threads), timeout=15.0)
                threads = inbox.get("inbox", {}).get("threads", [])

                my_id = str(getattr(self.client, "authenticated_user_id", ""))

                for thread in threads:
                    thread_id = str(thread.get("thread_id", ""))
                    items = thread.get("items", [])
                    if not items:
                        continue

                    pending_by_sender: Dict[str, Any] = {}
                    for msg_item in reversed(items):
                        item_id = str(msg_item.get("item_id", ""))
                        if not item_id or item_id in self.seen_message_ids:
                            continue

                        # Record message as seen in FIFO order
                        self._mark_seen(item_id)

                        sender_id = str(msg_item.get("user_id", ""))
                        if sender_id and sender_id == my_id:
                            # Ignore messages sent by ourselves
                            continue

                        text_piece = _extract_ig_item_context(msg_item)
                        if not text_piece:
                            continue

                        bucket = pending_by_sender.setdefault(sender_id, [])
                        bucket.append(text_piece)

                    for sender_id, pieces in pending_by_sender.items():
                        if self._is_sender_flooded(sender_id):
                            LOGGER.info(f"🛡️ [Instagram] Per-user flood shield triggered for sender {sender_id}; skipping burst.")
                            continue
                        pieces_capped = pieces[:4]
                        user_text = "\n".join(pieces_capped) if len(pieces_capped) > 1 else pieces_capped[0]

                        # Determine sender name for friendly persona addressing
                        sender_name = "Friend"
                        for u in thread.get("users", []):
                            if str(u.get("pk", "")) == sender_id:
                                sender_name = u.get("full_name") or u.get("username") or "Friend"
                                break

                        LOGGER.info(f"📩 [Instagram DM] New message from {sender_name}: '{user_text}'")

                        # Generate AI response via Anshika sweet girl brain (isolated Instagram memory scope + Telegram Cloud #1)
                        tg_cli = None
                        try:
                            from nexichat import nexichat as _tg_app
                            if _tg_app and getattr(_tg_app, "is_connected", False):
                                tg_cli = _tg_app
                        except Exception:
                            tg_cli = None

                        reply_text = None
                        if generate_conversational_response is not None:
                            ai_kwargs = dict(
                                user_text=user_text,
                                user_name=sender_name,
                                user_id=int(sender_id) if sender_id.isdigit() else None,
                                bot_id="instagram",
                            )
                            if tg_cli is not None:
                                ai_kwargs["client"] = tg_cli
                            try:
                                reply_text = await generate_conversational_response(**ai_kwargs)
                            except TypeError:
                                # Fallback for mocked signatures without client/bot_id
                                ai_kwargs.pop("client", None)
                                try:
                                    reply_text = await generate_conversational_response(**ai_kwargs)
                                except TypeError:
                                    ai_kwargs.pop("bot_id", None)
                                    reply_text = await generate_conversational_response(**ai_kwargs)
                            except Exception as ai_err:
                                LOGGER.warning(f"⚠️ [Instagram] AI response error: {ai_err}")

                        if isinstance(reply_text, str) and reply_text == "":
                            # Strict API mode exhausted -> stay silent rather than sending offline fallback
                            continue

                        if reply_text is None:
                            ig_uid = int(sender_id) if sender_id.isdigit() else 0
                            if _generate_smart_offline_reply is not None:
                                try:
                                    ig_vmem = None
                                    ig_ctx = None
                                    ig_tl = None
                                    if ig_uid:
                                        from nexichat.database.chatbot import (
                                            get_vivid_user_memory,
                                            get_dm_history,
                                            build_14d_memory_analysis,
                                            get_relationship_stage,
                                        )
                                        ig_vmem = await get_vivid_user_memory(ig_uid, bot_id="instagram", client=tg_cli)
                                        ig_ctx = await get_dm_history(ig_uid, limit=20, bot_id="instagram", client=tg_cli)
                                        ig_tl = await build_14d_memory_analysis(
                                            user_id=ig_uid,
                                            current_query=user_text,
                                            include_dm_secrets=True,
                                            bot_id="instagram",
                                            client=tg_cli,
                                        )
                                    ig_stage = get_relationship_stage(ig_vmem) if ig_vmem else "new"
                                    reply_text = _generate_smart_offline_reply(
                                        user_text,
                                        sender_name,
                                        user_context=ig_ctx,
                                        vivid_mem=ig_vmem,
                                        timeline_analysis=ig_tl,
                                        allow_location_reveal=ig_stage in ("friendly", "close_bestie"),
                                    )
                                except Exception:
                                    reply_text = None
                            if not reply_text:
                                reply_text = random.choice([
                                    "hii kaise ho ap",
                                    "heyy bolo kya chal raha",
                                    "haan bolo sab badhiya na",
                                ])
                            if ig_uid and reply_text:
                                try:
                                    from nexichat.database.chatbot import save_dm_message, update_vivid_user_exchange
                                    await save_dm_message(
                                        ig_uid, "user", user_text, user_name=sender_name,
                                        bot_id="instagram", client=tg_cli, upload_to_channel=bool(tg_cli),
                                    )
                                    await save_dm_message(
                                        ig_uid, "anshika", reply_text, user_name=sender_name,
                                        bot_id="instagram", client=tg_cli, upload_to_channel=bool(tg_cli),
                                    )
                                    await update_vivid_user_exchange(ig_uid, user_text, reply_text, user_name=sender_name, bot_id="instagram")
                                except Exception:
                                    pass

                        bubbles = split_human_bubbles(reply_text) or [reply_text]
                        for b_idx, bubble in enumerate(bubbles):
                            # Natural human delay before sending reply
                            typing_delay = (
                                0.01
                                if self.poll_interval < 5
                                else (random.uniform(1.0, 2.0) if b_idx > 0 else random.uniform(2.0, 4.0))
                            )
                            await asyncio.sleep(typing_delay)
                            if not self.is_running:
                                break

                            try:
                                await asyncio.to_thread(
                                    self.client.send_direct_text,
                                    text=bubble,
                                    thread_id=thread_id,
                                )
                                LOGGER.info(f"💌 [Instagram DM] Replied to {sender_name}: '{bubble}'")
                            except (ClientCookieExpiredError, ClientLoginRequiredError, ClientThrottledError, ClientSentryBlockError):
                                raise
                            except Exception as send_err:
                                LOGGER.error(f"❌ [Instagram DM Send Error] Failed to reply in thread {thread_id}: {send_err}")

            except (ClientCookieExpiredError, ClientLoginRequiredError) as auth_err:
                LOGGER.warning(f"🔑 [Instagram] Session expired ({auth_err}). Attempting re-login...")
                relogin_ok = await asyncio.to_thread(self.login)
                await asyncio.sleep(10.0 if relogin_ok else 60.0)
            except (ClientThrottledError, ClientSentryBlockError) as throttle_err:
                LOGGER.warning(f"⚠️ [Instagram Throttled] Backing off for 60s: {throttle_err}")
                await asyncio.sleep(60.0)
            except (asyncio.CancelledError, KeyboardInterrupt):
                break
            except Exception as loop_err:
                LOGGER.warning(f"⚠️ [Instagram Worker Notice] {loop_err}")
                await asyncio.sleep(min(max(self.poll_interval, 0.05), 10.0))

        LOGGER.info("🛑 [Instagram] Auto-reply userbot worker stopped.")

    async def start(self) -> bool:
        """
        Starts the Instagram Userbot background worker.
        """
        if self.is_running:
            return True

        self._stop_requested = False
        login_success = await asyncio.to_thread(self.login)
        if not login_success or self._stop_requested:
            return False

        self.is_running = True
        self._worker_task = asyncio.create_task(self.worker_loop())
        return True

    async def stop(self) -> None:
        """
        Stops the Instagram Userbot gracefully.
        """
        self._stop_requested = True
        self.is_running = False
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        LOGGER.info("✅ [Instagram] Userbot safely terminated.")


# Global instance
_instagram_userbot_instance: Optional[InstagramUserbot] = None


async def start_instagram_bot() -> Optional[InstagramUserbot]:
    """
    Entry point to launch the Instagram bot if enabled in config.
    """
    global _instagram_userbot_instance

    is_enabled = getattr(config, "INSTAGRAM_BOT_ENABLED", False)
    if not is_enabled:
        LOGGER.info("ℹ️ [Instagram] Userbot is disabled (INSTAGRAM_BOT_ENABLED=False).")
        return None

    username = getattr(config, "INSTAGRAM_USERNAME", None)
    password = getattr(config, "INSTAGRAM_PASSWORD", None)

    if not username or not password:
        LOGGER.warning("⚠️ [Instagram] Userbot enabled but INSTAGRAM_USERNAME or INSTAGRAM_PASSWORD is missing.")
        return None

    bot = InstagramUserbot(username=username, password=password)
    started = await bot.start()
    if started:
        _instagram_userbot_instance = bot
        return bot
    return None


async def stop_instagram_bot() -> None:
    """
    Entry point to stop the Instagram bot gracefully on shutdown.
    """
    global _instagram_userbot_instance
    if _instagram_userbot_instance:
        await _instagram_userbot_instance.stop()
        _instagram_userbot_instance = None

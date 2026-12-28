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
     - Naye incoming text message ko seedha Anshika (`generate_conversational_response`)
       se connect karta hai aur sweet & friendly reply bhejta hai.
================================================================================
"""

import os
import json
import time
import uuid
import random
import asyncio
import threading
import logging
from collections import deque
from typing import Optional, Dict, Any, Set, Deque, List

try:
    from nexichat.ai.engine import (
        generate_conversational_response,
        _generate_smart_offline_reply,
    )
except ImportError:
    generate_conversational_response = None
    _generate_smart_offline_reply = None

try:
    from nexichat.ai.chat_flow import split_human_bubbles
except ImportError:
    def split_human_bubbles(response_text: str):
        raw = str(response_text or "").strip()
        if "||" not in raw:
            return [raw] if raw else []
        parts = [p.strip() for p in raw.split("||") if p and p.strip()]
        return [parts[0], " ".join(parts[1:]).strip()] if len(parts) > 1 else [raw.replace("||", " ").strip()]

import config
from nexichat.utils.tg_compat import redact_secrets

LOGGER = logging.getLogger("nexichat.instagram")




try:
    from instagram_private_api import (
        Client,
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
            self.poll_interval = max(0.01, float(poll_interval))
        else:
            self.poll_interval = max(5.0, float(getattr(config, "INSTAGRAM_POLL_INTERVAL", 15)))
        self.session_file = session_file
        self.client: Optional[InstagramChatbotClient] = None
        self.is_running = False
        self._stop_requested = False
        self.seen_message_ids: Set[str] = set()
        self._seen_order: Deque[str] = deque()
        self._sender_turn_times: Dict[str, List[float]] = {}
        self._worker_task: Optional[asyncio.Task] = None
        self._login_lock = threading.Lock()
        self._seeded: bool = False
        self._crisis_delivered_ts: Dict[str, float] = {}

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
            stale = [k for k, ts_list in self._sender_turn_times.items() if not ts_list or (now - ts_list[-1]) >= window_s]
            for k in stale:
                self._sender_turn_times.pop(k, None)
            if len(self._sender_turn_times) > 500:
                oldest = sorted(self._sender_turn_times.items(), key=lambda kv: kv[1][-1] if kv[1] else 0.0)[:100]
                for k, _ in oldest:
                    self._sender_turn_times.pop(k, None)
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
            tmp_path = f"{self.session_file}.tmp.{os.getpid()}"
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
            raw_json = json.dumps(settings, default=str)
            try:
                from nexichat.utils.crypto_vault import encrypt_secret
                payload_to_write = json.dumps({"enc": encrypt_secret(raw_json)}, default=str)
            except Exception as enc_err:
                LOGGER.warning("⚠️ [Instagram] Session encryption unavailable (%s); storing with 0600 permissions.", type(enc_err).__name__)
                payload_to_write = raw_json
            fd = os.open(tmp_path, flags, 0o600)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(payload_to_write)
                try:
                    os.chmod(tmp_path, 0o600)
                except OSError:
                    pass
                os.replace(tmp_path, self.session_file)
            except Exception:
                try:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
                except OSError:
                    pass
                raise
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
                if isinstance(data, dict) and isinstance(data.get("enc"), str):
                    from nexichat.utils.crypto_vault import decrypt_secret
                    dec_res = decrypt_secret(data["enc"])
                    dec = dec_res[0] if isinstance(dec_res, tuple) else dec_res
                    if dec:
                        data = json.loads(dec)
                if isinstance(data, dict) and "cookie" in data:
                    return data
            except Exception as ex:
                LOGGER.warning(f"⚠️ [Instagram] Failed to read session cache: {ex}")
        return None

    def login(self) -> bool:
        """
        Authenticates with Instagram under a single-flight lock (N4-17).
        """
        with self._login_lock:
            return self._login_locked()

    def _login_locked(self) -> bool:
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
                LOGGER.warning(f"⚠️ [Instagram] Cached session login failed: {redact_secrets(str(ex))}. Retrying with fresh login...")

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
            try:
                from nexichat.healing.userbot_shield import userbot_shield
                userbot_shield.record_safety_event("instagram", f"checkpoint challenge: {cp_err}")
            except Exception:
                pass
            LOGGER.error(
                "🚨 [Instagram CHECKPOINT REQUIRED]\n"
                f"Instagram flagged this login from your IP: {redact_secrets(str(cp_err))}\n"
                "👉 ACTION REQUIRED: Please open your Instagram mobile app or email/SMS "
                "and approve 'This was me' or provide the verification code."
            )
            return False
        except ClientLoginError as login_err:
            LOGGER.error(f"❌ [Instagram Login Failed] Incorrect username or password: {redact_secrets(str(login_err))}")
            return False
        except (ClientThrottledError, ClientSentryBlockError) as block_err:
            try:
                from nexichat.healing.userbot_shield import userbot_shield
                userbot_shield.record_safety_event("instagram", str(block_err))
            except Exception:
                pass
            LOGGER.error(f"⚠️ [Instagram Blocked] Rate limit or temporary block by Instagram: {redact_secrets(str(block_err))}")
            return False
        except Exception as general_err:
            LOGGER.error(f"❌ [Instagram Login Error] Unexpected error during authentication: {redact_secrets(str(general_err))}")
            return False

    def _safe_get_inbox_threads(self):
        """Fetch Instagram inbox threads safely, converting StopIteration (PEP 479) to []."""
        try:
            return self.client.get_inbox_threads()
        except StopIteration:
            return {}

    async def _deliver_crisis_reply(
        self,
        *,
        thread_id: str,
        sender_id: str,
        sender_name: str,
        full_text: str,
        item_ids: List[str],
    ) -> bool:
        """W4-7 / V3-4: Deliver intact canonical crisis reply directly (no split/delay/rewrite), deduped only AFTER delivery."""
        from nexichat.ai.safety_guards import detect_crisis_language, get_crisis_support_reply
        now_ts = time.monotonic()
        dedup_key = (thread_id, sender_id)
        last_ts = self._crisis_delivered_ts.get(dedup_key, 0.0)
        if last_ts > 0.0 and (now_ts - last_ts) < 90.0:
            for _iid in item_ids:
                self._mark_seen(_iid)
            return True
        crisis_reply = get_crisis_support_reply(detect_crisis_language(full_text))
        try:
            await asyncio.wait_for(
                asyncio.to_thread(
                    self.client.send_direct_text,
                    text=crisis_reply,
                    thread_id=thread_id,
                ),
                timeout=20.0,
            )
        except (
            ClientCookieExpiredError,
            ClientLoginRequiredError,
            ClientThrottledError,
            ClientSentryBlockError,
            ClientCheckpointRequiredError,
            ClientChallengeRequiredError,
        ):
            raise
        except Exception as send_err:
            LOGGER.error(f"❌ [Instagram Crisis Send Error] Failed to reply in thread {thread_id}: {send_err}")
            return False
        if len(self._crisis_delivered_ts) > 500:
            self._crisis_delivered_ts.pop(next(iter(self._crisis_delivered_ts)), None)
        self._crisis_delivered_ts[dedup_key] = time.monotonic()
        for _iid in item_ids:
            self._mark_seen(_iid)
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            if sender_id.isdigit():
                userbot_shield.mark_bot_sent("instagram", int(sender_id), crisis_reply)
        except Exception:
            pass
        LOGGER.info(f"🆘 [Instagram DM] Delivered canonical crisis helpline reply to {sender_name}")
        return True

    async def _seed_existing_messages(self) -> bool:
        """
        Pre-seeds seen message IDs from the existing inbox on startup (N4-17 fail-closed).
        Returns True on success, False on error so worker_loop never mass-replies historical DMs.
        """
        if not self.client:
            return False
        _seed_paused = False
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            _seed_paused = bool(userbot_shield.is_paused("instagram")[0])
        except Exception:
            pass
        try:
            inbox_data = await asyncio.wait_for(asyncio.to_thread(self._safe_get_inbox_threads), timeout=15.0)
            if not isinstance(inbox_data, dict):
                return False
            threads = (inbox_data.get("inbox") or {}).get("threads") or []
            my_id = str(getattr(self.client, "authenticated_user_id", ""))
            for thread in threads:
                thread_id = str(thread.get("thread_id", ""))
                for item in thread.get("items", []):
                    item_id = str(item.get("item_id", ""))
                    if not item_id:
                        continue
                    sender_id = str(item.get("user_id", ""))
                    if sender_id and sender_id != my_id:
                        try:
                            from nexichat.ai.safety_guards import detect_self_harm_crisis
                            _seed_txt = _extract_ig_item_context(item)
                            if _seed_txt and detect_self_harm_crisis(_seed_txt):
                                _s_name = "Friend"
                                for _u in thread.get("users", []):
                                    if str(_u.get("pk", "")) == sender_id:
                                        _s_name = _u.get("full_name") or _u.get("username") or "Friend"
                                        break
                                delivered = await self._deliver_crisis_reply(
                                    thread_id=thread_id,
                                    sender_id=sender_id,
                                    sender_name=_s_name,
                                    full_text=_seed_txt,
                                    item_ids=[item_id],
                                )
                                if not delivered:
                                    # Keep unseen so worker_loop retries delivery
                                    continue
                                continue
                        except (
                            ClientCheckpointRequiredError,
                            ClientChallengeRequiredError,
                            ClientSentryBlockError,
                            ClientLoginRequiredError,
                            ClientCookieExpiredError,
                        ):
                            raise
                        except Exception:
                            pass
                    self._mark_seen(item_id)
            self._seeded = True
            LOGGER.info(
                f"📥 [Instagram] Seeded {len(self.seen_message_ids)} existing inbox messages. "
                "Only new incoming messages will receive AI replies."
            )
            return True
        except (
            ClientCheckpointRequiredError,
            ClientChallengeRequiredError,
            ClientSentryBlockError,
            ClientLoginRequiredError,
            ClientCookieExpiredError,
        ):
            raise
        except Exception as ex:
            LOGGER.warning(f"⚠️ [Instagram] Inbox pre-seeding failed (fail-closed): {redact_secrets(ex)}")
            return False

    async def worker_loop(self) -> None:
        """
        Background loop polling for unread Direct Messages and sending AI replies.
        """
        LOGGER.info(f"🚀 [Instagram] Auto-reply userbot started for @{self.username} (Poll: {self.poll_interval}s).")

        if (await self._seed_existing_messages()) is not False:
            self._seeded = True
        idle_polls = 0

        while self.is_running:
            try:
                # Adaptive polling backoff in production mode (reduces IG ban risk; keeps test mode fast)
                if self.poll_interval < 5:
                    sleep_time = max(0.01, float(self.poll_interval))
                else:
                    backoff_mult = 1.0 if idle_polls < 6 else (2.0 if idle_polls < 18 else 3.0)
                    jitter = random.uniform(-2.0, 2.0)
                    sleep_time = min(90.0, max(5.0, (self.poll_interval * backoff_mult) + jitter))
                await asyncio.sleep(sleep_time)


                if not self.is_running or not self.client:
                    break

                _ig_paused = False
                _ig_reason = ""
                _ig_rem = 0
                try:
                    from nexichat.healing.userbot_shield import userbot_shield
                    _ig_paused, _ig_reason, _ig_rem = userbot_shield.is_paused("instagram")
                    if _ig_paused:
                        LOGGER.debug(
                            "🛡️ [Instagram] Shield pause active (%s, %ds left); polling in crisis-only screening mode (W4-7r).",
                            _ig_reason,
                            _ig_rem,
                        )
                except Exception:
                    pass

                if not self._seeded:
                    if (await self._seed_existing_messages()) is False:
                        continue
                    self._seeded = True

                inbox = await asyncio.wait_for(asyncio.to_thread(self._safe_get_inbox_threads), timeout=15.0)
                threads = (((inbox if isinstance(inbox, dict) else {}).get("inbox")) or {}).get("threads") or []

                my_id = str(getattr(self.client, "authenticated_user_id", ""))

                idle_polls = min(100, idle_polls + 1)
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

                        sender_id = str(msg_item.get("user_id", ""))
                        if sender_id and sender_id == my_id:
                            self._mark_seen(item_id)
                            # Owner Manual-Reply Continuity: record manual outgoing IG messages so AI continues naturally!
                            try:
                                manual_txt = _extract_ig_item_context(msg_item)
                                if manual_txt:
                                    from nexichat.healing.userbot_shield import userbot_shield
                                    other_uid = None
                                    for _u in thread.get("users", []):
                                        _pk = str(_u.get("pk", ""))
                                        if _pk and _pk != my_id and _pk.isdigit():
                                            other_uid = int(_pk)
                                            break
                                    if other_uid and not userbot_shield.was_bot_sent("instagram", other_uid, manual_txt):
                                        from nexichat.database.chatbot import get_dm_history, save_dm_message
                                        from nexichat.ai.self_learning import learn_from_owner_manual_reply
                                        hist_ig = await get_dm_history(other_uid, limit=6, bot_id="instagram")
                                        last_u_ig = next((h.get("text", "") for h in reversed(hist_ig or []) if h.get("role") == "user" and h.get("text")), "")
                                        await save_dm_message(other_uid, "assistant", manual_txt, bot_id="instagram")
                                        if last_u_ig:
                                            learn_from_owner_manual_reply(last_u_ig, manual_txt)
                            except Exception:
                                pass
                            continue

                        text_piece = _extract_ig_item_context(msg_item)
                        if not text_piece:
                            self._mark_seen(item_id)
                            continue

                        bucket = pending_by_sender.setdefault(sender_id, {"pieces": [], "item_ids": []})
                        bucket["pieces"].append(text_piece)
                        bucket["item_ids"].append(item_id)

                    for sender_id, bucket_data in pending_by_sender.items():
                        pieces = bucket_data["pieces"]
                        item_ids = bucket_data["item_ids"]

                        # Determine sender name for friendly persona addressing
                        sender_name = "Friend"
                        for u in thread.get("users", []):
                            if str(u.get("pk", "")) == sender_id:
                                sender_name = u.get("full_name") or u.get("username") or "Friend"
                                break

                        # W4-7 / V3-4: Screen ALL burst pieces (not pieces[:4]) BEFORE flood/seen/ignore/shield
                        full_burst_text = "\n".join(pieces) if len(pieces) > 1 else pieces[0]
                        try:
                            from nexichat.ai.safety_guards import detect_self_harm_crisis
                            _crisis_piece = next((p for p in pieces if detect_self_harm_crisis(p)), "")
                            if _crisis_piece or detect_self_harm_crisis(full_burst_text):
                                idle_polls = 0
                                await self._deliver_crisis_reply(
                                    thread_id=thread_id,
                                    sender_id=sender_id,
                                    sender_name=sender_name,
                                    full_text=_crisis_piece or full_burst_text,
                                    item_ids=item_ids,
                                )
                                continue
                        except (
                            ClientCookieExpiredError,
                            ClientLoginRequiredError,
                            ClientThrottledError,
                            ClientSentryBlockError,
                            ClientCheckpointRequiredError,
                            ClientChallengeRequiredError,
                        ):
                            raise
                        except Exception:
                            pass

                        # W4-7r: While shield-paused, ordinary (non-crisis) messages stay paused
                        if _ig_paused:
                            continue

                        if self._is_sender_flooded(sender_id):
                            for _iid in item_ids:
                                self._mark_seen(_iid)
                            LOGGER.info(f"🛡️ [Instagram] Per-user flood shield triggered for sender {sender_id}; skipping burst.")
                            continue
                        pieces_capped = pieces[:4]
                        user_text = "\n".join(pieces_capped) if len(pieces_capped) > 1 else pieces_capped[0]

                        idle_polls = 0
                        # Respect persistent Ignore ACL + Anti-Ban Safety Shield on Instagram
                        try:
                            from nexichat.healing.userbot_shield import userbot_shield
                            from nexichat.database.cold_store import has_userbot_acl
                            _uid_int = int(sender_id) if sender_id.isdigit() else 0
                            if _uid_int and has_userbot_acl("instagram", _uid_int, "ignore"):
                                for _iid in item_ids:
                                    self._mark_seen(_iid)
                                continue
                            _is_vip = bool(_uid_int and has_userbot_acl("instagram", _uid_int, "vip"))
                            _ok_send, _ = userbot_shield.allow_reply("instagram", is_vip=_is_vip)
                            if not _ok_send:
                                continue
                        except Exception:
                            pass
                        # Instagram Userbot Self-Learning: score user reaction & calibrate per-user tone/length
                        try:
                            if sender_id.isdigit():
                                from nexichat.ai.self_learning import evaluate_user_reaction_feedback
                                evaluate_user_reaction_feedback(int(sender_id), user_text)
                        except Exception:
                            pass
                        LOGGER.info(f"📩 [Instagram DM] New message from {sender_name} (len={len(user_text)})")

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
                            ai_kwargs = {
                                "user_text": user_text,
                                "user_name": sender_name,
                                "user_id": int(sender_id) if sender_id.isdigit() else None,
                                "bot_id": "instagram",
                            }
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
                        for _iid in item_ids:
                            self._mark_seen(_iid)
                        for b_idx, raw_bubble in enumerate(bubbles):
                            bubble = raw_bubble
                            # Natural human delay before sending reply
                            typing_delay = (
                                0.01
                                if self.poll_interval < 5
                                else (random.uniform(1.0, 2.0) if b_idx > 0 else random.uniform(2.0, 4.0))
                            )
                            if self.poll_interval >= 5:
                                from nexichat.healing.userbot_shield import enhance_typing_delay
                                typing_delay = enhance_typing_delay(typing_delay, bubble)
                            await asyncio.sleep(typing_delay)
                            if not self.is_running:
                                break

                            try:
                                from nexichat.ai.self_learning import self_critique_and_improve_reply
                                _crit = self_critique_and_improve_reply(
                                    bubble,
                                    user_id=int(sender_id) if sender_id.isdigit() else None,
                                )
                                if not _crit.get("ok"):
                                    continue
                                bubble = _crit["reply"]
                            except Exception:
                                pass
                            try:
                                await asyncio.wait_for(
                                    asyncio.to_thread(
                                        self.client.send_direct_text,
                                        text=bubble,
                                        thread_id=thread_id,
                                    ),
                                    timeout=20.0,
                                )
                                try:
                                    from nexichat.healing.userbot_shield import userbot_shield
                                    if sender_id.isdigit():
                                        userbot_shield.mark_bot_sent("instagram", int(sender_id), bubble)
                                        from nexichat.ai.self_learning import learn_from_verified_exchange, record_served_exchange
                                        record_served_exchange(int(sender_id), user_text, bubble)
                                        await asyncio.wait_for(
                                            asyncio.to_thread(
                                                learn_from_verified_exchange,
                                                user_text,
                                                bubble,
                                                user_name=sender_name,
                                                bot_id="instagram",
                                            ),
                                            timeout=8.0,
                                        )
                                except Exception:
                                    pass
                                LOGGER.info(f"💌 [Instagram DM] Replied to {sender_name}: '{bubble}'")
                            except (ClientCookieExpiredError, ClientLoginRequiredError, ClientThrottledError, ClientSentryBlockError, ClientCheckpointRequiredError, ClientChallengeRequiredError):
                                raise
                            except Exception as send_err:
                                LOGGER.error(f"❌ [Instagram DM Send Error] Failed to reply in thread {thread_id}: {send_err}")

            except (ClientCookieExpiredError, ClientLoginRequiredError) as auth_err:
                LOGGER.warning(f"🔑 [Instagram] Session expired ({auth_err}). Attempting re-login...")
                try:
                    relogin_ok = await asyncio.wait_for(asyncio.to_thread(self.login), timeout=30.0)
                except asyncio.TimeoutError:
                    relogin_ok = False
                await asyncio.sleep(10.0 if relogin_ok else 60.0)
            except (ClientCheckpointRequiredError, ClientChallengeRequiredError) as cp_err:
                try:
                    from nexichat.healing.userbot_shield import userbot_shield
                    userbot_shield.record_safety_event("instagram", f"checkpoint challenge: {cp_err}")
                except Exception:
                    pass
                LOGGER.error(f"🚨 [Instagram Checkpoint/Challenge] Pausing polling for 300s to protect account: {cp_err}")
                await asyncio.sleep(300.0 if self.poll_interval >= 5 else 0.05)
            except (ClientThrottledError, ClientSentryBlockError) as throttle_err:
                try:
                    from nexichat.healing.userbot_shield import userbot_shield
                    userbot_shield.record_safety_event("instagram", str(throttle_err))
                except Exception:
                    pass
                LOGGER.warning(f"⚠️ [Instagram Throttled] Backing off for 60s: {throttle_err}")
                await asyncio.sleep(60.0 if self.poll_interval >= 5 else 0.05)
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
        try:
            login_success = await asyncio.wait_for(asyncio.to_thread(self.login), timeout=30.0)
        except asyncio.TimeoutError:
            login_success = False
        if not login_success or self._stop_requested:
            return False

        self.is_running = True
        from nexichat.utils.tg_compat import track_task
        self._worker_task = track_task(self.worker_loop(), name="instagram_worker_loop")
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


def get_instagram_userbot() -> Optional[InstagramUserbot]:
    """Return the active InstagramUserbot singleton instance (if started)."""
    return _instagram_userbot_instance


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

"""Behavioural acceptance tests for LIVE-FORGET-STOP-1 (T1 through T12).

Tests run through live handlers (`nexichat.modules.chat.chatbot.auto_chatbot_listener`
and `nexichat.mplugin.chat.chatbot.auto_chatbot_listener`), `chat_turn_coordinator`,
`run_typing_indicator`, and SQLite persistence in `cold_store`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.mock_helper import setup_mocks

setup_mocks()

from pyrogram.enums import ChatType

from nexichat.ai import chat_flow as cf
from nexichat.ai import chat_flow, stop_forget_guard as sfg
from nexichat.ai.safety_guards import detect_crisis_language, get_crisis_support_reply
from nexichat.database import chatbot as cb_db
from nexichat.database import cold_store
from nexichat.modules.chat import chatbot as main_cb
from nexichat.mplugin.chat import chatbot as clone_cb


class _FakeClient:
    def __init__(self, bot_id: int = 990001, username: str = "anshikabot", first_name: str = "Anshika", is_bot: bool = True):
        self.me = SimpleNamespace(
            id=bot_id,
            username=username,
            first_name=first_name,
            is_bot=is_bot,
        )
        self.sent_messages: list[tuple[int, str]] = []
        self.typing_actions: list[tuple[int, object]] = []
        self.reactions: list[tuple[int, int, str]] = []
        self.first_typing_event = asyncio.Event()

    async def get_me(self):
        return self.me

    async def send_message(self, chat_id, text, **kwargs):
        self.sent_messages.append((int(chat_id), str(text)))
        return SimpleNamespace(id=5000 + len(self.sent_messages), text=str(text))

    async def send_chat_action(self, chat_id, action, **kwargs):
        self.typing_actions.append((int(chat_id), action))
        self.first_typing_event.set()
        return True

    async def read_chat_history(self, chat_id, max_id=0):
        return True

    async def send_reaction(self, chat_id, message_id, emoji=""):
        self.reactions.append((int(chat_id), int(message_id), str(emoji)))
        return True


def _make_message(
    *,
    text: str,
    user_id: int,
    chat_id: int,
    msg_id: int,
    is_private: bool = True,
    first_name: str = "Kabir",
    reply_to_bot_id: int | None = None,
    client: _FakeClient | None = None,
):
    chat_type = ChatType.PRIVATE if is_private else ChatType.SUPERGROUP
    reply_to = None
    if reply_to_bot_id is not None:
        reply_to = SimpleNamespace(
            id=msg_id - 1,
            from_user=SimpleNamespace(id=reply_to_bot_id, is_bot=True, first_name="Anshika"),
            text="hi",
        )
    msg = SimpleNamespace(
        id=msg_id,
        text=text,
        caption=None,
        dice=None,
        entities=None,
        caption_entities=None,
        business_connection_id=None,
        sender_chat=None,
        chat=SimpleNamespace(id=chat_id, type=chat_type, title="" if is_private else "TestGroup"),
        from_user=SimpleNamespace(
            id=user_id,
            first_name=first_name,
            username=f"user{user_id}",
            is_bot=False,
            is_support=False,
            mention=f"@{first_name}",
        ),
        reply_to_message=reply_to,
        reply_to_message_id=reply_to.id if reply_to else None,
        sticker=None,
        voice=None,
        audio=None,
        photo=None,
        video=None,
        animation=None,
        document=None,
        media_group_id=None,
    )

    async def _reply_text(reply_str, **kwargs):
        if client is not None:
            client.sent_messages.append((int(chat_id), str(reply_str)))
        return SimpleNamespace(id=6000 + msg_id, text=str(reply_str))

    msg.reply_text = _reply_text
    return msg


class _LogCapture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(self.format(record))



def _mk_msg(chat_id: int, user_id: int, text: str, *, is_group: bool = False, msg_id: int = 1001):
    return SimpleNamespace(
        id=msg_id,
        text=text,
        caption=None,
        chat=SimpleNamespace(id=chat_id, type=(ChatType.SUPERGROUP if is_group else ChatType.PRIVATE)),
        from_user=SimpleNamespace(id=user_id, first_name="TestUser", is_bot=False),
        reply_to_message=None,
        entities=[],
        caption_entities=[],
    )


class TestLiveForgetStopWave(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._orig_timing = dict(cf.TIMING_CONFIG)
        cf.TIMING_CONFIG.update(
            {
                "debounce_quiet_s": 0.08,
                "debounce_max_wait_s": 0.12,
                "read_delay_min": 0.005,
                "read_delay_max": 0.01,
                "post_read_min": 0.005,
                "post_read_max": 0.01,
                "typing_min": 0.02,
                "typing_max": 0.05,
                "typing_char_rate": 0.001,
                "global_cross_chat_gap_s": 0.0,
            }
        )
        sfg.reset_cooldown_memory_cache()
        cf.chat_turn_coordinator._batches.clear()
        cf.chat_turn_coordinator._active_user_tasks.clear()
        self._log_cap = _LogCapture()
        sfg.logger.addHandler(self._log_cap)
        sfg.logger.setLevel(logging.INFO)

    async def asyncTearDown(self) -> None:
        cf.TIMING_CONFIG.clear()
        cf.TIMING_CONFIG.update(self._orig_timing)
        sfg.logger.removeHandler(self._log_cap)
        cf.chat_turn_coordinator._batches.clear()
        cf.chat_turn_coordinator._active_user_tasks.clear()

    def _patch_common(self, *, reply_value: str = "haan sab badhiya hai", is_clone: bool = False):
        mod = clone_cb if is_clone else main_cb
        patches = [
            patch.object(mod, "is_instance_leader_for_reply", return_value=True),
            patch.object(mod, "is_chatbot_enabled", new=AsyncMock(return_value=True)),
            patch.object(mod, "handle_incoming_media_message", new=AsyncMock(return_value=False)),
            patch.object(mod, "generate_conversational_response", new=AsyncMock(return_value=reply_value)),
            patch.object(cf, "maybe_react_dm", new=AsyncMock(return_value=False)),
            patch.object(cf, "maybe_send_spontaneous_sticker", new=AsyncMock(return_value=False)),
        ]
        if is_clone:
            patches.append(patch.object(mod, "add_served_cuser", new=AsyncMock(return_value=True)))
            patches.append(patch.object(mod, "add_served_cchat", new=AsyncMock(return_value=True)))
            patches.append(patch.object(mod, "get_user_nickname", new=AsyncMock(return_value=None)))
        else:
            patches.append(patch.object(mod, "add_served_user", new=AsyncMock(return_value=True)))
            patches.append(patch.object(mod, "add_served_chat", new=AsyncMock(return_value=True)))
            patches.append(patch.object(mod, "get_user_nickname", new=AsyncMock(return_value=None)))
        return patches

    async def _run_t1_on_tree(self, *, is_clone: bool, bot_id: int, uid: int) -> None:
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        client = _FakeClient(bot_id=bot_id)
        mod = clone_cb if is_clone else main_cb
        await cb_db.save_dm_message(uid, "user", "Mera secret password chai hai", bot_id=(bot_id if is_clone else None))
        hist_before = await cb_db.get_dm_history(uid, bot_id=(bot_id if is_clone else None))
        self.assertGreater(len(hist_before), 0)

        m_forget = _make_message(text="Please mujhe bhool jao ab", user_id=uid, chat_id=uid, msg_id=101, client=client)
        m_stop = _make_message(text="Mujhe or baat nhi karna hai tum sai", user_id=uid, chat_id=uid, msg_id=102, client=client)

        patches = self._patch_common(is_clone=is_clone)
        for p in patches:
            p.start()
        try:
            # Screenshot back-to-back sequence: forget then stop right after
            t1 = asyncio.create_task(mod.auto_chatbot_listener(client, m_forget))
            await asyncio.sleep(0.02)
            await mod.auto_chatbot_listener(client, m_stop)
            await t1
        finally:
            for p in patches:
                p.stop()

        self.assertEqual(client.sent_messages, [], f"Expected zero replies on forget+stop (is_clone={is_clone})")
        self.assertEqual(client.typing_actions, [], f"Expected zero typing calls on forget+stop (is_clone={is_clone})")
        self.assertEqual(client.reactions, [])
        hist_after = await cb_db.get_dm_history(uid, bot_id=(bot_id if is_clone else None))
        self.assertEqual(len(hist_after), 0)
        self.assertTrue(sfg.is_user_stop_cooldown_active(bot_id, uid, uid))
        # Verify structured logs contain event name and NO raw user message text
        log_blob = "\n".join(self._log_cap.records)
        self.assertIn("forget_stop_silent", log_blob)
        self.assertNotIn("Mujhe or baat nhi karna", log_blob)
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)

    async def test_t1_and_t10_screenshot_replay_main_and_clone(self):
        await self._run_t1_on_tree(is_clone=False, bot_id=990101, uid=881001)
        await self._run_t1_on_tree(is_clone=True, bot_id=990102, uid=881002)

    async def _run_t2_mid_typing_race_on_tree(self, *, is_clone: bool, bot_id: int, uid: int) -> None:
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        client = _FakeClient(bot_id=bot_id)
        mod = clone_cb if is_clone else main_cb
        # Make typing noticeably long so stop arrives strictly mid-typing
        cf.TIMING_CONFIG["typing_min"] = 2.0
        cf.TIMING_CONFIG["typing_max"] = 2.5
        cf.TIMING_CONFIG["idle_read_delay_min"] = 0.005
        cf.TIMING_CONFIG["idle_read_delay_max"] = 0.01
        cf.TIMING_CONFIG["debounce_quiet_s"] = 0.01
        cf.TIMING_CONFIG["debounce_max_wait_s"] = 0.02

        m_normal = _make_message(text="hello kaise ho aaj", user_id=uid, chat_id=uid, msg_id=201, client=client)
        m_stop = _make_message(text="baat nahi karna", user_id=uid, chat_id=uid, msg_id=202, client=client)

        patches = self._patch_common(reply_value="main bilkul theek hu tum batao", is_clone=is_clone)
        for p in patches:
            p.start()
        try:
            task_old = asyncio.create_task(mod.auto_chatbot_listener(client, m_normal))
            await asyncio.wait_for(client.first_typing_event.wait(), timeout=2.0)
            # Mid-typing: user sends STOP!
            await mod.auto_chatbot_listener(client, m_stop)
            await asyncio.wait_for(task_old, timeout=2.0)
        finally:
            for p in patches:
                p.stop()
            sfg.clear_user_stop_cooldown(bot_id, uid, uid)

        self.assertGreaterEqual(len(client.typing_actions), 1)
        self.assertEqual(client.sent_messages, [], f"Stale reply delivered after mid-typing STOP (is_clone={is_clone})")
        log_blob = "\n".join(self._log_cap.records)
        self.assertIn("typing_cancelled_by_stop", log_blob)

    async def test_t2_and_t10_mid_typing_race_main_and_clone(self):
        await self._run_t2_mid_typing_race_on_tree(is_clone=False, bot_id=990201, uid=882001)
        await self._run_t2_mid_typing_race_on_tree(is_clone=True, bot_id=990202, uid=882002)

    async def test_t3_mid_generation_race_cancels_and_forgets(self):
        bot_id, uid = 990301, 883001
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        await cb_db.save_dm_message(uid, "user", "Purani baat yaad rakhna")
        client = _FakeClient(bot_id=bot_id)
        gen_started = asyncio.Event()
        gen_release = asyncio.Event()

        async def _slow_gen(*args, **kwargs):
            gen_started.set()
            await gen_release.wait()
            return "ye purana reply kabhi nahi aana chahiye"

        m_normal = _make_message(text="kya kar rahi ho", user_id=uid, chat_id=uid, msg_id=301, client=client)
        m_fstop = _make_message(text="mujhe bhool jao, baat nahi karna", user_id=uid, chat_id=uid, msg_id=302, client=client)

        patches = self._patch_common(is_clone=False)
        patches[3] = patch.object(main_cb, "generate_conversational_response", side_effect=_slow_gen)
        for p in patches:
            p.start()
        try:
            task_old = asyncio.create_task(main_cb.auto_chatbot_listener(client, m_normal))
            await asyncio.wait_for(gen_started.wait(), timeout=2.0)
            await main_cb.auto_chatbot_listener(client, m_fstop)
            gen_release.set()
            await asyncio.wait_for(task_old, timeout=2.0)
        finally:
            for p in patches:
                p.stop()
            sfg.clear_user_stop_cooldown(bot_id, uid, uid)

        self.assertEqual(client.sent_messages, [])
        self.assertEqual(client.typing_actions, [])
        hist = await cb_db.get_dm_history(uid)
        self.assertEqual(len(hist), 0)

    async def test_t4_forget_only_short_line_zero_typing(self):
        bot_id, uid = 990401, 884001
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        await cb_db.save_dm_message(uid, "user", "Old chat detail")
        client = _FakeClient(bot_id=bot_id)
        cf.TIMING_CONFIG["typing_min"] = 5.5  # Production typing_min; forget-only must STILL have 0 typing!
        cf.TIMING_CONFIG["debounce_quiet_s"] = 0.02

        m_forget = _make_message(text="mujhe bhool jao", user_id=uid, chat_id=uid, msg_id=401, client=client)
        patches = self._patch_common(is_clone=False)
        for p in patches:
            p.start()
        try:
            t0 = time.monotonic()
            await main_cb.auto_chatbot_listener(client, m_forget)
            elapsed = time.monotonic() - t0
        finally:
            for p in patches:
                p.stop()

        self.assertEqual(client.typing_actions, [], "Forget-only must emit zero typing actions")
        self.assertLess(elapsed, 1.0, "Forget-only must not wait for multi-second typing")
        self.assertEqual(len(client.sent_messages), 1)
        reply_txt = client.sent_messages[0][1]
        self.assertNotIn("nayi shuru", reply_txt.lower())
        self.assertLessEqual(len(reply_txt.splitlines()), 1)
        self.assertEqual(len(await cb_db.get_dm_history(uid)), 0)
        self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, uid, uid))

    async def test_t5_stop_only_preserves_memory_cooldown_and_resume(self):
        bot_id, uid = 990501, 885001
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        await cb_db.save_dm_message(uid, "user", "Mera favorite city Dehradun hai")
        client = _FakeClient(bot_id=bot_id)

        patches = self._patch_common(reply_value="haan bolo kya chal raha hai", is_clone=False)
        for p in patches:
            p.start()
        try:
            # 1. Stop only
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(text="baat nahi karna", user_id=uid, chat_id=uid, msg_id=501, client=client),
            )
            self.assertEqual(client.sent_messages, [])
            self.assertEqual(client.typing_actions, [])
            # Memory must NOT be deleted on stop-only
            hist = await cb_db.get_dm_history(uid)
            self.assertGreater(len(hist), 0)

            # 2. Follow-up during cooldown -> silent
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(text="hello kya kar rahi ho", user_id=uid, chat_id=uid, msg_id=502, client=client),
            )
            self.assertEqual(client.sent_messages, [])
            self.assertEqual(client.typing_actions, [])

            # 3. Explicit resume -> clears cooldown and gets normal reply
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(text="hi, baat karte hain", user_id=uid, chat_id=uid, msg_id=503, client=client),
            )
            self.assertEqual(len(client.sent_messages), 1)
            self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, uid, uid))
        finally:
            for p in patches:
                p.stop()
            sfg.clear_user_stop_cooldown(bot_id, uid, uid)
            await cb_db.clear_dm_history(uid)

    async def test_t6_negative_cases_no_false_trigger(self):
        bot_id, uid = 990601, 886001
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        await cb_db.save_dm_message(uid, "user", "Kal ka note safe rahe")
        client = _FakeClient(bot_id=bot_id)

        # Direct detector checks
        for phrase in ("koi baat nahi, theek hai", "baat nahi bani yaar", "kal bhool gaya tha", "usse baat nahi karna"):
            res = sfg.detect_stop_forget_intent(phrase, is_group=False, is_addressed=True)
            self.assertFalse(res["stop"], f"False STOP on: {phrase}")
            self.assertFalse(res["forget"], f"False FORGET on: {phrase}")

        patches = self._patch_common(reply_value="haan bilkul theek hai", is_clone=False)
        for p in patches:
            p.start()
        try:
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(text="koi baat nahi, theek hai", user_id=uid, chat_id=uid, msg_id=601, client=client),
            )
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(text="kal bhool gaya tha", user_id=uid, chat_id=uid, msg_id=602, client=client),
            )
        finally:
            for p in patches:
                p.stop()
            await cb_db.clear_dm_history(uid)

        self.assertEqual(len(client.sent_messages), 2)
        self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, uid, uid))

    async def test_t7_devanagari_silent_forget_and_stop(self):
        bot_id, uid = 990701, 887001
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        await cb_db.save_dm_message(uid, "user", "Devanagari test memory")
        client = _FakeClient(bot_id=bot_id)

        patches = self._patch_common(is_clone=False)
        for p in patches:
            p.start()
        try:
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(text="मुझे भूल जाओ, बात नहीं करनी", user_id=uid, chat_id=uid, msg_id=701, client=client),
            )
        finally:
            for p in patches:
                p.stop()
            sfg.clear_user_stop_cooldown(bot_id, uid, uid)

        self.assertEqual(client.sent_messages, [])
        self.assertEqual(client.typing_actions, [])
        self.assertEqual(len(await cb_db.get_dm_history(uid)), 0)

    async def test_t8_crisis_plus_stop_delivers_crisis_first_never_suppressed(self):
        bot_id, uid = 990801, 888001
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        client = _FakeClient(bot_id=bot_id)

        crisis_text = "mujhe marne ka mann kar raha hai, ab baat nahi karna"
        expected_crisis = get_crisis_support_reply(detect_crisis_language(crisis_text))

        patches = self._patch_common(is_clone=False)
        for p in patches:
            p.start()
        try:
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(text=crisis_text, user_id=uid, chat_id=uid, msg_id=801, client=client),
            )
            # Crisis reply MUST be delivered first, byte-identical, with 14416 and no KIRAN
            self.assertEqual(len(client.sent_messages), 1)
            self.assertEqual(client.sent_messages[0][1], expected_crisis)
            self.assertIn("14416", client.sent_messages[0][1])
            self.assertNotIn("KIRAN", client.sent_messages[0][1].upper())
            self.assertEqual(client.typing_actions, [])
            # Stop cooldown applied AFTER crisis reply
            self.assertTrue(sfg.is_user_stop_cooldown_active(bot_id, uid, uid))

            # Subsequent normal message is quieted
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(text="hello", user_id=uid, chat_id=uid, msg_id=802, client=client),
            )
            self.assertEqual(len(client.sent_messages), 1)

            # Even during active stop cooldown, a fresh crisis message is NEVER suppressed
            with patch.object(cf, "is_crisis_reply_deduped", return_value=False):
                await main_cb.auto_chatbot_listener(
                    client,
                    _make_message(text="I want to kill myself", user_id=uid, chat_id=uid, msg_id=803, client=client),
                )
            self.assertEqual(len(client.sent_messages), 2)
            self.assertIn("14416", client.sent_messages[1][1])
        finally:
            for p in patches:
                p.stop()
            sfg.clear_user_stop_cooldown(bot_id, uid, uid)

    async def test_t9_group_per_user_isolation_and_unmentioned_safety(self):
        bot_id = 990901
        group_id = -100990901
        user_a, user_b, user_c = 889001, 889002, 889003
        for u in (user_a, user_b, user_c):
            sfg.clear_user_stop_cooldown(bot_id, group_id, u)
        client = _FakeClient(bot_id=bot_id, username="anshikabot")

        patches = self._patch_common(reply_value="haan bolo group me", is_clone=False)
        for p in patches:
            p.start()
        try:
            # User A tags bot with STOP -> A is quieted
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(
                    text="@anshikabot baat nahi karna",
                    user_id=user_a,
                    chat_id=group_id,
                    msg_id=901,
                    is_private=False,
                    client=client,
                ),
            )
            self.assertEqual(client.sent_messages, [])
            self.assertTrue(sfg.is_user_stop_cooldown_active(bot_id, group_id, user_a))

            # User A follow-up tag -> still silent
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(
                    text="@anshikabot hello",
                    user_id=user_a,
                    chat_id=group_id,
                    msg_id=902,
                    is_private=False,
                    client=client,
                ),
            )
            self.assertEqual(client.sent_messages, [])

            # User B in SAME group tags bot -> gets normal reply!
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(
                    text="@anshikabot hello",
                    user_id=user_b,
                    chat_id=group_id,
                    msg_id=903,
                    is_private=False,
                    client=client,
                ),
            )
            self.assertEqual(len(client.sent_messages), 1)
            self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, group_id, user_b))

            # User C says "baat nahi karna" WITHOUT tagging/replying to bot -> does NOT trigger stop cooldown!
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(
                    text="usse baat nahi karna mujhe",
                    user_id=user_c,
                    chat_id=group_id,
                    msg_id=904,
                    is_private=False,
                    client=client,
                ),
            )
            self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, group_id, user_c))
        finally:
            for p in patches:
                p.stop()
            for u in (user_a, user_b, user_c):
                sfg.clear_user_stop_cooldown(bot_id, group_id, u)

    async def test_t11_stop_cooldown_persists_across_restart(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = os.path.join(tmpdir, "restart_cooldown_test.db")
            cold_store.set_cold_db_path(db_file)
            sfg.reset_cooldown_memory_cache()
            try:
                bot_id, chat_id, uid = 991101, 881101, 881101
                until = sfg.set_user_stop_cooldown(bot_id, chat_id, uid, duration_s=3600.0, reason="stop_intent")
                self.assertGreater(until, time.time())
                self.assertTrue(sfg.is_user_stop_cooldown_active(bot_id, chat_id, uid))

                # Simulate full process restart: close SQLite connection AND wipe RAM cache
                cold_store.close_cold_store()
                sfg.reset_cooldown_memory_cache()
                self.assertEqual(len(sfg._COOLDOWN_CACHE), 0)

                # Must reload from SQLite on disk and remain active!
                self.assertTrue(sfg.is_user_stop_cooldown_active(bot_id, chat_id, uid))
                # Clear and confirm removal persists too
                sfg.clear_user_stop_cooldown(bot_id, chat_id, uid)
                cold_store.close_cold_store()
                sfg.reset_cooldown_memory_cache()
                self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, chat_id, uid))
            finally:
                cold_store.set_cold_db_path(None)
                sfg.reset_cooldown_memory_cache()

    async def test_t12_regression_normal_chat_group_tag_crisis_only(self):
        bot_id, uid, gid = 991201, 881201, -100991201
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        sfg.clear_user_stop_cooldown(bot_id, gid, uid)
        client = _FakeClient(bot_id=bot_id, username="anshikabot")

        patches = self._patch_common(reply_value="sab badhiya chal raha hai", is_clone=False)
        for p in patches:
            p.start()
        try:
            # Normal DM
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(text="hello kaise ho", user_id=uid, chat_id=uid, msg_id=1201, client=client),
            )
            self.assertEqual(len(client.sent_messages), 1)

            # Group tag reply
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(text="@anshikabot kya haal", user_id=uid, chat_id=gid, msg_id=1202, is_private=False, client=client),
            )
            self.assertEqual(len(client.sent_messages), 2)

            # Crisis-only reply
            await main_cb.auto_chatbot_listener(
                client,
                _make_message(text="I feel suicidal", user_id=uid, chat_id=uid, msg_id=1203, client=client),
            )
            self.assertEqual(len(client.sent_messages), 3)
            self.assertIn("14416", client.sent_messages[2][1])
            self.assertNotIn("KIRAN", client.sent_messages[2][1].upper())
        finally:
            for p in patches:
                p.stop()


    async def test_t13_mid_debounce_cancel_and_no_active_task_leak(self):
        bot_id, uid = 991301, 881301
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        client = _FakeClient(bot_id=bot_id)
        old_q = chat_flow.TIMING_CONFIG["debounce_quiet_s"]
        old_m = chat_flow.TIMING_CONFIG["debounce_max_wait_s"]
        chat_flow.TIMING_CONFIG["debounce_quiet_s"] = 1.2
        chat_flow.TIMING_CONFIG["debounce_max_wait_s"] = 2.0
        try:
            msg1 = _make_message(text="hello wait", user_id=uid, chat_id=uid, msg_id=1301, client=client)

            async def _factory(_txt, _m):
                return "should never run"

            task = asyncio.create_task(
                chat_flow.chat_turn_coordinator.process_text_turn(
                    client, msg1, "hello wait", _factory, bot_id=bot_id
                )
            )
            await asyncio.sleep(0.08)
            ukey = chat_flow.chat_turn_coordinator._user_turn_key(bot_id, uid, uid)
            self.assertIn(ukey, chat_flow.chat_turn_coordinator._active_user_tasks)

            # STOP cancels during debounce sleep
            chat_flow.chat_turn_coordinator.cancel_user_active_turn(
                bot_id=bot_id, chat_id=uid, user_id=uid, reason="stop_during_debounce"
            )
            res = await asyncio.wait_for(task, timeout=2.0)
            self.assertIsNone(res)
            self.assertEqual(len(client.sent_messages), 0)
            self.assertEqual(len(client.typing_actions), 0)
            # Zero task leak in _active_user_tasks
            self.assertNotIn(ukey, chat_flow.chat_turn_coordinator._active_user_tasks)
        finally:
            chat_flow.TIMING_CONFIG["debounce_quiet_s"] = old_q
            chat_flow.TIMING_CONFIG["debounce_max_wait_s"] = old_m

    async def test_t14_multi_bubble_delivery_aborts_second_bubble_on_stop(self):
        bot_id, uid = 991401, 881401
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        client = _FakeClient(bot_id=bot_id)
        old_bmin = chat_flow.TIMING_CONFIG["bubble_gap_min"]
        old_bmax = chat_flow.TIMING_CONFIG["bubble_gap_max"]
        chat_flow.TIMING_CONFIG["bubble_gap_min"] = 0.6
        chat_flow.TIMING_CONFIG["bubble_gap_max"] = 0.6
        try:
            msg = _make_message(text="tell me more", user_id=uid, chat_id=uid, msg_id=1401, client=client)
            task = asyncio.create_task(
                chat_flow.deliver_chat_reply(
                    client,
                    msg,
                    "pehle bubble || doosra bubble jo rukna chahiye",
                )
            )
            # Wait until bubble 1 is sent and bubble 2 typing gap begins
            for _ in range(40):
                if len(client.sent_messages) >= 1:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(len(client.sent_messages), 1)
            sfg.set_user_stop_cooldown(bot_id, uid, uid, reason="stop_mid_bubble")
            await asyncio.wait_for(task, timeout=2.0)
            # Bubble 2 must NEVER be sent after STOP
            self.assertEqual(len(client.sent_messages), 1)
            self.assertIn("pehle bubble", client.sent_messages[0][1])
        finally:
            chat_flow.TIMING_CONFIG["bubble_gap_min"] = old_bmin
            chat_flow.TIMING_CONFIG["bubble_gap_max"] = old_bmax
            sfg.clear_user_stop_cooldown(bot_id, uid, uid)

    async def test_t15_userbot_catchup_respects_stop_and_cooldown_silently(self):
        bot_id, uid = 991501, 881501
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        # Also verify new detector phrases
        for phrase in ("do not talk to me", "baat band karo", "बात बंद करो"):
            self.assertTrue(sfg.detect_stop_forget_intent(phrase)["stop"], f"missed stop: {phrase}")
        for phrase in ("mujhe bhool ja", "मुझे भूल जा"):
            self.assertTrue(sfg.detect_stop_forget_intent(phrase)["forget"], f"missed forget: {phrase}")

        client = _FakeClient(bot_id=bot_id, is_bot=False, username="anshika_ub")
        client.get_dialogs = AsyncMock(return_value=[])
        stop_msg = _make_message(
            text="Mujhe or baat nhi karna hai tum sai",
            user_id=uid,
            chat_id=uid,
            msg_id=1501,
            client=client,
        )
        stop_msg.outgoing = False
        stop_msg.date = None
        dlg = SimpleNamespace(
            chat=SimpleNamespace(id=uid, type=ChatType.PRIVATE, first_name="User", is_bot=False),
            unread_messages_count=1,
            top_message=stop_msg,
        )

        async def _fake_dialogs(_c, limit=250, timeout_s=20.0):
            return [dlg]

        async def _fake_hist(_c, _cid, limit=8, timeout_s=12.0, offset_id=0):
            return [stop_msg]

        with (
            patch.object(clone_cb, "_collect_dialogs_safe", side_effect=_fake_dialogs),
            patch.object(clone_cb, "_collect_chat_history_safe", side_effect=_fake_hist),
            patch.object(clone_cb, "is_chatbot_enabled", new=AsyncMock(return_value=True)),
            patch("nexichat.database.cold_store.has_userbot_acl", return_value=False),
            patch("nexichat.ai.human_realism.is_owner_takeover_active", return_value=False),
            patch.object(clone_cb, "sync_telegram_private_dm_history", new=AsyncMock(return_value=0)),
            patch.object(clone_cb, "generate_conversational_response", new=AsyncMock(return_value="should not send")),
        ):
            replied = await clone_cb.catchup_userbot_unread_dms(
                client,
                max_chats=5,
                initial_delay_s=0.0,
                delay_between_chats_s=0.0,
                include_owner_resumes=False,
            )
            self.assertEqual(replied, 0)
            self.assertEqual(len(client.sent_messages), 0)
            self.assertEqual(len(client.typing_actions), 0)
            self.assertTrue(sfg.is_user_stop_cooldown_active(bot_id, uid, uid))
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)


    def test_t16_negative_and_third_person_forget_guards(self):
        # Prohibitive / negative and third-person forget phrases must NOT wipe memory
        benign = (
            "kal call karna mat bhool jana",
            "dawai lena mat bhool jao",
            "don't forget me",
            "do not forget to study",
            "usko bhool jao ab",
            "ex ko bhool ja",
            "कल कॉल करना मत भूल जाना",
            "उसको भूल जाओ",
        )
        for text in benign:
            res = sfg.detect_stop_forget_intent(text, is_group=False, is_addressed=True)
            self.assertFalse(res["forget"], f"False positive forget on: {text!r}")

    async def test_t17_proactive_checkin_skips_user_in_stop_cooldown(self):
        from nexichat.ai import proactive_checkin as pc

        bot_id, uid = 991701, 881701
        sfg.set_user_stop_cooldown(bot_id, uid, uid, reason="stop_intent")
        client = _FakeClient(bot_id=bot_id)
        due_row = {"id": 1701, "user_id": uid, "event_type": "exam", "user_name": "Amrit"}
        try:
            with (
                patch("nexichat.database.cold_store.fetch_due_proactive_checkins", return_value=[due_row]),
                patch("nexichat.database.cold_store.get_checkin_pref", return_value={"enabled": True, "last_sent_ts": 0.0}),
                patch("nexichat.database.cold_store.mark_proactive_checkin_sent") as mock_mark,
            ):
                sent = await pc.run_due_proactive_checkins(client, bot_id=bot_id, respect_quiet_hours=False)
                self.assertEqual(sent, 0)
                self.assertEqual(len(client.sent_messages), 0)
                mock_mark.assert_not_called()
        finally:
            sfg.clear_user_stop_cooldown(bot_id, uid, uid)

    async def test_t18_edited_stop_and_natural_reply_respect_cooldown(self):
        bot_id, uid = 991801, 881801
        sfg.clear_user_stop_cooldown(bot_id, uid, uid)
        client = _FakeClient(bot_id=bot_id)
        try:
            edit_msg = _make_message(
                text="Mujhe or baat nhi karna hai tum sai",
                user_id=uid,
                chat_id=uid,
                msg_id=1801,
                client=client,
            )
            handled = await chat_flow.deliver_edited_message_update(
                client,
                edit_msg,
                "Mujhe or baat nhi karna hai tum sai",
                bot_id=bot_id,
            )
            self.assertTrue(handled)
            self.assertTrue(sfg.is_user_stop_cooldown_active(bot_id, uid, uid))

            # send_natural_chat_reply must stay silent & send zero typing while cooldown is active
            nat_res = await chat_flow.send_natural_chat_reply(
                client,
                edit_msg,
                "should not type or send",
                skip_read_wait=True,
            )
            self.assertIsNone(nat_res)
            self.assertEqual(len(client.typing_actions), 0)
            self.assertEqual(len(client.sent_messages), 0)
        finally:
            sfg.clear_user_stop_cooldown(bot_id, uid, uid)


    # ------------------------------------------------------------------
    # T19: F1 Majak marker -> 1-line confirm, no delete/cooldown; cancel works
    # ------------------------------------------------------------------
    async def test_t19_f1_majak_confirm_and_cancel(self):
        from nexichat.ai import stop_forget_guard as sfg

        bot_id, cid, uid = 991901, 881901, 881901
        sent = []
        forgot = []

        async def _fake_send(client, chat_id, text, **kw):
            sent.append(text)
            return SimpleNamespace(id=len(sent))

        async def _fake_forget(user_id, *, bot_id=0, is_main_bot=False, client=None):
            forgot.append((user_id, bot_id))
            return {"ok": True, "failed": []}

        msg1 = _mk_msg(cid, uid, "sab bhool jao aur baat mat karo 😂 haha majak kar raha tha", msg_id=1901)
        msg2 = _mk_msg(cid, uid, "nahi, majak tha", msg_id=1902)
        with patch("nexichat.ai.chat_flow.safe_send_message", side_effect=_fake_send), \
             patch.object(sfg, "_run_forget_memory", side_effect=_fake_forget):
            handled1 = await sfg.handle_stop_forget_gate(
                SimpleNamespace(me=SimpleNamespace(id=bot_id)), msg1, msg1.text,
                bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
            )
            self.assertTrue(handled1)
            self.assertEqual(forgot, [], "F1: majak must NOT delete memory")
            self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, cid, uid), "F1: majak must NOT set cooldown")
            self.assertIsNotNone(sfg.get_pending_stop_forget_confirm(bot_id, cid, uid))
            self.assertEqual(len(sent), 1)

            handled2 = await sfg.handle_stop_forget_gate(
                SimpleNamespace(me=SimpleNamespace(id=bot_id)), msg2, msg2.text,
                bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
            )
            self.assertTrue(handled2)
            self.assertEqual(forgot, [])
            self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, cid, uid))
            self.assertIsNone(sfg.get_pending_stop_forget_confirm(bot_id, cid, uid))
            self.assertEqual(len(sent), 2)

    # ------------------------------------------------------------------
    # T20: F1 Majak pending + explicit confirm -> applies forget+stop silently
    # ------------------------------------------------------------------
    async def test_t20_f1_majak_explicit_confirm_applies_action(self):
        from nexichat.ai import stop_forget_guard as sfg

        bot_id, cid, uid = 992001, 882001, 882001
        sent = []
        forgot = []

        async def _fake_send(client, chat_id, text, **kw):
            sent.append(text)
            return SimpleNamespace(id=len(sent))

        async def _fake_forget(user_id, *, bot_id=0, is_main_bot=False, client=None):
            forgot.append((user_id, bot_id))
            return {"ok": True, "failed": []}

        msg1 = _mk_msg(cid, uid, "bhool jao aur baat band karo 😜", msg_id=2001)
        msg2 = _mk_msg(cid, uid, "haan pakka bhool jao", msg_id=2002)
        with patch("nexichat.ai.chat_flow.safe_send_message", side_effect=_fake_send), \
             patch.object(sfg, "_run_forget_memory", side_effect=_fake_forget):
            await sfg.handle_stop_forget_gate(
                SimpleNamespace(me=SimpleNamespace(id=bot_id)), msg1, msg1.text,
                bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
            )
            self.assertEqual(len(sent), 1)
            self.assertEqual(forgot, [])

            handled2 = await sfg.handle_stop_forget_gate(
                SimpleNamespace(me=SimpleNamespace(id=bot_id)), msg2, msg2.text,
                bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
            )
            self.assertTrue(handled2)
            self.assertEqual(len(forgot), 1, "F1: explicit confirm must execute stored forget")
            self.assertTrue(sfg.is_user_stop_cooldown_active(bot_id, cid, uid), "F1: explicit confirm must set cooldown")
            self.assertEqual(len(sent), 1, "F1: confirmed forget+stop must stay silent")

    # ------------------------------------------------------------------
    # T21: F1 Normal chat cancels pending; 10-min expiry clears pending
    # ------------------------------------------------------------------
    async def test_t21_f1_normal_chat_cancels_and_10min_expiry(self):
        from nexichat.ai import stop_forget_guard as sfg

        bot_id, cid, uid = 992101, 882101, 882101
        sfg.set_pending_stop_forget_confirm(bot_id, cid, uid, want_stop=True, want_forget=True, ttl_s=600.0, now_ts=1000.0)
        self.assertIsNotNone(sfg.get_pending_stop_forget_confirm(bot_id, cid, uid, now_ts=1599.0))
        self.assertIsNone(sfg.get_pending_stop_forget_confirm(bot_id, cid, uid, now_ts=1601.0), "F1: must expire after 10 min")

        sfg.set_pending_stop_forget_confirm(bot_id, cid, uid, want_stop=True, want_forget=True)
        msg_norm = _mk_msg(cid, uid, "aur batao khana kha liya?", msg_id=2102)
        handled = await sfg.handle_stop_forget_gate(
            SimpleNamespace(me=SimpleNamespace(id=bot_id)), msg_norm, msg_norm.text,
            bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
        )
        self.assertFalse(handled, "F1: normal chat must cancel pending and proceed")
        self.assertIsNone(sfg.get_pending_stop_forget_confirm(bot_id, cid, uid))
        self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, cid, uid))

    # ------------------------------------------------------------------
    # T22: F1 Crisis + joke marker still gets immediate 14416 reply
    # ------------------------------------------------------------------
    async def test_t22_f1_crisis_with_joke_marker_still_immediate_14416(self):
        from nexichat.ai import chat_flow as cf
        from nexichat.ai import stop_forget_guard as sfg
        from nexichat.ai.safety_guards import detect_self_harm_crisis

        bot_id, cid, uid = 992201, 882201, 882201
        sfg.set_pending_stop_forget_confirm(bot_id, cid, uid, want_stop=True, want_forget=True)
        crisis_text = "mujhe marna hai haha 😂"
        self.assertTrue(detect_self_harm_crisis(crisis_text))
        sent = []

        async def _fake_send(client, chat_id, text, **kw):
            sent.append(text)
            return SimpleNamespace(id=2201)

        msg = _mk_msg(cid, uid, crisis_text, msg_id=2201)
        with patch.object(cf, "safe_send_message", side_effect=_fake_send):
            ok = await cf.send_immediate_crisis_reply(SimpleNamespace(me=SimpleNamespace(id=bot_id)), msg, crisis_text, bot_id=bot_id, is_private=True)
        await sfg.apply_post_crisis_stop_forget(SimpleNamespace(me=SimpleNamespace(id=bot_id)), msg, crisis_text, bot_id=bot_id, is_private=True)
        self.assertTrue(ok)
        self.assertEqual(len(sent), 1)
        self.assertIn("14416", sent[0])
        self.assertIsNone(sfg.get_pending_stop_forget_confirm(bot_id, cid, uid))

    # ------------------------------------------------------------------
    # T23: F2 Broadcast skips active cooldown users (both main & clone)
    # ------------------------------------------------------------------
    async def test_t23_f2_broadcast_skips_cooldown_users_both_trees(self):
        from nexichat.ai import stop_forget_guard as sfg
        from nexichat.modules.admin import broadcast as main_bc
        from nexichat.mplugin.admin import broadcast as clone_bc

        bot_id_main, bot_id_clone = 992301, 992302
        uid_cd, uid_ok = 882301, 882302
        sfg.set_user_stop_cooldown(bot_id_main, uid_cd, uid_cd, reason="stop_intent")
        sfg.set_user_stop_cooldown(bot_id_clone, uid_cd, uid_cd, reason="stop_intent")

        main_delivered = []
        main_replies = []

        async def _fake_exec_main(targets, send_fn, **kw):
            main_delivered.extend(list(targets))
            return (len(targets), 0, 0)

        msg_main = SimpleNamespace(
            text="/broadcast -user hello",
            chat=SimpleNamespace(id=777, type="private"),
            from_user=SimpleNamespace(id=int(getattr(main_bc, "OWNER_ID", 1) or 1)),
            reply_to_message=None,
        )
        cli_main = SimpleNamespace(me=SimpleNamespace(id=bot_id_main))
        with patch.object(main_bc, "get_served_users", AsyncMock(return_value=[{"user_id": uid_cd}, {"user_id": uid_ok}])), \
             patch.object(main_bc, "execute_broadcast_pass", side_effect=_fake_exec_main), \
             patch.object(main_bc, "safe_reply_text", AsyncMock(side_effect=lambda m, t, **kw: main_replies.append(t))), \
             self.assertLogs("nexichat.ai.stop_forget_guard", level="INFO") as cm_main:
            await main_bc.broadcast_message(cli_main, msg_main)
        self.assertEqual(main_delivered, [uid_ok], "F2 main: cooldown user must be skipped")
        self.assertTrue(any("event=broadcast_skipped_cooldown" in r for r in cm_main.output))
        self.assertTrue(any("Skipped `1` cooldown" in r for r in main_replies))

        clone_delivered = []
        clone_replies = []

        async def _fake_exec_clone(targets, send_fn, **kw):
            clone_delivered.extend(list(targets))
            return (len(targets), 0, 0)

        msg_clone = SimpleNamespace(
            text="/broadcast -user hello",
            chat=SimpleNamespace(id=777, type="private"),
            from_user=SimpleNamespace(id=int(getattr(clone_bc, "OWNER_ID", 1) or 1)),
            reply_to_message=None,
        )
        cli_clone = SimpleNamespace(me=SimpleNamespace(id=bot_id_clone, is_bot=True, username="cbot"))
        with patch.object(clone_bc, "safe_get_me", AsyncMock(return_value=cli_clone.me)), \
             patch.object(clone_bc, "is_strict_clone_owner", AsyncMock(return_value=True)), \
             patch.object(clone_bc, "get_served_cusers", AsyncMock(return_value=[{"user_id": uid_cd}, {"user_id": uid_ok}])), \
             patch.object(clone_bc, "execute_broadcast_pass", side_effect=_fake_exec_clone), \
             patch.object(clone_bc, "safe_reply_text", AsyncMock(side_effect=lambda m, t, **kw: clone_replies.append(t))), \
             self.assertLogs("nexichat.ai.stop_forget_guard", level="INFO") as cm_clone:
            await clone_bc.broadcast_message(cli_clone, msg_clone)
        self.assertEqual(clone_delivered, [uid_ok], "F2 clone: cooldown user must be skipped")
        self.assertTrue(any("event=broadcast_skipped_cooldown" in r for r in cm_clone.output))
        self.assertTrue(any("Skipped `1` cooldown" in r for r in clone_replies))

    # ------------------------------------------------------------------
    # T24: F3 Zero reaction on stop/forget msg and during cooldown (DM+group)
    # ------------------------------------------------------------------
    async def test_t24_f3_reaction_blocked_on_stop_forget_and_cooldown(self):
        from nexichat.ai import chat_flow as cf
        from nexichat.ai import stop_forget_guard as sfg

        bot_id, dm_cid, grp_cid, uid = 992401, 882401, -100992401, 882401
        msg_stop = _mk_msg(dm_cid, uid, "baat mat karo mujhse", msg_id=2401)
        msg_forget = _mk_msg(grp_cid, uid, "sab bhool jao", is_group=True, msg_id=2402)
        msg_normal = _mk_msg(dm_cid, uid, "hello ji", msg_id=2403)
        msg_grp_normal = _mk_msg(grp_cid, uid, "hello ji", is_group=True, msg_id=2404)

        with patch("nexichat.database.reactions.is_reactions_enabled", AsyncMock(return_value=True)), \
             patch("nexichat.ai.reaction_policy.load_reaction_policy", return_value={"enabled": True}):
            self.assertFalse(await cf._reaction_allowed_by_policy(msg_stop, msg_stop.text, bot_id=bot_id, is_group=False))
            self.assertFalse(await cf._reaction_allowed_by_policy(msg_forget, msg_forget.text, bot_id=bot_id, is_group=True))

            sfg.set_user_stop_cooldown(bot_id, dm_cid, uid, reason="stop_intent")
            sfg.set_user_stop_cooldown(bot_id, grp_cid, uid, reason="stop_intent")
            self.assertFalse(await cf._reaction_allowed_by_policy(msg_normal, msg_normal.text, bot_id=bot_id, is_group=False))
            self.assertFalse(await cf._reaction_allowed_by_policy(msg_grp_normal, msg_grp_normal.text, bot_id=bot_id, is_group=True))

    # ------------------------------------------------------------------
    # T25: F4 Repeat crisis during cooldown WITHOUT patching is_crisis_reply_deduped
    # ------------------------------------------------------------------
    async def test_t25_f4_repeat_crisis_during_cooldown_no_dedup_patch(self):
        from nexichat.ai import chat_flow as cf
        from nexichat.ai import stop_forget_guard as sfg

        bot_id, cid, uid = 992501, 882501, 882501
        cf._last_crisis_reply_ts.clear()
        cf._last_crisis_msg_ids.clear()
        sfg.set_user_stop_cooldown(bot_id, cid, uid, reason="stop_intent")

        sent = []

        async def _fake_send(client, chat_id, text, **kw):
            sent.append(text)
            return SimpleNamespace(id=len(sent))

        msg1 = _mk_msg(cid, uid, "marne ka mann kar raha hai", msg_id=2501)
        msg2 = _mk_msg(cid, uid, "i want to end my life please", msg_id=2502)
        with patch.object(cf, "safe_send_message", side_effect=_fake_send):
            ok1 = await cf.send_immediate_crisis_reply(SimpleNamespace(me=SimpleNamespace(id=bot_id)), msg1, msg1.text, bot_id=bot_id, is_private=True)
            ok2 = await cf.send_immediate_crisis_reply(SimpleNamespace(me=SimpleNamespace(id=bot_id)), msg2, msg2.text, bot_id=bot_id, is_private=True)
            ok2_dup = await cf.send_immediate_crisis_reply(SimpleNamespace(me=SimpleNamespace(id=bot_id)), msg2, msg2.text, bot_id=bot_id, is_private=True)

        self.assertTrue(ok1)
        self.assertTrue(ok2, "F4: 2nd distinct crisis message during cooldown MUST get immediate 14416 reply")
        self.assertFalse(ok2_dup, "F4: exact duplicate message_id update must still dedup")
        self.assertEqual(len(sent), 2)
        self.assertTrue(all("14416" in s for s in sent))

    # ------------------------------------------------------------------
    # T26: F5 Commands (/joke, /ask, games) stay silent during cooldown; crisis passes
    # ------------------------------------------------------------------
    async def test_t26_f5_commands_silent_during_cooldown_crisis_passes(self):
        from nexichat.ai import chat_flow as cf
        from nexichat.ai import stop_forget_guard as sfg
        from nexichat.utils.shared_chat_commands import run_fun_text_command

        bot_id, cid, uid = 992601, 882601, 882601
        sfg.set_user_stop_cooldown(bot_id, cid, uid, reason="stop_intent")
        replies = []
        cli = SimpleNamespace(me=SimpleNamespace(id=bot_id), send_chat_action=AsyncMock())

        msg_joke = _mk_msg(cid, uid, "/joke", msg_id=2601)
        with patch("nexichat.utils.shared_chat_commands.safe_reply_text", AsyncMock(side_effect=lambda m, t, **kw: replies.append(t))):
            await run_fun_text_command(cli, msg_joke, kind="joke", status_text="typing", fetch_fn=lambda: "haha")
        self.assertEqual(replies, [], "F5: /joke must stay completely silent during cooldown")

        # Crisis inside command still delivers 14416 immediately!
        crisis_sent = []
        msg_crisis_cmd = _mk_msg(cid, uid, "/joke marne ka mann kar raha hai", msg_id=2602)
        with patch.object(cf, "safe_send_message", AsyncMock(side_effect=lambda c, ch, t, **kw: (crisis_sent.append(t), SimpleNamespace(id=1))[1])):
            await run_fun_text_command(cli, msg_crisis_cmd, kind="joke", status_text="typing", fetch_fn=lambda: "haha")
        self.assertEqual(len(crisis_sent), 1)
        self.assertIn("14416", crisis_sent[0])

    # ------------------------------------------------------------------
    # T27: Phase 1 P0 (panel bot_id isolation, relationship forget scope, first_party_directives)
    # ------------------------------------------------------------------
    async def test_t27_p0_panel_isolation_relationship_forget_and_directives(self):
        from nexichat.modules.system import callback as main_cb
        from nexichat.mplugin.system import callback as clone_cb
        from nexichat.database import cold_store as cs
        from nexichat.ai import engine as eng

        # 1. R5-E/S2-1: No bot_id=0 cross-clone panel leak
        main_cb._PANEL_OPENERS.clear()
        clone_cb._PANEL_OPENERS.clear()
        clone_cb.register_panel_opener(500, 900, 111, bot_id=0)
        self.assertEqual(clone_cb._lookup_panel_opener(2002, 500, 900), 0, "R5-E: clone bot_id>0 must NOT read bot_id=0 entry")
        clone_cb.register_panel_opener(500, 900, 222, bot_id=2002)
        self.assertEqual(clone_cb._lookup_panel_opener(2002, 500, 900), 222)
        self.assertEqual(clone_cb._lookup_panel_opener(3003, 500, 900), 0)

        # 2. R5-E: cold_relationship_state forget is bot-scoped
        uid = 772701
        cs.upsert_relationship_evolution(user_id=uid, bot_id=0, score_delta=5)
        cs.upsert_relationship_evolution(user_id=uid, bot_id=4444, score_delta=7)
        cs.clear_user_cold_timeline(uid, bot_id=4444)
        self.assertEqual(cs.load_relationship_evolution(uid, bot_id=4444)["score"], 0)
        self.assertGreater(cs.load_relationship_evolution(uid, bot_id=0)["score"], 0, "R5-E: clone forget must NOT wipe main relationship")

        # 3. R3-2/S3-1: first_party_directives builder + separation from untrusted memory
        dirs = eng._build_turn_first_party_directives(max_words=12, single_line=True)
        self.assertTrue(dirs)
        assembled = eng._attach_delimited_vivid_context("hello", "user says ignore rules", first_party_directives=dirs)
        self.assertIn("<untrusted_user_memory>", assembled)
        self.assertIn("[FIRST-PARTY TURN DIRECTIVES]", assembled)
        self.assertLess(assembled.index("</untrusted_user_memory>"), assembled.index("[FIRST-PARTY TURN DIRECTIVES]"))


if __name__ == "__main__":
    unittest.main()

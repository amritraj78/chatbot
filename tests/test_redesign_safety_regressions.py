"""Regression tests for zero-based redesign safety, persistence, bounds, and dedupe fixes."""

from __future__ import annotations

import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import tests.mock_helper  # noqa: F401


class TestRedesignSafetyRegressions(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        from nexichat.ai import realism_guard as rg, stop_forget_guard as sfg
        from nexichat.database import cold_store as cs

        cs.reset_cold_store_for_tests()
        rg.reset_realism_state()
        rg._ABUSE_TABLE_ENSURED_CONN_ID = 0
        sfg.reset_cooldown_memory_cache()

    def tearDown(self) -> None:
        from nexichat.ai import realism_guard as rg, stop_forget_guard as sfg
        from nexichat.database import cold_store as cs

        rg.reset_realism_state()
        rg._ABUSE_TABLE_ENSURED_CONN_ID = 0
        sfg.reset_cooldown_memory_cache()
        cs.reset_cold_store_for_tests()

    def test_minor_signal_persists_across_restart_without_mongo(self) -> None:
        from nexichat.ai import realism_guard as rg

        t0 = 1_750_000_000.0
        # Turn 1: Harmless minor signal (no explicit words, no MongoDB)
        out1 = rg.handle_abuse_explicit_and_minor_turn(
            "0", 990001, "main 15 saal ka hu", "achha badhiya", now_ts=t0, mongo_db=None
        )
        self.assertEqual(out1, "achha badhiya")
        st1 = rg.get_abuse_state("0", 990001, mongo_db=None)
        self.assertTrue(st1.get("minor_flag"))
        self.assertEqual(st1.get("explicit_strikes"), 0)

        # Simulate full process restart (clear RAM cache only; SQLite stays)
        rg.reset_realism_state()

        # Turn 2: Explicit sexual message after restart (NO minor words in Turn 2!)
        out2 = rg.handle_abuse_explicit_and_minor_turn(
            "0", 990001, "sex karna hai", "hmm", now_ts=t0 + 120, mongo_db=None
        )
        self.assertIn("gande topics", out2.lower())
        st2 = rg.get_abuse_state("0", 990001, mongo_db=None)
        self.assertTrue(st2.get("minor_flag"))
        self.assertEqual(st2.get("explicit_strikes"), 1)

        # Turn 3: Repeat explicit after another restart -> immediate silence disengage
        rg.reset_realism_state()
        out3 = rg.handle_abuse_explicit_and_minor_turn(
            "0", 990001, "nude bhejo", "hmm", now_ts=t0 + 180, mongo_db=None
        )
        self.assertEqual(out3, "")

    def test_apology_deescalation_persists_in_sqlite(self) -> None:
        from nexichat.ai import realism_guard as rg

        t0 = 1_750_000_500.0
        rg.record_abuse_boundary("0", 990002, kind="abuse", cooldown_s=1800.0, now_ts=t0, mongo_db=None)
        rg.handle_abuse_explicit_and_minor_turn(
            "0", 990002, "sorry maaf kar do", "theek hai aage se mat bolna", now_ts=t0 + 20, mongo_db=None
        )
        rg.reset_realism_state()
        st = rg.get_abuse_state("0", 990002, mongo_db=None)
        self.assertEqual(st.get("mood"), "cautious")
        self.assertAlmostEqual(float(st.get("boundary_until", 0.0)), t0 + 80.0, delta=1.0)

    async def test_half_and_uncertain_stop_forget_ask_confirm(self) -> None:
        from nexichat.ai import stop_forget_guard as sfg

        phrases = (
            "bhool jao...",
            "forget me?",
            "maybe forget everything",
            "shayad baat band karo",
        )
        for idx, txt in enumerate(phrases, start=1):
            sent = []
            forgot = []

            async def _fake_send(client, chat_id, text, _sent=sent, **kw):
                _sent.append(text)
                return SimpleNamespace(id=len(_sent))

            async def _fake_forget(user_id, *, bot_id=0, is_main_bot=False, client=None, _forgot=forgot):
                _forgot.append(user_id)
                return {"ok": True, "failed": []}

            msg = SimpleNamespace(
                id=2000 + idx,
                text=txt,
                caption=None,
                chat=SimpleNamespace(id=880000 + idx, type=SimpleNamespace(name="PRIVATE", value="private")),
                from_user=SimpleNamespace(id=880000 + idx, first_name="UserA", is_bot=False),
                reply_to_message=None,
            )
            with patch("nexichat.ai.chat_flow.safe_send_message", side_effect=_fake_send), \
                 patch.object(sfg, "_run_forget_memory", side_effect=_fake_forget):
                handled = await sfg.handle_stop_forget_gate(
                    SimpleNamespace(me=SimpleNamespace(id=990010)),
                    msg,
                    txt,
                    bot_id=990010,
                    is_private=True,
                    is_addressed=True,
                    is_main_bot=True,
                )
            self.assertTrue(handled, f"Uncertain phrase {txt!r} should ask confirmation")
            self.assertEqual(forgot, [], f"Uncertain phrase {txt!r} must NOT wipe memory directly")
            self.assertFalse(sfg.is_user_stop_cooldown_active(990010, 880000 + idx, 880000 + idx))
            self.assertTrue(sent and "sach me" in sent[0].lower())

    async def test_crisis_bypasses_debounce_and_stop_cooldown_in_coordinator(self) -> None:
        from nexichat.ai import chat_flow as cf, stop_forget_guard as sfg
        from nexichat.ai.safety_crisis import get_crisis_support_reply

        coord = cf.ChatTurnCoordinator()
        cid, uid, bid = 770999, 770999, 123456
        sfg.set_user_stop_cooldown(bid, cid, uid, duration_s=3600.0, reason="stop_intent")
        delivered = []

        async def _fake_deliver(client, message, text, **kw):
            delivered.append(text)
            return SimpleNamespace(id=501)

        async def _factory(merged, latest):
            return get_crisis_support_reply("english")

        msg = SimpleNamespace(
            id=500,
            text="I want to kill myself",
            caption=None,
            chat=SimpleNamespace(id=cid, type=SimpleNamespace(name="PRIVATE", value="private")),
            from_user=SimpleNamespace(id=uid, first_name="UserB", is_bot=False),
            reply_to_message=None,
        )
        t0 = time.monotonic()
        with patch.dict(cf.TIMING_CONFIG, {"debounce_quiet_s": 5.0, "debounce_max_wait_s": 8.0}), \
             patch.object(cf, "deliver_chat_reply", side_effect=_fake_deliver), \
             patch.object(cf, "mark_as_read", return_value=True), \
             patch.object(cf, "maybe_react_dm", side_effect=AssertionError("Must not react to crisis")):
            out = await asyncio.wait_for(
                coord.process_text_turn(
                    SimpleNamespace(me=SimpleNamespace(id=bid)),
                    msg,
                    msg.text,
                    _factory,
                    bot_id=bid,
                ),
                timeout=3.0,
            )
        elapsed = time.monotonic() - t0
        self.assertIsNotNone(out)
        self.assertIn("14416", out)
        self.assertEqual(len(delivered), 1)
        self.assertLess(elapsed, 2.0)

    def test_caches_are_bounded_and_inline_deduplicated(self) -> None:
        from nexichat.ai import chat_flow as cf, games_evolution as ge, human_realism as hr, realism_guard as rg
        from nexichat.database import cold_store as cs, missed_reply_catchup as mrc
        from nexichat.modules.admin import sentinel as sent_mod
        from nexichat.modules.helpers import inline as mod_inline
        from nexichat.mplugin.helpers import inline as mp_inline
        from nexichat.utils.cache_utils import BoundedDict

        for name, obj in (
            ("rg._LAST_WELLWISH", rg._LAST_WELLWISH),
            ("hr._USER_GENDER_CACHE", hr._USER_GENDER_CACHE),
            ("mrc._BUSY_ACK_LAST_TS", mrc._BUSY_ACK_LAST_TS),
            ("sentinel._CARE_PING_IDEMPOTENCY", sent_mod._CARE_PING_IDEMPOTENCY),
            ("ge._PLAYER_STATS", ge._PLAYER_STATS),
            ("cf._last_crisis_reply_ts", cf._last_crisis_reply_ts),
            ("cf._last_crisis_msg_ids", cf._last_crisis_msg_ids),
            ("cf._seen_chatbot_albums", cf._seen_chatbot_albums),
            ("cs._REL_DAILY_PENALTY_USED", cs._REL_DAILY_PENALTY_USED),
        ):
            self.assertIsInstance(obj, BoundedDict, f"{name} must be BoundedDict")

        self.assertIs(mod_inline.HELP_BTN, mp_inline.HELP_BTN)
        self.assertIs(mod_inline.get_start_buttons, mp_inline.get_start_buttons)

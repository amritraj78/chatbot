"""Behavioural regression tests for combined wave closures (R5-C, R5-E, R3-2/S3-1, standby gate, safe_get_me)."""

from __future__ import annotations

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.mock_helper import setup_mocks

setup_mocks()


class TestCombinedWaveClosures(unittest.IsolatedAsyncioTestCase):
    async def test_safe_get_me_distinct_clients_same_name_do_not_collide(self):
        from nexichat.utils import tg_compat

        tg_compat._SAFE_GET_ME_CACHE.clear()
        c1 = SimpleNamespace(name="shared_clone_name", me=None)
        c1.get_me = AsyncMock(return_value=SimpleNamespace(id=101, username="bot_one"))
        c2 = SimpleNamespace(name="shared_clone_name", me=None)
        c2.get_me = AsyncMock(return_value=SimpleNamespace(id=202, username="bot_two"))

        m1 = await tg_compat.safe_get_me(c1)
        m2 = await tg_compat.safe_get_me(c2)

        self.assertEqual(m1.id, 101)
        self.assertEqual(m2.id, 202)
        self.assertEqual(c1.get_me.await_count, 1)
        self.assertEqual(c2.get_me.await_count, 1)

    async def test_standby_suppresses_reply_edit_send(self):
        from nexichat.utils import tg_compat

        msg = SimpleNamespace(
            reply_text=AsyncMock(return_value="replied"),
            edit_text=AsyncMock(return_value="edited"),
        )
        client = SimpleNamespace(send_message=AsyncMock(return_value="sent"))

        with patch.object(tg_compat, "is_instance_leader_for_reply", return_value=False):
            r1 = await tg_compat.safe_reply_text(msg, "hello")
            r2 = await tg_compat.safe_edit_text(msg, "updated")
            r3 = await tg_compat.safe_send_message(client, 12345, "ping")

        self.assertIsNone(r1)
        self.assertIsNone(r2)
        self.assertIsNone(r3)
        msg.reply_text.assert_not_awaited()
        msg.edit_text.assert_not_awaited()
        client.send_message.assert_not_awaited()

    async def test_standby_suppresses_main_and_clone_auto_reactions(self):
        from nexichat.modules.chat import reaction as main_rx
        from nexichat.mplugin.chat import reaction as clone_rx
        from nexichat.utils import tg_compat

        msg = SimpleNamespace(
            empty=False,
            service=False,
            chat=SimpleNamespace(id=999, type="private"),
            from_user=SimpleNamespace(id=555, is_bot=False),
            via_bot=None,
            text="hi",
            caption=None,
            id=10,
        )
        client = SimpleNamespace(me=SimpleNamespace(id=111, is_bot=True))

        with (
            patch.object(tg_compat, "is_instance_leader_for_reply", return_value=False),
            patch.object(main_rx, "is_reactions_enabled", new=AsyncMock(return_value=True)) as m_en,
            patch.object(clone_rx, "is_reactions_enabled", new=AsyncMock(return_value=True)) as c_en,
        ):
            await main_rx.auto_react_handler(client, msg)
            await clone_rx.clone_auto_react_handler(client, msg)

        m_en.assert_not_awaited()
        c_en.assert_not_awaited()

    def test_panel_opener_no_cross_bot_zero_leak(self):
        from nexichat.modules.system import callback as main_cb
        from nexichat.mplugin.system import callback as clone_cb

        main_cb._PANEL_OPENERS.clear()
        clone_cb._PANEL_OPENERS.clear()

        main_cb.register_panel_opener(100, 200, 9001, bot_id=0)
        self.assertEqual(main_cb._lookup_panel_opener(777, 100, 200), 0)
        self.assertEqual(main_cb._lookup_panel_opener(0, 100, 200), 9001)

        clone_cb.register_panel_opener(100, 200, 9002, bot_id=0)
        self.assertEqual(clone_cb._lookup_panel_opener(888, 100, 200), 0)
        self.assertEqual(clone_cb._lookup_panel_opener(0, 100, 200), 9002)

    def test_cold_store_clone_forget_preserves_main_relationship_and_prefs(self):
        from nexichat.database import cold_store

        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "cold.sqlite")
            prev_path = cold_store.get_cold_db_path()
            try:
                cold_store.set_cold_db_path(db_path)
                conn = cold_store._connect()
                conn.execute(
                    "INSERT INTO cold_relationship_state (bot_id, user_id, score, updated_at) VALUES (?, ?, ?, ?)",
                    ("0", 42, 5.0, 1.0),
                )
                conn.execute(
                    "INSERT INTO cold_relationship_state (bot_id, user_id, score, updated_at) VALUES (?, ?, ?, ?)",
                    ("777", 42, 5.0, 1.0),
                )
                conn.execute(
                    "INSERT INTO cold_personality_prefs (scope_key, profile_name, custom_json, updated_ts) VALUES (?, ?, ?, ?)",
                    ("user:42", "default", "{}", 1.0),
                )
                conn.execute(
                    "INSERT INTO cold_personality_prefs (scope_key, profile_name, custom_json, updated_ts) VALUES (?, ?, ?, ?)",
                    ("777:42", "default", "{}", 1.0),
                )
                conn.commit()

                cold_store.clear_user_cold_timeline(42, bot_id=777)

                rels = conn.execute(
                    "SELECT bot_id FROM cold_relationship_state WHERE user_id=42"
                ).fetchall()
                prefs = conn.execute("SELECT scope_key FROM cold_personality_prefs").fetchall()
            finally:
                cold_store.set_cold_db_path(prev_path)

            self.assertEqual(rels, [("0",)])
            self.assertEqual(prefs, [("user:42",)])

    def test_first_party_directives_wired_into_base_system_prompt(self):
        from nexichat.ai import engine

        d = engine._build_turn_first_party_directives(
            is_question_mode=False,
            max_words=18,
            single_line=True,
            extra_directives=["Keep answers crisp and factual."],
        )
        self.assertTrue(any("18" in item for item in d))
        self.assertTrue(any("Keep answers crisp and factual." in item for item in d))
        prompt = engine.get_base_system_prompt(first_party_directives=d)
        self.assertIn("Keep answers crisp and factual.", prompt)

    async def test_purge_all_clones_count_failure_is_not_silent(self):
        from nexichat.modules.clones import clone as clone_mod

        class _FakeCursor:
            async def to_list(self, length=None):
                return []

        class _FailingCol:
            def find(self, *args, **kwargs):
                return _FakeCursor()

            async def count_documents(self, *args, **kwargs):
                raise RuntimeError("db timeout")

            async def find_one(self, *args, **kwargs):
                return None

        res = await clone_mod._purge_all_clones_of_kind("bot", coll=_FailingCol())
        self.assertTrue(any("count:" in e for e in res.get("errors", [])))



    async def test_standby_suppresses_sticker_chat_action_edit_by_id_and_forwards_allow_standby(self):
        from nexichat.utils import tg_compat

        calls = []

        class _Msg:
            chat = SimpleNamespace(id=701)
            from_user = SimpleNamespace(id=702)

            async def reply_sticker(self, sticker, **kw):
                calls.append(("sticker", sticker))
                return SimpleNamespace(id=1)

            async def reply_text(self, text, **kw):
                calls.append(("reply_text", text))
                return SimpleNamespace(id=2)

        class _Client:
            async def send_chat_action(self, chat_id, action, **kw):
                calls.append(("action", chat_id, action))
                return True

            async def edit_message_text(self, chat_id, message_id, text, **kw):
                calls.append(("edit_by_id", chat_id, message_id, text))
                return True

        msg = _Msg()
        cli = _Client()
        with patch.object(tg_compat, "is_instance_leader_for_reply", return_value=False):
            r_stk = await tg_compat.safe_reply_sticker(msg, "stk_1")
            r_act = await tg_compat.safe_send_chat_action(cli, 701, "typing")
            r_ebid = await tg_compat.safe_edit_message_by_id(cli, 701, 55, "updated")
            self.assertIsNone(r_stk)
            self.assertFalse(r_act)
            self.assertFalse(r_ebid)
            self.assertEqual(calls, [])

            # allow_standby=True forwarded through safe_edit_text fallback to safe_reply_text
            r_fb = await tg_compat.safe_edit_text(None, "standby ok", fallback_message=msg, allow_standby=True)
            self.assertIsNotNone(r_fb)
            self.assertEqual(calls, [("reply_text", "standby ok")])

if __name__ == "__main__":
    unittest.main()

"""Behavioral regression tests for final Wave 10-14 backlog closure.

Covers:
- U4-5: TelegramBackupFailover delegates default targets to telegram_db.get_db_chats()
- U4-7: ensure_database_indexes creates unique (bot_id, chat_id) indexes on reactions/welcome/security
- N5-2: .github/workflows/tests.yml pins all third-party GitHub Actions to 40-char commit SHAs + pip-audit
- U5-14: scripts/safe_check.py _run() catches FileNotFoundError/OSError cleanly without traceback
- S1-4: auto_security_guard registered at group=-1 in both modules/ and mplugin/
- S1-12: must_join does NOT fallback-send text on TimeoutError/FloodWait and stamps monotonic at send
- S1-13: tagall enforces per-item iterator timeout and reports partial/truncated completion truthfully
- T1-6: run_memory_autonomous_self_heal skips pruning when auto_enabled=False unless force=True
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
from pathlib import Path
import re
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

os.environ["TESTING"] = "1"
import tests.mock_helper  # noqa: E402, F401

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_safe_check():
    spec = importlib.util.spec_from_file_location("safe_check_u514", REPO_ROOT / "scripts" / "safe_check.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class TestWave13And14FinalClosure(unittest.TestCase):
    def test_u4_5_failover_delegates_to_get_db_chats(self):
        from nexichat.framework.storage_failover import TelegramBackupFailover

        clean_env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_CHANNEL", "DATABASE_GROUP", "DATABASE_CHAT")}
        with patch.dict(os.environ, clean_env, clear=True), patch(
            "nexichat.database.telegram_db.get_db_chats",
            return_value=["https://t.me/unified_chan", "@unified_grp"],
        ):
            fb = TelegramBackupFailover()
        self.assertEqual(fb._channel.target, "unified_chan")
        self.assertEqual(fb._group.target, "unified_grp")
        self.assertEqual(fb.select_active_target(), ("channel", "unified_chan"))

    def test_u4_7_unique_bot_chat_indexes_on_settings_collections(self):
        from nexichat.database import chatbot as cb_db
        from nexichat.database.reactions import reactionsdb, security_db, welcome_db

        recorded = []

        async def _fake_create_index(key_spec, **kwargs):
            recorded.append((key_spec, kwargs.get("unique", False)))
            return "ok"

        with patch.object(reactionsdb, "create_index", side_effect=_fake_create_index), \
             patch.object(welcome_db, "create_index", side_effect=_fake_create_index), \
             patch.object(security_db, "create_index", side_effect=_fake_create_index):
            asyncio.run(cb_db.ensure_database_indexes())

        unique_specs = [spec for spec, uniq in recorded if uniq and spec == [("bot_id", 1), ("chat_id", 1)]]
        self.assertEqual(len(unique_specs), 3)

    def test_n5_2_github_actions_sha_pinned_and_pip_audit_present(self):
        wf = (REPO_ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        uses_lines = re.findall(r"uses:\s*([^\s#]+)", wf)
        self.assertTrue(uses_lines, "Expected GitHub Actions uses: entries")
        sha_pat = re.compile(r"^[^@]+@[0-9a-f]{40}$")
        for ref in uses_lines:
            self.assertRegex(ref, sha_pat, f"Action not pinned to 40-char SHA: {ref}")
        self.assertIn("pip-audit -r requirements.txt", wf)

    def test_u5_14_safe_check_run_catches_missing_binary_without_traceback(self):
        sc = _load_safe_check()
        ok = sc._run("Missing Binary Probe", ["__definitely_nonexistent_binary_u514__"], env=dict(os.environ))
        self.assertFalse(ok)


class TestWave10And11FinalClosure(unittest.TestCase):
    def test_s1_4_security_guard_registered_at_group_minus_one(self):
        for rel in ("nexichat/modules/admin/security.py", "nexichat/mplugin/admin/security.py"):
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("group=-1", src, f"{rel} should register security guard at group=-1")
            self.assertNotRegex(src, r"\n\s*group=1\s*,", f"{rel} still has decorator group=1")

    def test_s1_12_must_join_no_text_fallback_on_photo_timeout(self):
        from nexichat.modules.admin import must_join as mj
        
        mj._verified_join_cache.clear()
        mj._prompt_cooldown_cache.clear()

        msg = MagicMock()
        msg.from_user = types.SimpleNamespace(id=55512, mention="TestUser", is_bot=False)
        msg.text = "hello"
        msg.caption = None
        msg.reply_photo = AsyncMock(side_effect=asyncio.TimeoutError())
        msg.stop_propagation = MagicMock()

        fake_app = MagicMock()
        fake_app.me = types.SimpleNamespace(id=999, is_bot=True)
        fake_app.get_chat_member = AsyncMock(side_effect=mj.UserNotParticipant())
        msg.chat = types.SimpleNamespace(id=55512, type=types.SimpleNamespace(name='PRIVATE'))

        with patch.object(mj, "MUST_JOIN", "test_channel"), \
             patch.object(mj, "SUDOERS", set()), \
             patch.object(mj, "OWNER_ID", 999999), \
             patch.object(mj, "_resolve_channel_link", AsyncMock(return_value="https://t.me/test_channel")), \
             patch.object(mj, "safe_reply_text", AsyncMock()) as mock_text_fb:
            asyncio.run(mj.must_join_channel(fake_app, msg))

        mock_text_fb.assert_not_awaited()
        self.assertIn(("test_channel", 55512), mj._prompt_cooldown_cache)

    def test_s1_13_tagall_reports_partial_on_iterator_timeout(self):
        from nexichat.modules.admin import tagall as ta

        ta.ACTIVE_TAGALL.clear()

        class _HangingIter:
            def __aiter__(self):
                return self

            async def __anext__(self):
                await asyncio.sleep(30.0)

        client = MagicMock()
        client.get_chat_members = MagicMock(return_value=_HangingIter())

        msg = MagicMock()
        msg.chat = types.SimpleNamespace(id=-100999111, type=types.SimpleNamespace(name="SUPERGROUP"))
        msg.from_user = types.SimpleNamespace(id=101, mention="Admin")
        msg.command = ["tagall", "hello"]
        msg.text = "/tagall hello"

        replies = []

        async def _capture_reply(_m, text, **_kw):
            replies.append(text)
            return MagicMock(delete=AsyncMock())

        real_wait_for = asyncio.wait_for

        async def _fast_wait_for(coro, timeout=None):
            return await real_wait_for(coro, timeout=0.05 if timeout == 15.0 else timeout)

        with patch.object(ta, "is_group_chat", return_value=True), \
             patch.object(ta, "is_admin_or_sudo", AsyncMock(return_value=True)), \
             patch.object(ta, "safe_reply_text", side_effect=_capture_reply), \
             patch.object(ta.asyncio, "wait_for", side_effect=_fast_wait_for):
            asyncio.run(ta.tagall_command(client, msg))

        self.assertTrue(any("partially" in r and "iterator_timeout" in r for r in replies), f"Unexpected replies: {replies}")
        self.assertFalse(any("completed successfully" in r for r in replies))

    def test_t1_6_memory_evolution_respects_auto_disabled(self):
        from nexichat.healing import memory_evolution as me

        with patch.object(me, "_load_state"), patch.object(me, "_persist_state"), \
             patch.object(me, "_collect_memory_table_counts", return_value={}):
            orig = me._STATE.get("auto_enabled", True)
            try:
                me._STATE["auto_enabled"] = False
                res = me.run_memory_autonomous_self_heal()
                self.assertTrue(res.get("skipped"))
                self.assertEqual(res.get("reason"), "auto_disabled")
                self.assertEqual(res.get("just_pruned_checkins"), 0)
                self.assertEqual(res.get("just_pruned_memories"), 0)
            finally:
                me._STATE["auto_enabled"] = orig


    def test_s1_10_mongo_rebind_offloads_sudo_to_thread(self):
        import threading
        import nexichat as nx

        main_tid = threading.get_ident()
        sudo_tids = []

        def _fake_sudo():
            sudo_tids.append(threading.get_ident())

        fake_mdb = MagicMock()
        fake_mdb.is_in_memory = False
        fake_db = MagicMock()
        fake_db.is_in_memory = False
        fake_sync_cli = MagicMock()
        fake_async_cli = MagicMock()

        orig_db, orig_mdb, orig_mongo = nx.db, nx.mongodb, nx.mongo
        orig_in_flight = nx._MONGO_RETRY_IN_FLIGHT
        try:
            nx._MONGO_RETRY_IN_FLIGHT = False
            with                  patch.object(nx, "_probe_primary_mongo_sync", return_value=(1, fake_sync_cli, fake_async_cli, fake_db, fake_mdb, 0.5)),                  patch.object(nx, "_migrate_in_memory_writes", AsyncMock(return_value=0)),                  patch.object(nx, "_drain_pending_in_memory_replays", AsyncMock(return_value=0)),                  patch.object(nx, "_setup_primary_mongo_indexes_and_shards"),                  patch.object(nx, "sudo", side_effect=_fake_sudo):
                ok = asyncio.run(nx.retry_primary_mongo_boot(candidate_uris=["mongodb://127.0.0.1:27017"]))
            self.assertTrue(ok)
            self.assertEqual(len(sudo_tids), 1)
            self.assertNotEqual(sudo_tids[0], main_tid, "sudo() must run in a worker thread via asyncio.to_thread")
        finally:
            nx._rebind_live_mongo_handles(orig_db, orig_mdb, orig_mongo, reload_sudo=False)
            nx._MONGO_RETRY_IN_FLIGHT = orig_in_flight


    def test_s4_14_delete_telegram_messages_safe_truthful_count_and_timeout(self):
        """S4-14: delete_telegram_messages_safe respects False/partial counts and times out hung RPCs."""
        from unittest.mock import patch
        from nexichat.database import telegram_db as tdb

        class _FakeClient:
            is_connected = True

            def __init__(self, mode):
                self.mode = mode

            async def delete_messages(self, peer, ids):
                if self.mode == "false":
                    return False
                if self.mode == "partial":
                    return 1
                if self.mode == "hang":
                    await asyncio.sleep(5.0)
                    return True
                return True

        async def _run():
            with patch("nexichat.nexichat", _FakeClient("false")):
                c1 = await tdb.delete_telegram_messages_safe(None, -1001234567890, [10, 20, True])
            with patch("nexichat.nexichat", _FakeClient("partial")):
                c2 = await tdb.delete_telegram_messages_safe(None, -1001234567890, [10, 20, 30])
            with patch("nexichat.nexichat", _FakeClient("hang")):
                c3 = await tdb.delete_telegram_messages_safe(None, -1001234567890, [10, 20], timeout_s=0.1)
            return c1, c2, c3

        c1, c2, c3 = asyncio.run(_run())
        self.assertEqual(c1, 0)
        self.assertEqual(c2, 1)
        self.assertEqual(c3, 0)

    def test_s4_14_edit_or_send_no_duplicate_on_async_typeerror(self):
        """S4-14: TypeError raised inside async send_message must NOT retry and create duplicate DB messages."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from nexichat.database import telegram_db as tdb

        calls = []

        class _AsyncTypeErrClient:
            is_connected = True

            async def send_message(self, peer, text, disable_web_page_preview=True):
                calls.append((peer, disable_web_page_preview))
                raise TypeError("internal RPC parse error after send")

        class _LegacySigClient:
            is_connected = True

            def __init__(self):
                self.legacy_calls = 0

            def send_message(self, peer, text):
                self.legacy_calls += 1
                async def _ok():
                    return SimpleNamespace(id=777)
                return _ok()

        async def _run():
            with patch("nexichat.nexichat", _AsyncTypeErrClient()):
                res1 = await tdb._edit_or_send_db_message(
                    None, -1001234567890, 0, "payload", allow_fallback_other_chats=False
                )
            leg = _LegacySigClient()
            with patch("nexichat.nexichat", leg):
                res2 = await tdb._edit_or_send_db_message(
                    None, -1001234567890, 0, "payload", allow_fallback_other_chats=False
                )
            return res1, res2, leg.legacy_calls

        res1, res2, leg_calls = asyncio.run(_run())
        self.assertIsNone(res1)
        self.assertEqual(len(calls), 1, "Async TypeError must NOT retry send_message")
        self.assertEqual(res2, (-1001234567890, 777))
        self.assertEqual(leg_calls, 1)

    def test_keepalive_run_coro_sync_cancels_fresh_loop_on_timeout(self):
        """Worker-thread fallback in _run_coro_sync cancels hung coroutine via asyncio.wait_for instead of leaking."""
        from unittest.mock import patch
        from nexichat.web import keepalive as ka

        cancelled_flag = {"cancelled": False}

        async def _hung():
            try:
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                cancelled_flag["cancelled"] = True
                raise

        with patch.object(ka, "_main_event_loop", None):
            with self.assertRaises((TimeoutError, asyncio.TimeoutError)):
                ka._run_coro_sync(_hung, timeout_s=0.15)
        self.assertTrue(cancelled_flag["cancelled"])


if __name__ == "__main__":
    unittest.main()

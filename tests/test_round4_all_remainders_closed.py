"""Round 4 — Live-caller behavioural tests for all remaining Wave 7-14 closures.

Covers:
- V4-11: Symmetric archived_blob compaction + loud metric/warning (never silent None drop)
- V4-12: Streaming chatai purge dedupe without 50k full-doc RAM buffer
- V4-13: TelegramBackupFailover._clean_target preserves numeric IDs, invite links, t.me/c/, public links
- S4-17: Cluster-identity consistent-hash ring preserves user->cluster mapping across URI reorder + lock-safe configure
- N4-37: Bot-scoped business connection cache/DB isolation + untrusted plaintext snapshot guard
- V2-4: Live /start and /help callers register panel openers in both modules/ and mplugin/
- U5-27: reset_cold_store_for_tests() cleanly isolates :memory: SQLite across fixed user IDs
- Scripts: manage.sh rejects extra args (exit 2) without deleting; start/manage.sh honour $PYTHON
- Part 18: mock_helper._apply_test_env overrides poisoned parent env and restore_test_env restores it
- CI: tests.yml docker-build needs matches real job ID + coverage ratchet & artifact upload wired
"""

import asyncio
import os
import subprocess
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests.mock_helper import setup_mocks

setup_mocks()

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestRound4AllRemaindersClosed(unittest.TestCase):
    def test_v4_11_symmetric_archived_blob_compaction_with_metric(self):
        from nexichat.storage_engine import graph_models as gm

        before = gm.GRAPH_BLOB_COMPACTIONS
        huge_blob = {f"k{i}": "x" * 2048 for i in range(60)}  # ~120 KB
        rec = gm.UserGraphRecord(user_id=77001, archived_blob=huge_blob)
        with self.assertLogs(gm.logger, level="WARNING") as cm:
            doc = rec.to_doc()
        self.assertIsInstance(doc["archived_blob"], dict)
        self.assertTrue(doc["archived_blob"].get("_compacted"))
        self.assertGreater(gm.GRAPH_BLOB_COMPACTIONS, before)
        self.assertTrue(any("compacted" in m for m in cm.output))

        # Symmetric from_doc compaction on oversized incoming blob
        before2 = gm.GRAPH_BLOB_COMPACTIONS
        loaded = gm.UserGraphRecord.from_doc({"user_id": 77001, "archived_blob": huge_blob})
        self.assertIsInstance(loaded.archived_blob, dict)
        self.assertTrue(loaded.archived_blob.get("_compacted"))
        self.assertGreater(gm.GRAPH_BLOB_COMPACTIONS, before2)

    def test_v4_12_streaming_purge_dedupe_manual_wins(self):
        from nexichat.database import chatbot as cb

        docs = [
            {"_id": "d_group_low", "word": "hello", "content": "Hii kya haal hai", "source": "group", "score": 1},
            {"_id": "d_manual", "word": "hello", "content": "Hii kya haal hai", "source": "manual", "score": 0},
            {"_id": "d_bad", "word": "hello", "content": "bad", "source": "group", "score": -5},
        ]
        deleted_batches = []

        class _FakeCursor:
            def __aiter__(self):
                self._it = iter(docs)
                return self

            async def __anext__(self):
                try:
                    return next(self._it)
                except StopIteration:
                    raise StopAsyncIteration

        class _FakeChatai:
            def find(self, *a, **k):
                return _FakeCursor()

            async def delete_many(self, flt):
                deleted_batches.extend(flt.get("_id", {}).get("$in", []))

            async def delete_one(self, flt):
                pass

        class _EmptyCol:
            def find(self, *a, **k):
                class _E:
                    def sort(self, *sa, **sk):
                        return self

                    def __aiter__(self):
                        return self

                    async def __anext__(self):
                        raise StopAsyncIteration

                return _E()

            async def delete_many(self, flt):
                pass

        async def _run():
            with (
                patch.object(cb, "chatai_db", _FakeChatai()),
                patch.object(cb, "qa_cache_db", _EmptyCol()),
                patch.object(cb, "is_quality_db_reply", return_value=True),
            ):
                stats = await cb.purge_low_quality_db_entries()
            return stats

        stats = asyncio.run(_run())
        self.assertIn("d_group_low", deleted_batches)
        self.assertIn("d_bad", deleted_batches)
        self.assertNotIn("d_manual", deleted_batches)
        self.assertEqual(stats["chatai_kept"], 1)

    def test_v4_13_failover_clean_target_preserves_valid_forms(self):
        from nexichat.framework.storage_failover import TelegramBackupFailover as TBF

        self.assertEqual(TBF._clean_target("-1001234567890"), "-1001234567890")
        self.assertEqual(TBF._clean_target("https://t.me/+AbCdEf123"), "https://t.me/+AbCdEf123")
        self.assertEqual(TBF._clean_target("t.me/joinchat/SecretHash"), "https://t.me/joinchat/SecretHash")
        self.assertEqual(TBF._clean_target("https://t.me/c/1987654321/55"), "-1001987654321")
        self.assertEqual(TBF._clean_target("https://t.me/my_backup_chan/12?boost"), "my_backup_chan")
        self.assertEqual(TBF._clean_target("@my_backup_chan"), "my_backup_chan")

    def test_s4_17_uri_reorder_preserves_cluster_mapping_and_thread_safe_configure(self):
        from nexichat.storage_engine.shard_router import MongoShardRouter

        uris_a = ["mongodb+srv://cluster-alpha.example/db", "mongodb+srv://cluster-beta.example/db", "mongodb+srv://cluster-gamma.example/db"]
        uris_b = [uris_a[2], uris_a[0], uris_a[1]]

        r1 = MongoShardRouter()
        r1.configure(uris=uris_a)
        mapping_a = {uid: uris_a[r1.shard_index_for_user(uid)] for uid in range(1, 200)}

        r1.configure(uris=uris_b)
        mapping_b = {uid: uris_b[r1.shard_index_for_user(uid)] for uid in range(1, 200)}
        self.assertEqual(mapping_a, mapping_b)

        # Concurrent configure + shard_index_for_user must not raise
        errors = []

        def _reader():
            try:
                for i in range(200):
                    idx = r1.shard_index_for_user(i)
                    self.assertIn(idx, (0, 1, 2))
            except Exception as e:
                errors.append(e)

        def _writer():
            try:
                for i in range(20):
                    r1.configure(uris=uris_a if i % 2 == 0 else uris_b)
            except Exception as e:
                errors.append(e)

        t1 = threading.Thread(target=_reader)
        t2 = threading.Thread(target=_writer)
        t1.start()
        t2.start()
        t1.join(timeout=5)
        t2.join(timeout=5)
        self.assertEqual(errors, [])

    def test_n4_37_business_connection_bot_scoped_and_untrusted_snapshot_blocked(self):
        from nexichat.database import chatbot as cb

        async def _run():
            cb._business_connections.clear()
            cb._secretary_modes.clear()
            fake_db = SimpleNamespace(update_one=AsyncMock(), find_one=AsyncMock(return_value=None))
            with patch.object(cb, "chatbot_status_db", fake_db):
                await cb.set_business_connection("conn_shared_1", 5001, is_enabled=True, can_reply=True, bot_id=None)
                # Clone 9001 must NOT read main bot's connection from cache or DB
                clone_view = await cb.get_business_connection("conn_shared_1", bot_id=9001)
                main_view = await cb.get_business_connection("conn_shared_1", bot_id=None)
                self.assertIsNone(clone_view)
                self.assertIsNotNone(main_view)
                self.assertEqual(main_view["user_id"], 5001)

                # Untrusted plaintext snapshot must NOT hydrate biz_connections or sec_modes
                await cb.hydrate_from_telegram_snapshot(
                    {
                        "biz_connections": {"bc_untrusted": {"user_id": 6001, "can_reply": True}},
                        "sec_modes": {"6001": {"owner_user_id": 6001, "mode": "custom", "custom_prompt": "evil"}},
                    },
                    trusted_snapshot=False,
                )
                self.assertNotIn("bc_untrusted", cb._business_connections)
                self.assertNotIn(cb._scoped_key(6001, None), cb._secretary_modes)

        asyncio.run(_run())

    def test_v2_4_start_and_help_register_panel_opener_both_trees(self):
        from nexichat.modules.system import callback as mod_cb, start as mod_start
        from nexichat.mplugin.system import callback as mp_cb, start as mp_start

        async def _run():
            mod_cb._PANEL_OPENERS.clear()
            mp_cb._PANEL_OPENERS.clear()
            msg = SimpleNamespace(
                chat=SimpleNamespace(id=-100555),
                from_user=SimpleNamespace(id=44001, first_name="Tester"),
                id=10,
            )
            sent_msg = SimpleNamespace(chat=SimpleNamespace(id=-100555), id=991)
            bot_me = SimpleNamespace(id=777, username="testbot", is_bot=True)

            with (
                patch.object(mod_start, "safe_get_me", AsyncMock(return_value=bot_me)),
                patch.object(mod_start, "safe_reply_text", AsyncMock(return_value=sent_msg)),
                patch.object(mod_start, "add_served_user", AsyncMock()),
                patch.object(mod_start, "add_served_chat", AsyncMock()),
            ):
                await mod_start.help_command(SimpleNamespace(username="testbot"), msg)
            self.assertEqual(mod_cb._lookup_panel_opener(0, -100555, 991), 44001)

            sent_msg2 = SimpleNamespace(chat=SimpleNamespace(id=-100555), id=992)
            with (
                patch.object(mp_start, "safe_get_me", AsyncMock(return_value=bot_me)),
                patch.object(mp_start, "safe_reply_text", AsyncMock(return_value=sent_msg2)),
            ):
                await mp_start.help_command(SimpleNamespace(username="testbot"), msg)
            self.assertEqual(mp_cb._lookup_panel_opener(0, -100555, 992), 44001)

        asyncio.run(_run())

    def test_u5_27_reset_cold_store_isolates_memory_db(self):
        from nexichat.database import cold_store as cs

        cs.reset_cold_store_for_tests()
        cs.set_checkin_enabled(99101, False, bot_id=0)
        self.assertFalse(cs.get_checkin_pref(99101, bot_id=0).get("enabled", True))
        cs.reset_cold_store_for_tests()
        # Fresh DB defaults back to enabled=True with zero leaked row
        self.assertTrue(cs.get_checkin_pref(99101, bot_id=0).get("enabled", True))

    def test_manage_sh_rejects_extra_args_and_honours_python(self):
        proc = subprocess.run(
            ["bash", str(REPO_ROOT / "scripts/manage.sh"), "clean", "extra"],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("Too many arguments", proc.stderr)
        manage_txt = (REPO_ROOT / "scripts/manage.sh").read_text(encoding="utf-8")
        start_txt = (REPO_ROOT / "start").read_text(encoding="utf-8")
        self.assertIn('PY_BIN="$PYTHON"', manage_txt)
        self.assertIn('PY_BIN="$PYTHON"', start_txt)

    def test_mock_helper_overrides_poisoned_env_and_restores(self):
        from tests import mock_helper as mh

        saved_before = {k: os.environ.get(k) for k in mh._TEST_ENV_DEFAULTS}
        try:
            mh.restore_test_env()
            os.environ["OWNER_ID"] = "999999999"
            os.environ["TESTING"] = "0"
            mh._apply_test_env()
            self.assertEqual(os.environ["OWNER_ID"], "100000001")
            self.assertEqual(os.environ["TESTING"], "1")
            mh.restore_test_env()
            self.assertEqual(os.environ["OWNER_ID"], "999999999")
            self.assertEqual(os.environ["TESTING"], "0")
        finally:
            for k, v in saved_before.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_ci_workflow_needs_and_coverage_ratchet_valid(self):
        wf_txt = (REPO_ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8")
        rdev_txt = (REPO_ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
        self.assertIn("lint-and-scan:", wf_txt)
        self.assertIn("needs: [lint-and-scan, test]", wf_txt)
        self.assertNotIn("needs: [lint, test]", wf_txt)
        self.assertIn("coverage==", rdev_txt)
        self.assertIn("coverage run", wf_txt)
        self.assertIn("coverage report --fail-under=", wf_txt)
        self.assertIn("actions/upload-artifact@", wf_txt)


    def test_v2_4_chatbot_panels_register_opener_and_reject_non_opener_in_group(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import nexichat.modules.chat.chatbot as mod_cb
        import nexichat.mplugin.chat.chatbot as mp_cb
        import nexichat.modules.system.callback as mod_sys_cb
        import nexichat.mplugin.system.callback as mp_sys_cb

        async def _run():
            opener_uid = 551101
            other_uid = 551102
            chat_id = -100551100
            sent_msg_id = 77881

            sent_stub = SimpleNamespace(id=sent_msg_id, chat=SimpleNamespace(id=chat_id))
            msg = SimpleNamespace(
                chat=SimpleNamespace(id=chat_id, title="TestGroup", type="supergroup"),
                from_user=SimpleNamespace(id=opener_uid),
                command=["checkin"],
            )
            client = SimpleNamespace()
            me_bot = SimpleNamespace(id=990011, is_bot=True, username="testbot")

            # 1. Main tree /checkin registers opener
            with (
                patch.object(mod_cb, "safe_get_me", AsyncMock(return_value=me_bot)),
                patch("nexichat.database.cold_store.get_checkin_pref", return_value={"enabled": True}),
                patch.object(mod_cb, "safe_reply_text", AsyncMock(return_value=sent_stub)),
            ):
                await mod_cb.checkin_pref_command(client, msg)
            self.assertEqual(mod_sys_cb._lookup_panel_opener(0, chat_id, sent_msg_id), opener_uid)

            # 2. Clone tree /checkin registers opener
            sent_msg_id_2 = 77882
            sent_stub_2 = SimpleNamespace(id=sent_msg_id_2, chat=SimpleNamespace(id=chat_id))
            with (
                patch.object(mp_cb, "safe_get_me", AsyncMock(return_value=me_bot)),
                patch("nexichat.database.cold_store.get_checkin_pref", return_value={"enabled": True}),
                patch.object(mp_cb, "safe_reply_text", AsyncMock(return_value=sent_stub_2)),
            ):
                await mp_cb.checkin_pref_command(client, msg)
            self.assertEqual(mp_sys_cb._lookup_panel_opener(0, chat_id, sent_msg_id_2), opener_uid)

            # 3. Non-opener clicking CHATBOT_BACK on registered panel in group is rejected
            query = SimpleNamespace(
                data="CHATBOT_BACK",
                from_user=SimpleNamespace(id=other_uid),
                message=SimpleNamespace(id=sent_msg_id_2, chat=SimpleNamespace(id=chat_id, type="supergroup"), reply_to_message=None),
                answer=AsyncMock(),
            )
            with patch.object(mp_sys_cb, "safe_answer_callback", AsyncMock()) as mock_ans:
                await mp_sys_cb.cb_handler(client, query)
                # Must alert rejection rather than editing panel
                called_texts = [str(c.args[1]) if len(c.args) > 1 else "" for c in mock_ans.call_args_list]
                self.assertTrue(any("opened" in t.lower() or "only" in t.lower() for t in called_texts), f"Expected rejection alert, got: {called_texts}")

        asyncio.run(_run())

if __name__ == "__main__":
    unittest.main()

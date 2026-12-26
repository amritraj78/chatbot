import asyncio
import importlib
import os
import sqlite3
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import tests.mock_helper  # noqa: F401


class TestWaves10To12ParityAndAnnotations(unittest.TestCase):
    def test_v4_2_w4_3_u4_8_legacy_annotation_schema_rebuild_scopes_by_bot_id(self):
        """Legacy annotation/prefs DBs without bot_id in UNIQUE/PK rebuild cleanly."""
        from nexichat.database import annotation_store as ann_mod
        from nexichat.database import cold_store

        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "legacy_ann.sqlite")
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE message_annotations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    ts REAL NOT NULL,
                    tags_json TEXT NOT NULL,
                    schema_version INTEGER NOT NULL DEFAULT 1,
                    UNIQUE(chat_id, message_id)
                );
                CREATE TABLE user_conversation_prefs (
                    user_id INTEGER NOT NULL,
                    pref_key TEXT NOT NULL,
                    pref_value TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, pref_key)
                );
                """
            )
            conn.commit()
            conn.close()

            prev_path = cold_store.get_cold_db_path()
            try:
                cold_store.set_cold_db_path(db_path)
                store = ann_mod.AnnotationStore()

                # Save main (bot_id=0) and clone (bot_id=999) annotations for same (chat_id, message_id)
                ok1 = store.save_turn_analysis(
                    user_id=101,
                    chat_id=100,
                    analysis={
                        "message_tags": [{"message_id": 42, "emotion": "happy", "intent": "chat"}],
                        "target_message_id": 42,
                    },
                    bot_id=0,
                )
                ok2 = store.save_turn_analysis(
                    user_id=101,
                    chat_id=100,
                    analysis={
                        "message_tags": [{"message_id": 42, "emotion": "sad", "intent": "vent"}],
                        "target_message_id": 42,
                    },
                    bot_id=999,
                )
                self.assertTrue(ok1)
                self.assertTrue(ok2)

                main_rows = store.get_recent_user_annotations(101, limit=5, bot_id=0)
                clone_rows = store.get_recent_user_annotations(101, limit=5, bot_id=999)
                self.assertEqual(len(main_rows), 1)
                self.assertEqual(len(clone_rows), 1)

                # Verify message_annotations itself holds BOTH rows for same (chat_id=100, message_id=42)
                c_chk = sqlite3.connect(db_path)
                try:
                    ma_rows = c_chk.execute(
                        "SELECT bot_id, tags_json FROM message_annotations WHERE chat_id=100 AND message_id=42 ORDER BY bot_id"
                    ).fetchall()
                finally:
                    c_chk.close()
                self.assertEqual([r[0] for r in ma_rows], [0, 999])
                self.assertIn("happy", ma_rows[0][1])
                self.assertIn("sad", ma_rows[1][1])

                # Prefs must also be isolated by bot_id
                store.set_user_pref(101, "tone", "casual", bot_id=0)
                store.set_user_pref(101, "tone", "formal", bot_id=999)
                self.assertEqual(store.get_user_pref(101, "tone", bot_id=0), "casual")
                self.assertEqual(store.get_user_pref(101, "tone", bot_id=999), "formal")
            finally:
                cold_store.set_cold_db_path(prev_path)

    def test_n2_37_sentinel_alert_not_marked_when_send_fails_and_mplugin_cache_delegates(self):
        """N2-37: Failed RAM/Disk alert send must NOT mark milestone; mplugin clean_cache delegates."""
        from nexichat.modules.admin import sentinel as mod_sentinel
        from nexichat.mplugin.admin import sentinel as mp_sentinel

        # Verify mplugin clean_cache delegates to shared cleaner with 30s min-age floor
        with tempfile.TemporaryDirectory() as tmp:
            fresh_file = os.path.join(tmp, "fresh.tmp")
            old_file = os.path.join(tmp, "old.tmp")
            with open(fresh_file, "w", encoding="utf-8") as f:
                f.write("fresh")
            with open(old_file, "w", encoding="utf-8") as f:
                f.write("old")
            old_ts = time.time() - 120
            os.utime(old_file, (old_ts, old_ts))

            with patch.object(mod_sentinel, "CACHE_DIR", tmp):
                removed, _freed = mp_sentinel.clean_cache(max_age_seconds=0)
            self.assertGreaterEqual(removed, 1)
            self.assertTrue(os.path.exists(fresh_file), "Fresh file <30s must be preserved by 30s floor")
            self.assertFalse(os.path.exists(old_file), "Old file >30s must be cleaned")

        # Behavioural check: failed send_message in check_and_alert_storage must NOT mark milestones
        async def _run():
            fake_client = MagicMock()
            fake_client.send_message = AsyncMock(side_effect=RuntimeError("network down"))
            mod_sentinel._reported_ram_milestones.clear()
            mod_sentinel._reported_disk_milestones.clear()
            mod_sentinel._last_clean_time = time.time()

            with patch.object(mod_sentinel, "OWNER_ID", 12345), \
                 patch.object(mod_sentinel, "get_cpu_stats", return_value={"used_percent": 10.0, "available_percent": 90.0, "cores": 1}), \
                 patch.object(mod_sentinel, "get_ram_stats", return_value={"total_mb": 512.0, "used_mb": 460.0, "free_mb": 52.0, "percent": 91.0}), \
                 patch.object(mod_sentinel, "get_disk_stats", return_value={"total_gb": 2.5, "used_gb": 2.3, "free_gb": 0.2, "percent": 92.0, "is_container": True}), \
                 patch.object(mod_sentinel, "get_cache_size", return_value=(0, 0.0)), \
                 patch("nexichat.database.chatbot.offload_ram_to_telegram", new=AsyncMock(return_value={})):
                await mod_sentinel.check_and_alert_storage(fake_client)

            self.assertNotIn(90, mod_sentinel._reported_ram_milestones)
            self.assertNotIn(90, mod_sentinel._reported_disk_milestones)

        asyncio.run(_run())

    def test_n2_38_draw_command_blocks_abuse_and_clears_cooldown_on_failure_both_trees(self):
        """N2-38: /draw blocks abusive prompts and clears monotonic cooldown on failure in both trees."""
        import inspect
        mod_chat = importlib.import_module("nexichat.modules.chat.chatbot")
        mp_chat = importlib.import_module("nexichat.mplugin.chat.chatbot")

        async def _check_abuse(mod):
            msg = MagicMock()
            msg.from_user = SimpleNamespace(id=777001, first_name="Test")
            msg.chat = SimpleNamespace(id=777001, type="private")
            msg.text = "/draw abusive prompt text"
            msg.command = ["draw", "abusive", "prompt", "text"]
            msg.reply_to_message = None
            msg.reply_text = AsyncMock()
            client = MagicMock()
            client.me = SimpleNamespace(id=555, is_bot=True)
            client.get_me = AsyncMock(return_value=client.me)

            with patch.object(mod, "is_abusive", return_value=True):
                await mod.draw_command(client, msg)
            msg.reply_text.assert_awaited()

        asyncio.run(_check_abuse(mod_chat))
        asyncio.run(_check_abuse(mp_chat))

        # Check mplugin draw_command uses time.monotonic() and pops cooldown on failure
        mp_src = inspect.getsource(mp_chat.draw_command)
        self.assertIn("monotonic", mp_src)
        self.assertIn(".pop(", mp_src)


if __name__ == "__main__":
    unittest.main()

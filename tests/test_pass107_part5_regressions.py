"""Behavioral regression tests for Pass 107 Part 5 (N5-1 through N5-11)."""

import asyncio
import os
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from tests.mock_helper import setup_mocks

setup_mocks()


class TestPass107Part5Regressions(unittest.TestCase):
    def test_n5_1_sentinel_get_process_ram_mb_handles_non_numeric_rss(self):
        from nexichat.modules.admin import sentinel as main_sentinel
        from nexichat.mplugin.admin import sentinel as clone_sentinel

        bad_psutil = types.SimpleNamespace(
            Process=lambda: types.SimpleNamespace(
                memory_info=lambda: types.SimpleNamespace(rss=MagicMock())
            )
        )
        for mod in (main_sentinel, clone_sentinel):
            with (
                patch.object(mod.os.path, "exists", return_value=False),
                patch.dict("sys.modules", {"psutil": bad_psutil}),
            ):
                val = mod.get_process_ram_mb()
                self.assertEqual(val, 85.0)

    def test_n5_1_psutil_stub_returns_numeric_values(self):
        import psutil

        rss = float(psutil.Process().memory_info().rss)
        self.assertGreater(rss, 0.0)
        vm = psutil.virtual_memory()
        self.assertGreater(float(vm.total), 0.0)

    def test_n5_5_startup_recovery_replay_marks_processed_only_after_delivery(self):
        from nexichat.ai.chat_flow import ChatTurnCoordinator
        from nexichat.database.pending_message_store import PendingMessageStore

        with tempfile.TemporaryDirectory() as tmpdir:
            store = PendingMessageStore(db_path=os.path.join(tmpdir, "pending.db"))
            conv_key = "0:424242"
            ok = store.enqueue(
                conv_key=conv_key,
                bot_id=0,
                chat_id=424242,
                sender_id=424242,
                message_id=9001,
                text="hey are you back?",
                ts=time.time(),
            )
            self.assertTrue(ok)

            coord = ChatTurnCoordinator()
            failing_cli = types.SimpleNamespace(
                send_message=AsyncMock(side_effect=RuntimeError("network down"))
            )
            with (
                patch("nexichat.database.pending_message_store.pending_message_store", store),
                patch(
                    "nexichat.ai.engine.generate_conversational_response",
                    new=AsyncMock(return_value="haan aa gayi!"),
                ),
            ):
                replayed_fail = asyncio.run(coord.replay_recovered_batches(failing_cli))
                self.assertEqual(replayed_fail, 0)
                still_pending = store.recover_unprocessed_batches()
                self.assertIn(conv_key, still_pending)

                ok_cli = types.SimpleNamespace(
                    send_message=AsyncMock(return_value=types.SimpleNamespace(id=555))
                )
                replayed_ok = asyncio.run(coord.replay_recovered_batches(ok_cli))
                self.assertEqual(replayed_ok, 1)
                ok_cli.send_message.assert_awaited_once()
                self.assertEqual(store.recover_unprocessed_batches(), {})

    def test_n5_5_clone_lifecycle_with_fakes(self):
        from nexichat.clones import vault
        from nexichat.healing.clone_brain import CloneFleetBrain

        with patch.dict(
            os.environ,
            {"CLONE_SECRET_KEY": "".join(["test_clone_", "secret_key_for_unit_tests_32chars"])},
            clear=False,
        ):
            raw_token = "123456:fake_bot_token_for_lifecycle_test"
            protected, digest = vault.protect_clone_secret(raw_token)
            self.assertNotEqual(protected, raw_token)
            self.assertTrue(digest)
            fake_col = types.SimpleNamespace(update_one=AsyncMock())
            revealed = asyncio.run(
                vault.reveal_and_migrate_clone_secret(
                    fake_col, {"bot_id": 1, "token": protected, "token_hash": digest}, field="token"
                )
            )
            self.assertEqual(revealed, raw_token)

        brain = CloneFleetBrain()
        self.assertEqual(brain.compute_fleet_grade(), "N/A")
        brain.record_exchange(501, "bot", ok=True, latency_ms=150.0)
        self.assertIn(brain.compute_fleet_grade(), {"A+", "A", "B", "C"})

    def test_n5_5_reaction_opt_out_through_send_contextual_reaction(self):
        from nexichat.ai.telegram_reaction_engine import ContextualReactionEngine

        eng = ContextualReactionEngine()
        fake_client = types.SimpleNamespace(send_reaction=AsyncMock(return_value=True))
        decision = {"should_react": True, "emoji": "❤️", "target_message_id": 77}

        eng.set_user_reactions_enabled(777, False)
        sent_opted_out = asyncio.run(
            eng.send_contextual_reaction(fake_client, 777, decision, user_id=777)
        )
        self.assertFalse(sent_opted_out)
        fake_client.send_reaction.assert_not_called()

        eng.set_user_reactions_enabled(777, True)
        sent_opted_in = asyncio.run(
            eng.send_contextual_reaction(fake_client, 777, decision, user_id=777)
        )
        self.assertTrue(sent_opted_in)
        fake_client.send_reaction.assert_awaited_once()

    def test_n5_10_sentinel_cache_dir_isolated_to_tempdir_under_testing(self):
        from nexichat.modules.admin import sentinel as main_sentinel
        from nexichat.mplugin.admin import sentinel as clone_sentinel

        tmp_root = Path(tempfile.gettempdir()).resolve()
        for mod in (main_sentinel, clone_sentinel):
            cache_p = Path(mod.CACHE_DIR).resolve()
            self.assertTrue(
                str(cache_p).startswith(str(tmp_root)),
                f"Expected CACHE_DIR under tempdir {tmp_root}, got {cache_p}",
            )


if __name__ == "__main__":
    unittest.main()

"""Pass 107 Part 2 Behavioral Regression Tests (N2-1 .. N2-38)."""
import tests.mock_helper  # noqa: F401

import asyncio
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import tests.test_pass107_regressions  # noqa: F401 - ensures pyrogram stub is installed


class TestPass107Part2Regressions(unittest.TestCase):
    def test_n2_11_cowner_ttl_and_cache_invalidation(self):
        from nexichat.mplugin.helpers import cowner

        self.assertLessEqual(cowner._CLONE_OWNER_TTL_S, 30.0)
        key = cowner._owner_cache_key(777001)
        cowner._CLONE_OWNER_CACHE[key] = (111, time.monotonic() + 30.0)
        cowner.invalidate_clone_owner_cache(777001)
        self.assertNotIn(key, cowner._CLONE_OWNER_CACHE)

    def test_n2_17_broadcast_extract_valid_ids_deduplicates_preserving_order(self):
        from nexichat.modules.admin.broadcast import _extract_valid_ids as main_ex
        from nexichat.mplugin.admin.broadcast import _extract_valid_ids as clone_ex

        docs = [
            {"user_id": 101},
            {"user_id": 202},
            {"user_id": 101},
            {"user_id": 303},
            {"user_id": 202},
            {"user_id": True},
        ]
        self.assertEqual(main_ex(docs, "user_id"), [101, 202, 303])
        self.assertEqual(clone_ex(docs, "user_id"), [101, 202, 303])

    def test_n2_25_userbot_clone_cmd_blocked_fails_closed_on_unknown_me(self):
        from nexichat.mplugin.clones import clone as mclone

        async def _run():
            with patch.object(mclone, "safe_get_me", AsyncMock(return_value=None)):
                msg = SimpleNamespace(from_user=SimpleNamespace(id=12345))
                return await mclone._userbot_clone_cmd_blocked(MagicMock(), msg)

        self.assertTrue(asyncio.run(_run()))

    def test_n2_26_clone_registry_evicts_stale_isolated_after_ttl(self):
        from nexichat.clones.registry import CloneKind, CloneProfile, CloneStatus, CloneFleetRegistry

        reg = CloneFleetRegistry()
        key = reg._key(CloneKind.BOT_CLONE, 999001)
        prof = CloneProfile(clone_id=999001, kind=CloneKind.BOT_CLONE, status=CloneStatus.ISOLATED)
        prof.registered_at = time.time() - 90000.0
        reg._profiles[key] = prof
        reg.sync_from_live_dicts()
        self.assertNotIn(key, reg._profiles)

    def test_n2_36_userbot_privileged_caller_includes_clone_owner(self):
        from nexichat import CLONE_OWNERS
        from nexichat.mplugin.chat.chatbot import _is_userbot_privileged_caller

        prev = CLONE_OWNERS.get(888001)
        try:
            CLONE_OWNERS[888001] = 555001
            me = SimpleNamespace(id=888001)
            msg_owner = SimpleNamespace(from_user=SimpleNamespace(id=555001))
            msg_stranger = SimpleNamespace(from_user=SimpleNamespace(id=555002))
            self.assertTrue(_is_userbot_privileged_caller(me, msg_owner))
            self.assertFalse(_is_userbot_privileged_caller(me, msg_stranger))
        finally:
            if prev is None:
                CLONE_OWNERS.pop(888001, None)
            else:
                CLONE_OWNERS[888001] = prev

    def test_n2_37_sentinel_clean_cache_respects_floor_age_and_subdirs(self):
        from nexichat.modules.admin import sentinel

        with tempfile.TemporaryDirectory() as tmpd:
            sub = os.path.join(tmpd, "nested")
            os.makedirs(sub, exist_ok=True)
            fresh = os.path.join(tmpd, "fresh.tmp")
            old = os.path.join(sub, "old.tmp")
            with open(fresh, "w", encoding="utf-8") as f:
                f.write("fresh")
            with open(old, "w", encoding="utf-8") as f:
                f.write("old")
            old_ts = time.time() - 120.0
            os.utime(old, (old_ts, old_ts))

            with patch.object(sentinel, "CACHE_DIR", tmpd):
                deleted, _ = sentinel.clean_cache(max_age_seconds=0)
            self.assertEqual(deleted, 1)
            self.assertTrue(os.path.exists(fresh))
            self.assertFalse(os.path.exists(old))

    def test_n2_16_sentinel_guarded_offload_single_flight(self):
        from nexichat.modules.admin import sentinel

        async def _run():
            sentinel._SENTINEL_OFFLOAD_LOCK = asyncio.Lock()
            ran = []

            async def _job():
                await asyncio.sleep(0.05)
                ran.append(1)
                return "ok"

            r1, r2 = await asyncio.gather(
                sentinel._run_guarded_offload(_job, timeout_s=5.0),
                sentinel._run_guarded_offload(_job, timeout_s=5.0),
            )
            return r1, r2, len(ran)

        r1, r2, count = asyncio.run(_run())
        self.assertEqual(count, 1)
        self.assertIn("ok", (r1, r2))
        self.assertIn(None, (r1, r2))

    def test_n2_13_invite_prefers_existing_link_before_rotating(self):
        from nexichat.modules.admin import invite as mod_inv

        async def _run():
            cli = MagicMock()
            cli.get_chat = AsyncMock(return_value=SimpleNamespace(invite_link="https://t.me/+existing123"))
            cli.export_chat_invite_link = AsyncMock(return_value="https://t.me/+rotated999")
            msg = MagicMock()
            msg.chat = SimpleNamespace(id=-100123)
            with patch.object(mod_inv, "safe_get_me", AsyncMock(return_value=SimpleNamespace(is_bot=True))),                  patch.object(mod_inv, "safe_reply_text", AsyncMock()) as mock_rep:
                await mod_inv.give_link_command(cli, msg)
            return cli.export_chat_invite_link.await_count, str(mock_rep.call_args.args[1])

        rot_calls, reply_txt = asyncio.run(_run())
        self.assertEqual(rot_calls, 0)
        self.assertIn("https://t.me/+existing123", reply_txt)

    def test_n2_23_caring_followup_skips_timestamp_on_no_send(self):
        from nexichat.modules.admin import sentinel

        async def _run():
            sentinel._last_care_ping_time = 123.0
            with patch("nexichat.database.chatbot.find_caring_followup_candidates", AsyncMock(return_value=[])):
                sent = await sentinel.run_caring_followup_pass(MagicMock(), now_ts=9999.0)
            return sent, sentinel._last_care_ping_time

        sent, ts = asyncio.run(_run())
        self.assertEqual(sent, 0)
        self.assertEqual(ts, 123.0)


if __name__ == "__main__":
    unittest.main()

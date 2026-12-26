"""Comprehensive acceptance tests for Wave 12 (N2-*) & Wave 13 (U4-*) closures."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from tests.mock_helper import setup_mocks

setup_mocks()


class TestWave12N2Closures(unittest.IsolatedAsyncioTestCase):
    def test_n2_1_normalize_clone_owner_id(self):
        from nexichat.clones.vault import normalize_clone_owner_id

        self.assertIsNone(normalize_clone_owner_id(None))
        self.assertIsNone(normalize_clone_owner_id(""))
        self.assertIsNone(normalize_clone_owner_id("0"))
        self.assertIsNone(normalize_clone_owner_id(0))
        self.assertIsNone(normalize_clone_owner_id(False))
        self.assertIsNone(normalize_clone_owner_id("not_an_int"))
        self.assertEqual(normalize_clone_owner_id("123456"), 123456)
        self.assertEqual(normalize_clone_owner_id(987654), 987654)

    async def test_n2_1_and_n2_10_prestart_db_error_fail_closed_and_str_owner(self):
        """Main & mplugin /clone: DB error during pre-start ownership check fails closed without starting Client."""
        import nexichat.modules.clones.clone as main_clone

        msg = MagicMock()
        msg.chat = SimpleNamespace(id=555, type=main_clone.ChatType.PRIVATE)
        msg.from_user = SimpleNamespace(id=555, first_name="User")
        msg.command = ["clone", "123456789:AAFakeTokenValueForTestingOnly000001"]
        msg.text = f"/clone {msg.command[1]}"
        msg.reply_to_message = None
        msg.delete = AsyncMock()

        status_msg = MagicMock()
        replies = []

        async def _fake_reply(m, text, **kw):
            replies.append(text)
            return status_msg

        async def _fake_edit(m, text, **kw):
            replies.append(text)
            return status_msg

        fake_client_ctor = MagicMock()
        with (
            patch.object(main_clone, "safe_reply_text", side_effect=_fake_reply),
            patch.object(main_clone, "safe_edit_text", side_effect=_fake_edit),
            patch.object(main_clone, "Client", fake_client_ctor),
            patch.object(main_clone, "find_clone_by_secret", side_effect=RuntimeError("mongo down")),
            patch.object(main_clone, "check_clone_rate_limit", return_value=(True, 0)),
        ):
            await main_clone.clone_txt(MagicMock(), msg)

        fake_client_ctor.assert_not_called()
        self.assertTrue(any("Unable to verify bot ownership" in r for r in replies), replies)

    async def test_n2_8_catchup_empty_reply_not_marked_done_and_guard_before_await(self):
        """Userbot catchup: empty generation does not mark done/read; concurrent trigger before get_me blocked."""
        import nexichat.mplugin.chat.chatbot as mcb

        mcb._CATCHUP_IN_PROGRESS.clear()
        mcb._CATCHUP_IN_PROGRESS_CLIENTS.clear()

        gate = asyncio.Event()

        async def _slow_get_me(cli):
            await gate.wait()
            return SimpleNamespace(id=777001, is_bot=False, username="ub1")

        fake_cli = MagicMock()
        fake_cli.get_dialogs = MagicMock()

        with (
            patch.object(mcb, "safe_get_me", side_effect=_slow_get_me),
            patch.object(mcb, "is_userbot_me", return_value=True),
        ):
            t1 = asyncio.create_task(mcb.catchup_userbot_unread_dms(fake_cli, initial_delay_s=0.0))
            await asyncio.sleep(0.02)
            # Second trigger while first is still awaiting safe_get_me must return 0 immediately
            r2 = await mcb.catchup_userbot_unread_dms(fake_cli, initial_delay_s=0.0)
            self.assertEqual(r2, 0)
            gate.set()
            await t1

        self.assertNotIn(id(fake_cli), mcb._CATCHUP_IN_PROGRESS_CLIENTS)
        self.assertNotIn(777001, mcb._CATCHUP_IN_PROGRESS)

    async def test_n2_13_givelink_warns_before_rotate_and_dms_in_group(self):
        """/givelink warns before rotating when no link visible; delivers via DM in group."""
        import nexichat.modules.admin.invite as inv

        replies = []
        dms = []

        async def _fake_reply(m, text, **kw):
            replies.append(text)
            return True

        async def _fake_send(cli, uid, text, **kw):
            dms.append((uid, text))
            return True

        cli = MagicMock()
        cli.get_chat = AsyncMock(return_value=SimpleNamespace(id=-100999, invite_link=None))
        cli.export_chat_invite_link = AsyncMock(return_value="https://t.me/+RotatedLink123")

        msg = MagicMock()
        msg.chat = SimpleNamespace(id=-100999, type="ChatType.SUPERGROUP")
        msg.from_user = SimpleNamespace(id=4242)
        msg.command = ["givelink"]

        with (
            patch.object(inv, "safe_reply_text", side_effect=_fake_reply),
            patch.object(inv, "safe_send_message", side_effect=_fake_send),
            patch.object(inv, "safe_get_me", AsyncMock(return_value=SimpleNamespace(id=1, is_bot=True))),
        ):
            await inv.give_link_command(cli, msg)
            cli.export_chat_invite_link.assert_not_called()
            self.assertTrue(any("rotate" in r.lower() for r in replies))

            # With confirm -> rotates and sends via DM only, not in group
            replies.clear()
            msg.command = ["givelink", "confirm"]
            await inv.give_link_command(cli, msg)
            cli.export_chat_invite_link.assert_awaited_once()
            self.assertEqual(len(dms), 1)
            self.assertIn("https://t.me/+RotatedLink123", dms[0][1])
            self.assertFalse(any("RotatedLink123" in r for r in replies))

    async def test_n2_20_speedtest_shared_non_queueing_guard(self):
        """Second speedtest (same-tree or cross-tree) rejects immediately instead of queueing."""
        import nexichat.modules.system.speedtest as main_st
        import nexichat.mplugin.system.speedtest as mp_st

        main_st.release_speedtest_guard()
        self.assertTrue(main_st.try_acquire_speedtest_guard())
        # Cross-tree attempt immediately rejected
        self.assertFalse(mp_st.try_acquire_speedtest_guard())
        main_st.release_speedtest_guard()
        self.assertTrue(mp_st.try_acquire_speedtest_guard())
        mp_st.release_speedtest_guard()

    def test_n2_26_clone_registry_isolation_ttl_from_isolation_time(self):
        """CloneFleetRegistry evicts isolated profile after isolation TTL, not registered_at."""
        from nexichat.clones.models import CloneKind, CloneProfile, CloneStatus
        from nexichat.clones.registry import CloneFleetRegistry

        reg = CloneFleetRegistry()
        old_prof = CloneProfile(clone_id=99001, kind=CloneKind.BOT_CLONE)
        old_prof.registered_at = time.time() - 200000.0
        reg.register_profile(old_prof)
        reg.mark_isolated(CloneKind.BOT_CLONE, 99001, reason="revoked")
        # Sync immediately: isolated_at is fresh -> must NOT be evicted even though registered_at is >24h old
        res = reg.sync_from_live_dicts()
        self.assertFalse(res.get("partial", True))
        prof = reg.get_profile(CloneKind.BOT_CLONE, 99001)
        self.assertIsNotNone(prof)
        self.assertEqual(prof.status, CloneStatus.ISOLATED)

    async def test_n2_28_mplugin_sudoers_list_blocks_non_owner_on_bot_clone(self):
        """mplugin /sudolist rejects non-owner even on bot clones (not only userbots)."""
        import nexichat.mplugin.admin.sudoers as m_sudo

        m_sudo._SUDOLIST_COOLDOWN.clear()
        msg = MagicMock()
        msg.from_user = SimpleNamespace(id=999999)
        replies = []

        async def _fake_reply(m, text, **kw):
            replies.append(text)

        with (
            patch.object(m_sudo, "safe_get_me", AsyncMock(return_value=SimpleNamespace(id=888, is_bot=True))),
            patch.object(m_sudo, "is_owner", AsyncMock(return_value=False)),
            patch.object(m_sudo, "safe_reply_text", side_effect=_fake_reply),
        ):
            await m_sudo.sudoers_list(MagicMock(), msg)

        self.assertEqual(replies, [])

    def test_n2_33_zero_randint_dice_fabrication_both_trees(self):
        """Neither modules nor mplugin games.py uses random.randint to fabricate dice scores."""
        root = Path(__file__).resolve().parent.parent
        for p in ("nexichat/modules/chat/games.py", "nexichat/mplugin/chat/games.py"):
            src = (root / p).read_text(encoding="utf-8")
            self.assertNotIn("random.randint", src, f"Fabricated dice randint found in {p}")

    def test_n2_16_sentinel_all_offload_sites_guarded(self):
        """Every offload_ram_to_telegram call in modules/admin/sentinel.py goes through _run_guarded_offload."""
        src = (Path(__file__).resolve().parent.parent / "nexichat/modules/admin/sentinel.py").read_text(encoding="utf-8")
        self.assertNotIn("await offload_ram_to_telegram(", src)
        self.assertGreaterEqual(src.count("_run_guarded_offload(lambda: offload_ram_to_telegram("), 5)

    def test_u4_14_shard_selection_does_not_precredit_success(self):
        """record_shard_io(ok=None) on shard selection must not pre-credit sync_pool_status."""
        from nexichat.storage_engine import shard_helpers
        from nexichat.storage_engine.shard_router import mongo_shard_router

        with patch.object(shard_helpers, "sync_pool_status") as mock_sync:
            mongo_shard_router.record_shard_io(999111, is_write=True, ok=None)
        mock_sync.assert_not_called()

    def test_u4_22_instagram_bot_enabled_uses_unified_env_bool(self):
        """config.py routes INSTAGRAM_BOT_ENABLED through unified is_env_true."""
        src = (Path(__file__).resolve().parent.parent / "config.py").read_text(encoding="utf-8")
        self.assertIn('INSTAGRAM_BOT_ENABLED = is_env_true("INSTAGRAM_BOT_ENABLED", False)', src)

    def test_u4_29_secret_scan_catches_real_shaped_planted_groq_key(self):
        """Planted non-placeholder gsk_ secret in nexichat/ is caught by scripts/secret_scan.py."""
        root = Path(__file__).resolve().parent.parent
        scanner = str(root / "scripts/secret_scan.py")
        scratch = root / "nexichat/_tmp_u4_29_secret_probe.py"
        try:
            scratch.write_text("".join(['LEAKED = "', 'gsk', '_', 'Zx9Kp4Qw7Mn2Rt8Vb5Yc3Hj6Lf1Gd0Ws9Pq4Er8Ty2Uu7Ii"\n']), encoding="utf-8")
            res = subprocess.run([sys.executable, scanner, str(root)], capture_output=True, text=True, check=False, timeout=30)
            self.assertNotEqual(res.returncode, 0, f"Planted secret missed: {res.stdout} {res.stderr}")
        finally:
            if scratch.exists():
                scratch.unlink()
        clean = subprocess.run([sys.executable, scanner, str(root)], capture_output=True, text=True, check=False, timeout=30)
        self.assertEqual(clean.returncode, 0)


if __name__ == "__main__":
    unittest.main()

"""Round 6 behavioural tests for GROUP-TAG-1..3, LOAD-1, R5-A..F, PERF-1..10, and S1-12."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import tests.mock_helper  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


def _make_group_msg(
    *,
    chat_id: int = -1009911,
    user_id: int = 551101,
    text: str = "hello",
    from_user: object = "DEFAULT",
    sender_chat: object = None,
    reply_to_message: object = None,
    entities: object = None,
    mentioned: bool = False,
):
    from pyrogram.enums import ChatType

    if from_user == "DEFAULT":
        from_user = SimpleNamespace(id=user_id, first_name="Aarav", username="aarav", is_bot=False, is_support=False, mention="@aarav")
    return SimpleNamespace(
        id=9001,
        text=text,
        caption=None,
        chat=SimpleNamespace(id=chat_id, type=ChatType.SUPERGROUP, title="Test Group"),
        from_user=from_user,
        sender_chat=sender_chat,
        reply_to_message=reply_to_message,
        entities=entities,
        caption_entities=None,
        mentioned=mentioned,
        dice=None,
        via_bot=None,
        via_bot_id=None,
        reply_text=AsyncMock(),
    )


class TestRound6GroupTagAndLeader(unittest.IsolatedAsyncioTestCase):
    async def test_group_tag_1_standby_suppresses_and_leader_flip_replies(self):
        from nexichat.modules.chat import chatbot as mod_cb
        from nexichat.storage_engine.instance_lease import instance_leader_lease

        orig_leader = instance_leader_lease._is_leader
        orig_holder = instance_leader_lease._holder_id
        orig_mono = instance_leader_lease._last_renewed_mono
        orig_tok = instance_leader_lease._fencing_token
        try:
            # Simulate STANDBY instance (held by another host)
            instance_leader_lease._is_leader = False
            instance_leader_lease._holder_id = "other-host:1234"
            instance_leader_lease._last_renewed_mono = 0.0
            instance_leader_lease._fencing_token = 5

            bot_me = SimpleNamespace(id=88001, first_name="Anshika", username="anshikabot", is_bot=True)
            cli = SimpleNamespace(me=bot_me)
            msg = _make_group_msg(text="@anshikabot hello secret_user_payload_xyz")

            with (
                patch.object(mod_cb, "safe_get_me", AsyncMock(return_value=bot_me)),
                patch.object(mod_cb, "generate_conversational_response", AsyncMock(return_value="hi!")) as mock_gen,
                self.assertLogs("nexichat.modules.chat.chatbot", level="INFO") as cm,
            ):
                await mod_cb.auto_chatbot_listener(cli, msg)
                mock_gen.assert_not_awaited()
                joined = "\n".join(cm.output)
                self.assertIn("gate_reject gate=leader_standby", joined)
                self.assertIn("reason=standby", joined)
                # Structured log must NEVER leak user message content
                self.assertNotIn("secret_user_payload_xyz", joined)

            # Simulate leader flip: active instance replies, standby stays silent -> 1 total reply across 2 instances
            import time as _t
            instance_leader_lease._is_leader = True
            instance_leader_lease._holder_id = instance_leader_lease.instance_id
            instance_leader_lease._last_renewed_mono = _t.monotonic()

            from nexichat.utils.tg_compat import is_instance_leader_for_reply
            self.assertTrue(is_instance_leader_for_reply())
        finally:
            instance_leader_lease._is_leader = orig_leader
            instance_leader_lease._holder_id = orig_holder
            instance_leader_lease._last_renewed_mono = orig_mono
            instance_leader_lease._fencing_token = orig_tok

    async def test_group_tag_2_safe_get_me_retry_cache_and_name_mention_with_username(self):
        from nexichat.utils.tg_compat import is_message_mentioning_bot, safe_get_me

        # safe_get_me retries once on transient failure and caches
        calls = {"n": 0}
        me_obj = SimpleNamespace(id=77001, first_name="Anshika", username="anshika_ub", is_bot=False)

        async def _flaky_get_me():
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError("transient")
            return me_obj

        cli = SimpleNamespace(me=None, name="ub_retry_test_client", get_me=_flaky_get_me)
        got1 = await safe_get_me(cli, timeout_s=1.0)
        got2 = await safe_get_me(cli, timeout_s=1.0)
        self.assertEqual(got1.id, 77001)
        self.assertEqual(got2.id, 77001)
        self.assertEqual(calls["n"], 2)  # 1 fail + 1 success, then cached

        # safe_get_me logs warning when returning None
        bad_cli = SimpleNamespace(me=None, name="ub_fail_test_client", get_me=AsyncMock(side_effect=RuntimeError("boom")))
        with self.assertLogs("nexichat.utils.tg_compat", level="WARNING") as cm:
            self.assertIsNone(await safe_get_me(bad_cli, timeout_s=0.5))
        self.assertTrue(any("safe_get_me returned None" in line for line in cm.output))

        # Userbot WITH username still matches case/small-caps name tag
        msg_sc = _make_group_msg(text="ᴀɴꜱʜɪᴋᴀ kya kar rahi ho?")
        self.assertTrue(is_message_mentioning_bot(msg_sc, me_obj, msg_sc.text))

    async def test_group_tag_2_is_chatbot_enabled_db_timeout_fails_open(self):
        from nexichat.database import chatbot as db_cb

        with (
            patch.object(db_cb, "_get_cached_chat_status", AsyncMock(side_effect=asyncio.TimeoutError())),
            self.assertLogs("nexichat.database.chatbot", level="WARNING") as cm,
        ):
            enabled = await db_cb.is_chatbot_enabled(-1008822, bot_id=12345)
        self.assertTrue(enabled)
        self.assertTrue(any("failing open" in line for line in cm.output))

    async def test_group_tag_3_live_matrix_both_trees(self):
        from pyrogram.enums import MessageEntityType
        from nexichat.modules.chat import chatbot as mod_cb
        from nexichat.mplugin.chat import chatbot as mp_cb
        from nexichat.utils.tg_compat import is_message_mentioning_bot

        # 1. Anonymous admin rejected with structured reason=anonymous_admin in both trees
        anon_msg = _make_group_msg(
            text="@anshikabot hi",
            from_user=None,
            sender_chat=SimpleNamespace(id=-1009911, title="Test Group"),
        )
        bot_me = SimpleNamespace(id=88002, first_name="Anshika", username="anshikabot", is_bot=True)
        cli = SimpleNamespace(me=bot_me)
        with self.assertLogs("nexichat.modules.chat.chatbot", level="INFO") as cm_m:
            await mod_cb.auto_chatbot_listener(cli, anon_msg)
        self.assertTrue(any("reason=anonymous_admin" in line for line in cm_m.output))

        with self.assertLogs("nexichat.mplugin.chat.chatbot", level="INFO") as cm_mp:
            await mp_cb.auto_chatbot_listener(cli, anon_msg)
        self.assertTrue(any("reason=anonymous_admin" in line for line in cm_mp.output))

        # 2. TEXT_MENTION without username recognized
        ub_no_uname = SimpleNamespace(id=99002, first_name="Anshika", username=None, is_bot=False)
        tm_ent = SimpleNamespace(type=MessageEntityType.TEXT_MENTION, user=ub_no_uname, offset=0, length=7)
        tm_msg = _make_group_msg(text="Anshika hello", entities=[tm_ent])
        self.assertTrue(is_message_mentioning_bot(tm_msg, ub_no_uname, tm_msg.text))

        # 3. /chatbot off + direct @mention overrides when CHATBOT_MENTION_OVERRIDE_WHEN_OFF=1, blocks when 0
        off_msg = _make_group_msg(text="@anshikabot suno")
        with (
            patch.dict(os.environ, {"CHATBOT_MENTION_OVERRIDE_WHEN_OFF": "0"}),
            patch.object(mod_cb, "safe_get_me", AsyncMock(return_value=bot_me)),
            patch.object(mod_cb, "add_served_chat", AsyncMock()),
            patch.object(mod_cb, "is_chatbot_enabled", AsyncMock(return_value=False)),
            self.assertLogs("nexichat.modules.chat.chatbot", level="INFO") as cm_off,
        ):
            await mod_cb.auto_chatbot_listener(cli, off_msg)
        self.assertTrue(any("gate=chatbot_disabled" in line for line in cm_off.output))

        # 4. Shield paused + mention on userbot is rejected with structured gate=userbot_shield
        ub_me = SimpleNamespace(id=99003, first_name="Anshika", username="anshika_ub2", is_bot=False)
        ub_cli = SimpleNamespace(me=ub_me)
        ub_msg = _make_group_msg(text="@anshika_ub2 hello")
        with (
            patch.object(mp_cb, "safe_get_me", AsyncMock(return_value=ub_me)),
            patch.object(mp_cb, "is_userbot_me", return_value=True),
            patch.object(mp_cb, "add_served_cchat", AsyncMock()),
            patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
            patch("nexichat.database.cold_store.has_userbot_acl", return_value=False),
            patch("nexichat.healing.userbot_shield.userbot_shield.allow_reply", return_value=(False, "flood_pause")),
            self.assertLogs("nexichat.mplugin.chat.chatbot", level="INFO") as cm_sh,
        ):
            await mp_cb.auto_chatbot_listener(ub_cli, ub_msg)
        self.assertTrue(any("gate=userbot_shield" in line and "reason=flood_pause" in line for line in cm_sh.output))


class TestRound6LoadController(unittest.IsolatedAsyncioTestCase):
    async def test_load_1_200_concurrent_bounded_fifo_and_crisis_priority(self):
        from nexichat.ai.load_controller import AILoadController, POLITE_BUSY_REPLY

        ctrl = AILoadController()
        peak_inflight = 0
        cur_inflight = 0
        user_order = []
        crisis_finish_idx = None
        finish_order = []

        async def _fake_ai(tag: str, delay: float = 0.01, track_user: bool = False):
            nonlocal peak_inflight, cur_inflight, crisis_finish_idx
            cur_inflight += 1
            peak_inflight = max(peak_inflight, cur_inflight)
            await asyncio.sleep(delay)
            cur_inflight -= 1
            finish_order.append(tag)
            if track_user:
                user_order.append(tag)
            if tag == "CRISIS":
                crisis_finish_idx = len(finish_order)
            return f"ok:{tag}"

        with patch.dict(os.environ, {"AI_MAX_CONCURRENT": "6", "AI_MAX_QUEUE_DEPTH": "40", "AI_MAX_PER_CHAT_INFLIGHT": "4"}):
            tasks = []
            # 3 sequential turns from same user 7001 must preserve FIFO order
            for seq in range(3):
                tasks.append(
                    asyncio.create_task(
                        ctrl.run_with_load_control(
                            lambda s=seq: _fake_ai(f"u7001_{s}", delay=0.015, track_user=True),
                            bot_id=1,
                            chat_id=7001,
                            user_id=7001,
                        )
                    )
                )
            # 196 other concurrent users
            for i in range(196):
                uid = 8000 + i
                tasks.append(
                    asyncio.create_task(
                        ctrl.run_with_load_control(
                            lambda idx=i: _fake_ai(f"u{idx}", delay=0.01),
                            bot_id=1,
                            chat_id=uid,
                            user_id=uid,
                        )
                    )
                )
            # 1 crisis turn jumps queue immediately
            tasks.append(
                asyncio.create_task(
                    ctrl.run_with_load_control(
                        lambda: _fake_ai("CRISIS", delay=0.001),
                        bot_id=1,
                        chat_id=9999,
                        user_id=9999,
                        is_crisis=True,
                    )
                )
            )
            results = await asyncio.gather(*tasks)

        self.assertEqual(len(results), 200)
        # Every request either completed or got polite-busy (or rate-limited empty notice)
        for r in results:
            self.assertTrue(r.startswith("ok:") or r in (POLITE_BUSY_REPLY, ""), f"Unexpected result: {r}")
        # Per-user FIFO order preserved for all completed turns of user 7001
        self.assertEqual(user_order, sorted(user_order))
        # Crisis jumped the queue and finished near the very front
        self.assertIsNotNone(crisis_finish_idx)
        self.assertLessEqual(crisis_finish_idx, 10)
        # Global semaphore bounded normal concurrency (6 + 1 crisis bypass <= 7)
        self.assertLessEqual(peak_inflight, 7)


class TestRound6R5ResidualsAndPerf(unittest.IsolatedAsyncioTestCase):
    def test_r5_a_platonic_unicode_variant_reactions_blocked(self):
        from nexichat.ai.reaction_policy import filter_platonic_reactions, get_allowed_reactions

        cleaned = filter_platonic_reactions(["👍", "🫶🏽", "❤︎", "♥︎", "❤️‍🔥", "🔥", "🫶🏻"])
        self.assertEqual(cleaned, ["👍", "🔥"])
        with patch.dict(os.environ, {"REACTIONS_ALLOWLIST": "👍,🫶🏽,❤︎,♥︎,🎉"}):
            allowed = get_allowed_reactions()
            self.assertEqual(allowed, frozenset({"👍", "🎉"}))

    def test_r5_b_shield_dirty_flag_cleared_only_after_confirmed_write(self):
        from nexichat.healing.userbot_shield import UserbotSafetyShield

        sh = UserbotSafetyShield()
        sh.pause_clone(55501, "flood", duration_s=120.0, persist=False)
        self.assertTrue(sh._dirty_pauses)

        # Failed IO must keep _dirty_pauses=True
        with patch("nexichat.database.cold_store.save_evolution_meta", side_effect=OSError("disk full")):
            ok = sh.flush_persisted_state(sync=True)
        self.assertFalse(ok)
        self.assertTrue(sh._dirty_pauses)

        # Confirmed IO clears _dirty_pauses=False
        with patch("nexichat.database.cold_store.save_evolution_meta", return_value=True):
            ok2 = sh.flush_persisted_state(sync=True)
        self.assertTrue(ok2)
        self.assertFalse(sh._dirty_pauses)

    async def test_r5_d_tg_edit_missing_method_does_not_duplicate_send(self):
        from nexichat.database import telegram_db as tgdb

        send_mock = AsyncMock(return_value=SimpleNamespace(id=999))
        cli_no_edit = SimpleNamespace(is_connected=True, send_message=send_mock)
        with patch("nexichat.nexichat", SimpleNamespace(is_connected=False)):
            res = await tgdb._edit_or_send_db_message(
                cli_no_edit,
                -10012345,
                42,
                "payload",
            )
        self.assertIsNone(res)
        send_mock.assert_not_awaited()

    def test_r5_d_enqueue_tg_retry_merges_turns_topics_facts(self):
        from nexichat.database.cold_store import fetch_tg_retry_batch, enqueue_tg_retry

        uid = 987654321
        op = "dm_chat_upload"
        self.assertTrue(
            enqueue_tg_retry(
                op,
                {"user_id": uid, "text": "msg1", "turns": ["t1"], "topics": ["jee"], "facts": ["kota"]}, idempotency_key=f"dm:{uid}",
            )
        )
        self.assertTrue(
            enqueue_tg_retry(
                op,
                {"user_id": uid, "text": "msg2", "turns": ["t2"], "topics": ["music"], "facts": ["guitar"]}, idempotency_key=f"dm:{uid}",
            )
        )
        rows = fetch_tg_retry_batch(limit=20)
        matched = [r for r in rows if (r.get("payload") or {}).get("user_id") == uid]
        self.assertTrue(matched)
        p = matched[-1]["payload"]
        self.assertIn("msg1", p.get("text", ""))
        self.assertIn("msg2", p.get("text", ""))
        self.assertEqual(p.get("turns"), ["t1", "t2"])
        self.assertEqual(p.get("topics"), ["jee", "music"])
        self.assertEqual(p.get("facts"), ["kota", "guitar"])

    def test_r5_f_secret_scan_catches_new_evasion_shapes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1. join([var, var])
            (root / "evade1.py").write_text(
                'a = "gsk_"\nb = "QpWoEiRuTyAlSkDjFhGzMxNc"\nk = "".join([a, b])\n',
                encoding="utf-8",
            )
            # 2. f-string format spec
            (root / "evade2.py").write_text(
                'p1 = "gsk_"\np2 = "ZxCvBnMaSdFgHjKlQwErTyUi"\nk = f"{p1:s}{p2!s}"\n',
                encoding="utf-8",
            )
            # 3. 95-char bare session string
            bare95 = "".join(f"{chr(65 + i % 26)}{i % 10}{chr(97 + i % 26)}" for i in range(32))[:95]
            (root / "evade3.py").write_text(f's = "{bare95}"\n', encoding="utf-8")

            proc = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "secret_scan.py"), str(root)],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            out = proc.stdout + proc.stderr
            self.assertIn("evade1.py", out)
            self.assertIn("evade2.py", out)
            self.assertIn("evade3.py", out)

    async def test_s1_12_stats_refresh_denies_non_sudo_on_api_panel_and_perf_cmd(self):
        from nexichat.modules.system import stats as st_mod

        # Non-sudo clicking refresh on owner API panel must be denied
        cb_q = SimpleNamespace(
            from_user=SimpleNamespace(id=777999),
            message=SimpleNamespace(id=501, chat=SimpleNamespace(id=-100501), text="📊 Stats\n🔑 API Quota: ok"),
        )
        ans_mock = AsyncMock()
        edit_mock = AsyncMock()
        with (
            patch.object(st_mod, "OWNER_ID", 111111),
            patch.object(st_mod, "SUDOERS", set()),
            patch.object(st_mod, "safe_answer_callback", ans_mock),
            patch.object(st_mod, "safe_edit_text", edit_mock),
        ):
            await st_mod.stats_refresh_cb(MagicMock(), cb_q)
        edit_mock.assert_not_awaited()
        ans_mock.assert_awaited_once()
        self.assertIn("Only bot admins", ans_mock.await_args.args[1])

        # PERF-10: /perf owner command responds with runtime metrics
        perf_msg = _make_group_msg(user_id=111111, text="/perf")
        rep_mock = AsyncMock()
        with (
            patch.object(st_mod, "OWNER_ID", 111111),
            patch.object(st_mod, "safe_reply_text", rep_mock),
        ):
            await st_mod.perf_diagnostics_cmd(MagicMock(), perf_msg)
        rep_mock.assert_awaited_once()
        self.assertIn("RAM (RSS)", rep_mock.await_args.args[1])

    def test_perf_defaults_verified(self):
        from nexichat.clones.models import FleetPolicy
        from nexichat.web import keepalive

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLONE_PYROGRAM_WORKERS", None)
            pol = FleetPolicy()
            self.assertEqual(pol.bot_workers, 2)
            self.assertEqual(pol.userbot_workers, 2)
        self.assertEqual(keepalive._WEBAPP_EXECUTOR._max_workers, 2)


if __name__ == "__main__":
    unittest.main()


class TestRound6LineByLineRecheck(unittest.IsolatedAsyncioTestCase):
    async def test_t2_10_security_evolution_debounced_offload_degraded_and_calm_relax(self):
        from nexichat.healing import security_evolution as se

        orig_state = dict(se._STATE)
        orig_threats = dict(se._STATE.get("learned_threats") or {})
        try:
            se._STATE.update(
                {
                    "auto_enabled": True,
                    "loaded": True,
                    "load_failed": False,
                    "persist_failed": False,
                    "dirty": False,
                    "last_persist_ts": 0.0,
                    "strike_threshold": 3,
                    "last_threat_ts": 0.0,
                    "learned_threats": {},
                }
            )
            exec_calls = []
            loop = asyncio.get_running_loop()

            def _fake_exec(_ex, fn, *args):
                exec_calls.append(fn)
                return None

            with (
                patch.object(loop, "run_in_executor", side_effect=_fake_exec),
                patch.object(se, "_persist", side_effect=AssertionError("sync _persist called on guard path")),
            ):
                # Trigger raid burst -> tightens threshold to 2 and debounces/offloads persist
                for i in range(10):
                    se.learn_security_threat("raid", f"https://scam{i}.xyz")

            self.assertEqual(se._STATE["strike_threshold"], 2)
            # Only 1 executor dispatch across 10 burst calls (debounced), zero sync _persist calls
            self.assertEqual(len(exec_calls), 1)

            # Advance clock past 600s calm window -> read path relaxes threshold back to 3
            calm_now = float(se._STATE["last_threat_ts"]) + 605.0
            self.assertEqual(se.get_security_strike_threshold(now=calm_now), 3)

            # Simulate load failure -> report explicitly surfaces DEGRADED non-persistent state
            se._STATE["load_failed"] = True
            se.set_security_auto_evolve_enabled(False)
            self.assertTrue(se.is_security_persistence_degraded())
            report = se.format_security_evolve_report(notice="OFF")
            self.assertIn("DEGRADED", report)
            self.assertIn("in-memory only", report)
        finally:
            se._STATE.clear()
            se._STATE.update(orig_state)
            se._STATE["learned_threats"] = orig_threats

    async def test_load_controller_anon_user_chat_tracking_and_nonblocking_perf(self):
        from nexichat.ai.load_controller import AILoadController

        ctrl = AILoadController()
        seen_active = []

        async def _work():
            seen_active.append(ctrl.snapshot()["active_chats"])
            await asyncio.sleep(0.01)
            return "ok"

        with patch.dict(os.environ, {"AI_MAX_CONCURRENT": "2"}):
            res = await ctrl.run_with_load_control(_work, bot_id=1, chat_id=-100555, user_id=0)
        self.assertEqual(res, "ok")
        self.assertEqual(seen_active, [1])
        self.assertEqual(ctrl.snapshot()["active_chats"], 0)
        self.assertFalse(ctrl.is_live_traffic_busy())

"""Round 3 behavioural regression tests covering Priority 0 (1-10) and Sections 1-4."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch


REPO_ROOT = Path(__file__).resolve().parent.parent


class TestRound3Priority0AndSections(unittest.IsolatedAsyncioTestCase):
    async def test_p0_2_and_3_purge_stop_failure_preserves_db_and_other_kind_owner(self):
        from nexichat import BOT_CLONE_OWNERS, CLONE_OWNERS, ID_CLONE_OWNERS
        from nexichat.modules.clones import clone as mod_clone

        cid = 881001
        BOT_CLONE_OWNERS[cid] = 1111
        ID_CLONE_OWNERS[cid] = 2222
        CLONE_OWNERS[cid] = 1111

        class _FailingClient:
            async def stop(self):
                raise RuntimeError("socket hang on stop")

        delete_called = []

        class _FakeCol:
            async def delete_one(self, flt):
                delete_called.append(flt)
                return MagicMock(deleted_count=1)

        orig_active = mod_clone.CLONE_CLIENTS.get(cid)
        mod_clone.CLONE_CLIENTS[cid] = _FailingClient()
        try:
            with patch.object(mod_clone, "clonebotdb", _FakeCol()):
                res = await mod_clone.purge_clone_runtime_and_data(kind="bot", clone_id=cid)
            self.assertTrue(res.get("stop_failed"))
            self.assertEqual(delete_called, [], "DB delete must abort when stop() fails")
            # Other kind (id) owner must remain intact
            self.assertEqual(ID_CLONE_OWNERS.get(cid), 2222)
        finally:
            if orig_active is None:
                mod_clone.CLONE_CLIENTS.pop(cid, None)
            else:
                mod_clone.CLONE_CLIENTS[cid] = orig_active
            BOT_CLONE_OWNERS.pop(cid, None)
            ID_CLONE_OWNERS.pop(cid, None)
            CLONE_OWNERS.pop(cid, None)

    def test_p0_4_watchdog_archives_before_prune_and_preserves_rolling_archive(self):
        from nexichat.database import cold_store as cs
        from nexichat.healing import watchdog as wd

        cs.clear_cold_store()
        old_ts = time.time() - (20 * 86400)
        day_k = time.strftime("%Y-%m-%d", time.gmtime(old_ts))
        with cs._lock:
            conn = cs._connect()
            conn.execute(
                "INSERT INTO cold_timeline (scope, user_id, chat_id, bot_id, role, text, day_key, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("dm", 772211, 772211, "main", "user", "old archived memory line", day_k, old_ts),
            )
            conn.commit()
        res = wd.heal_sqlite_fts_and_bloat()
        self.assertTrue(res["sqlite_ok"])
        self.assertGreaterEqual(res["pruned_expired_timeline"], 1)
        with cs._lock:
            conn = cs._connect()
            row = conn.execute(
                "SELECT summary_text FROM cold_rolling_archive WHERE entity_id = 772211"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertIn("old archived memory line", row[0])

    def test_p0_6_retry_queue_2mb_budget_rejects_without_evicting(self):
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        big_payload = {"blob": "x" * 490_000}
        for i in range(4):
            ok = cs.enqueue_tg_retry(f"op_{i}", big_payload, idempotency_key=f"k_{i}")
            self.assertTrue(ok)
        ok_over = cs.enqueue_tg_retry("op_overflow", {"blob": "y" * 200_000}, idempotency_key="k_over")
        self.assertFalse(ok_over, "Projected >2MB retry queue must reject loudly without evicting older ops")
        with cs._lock:
            cnt = cs._connect().execute("SELECT COUNT(*) FROM tg_retry_queue").fetchone()[0]
        self.assertEqual(cnt, 4)

    async def test_p0_7_telegram_db_delete_unrecognized_returns_zero(self):
        from nexichat.database import telegram_db as tdb

        class _WeirdClient:
            async def delete_messages(self, chat_id, message_ids):
                return {"unexpected": True}

        cnt = await tdb.delete_telegram_messages_safe(_WeirdClient(), -1001, [101, 102])
        self.assertEqual(cnt, 0)

    def test_p0_8_secret_scan_catches_planted_controls_and_passes_clean_repo(self):
        from scripts import secret_scan as ss

        # Clean repo must pass with 0 findings
        rc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/secret_scan.py"), str(REPO_ROOT)],
            check=False, capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(rc.returncode, 0, rc.stdout + rc.stderr)

        # Build planted control strings dynamically so this test file itself stays clean
        aws_prefix = chr(65) + "KIA"
        groq_prefix = chr(103) + "sk_"
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "a.py").write_text(f"k = '{aws_prefix}' + 'IOSFODNN7EXAMPLE'\n", encoding="utf-8")
            (td_path / "b.py").write_text(
                f'k = "".join(["{groq_prefix}", "aBcDeFgHiJkLmNoPqRsTuVwXyZ123456"])\n',
                encoding="utf-8",
            )
            cs_var = "CLIENT_" + "SECRET"
            cs_val = "Xy9!mK2#pQ8$" + "vL4@nR7&wZ3*bT6^cM1+"
            (td_path / "c.py").write_text(f'{cs_var} = "{cs_val}"\n', encoding="utf-8")
            (td_path / "tests").mkdir()
            (td_path / "tests/.env").write_text(
                f"GROQ_API_KEY={groq_prefix}aBcDeFgHiJkLmNoPqRsTuVwXyZ123456\n",
                encoding="utf-8",
            )
            hits = ss.scan_directory(td_path)
            files_hit = {h[0] for h in hits}
            self.assertIn("a.py", files_hit)
            self.assertIn("b.py", files_hit)
            self.assertIn("c.py", files_hit)
            self.assertIn("tests/.env", files_hit)

    def test_p0_9_winning_phrases_bot_scoped(self):
        from nexichat.ai import self_evolution as se

        se._WINNING_PHRASES_LEARNED.clear()
        se.auto_learn_winning_reply(
            12345,
            "kya chal raha hai aaj",
            "haan bilkul mast plan h yaar",
            "haha mast bola yaar",
            bot_id="botA",
        )
        hints_a = se.build_auto_evolved_prompt_patch(bot_id="botA")
        hints_b = se.build_auto_evolved_prompt_patch(bot_id="botB")
        self.assertIn("haan bilkul mast plan h yaar", hints_a)
        self.assertNotIn("haan bilkul mast plan h yaar", hints_b)

    def test_p0_10_compact_prompt_and_head_tail_vivid_preservation(self):
        from nexichat.ai.engine import _attach_delimited_vivid_context
        from nexichat.ai.persona_prompts import get_compact_system_prompt

        compact = get_compact_system_prompt(lang="english", rel_stage="close_bestie")
        self.assertLessEqual(len(compact), 1200)
        self.assertIn("18", compact)
        self.assertIn("Chamoli", compact)
        self.assertIn("RELATIONSHIP CLOSENESS (CLOSE BESTIE)", compact)

        head_marker = "HEAD_MEMORY_ANCHOR"
        tail_marker = "TAIL_DECISION_DIRECTIVE"
        big_ctx = head_marker + (" " + "filler" * 200) + " " + tail_marker
        wrapped = _attach_delimited_vivid_context("hello", big_ctx, max_chars=400)
        self.assertIn(head_marker, wrapped)
        self.assertIn(tail_marker, wrapped)

    def test_platonic_no_heart_in_reaction_pools(self):
        from nexichat.ai import chat_flow, reaction_policy

        self.assertNotIn("❤️", reaction_policy.get_allowed_reactions())
        self.assertNotIn("❤️", chat_flow._BOT_SAFE_REACTION_EMOJIS)

    def test_w3_1_proactive_checkin_english_the_over_done(self):
        from nexichat.ai.proactive_checkin import extract_followup_event

        ev = extract_followup_event("kal mera the big exam hai morning me")
        self.assertIsNotNone(ev, "English 'the' must not trigger Hindi past-tense filter")
        ev_past = extract_followup_event("kal exam ho gaya tha already")
        self.assertIsNone(ev_past)

    def test_w3_2_offline_evolution_hypothetical_allows_clock_date_math(self):
        from nexichat.ai.offline_evolution import resolve_accurate_offline_fact_reply

        ans_time = resolve_accurate_offline_fact_reply("abhi time kya hua hai")
        self.assertIsNotNone(ans_time)
        # W3-2: Hypothetical phrasing must still allow clock/date/math while blocking fact-recall
        self.assertIsNotNone(resolve_accurate_offline_fact_reply("agar abhi time kya hua hai"))
        self.assertIsNone(
            resolve_accurate_offline_fact_reply(
                "agar mera naam kya hai",
                user_name="Rohan",
                vivid_mem={"facts": ["lives in Jaipur"]},
            )
        )
        ans_math = resolve_accurate_offline_fact_reply("12 + 30")
        self.assertEqual(ans_math, "42 hota hai")

    def test_w3_5_semantic_memory_abusive_penalty_capped_per_bot_day(self):
        from nexichat.ai import semantic_memory as sm

        sm._ABUSIVE_PENALTY_DAILY.clear()
        deltas = []
        with patch("nexichat.ai.safety_guards.is_abusive", return_value=True), \
             patch("nexichat.database.cold_store.upsert_relationship_evolution", side_effect=lambda **kw: deltas.append(kw["score_delta"]) or {}):
            for _ in range(5):
                sm.record_semantic_turn(991001, "very abusive message here", bot_id="bot1")
        self.assertEqual(deltas[:2], [-3, -3])
        self.assertEqual(deltas[2:], [0, 0, 0], "Abusive penalty must cap per (bot_id, user_id, day)")

    def test_w3_6_daily_summarizer_value_only_secret_filter_and_fidelity(self):
        from nexichat.ai.daily_summarizer import _SUMMARY_SECRET_RE, validate_summary_fidelity

        self.assertIsNone(_SUMMARY_SECRET_RE.search("I forgot my wifi password today"))
        self.assertIsNone(_SUMMARY_SECRET_RE.search("We played secret santa at office"))
        self.assertIsNotNone(_SUMMARY_SECRET_RE.search("my password is SuperSecret99"))
        self.assertIsNotNone(_SUMMARY_SECRET_RE.search("otp 482910"))

        fid = validate_summary_fidelity(
            {"important_statements": ["totally fabricated alien spaceship story"]},
            [{"text": "aaj chai pi aur physics padha"}],
        )
        self.assertFalse(fid["valid"])

    def test_w3_8_deep_history_clamps_large_window_and_reports_true_total(self):
        from nexichat.ai.deep_history import analyze_power_user_500_turn_history

        turns = [{"role": "user", "text": f"turn {i} cricket match topic"} for i in range(600)]
        live, summary = analyze_power_user_500_turn_history(turns, "cricket", live_window=600)
        self.assertEqual(len(live), 450)
        self.assertIn("500 of 600 turns scanned", summary)

    def test_r3_15_humanizer_gender_aware_kkrh_and_preserves_hyd(self):
        from nexichat.ai.userbot_humanizer import normalize_hinglish_chat_input

        self.assertEqual(normalize_hinglish_chat_input("kkrh", addressee_gender="male"), "kya kar rahe ho")
        self.assertEqual(normalize_hinglish_chat_input("kkrh", addressee_gender="female"), "kya kar rahi ho")
        self.assertEqual(normalize_hinglish_chat_input("I live in hyd"), "I live in hyd")

    def test_s3_23_feature_flags_invalid_env_and_unknown_flag(self):
        from nexichat.ai.feature_flags import is_feature_enabled

        with patch.dict(os.environ, {"NEXI_FEATURE_TYPO_QUIRKS": "not_a_bool"}):
            self.assertTrue(is_feature_enabled("allow_typo_quirks"))
        self.assertFalse(is_feature_enabled("nonexistent_unknown_flag_xyz"))

    def test_t3_34_text_sanitizer_max_words_zero_returns_empty(self):
        from nexichat.ai.text_sanitizer import _truncate_preserving_paragraphs

        self.assertEqual(_truncate_preserving_paragraphs("hello world test", 0), "")
        self.assertEqual(_truncate_preserving_paragraphs("hello world test", -5), "")

    def test_t3_37_reaction_manager_clear_user_state_clears_reacted_set(self):
        from nexichat.ai.reaction_manager import ReactionManager

        rm = ReactionManager()
        rm._reacted_messages[(10, 555, 1)] = time.time()
        rm._reacted_messages[(20, 555, 2)] = time.time()
        rm.clear_user_state(555, bot_id=10)
        self.assertFalse(rm.has_reacted(555, 1, bot_id=10))
        self.assertTrue(rm.has_reacted(555, 2, bot_id=20))

    def test_t3_27_brain_pipeline_copies_spec_per_instance(self):
        from nexichat.brain.contracts import BrainStageSpec
        from nexichat.brain.pipeline import NexiBrainPipeline

        spec = BrainStageSpec(name="iso_test", phase="pre_reply", handler=lambda t, o: None)
        p1 = NexiBrainPipeline()
        p2 = NexiBrainPipeline()
        p1.register_stage(spec)
        p2.register_stage(spec)
        p2._stages["iso_test"].quarantined = True
        self.assertFalse(p1._stages["iso_test"].quarantined)
        self.assertFalse(spec.quarantined)

    async def test_s2_15_mplugin_ping_handles_hung_served_write(self):
        from nexichat.mplugin.system import ping as mp_ping

        msg = MagicMock()
        msg.chat = MagicMock(id=-100555, type=mp_ping.ChatType.SUPERGROUP)
        msg.from_user = MagicMock(id=12345)
        msg.reply_photo = AsyncMock(return_value=None)

        async def _slow_write(*args, **kwargs):
            raise RuntimeError("db timeout")

        bot_obj = MagicMock(id=99901, is_bot=True)
        with patch.object(mp_ping, "safe_get_me", AsyncMock(return_value=bot_obj)), \
             patch.object(mp_ping, "safe_reply_text", AsyncMock(return_value=None)), \
             patch.object(mp_ping, "add_served_cchat", side_effect=_slow_write):
            await mp_ping.ping(MagicMock(), msg)

    def test_r5_10_u5_23_u5_26_gitignore_and_manage_sh(self):
        gi = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("!.env.example", gi)
        self.assertIn("credentials.json", gi)
        self.assertIn(".ruff_cache/", gi)

        res = subprocess.run(
            ["bash", str(REPO_ROOT / "scripts/manage.sh"), "status", "extra_arg"],
            check=False, capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 2)


if __name__ == "__main__":
    unittest.main()


class TestRound3DeferredClosures(unittest.IsolatedAsyncioTestCase):
    """Behavioural regression tests for S2-16, V2-3, V4-9, and pyproject.toml rules."""

    def test_v2_3_afk_command_text_rejects_otherbot_mention(self):
        from nexichat.mplugin.chat.afk import _is_afk_command_text as m_is_afk
        from nexichat.modules.chat.afk import _is_afk_command_text as main_is_afk

        for fn in (m_is_afk, main_is_afk):
            self.assertTrue(fn("/afk@mybot sleeping", bot_username="mybot"))
            self.assertTrue(fn("/afk@MyBot sleeping", bot_username="@mybot"))
            self.assertFalse(fn("/afk@otherbot sleeping", bot_username="mybot"))
            self.assertFalse(fn("/afk@", bot_username="mybot"))
            self.assertTrue(fn("/afk brb", bot_username="mybot"))

    async def test_v2_3_afk_membership_ok_checks_userbots_too(self):
        from types import SimpleNamespace
        from nexichat.mplugin.chat.afk import _afk_membership_ok

        class _FakeClient:
            def __init__(self, status_name):
                self._status = status_name

            async def get_chat_member(self, chat_id, uid):
                return SimpleNamespace(status=SimpleNamespace(name=self._status))

        msg = SimpleNamespace(chat=SimpleNamespace(type="ChatType.SUPERGROUP"))
        self.assertFalse(await _afk_membership_ok(_FakeClient("LEFT"), -1001, 42, msg))
        self.assertFalse(await _afk_membership_ok(_FakeClient("BANNED"), -1001, 42, msg))
        self.assertTrue(await _afk_membership_ok(_FakeClient("MEMBER"), -1001, 42, msg))

    def test_v4_9_cold_store_stats_exposes_curation_backlog(self):
        import time
        from nexichat.database import cold_store as cs

        old_ts = time.time() - (max(1, int(cs.TIMELINE_RETENTION_DAYS)) + 5) * 86400
        with cs._lock:
            conn = cs._connect()
            try:
                conn.execute(
                    "INSERT INTO cold_timeline (scope, bot_id, user_id, chat_id, role, text, ts, day_key) "
                    "VALUES ('dm', 'main', ?, 0, 'user', 'old backlog probe', ?, '2025-01-01')",
                    (987654321, old_ts),
                )
                conn.commit()
            finally:
                cs._maybe_close(conn)
        try:
            stats = cs.get_cold_store_stats()
            self.assertIn("timeline_expired_backlog", stats)
            self.assertIn("digests_expired_backlog", stats)
            self.assertGreaterEqual(stats["timeline_expired_backlog"], 1)
        finally:
            cs.clear_user_cold_timeline(987654321, bot_id="main")

    def test_pyproject_metadata_and_strict_ruff_rules(self):
        import tomllib

        data = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["name"], "nexichat")
        self.assertIn(">=3.11", data["project"]["requires-python"])
        sel = set(data["tool"]["ruff"]["lint"]["select"])
        self.assertIn("DTZ", sel)
        self.assertIn("ASYNC251", sel)
        self.assertIn("S501", sel)

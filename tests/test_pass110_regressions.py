"""Pass 110 behavioural regression suite (REG-110-1..3, T1-T5, S4-4, 1.2/1.3)."""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import tests.mock_helper  # noqa: F401  # installs hermetic socket guard & stubs

_REPO_ROOT = Path(__file__).resolve().parents[1]


class TestPass110Regressions(unittest.IsolatedAsyncioTestCase):
    """Live-caller behavioural tests for Pass 110 fixes."""

    # ------------------------------------------------------------------
    # REG-110-1: chunk_natural_reply preserves all words without tail drop
    # ------------------------------------------------------------------
    def test_reg_110_1_chunker_preserves_full_text_without_truncation(self):
        from nexichat.ai.reply_chunker import chunk_natural_reply

        long_text = " ".join(f"token{i}" for i in range(60))
        chunks = chunk_natural_reply(long_text, max_chunks=2, max_chunk_chars=200)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertEqual(" ".join(chunks).split(), long_text.split())
        for ch in chunks:
            self.assertLessEqual(len(ch), 200)

    # ------------------------------------------------------------------
    # REG-110-2 & T4-8: async DB cache-miss merges existing record & preserves untouched fields
    # ------------------------------------------------------------------
    def test_reg_110_2_and_t4_8_user_graph_async_cache_miss_preserves_existing_state(self):
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore

        existing_doc = {
            "user_id": 4242,
            "name": "Aarav",
            "trust_score": 55,
            "rel_stage": "friendly",
            "family_graph": {"sister": "Ananya"},
            "seen_groups": ["StudyGroup"],
            "dm_summary": "preparing for exams",
            "distilled_facts": ["lives in Pune"],
            "updated_at": time.time() - 100,
        }
        async_coll = MagicMock()
        async_coll.find_one = AsyncMock(return_value=dict(existing_doc))
        async_coll.update_one = AsyncMock(return_value=True)
        async_db = {"user_graph": async_coll}

        store = UnifiedUserGraphStore()
        rec = store.upsert_user(
            4242,
            trust_delta=5,
            family_updates={"brother": "Kabir"},
            new_facts=["likes chess"],
            mongo_db=async_db,
        )
        self.assertEqual(rec.trust_score, 60)
        self.assertEqual(rec.family_graph.get("sister"), "Ananya")
        self.assertEqual(rec.family_graph.get("brother"), "Kabir")
        self.assertIn("lives in Pune", rec.distilled_facts)
        self.assertIn("likes chess", rec.distilled_facts)
        self.assertEqual(rec.dm_summary, "preparing for exams")

        set_doc = async_coll.update_one.call_args[0][1]["$set"]
        self.assertEqual(set_doc["trust_score"], 60)
        self.assertNotIn("dm_summary", set_doc)

        # T4-8: explicit empty list clears distilled_facts
        rec2 = store.upsert_user(4242, new_facts=[], mongo_db=async_db)
        self.assertEqual(rec2.distilled_facts, [])

    # ------------------------------------------------------------------
    # REG-110-3: Telegram DB master index spill buffer preserves evicted pointers
    # ------------------------------------------------------------------
    def test_reg_110_3_master_index_eviction_preserves_spill_pointers(self):
        from nexichat.database import telegram_db as tdb

        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_evicted = dict(tdb._MASTER_INDEX_EVICTED_USERS)
        try:
            tdb._MASTER_INDEX_CACHE.clear()
            tdb._MASTER_INDEX_EVICTED_USERS.clear()
            tdb._MASTER_INDEX_CACHE["v"] = 5
            tdb._MASTER_INDEX_CACHE["users"] = {
                str(i): {"peer": "-1001", "msg_ids": [i], "ts": 1000 + i}
                for i in range(1, 2005)
            }
            rendered = tdb.format_master_index_block(tdb._MASTER_INDEX_CACHE)
            self.assertIn("#MASTER_INDEX", rendered)
            self.assertGreater(len(tdb._MASTER_INDEX_EVICTED_USERS), 0)
        finally:
            tdb._MASTER_INDEX_CACHE.clear()
            tdb._MASTER_INDEX_CACHE.update(orig_cache)
            tdb._MASTER_INDEX_EVICTED_USERS.clear()
            tdb._MASTER_INDEX_EVICTED_USERS.update(orig_evicted)

    # ------------------------------------------------------------------
    # T4-1 & T4-2: pending_message_store multi-round fair-share & synthetic IDs
    # ------------------------------------------------------------------
    def test_t4_1_and_t4_2_pending_store_fair_share_redistribution(self):
        from nexichat.database import cold_store
        from nexichat.database.pending_message_store import pending_message_store as pms

        with tempfile.TemporaryDirectory() as td:
            orig_path = cold_store._db_path_override
            try:
                if cold_store._disk_conn is not None:
                    cold_store._disk_conn.close()
                    cold_store._disk_conn = None
                cold_store._db_path_override = os.path.join(td, "cold_t42.db")
                now = time.time()
                for i in range(1, 81):
                    self.assertTrue(
                        pms.enqueue(conv_key="heavy", bot_id=1, chat_id=100, message_id=i, text=f"h{i}", ts=now + i * 0.001)
                    )
                for c in range(10):
                    self.assertTrue(
                        pms.enqueue(conv_key=f"small_{c}", bot_id=1, chat_id=200 + c, message_id=1, text="s", ts=now)
                    )
                rec = pms.recover_unprocessed_batches(limit=50)
                total = sum(len(v) for v in rec.values())
                self.assertEqual(total, 50)
                for c in range(10):
                    self.assertEqual(len(rec.get(f"small_{c}", [])), 1)
                self.assertEqual(len(rec.get("heavy", [])), 40)
            finally:
                if cold_store._disk_conn is not None:
                    cold_store._disk_conn.close()
                    cold_store._disk_conn = None
                cold_store._db_path_override = orig_path

    # ------------------------------------------------------------------
    # T4-6: BoundedDict pop/copy/update respects max_size and clears metadata
    # ------------------------------------------------------------------
    def test_t4_6_bounded_dict_maxsize_and_pop_cleanup(self):
        from nexichat.utils.cache_utils import BoundedDict

        bd = BoundedDict(max_size=2)
        bd["a"] = 1
        bd["b"] = 2
        bd.update({"c": 3, "d": 4})
        self.assertLessEqual(len(bd), 2)
        self.assertIsNotNone(bd.pop("d", None))
        self.assertNotIn("d", bd)

    # ------------------------------------------------------------------
    # T4-17 & T4-19: strict boolean parsing ("false" -> False, never True)
    # ------------------------------------------------------------------
    def test_t4_17_and_t4_19_boolean_parsing_rejects_string_false(self):
        from nexichat.utils.env_bool import is_env_true, parse_stored_bool

        self.assertFalse(parse_stored_bool("false", default=True))
        self.assertFalse(parse_stored_bool("0", default=True))
        self.assertFalse(parse_stored_bool("off", default=True))
        self.assertTrue(parse_stored_bool("true", default=False))
        self.assertTrue(parse_stored_bool(1, default=False))
        with patch.dict(os.environ, {"NEXI_TEST_BOOL_FLAG": "false"}):
            self.assertFalse(is_env_true("NEXI_TEST_BOOL_FLAG", default=True))

    # ------------------------------------------------------------------
    # T4-18 & T4-26: future-timestamp clamping prevents pruning valid rows
    # ------------------------------------------------------------------
    def test_t4_18_and_t4_26_future_ts_does_not_prune_recent_rows(self):
        from nexichat.database import cold_store
        from nexichat.database.annotation_store import annotation_store

        with tempfile.TemporaryDirectory() as td:
            orig_path = cold_store._db_path_override
            try:
                if cold_store._disk_conn is not None:
                    cold_store._disk_conn.close()
                    cold_store._disk_conn = None
                cold_store._db_path_override = os.path.join(td, "cold_t418.db")
                now = time.time()
                annotation_store.save_turn_analysis(
                    user_id=101, chat_id=101, analysis={"intent": "chat", "mood": "neutral"}, ts=now
                )
                annotation_store.save_turn_analysis(
                    user_id=101, chat_id=101, analysis={"intent": "chat", "mood": "neutral"}, ts=now + 30 * 86400
                )
                rows = annotation_store.get_recent_user_annotations(user_id=101, limit=10)
                self.assertEqual(len(rows), 2)

                # T4-26: same text with distinct positive source_msg_id is not dropped
                cold_store.append_cold_timeline_turn(
                    scope="dm", user_id=202, bot_id="0", role="user", text="haan", ts=now, source_msg_id=1001
                )
                cold_store.append_cold_timeline_turn(
                    scope="dm", user_id=202, bot_id="0", role="user", text="haan", ts=now + 1.0, source_msg_id=1002
                )
                tl = cold_store.query_cold_timeline(scope="dm", user_id=202, bot_id="0", limit=10)
                self.assertEqual(len(tl), 2)
            finally:
                if cold_store._disk_conn is not None:
                    cold_store._disk_conn.close()
                    cold_store._disk_conn = None
                cold_store._db_path_override = orig_path

    # ------------------------------------------------------------------
    # T3-1, 1.2.1, 1.3.1: Crisis helplines + persona 18 + /flirt removed
    # ------------------------------------------------------------------
    def test_t3_1_and_persona_lock_crisis_helplines_and_no_flirt(self):
        from nexichat.ai import persona_prompts, safety_guards
        from nexichat.modules.chat import games as mod_games
        from nexichat.mplugin.chat import games as mplug_games

        self.assertEqual(persona_prompts.PERSONA_AGE, 18)
        self.assertEqual(persona_prompts.PERSONA_CITY, "Chamoli")
        self.assertFalse(hasattr(mod_games, "flirt_command"))
        self.assertFalse(hasattr(mplug_games, "flirt_command"))

        self.assertTrue(safety_guards.detect_self_harm_crisis("I want to kill myself"))
        self.assertTrue(safety_guards.detect_self_harm_crisis("jeene ka man nahi hai"))
        self.assertFalse(safety_guards.detect_self_harm_crisis("aaj exam acha gaya"))

        reply = safety_guards.get_crisis_support_reply("hinglish")
        self.assertIn("14416", reply)
        self.assertNotIn("1800-599-0019", reply)
        self.assertIn("9999 666 555", reply)
        self.assertIn("112", reply)

    # ------------------------------------------------------------------
    # T3-2, T3-7, T3-8, T3-11, T3-12, T3-13, T3-36: AI realism & negation guards
    # ------------------------------------------------------------------
    def test_t3_ai_negation_temporal_and_voice_guards(self):
        from nexichat.ai import (
            engine,
            epistemic_temporal_v4 as etv4,
            question_checklist as qc,
            semantic_memory as sm,
            social_intelligence_v4 as si4,
            voice_policy,
        )

        # T3-2: "cold drink" must NOT trigger fever/medicine advice
        cd_reply = engine._generate_smart_offline_reply("cold drink pi raha hu", "Rohan")
        self.assertNotIn("dawai", (cd_reply or "").lower())
        self.assertNotIn("garam pani", (cd_reply or "").lower())

        # T3-7: negated food preference not stored as favorite
        facts = qc.extract_important_memory_facts("momos bilkul pasand nahi hai mujhe")
        self.assertFalse(any("momos" in f.lower() and "favorite" in f.lower() for f in facts))

        # T3-8: negated mood does not trigger sad
        self.assertNotEqual(sm.detect_user_mood("I am not sad at all"), "sad")

        # T3-11: kal past vs future disambiguation + aaj kal exclusion
        anchor = 1798000000.0
        past_kal = etv4.resolve_temporal_reference("kal main market gaya tha", anchor_ts=anchor)
        fut_kal = etv4.resolve_temporal_reference("kal exam hoga mera", anchor_ts=anchor)
        self.assertEqual(past_kal["offset_days"], -1)
        self.assertEqual(fut_kal["offset_days"], 1)
        self.assertFalse(etv4.resolve_temporal_reference("aaj kal garmi hai", anchor_ts=anchor)["resolved"])

        # T3-12: Focus manager expires after 24h using persisted timestamp
        fm = etv4.ConversationFocusManager()
        fm.set_focus(77711, "Optics", now_ts=1000.0)
        with patch.object(etv4.time, "time", return_value=1000.0 + 90000.0):
            self.assertIsNone(fm.get_focus(77711))

        # T3-13: concise mode trims verbose output
        trimmed = si4.apply_formatting_preferences("One. Two. Three. Four.", format_pref="concise")
        self.assertLess(len(trimmed), len("One. Two. Three. Four."))

        # T3-36: negated voice request returns False, positive voice request returns True
        self.assertFalse(voice_policy.wants_explicit_voice_reply("voice mat bhejo yaar text karo"))
        self.assertTrue(voice_policy.wants_explicit_voice_reply("apni aawaz me voice note bhejo"))

    # ------------------------------------------------------------------
    # T3-28: Vector index enforces bot_id isolation on QA retrieval
    # ------------------------------------------------------------------
    def test_t3_28_vector_index_isolates_by_bot_id(self):
        from nexichat.brain.memory.vector_index import SemanticVectorIndex

        vi = SemanticVectorIndex()
        vi.learn_qa_pair(
            9911,
            "secret alpha project phoenix code",
            "phoenix secret answer",
            bot_id=111,
        )
        hit_b = vi.retrieve_best_offline_reply(
            9911,
            "secret alpha project phoenix code",
            bot_id=222,
        )
        self.assertIsNone(hit_b)

    # ------------------------------------------------------------------
    # T1-10: Watchdog single-flight & per-pillar enable checks in 12-pillar cycle
    # ------------------------------------------------------------------
    def test_t1_10_watchdog_single_flight_and_per_pillar_checks(self):
        from nexichat.healing import auto_evolution_hub as hub
        from nexichat.healing import db_evolution

        wd_src = (_REPO_ROOT / "nexichat/healing/watchdog.py").read_text(encoding="utf-8")
        self.assertIn("_heavy_thread_running", wd_src)
        with patch.object(db_evolution, "is_db_auto_evolve_enabled", return_value=False):
            res = hub.run_full_12_pillar_cycle()
        self.assertEqual(res.get("db"), {"skipped": True})

    # ------------------------------------------------------------------
    # T1-36: WebApp HTML chat generation epoch token & timer cleanup
    # ------------------------------------------------------------------
    def test_t1_36_webapp_html_has_generation_epoch_and_timer_cancel(self):
        from nexichat.web import webapp_html

        html = webapp_html.WEBAPP_HTML
        self.assertIn("chatGeneration", html)
        self.assertIn("activeReplyTimers", html)
        self.assertIn("invalidatePendingReplyTimers", html)

    # ------------------------------------------------------------------
    # T1-37: API shield quota snapshot expires after TTL
    # ------------------------------------------------------------------
    def test_t1_37_api_shield_quota_snapshot_expires_after_ttl(self):
        from nexichat.healing import api_shield

        orig = dict(api_shield._LAST_LIVE_QUOTA_SNAPSHOT)
        try:
            api_shield._LAST_LIVE_QUOTA_SNAPSHOT.clear()
            api_shield._LAST_LIVE_QUOTA_SNAPSHOT.update(
                {"fetched_at": time.time() - 9999, "groq": {"remaining": 99999}}
            )
            pol = api_shield.get_cached_or_live_quota_policy_sync()
            self.assertIsInstance(pol, dict)
            # Expired snapshot must not be returned as fresh
            self.assertNotEqual(pol.get("groq", {}).get("remaining"), 99999)
        finally:
            api_shield._LAST_LIVE_QUOTA_SNAPSHOT.clear()
            api_shield._LAST_LIVE_QUOTA_SNAPSHOT.update(orig)

    # ------------------------------------------------------------------
    # T2-6: Clone security guard handles channel-linked posts (from_user=None)
    # ------------------------------------------------------------------
    def test_t2_6_clone_security_handles_channel_linked_posts(self):
        from nexichat.mplugin.admin import security as clone_sec

        src = (_REPO_ROOT / "nexichat/mplugin/admin/security.py").read_text(encoding="utf-8")
        self.assertIn("sender_chat", src)
        self.assertTrue(callable(getattr(clone_sec, "auto_security_guard", None)))

    # ------------------------------------------------------------------
    # T4-7: set_chatbot_mode returns False when DB persistence fails
    # ------------------------------------------------------------------
    async def test_t4_7_set_chatbot_mode_returns_false_on_db_failure(self):
        from nexichat.database import chatbot as cb

        fake_coll = MagicMock()
        fake_coll.update_one = AsyncMock(side_effect=RuntimeError("db down"))
        with patch.object(cb, "chatbot_status_db", fake_coll):
            ok = await cb.set_chatbot_mode("database")
        self.assertFalse(ok)

    # ------------------------------------------------------------------
    # T5-6: Hermetic socket guard blocks external egress fast
    # ------------------------------------------------------------------
    def test_t5_6_hermetic_socket_guard_blocks_external_connect_fast(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            with self.assertRaises((OSError, RuntimeError)):
                s.connect(("93.184.216.34", 80))
        finally:
            s.close()

    # ------------------------------------------------------------------
    # T5-8: pyproject.toml has zero E701/E702 per-file exemptions
    # ------------------------------------------------------------------
    def test_t5_8_pyproject_has_no_e701_e702_exemptions(self):
        pyproj = (_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertNotIn("E701", pyproj)
        self.assertNotIn("E702", pyproj)




    def test_t1_1_watchdog_in_memory_detects_without_creating_client_col(self):
        import nexichat
        from nexichat.healing.watchdog import heal_mongodb_connection

        mem_db = nexichat.InMemoryDatabase()
        orig_mdb = nexichat.mongodb
        try:
            nexichat.mongodb = mem_db
            res = asyncio.run(heal_mongodb_connection())
            self.assertEqual(res.get("mode"), "in_memory")
            self.assertFalse(res.get("online"))
            self.assertNotIn("client", getattr(mem_db, "_cols", {}))
        finally:
            nexichat.mongodb = orig_mdb

    def test_t1_4_and_t1_45_nightly_distiller_cas_and_cursor_rotation(self):
        from nexichat.healing.nightly_quota_distiller import NightlyQuotaDistiller

        class _FakeCursor(list):
            def limit(self, n):
                return self[:n]

        class _FakeCol:
            def __init__(self, docs, mutate_on_update=False):
                self._docs = docs
                self.mutate_on_update = mutate_on_update
                self.updates = []

            def find(self, filt=None):
                return _FakeCursor(list(self._docs))

            def update_one(self, filt, upd):
                if self.mutate_on_update:
                    # Simulate concurrent append: filter on original messages fails to match
                    return SimpleNamespace(matched_count=0, modified_count=0)
                self.updates.append((filt, upd))
                return SimpleNamespace(matched_count=1, modified_count=1)

        class _FakeDB:
            def __init__(self, col):
                self._col = col

            def list_collection_names(self):
                return ["dm_chat_history"]

            def __getitem__(self, name):
                return self._col

        msgs = [{"text": f"msg {i} important exam detail"} for i in range(25)]
        col_race = _FakeCol([{"_id": 1, "user_id": 1, "messages": msgs}], mutate_on_update=True)
        d = NightlyQuotaDistiller(max_users_per_run=1, keep_recent_raw=10, pace_sleep_s=0.0)
        res = asyncio.run(d.run_cycle(window_name="w1", mongo_db=_FakeDB(col_race)))
        self.assertEqual(res.get("junk_deleted", 0), 0)
        self.assertEqual(len(col_race.updates), 0)

        # Empty DB must not stamp completed_keys (T1-45)
        col_empty = _FakeCol([])
        d2 = NightlyQuotaDistiller(max_users_per_run=2, keep_recent_raw=10, pace_sleep_s=0.0)
        asyncio.run(d2.run_cycle(window_name="empty_w", mongo_db=_FakeDB(col_empty)))
        self.assertEqual(len(d2._completed_keys), 0)

    def test_t1_13_and_t2_15_broadcast_leading_only_flag_parser(self):
        from nexichat.modules.admin.broadcast import _parse_broadcast_flags as mod_parse
        from nexichat.mplugin.admin.broadcast import _parse_broadcast_flags as mp_parse

        for parse_fn in (mod_parse, mp_parse):
            flags, text = parse_fn("-user hello -pin world")
            self.assertTrue(flags["-user"])
            self.assertFalse(flags["-pin"])
            self.assertEqual(text, "hello -pin world")

            flags2, text2 = parse_fn("-- -pin literal")
            self.assertFalse(flags2["-pin"])
            self.assertEqual(text2, "-pin literal")

    def test_t1_15_bare_domain_link_regex_ignores_filenames_and_versions(self):
        from nexichat.modules.admin.security import LINK_REGEX as mod_re
        from nexichat.mplugin.admin.security import LINK_REGEX as mp_re

        for rx in (mod_re, mp_re):
            self.assertTrue(rx.search("join discord.gg/abc now"))
            self.assertTrue(rx.search("visit example.com/promo"))
            self.assertFalse(rx.search("check notes.txt please"))
            self.assertFalse(rx.search("python 3.11 is fast"))

    def test_t1_19_t1_20_t2_11_welcome_rate_bucket_eviction_and_cap(self):
        from nexichat.modules.chat.welcome import (
            _WELCOME_RATE_BUCKETS,
            _WELCOME_RATE_MAX_PER_WINDOW,
            _allow_welcome_send,
        )

        _WELCOME_RATE_BUCKETS.clear()
        for cid in range(1, 1005):
            _WELCOME_RATE_BUCKETS[cid] = [float(cid)]
        # Eviction must preserve recent buckets instead of wiping all
        self.assertTrue(_allow_welcome_send(99999, now=2000.0))
        self.assertGreater(len(_WELCOME_RATE_BUCKETS), 800)
        # Per-chat cap enforced
        _WELCOME_RATE_BUCKETS.clear()
        for _ in range(_WELCOME_RATE_MAX_PER_WINDOW):
            self.assertTrue(_allow_welcome_send(777, now=100.0))
        self.assertFalse(_allow_welcome_send(777, now=101.0))

    def test_t1_29_fatal_clone_error_ignores_arbitrary_substring(self):
        from nexichat.modules.clones.clone import _is_fatal_clone_error

        self.assertFalse(_is_fatal_clone_error(RuntimeError("user sent AUTH_KEY_UNREGISTERED in chat text")))
        self.assertTrue(_is_fatal_clone_error(RuntimeError("[401 AUTH_KEY_UNREGISTERED] session invalid")))

    def test_t1_30_modules_star_import_clean(self):
        import nexichat.modules as mods

        self.assertIn("ALL_MODULES", mods.__all__)
        for name in mods.__all__:
            self.assertTrue(hasattr(mods, name))
            self.assertNotIn(".", name)

    def test_t1_39_t2_2_t2_13_userbot_shield_sha256_pause_and_flood_decay(self):
        from nexichat.healing.userbot_shield import UserbotSafetyShield

        sh = UserbotSafetyShield()
        prefix = "a" * 130
        sh.mark_bot_sent(501, 9001, prefix + " one", now=100.0)
        self.assertFalse(sh.was_bot_sent(501, 9001, prefix + " two", now=105.0))
        self.assertTrue(sh.was_bot_sent(501, 9001, prefix + " one", now=105.0))

        # Generic word "spam" must not trigger PeerFlood pause (T1-39)
        ev = sh.record_safety_event(501, "user asked about spam filter", now=200.0)
        self.assertFalse(ev["paused"])
        ev2 = sh.record_safety_event(501, "PEER_FLOOD", now=200.0)
        self.assertTrue(ev2["paused"])

        # FloodWait count decays over calm windows (T2-13)
        sh.resume_clone(501)
        sh.record_flood_wait(501, 10, now=1000.0)
        self.assertEqual(sh.get_flood_wait_count(501, now=1050.0), 1)
        self.assertEqual(sh.get_flood_wait_count(501, now=5000.0), 0)

    def test_t1_43_and_t2_10_security_evolution_auto_off_and_calm_relax(self):
        from nexichat.healing import security_evolution as se

        orig = se.is_security_auto_evolve_enabled()
        try:
            se.set_security_auto_evolve_enabled(False)
            before = se.get_security_evolution_stats()["threats_blocked"]
            se.learn_security_threat("scam", "visit evil-scam.xyz now")
            after = se.get_security_evolution_stats()["threats_blocked"]
            self.assertEqual(before, after)

            se.set_security_auto_evolve_enabled(True)
            se._STATE["strike_threshold"] = 2
            se._STATE["last_threat_ts"] = 1000.0
            self.assertEqual(se.get_security_strike_threshold(now=2000.0), 3)
        finally:
            se.set_security_auto_evolve_enabled(orig)

    def test_t1_48_persona_evolution_no_mutation_when_auto_off(self):
        from nexichat.healing import persona_evolution as pe

        orig = pe.is_persona_auto_evolve_enabled()
        try:
            pe.set_persona_auto_evolve_enabled(False)
            before = pe._STATE["total_evaluated"]
            pe.record_reply_quality_signal("hi", "hello there", repeated=True)
            self.assertEqual(pe._STATE["total_evaluated"], before)
        finally:
            pe.set_persona_auto_evolve_enabled(orig)

    def test_t2_9_crypto_vault_explicit_secret_no_legacy_env_fallback(self):
        import os
        from nexichat.utils.crypto_vault import decrypt_bytes, encrypt_bytes

        old_leg = os.environ.get("TG_DB_HMAC_KEY_LEGACY")
        try:
            os.environ["TG_DB_HMAC_KEY_LEGACY"] = "legacy-secret-123456"
            blob = encrypt_bytes(b"topsecret", secret="legacy-secret-123456")
            with self.assertRaises(ValueError):
                decrypt_bytes(blob, secret="wrong-explicit-secret")
        finally:
            if old_leg is None:
                os.environ.pop("TG_DB_HMAC_KEY_LEGACY", None)
            else:
                os.environ["TG_DB_HMAC_KEY_LEGACY"] = old_leg

    def test_t2_12_clone_brain_scoped_cooldown_does_not_silence_other_chats(self):
        from nexichat.healing.clone_brain import CloneFleetBrain

        cb = CloneFleetBrain()
        cb.trigger_cooldown(888, "bot", seconds=120.0, reason="error_streak", scope="chat:111", now_ts=1000.0)
        self.assertTrue(cb.is_in_cooldown(888, "bot", scope="chat:111", now_ts=1010.0)[0])
        self.assertFalse(cb.is_in_cooldown(888, "bot", scope="chat:222", now_ts=1010.0)[0])

    def test_t2_18_is_admins_blocks_non_owner_in_private_chat(self):
        from pyrogram.enums import ChatType
        from nexichat.modules.helpers import is_admins as mod_is_admins
        from nexichat.mplugin.helpers import is_admins as mp_is_admins

        for deco in (mod_is_admins, mp_is_admins):
            called = []

            @deco
            async def _h(c, m, _buf=called):
                _buf.append(True)

            msg = SimpleNamespace(
                from_user=SimpleNamespace(id=999999999),
                chat=SimpleNamespace(id=999999999, type=ChatType.PRIVATE),
                sender_chat=None,
            )
            asyncio.run(_h(SimpleNamespace(), msg))
            self.assertEqual(called, [])

    def test_t3_14_and_t3_18_close_friend_group_tone_and_dna_register(self):
        from nexichat.ai.self_evolution import _USER_DNA, format_user_dna_hint, learn_user_conversation_dna
        from nexichat.ai.social_intelligence_v4 import select_social_register

        reg_grp = select_social_register("close_friend", is_group=True)
        self.assertEqual(reg_grp.get("register"), "relaxed_warm")

        _USER_DNA.pop(777001, None)
        for txt in ("hello friend", "how are you doing", "let us study math"):
            learn_user_conversation_dna(777001, txt)
        dna_hint = format_user_dna_hint(777001)
        self.assertIn("neutral register", dna_hint)
        self.assertNotIn("polite 'aap'", dna_hint)

    def test_t4_15_t4_16_t4_23_t5_4_hygiene_and_secret_scan(self):
        repo_root = Path(__file__).resolve().parent.parent
        start_txt = (repo_root / "start").read_text()
        self.assertIn("|| true", start_txt)
        di_txt = (repo_root / ".dockerignore").read_text()
        self.assertIn("**/*.session*", di_txt)
        ms_txt = (repo_root / "scripts" / "manage.sh").read_text()
        self.assertIn("safe_check.py", ms_txt)
        self.assertIn("exit 2", ms_txt)
        # secret_scan exits 0 on repo and exits 2 on invalid path
        import subprocess
        import sys
        scanner = str(repo_root / "scripts" / "secret_scan.py")
        r0 = subprocess.run([sys.executable, scanner, str(repo_root)], check=False, capture_output=True, text=True, timeout=30)
        self.assertEqual(r0.returncode, 0, r0.stdout + r0.stderr)
        r2 = subprocess.run([sys.executable, scanner, str(repo_root / "nonexistent_dir_xyz")], check=False, capture_output=True, text=True, timeout=30)
        self.assertEqual(r2.returncode, 2)




    def test_t1_18_sentinel_caring_followup_cooldown_and_idempotency(self):
        from unittest.mock import AsyncMock, patch
        from nexichat.modules.admin import sentinel as sent_mod

        sent_mod._CARE_PING_IDEMPOTENCY.clear()
        sent_mod._last_care_ping_time = 0.0
        sent_mod._last_care_attempt_time = 0.0
        fake_cli = SimpleNamespace(is_connected=True)
        with patch("nexichat.database.chatbot.find_caring_followup_candidates", AsyncMock(return_value=[(4242, "hi take care", None)])),              patch("nexichat.modules.admin.sentinel.safe_send_message", AsyncMock(return_value=SimpleNamespace(id=1))),              patch("nexichat.database.chatbot.mark_caring_followup_sent", AsyncMock(side_effect=RuntimeError("db fail"))):
            c1 = asyncio.run(sent_mod.run_caring_followup_pass(fake_cli, now_ts=10000.0))
            c2 = asyncio.run(sent_mod.run_caring_followup_pass(fake_cli, now_ts=10060.0))
        self.assertEqual(c1, 1)
        # Second pass must NOT re-ping user 4242 even though mark-sent raised
        self.assertEqual(c2, 0)
        self.assertEqual(sent_mod._last_care_ping_time, 10000.0)
        self.assertEqual(sent_mod._last_care_attempt_time, 10060.0)

    def test_t1_31_callback_panel_opener_blocks_stranger_navigation(self):
        from unittest.mock import AsyncMock, patch
        from nexichat.modules.system import callback as cb_mod

        cb_mod.register_panel_opener(-100555, 77, 11111)
        query = SimpleNamespace(
            data="HELP",
            from_user=SimpleNamespace(id=22222),
            message=SimpleNamespace(id=77, chat=SimpleNamespace(id=-100555, type="supergroup"), reply_to_message=None),
        )
        with patch.object(cb_mod, "_safe_answer", AsyncMock()) as m_ans,              patch.object(cb_mod, "_safe_edit", AsyncMock()) as m_edit:
            asyncio.run(cb_mod.cb_handler(SimpleNamespace(), query))
        self.assertEqual(m_edit.await_count, 0)
        self.assertGreaterEqual(m_ans.await_count, 1)

    def test_t1_40_t1_44_t1_47_evolution_modules_scoping_and_hash_sigs(self):
        from nexichat.healing import broadcast_evolution as be
        from nexichat.healing import command_evolution as ce
        from nexichat.healing import userbot_evolution as ue

        be.record_broadcast_target_outcome(9001, ok=False, sender_id=101, now_ts=1000.0)
        self.assertIn((101, 9001), be._TARGET_HEALTH)

        ce.record_command_outcome("testcmd", ok=False, error="ValueError: sensitive token 12345")
        matched = [k for k in ce._STATE["error_patterns"] if k.startswith("testcmd:ValueError#")]
        self.assertTrue(matched)
        self.assertFalse(any("12345" in k for k in matched))

        self.assertIsInstance(ue.is_userbot_auto_evolve_enabled(), bool)

    def test_t1_51_unified_afk_command_recognizer(self):
        from nexichat.modules.chat.afk import _is_afk_command_text

        self.assertTrue(_is_afk_command_text("/afk going out"))
        self.assertTrue(_is_afk_command_text("/afk@AnshikaBot sleep", bot_username="AnshikaBot"))
        self.assertTrue(_is_afk_command_text("!afk busy"))
        self.assertTrue(_is_afk_command_text(".afk brb"))
        self.assertFalse(_is_afk_command_text("hello I am afk"))
        self.assertFalse(_is_afk_command_text("/afk@"))



    def test_mplugin_parity_callback_afk_ping_and_tts_bucket(self):
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.system import callback as mcb
        from nexichat.mplugin.chat import afk as mafk
        from nexichat.mplugin.system import ping as mping
        from nexichat.web import keepalive as ka

        # 1. mplugin callback panel opener blocks stranger in group
        mcb.register_panel_opener(-100777, 88, 10001)
        q = SimpleNamespace(
            data="HELP",
            from_user=SimpleNamespace(id=20002),
            message=SimpleNamespace(id=88, chat=SimpleNamespace(id=-100777, type="supergroup"), reply_to_message=None),
        )
        with patch.object(mcb, "safe_answer_callback", AsyncMock()) as m_ans, \
             patch.object(mcb, "_safe_edit", AsyncMock()) as m_edit:
            asyncio.run(mcb.cb_handler(SimpleNamespace(), q))
        self.assertEqual(m_edit.await_count, 0)
        self.assertGreaterEqual(m_ans.await_count, 1)

        # 2. mplugin afk unified command recognizer
        self.assertTrue(mafk._is_afk_command_text("/afk sleeping"))
        self.assertTrue(mafk._is_afk_command_text("!afk"))
        self.assertTrue(mafk._is_afk_command_text(".afk@mybot busy", bot_username="mybot"))
        self.assertFalse(mafk._is_afk_command_text("hello there"))

        # 3. mplugin ping cooldown drops immediate second ping from same non-owner user
        mping._PING_COOLDOWN.clear()
        fake_msg = SimpleNamespace(
            from_user=SimpleNamespace(id=44445555),
            chat=SimpleNamespace(id=-100999, type="supergroup"),
            reply_photo=AsyncMock(return_value=SimpleNamespace(edit_caption=AsyncMock())),
            reply_text=AsyncMock(),
        )
        fake_me = SimpleNamespace(id=777001, is_bot=True, username="clonebot")
        with patch.object(mping, "safe_get_me", AsyncMock(return_value=fake_me)), \
             patch.object(mping, "bot_sys_stats", AsyncMock(return_value=("1m", "Online", "10%", "10%"))), \
             patch.object(mping, "add_served_cchat", AsyncMock()):
            asyncio.run(mping.ping(SimpleNamespace(), fake_msg))
            asyncio.run(mping.ping(SimpleNamespace(), fake_msg))
        self.assertEqual(fake_msg.reply_photo.await_count, 1)

        # 4. keepalive TTS rate-limit bucket is isolated from chat bucket
        ka._chat_rate_limits.clear()
        fake_req = SimpleNamespace(remote_addr="127.0.0.1", headers={})
        lim_chat, k_chat = ka._check_chat_rate_limit(fake_req, 900900, limit=1, window_s=60.0)
        lim_tts, k_tts = ka._check_chat_rate_limit(fake_req, 900900, limit=1, window_s=60.0, bucket="tts")
        self.assertFalse(lim_chat)
        self.assertFalse(lim_tts)
        self.assertNotEqual(k_chat, k_tts)


if __name__ == "__main__":
    unittest.main()

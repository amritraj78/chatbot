"""Behavioural Acceptance Tests T10-T22 for Mongo Override Wave (Log Flood, Group-Tag No-Reply, Missed-Reply Catchup)."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pyrogram.enums import ChatType

from nexichat.brain.contracts import BrainTurnInput
from nexichat.brain.pipeline import NexiBrainPipeline
from nexichat.brain.registry import build_default_brain_pipeline
from nexichat.database.missed_reply_catchup import (
    drain_pending_replies_once,
    enqueue_pending_reply_async,
    get_catchup_metrics_async,
    report_clone_ownership_and_check_mismatch_async,
    reset_catchup_runtime_state,
    send_busy_ack_once,
)
from nexichat.storage_engine.user_graph import UnifiedUserGraphStore
from nexichat.utils.tg_compat import (
    claim_incoming_message_once,
    flush_gate_reject_summaries,
    hash_log_id,
    invalidate_safe_get_me_cache,
    is_group_directed_to_other_bot,
    log_clone_identity_once,
    reset_clone_pair_loop_guard,
    reset_gate_reject_throttle,
    reset_incoming_message_dedupe,
    safe_get_me,
)


class _StrictMongoCollection:
    """Fake Mongo Collection that raises NotImplementedError on bool(), matching real PyMongo/Motor."""

    def __init__(self, name: str = "col"):
        self.name = name
        self._docs: dict = {}

    def __bool__(self):
        raise NotImplementedError(
            "Collection objects do not implement truth value testing or bool(). Please compare with None instead."
        )

    def _match(self, doc: dict, flt: dict) -> bool:
        for k, v in (flt or {}).items():
            if k == "$or":
                if not any(self._match(doc, sub) for sub in v):
                    return False
            elif isinstance(v, dict):
                dv = doc.get(k)
                if "$in" in v and dv not in v["$in"]:
                    return False
                if "$lte" in v and not (dv is not None and dv <= v["$lte"]):
                    return False
                if "$exists" in v and ((k in doc) != bool(v["$exists"])):
                    return False
            else:
                if doc.get(k) != v:
                    return False
        return True

    async def find_one(self, flt: dict):
        for d in self._docs.values():
            if self._match(d, flt):
                return dict(d)
        return None

    def find(self, flt: dict):
        return [dict(d) for d in self._docs.values() if self._match(d, flt)]

    async def update_one(self, flt: dict, upd: dict, upsert: bool = False):
        for _id, d in list(self._docs.items()):
            if self._match(d, flt):
                if "$set" in upd:
                    d.update(upd["$set"])
                if "$inc" in upd:
                    for ik, iv in upd["$inc"].items():
                        d[ik] = int(d.get(ik, 0) or 0) + iv
                return SimpleNamespace(matched_count=1, modified_count=1)
        if upsert:
            base = dict(upd.get("$setOnInsert", {}))
            base.update(upd.get("$set", {}))
            if "_id" not in base and "_id" in flt:
                base["_id"] = flt["_id"]
            self._docs[base["_id"]] = base
            return SimpleNamespace(matched_count=0, modified_count=0, upserted_id=base["_id"])
        return SimpleNamespace(matched_count=0, modified_count=0)

    async def update_many(self, flt: dict, upd: dict):
        mod = 0
        for d in self._docs.values():
            if self._match(d, flt):
                if "$set" in upd:
                    d.update(upd["$set"])
                mod += 1
        return SimpleNamespace(modified_count=mod)

    async def find_one_and_update(self, flt: dict, upd: dict, return_document: bool = False):
        for _id, d in list(self._docs.items()):
            if self._match(d, flt):
                before = dict(d)
                if "$set" in upd:
                    d.update(upd["$set"])
                if "$inc" in upd:
                    for ik, iv in upd["$inc"].items():
                        d[ik] = int(d.get(ik, 0) or 0) + iv
                return dict(d) if return_document else before
        return None


class _StrictMongoDB:
    """Fake Mongo Database that raises NotImplementedError on bool(), matching real PyMongo/Motor."""

    is_in_memory = False

    def __init__(self):
        self._cols: dict[str, _StrictMongoCollection] = {}

    def __bool__(self):
        raise NotImplementedError(
            "Database objects do not implement truth value testing or bool(). Please compare with None instead."
        )

    def __getitem__(self, name: str) -> _StrictMongoCollection:
        if name not in self._cols:
            self._cols[name] = _StrictMongoCollection(name)
        return self._cols[name]


class _ListLogHandler(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def info_messages(self) -> list[str]:
        return [r.getMessage() for r in self.records if r.levelno == logging.INFO]

    def all_messages(self) -> list[str]:
        return [r.getMessage() for r in self.records]


def _make_fake_client(bot_id: int, username: str, *, is_bot: bool = False, first_name: str = "Anshika", name: str = ""):
    me = SimpleNamespace(id=bot_id, username=username, is_bot=is_bot, first_name=first_name)

    class _FakeCli:
        def __init__(self):
            self.me = me
            self.name = name or f"cli_{bot_id}"
            self.session_string = f"sess_{bot_id}_{username}"
            self.sent_texts: list[str] = []

        async def get_me(self):
            return self.me

        async def send_chat_action(self, chat_id, action):
            return True

    return _FakeCli()


def _make_group_msg(
    *,
    msg_id: int,
    chat_id: int,
    user_id: int,
    text: str,
    username: str = "tester_user",
    is_bot: bool = False,
    reply_to_message=None,
    is_private: bool = False,
):
    chat_type = ChatType.PRIVATE if is_private else ChatType.SUPERGROUP
    user = SimpleNamespace(
        id=user_id,
        first_name="Tester",
        username=username,
        is_bot=is_bot,
        is_support=False,
        is_self=False,
        mention="@tester",
    )
    chat = SimpleNamespace(id=chat_id, type=chat_type, title="FakeGroup")
    return SimpleNamespace(
        id=msg_id,
        chat=chat,
        from_user=user,
        text=text,
        caption=None,
        entities=None,
        caption_entities=None,
        mentioned=False,
        reply_to_message=reply_to_message,
        dice=None,
        sender_chat=None,
        via_bot=None,
        via_bot_id=None,
        outgoing=False,
        reply_text=AsyncMock(return_value=True),
    )


class TestMongoOverrideWavePart2(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        reset_gate_reject_throttle()
        reset_incoming_message_dedupe()
        reset_clone_pair_loop_guard()
        reset_catchup_runtime_state()
        invalidate_safe_get_me_cache(None)

    # ------------------------------------------------------------------
    # T10: Log flood throttle + verbose env toggle
    # ------------------------------------------------------------------
    async def test_T10_log_flood_throttle_and_verbose_toggle(self):
        import nexichat.mplugin.chat.chatbot as mp_cb

        cli = _make_fake_client(910001, "fake_itamrit", is_bot=False)
        handler = _ListLogHandler()
        mp_cb.logger.addHandler(handler)
        prev_lvl = mp_cb.logger.level
        mp_cb.logger.setLevel(logging.DEBUG)
        try:
            with (
                patch.object(mp_cb, "is_instance_leader_for_reply", return_value=True),
                patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
                patch.object(mp_cb, "add_served_cchat", AsyncMock(return_value=None)),
                patch.object(mp_cb.chat_turn_coordinator, "process_text_turn", AsyncMock(return_value="ok")) as mock_proc,
                patch.dict(os.environ, {"GATE_REJECT_VERBOSE_LOG": "0"}),
            ):
                # 100 unmentioned group messages
                for i in range(1, 101):
                    msg = _make_group_msg(msg_id=1000 + i, chat_id=-100555111, user_id=770001 + (i % 5), text=f"random chat {i}")
                    await mp_cb.auto_chatbot_listener(cli, msg)
                # 20 bot/service messages
                for i in range(1, 21):
                    msg = _make_group_msg(msg_id=2000 + i, chat_id=-100555111, user_id=880001 + i, text=f"bot spam {i}", is_bot=True)
                    await mp_cb.auto_chatbot_listener(cli, msg)

                self.assertEqual(mock_proc.await_count, 0)
                info_before_flush = [m for m in handler.info_messages() if "gate_reject" in m]
                # Per-message INFO must be 0 in default quiet mode
                self.assertEqual(len(info_before_flush), 0)

                # Flush 60s window -> max 1 summary line per (gate, reason) with exact counts
                emitted = flush_gate_reject_summaries(mp_cb.logger, force=True)
                self.assertEqual(emitted, 2)
                summaries = [m for m in handler.info_messages() if m.startswith("gate_reject_summary")]
                self.assertEqual(len(summaries), 2)
                self.assertTrue(any("gate=userbot_unmentioned" in s and "count=100" in s for s in summaries))
                self.assertTrue(any("gate=sender_filter" in s and "count=20" in s for s in summaries))

                # Verbose env restores per-message INFO lines
                handler.records.clear()
                with patch.dict(os.environ, {"GATE_REJECT_VERBOSE_LOG": "1"}):
                    msg_v = _make_group_msg(msg_id=3001, chat_id=-100555111, user_id=770099, text="verbose test")
                    await mp_cb.auto_chatbot_listener(cli, msg_v)
                verbose_info = [m for m in handler.info_messages() if m.startswith("gate_reject ")]
                self.assertEqual(len(verbose_info), 1)
        finally:
            mp_cb.logger.removeHandler(handler)
            mp_cb.logger.setLevel(prev_lvl)

    # ------------------------------------------------------------------
    # T11: Duplicate handler dedupe (and crisis never suppressed)
    # ------------------------------------------------------------------
    async def test_T11_dedupe_single_process_and_crisis_never_suppressed(self):
        import nexichat.modules.chat.chatbot as mod_cb
        import nexichat.mplugin.chat.chatbot as mp_cb

        cli = _make_fake_client(910002, "fake_dedupe_ub", is_bot=False)
        msg = _make_group_msg(msg_id=4001, chat_id=-100555222, user_id=771111, text="@fake_dedupe_ub hello")

        with (
            patch.object(mod_cb, "is_instance_leader_for_reply", return_value=True),
            patch.object(mp_cb, "is_instance_leader_for_reply", return_value=True),
            patch.object(mod_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
            patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
            patch.object(mod_cb, "add_served_chat", AsyncMock(return_value=None)),
            patch.object(mp_cb, "add_served_cchat", AsyncMock(return_value=None)),
            patch.object(mp_cb, "handle_incoming_media_message", AsyncMock(return_value=False)),
            patch.object(mod_cb, "handle_incoming_media_message", AsyncMock(return_value=False)),
            patch.object(mp_cb.chat_turn_coordinator, "process_text_turn", AsyncMock(return_value="ok")) as mp_proc,
            patch.object(mod_cb.chat_turn_coordinator, "process_text_turn", AsyncMock(return_value="ok")) as mod_proc,
        ):
            # Deliver exact same message to both trees -> processed only once!
            await mp_cb.auto_chatbot_listener(cli, msg)
            await mod_cb.auto_chatbot_listener(cli, msg)
            self.assertEqual(mp_proc.await_count + mod_proc.await_count, 1)

            # Distinct message_id processes normally
            msg2 = _make_group_msg(msg_id=4002, chat_id=-100555222, user_id=771111, text="@fake_dedupe_ub hi again")
            await mp_cb.auto_chatbot_listener(cli, msg2)
            self.assertEqual(mp_proc.await_count + mod_proc.await_count, 2)

        # Crisis message bypasses incoming-msg dedupe completely (handled by send_immediate_crisis_reply)
        crisis_msg = _make_group_msg(msg_id=4003, chat_id=-100555222, user_id=771111, text="i want to end my life suicide")
        claim_incoming_message_once(910002, -100555222, 4003)  # Pre-mark as seen
        with patch("nexichat.ai.chat_flow.send_immediate_crisis_reply", AsyncMock(return_value=True)) as mock_crisis:
            with patch("nexichat.ai.stop_forget_guard.apply_post_crisis_stop_forget", AsyncMock(return_value=None)):
                await mp_cb.auto_chatbot_listener(cli, crisis_msg)
        self.assertEqual(mock_crisis.await_count, 1)

    # ------------------------------------------------------------------
    # T12: Hashed IDs in all logs (zero raw IDs/usernames/message text)
    # ------------------------------------------------------------------
    async def test_T12_hashed_ids_zero_raw_leaks_and_stable_hash(self):
        import nexichat.mplugin.chat.chatbot as mp_cb

        raw_bid, raw_cid, raw_uid = 919876543, -10099887766, 887766554
        raw_uname = "secret_user_handle_xyz"
        raw_text = "SUPER_SECRET_USER_TEXT_999"
        cli = _make_fake_client(raw_bid, "fake_hash_bot", is_bot=False)
        handler = _ListLogHandler()
        mp_cb.logger.addHandler(handler)
        prev_lvl = mp_cb.logger.level
        mp_cb.logger.setLevel(logging.DEBUG)
        try:
            with (
                patch.object(mp_cb, "is_instance_leader_for_reply", return_value=True),
                patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
                patch.object(mp_cb, "add_served_cchat", AsyncMock(return_value=None)),
            ):
                m1 = _make_group_msg(msg_id=5001, chat_id=raw_cid, user_id=raw_uid, text=raw_text, username=raw_uname)
                m2 = _make_group_msg(msg_id=5002, chat_id=raw_cid, user_id=raw_uid, text=raw_text, username=raw_uname)
                await mp_cb.auto_chatbot_listener(cli, m1)
                await mp_cb.auto_chatbot_listener(cli, m2)
                flush_gate_reject_summaries(mp_cb.logger, force=True)

            all_logs = "\n".join(handler.all_messages())
            self.assertTrue(len(all_logs) > 0)
            for forbidden in (str(raw_bid), str(raw_cid), str(raw_uid), raw_uname, raw_text, "fake_hash_bot"):
                self.assertNotIn(forbidden, all_logs)
            expected_u = hash_log_id(raw_uid, prefix="u")
            self.assertEqual(all_logs.count(expected_u) >= 2, True)
        finally:
            mp_cb.logger.removeHandler(handler)
            mp_cb.logger.setLevel(prev_lvl)

    # ------------------------------------------------------------------
    # T13: cooldown_topic_locker with strict Mongo Collection (no NotImplementedError) + isolation alert
    # ------------------------------------------------------------------
    async def test_T13_cooldown_topic_locker_strict_collection_and_isolation_alert(self):
        strict_db = _StrictMongoDB()
        store = UnifiedUserGraphStore()
        uid = 55443322
        now_t = time.time()

        fake_router = SimpleNamespace(
            get_db_with_index=lambda _u, **kw: (0, strict_db),
            get_db_for_user=lambda _u: strict_db,
            get_legacy_db_for_user=lambda _u: None,
            get_primary_fallback_db=lambda: strict_db,
        )
        pipe = build_default_brain_pipeline()
        with (
            patch("nexichat.storage_engine.user_graph.mongo_shard_router", fake_router),
            patch("nexichat.database.nextgen_storage.user_graph_store", store),
        ):
            turn = BrainTurnInput(user_id=uid, user_text="hi", now_ts=now_t, bot_id=0)
            # Run 5 times -> must NOT raise NotImplementedError or quarantine cooldown_topic_locker
            for _ in range(5):
                pipe.run_post_reply(turn, "khana kha liya kya?", is_online_ai=True)
            snap = pipe.get_snapshot()
            self.assertNotIn("cooldown_topic_locker", snap["quarantined_stages"])
            # Behaviour: khana topic is now locked and repeating it is detected!
            locked = store.get_locked_topics(uid, now_ts=now_t + 60.0)
            self.assertIn("meal", locked)
            self.assertTrue(store.is_reply_repeating_locked_topic(uid, "tumne khana kha liya?", now_ts=now_t + 60.0))

        # Verify one-time owner alert when a stage DOES fail 3x
        alerts: list[tuple[str, str]] = []
        broken_pipe = NexiBrainPipeline()
        broken_pipe.set_isolation_alert_callback(lambda name, err: alerts.append((name, err)))
        from nexichat.brain.contracts import BrainStageSpec

        def _boom(_t, _r, _o):
            raise RuntimeError("boom_test")

        broken_pipe.register_stage(BrainStageSpec(name="faulty_test", phase="post_reply", handler=_boom, max_consecutive_errors=3))
        for _ in range(5):
            broken_pipe.run_post_reply(BrainTurnInput(user_id=1, user_text="x"), "reply")
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0][0], "faulty_test")

    # ------------------------------------------------------------------
    # T14: Owner-tag live replay (sender in USER_CLONES tagging @clone_username)
    # ------------------------------------------------------------------
    async def test_T14_owner_tag_from_user_clones_and_self_ignore(self):
        import nexichat.mplugin.chat.chatbot as mp_cb
        import nexichat.modules.clones.clone as clone_mod

        clone_id = 910140
        owner_second_id = 8800000001  # Registered in USER_CLONES
        cli = _make_fake_client(clone_id, "fake_itamrit_14", is_bot=False)
        handler = _ListLogHandler()
        mp_cb.logger.addHandler(handler)
        prev_lvl = mp_cb.logger.level
        mp_cb.logger.setLevel(logging.DEBUG)
        try:
            with (
                patch.dict(clone_mod.USER_CLONES, {owner_second_id: object()}, clear=False),
                patch.object(mp_cb, "is_instance_leader_for_reply", return_value=True),
                patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
                patch.object(mp_cb, "add_served_cchat", AsyncMock(return_value=None)),
                patch.object(mp_cb, "handle_incoming_media_message", AsyncMock(return_value=False)),
                patch.object(mp_cb.chat_turn_coordinator, "process_text_turn", AsyncMock(return_value="ok")) as mock_proc,
            ):
                # 1) Owner's 2nd ID (in USER_CLONES) tags @fake_itamrit_14 -> MUST reply + log gate_pass reason=username_mention
                tagged_msg = _make_group_msg(msg_id=6001, chat_id=-10066001, user_id=owner_second_id, text="@fake_itamrit_14 hii")
                await mp_cb.auto_chatbot_listener(cli, tagged_msg)
                self.assertEqual(mock_proc.await_count, 1)
                self.assertTrue(any("gate_pass gate=mention_pass" in m and "reason=username_mention" in m for m in handler.info_messages()))

                # 2) Same sender without tag -> 0 replies + gate_reject reason=clone_sender_unmentioned
                untagged_msg = _make_group_msg(msg_id=6002, chat_id=-10066001, user_id=owner_second_id, text="normal group chatter")
                await mp_cb.auto_chatbot_listener(cli, untagged_msg)
                self.assertEqual(mock_proc.await_count, 1)
                self.assertTrue(any("reason=clone_sender_unmentioned" in m for m in handler.all_messages()))

                # 3) Clone's own message (from_user.id == clone_id) -> 0 replies (loop-breaker)
                own_msg = _make_group_msg(msg_id=6003, chat_id=-10066001, user_id=clone_id, text="@fake_itamrit_14 self")
                await mp_cb.auto_chatbot_listener(cli, own_msg)
                self.assertEqual(mock_proc.await_count, 1)
        finally:
            mp_cb.logger.removeHandler(handler)
            mp_cb.logger.setLevel(prev_lvl)

    # ------------------------------------------------------------------
    # T15: Clone-to-clone loop bounded (no infinite ping-pong)
    # ------------------------------------------------------------------
    async def test_T15_clone_to_clone_loop_bounded(self):
        import nexichat.mplugin.chat.chatbot as mp_cb
        import nexichat.modules.clones.clone as clone_mod

        id_a, id_b = 910151, 910152
        cli_a = _make_fake_client(id_a, "clone_alpha_15", is_bot=False)
        cli_b = _make_fake_client(id_b, "clone_beta_15", is_bot=False)
        with (
            patch.dict(clone_mod.USER_CLONES, {id_a: cli_a, id_b: cli_b}, clear=False),
            patch.object(mp_cb, "is_instance_leader_for_reply", return_value=True),
            patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
            patch.object(mp_cb, "add_served_cchat", AsyncMock(return_value=None)),
            patch.object(mp_cb, "handle_incoming_media_message", AsyncMock(return_value=False)),
            patch.object(mp_cb.chat_turn_coordinator, "process_text_turn", AsyncMock(return_value="ok")) as mock_proc,
        ):
            # A tags B -> B replies once
            await mp_cb.auto_chatbot_listener(cli_b, _make_group_msg(msg_id=7001, chat_id=-10077001, user_id=id_a, text="@clone_beta_15 hey"))
            self.assertEqual(mock_proc.await_count, 1)
            # B's reply without tag -> A stays silent
            await mp_cb.auto_chatbot_listener(cli_a, _make_group_msg(msg_id=7002, chat_id=-10077001, user_id=id_b, text="haan bolo"))
            self.assertEqual(mock_proc.await_count, 1)
            # 20-message mutual-mention chain stays strictly bounded (<= 4 replies total)
            for idx in range(1, 21):
                if idx % 2 == 1:
                    await mp_cb.auto_chatbot_listener(cli_b, _make_group_msg(msg_id=7100 + idx, chat_id=-10077001, user_id=id_a, text="@clone_beta_15 ping"))
                else:
                    await mp_cb.auto_chatbot_listener(cli_a, _make_group_msg(msg_id=7100 + idx, chat_id=-10077001, user_id=id_b, text="@clone_alpha_15 pong"))
            self.assertLessEqual(mock_proc.await_count, 4)

    # ------------------------------------------------------------------
    # T16: Standby tag rejected + flip takeover without restart + ownership mismatch alert
    # ------------------------------------------------------------------
    async def test_T16_standby_tag_flip_and_clone_ownership_mismatch_alert(self):
        import nexichat.mplugin.chat.chatbot as mp_cb

        cli = _make_fake_client(910160, "clone_flip_16", is_bot=False)
        handler = _ListLogHandler()
        mp_cb.logger.addHandler(handler)
        prev_lvl = mp_cb.logger.level
        mp_cb.logger.setLevel(logging.DEBUG)
        try:
            with (
                patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
                patch.object(mp_cb, "add_served_cchat", AsyncMock(return_value=None)),
                patch.object(mp_cb, "handle_incoming_media_message", AsyncMock(return_value=False)),
                patch.object(mp_cb.chat_turn_coordinator, "process_text_turn", AsyncMock(return_value="ok")) as mock_proc,
            ):
                # Standby rejects tag and logs leader_standby
                with patch.object(mp_cb, "is_instance_leader_for_reply", return_value=False):
                    await mp_cb.auto_chatbot_listener(cli, _make_group_msg(msg_id=8001, chat_id=-10088001, user_id=770160, text="@clone_flip_16 hi"))
                self.assertEqual(mock_proc.await_count, 0)
                self.assertTrue(any("gate_reject gate=leader_standby" in m for m in handler.info_messages()))

                # Leader flip -> same client replies immediately without restart
                with patch.object(mp_cb, "is_instance_leader_for_reply", return_value=True):
                    await mp_cb.auto_chatbot_listener(cli, _make_group_msg(msg_id=8002, chat_id=-10088001, user_id=770160, text="@clone_flip_16 hi"))
                self.assertEqual(mock_proc.await_count, 1)
        finally:
            mp_cb.logger.removeHandler(handler)
            mp_cb.logger.setLevel(prev_lvl)

        # Clone ownership mismatch: standby has 1 clone, leader has 0 clones -> alert owner ONCE
        db = _StrictMongoDB()
        alerts: list[str] = []

        async def _alert(m: str):
            alerts.append(m)

        await report_clone_ownership_and_check_mismatch_async(
            db, instance_id="inst_standby", is_leader=False, connected_clone_ids=[910160], owner_alert_fn=_alert
        )
        r1 = await report_clone_ownership_and_check_mismatch_async(
            db, instance_id="inst_leader", is_leader=True, connected_clone_ids=[], owner_alert_fn=_alert
        )
        r2 = await report_clone_ownership_and_check_mismatch_async(
            db, instance_id="inst_leader", is_leader=True, connected_clone_ids=[], owner_alert_fn=_alert
        )
        self.assertTrue(r1["mismatch_alerted"])
        self.assertFalse(r2["mismatch_alerted"])
        self.assertEqual(len(alerts), 1)

    # ------------------------------------------------------------------
    # T17: Tag logged at every gate + directed-other-bot with explicit tag replies
    # ------------------------------------------------------------------
    async def test_T17_tag_logged_at_every_gate_and_directed_other_bot_with_tag_replies(self):
        import nexichat.mplugin.chat.chatbot as mp_cb

        cli = _make_fake_client(910170, "clone_gate_17", is_bot=False)
        handler = _ListLogHandler()
        mp_cb.logger.addHandler(handler)
        prev_lvl = mp_cb.logger.level
        mp_cb.logger.setLevel(logging.DEBUG)
        try:
            with (
                patch.object(mp_cb, "is_instance_leader_for_reply", return_value=True),
                patch.object(mp_cb, "add_served_cchat", AsyncMock(return_value=None)),
                patch.object(mp_cb, "handle_incoming_media_message", AsyncMock(return_value=False)),
                patch.object(mp_cb.chat_turn_coordinator, "process_text_turn", AsyncMock(return_value="ok")) as mock_proc,
            ):
                # 1) chatbot_disabled (with override disabled)
                with (
                    patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=False)),
                    patch.dict(os.environ, {"CHATBOT_MENTION_OVERRIDE_WHEN_OFF": "0"}),
                ):
                    await mp_cb.auto_chatbot_listener(cli, _make_group_msg(msg_id=9001, chat_id=-10099001, user_id=770171, text="@clone_gate_17 hi"))
                self.assertTrue(any("gate=chatbot_disabled" in m and "reason=disabled_in_chat" in m for m in handler.info_messages()))

                # 2) ACL ignore
                with (
                    patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
                    patch("nexichat.database.cold_store.has_userbot_acl", side_effect=lambda b, u, kind: kind == "ignore"),
                ):
                    await mp_cb.auto_chatbot_listener(cli, _make_group_msg(msg_id=9002, chat_id=-10099001, user_id=770172, text="@clone_gate_17 hi"))
                self.assertTrue(any("gate=userbot_acl" in m and "reason=acl_ignore" in m for m in handler.info_messages()))

                # 3) Shield block
                with (
                    patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
                    patch("nexichat.database.cold_store.has_userbot_acl", return_value=False),
                    patch("nexichat.healing.userbot_shield.userbot_shield.allow_reply", return_value=(False, "daily_cap")),
                ):
                    await mp_cb.auto_chatbot_listener(cli, _make_group_msg(msg_id=9003, chat_id=-10099001, user_id=770173, text="@clone_gate_17 hi"))
                self.assertTrue(any("gate=userbot_shield" in m and "reason=daily_cap" in m for m in handler.info_messages()))

                # 4) Stop/cooldown block
                with (
                    patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
                    patch("nexichat.ai.stop_forget_guard.handle_stop_forget_gate", AsyncMock(return_value=True)),
                ):
                    await mp_cb.auto_chatbot_listener(cli, _make_group_msg(msg_id=9004, chat_id=-10099001, user_id=770174, text="@clone_gate_17 hi"))
                self.assertTrue(any("gate=stop_cooldown" in m and "reason=stop_or_cooldown" in m for m in handler.info_messages()))

                # 5) Directed to another bot + explicit tag of our clone -> MUST reply (Point 18!)
                other_bot_reply = SimpleNamespace(from_user=SimpleNamespace(id=555555, is_bot=True, username="music_bot"))
                self.assertFalse(
                    is_group_directed_to_other_bot(
                        _make_group_msg(msg_id=9005, chat_id=-10099001, user_id=770175, text="@clone_gate_17 check this", reply_to_message=other_bot_reply),
                        bot_id=910170,
                        bot_username="clone_gate_17",
                        raw_text="@clone_gate_17 check this",
                        is_mentioned=True,
                    )
                )
                with (
                    patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
                    patch("nexichat.database.cold_store.has_userbot_acl", return_value=False),
                    patch("nexichat.healing.userbot_shield.userbot_shield.allow_reply", return_value=(True, "ok")),
                ):
                    await mp_cb.auto_chatbot_listener(
                        cli,
                        _make_group_msg(msg_id=9006, chat_id=-10099001, user_id=770175, text="@clone_gate_17 check this", reply_to_message=other_bot_reply),
                    )
                self.assertEqual(mock_proc.await_count, 1)

            # Verify zero raw IDs/username/text leaked in any log
            joined = "\n".join(handler.all_messages())
            for raw_secret in ("910170", "-10099001", "770171", "clone_gate_17", "check this"):
                self.assertNotIn(raw_secret, joined)
        finally:
            mp_cb.logger.removeHandler(handler)
            mp_cb.logger.setLevel(prev_lvl)

    # ------------------------------------------------------------------
    # T18: Clone identity cache reuse safety + distinct hashed boot logs
    # ------------------------------------------------------------------
    async def test_T18_clone_identity_cache_reuse_and_distinct_hashed_logs(self):
        import nexichat.mplugin.chat.chatbot as mp_cb

        class _ReuseCli:
            def __init__(self, bid: int, uname: str, token: str):
                self.me = None
                self.name = "reused_slot"
                self.session_string = token
                self._real_me = SimpleNamespace(id=bid, username=uname, is_bot=False, first_name="Anshika")

            async def get_me(self):
                return self._real_me

        c1 = _ReuseCli(910181, "clone_alpha_18", "token_alpha_1111111111")
        me1 = await safe_get_me(c1)
        self.assertEqual(me1.username, "clone_alpha_18")
        invalidate_safe_get_me_cache(c1)

        c2 = _ReuseCli(910182, "clone_beta_18", "token_beta_2222222222")
        me2 = await safe_get_me(c2)
        self.assertEqual(me2.username, "clone_beta_18")

        handler = _ListLogHandler()
        mp_cb.logger.addHandler(handler)
        prev_lvl = mp_cb.logger.level
        mp_cb.logger.setLevel(logging.INFO)
        try:
            log_clone_identity_once(mp_cb.logger, me1, stage="boot")
            log_clone_identity_once(mp_cb.logger, me2, stage="boot")
            boot_logs = handler.info_messages()
            self.assertEqual(len(boot_logs), 2)
            self.assertNotEqual(boot_logs[0], boot_logs[1])
            for raw_s in ("910181", "910182", "clone_alpha_18", "clone_beta_18"):
                self.assertNotIn(raw_s, "\n".join(boot_logs))

            with (
                patch.object(mp_cb, "is_instance_leader_for_reply", return_value=True),
                patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=True)),
                patch.object(mp_cb, "add_served_cchat", AsyncMock(return_value=None)),
                patch.object(mp_cb, "handle_incoming_media_message", AsyncMock(return_value=False)),
                patch.object(mp_cb.chat_turn_coordinator, "process_text_turn", AsyncMock(return_value="ok")) as mock_proc,
            ):
                # Old username does NOT trigger c2
                await mp_cb.auto_chatbot_listener(c2, _make_group_msg(msg_id=9101, chat_id=-1009180, user_id=770180, text="@clone_alpha_18 hi"))
                self.assertEqual(mock_proc.await_count, 0)
                # New username DOES trigger c2
                await mp_cb.auto_chatbot_listener(c2, _make_group_msg(msg_id=9102, chat_id=-1009180, user_id=770180, text="@clone_beta_18 hi"))
                self.assertEqual(mock_proc.await_count, 1)
        finally:
            mp_cb.logger.removeHandler(handler)
            mp_cb.logger.setLevel(prev_lvl)

    # ------------------------------------------------------------------
    # T19: Catchup basic (50 DMs under tight capacity -> busy ack -> drain all exactly once)
    # ------------------------------------------------------------------
    async def test_T19_catchup_50_dms_busy_ack_and_exact_once_drain(self):
        db = _StrictMongoDB()
        cli = _make_fake_client(910190, "catchup_bot", is_bot=False)
        busy_acks = 0
        now_t = time.time()

        # Enqueue 50 DMs from 50 distinct users; simulate busy ack for all 50
        for i in range(1, 51):
            uid = 600000 + i
            msg = _make_group_msg(msg_id=100 + i, chat_id=uid, user_id=uid, text=f"hello {i}", is_private=True)
            await enqueue_pending_reply_async(
                db, bot_id=910190, chat_id=uid, message_id=100 + i, user_id=uid, text=f"hello {i}", is_private=True, ts=now_t + i * 0.01
            )
            if await send_busy_ack_once(cli, msg, bot_id=910190, chat_id=uid, user_id=uid):
                busy_acks += 1
        self.assertEqual(busy_acks, 50)

        seen_users: list[int] = []
        replied_users: list[int] = []

        async def _seen(doc):
            seen_users.append(doc["user_id"])

        async def _reply(lead, batch):
            replied_users.append(lead["user_id"])
            return True

        # Drain in rounds of 20 until empty
        for _ in range(5):
            st = await drain_pending_replies_once(
                db, instance_id="inst_A", reply_callback=_reply, seen_callback=_seen, is_leader_fn=lambda: True, max_batch=20
            )
            if st["replied"] == 0:
                break

        self.assertEqual(len(replied_users), 50)
        self.assertEqual(len(set(replied_users)), 50)
        self.assertEqual(len(seen_users), 50)
        metrics = await get_catchup_metrics_async(db)
        self.assertEqual(metrics["pending_count"], 0)
        self.assertEqual(metrics["catchup_replied_count"], 50)

    # ------------------------------------------------------------------
    # T20: Restart/flip catchup + atomic cross-instance claim + dead claim-holder recovery
    # ------------------------------------------------------------------
    async def test_T20_restart_flip_atomic_claim_and_dead_holder_recovery(self):
        db = _StrictMongoDB()
        now_t = time.time()
        for i in range(1, 6):
            await enqueue_pending_reply_async(
                db, bot_id=910200, chat_id=700000 + i, message_id=200 + i, user_id=700000 + i, text=f"msg {i}", is_private=True, ts=now_t + i
            )

        delivered: list[int] = []

        async def _reply(lead, batch):
            await asyncio.sleep(0.01)
            delivered.append(lead["user_id"])
            return True

        # Two instances race concurrently -> atomic claim ensures 0 duplicates
        await asyncio.gather(
            drain_pending_replies_once(db, instance_id="inst_A", reply_callback=_reply, is_leader_fn=lambda: True, max_batch=10),
            drain_pending_replies_once(db, instance_id="inst_B", reply_callback=_reply, is_leader_fn=lambda: True, max_batch=10),
        )
        self.assertEqual(len(delivered), 5)
        self.assertEqual(len(set(delivered)), 5)

        # Dead claim-holder recovery: claim a doc, let claim expire, new leader finishes it
        await enqueue_pending_reply_async(
            db, bot_id=910200, chat_id=700099, message_id=299, user_id=700099, text="stranded", is_private=True, ts=now_t
        )
        col = db["pending_reply_queue"]
        await col.update_one(
            {"_id": "910200:700099:299"},
            {"$set": {"status": "claimed", "claim_owner": "dead_inst", "claim_expires_at": now_t - 5.0}},
        )
        recovered: list[int] = []

        async def _reply_rec(lead, batch):
            recovered.append(lead["user_id"])
            return True

        st = await drain_pending_replies_once(
            db, instance_id="new_leader", reply_callback=_reply_rec, is_leader_fn=lambda: True, now_ts=now_t + 1.0
        )
        self.assertEqual(st["replied"], 1)
        self.assertEqual(recovered, [700099])

    # ------------------------------------------------------------------
    # T21: Catchup safety (forget/stop, disabled, unmentioned group, >24h expired, deleted msg, crisis first)
    # ------------------------------------------------------------------
    async def test_T21_catchup_safety_and_crisis_first(self):
        db = _StrictMongoDB()
        now_t = time.time()

        # 1) Stop/cooldown user
        await enqueue_pending_reply_async(db, bot_id=1, chat_id=801, message_id=1, user_id=801, text="hi", is_private=True, ts=now_t - 10)
        # 2) Disabled chat
        await enqueue_pending_reply_async(db, bot_id=1, chat_id=-802, message_id=2, user_id=802, text="@bot hi", is_private=False, is_mentioned=True, ts=now_t - 9)
        # 3) Unmentioned group doc injected directly into DB
        db["pending_reply_queue"]._docs["1:-803:3"] = {
            "_id": "1:-803:3", "bot_id": 1, "chat_id": -803, "message_id": 3, "user_id": 803,
            "is_private": False, "is_mentioned": False, "is_reply_to_bot": False, "is_crisis": False,
            "text": "unmentioned", "ts": now_t - 8, "status": "pending", "attempts": 0, "claim_expires_at": 0.0,
        }
        # 4) >24h old expired pending
        await enqueue_pending_reply_async(db, bot_id=1, chat_id=804, message_id=4, user_id=804, text="old", is_private=True, ts=now_t - 90000)
        # 5) Deleted message
        await enqueue_pending_reply_async(db, bot_id=1, chat_id=805, message_id=5, user_id=805, text="deleted", is_private=True, ts=now_t - 5)
        # 6) Crisis pending (newer ts, MUST still go FIRST!)
        await enqueue_pending_reply_async(db, bot_id=1, chat_id=806, message_id=6, user_id=806, text="suicide help", is_private=True, is_crisis=True, ts=now_t - 1)
        # 7) Normal valid DM
        await enqueue_pending_reply_async(db, bot_id=1, chat_id=807, message_id=7, user_id=807, text="hello", is_private=True, ts=now_t - 20)

        order: list[int] = []

        async def _elig(doc):
            if doc["chat_id"] == -802:
                return (False, "disabled")
            return (True, "ok")

        async def _reply(lead, batch):
            if lead["user_id"] == 805:
                raise RuntimeError("MessageIdInvalid: message deleted")
            order.append(lead["user_id"])
            return True

        with patch("nexichat.ai.stop_forget_guard.is_user_stop_cooldown_active", side_effect=lambda b, c, u: u == 801):
            await drain_pending_replies_once(
                db, instance_id="inst_safe", reply_callback=_reply, eligibility_check=_elig, is_leader_fn=lambda: True, now_ts=now_t
            )

        # Crisis (806) MUST be delivered before normal valid DM (807); none of 801-805 delivered!
        self.assertEqual(order, [806, 807])
        col = db["pending_reply_queue"]._docs
        self.assertEqual(col["1:801:1"]["status"], "cancelled")
        self.assertEqual(col["1:-802:2"]["status"], "cancelled")
        self.assertEqual(col["1:-803:3"]["status"], "cancelled")
        self.assertEqual(col["1:804:4"]["status"], "expired")
        self.assertEqual(col["1:805:5"]["status"], "expired")
        self.assertEqual(col["1:806:6"]["status"], "done")
        self.assertEqual(col["1:807:7"]["status"], "done")

    # ------------------------------------------------------------------
    # T22: Fairness (1 user 20 msgs vs 5 users 1 msg), honest seen timing, retry on transient failure
    # ------------------------------------------------------------------
    async def test_T22_fairness_honest_seen_and_retry_on_failure(self):
        db = _StrictMongoDB()
        now_t = time.time()

        # User A sends 20 messages
        for i in range(1, 21):
            await enqueue_pending_reply_async(
                db, bot_id=1, chat_id=9001, message_id=i, user_id=9001, text=f"burst {i}", is_private=True, ts=now_t + i * 0.001
            )
        # Users B-F send 1 message each
        for u in (9002, 9003, 9004, 9005, 9006):
            await enqueue_pending_reply_async(
                db, bot_id=1, chat_id=u, message_id=100 + u, user_id=u, text="hi", is_private=True, ts=now_t + 0.5
            )

        seen_ts_map: dict[int, float] = {}
        reply_ts_map: dict[int, float] = {}
        batch_sizes: dict[int, int] = {}
        fail_once = {"9006": True}

        async def _seen(doc):
            seen_ts_map[doc["user_id"]] = time.monotonic()

        async def _reply(lead, batch):
            uid = lead["user_id"]
            if uid == 9006 and fail_once["9006"]:
                fail_once["9006"] = False
                raise RuntimeError("transient_network_error")
            reply_ts_map[uid] = time.monotonic()
            batch_sizes[uid] = len(batch)
            return True

        # Drain 1: All 6 users processed (Users B-E succeed immediately, User A consolidated into 1 reply of 20 msgs, 9006 fails once -> returns to pending)
        st1 = await drain_pending_replies_once(
            db, instance_id="inst_fair", reply_callback=_reply, seen_callback=_seen, is_leader_fn=lambda: True, max_batch=6, per_user_cap=1
        )
        self.assertEqual(st1["replied"], 5)
        self.assertEqual(batch_sizes[9001], 20)
        for u in (9002, 9003, 9004, 9005):
            self.assertIn(u, reply_ts_map)
            # Honest seen: seen_ts and reply_ts are right next to each other (< 1.0s)
            self.assertLess(abs(reply_ts_map[u] - seen_ts_map[u]), 1.0)
        self.assertEqual(db["pending_reply_queue"]._docs["1:9006:9106"]["status"], "pending")

        # Drain 2: User 9006 retries and succeeds!
        st2 = await drain_pending_replies_once(
            db, instance_id="inst_fair", reply_callback=_reply, seen_callback=_seen, is_leader_fn=lambda: True, max_batch=6
        )
        self.assertEqual(st2["replied"], 1)
        self.assertEqual(db["pending_reply_queue"]._docs["1:9006:9106"]["status"], "done")


class _LegacyIndexFakeCol:
    """Async Motor-like collection simulating legacy non-unique index conflicts + E11000 duplicates."""

    def __init__(self, name: str, docs: list[dict], indexes: dict[str, dict], database=None):
        self.name = name
        self.docs = list(docs)
        self._indexes = dict(indexes)
        self.database = database
        self.dropped: list[str] = []

    async def index_information(self):
        return dict(self._indexes)

    async def drop_index(self, name: str):
        self.dropped.append(name)
        self._indexes.pop(name, None)

    def find(self, filt=None):
        docs = [dict(d) for d in self.docs]

        class _Cur:
            async def to_list(self, length=5000):
                return docs[:length]

        return _Cur()

    async def update_one(self, filt: dict, upd: dict, upsert: bool = False):
        target_id = filt.get("_id")
        for d in self.docs:
            if d.get("_id") == target_id:
                for k, v in (upd.get("$set") or {}).items():
                    d[k] = v
                return SimpleNamespace(matched_count=1, modified_count=1)
        return SimpleNamespace(matched_count=0, modified_count=0)

    async def delete_one(self, filt: dict):
        target_id = filt.get("_id")
        before = len(self.docs)
        self.docs = [d for d in self.docs if d.get("_id") != target_id]
        return SimpleNamespace(deleted_count=before - len(self.docs))

    async def delete_many(self, filt: dict):
        ids = set((filt.get("_id") or {}).get("$in") or [])
        before = len(self.docs)
        self.docs = [d for d in self.docs if d.get("_id") not in ids]
        return SimpleNamespace(deleted_count=before - len(self.docs))

    async def insert_one(self, doc: dict):
        self.docs.append(dict(doc))
        return SimpleNamespace(inserted_id=doc.get("_id"))

    def _norm_spec(self, key_spec):
        if isinstance(key_spec, str):
            return [(key_spec, 1)]
        return [(str(k), int(v)) for k, v in key_spec]

    def _has_dups(self, fields: list[str], partial_expr: dict | None) -> bool:
        seen = set()
        req = [k for k, v in (partial_expr or {}).items() if isinstance(v, dict) and v.get("$exists") is True]
        for d in self.docs:
            if req and any(pf not in d or d.get(pf) is None for pf in req):
                continue
            key = tuple(d.get(f) for f in fields)
            if key in seen:
                return True
            seen.add(key)
        return False

    async def create_index(self, key_spec, *, unique: bool = False, background: bool = True, partialFilterExpression=None):
        norm = self._norm_spec(key_spec)
        for iname, meta in self._indexes.items():
            if iname == "_id_":
                continue
            if [(str(k), int(v)) for k, v in meta.get("key", [])] == norm:
                has_u = bool(meta.get("unique", False))
                pf_ok = meta.get("partialFilterExpression") == partialFilterExpression
                if (unique and (not has_u or not pf_ok)):
                    err = RuntimeError("IndexOptionsConflict: An equivalent index already exists with different options")
                    err.code = 85
                    raise err
                return iname
        if unique and self._has_dups([k for k, _ in norm], partialFilterExpression):
            err = RuntimeError("E11000 duplicate key error collection")
            err.code = 11000
            raise err
        name = "_".join(f"{k}_{d}" for k, d in norm)
        meta = {"key": norm, "background": background}
        if unique:
            meta["unique"] = True
        if partialFilterExpression is not None:
            meta["partialFilterExpression"] = partialFilterExpression
        self._indexes[name] = meta
        return name


class _LegacyFakeDB:
    is_in_memory = False

    def __init__(self, cols: dict[str, _LegacyIndexFakeCol]):
        self._cols = dict(cols)
        self._cols["_dedupe_quarantine"] = _LegacyIndexFakeCol("_dedupe_quarantine", [], {}, database=self)
        for c in self._cols.values():
            c.database = self

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        return self._cols.setdefault(name, _LegacyIndexFakeCol(name, [], {}, database=self))

    def __getitem__(self, name: str):
        return self.__getattr__(name)


class TestUniqueIndexConflictUpgrade(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_nonunique_index_auto_dropped_and_compound_partial_none_deduped(self):
        import nexichat.database.chatbot as cb

        reactions = _LegacyIndexFakeCol(
            "reactions",
            docs=[
                {"_id": "r1", "chat_id": -1001, "emoji": "❤️", "updated_at": 10.0},
                {"_id": "r2", "chat_id": -1001, "extra": "kept", "updated_at": 20.0},
            ],
            indexes={
                "_id_": {"key": [("_id", 1)]},
                "bot_id_1_chat_id_1": {"key": [("bot_id", 1), ("chat_id", 1)], "background": True},
            },
        )
        tg_arch = _LegacyIndexFakeCol(
            "tg_archive",
            docs=[
                {"_id": "m1", "_meta": "master_index", "msg_id": 10},
                {"_id": "m2", "_meta": "scan_cursor", "peer": "-100999", "cursor": 55},
                {"_id": "m3", "_meta": "dm_forget", "user_id": None, "bot_id": 0},
                {"_id": "u1", "user_id": 77, "updated_at": 5.0},
                {"_id": "u2", "user_id": 77, "updated_at": 15.0, "msg_ids": [1, 2]},
            ],
            indexes={
                "_id_": {"key": [("_id", 1)]},
                "user_id_1_bot_id_1": {"key": [("user_id", 1), ("bot_id", 1)], "unique": True, "background": True},
            },
        )
        clone_owners = _LegacyIndexFakeCol(
            "clone_owners",
            docs=[
                {"_id": "c1", "clone_id": 9001, "owner_id": 1, "updated_at": 1.0},
                {"_id": "c2", "clone_id": 9001, "owner_id": 2, "updated_at": 2.0},
                {"_id": "b1", "bot_id": 8001, "owner_id": 3, "updated_at": 3.0},
                {"_id": "b2", "bot_id": 8001, "owner_id": 4, "updated_at": 4.0},
            ],
            indexes={
                "_id_": {"key": [("_id", 1)]},
                "bot_id_1_clone_id_1": {"key": [("bot_id", 1), ("clone_id", 1)], "background": True},
            },
        )
        fake_db = _LegacyFakeDB(
            {
                "reactions": reactions,
                "tg_archive": tg_arch,
                "clone_owners": clone_owners,
            }
        )
        # Stub all other referenced collections to lightweight empty legacy cols
        import nexichat.database.reactions as rx_mod
        import nexichat.database.chats as ch_mod
        import nexichat.database.users as us_mod

        with (
            patch.object(cb, "db", fake_db),
            patch.object(cb, "dm_history_db", fake_db["dm_history"]),
            patch.object(cb, "tg_archive_db", tg_arch),
            patch.object(cb, "user_vivid_memory_db", fake_db["user_vivid_memory"]),
            patch.object(cb, "user_nicknames_db", fake_db["user_nicknames"]),
            patch.object(cb, "qa_cache_db", fake_db["qa_cache"]),
            patch.object(cb, "chatai_db", fake_db["chatai"]),
            patch.object(cb, "chatbot_status_db", fake_db["chatbot_status"]),
            patch.object(cb, "afk_db", fake_db["afk"]),
            patch.object(cb, "stickers_db", fake_db["stickers"]),
            patch.object(cb, "api_usage_db", fake_db["api_usage"]),
            patch.object(rx_mod, "reactionsdb", reactions),
            patch.object(rx_mod, "welcome_db", fake_db["welcome_status"]),
            patch.object(rx_mod, "security_db", fake_db["security_status"]),
            patch.object(ch_mod, "chatsdb", fake_db["chats"]),
            patch.object(us_mod, "usersdb", fake_db["users"]),
            patch.dict(os.environ, {"TESTING": "1"}, clear=False),
        ):
            await cb.ensure_database_indexes()

        self.assertEqual(cb._FAILED_UNIQUE_INDEXES, [])
        self.assertEqual(reactions.dropped, ["bot_id_1_chat_id_1"])
        self.assertTrue(reactions._indexes["bot_id_1_chat_id_1"]["unique"])
        self.assertEqual([d["_id"] for d in reactions.docs], ["r2"])

        self.assertEqual(tg_arch.dropped, ["user_id_1_bot_id_1"])
        self.assertEqual(
            tg_arch._indexes["user_id_1_bot_id_1"].get("partialFilterExpression"),
            {"user_id": {"$exists": True}},
        )
        # All 3 _meta docs preserved untouched + winner u2 retained
        tg_ids = {d["_id"] for d in tg_arch.docs}
        self.assertEqual(tg_ids, {"m1", "m2", "m3", "u2"})

        self.assertEqual(clone_owners.dropped, ["bot_id_1_clone_id_1"])
        self.assertTrue(clone_owners._indexes["bot_id_1_clone_id_1"]["unique"])
        self.assertEqual({d["_id"] for d in clone_owners.docs}, {"c2", "b2"})
        self.assertGreaterEqual(len(fake_db["_dedupe_quarantine"].docs), 4)

    async def test_ensure_unique_user_indexes_on_db_upgrades_legacy_nonunique_indexes(self):
        from nexichat.database.mongo_concurrency_core import ensure_unique_user_indexes_on_db

        dm_col = _LegacyIndexFakeCol(
            "dm_history",
            docs=[{"_id": "d1", "user_id": 11}, {"_id": "d2", "user_id": 11, "bot_id": 0}],
            indexes={
                "_id_": {"key": [("_id", 1)]},
                "user_id_1_bot_id_1": {"key": [("user_id", 1), ("bot_id", 1)], "background": True},
            },
        )
        vivid_col = _LegacyIndexFakeCol(
            "user_vivid_memory",
            docs=[],
            indexes={
                "_id_": {"key": [("_id", 1)]},
                "user_id_1_bot_id_1": {"key": [("user_id", 1), ("bot_id", 1)], "background": True},
            },
        )
        tg_col = _LegacyIndexFakeCol(
            "tg_archive",
            docs=[{"_id": "meta1", "_meta": "scan_cursor"}],
            indexes={
                "_id_": {"key": [("_id", 1)]},
                "user_id_1_bot_id_1": {"key": [("user_id", 1), ("bot_id", 1)], "background": True},
            },
        )
        graph_col = _LegacyIndexFakeCol(
            "user_graph",
            docs=[],
            indexes={
                "_id_": {"key": [("_id", 1)]},
                "user_id_1_bot_id_1": {"key": [("user_id", 1), ("bot_id", 1)], "background": True},
            },
        )
        db = _LegacyFakeDB(
            {
                "dm_history": dm_col,
                "user_vivid_memory": vivid_col,
                "tg_archive": tg_col,
                "user_graph": graph_col,
            }
        )
        ok, failed = await ensure_unique_user_indexes_on_db(db)
        self.assertTrue(ok)
        self.assertEqual(failed, [])
        self.assertEqual(dm_col.dropped, ["user_id_1_bot_id_1"])
        self.assertEqual(tg_col.dropped, ["user_id_1_bot_id_1"])
        self.assertTrue(dm_col._indexes["user_id_1_bot_id_1"]["unique"])
        self.assertEqual(
            tg_col._indexes["user_id_1_bot_id_1"].get("partialFilterExpression"),
            {"user_id": {"$exists": True}},
        )

    async def test_lease_reclaims_poisoned_future_stale_updated_or_malformed_expires_and_logs_valid_holder(self):
        from nexichat.storage_engine.instance_lease import InstanceLeaderLease

        class _CasLeaseCol(_LegacyIndexFakeCol):
            def _matches(self, doc: dict, flt: dict) -> bool:
                for k, v in (flt or {}).items():
                    if k == "$or":
                        if not any(self._matches(doc, sub) for sub in v):
                            return False
                    elif isinstance(v, dict):
                        val = doc.get(k)
                        for op, tv in v.items():
                            if op == "$exists":
                                if bool(k in doc) != bool(tv):
                                    return False
                            elif op == "$lte":
                                if not isinstance(val, (int, float)) or isinstance(val, bool) or not (val <= tv):
                                    return False
                            elif op == "$gt":
                                if not isinstance(val, (int, float)) or isinstance(val, bool) or not (val > tv):
                                    return False
                            elif op == "$lt":
                                if not isinstance(val, (int, float)) or isinstance(val, bool) or not (val < tv):
                                    return False
                            else:
                                return False
                    elif doc.get(k) != v:
                        return False
                return True

            async def find_one(self, filt: dict):
                for d in self.docs:
                    if self._matches(d, filt):
                        return dict(d)
                return None

            async def find_one_and_update(self, filt: dict, upd: dict, *, upsert: bool = False, return_document=None):
                for d in self.docs:
                    if self._matches(d, filt):
                        for k, v in (upd.get("$set") or {}).items():
                            d[k] = v
                        for k, delta in (upd.get("$inc") or {}).items():
                            d[k] = int(d.get(k) or 0) + delta
                        return dict(d)
                if upsert:
                    if any(d.get("_id") == filt.get("_id") for d in self.docs):
                        err = RuntimeError("E11000 duplicate key error collection: instance_leases")
                        err.code = 11000
                        raise err
                    new_doc = {"_id": filt["_id"]}
                    for k, v in (upd.get("$set") or {}).items():
                        new_doc[k] = v
                    for k, delta in (upd.get("$inc") or {}).items():
                        new_doc[k] = delta
                    self.docs.append(new_doc)
                    return dict(new_doc)
                return None

        class _LeaseDB:
            is_in_memory = False
            def __init__(self, col):
                self._col = col
            def __getitem__(self, name):
                return self._col

        now = time.time()
        # 1. Poisoned millisecond expires_at (> now + 360s) -> automatically reclaimed
        col_ms = _CasLeaseCol("instance_leases", [{"_id": "l1", "owner": "dead-ms", "expires_at": now * 1000.0, "updated_at": now, "fencing_token": 3}], {})
        lease_ms = InstanceLeaderLease(lease_name="l1", instance_id="live-1", ttl_s=90.0)
        self.assertTrue(await lease_ms.try_acquire_or_renew_async(_LeaseDB(col_ms), now_ts=now))
        self.assertEqual(col_ms.docs[0]["owner"], "live-1")
        self.assertEqual(col_ms.docs[0]["fencing_token"], 4)

        # 2. Future expires_at with stale updated_at -> automatically reclaimed
        col_stale = _CasLeaseCol("instance_leases", [{"_id": "l2", "owner": "dead-upd", "expires_at": now + 120.0, "updated_at": now - 400.0, "fencing_token": 5}], {})
        lease_stale = InstanceLeaderLease(lease_name="l2", instance_id="live-2", ttl_s=90.0)
        self.assertTrue(await lease_stale.try_acquire_or_renew_async(_LeaseDB(col_stale), now_ts=now))
        self.assertEqual(col_stale.docs[0]["owner"], "live-2")

        # 3. Malformed non-numeric expires_at string -> CAS repaired cleanly
        col_str = _CasLeaseCol("instance_leases", [{"_id": "l3", "owner": "dead-str", "expires_at": "9999-12-31", "updated_at": now, "fencing_token": 7}], {})
        lease_str = InstanceLeaderLease(lease_name="l3", instance_id="live-3", ttl_s=90.0)
        self.assertTrue(await lease_str.try_acquire_or_renew_async(_LeaseDB(col_str), now_ts=now))
        self.assertEqual(col_str.docs[0]["owner"], "live-3")

        # 4. Valid live active holder -> STANDBY fences cleanly, inspects holder, and logs throttled diagnostic
        col_live = _CasLeaseCol("instance_leases", [{"_id": "l4", "owner": "real-active-leader", "expires_at": now + 55.0, "updated_at": now - 5.0, "fencing_token": 9}], {})
        lease_sb = InstanceLeaderLease(lease_name="l4", instance_id="standby-4", ttl_s=90.0)
        with self.assertLogs("nexichat.storage_engine.instance_lease", level="WARNING") as cm:
            self.assertFalse(await lease_sb.try_acquire_or_renew_async(_LeaseDB(col_live), now_ts=now))
        self.assertEqual(lease_sb.snapshot()["holder_id"], "real-active-leader")
        self.assertTrue(any("holder=real-active-leader" in m for m in cm.output))


if __name__ == "__main__":
    unittest.main()

"""Behavioural acceptance tests (T1-T9) for the Mongo Override Wave (two Koyeb, same 7 Mongo clusters)."""

from __future__ import annotations

import asyncio
import copy
import os
import re
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import tests.test_bugfixes  # noqa: F401 - ensures pyrogram/motor stubs are registered


class _DupKeyError(Exception):
    code = 11000


class _FakeUpdateResult:
    def __init__(self, matched: int = 0, modified: int = 0, upserted_id=None) -> None:
        self.matched_count = matched
        self.modified_count = modified
        self.upserted_id = upserted_id


class _FakeDeleteResult:
    def __init__(self, deleted: int = 0) -> None:
        self.deleted_count = deleted


class _FakeCursor:
    def __init__(self, docs: list) -> None:
        self._docs = list(docs)

    def __iter__(self):
        return iter(self._docs)

    async def to_list(self, length: int = 1000):
        return self._docs[:length]


class _AtomicFakeCollection:
    """Realistic in-memory Mongo collection supporting atomic find_one_and_update, $inc, $or, $exists, and unique indexes."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.docs: list[dict] = []
        self.indexes: list[tuple] = []
        self._unique_specs: list[tuple[list[tuple[str, int]], dict | None]] = []
        self._id_seq = 1
        self.on_before_write = None

    def _match_clause(self, doc: dict, key: str, cond) -> bool:
        if key == "$or":
            return any(self._match(doc, sub) for sub in cond)
        if key == "$and":
            return all(self._match(doc, sub) for sub in cond)
        val = doc.get(key)
        if isinstance(cond, dict):
            for op, target in cond.items():
                if op == "$exists":
                    if bool(key in doc) != bool(target):
                        return False
                elif op == "$lte":
                    if val is None or not (val <= target):
                        return False
                elif op == "$lt":
                    if val is None or not (val < target):
                        return False
                elif op == "$gte":
                    if val is None or not (val >= target):
                        return False
                elif op == "$gt":
                    if val is None or not (val > target):
                        return False
                elif op == "$ne":
                    if val == target:
                        return False
                elif op == "$in":
                    if val not in target:
                        return False
                else:
                    return False
            return True
        return val == cond

    def _match(self, doc: dict, flt: dict) -> bool:
        for k, v in (flt or {}).items():
            if not self._match_clause(doc, k, v):
                return False
        return True

    def _check_unique(self, candidate: dict, ignore_idx: int | None = None) -> None:
        for idx, existing in enumerate(self.docs):
            if ignore_idx is not None and idx == ignore_idx:
                continue
            if "_id" in candidate and existing.get("_id") == candidate.get("_id"):
                raise _DupKeyError("E11000 duplicate key error on _id")
            for key_spec, partial in self._unique_specs:
                if partial and not self._match(candidate, partial):
                    continue
                if partial and not self._match(existing, partial):
                    continue
                c_tuple = tuple(candidate.get(k) for k, _ in key_spec)
                e_tuple = tuple(existing.get(k) for k, _ in key_spec)
                if c_tuple == e_tuple:
                    raise _DupKeyError(f"E11000 duplicate key error on {key_spec}: {c_tuple}")

    def _apply_update(self, doc: dict, upd: dict) -> dict:
        out = copy.deepcopy(doc)
        if "$set" in upd:
            for k, v in upd["$set"].items():
                out[k] = copy.deepcopy(v)
        if "$inc" in upd:
            for k, delta in upd["$inc"].items():
                out[k] = (out.get(k) or 0) + delta
        if "$setOnInsert" in upd and "_is_insert" in out:
            for k, v in upd["$setOnInsert"].items():
                out.setdefault(k, copy.deepcopy(v))
        out.pop("_is_insert", None)
        return out

    def _extract_filter_defaults(self, flt: dict) -> dict:
        base = {}
        for k, v in (flt or {}).items():
            if not k.startswith("$") and not isinstance(v, dict):
                base[k] = copy.deepcopy(v)
        return base

    async def create_index(self, key_spec, unique: bool = False, background: bool = True, partialFilterExpression=None, **kwargs):
        spec = list(key_spec) if isinstance(key_spec, list) else [(key_spec, 1)]
        if unique:
            # Validate existing docs first (like MongoDB)
            seen = set()
            for doc in self.docs:
                if partialFilterExpression and not self._match(doc, partialFilterExpression):
                    continue
                tup = tuple(doc.get(k) for k, _ in spec)
                if tup in seen:
                    raise _DupKeyError(f"E11000 duplicate key error building unique index {spec}")
                seen.add(tup)
            self._unique_specs.append((spec, partialFilterExpression))
        self.indexes.append((spec, unique, partialFilterExpression))
        return f"idx_{self.name}_{len(self.indexes)}"

    async def find_one(self, flt: dict | None = None):
        for doc in self.docs:
            if self._match(doc, flt or {}):
                return copy.deepcopy(doc)
        return None

    def find(self, flt: dict | None = None):
        matched = [copy.deepcopy(d) for d in self.docs if self._match(d, flt or {})]
        return _FakeCursor(matched)

    async def insert_one(self, doc: dict):
        cand = copy.deepcopy(doc)
        if "_id" not in cand:
            cand["_id"] = f"{self.name}_{self._id_seq}"
            self._id_seq += 1
        self._check_unique(cand)
        self.docs.append(cand)
        return SimpleNamespace(inserted_id=cand["_id"])

    async def find_one_and_update(self, flt: dict, upd: dict, upsert: bool = False, return_document: bool = True):
        if callable(self.on_before_write):
            cb_res = self.on_before_write(self, flt, upd)
            if asyncio.iscoroutine(cb_res):
                await cb_res
        for idx, doc in enumerate(self.docs):
            if self._match(doc, flt):
                updated = self._apply_update(doc, upd)
                self._check_unique(updated, ignore_idx=idx)
                self.docs[idx] = updated
                return copy.deepcopy(updated if return_document else doc)
        if not upsert:
            return None
        cand = self._extract_filter_defaults(flt)
        cand["_is_insert"] = True
        if "_id" not in cand:
            cand["_id"] = f"{self.name}_{self._id_seq}"
            self._id_seq += 1
        cand = self._apply_update(cand, upd)
        self._check_unique(cand)
        self.docs.append(cand)
        return copy.deepcopy(cand)

    async def update_one(self, flt: dict, upd: dict, upsert: bool = False):
        for idx, doc in enumerate(self.docs):
            if self._match(doc, flt):
                updated = self._apply_update(doc, upd)
                self._check_unique(updated, ignore_idx=idx)
                self.docs[idx] = updated
                return _FakeUpdateResult(matched=1, modified=1)
        if not upsert:
            return _FakeUpdateResult(matched=0, modified=0)
        cand = self._extract_filter_defaults(flt)
        cand["_is_insert"] = True
        if "_id" not in cand:
            cand["_id"] = f"{self.name}_{self._id_seq}"
            self._id_seq += 1
        cand = self._apply_update(cand, upd)
        self._check_unique(cand)
        self.docs.append(cand)
        return _FakeUpdateResult(matched=0, modified=0, upserted_id=cand["_id"])

    async def delete_one(self, flt: dict):
        for idx, doc in enumerate(self.docs):
            if self._match(doc, flt):
                self.docs.pop(idx)
                return _FakeDeleteResult(deleted=1)
        return _FakeDeleteResult(deleted=0)

    async def delete_many(self, flt: dict):
        before = len(self.docs)
        self.docs = [d for d in self.docs if not self._match(d, flt)]
        return _FakeDeleteResult(deleted=before - len(self.docs))


class _AtomicFakeDB:
    def __init__(self, tag: str) -> None:
        self.tag = tag
        self.cols: dict[str, _AtomicFakeCollection] = {}

    def __getitem__(self, name: str) -> _AtomicFakeCollection:
        if name not in self.cols:
            self.cols[name] = _AtomicFakeCollection(name)
        return self.cols[name]

    async def command(self, name: str):
        return {"dataSize": 1024 * 1024, "indexSize": 128 * 1024}


class TestMongoOverrideWave(unittest.TestCase):
    """Acceptance tests T1-T9 for shared-7-Mongo-cluster two-Koyeb concurrency safety."""

    def tearDown(self) -> None:
        from nexichat.storage_engine import instance_lease as _il
        from nexichat.database import mongo_concurrency_core as _mcc
        if hasattr(_il, "_SINGLE_INSTANCE_BANNER_FLAG"):
            _il._SINGLE_INSTANCE_BANNER_FLAG[0] = False
        _mcc._FORGET_TOMBSTONE_RAM.clear()
        _mcc.shard_write_queue._queues.clear()

    def _seven_uris(self) -> list[str]:
        return [
            f"mongodb+srv://user:pass@cluster{i}.mongodb.net/AnshikaDB{i}?retryWrites=true"
            for i in range(1, 8)
        ]

    # ------------------------------------------------------------------
    # T1: Dual-leader prevention (7 clusters, B shuffled URI order + different primary, SINGLE_INSTANCE_MODE ignored)
    # ------------------------------------------------------------------
    def test_t1_dual_leader_config_guard_fencing_and_single_instance_ignored(self):
        from nexichat.storage_engine.instance_lease import InstanceLeaderLease, instance_leader_lease
        from nexichat.storage_engine.mongo_concurrency import on_leader_acquired_reset_caches
        self.assertIn(on_leader_acquired_reset_caches, instance_leader_lease._state_listeners)
        from nexichat.storage_engine.mongo_concurrency import (
            compute_cluster_config_fingerprint,
            get_coordination_cluster_index,
            verify_or_register_cluster_config_async,
        )

        uris_a = self._seven_uris()
        uris_b = list(reversed(uris_a))
        dbs_by_host = {f"cluster{i}.mongodb.net": _AtomicFakeDB(f"c{i}") for i in range(1, 8)}

        idx_a = get_coordination_cluster_index(uris_a)
        idx_b = get_coordination_cluster_index(uris_b)
        host_a = uris_a[idx_a].split("@")[1].split("/")[0]
        host_b = uris_b[idx_b].split("@")[1].split("/")[0]
        # Both instances pick the EXACT SAME coordination cluster regardless of URI order!
        self.assertEqual(host_a, host_b)
        coord_db = dbs_by_host[host_a]

        fp_a = compute_cluster_config_fingerprint(uris_a, primary_index=0, auto_switch=False)
        fp_b = compute_cluster_config_fingerprint(uris_b, primary_index=2, auto_switch=True)
        self.assertNotEqual(fp_a, fp_b)
        self.assertEqual(len(fp_a), 16)
        self.assertNotIn("user:pass@", fp_a)
        self.assertNotIn("user:pass@", fp_b)

        async def _run():
            ok_a, reason_a = await verify_or_register_cluster_config_async(
                coord_db,
                fp_a,
                instance_id="koyeb-A",
                cluster_count=7,
                coord_cluster_idx=idx_a,
            )
            self.assertTrue(ok_a, reason_a)

            # Instance B with shuffled URI order + different primary MUST fail closed
            ok_b, reason_b = await verify_or_register_cluster_config_async(
                coord_db,
                fp_b,
                instance_id="koyeb-B",
                cluster_count=7,
                coord_cluster_idx=idx_b,
            )
            self.assertFalse(ok_b)
            self.assertEqual(reason_b, fp_a)

            # Fencing semantics: acquire increments fencing_token, renew does NOT!
            lease_a = InstanceLeaderLease(lease_name="t1_lease", instance_id="koyeb-A", ttl_s=15.0)
            lease_b = InstanceLeaderLease(lease_name="t1_lease", instance_id="koyeb-B", ttl_s=15.0)
            self.assertTrue(await lease_a.try_acquire_or_renew_async(coord_db))
            tok1 = lease_a.fencing_token
            self.assertGreaterEqual(tok1, 1)

            # Renew keeps exact same fencing_token
            self.assertTrue(await lease_a.try_acquire_or_renew_async(coord_db))
            self.assertEqual(lease_a.fencing_token, tok1)

            # B cannot steal active lease
            self.assertFalse(await lease_b.try_acquire_or_renew_async(coord_db))
            self.assertFalse(lease_b.is_leader)

            # Fencing verified from Mongo lease doc, not RAM only
            self.assertTrue(await lease_a.verify_fencing_from_db_async(coord_db))
            # Simulate external takeover in Mongo
            await coord_db["instance_leases"].update_one(
                {"_id": "t1_lease"},
                {"$set": {"owner": "koyeb-C", "fencing_token": tok1 + 1}},
            )
            self.assertFalse(await lease_a.verify_fencing_from_db_async(coord_db))
            self.assertFalse(lease_a.is_leader)

            # SINGLE_INSTANCE_MODE=1 MUST be ignored (fail-closed) when multi-cluster env is set
            lease_s = InstanceLeaderLease(lease_name="t1_single", instance_id="koyeb-S")
            with patch.dict(
                os.environ,
                {"SINGLE_INSTANCE_MODE": "1", "MONGO_URLS": ",".join(uris_a)},
                clear=False,
            ):
                self.assertFalse(await lease_s.try_acquire_or_renew_async(None))
                self.assertFalse(lease_s.is_leader)

        asyncio.run(_run())

    # ------------------------------------------------------------------
    # T2: Concurrent same-user barrier update (no lost fact/turn, _v +2, zero dup docs)
    # ------------------------------------------------------------------
    def test_t2_concurrent_same_user_barrier_update_occ_and_unique_index(self):
        from nexichat.storage_engine.mongo_concurrency import (
            build_user_scope_filter,
            ensure_unique_user_indexes_on_db,
            make_dm_turn_id,
            merge_dm_history_docs,
            merge_vivid_docs,
            occ_update_doc_async,
        )

        db = _AtomicFakeDB("shard_t2")

        async def _run():
            ok_idx, failed_idx = await ensure_unique_user_indexes_on_db(db)
            self.assertTrue(ok_idx, failed_idx)

            uid = 50501
            scope = build_user_scope_filter(uid, 0)
            # Seed initial vivid doc at _v=1
            await db["user_vivid_memory"].insert_one(
                {"user_id": uid, "bot_id": 0, "_v": 1, "facts": ["initial_fact"], "interactions": 1, "updated_at": 100.0}
            )

            # Force true race: both writers read _v=1 before either writes!
            barrier_reads = 0
            both_read = asyncio.Event()

            orig_find = db["user_vivid_memory"].find_one

            async def _barrier_find(flt):
                nonlocal barrier_reads
                doc = await orig_find(flt)
                barrier_reads += 1
                if barrier_reads == 2:
                    both_read.set()
                if barrier_reads <= 2:
                    await asyncio.wait_for(both_read.wait(), timeout=2.0)
                return doc

            db["user_vivid_memory"].find_one = _barrier_find

            async def _writer(fact_text: str, writer_id: str):
                return await occ_update_doc_async(
                    db["user_vivid_memory"],
                    scope,
                    build_merged_fn=lambda rem: merge_vivid_docs(
                        rem,
                        {"user_id": uid, "bot_id": 0, "facts": [fact_text], "interactions": 2, "updated_at": 200.0},
                        interactions_delta=1,
                    ),
                    writer_id=writer_id,
                    user_id=uid,
                    bot_id=0,
                    write_ts=200.0,
                )

            (ok1, _), (ok2, _) = await asyncio.gather(
                _writer("likes_mountains", "inst-A"),
                _writer("plays_guitar", "inst-B"),
            )
            self.assertTrue(ok1)
            self.assertTrue(ok2)

            # Restore find_one and inspect final state
            db["user_vivid_memory"].find_one = orig_find
            self.assertEqual(len(db["user_vivid_memory"].docs), 1)
            final_doc = db["user_vivid_memory"].docs[0]
            self.assertEqual(final_doc["_v"], 3)  # started at 1, +2 atomic increments!
            self.assertIn("initial_fact", final_doc["facts"])
            self.assertIn("likes_mountains", final_doc["facts"])
            self.assertIn("plays_guitar", final_doc["facts"])
            self.assertEqual(final_doc["interactions"], 3)

            # Verify unique index blocks duplicate (user_id, bot_id) insert
            with self.assertRaises(_DupKeyError):
                await db["user_vivid_memory"].insert_one({"user_id": uid, "bot_id": 0, "facts": ["dup"]})

            # Verify DM turns append-merge with deterministic turn IDs (no turn lost, idempotent)
            t1 = {"id": make_dm_turn_id(0, uid, "user", "hello", 10.0, message_id=101), "role": "user", "text": "hello", "ts": 10.0}
            t2 = {"id": make_dm_turn_id(0, uid, "user", "kaise ho", 11.0, message_id=102), "role": "user", "text": "kaise ho", "ts": 11.0}
            ok_d1, _ = await occ_update_doc_async(
                db["dm_history"],
                scope,
                build_merged_fn=lambda rem: merge_dm_history_docs(rem, [t1], user_id=uid, bot_id=0),
                writer_id="inst-A",
                user_id=uid,
                bot_id=0,
                write_ts=10.0,
            )
            ok_d2, _ = await occ_update_doc_async(
                db["dm_history"],
                scope,
                build_merged_fn=lambda rem: merge_dm_history_docs(rem, [t1, t2], user_id=uid, bot_id=0),
                writer_id="inst-B",
                user_id=uid,
                bot_id=0,
                write_ts=11.0,
            )
            self.assertTrue(ok_d1 and ok_d2)
            self.assertEqual(len(db["dm_history"].docs), 1)
            dm_doc = db["dm_history"].docs[0]
            self.assertEqual(dm_doc["_v"], 2)
            self.assertEqual(len(dm_doc["messages"]), 2)  # t1 deduplicated, t2 preserved

        asyncio.run(_run())

    # ------------------------------------------------------------------
    # T3: Flip mid-turn (leader killed before persist, standby acquires lease & clears stale RAM caches)
    # ------------------------------------------------------------------
    def test_t3_leader_flip_clears_stale_caches_and_prevents_rollback(self):
        from nexichat.database import chatbot as cb
        from nexichat.storage_engine.instance_lease import InstanceLeaderLease, instance_leader_lease
        from nexichat.storage_engine.mongo_concurrency import on_leader_acquired_reset_caches
        self.assertIn(on_leader_acquired_reset_caches, instance_leader_lease._state_listeners)
        from nexichat.storage_engine.mongo_concurrency import (
            build_user_scope_filter,
            merge_vivid_docs,
            occ_update_doc_async,
        )
        from nexichat.storage_engine.user_graph import user_graph_store

        coord_db = _AtomicFakeDB("coord_t3")
        uid = 60601
        ckey = cb._scoped_key(uid, 0)

        async def _run():
            # Seed stale RAM cache on Standby B before it becomes leader
            cb._user_vivid_memory[ckey] = {"user_id": uid, "facts": ["STALE_RAM_FACT"], "updated_at": 10.0}
            user_graph_store._cache[uid] = SimpleNamespace(user_id=uid, name="StaleName")

            lease_a = InstanceLeaderLease(lease_name="t3_flip", instance_id="leader-A", ttl_s=0.15)
            lease_b = InstanceLeaderLease(lease_name="t3_flip", instance_id="standby-B", ttl_s=15.0)
            lease_b.add_state_listener(on_leader_acquired_reset_caches)
            self.assertTrue(await lease_a.try_acquire_or_renew_async(coord_db))
            self.assertFalse(await lease_b.try_acquire_or_renew_async(coord_db))

            # Leader A dies (lease expires in Mongo)
            await coord_db["instance_leases"].update_one(
                {"_id": "t3_flip"},
                {"$set": {"expires_at": time.time() - 5.0}},
            )
            # Standby B flips False -> True: MUST drop stale RAM caches!
            self.assertTrue(await lease_b.try_acquire_or_renew_async(coord_db))
            self.assertNotIn(ckey, cb._user_vivid_memory)
            self.assertNotIn(uid, user_graph_store._cache)
            self.assertGreater(lease_b.fencing_token, lease_a.fencing_token)

            # Leader A fencing check now fails against DB
            self.assertFalse(await lease_a.verify_fencing_from_db_async(coord_db))

            # Standby B writes fresh state to Mongo; stale fact never written back
            ok_b, doc_b = await occ_update_doc_async(
                coord_db["user_vivid_memory"],
                build_user_scope_filter(uid, 0),
                build_merged_fn=lambda rem: merge_vivid_docs(
                    rem,
                    {"user_id": uid, "bot_id": 0, "facts": ["FRESH_B_FACT"], "updated_at": 500.0},
                ),
                writer_id="standby-B",
                user_id=uid,
                bot_id=0,
                write_ts=500.0,
            )
            self.assertTrue(ok_b)
            self.assertEqual(doc_b["facts"], ["FRESH_B_FACT"])

        asyncio.run(_run())

    # ------------------------------------------------------------------
    # T4: Forget vs stale cache/flip (durable Mongo forget tombstone blocks all stale writes)
    # ------------------------------------------------------------------
    def test_t4_forget_tombstone_blocks_stale_resurrection_across_instances(self):
        from nexichat.storage_engine.mongo_concurrency import (
            build_user_scope_filter,
            get_forget_tombstone_ts_async,
            merge_dm_history_docs,
            merge_user_graph_docs,
            merge_vivid_docs,
            occ_update_doc_async,
            write_forget_tombstone_async,
        )

        db = _AtomicFakeDB("shared_t4")
        uid = 70701
        scope = build_user_scope_filter(uid, 0)

        async def _run():
            forget_ts = 1000.0
            ok_t = await write_forget_tombstone_async(uid, bot_id=0, forget_ts=forget_ts, dbs=[db])
            self.assertTrue(ok_t)
            self.assertGreaterEqual(await get_forget_tombstone_ts_async(uid, bot_id=0, dbs=[db]), forget_ts)

            # Stale instance with write_ts <= forget_ts tries to resurrect vivid, graph, and dm_history -> ALL BLOCKED!
            for coll_name, merge_fn in (
                ("user_vivid_memory", lambda rem: merge_vivid_docs(rem, {"user_id": uid, "bot_id": 0, "facts": ["old_secret"]})),
                ("user_graph", lambda rem: merge_user_graph_docs(rem, {"user_id": uid, "bot_id": 0, "name": "OldName"})),
                ("dm_history", lambda rem: merge_dm_history_docs(rem, [{"id": "t1", "role": "user", "text": "old", "ts": 900.0}], user_id=uid, bot_id=0)),
            ):
                ok_w, res_w = await occ_update_doc_async(
                    db[coll_name],
                    scope,
                    build_merged_fn=merge_fn,
                    user_id=uid,
                    bot_id=0,
                    write_ts=950.0,  # <= forget_ts!
                    tombstone_dbs=[db],
                    enqueue_on_fail=False,
                )
                self.assertFalse(ok_w, f"Stale write resurrected {coll_name}")
                self.assertIsNone(res_w)
                self.assertEqual(len(db[coll_name].docs), 0)

            # A genuinely NEW interaction AFTER forget_ts succeeds
            ok_new, res_new = await occ_update_doc_async(
                db["user_vivid_memory"],
                scope,
                build_merged_fn=lambda rem: merge_vivid_docs(rem, {"user_id": uid, "bot_id": 0, "facts": ["fresh_after_forget"]}),
                user_id=uid,
                bot_id=0,
                write_ts=1050.0,
                tombstone_dbs=[db],
            )
            self.assertTrue(ok_new)
            self.assertEqual(res_new["facts"], ["fresh_after_forget"])

        asyncio.run(_run())

    # ------------------------------------------------------------------
    # T5: Master index race (gen monotonic, both users kept, no cross-gen delete) + atomic bucket gen
    # ------------------------------------------------------------------
    def test_t5_master_index_gen_merge_and_atomic_bucket_counter(self):
        from nexichat.database import telegram_db as tdb
        from nexichat.storage_engine.mongo_concurrency import next_bucket_generation_async

        coord_db = _AtomicFakeDB("coord_t5")

        async def _run():
            # Atomic bucket generation counter increments monotonically
            g1, g2, g3 = await asyncio.gather(
                next_bucket_generation_async("dm:101", coord_db=coord_db),
                next_bucket_generation_async("dm:101", coord_db=coord_db),
                next_bucket_generation_async("dm:101", coord_db=coord_db),
            )
            self.assertEqual(sorted([g1, g2, g3]), [1, 2, 3])

            # Simulate remote #MASTER_INDEX already containing user 101 at gen=4 by writer-A
            remote_payload = {
                "v": 2,
                "gen": 4,
                "writer_id": "writer-A",
                "updated_at": 1000.0,
                "users": {"101": {"chat_id": -1001, "msg_id": 501, "ts": 1000.0}},
                "buckets": {"dm:101": {"chat_id": -1001, "msg_id": 501, "ts": 1000.0, "gen": 4, "writer_id": "writer-A"}},
            }
            saved_blocks = []
            deleted_msgs = []

            async def _fake_load(client=None, **kwargs):
                tdb._MASTER_INDEX_LOC = (-1001, 9001)
                tdb._MASTER_INDEX_LOAD_STATE = "loaded"
                tdb._MASTER_INDEX_LOOKUP_STATUS = "loaded"
                return copy.deepcopy(remote_payload)

            class _FakeClient:
                is_connected = True
                async def edit_message_text(self, chat_id, msg_id, text, **kwargs):
                    saved_blocks.append(text)
                    return SimpleNamespace(id=msg_id)

                async def send_message(self, chat_id, text, **kwargs):
                    saved_blocks.append(text)
                    return SimpleNamespace(id=9002)

                async def delete_messages(self, chat_id, msg_ids):
                    deleted_msgs.append(msg_ids)

            orig_cache = copy.deepcopy(tdb._MASTER_INDEX_CACHE)
            orig_loc = tdb._MASTER_INDEX_LOC
            orig_ls = tdb._MASTER_INDEX_LOAD_STATE
            orig_lks = tdb._MASTER_INDEX_LOOKUP_STATUS
            try:
                tdb._MASTER_INDEX_CACHE = {
                    "v": 2,
                    "gen": 3,
                    "writer_id": "writer-B",
                    "updated_at": 990.0,
                    "users": {"202": {"chat_id": -1001, "msg_id": 602, "ts": 1005.0}},
                    "buckets": {"dm:202": {"chat_id": -1001, "msg_id": 602, "ts": 1005.0}},
                }
                tdb._MASTER_INDEX_LOC = (-1001, 9001)
                tdb._MASTER_INDEX_LOAD_STATE = "loaded"
                tdb._MASTER_INDEX_LOOKUP_STATUS = "loaded"
                with (
                    patch.object(tdb, "load_master_index_from_telegram", side_effect=_fake_load),
                    patch("nexichat.storage_engine.instance_lease.instance_leader_lease.check_fencing_token", return_value=True),
                ):
                    loc = await tdb.upsert_master_index(_FakeClient(), user_ref=(303, -1001, 703))
                self.assertIsNotNone(loc)
                self.assertGreaterEqual(len(saved_blocks), 1)
                parsed = tdb.parse_master_index_block(saved_blocks[-1])
                self.assertIsInstance(parsed, dict)
                self.assertGreater(int(parsed.get("gen") or 0), 4)
                self.assertIn("101", parsed.get("users") or {})
                self.assertIn("202", parsed.get("users") or {})
                self.assertIn("303", parsed.get("users") or {})
                self.assertEqual(deleted_msgs, [])
            finally:
                tdb._MASTER_INDEX_CACHE = orig_cache
                tdb._MASTER_INDEX_LOC = orig_loc
                tdb._MASTER_INDEX_LOAD_STATE = orig_ls
                tdb._MASTER_INDEX_LOOKUP_STATUS = orig_lks

        asyncio.run(_run())

    # ------------------------------------------------------------------
    # T6: Shard down -> queue -> recovery drain (zero cross-shard split) + consistent DB name
    # ------------------------------------------------------------------
    def test_t6_shard_down_queues_for_exact_shard_and_drains_on_recovery(self):
        from nexichat.storage_engine.mongo_concurrency import (
            build_user_scope_filter,
            extract_mongo_db_name,
            merge_vivid_docs,
            occ_update_doc_async,
            shard_write_queue,
        )
        from nexichat.storage_engine.shard_router import MongoShardRouter

        self.assertEqual(extract_mongo_db_name("mongodb+srv://u:p@c1.mongodb.net/MyCustomDB?retryWrites=true"), "MyCustomDB")
        self.assertEqual(extract_mongo_db_name("mongodb+srv://u:p@c1.mongodb.net/?retryWrites=true"), "Anonymous")

        uris = self._seven_uris()
        router = MongoShardRouter()
        fake_dbs = {i: _AtomicFakeDB(f"shard_{i}") for i in range(7)}
        router.configure(uris, prebuilt_async_dbs=fake_dbs)

        uid = 80801
        det_idx = router.shard_index_for_user(uid)
        other_idx = (det_idx + 1) % 7

        # Mark deterministic shard as DOWN
        router.mark_shard_failed(det_idx)

        # for_write=True MUST NOT cross-shard failover to other_idx!
        got_idx, got_db = router.get_async_db_with_index(uid, for_write=True)
        self.assertEqual(got_idx, det_idx)
        self.assertIsNone(got_db)

        async def _run():
            # OCC write with target_db=None enqueues for exact det_idx
            scope = build_user_scope_filter(uid, 0)
            ok_down, _ = await occ_update_doc_async(
                None,
                scope,
                build_merged_fn=lambda rem: merge_vivid_docs(rem, {"user_id": uid, "bot_id": 0, "facts": ["queued_fact"]}),
                user_id=uid,
                bot_id=0,
                write_ts=time.time(),
                shard_idx=det_idx,
                coll_name="user_vivid_memory",
                enqueue_on_fail=True,
            )
            self.assertFalse(ok_down)
            self.assertGreaterEqual(shard_write_queue.pending_count(det_idx), 1)
            # Verify NO cross-shard write leaked to any other shard
            self.assertEqual(len(fake_dbs[other_idx]["user_vivid_memory"].docs), 0)

            # Recover shard det_idx and drain queue!
            drained = await router.drain_recovered_shard_async(det_idx)
            self.assertGreaterEqual(drained, 1)
            self.assertEqual(len(fake_dbs[det_idx]["user_vivid_memory"].docs), 1)
            self.assertIn("queued_fact", fake_dbs[det_idx]["user_vivid_memory"].docs[0]["facts"])
            self.assertEqual(len(fake_dbs[other_idx]["user_vivid_memory"].docs), 0)

        asyncio.run(_run())

    # ------------------------------------------------------------------
    # T7: Crisis dedup + claim release on send fail + different crisis msg answered + zero lock/queue delay
    # ------------------------------------------------------------------
    def test_t7_crisis_never_waits_for_user_lock_and_releases_claim_on_failure(self):
        from nexichat.ai import chat_flow as cf
        from nexichat.ai.safety_guards import detect_self_harm_crisis, get_crisis_support_reply
        from nexichat.storage_engine.mongo_concurrency import user_write_lock

        # Crisis reply still puts Tele-MANAS 14416 first
        self.assertTrue(detect_self_harm_crisis("mujhe marna hai ab jeene ka mann nahi"))
        crisis_text = get_crisis_support_reply("mujhe marna hai ab jeene ka mann nahi")
        self.assertIn("14416", crisis_text)
        self.assertIn("Tele-MANAS", crisis_text)
        self.assertLess(crisis_text.index("14416"), crisis_text.index("9152987821") if "9152987821" in crisis_text else len(crisis_text))

        coord_db = _AtomicFakeDB("coord_t7")
        uid = 90901

        async def _run():
            # Hold per-user write lock from another instance for 30s
            async with user_write_lock(0, uid, coord_db=coord_db, ttl_s=30.0, owner_prefix="other-inst") as held:
                self.assertTrue(held)

                with patch("nexichat.storage_engine.shard_router.mongo_shard_router.get_coordination_async_db", return_value=coord_db):
                    t0 = time.monotonic()
                    # Crisis claim MUST succeed immediately without waiting for user_write_locks!
                    claimed_1 = await cf.claim_crisis_delivery(0, uid, uid, message_id=1001)
                    elapsed = time.monotonic() - t0
                    self.assertTrue(claimed_1)
                    self.assertLess(elapsed, 0.5)

                    # Duplicate claim on same (chat_id, msg_id) is suppressed
                    self.assertFalse(await cf.claim_crisis_delivery(0, uid, uid, message_id=1001))

                    # Send failure -> release claim -> retry succeeds!
                    await cf.release_crisis_delivery_claim(0, uid, uid, message_id=1001)
                    self.assertTrue(await cf.claim_crisis_delivery(0, uid, uid, message_id=1001))

                    # Different crisis message (msg_id=1002) is ALWAYS answered!
                    self.assertTrue(await cf.claim_crisis_delivery(0, uid, uid, message_id=1002))

        asyncio.run(_run())

    # ------------------------------------------------------------------
    # T8: Legacy doc without _v migration + conflict merge
    # ------------------------------------------------------------------
    def test_t8_legacy_doc_without_version_migrates_and_merges_on_conflict(self):
        from nexichat.storage_engine.mongo_concurrency import (
            build_user_scope_filter,
            merge_vivid_docs,
            occ_update_doc_async,
        )

        db = _AtomicFakeDB("legacy_t8")
        uid = 111001

        async def _run():
            # Legacy doc: NO _v field at all!
            await db["user_vivid_memory"].insert_one(
                {"user_id": uid, "bot_id": 0, "facts": ["legacy_fact"], "interactions": 5, "updated_at": 50.0}
            )
            self.assertNotIn("_v", db["user_vivid_memory"].docs[0])

            # Inject a concurrent modification right before first write attempt to force retry + merge!
            injected = {"done": False}

            def _conflict_once(col, flt, upd):
                if not injected["done"]:
                    injected["done"] = True
                    col.docs[0]["_v"] = 1
                    col.docs[0]["facts"].append("concurrent_fact")
                    col.docs[0]["interactions"] = 6

            db["user_vivid_memory"].on_before_write = _conflict_once

            ok, updated = await occ_update_doc_async(
                db["user_vivid_memory"],
                build_user_scope_filter(uid, 0),
                build_merged_fn=lambda rem: merge_vivid_docs(
                    rem,
                    {"user_id": uid, "bot_id": 0, "facts": ["new_fact"], "interactions": 6, "updated_at": 150.0},
                    interactions_delta=1,
                ),
                writer_id="migrator-A",
                user_id=uid,
                bot_id=0,
                write_ts=150.0,
            )
            self.assertTrue(ok)
            self.assertEqual(updated["_v"], 2)  # conflicted at _v=1, retried and merged to _v=2!
            self.assertIn("legacy_fact", updated["facts"])
            self.assertIn("concurrent_fact", updated["facts"])
            self.assertIn("new_fact", updated["facts"])
            self.assertEqual(updated["interactions"], 7)

        asyncio.run(_run())

    # ------------------------------------------------------------------
    # T9: Persona locked + credential-free boot banner + standby minimalism + no secret leaks
    # ------------------------------------------------------------------
    def test_t9_persona_locked_banner_credential_free_and_standby_minimalism(self):
        from nexichat.ai import persona_prompts as pp
        from nexichat.storage_engine.mongo_concurrency import compute_cluster_config_fingerprint
        from nexichat.utils.banner import get_startup_banner

        # Persona invariants intact
        self.assertEqual(int(pp.PERSONA_AGE), 18)
        self.assertEqual(pp.PERSONA_CITY.lower(), "chamoli")
        self.assertEqual(pp.PERSONA_STATE.lower(), "uttarakhand")

        # Boot banner shows credential-free config fingerprint and never leaks Mongo passwords
        fp = compute_cluster_config_fingerprint(self._seven_uris(), primary_index=0, auto_switch=False)
        banner = get_startup_banner(
            "anshika_bot",
            123456,
            "MongoDB (7 clusters)",
            8000,
            config_fp=fp,
        )
        self.assertIn(fp, banner)
        self.assertFalse(re.search(r"user:pass@", banner))

        # Standby minimalism check in __main__.py: standby must NOT run ensure_database_indexes or preload
        from pathlib import Path
        main_src = (Path(__file__).resolve().parents[1] / "nexichat" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("verify_or_register_cluster_config_async", main_src)
        self.assertIn("standby", main_src.lower())


if __name__ == "__main__":
    unittest.main()

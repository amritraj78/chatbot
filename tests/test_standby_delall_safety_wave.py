"""Behavioural & census acceptance tests for Standby Duplicate + Delall Safety Wave."""

from __future__ import annotations

import ast
import asyncio
import importlib
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _collect_decorated_handlers(root: Path) -> list[tuple[str, str]]:
    """AST-scan nexichat/ for every @(nexichat|app|Client).on_* decorated handler."""
    results: list[tuple[str, str]] = []
    for py_file in sorted((root / "nexichat").rglob("*.py")):
        rel = py_file.relative_to(root)
        mod_name = ".".join(rel.with_suffix("").parts)
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
                continue
            for dec in node.decorator_list:
                if (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr.startswith("on_")
                    and isinstance(dec.func.value, ast.Name)
                    and dec.func.value.id in ("nexichat", "app", "Client")
                ):
                    results.append((mod_name, node.name))
                    break
    return results


class TestStandbyAndDelallSafetyWave(unittest.TestCase):
    """Live-caller tests for handler-level leader gating, 0s lease-loss, delall safety, crisis dedup, and group-tag."""

    def test_01_census_all_handlers_leader_gated(self):
        """Census test: 100% of @(nexichat|app|Client).on_* handlers across nexichat/ must carry _nexi_leader_gated=True."""
        import nexichat  # noqa: F401 — installs central gate on Client & nexichat

        handlers = _collect_decorated_handlers(REPO_ROOT)
        self.assertGreaterEqual(len(handlers), 200, f"Expected >=200 decorated handlers, found {len(handlers)}")

        ungated: list[str] = []
        checked = 0
        for mod_name, fn_name in handlers:
            mod = importlib.import_module(mod_name)
            fn = getattr(mod, fn_name, None)
            if fn is None:
                continue
            checked += 1
            if getattr(fn, "_nexi_leader_gated", False) is not True:
                ungated.append(f"{mod_name}.{fn_name}")

        self.assertGreaterEqual(checked, 200)
        self.assertEqual(ungated, [], f"Ungated handlers found by census: {ungated[:10]}")

        # Negative proof: an unwrapped function fails the census check
        async def _unwrapped_dummy(c, m):
            return "ran"

        self.assertFalse(getattr(_unwrapped_dummy, "_nexi_leader_gated", False))

    def test_02_standby_blocks_side_effects_across_handler_types(self):
        """Standby must block command, callback, game, reaction, welcome, afk, chatbot, and clone handlers BEFORE any side-effects."""
        from pyrogram.enums import ChatType
        from nexichat.modules.clones import clone as mod_clone
        from nexichat.modules.chat import reaction as mod_react
        from nexichat.modules.chat import welcome as mod_welcome
        from nexichat.modules.chat import afk as mod_afk
        from nexichat.modules.chat import chatbot as mod_chat
        from nexichat.modules.chat import games as mod_games
        from nexichat.modules.system import callback as mod_cb

        async def _run():
            reply_mock = AsyncMock()
            send_mock = AsyncMock()
            answer_mock = AsyncMock()
            dice_mock = AsyncMock()
            msg = SimpleNamespace(
                chat=SimpleNamespace(id=-100555111, type=ChatType.SUPERGROUP),
                from_user=SimpleNamespace(id=int(mod_clone.OWNER_ID), first_name="Owner", is_bot=False),
                text="/delallclone HAAN SAB MITAO",
                command=["delallclone", "HAAN", "SAB", "MITAO"],
                id=7001,
                reply_text=reply_mock,
                react=AsyncMock(),
                new_chat_members=[SimpleNamespace(id=9991, first_name="NewUser", is_bot=False)],
            )
            cb_query = SimpleNamespace(
                id="cbq-7001",
                data="HELP_MAIN",
                from_user=msg.from_user,
                message=msg,
                answer=answer_mock,
            )
            cli = SimpleNamespace(
                id=12345,
                me=SimpleNamespace(id=12345, username="anshika_bot", is_bot=True),
                send_message=send_mock,
                send_reaction=AsyncMock(),
                send_dice=dice_mock,
            )

            with (
                patch("nexichat.utils.tg_compat.is_instance_leader_for_reply", return_value=False),
                patch.object(mod_clone, "safe_reply_text", new=AsyncMock()) as clone_reply,
                patch.object(mod_clone, "_purge_all_clones_of_kind", new=AsyncMock()) as purge_spy,
                self.assertLogs("nexichat.modules.clones.clone", level="INFO") as cm,
            ):
                await mod_clone.delete_all_cloned_bots(cli, msg)
                await mod_clone.delete_all_user_clones_cmd(cli, msg)
                clone_reply.assert_not_awaited()
                purge_spy.assert_not_awaited()
                self.assertTrue(any("gate_reject gate=leader_standby" in line for line in cm.output))

            # Every named handler category MUST exist (no silent skip) and execute 0 side-effects on standby
            with patch("nexichat.utils.tg_compat.is_instance_leader_for_reply", return_value=False):
                for mod, fn_name, payload in (
                    (mod_react, "auto_react_handler", msg),
                    (mod_welcome, "new_member_welcome", msg),
                    (mod_afk, "afk_command", msg),
                    (mod_chat, "auto_chatbot_listener", msg),
                    (mod_games, "interactive_dice_match", msg),
                    (mod_cb, "cb_handler", cb_query),
                ):
                    fn = getattr(mod, fn_name, None)
                    self.assertIsNotNone(fn, f"Handler {mod.__name__}.{fn_name} missing!")
                    res = await fn(cli, payload)
                    self.assertIsNone(res)
            reply_mock.assert_not_awaited()
            send_mock.assert_not_awaited()
            answer_mock.assert_not_awaited()
            dice_mock.assert_not_awaited()
            cli.send_reaction.assert_not_awaited()

        asyncio.run(_run())

    def test_03_crisis_never_suppressed_and_zero_duplicate(self):
        """Tele-MANAS 14416 crisis reply is NEVER suppressed on standby AND never duplicates across leader + standby."""
        from nexichat.ai import chat_flow

        async def _run():
            chat_flow._last_crisis_reply_ts.clear()
            chat_flow._last_crisis_msg_ids.clear()
            claimed_ids: set[str] = set()
            sent_texts: list[str] = []

            class _AtomicClaimsColl:
                async def find_one_and_update(self, filt, upd, upsert=False, return_document=True):
                    cid = filt["_id"]
                    if cid in claimed_ids:
                        raise RuntimeError("E11000 duplicate key error collection: crisis_delivery_claims")
                    claimed_ids.add(cid)
                    return {"_id": cid}

            class _FakeMongoDB(dict):
                pass

            fake_db = _FakeMongoDB({"crisis_delivery_claims": _AtomicClaimsColl()})

            async def _fake_send(client, chat_id, text, **kwargs):
                self.assertTrue(kwargs.get("allow_standby"), "Crisis reply must pass allow_standby=True")
                sent_texts.append(text)
                return SimpleNamespace(id=len(sent_texts))

            async def _fake_reply(message, text, **kwargs):
                self.assertTrue(kwargs.get("allow_standby"), "Crisis reply must pass allow_standby=True")
                sent_texts.append(text)
                return SimpleNamespace(id=len(sent_texts))

            msg = SimpleNamespace(
                id=9191,
                chat=SimpleNamespace(id=505050),
                from_user=SimpleNamespace(id=505050),
                text="i want to kill myself",
            )
            cli = SimpleNamespace(id=888001, me=SimpleNamespace(id=888001, is_bot=True))

            with (
                patch("nexichat.utils.tg_compat.is_instance_leader_for_reply", return_value=False),
                patch.object(chat_flow, "safe_send_message", side_effect=_fake_send),
                patch.object(chat_flow, "safe_reply_text", side_effect=_fake_reply),
                patch("nexichat.db", fake_db),
            ):
                # 1. Standby (even when no leader active) MUST still deliver Tele-MANAS 14416
                delivered_1 = await chat_flow.send_immediate_crisis_reply(
                    cli, msg, "i want to kill myself", bot_id=888001, is_private=True
                )
                self.assertTrue(delivered_1)
                self.assertEqual(len(sent_texts), 1)
                self.assertIn("14416", sent_texts[0])

                # 2. Second instance (clear RAM cache to simulate separate process sharing MongoDB) MUST NOT duplicate
                chat_flow._last_crisis_reply_ts.clear()
                chat_flow._last_crisis_msg_ids.clear()
                delivered_2 = await chat_flow.send_immediate_crisis_reply(
                    cli, msg, "i want to kill myself", bot_id=888001, is_private=True
                )
                self.assertFalse(delivered_2)
                self.assertEqual(len(sent_texts), 1, "Crisis reply must never duplicate across leader + standby")

        asyncio.run(_run())

    def test_04_instant_lease_loss_notification_and_typing_abort(self):
        """Lease loss must trigger state listeners immediately (<0.05s, not 30s) and abort typing immediately."""
        from nexichat.storage_engine.instance_lease import InstanceLeaderLease
        from nexichat.ai import chat_flow

        events: list[tuple[bool, float]] = []
        lease = InstanceLeaderLease(lease_name="test_instant_loss", ttl_s=30.0, instance_id="inst-a")
        lease.add_state_listener(lambda is_l: events.append((is_l, time.monotonic())))

        with patch.object(InstanceLeaderLease, "_allow_in_memory_self_elect", return_value=True):
            self.assertTrue(lease.try_acquire_or_renew(None))
            self.assertEqual(len(events), 1)
            self.assertTrue(events[0][0])

            # 1. Immediate push on force_step_down
            t0 = time.monotonic()
            lease.force_step_down("simulated_disconnect")
            self.assertEqual(len(events), 2)
            self.assertFalse(events[1][0])
            self.assertLess(events[1][1] - t0, 0.05)

            # 2. Immediate push on DB error
            self.assertTrue(lease.try_acquire_or_renew(None))
            t1 = time.monotonic()
            lease._handle_db_error(RuntimeError("mongo socket closed"))
            self.assertFalse(lease.is_leader)
            self.assertFalse(events[-1][0])
            self.assertLess(events[-1][1] - t1, 0.05)

            # 3. Immediate push on TTL expiry check
            self.assertTrue(lease.try_acquire_or_renew(None))
            lease._last_renewed_mono -= 100.0
            t2 = time.monotonic()
            self.assertFalse(lease.is_leader)
            self.assertFalse(events[-1][0])
            self.assertLess(events[-1][1] - t2, 0.05)

        # 4. Typing indicator aborts immediately when leadership flips False
        async def _run_typing():
            leader_flag = {"val": True}
            cli = SimpleNamespace(send_chat_action=AsyncMock())

            async def _flip_soon():
                await asyncio.sleep(0.05)
                leader_flag["val"] = False

            with patch("nexichat.utils.tg_compat.is_instance_leader_for_reply", side_effect=lambda: leader_flag["val"]):
                t_start = time.monotonic()
                flipper = asyncio.create_task(_flip_soon())
                await chat_flow.run_typing_indicator(cli, 12345, duration_s=5.0)
                await flipper
                elapsed = time.monotonic() - t_start
                self.assertLess(elapsed, 0.5, f"Typing indicator did not abort immediately on lease loss ({elapsed:.2f}s)")

        asyncio.run(_run_typing())

    def test_05_delall_leader_owner_confirm_and_verified_counts(self):
        """Delall requires leader + owner + confirmation phrase, and fails honestly on deleted_count None or 0."""
        import nexichat
        from pyrogram.enums import ChatType
        from nexichat.modules.clones import clone as mod_clone

        async def _run():
            mod_clone._DELALL_PENDING_CONFIRM.clear()
            owner_id = int(mod_clone.OWNER_ID)

            def _mk_msg(uid: int, text: str):
                parts = text.lstrip("/").split()
                return SimpleNamespace(
                    chat=SimpleNamespace(id=uid, type=ChatType.PRIVATE),
                    from_user=SimpleNamespace(id=uid, first_name="U", is_bot=False),
                    command=parts,
                    text=text,
                )

            # 1. Non-owner is silently rejected even with confirmation phrase
            fake_db = nexichat.InMemoryCollection()
            await fake_db.insert_one({"bot_id": 70001, "user_id": 99999, "name": "B1"})
            replies: list[str] = []
            edits: list[str] = []
            with (
                patch.object(mod_clone, "clonebotdb", fake_db),
                patch.object(mod_clone, "cloneownerdb", nexichat.InMemoryCollection()),
                patch.object(mod_clone, "safe_reply_text", side_effect=lambda m, t, **kw: replies.append(t) or SimpleNamespace()),
                patch.object(mod_clone, "safe_edit_text", side_effect=lambda m, t, **kw: edits.append(t)),
            ):
                await mod_clone.delete_all_cloned_bots(SimpleNamespace(), _mk_msg(owner_id + 1, "/delallclone HAAN SAB MITAO"))
                self.assertEqual(len(replies), 0)
                self.assertEqual(await fake_db.count_documents({}), 1)

                # 2. Owner without confirmation -> shows kya/kitna/phrase, deletes ZERO
                await mod_clone.delete_all_cloned_bots(SimpleNamespace(), _mk_msg(owner_id, "/delallclone"))
                self.assertEqual(len(replies), 1)
                self.assertIn("Kya mitega", replies[0])
                self.assertIn("Kitna mitega", replies[0])
                self.assertIn("HAAN SAB MITAO", replies[0])
                self.assertEqual(await fake_db.count_documents({}), 1)

                # 3. Owner with wrong phrase -> still deletes ZERO
                await mod_clone.delete_all_cloned_bots(SimpleNamespace(), _mk_msg(owner_id, "/delallclone maybe"))
                self.assertEqual(await fake_db.count_documents({}), 1)

            # 4. deleted_count=None and deleted_count=0 MUST report failure (never false success)
            for fake_dc in (None, 0):
                mod_clone._DELALL_PENDING_CONFIRM.clear()
                replies.clear()
                edits.clear()

                class _BadDeleteColl:
                    async def count_documents(self, q):
                        return 1

                    def find(self, q=None):
                        class _Cur:
                            async def to_list(self, length=None):
                                return [{"_id": "doc_1", "bot_id": 70002, "user_id": 55555}]
                        return _Cur()

                    async def delete_many(self, q, _dc=fake_dc):
                        return SimpleNamespace(deleted_count=_dc)

                    async def delete_one(self, q, _dc=fake_dc):
                        return SimpleNamespace(deleted_count=_dc)

                with (
                    patch.object(mod_clone, "clonebotdb", _BadDeleteColl()),
                    patch.object(mod_clone, "cloneownerdb", nexichat.InMemoryCollection()),
                    patch.object(mod_clone, "delete_clone_owner", new=AsyncMock()),
                    patch.object(mod_clone, "safe_reply_text", side_effect=lambda m, t, **kw: replies.append(t) or SimpleNamespace()),
                    patch.object(mod_clone, "safe_edit_text", side_effect=lambda m, t, **kw: edits.append(t)),
                ):
                    await mod_clone.delete_all_cloned_bots(SimpleNamespace(), _mk_msg(owner_id, "/delallclone"))
                    await mod_clone.delete_all_cloned_bots(SimpleNamespace(), _mk_msg(owner_id, "/delallclone HAAN SAB MITAO"))
                    self.assertTrue(edits, f"Expected edit message for deleted_count={fake_dc}")
                    self.assertIn("failed", edits[-1].lower())
                    self.assertNotIn("deleted successfully", edits[-1].lower())

            # 5. /delallidclone also requires owner + 2-step confirmation (deletes 0 on first call)
            mod_clone._DELALL_PENDING_CONFIRM.clear()
            replies.clear()
            id_db = nexichat.InMemoryCollection()
            await id_db.insert_one({"user_id": 91001, "cloned_by": 77777, "name": "ID1"})
            with (
                patch.object(mod_clone, "cloneuserdb", id_db),
                patch.object(mod_clone, "cloneownerdb", nexichat.InMemoryCollection()),
                patch.object(mod_clone, "safe_reply_text", side_effect=lambda m, t, **kw: replies.append(t) or SimpleNamespace()),
            ):
                await mod_clone.delete_all_user_clones_cmd(SimpleNamespace(), _mk_msg(owner_id, "/delallidclone"))
                self.assertEqual(len(replies), 1)
                self.assertIn("HAAN SAB MITAO", replies[0])
                self.assertEqual(await id_db.count_documents({}), 1)

        asyncio.run(_run())

    def test_06_delall_toctou_snapshot_and_dual_field_owner_protection(self):
        """Mid-purge newly inserted row survives (TOCTOU guard) and dual-field ID check prevents cross-user deletion."""
        import nexichat
        from nexichat.modules.clones import clone as mod_clone

        async def _run():
            # 1. TOCTOU test: insert a new clone row mid-purge while stopping clone 81001
            fake_db = nexichat.InMemoryCollection()
            await fake_db.insert_one({"bot_id": 81001, "user_id": 1111, "name": "OldBot"})

            async def _stop_and_insert_concurrent_row():
                # Same or new bot_id created mid-purge gets a fresh _id not in snapshot
                await fake_db.insert_one({"bot_id": 81001, "user_id": 2222, "name": "NewConcurrentBot"})
                await fake_db.insert_one({"bot_id": 81002, "user_id": 3333, "name": "BrandNewBot"})

            mod_clone.CLONE_CLIENTS[81001] = SimpleNamespace(stop=_stop_and_insert_concurrent_row)
            try:
                with patch.object(mod_clone, "delete_clone_owner", new=AsyncMock()):
                    rep = await mod_clone._purge_all_clones_of_kind(
                        "bot",
                        coll=fake_db,
                        owner_coll=nexichat.InMemoryCollection(),
                        stats_dict={},
                    )
                self.assertEqual(rep["failed"], 0, f"Unexpected errors: {rep['errors']}")
                self.assertEqual(rep["verified_deleted"], 1)
                remaining = await fake_db.find().to_list(length=10)
                remaining_names = {d["name"] for d in remaining}
                self.assertNotIn("OldBot", remaining_names)
                self.assertIn("NewConcurrentBot", remaining_names, "TOCTOU guard failed: mid-purge row was deleted!")
                self.assertIn("BrandNewBot", remaining_names, "TOCTOU guard failed: concurrent new row was deleted!")
            finally:
                mod_clone.CLONE_CLIENTS.pop(81001, None)

            # 2. Dual-field ID check: purging with expected_owner_id=1111 must NEVER delete user 2222's clone
            db2 = nexichat.InMemoryCollection()
            await db2.insert_one({"bot_id": 82001, "user_id": 2222, "name": "OtherUserBot"})
            with patch.object(mod_clone, "delete_clone_owner", new=AsyncMock()):
                res = await mod_clone.purge_clone_runtime_and_data(
                    "bot",
                    82001,
                    stop_client=False,
                    delete_db_record=True,
                    db_coll=db2,
                    expected_owner_id=1111,
                    require_db_delete_verify=True,
                )
            self.assertFalse(res["db_deleted"])
            self.assertIn("db:zero_deleted", res["errors"])
            self.assertIsNotNone(await db2.find_one({"bot_id": 82001, "user_id": 2222}), "Another user's clone was deleted!")

        asyncio.run(_run())

    def test_07_group_tag_leader_replies_standby_zero_duplicate(self):
        """Group-tag (@mention / name trigger): leader replies normally, standby produces zero duplicate."""
        from pyrogram.enums import ChatType
        from nexichat.modules.chat import chatbot as mod_chat

        async def _run():
            msg = SimpleNamespace(
                id=445566,
                chat=SimpleNamespace(id=-100777888, type=ChatType.SUPERGROUP, title="Friends"),
                from_user=SimpleNamespace(id=334455, first_name="Aman", username="aman", is_bot=False),
                text="@anshika_bot kya kar rahi ho?",
                caption=None,
                sticker=None,
                reply_to_message=None,
                entities=[],
                service=False,
                reply_text=AsyncMock(),
            )
            cli = SimpleNamespace(
                id=990011,
                me=SimpleNamespace(id=990011, username="anshika_bot", first_name="Anshika", is_bot=True),
                send_message=AsyncMock(),
                send_chat_action=AsyncMock(),
            )

            # 1. Standby -> blocked at central leader gate before entering chatbot_reply body
            with (
                patch("nexichat.utils.tg_compat.is_instance_leader_for_reply", return_value=False),
                patch.object(mod_chat, "safe_get_me", new=AsyncMock(return_value=cli.me)) as get_me_spy,
                patch.object(mod_chat, "safe_reply_text", new=AsyncMock()) as reply_spy,
            ):
                await mod_chat.auto_chatbot_listener(cli, msg)
                get_me_spy.assert_not_awaited()
                reply_spy.assert_not_awaited()
                msg.reply_text.assert_not_awaited()
                cli.send_message.assert_not_awaited()

            # 2. Leader -> passes central leader gate and invokes group-tag handling
            with (
                patch("nexichat.utils.tg_compat.is_instance_leader_for_reply", return_value=True),
                patch.object(mod_chat, "safe_get_me", new=AsyncMock(return_value=cli.me)) as get_me_spy_leader,
                patch.object(mod_chat, "is_chatbot_enabled", new=AsyncMock(return_value=True)),
                patch.object(mod_chat, "_schedule_or_reply_group", new=AsyncMock(), create=True),
            ):
                # Calling chatbot_reply on leader must enter body (safe_get_me called)
                try:
                    await mod_chat.auto_chatbot_listener(cli, msg)
                except Exception:
                    pass
                get_me_spy_leader.assert_awaited()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()

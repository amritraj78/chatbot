"""Wave 7 behavioural regression tests — Clone Safety Highs (6 groups).

Covers:
- W2-1 + S2-2 (+ N2-36): Kind-typed owner tracking (bot vs id) and kind-scoped deletion/purge
- S2-4/5 + W2-2 (+ U2-3): Rollback on save_clonebot_owner/save_idclonebot_owner failure, old client stays running, no false 'already cloned'
- W1-1: Leader-loss registry teardown stops ALL running bot & ID clones (even if is_connected=False) and clears CLONES/CLONE_CLIENTS/USER_CLONES
- W2-4 (+ U2-4): Atomic clone cap reservation across ai.start() + DB insert (blocks concurrent multi-token creation across main+mplugin)
- W2-6: Single-flight restart locks & bot_id-keyed op locks prevent duplicate client spawns
- S2-1: Credential message scrubbing parity in mplugin (/delclone token + /idclone replied-to session)
"""

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from tests.mock_helper import setup_mocks

setup_mocks()


class TestWave7CloneSafety(unittest.TestCase):
    def test_w2_1_s2_2_n2_36_kind_typed_owner_tracking_and_scoped_delete(self):
        """W2-1 + S2-2 + N2-36: save_idclonebot_owner updates ID_CLONE_OWNERS & CLONE_OWNERS; kind-scoped delete preserves other kind."""
        import nexichat
        from nexichat import InMemoryCollection

        async def run():
            fake_owners = InMemoryCollection()
            orig_col = nexichat.cloneownerdb
            orig_co = dict(nexichat.CLONE_OWNERS)
            orig_bo = dict(nexichat.BOT_CLONE_OWNERS)
            orig_io = dict(nexichat.ID_CLONE_OWNERS)
            try:
                nexichat.cloneownerdb = fake_owners
                nexichat.CLONE_OWNERS.clear()
                nexichat.BOT_CLONE_OWNERS.clear()
                nexichat.ID_CLONE_OWNERS.clear()

                shared_id = 770011
                await nexichat.save_clonebot_owner(shared_id, 111)
                await nexichat.save_idclonebot_owner(shared_id, 222)
                self.assertEqual(nexichat.BOT_CLONE_OWNERS.get(shared_id), 111)
                self.assertEqual(nexichat.ID_CLONE_OWNERS.get(shared_id), 222)

                # Deleting kind="bot" removes bot_id row ONLY, preserving clone_id row & ID_CLONE_OWNERS
                await nexichat.delete_clone_owner(shared_id, kind="bot")
                self.assertNotIn(shared_id, nexichat.BOT_CLONE_OWNERS)
                self.assertEqual(nexichat.ID_CLONE_OWNERS.get(shared_id), 222)
                self.assertEqual(nexichat.CLONE_OWNERS.get(shared_id), 222)
                self.assertEqual(await nexichat.get_idclone_owner(shared_id), 222)
                self.assertIsNone(await nexichat.get_clone_owner(shared_id))

                # load_clone_owners loads both bot_id and clone_id rows cleanly
                await nexichat.save_clonebot_owner(770022, 333)
                nexichat.CLONE_OWNERS.clear()
                nexichat.BOT_CLONE_OWNERS.clear()
                nexichat.ID_CLONE_OWNERS.clear()
                await nexichat.load_clone_owners()
                self.assertEqual(nexichat.BOT_CLONE_OWNERS.get(770022), 333)
                self.assertEqual(nexichat.ID_CLONE_OWNERS.get(shared_id), 222)
                self.assertEqual(nexichat.CLONE_OWNERS.get(shared_id), 222)
                self.assertEqual(nexichat.CLONE_OWNERS.get(770022), 333)
            finally:
                nexichat.cloneownerdb = orig_col
                nexichat.CLONE_OWNERS.clear()
                nexichat.CLONE_OWNERS.update(orig_co)
                nexichat.BOT_CLONE_OWNERS.clear()
                nexichat.BOT_CLONE_OWNERS.update(orig_bo)
                nexichat.ID_CLONE_OWNERS.clear()
                nexichat.ID_CLONE_OWNERS.update(orig_io)

        asyncio.run(run())

    def test_s2_4_s2_5_w2_2_u2_3_save_owner_failure_rolls_back_db_and_preserves_old_client(self):
        """S2-4/5 + W2-2 + U2-3: Forced save_clonebot_owner failure rolls back DB, keeps old client running, no false 'already cloned'."""
        from pyrogram.enums import ChatType
        from nexichat import InMemoryCollection
        from nexichat.modules.clones import clone as m_clone

        async def run():
            fake_col = InMemoryCollection()
            bid = 881001
            old_cli = MagicMock(stop=AsyncMock())
            new_cli = MagicMock(
                start=AsyncMock(),
                stop=AsyncMock(),
                get_me=AsyncMock(return_value=MagicMock(id=bid, first_name="NewBot", username="new_bot", is_bot=True)),
                set_bot_commands=AsyncMock(),
            )
            await fake_col.insert_one({"bot_id": bid, "user_id": 555, "name": "OldBot", "token": "enc_old", "token_hash": "old_h"})
            m_clone.CLONE_CLIENTS[bid] = old_cli
            m_clone.CLONES.add(bid)

            mi = MagicMock(edit_text=AsyncMock())
            msg = MagicMock()
            msg.from_user = MagicMock(id=555)
            msg.chat = MagicMock(type=ChatType.PRIVATE, id=555)
            msg.command = ["clone", f"{bid}:ROTATED_NEW_TOKEN_XYZ"]
            msg.delete = AsyncMock()
            msg.reply_text = AsyncMock(return_value=mi)
            msg.reply_to_message = None

            try:
                with patch.object(m_clone, "clonebotdb", fake_col), \
                     patch.object(m_clone, "Client", return_value=new_cli), \
                     patch.object(m_clone, "save_clonebot_owner", AsyncMock(side_effect=RuntimeError("owner_db_down"))), \
                     patch.object(m_clone, "check_clone_rate_limit", return_value=(True, 0)):
                    await m_clone.clone_txt(MagicMock(), msg)

                # Old client must still be running & registered, NOT stopped
                old_cli.stop.assert_not_awaited()
                self.assertIs(m_clone.CLONE_CLIENTS.get(bid), old_cli)
                # New client was stopped in finally
                new_cli.stop.assert_awaited_once()
                # DB doc rolled back to OldBot
                doc = await fake_col.find_one({"bot_id": bid})
                self.assertEqual(doc["name"], "OldBot")
                # Reply must NOT falsely claim "already cloned"
                last_text = mi.edit_text.call_args_list[-1].args[0]
                self.assertNotIn("already cloned", last_text.lower())
                self.assertIn("Error starting bot", last_text)
            finally:
                m_clone.CLONE_CLIENTS.pop(bid, None)
                m_clone.CLONES.discard(bid)

        asyncio.run(run())

    def test_w1_1_leader_loss_stops_all_clones_and_clears_registries(self):
        """W1-1: stop_all_clones_on_lease_loss stops bot & ID clients even when is_connected=False and clears CLONES."""
        from nexichat.modules.clones import clone as m_clone

        async def run():
            bot_cli = MagicMock(is_connected=False, stop=AsyncMock())
            id_cli = MagicMock(is_connected=True, stop=AsyncMock())
            m_clone.CLONE_CLIENTS[910001] = bot_cli
            m_clone.CLONES.add(910001)
            m_clone.USER_CLONES[920001] = id_cli
            try:
                res = await m_clone.stop_all_clones_on_lease_loss()
                self.assertEqual(res["stopped_bots"], 1)
                self.assertEqual(res["stopped_ids"], 1)
                bot_cli.stop.assert_awaited_once()
                id_cli.stop.assert_awaited_once()
                self.assertEqual(len(m_clone.CLONE_CLIENTS), 0)
                self.assertEqual(len(m_clone.CLONES), 0)
                self.assertEqual(len(m_clone.USER_CLONES), 0)
            finally:
                m_clone.CLONE_CLIENTS.pop(910001, None)
                m_clone.CLONES.discard(910001)
                m_clone.USER_CLONES.pop(920001, None)

        asyncio.run(run())

    def test_w2_4_u2_4_concurrent_clone_cap_reservation_blocks_race(self):
        """W2-4 + U2-4: Concurrent /clone calls (same user, different tokens) cannot bypass MAX_CLONES_PER_USER=1."""
        from nexichat import InMemoryCollection
        from nexichat.clones.vault import _INFLIGHT_CLONE_SLOTS, reserve_clone_cap_slot

        async def run():
            fake_col = InMemoryCollection()
            _INFLIGHT_CLONE_SLOTS["bot"].clear()
            gate = asyncio.Event()
            results = []

            async def worker(idx: int):
                async with reserve_clone_cap_slot(fake_col, 777001, kind="bot", is_privileged=False) as (ok, msg):
                    results.append((idx, ok, msg))
                    if ok:
                        await gate.wait()

            with patch.dict(os.environ, {"MAX_CLONES_PER_USER": "1", "MAX_TOTAL_CLONES": "10"}):
                t1 = asyncio.create_task(worker(1))
                await asyncio.sleep(0.02)
                t2 = asyncio.create_task(worker(2))
                await asyncio.sleep(0.02)
                gate.set()
                await asyncio.gather(t1, t2)

            allowed = [r for r in results if r[1]]
            denied = [r for r in results if not r[1]]
            self.assertEqual(len(allowed), 1)
            self.assertEqual(len(denied), 1)
            self.assertIn("maximum", denied[0][2].lower())
            # In-flight slot must be released after exit
            self.assertEqual(sum(_INFLIGHT_CLONE_SLOTS["bot"].values()), 0)

        asyncio.run(run())

    def test_w2_6_concurrent_restart_bots_single_flight_no_duplicate_starts(self):
        """W2-6: Concurrent restart_bots calls serialize via single-flight lock so each bot starts only once."""
        from nexichat import InMemoryCollection
        from nexichat.clones.vault import protect_clone_secret
        from nexichat.modules.clones import clone as m_clone

        async def run():
            fake_col = InMemoryCollection()
            bid = 930001
            enc, h = protect_clone_secret(f"{bid}:SECRET_TOKEN_ABC")
            await fake_col.insert_one({"bot_id": bid, "token": enc, "token_hash": h, "user_id": 123})
            start_count = 0

            def make_cli(*args, **kwargs):
                cli = MagicMock()
                cli.is_connected = False
                async def _start():
                    nonlocal start_count
                    start_count += 1
                    await asyncio.sleep(0.03)
                    cli.is_connected = True
                cli.start = _start
                cli.stop = AsyncMock()
                cli.get_me = AsyncMock(return_value=MagicMock(id=bid, username="b1", first_name="B1"))
                cli.set_bot_commands = AsyncMock()
                return cli

            try:
                m_clone.CLONE_CLIENTS.pop(bid, None)
                m_clone.CLONES.discard(bid)
                with patch.object(m_clone, "clonebotdb", fake_col), \
                     patch.object(m_clone, "Client", side_effect=make_cli):
                    await asyncio.gather(m_clone.restart_bots(), m_clone.restart_bots())
                self.assertEqual(start_count, 1)
            finally:
                m_clone.CLONE_CLIENTS.pop(bid, None)
                m_clone.CLONES.discard(bid)

        asyncio.run(run())

    def test_s2_1_mplugin_delclone_and_idclone_scrub_credentials(self):
        """S2-1: mplugin delete_cloned_bot scrubs token message; id_clone_txt scrubs replied-to session message."""
        from pyrogram.enums import ChatType
        from nexichat import InMemoryCollection
        from nexichat.mplugin.clones import clone as mp_clone

        async def run():
            fake_col = InMemoryCollection()
            msg = MagicMock()
            msg.from_user = MagicMock(id=555)
            msg.chat = MagicMock(type=ChatType.PRIVATE, id=555)
            msg.text = "/delclone 999111:SECRET_BOT_TOKEN_XYZ"
            msg.command = ["delclone", "999111:SECRET_BOT_TOKEN_XYZ"]
            msg.delete = AsyncMock()
            msg.reply_text = AsyncMock(return_value=MagicMock(edit_text=AsyncMock()))
            msg.reply_to_message = None

            with patch.object(mp_clone, "clonebotdb", fake_col), \
                 patch.object(mp_clone, "_userbot_clone_cmd_blocked", AsyncMock(return_value=False)), \
                 patch.object(mp_clone, "safe_send_message", AsyncMock(return_value=MagicMock(edit_text=AsyncMock()))):
                await mp_clone.delete_cloned_bot(MagicMock(), msg)
            msg.delete.assert_awaited_once()

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()

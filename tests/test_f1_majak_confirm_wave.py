"""Behavioural tests for F1 Majak Confirm & Delall Bare-Affirmative Safety Wave.

Covers live callers (`handle_stop_forget_gate`, `delete_all_cloned_bots`,
`delete_all_user_clones_cmd`) across both happy and unhappy paths:
1. Bare affirmatives ("haan", "ha", "yes", "pakka", "ok", "haan pakka",
   "haan khana khaya") NEVER confirm a pending majak forget/stop.
2. Only explicit full-intent phrases ("haan sach me bhool jao",
   "haan pakka bhool jao", "yes forget me", Devanagari equivalents, and
   explicit stop phrases) confirm and execute the stored action.
3. Pending confirm expires on the very next message OR after at most 10 minutes
   (never hours later); normal chat cancels pending immediately.
4. "majak tha" and "majak kar raha tha" cancel pending immediately with memory
   intact and zero cooldown.
5. Serious non-joke forget ("mujhe bhool jao") still runs immediately without
   confirmation (core behaviour preserved).
6. /delallclone and /delallidclone reject bare "haan" / "confirm" and require
   the explicit phrase ("HAAN SAB MITAO" / "CONFIRM DELETE ALL").
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch


def _mk_msg(chat_id: int, user_id: int, text: str, *, msg_id: int = 1, is_group: bool = False):
    chat_type = SimpleNamespace(name="SUPERGROUP" if is_group else "PRIVATE", value="supergroup" if is_group else "private")
    return SimpleNamespace(
        id=msg_id,
        text=text,
        caption=None,
        chat=SimpleNamespace(id=chat_id, type=chat_type),
        from_user=SimpleNamespace(id=user_id, first_name="TestUser", is_bot=False),
        reply_to_message=None,
    )


class TestF1MajakConfirmWave(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        from nexichat.ai import stop_forget_guard as sfg
        sfg.clear_all_pending_confirms()

    def tearDown(self) -> None:
        from nexichat.ai import stop_forget_guard as sfg
        sfg.clear_all_pending_confirms()

    async def test_01_bare_affirmatives_never_confirm_majak_forget(self):
        """After 'bhool jao 😂', bare haan/ha/yes/pakka/ok/'haan khana khaya' MUST keep memory intact."""
        from nexichat.ai import stop_forget_guard as sfg

        bare_replies = (
            "haan",
            "ha",
            "yes",
            "pakka",
            "ok",
            "haan pakka",
            "haan sach me",
            "haan khana khaya",
            "yes khana kha liya",
        )
        for idx, reply_txt in enumerate(bare_replies, start=1):
            bot_id, cid, uid = 980100 + idx, 770100 + idx, 770100 + idx
            sent = []
            forgot = []

            async def _fake_send(client, chat_id, text, _sent=sent, **kw):
                _sent.append(text)
                return SimpleNamespace(id=len(_sent))

            async def _fake_forget(user_id, *, bot_id=0, is_main_bot=False, client=None, _forgot=forgot):
                _forgot.append((user_id, bot_id))
                return {"ok": True, "failed": []}

            m1 = _mk_msg(cid, uid, "bhool jao 😂", msg_id=1000 + idx * 2)
            m2 = _mk_msg(cid, uid, reply_txt, msg_id=1001 + idx * 2)
            with patch("nexichat.ai.chat_flow.safe_send_message", side_effect=_fake_send), \
                 patch.object(sfg, "_run_forget_memory", side_effect=_fake_forget):
                h1 = await sfg.handle_stop_forget_gate(
                    SimpleNamespace(me=SimpleNamespace(id=bot_id)), m1, m1.text,
                    bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
                )
                self.assertTrue(h1)
                self.assertEqual(forgot, [])
                self.assertIsNotNone(sfg.get_pending_stop_forget_confirm(bot_id, cid, uid))
                self.assertIn("haan sach me bhool jao", sent[0].lower())

                h2 = await sfg.handle_stop_forget_gate(
                    SimpleNamespace(me=SimpleNamespace(id=bot_id)), m2, m2.text,
                    bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
                )
                self.assertFalse(h2, f"Bare reply {reply_txt!r} must NOT be treated as confirm")
                self.assertEqual(forgot, [], f"Bare reply {reply_txt!r} MUST NOT delete memory")
                self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, cid, uid))
                self.assertIsNone(
                    sfg.get_pending_stop_forget_confirm(bot_id, cid, uid),
                    f"Pending must clear immediately after {reply_txt!r}",
                )

    async def test_02_explicit_full_phrase_confirms_majak_forget_and_stop(self):
        """Explicit phrases ('haan sach me bhool jao', 'haan pakka bhool jao', 'yes forget me') delete memory."""
        from nexichat.ai import stop_forget_guard as sfg

        confirm_phrases = (
            "haan sach me bhool jao",
            "haan pakka bhool jao",
            "yes forget me",
            "हाँ सच में भूल जाओ",
        )
        for idx, phrase in enumerate(confirm_phrases, start=1):
            bot_id, cid, uid = 980200 + idx, 770200 + idx, 770200 + idx
            sent = []
            forgot = []

            async def _fake_send(client, chat_id, text, _sent=sent, **kw):
                _sent.append(text)
                return SimpleNamespace(id=len(_sent))

            async def _fake_forget(user_id, *, bot_id=0, is_main_bot=False, client=None, _forgot=forgot):
                _forgot.append((user_id, bot_id))
                return {"ok": True, "failed": []}

            m1 = _mk_msg(cid, uid, "bhool jao 😂", msg_id=2000 + idx * 2)
            m2 = _mk_msg(cid, uid, phrase, msg_id=2001 + idx * 2)
            with patch("nexichat.ai.chat_flow.safe_send_message", side_effect=_fake_send), \
                 patch.object(sfg, "_run_forget_memory", side_effect=_fake_forget), \
                 patch.dict("nexichat.ai.chat_flow.TIMING_CONFIG", {"debounce_quiet_s": 0.0}):
                await sfg.handle_stop_forget_gate(
                    SimpleNamespace(me=SimpleNamespace(id=bot_id)), m1, m1.text,
                    bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
                )
                self.assertEqual(forgot, [])

                h2 = await sfg.handle_stop_forget_gate(
                    SimpleNamespace(me=SimpleNamespace(id=bot_id)), m2, m2.text,
                    bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
                )
                self.assertTrue(h2, f"Explicit phrase {phrase!r} must confirm forget")
                self.assertEqual(len(forgot), 1, f"Explicit phrase {phrase!r} must execute forget")

        # Stop-only majak confirmed with "haan sach me baat mat karo" (not misclassified as cancel!)
        bot_id, cid, uid = 980299, 770299, 770299
        sent = []

        async def _fake_send_stop(client, chat_id, text, **kw):
            sent.append(text)
            return SimpleNamespace(id=len(sent))

        try:
            with patch("nexichat.ai.chat_flow.safe_send_message", side_effect=_fake_send_stop):
                m1 = _mk_msg(cid, uid, "baat mat karo 😂", msg_id=2991)
                m2 = _mk_msg(cid, uid, "haan sach me baat mat karo", msg_id=2992)
                await sfg.handle_stop_forget_gate(
                    SimpleNamespace(me=SimpleNamespace(id=bot_id)), m1, m1.text,
                    bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
                )
                self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, cid, uid))
                h2 = await sfg.handle_stop_forget_gate(
                    SimpleNamespace(me=SimpleNamespace(id=bot_id)), m2, m2.text,
                    bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
                )
                self.assertTrue(h2)
                self.assertTrue(sfg.is_user_stop_cooldown_active(bot_id, cid, uid))
                self.assertEqual(len(sent), 1, "Confirmed stop must stay silent")
        finally:
            sfg.clear_user_stop_cooldown(bot_id, cid, uid)

    async def test_03_unhappy_joke_or_negative_confirm_does_not_delete(self):
        """Confirm reply with joke emoji or negative/third-person phrasing must NOT delete."""
        from nexichat.ai import stop_forget_guard as sfg

        for bad in ("haan sach me bhool jao 😂", "haan mat bhool jao", "haan usko bhool jao", "habhool jao"):
            self.assertFalse(
                sfg.is_majak_confirm_reply(bad, want_forget=True, want_stop=False),
                f"Unhappy phrase {bad!r} must NOT confirm",
            )

    async def test_04_pending_expiry_max_10_min_and_next_message_cancel(self):
        """Pending expires after 10 min (even if huge ttl_s passed) and clears on next normal message."""
        from nexichat.ai import stop_forget_guard as sfg

        bot_id, cid, uid = 980401, 770401, 770401
        forgot = []

        async def _fake_forget(user_id, *, bot_id=0, is_main_bot=False, client=None):
            forgot.append((user_id, bot_id))
            return {"ok": True, "failed": []}

        # TTL clamped to max 600s (10 minutes)
        sfg.set_pending_stop_forget_confirm(
            bot_id, cid, uid, want_stop=True, want_forget=True, ttl_s=7200.0, now_ts=1000.0,
        )
        self.assertIsNotNone(sfg.get_pending_stop_forget_confirm(bot_id, cid, uid, now_ts=1599.0))
        self.assertIsNone(
            sfg.get_pending_stop_forget_confirm(bot_id, cid, uid, now_ts=1601.0),
            "Pending confirm MUST expire after 10 minutes (never valid for hours)",
        )

        # Simulate expired pending (2 hours ago) -> live gate with "haan" must NOT delete or set cooldown
        sfg.set_pending_stop_forget_confirm(
            bot_id, cid, uid, want_stop=True, want_forget=True, now_ts=1.0,
        )
        m_late = _mk_msg(cid, uid, "haan", msg_id=4001)
        with patch.object(sfg, "_run_forget_memory", side_effect=_fake_forget):
            handled = await sfg.handle_stop_forget_gate(
                SimpleNamespace(me=SimpleNamespace(id=bot_id)), m_late, m_late.text,
                bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
            )
            self.assertFalse(handled)
            self.assertEqual(forgot, [])
            self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, cid, uid))

        # 3-message flow: majak -> normal chat cancels pending -> subsequent bare 'haan' does nothing
        bot_id2, cid2, uid2 = 980402, 770402, 770402
        sent2 = []

        async def _fake_send2(client, chat_id, text, **kw):
            sent2.append(text)
            return SimpleNamespace(id=len(sent2))

        with patch("nexichat.ai.chat_flow.safe_send_message", side_effect=_fake_send2),              patch.object(sfg, "_run_forget_memory", side_effect=_fake_forget):
            await sfg.handle_stop_forget_gate(
                SimpleNamespace(me=SimpleNamespace(id=bot_id2)),
                _mk_msg(cid2, uid2, "bhool jao 😂", msg_id=4010), "bhool jao 😂",
                bot_id=bot_id2, is_private=True, is_addressed=True, is_main_bot=True,
            )
            self.assertIsNotNone(sfg.get_pending_stop_forget_confirm(bot_id2, cid2, uid2))
            h_norm = await sfg.handle_stop_forget_gate(
                SimpleNamespace(me=SimpleNamespace(id=bot_id2)),
                _mk_msg(cid2, uid2, "aur batao kya chal raha hai", msg_id=4011), "aur batao kya chal raha hai",
                bot_id=bot_id2, is_private=True, is_addressed=True, is_main_bot=True,
            )
            self.assertFalse(h_norm)
            self.assertIsNone(sfg.get_pending_stop_forget_confirm(bot_id2, cid2, uid2))
            h_haan = await sfg.handle_stop_forget_gate(
                SimpleNamespace(me=SimpleNamespace(id=bot_id2)),
                _mk_msg(cid2, uid2, "haan", msg_id=4012), "haan",
                bot_id=bot_id2, is_private=True, is_addressed=True, is_main_bot=True,
            )
            self.assertFalse(h_haan)
            self.assertEqual(forgot, [])
            self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id2, cid2, uid2))

    async def test_05_majak_tha_and_majak_kar_raha_tha_cancel_immediately(self):
        """'majak tha' and 'majak kar raha tha' cancel pending immediately, keep memory, zero cooldown."""
        from nexichat.ai import stop_forget_guard as sfg

        for idx, cancel_txt in enumerate(("majak tha", "majak kar raha tha", "मजाक कर रहा था"), start=1):
            bot_id, cid, uid = 980500 + idx, 770500 + idx, 770500 + idx
            sent = []
            forgot = []

            async def _fake_send(client, chat_id, text, _sent=sent, **kw):
                _sent.append(text)
                return SimpleNamespace(id=len(_sent))

            async def _fake_forget(user_id, *, bot_id=0, is_main_bot=False, client=None, _forgot=forgot):
                _forgot.append((user_id, bot_id))
                return {"ok": True, "failed": []}

            m1 = _mk_msg(cid, uid, "bhool jao 😂", msg_id=5000 + idx * 2)
            m2 = _mk_msg(cid, uid, cancel_txt, msg_id=5001 + idx * 2)
            with patch("nexichat.ai.chat_flow.safe_send_message", side_effect=_fake_send), \
                 patch.object(sfg, "_run_forget_memory", side_effect=_fake_forget):
                await sfg.handle_stop_forget_gate(
                    SimpleNamespace(me=SimpleNamespace(id=bot_id)), m1, m1.text,
                    bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
                )
                h2 = await sfg.handle_stop_forget_gate(
                    SimpleNamespace(me=SimpleNamespace(id=bot_id)), m2, m2.text,
                    bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
                )
                self.assertTrue(h2, f"{cancel_txt!r} must trigger immediate majak cancel")
                self.assertEqual(forgot, [], f"{cancel_txt!r} must preserve memory")
                self.assertFalse(sfg.is_user_stop_cooldown_active(bot_id, cid, uid))
                self.assertIsNone(sfg.get_pending_stop_forget_confirm(bot_id, cid, uid))
                self.assertEqual(len(sent), 2)

    async def test_06_clean_non_joke_forget_still_runs_immediately_without_confirm(self):
        """Serious 'mujhe bhool jao' (no joke marker) executes immediately without asking confirmation."""
        from nexichat.ai import stop_forget_guard as sfg

        bot_id, cid, uid = 980601, 770601, 770601
        sent = []
        forgot = []

        async def _fake_send(client, chat_id, text, **kw):
            sent.append(text)
            return SimpleNamespace(id=len(sent))

        async def _fake_forget(user_id, *, bot_id=0, is_main_bot=False, client=None):
            forgot.append((user_id, bot_id))
            return {"ok": True, "failed": []}

        m = _mk_msg(cid, uid, "mujhe bhool jao", msg_id=6001)
        with patch("nexichat.ai.chat_flow.safe_send_message", side_effect=_fake_send), \
             patch.object(sfg, "_run_forget_memory", side_effect=_fake_forget), \
             patch.dict("nexichat.ai.chat_flow.TIMING_CONFIG", {"debounce_quiet_s": 0.0}):
            handled = await sfg.handle_stop_forget_gate(
                SimpleNamespace(me=SimpleNamespace(id=bot_id)), m, m.text,
                bot_id=bot_id, is_private=True, is_addressed=True, is_main_bot=True,
            )
            self.assertTrue(handled)
            self.assertEqual(len(forgot), 1, "Clean forget must execute immediately without confirm")
            self.assertIsNone(sfg.get_pending_stop_forget_confirm(bot_id, cid, uid))

    async def test_07_delall_rejects_bare_haan_and_requires_explicit_phrase(self):
        """/delallclone and /delallidclone must reject bare 'haan'/'confirm' and only accept full phrase."""
        from pyrogram.enums import ChatType
        from nexichat.modules.clones import clone as mod_clone
        from nexichat.storage_engine.instance_lease import instance_leader_lease

        owner_id = int(mod_clone.OWNER_ID)
        mod_clone._DELALL_PENDING_CONFIRM.clear()
        replies = []

        async def _fake_reply(msg, text, **kw):
            replies.append(str(text))
            return SimpleNamespace(id=len(replies))

        async def _fake_edit(msg, text, **kw):
            replies.append(str(text))
            return msg

        class _FakeColl:
            def __init__(self):
                self.rows = [{"bot_id": 55501, "user_id": owner_id}]
                self.deleted = 0

            async def count_documents(self, q):
                return len(self.rows)

            def find(self, q=None):
                rows = list(self.rows)
                return SimpleNamespace(to_list=lambda length=None: self._to_list(rows))

            async def _to_list(self, rows):
                return rows

            async def delete_many(self, q):
                self.deleted += len(self.rows)
                self.rows.clear()
                return SimpleNamespace(deleted_count=self.deleted)

        def _mk_cmd(text: str):
            parts = text.lstrip("/").split()
            return SimpleNamespace(
                chat=SimpleNamespace(id=owner_id, type=ChatType.PRIVATE),
                from_user=SimpleNamespace(id=owner_id, is_bot=False),
                command=parts,
                text=text,
            )

        fake_coll = _FakeColl()
        fake_owner_coll = _FakeColl()
        with patch("nexichat.utils.tg_compat.is_instance_leader_for_reply", return_value=True), \
             patch.object(instance_leader_lease, "check_fencing_token", return_value=True), \
             patch.object(mod_clone, "clonebotdb", fake_coll), \
             patch.object(mod_clone, "cloneuserdb", fake_coll), \
             patch.object(mod_clone, "cloneownerdb", fake_owner_coll), \
             patch.object(mod_clone, "safe_reply_text", side_effect=_fake_reply), \
             patch.object(mod_clone, "safe_edit_text", side_effect=_fake_edit):
            # Step 1: initiate pending confirm
            await mod_clone.delete_all_cloned_bots(SimpleNamespace(), _mk_cmd("/delallclone"))
            self.assertEqual(fake_coll.deleted, 0)

            # Bare phrases MUST NOT purge
            for bare in ("haan", "ha", "yes", "ok", "confirm"):
                await mod_clone.delete_all_cloned_bots(SimpleNamespace(), _mk_cmd(f"/delallclone {bare}"))
                self.assertEqual(fake_coll.deleted, 0, f"/delallclone {bare!r} MUST NOT delete")

            # Same for /delallidclone bare haan
            await mod_clone.delete_all_user_clones_cmd(SimpleNamespace(), _mk_cmd("/delallidclone"))
            await mod_clone.delete_all_user_clones_cmd(SimpleNamespace(), _mk_cmd("/delallidclone haan"))
            self.assertEqual(fake_coll.deleted, 0, "/delallidclone haan MUST NOT delete")

            # Explicit phrase DOES purge
            await mod_clone.delete_all_cloned_bots(SimpleNamespace(), _mk_cmd("/delallclone HAAN SAB MITAO"))
            self.assertGreater(fake_coll.deleted, 0, "/delallclone HAAN SAB MITAO must purge")


if __name__ == "__main__":
    unittest.main()

import asyncio
import datetime
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

try:
    from tests.mock_helper import setup_mocks
    setup_mocks()
except ImportError:
    import mock_helper
    mock_helper.setup_mocks()

import pyrogram
from pyrogram.errors import UserNotParticipant
from nexichat import InMemoryCollection, SUDOERS, mongodb
from nexichat.database.sudoers import get_sudoers, remove_sudo
from nexichat.database.chatbot import check_live_ai_apis, get_qa_answer, save_qa_pair, _qa_cache
from nexichat.modules.helpers.reaction_utils import (
    detect_contextual_reaction,
    parse_reaction_emojis,
)
from nexichat.modules.helpers.ai import (
    _get_today_festival_reply,
    clean_modern_girl_reply,
)


class TestBugfixRegressions(unittest.TestCase):
    def setUp(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

    def tearDown(self):
        self.loop.close()

    def test_propagation_exceptions_not_swallowed(self):
        import nexichat.modules.callback as m_cb
        import nexichat.modules.must_join as m_mj
        import nexichat.modules.security as m_sec

        # 1. callback.py must re-raise ContinuePropagation
        query = MagicMock()
        query.data = "unhandled_custom_callback"
        query.from_user = MagicMock(id=444555)
        query.continue_propagation = MagicMock(side_effect=pyrogram.ContinuePropagation)
        with self.assertRaises(pyrogram.ContinuePropagation):
            self.loop.run_until_complete(m_cb.cb_handler(MagicMock(), query))

        # 2. must_join.py must re-raise StopPropagation
        app_mock = MagicMock()
        app_mock.get_chat_member = AsyncMock(side_effect=UserNotParticipant)
        app_mock.get_chat = AsyncMock(return_value=MagicMock(invite_link="https://t.me/testchan"))
        msg = MagicMock()
        msg.from_user = MagicMock(id=444555, mention="@user")
        msg.reply_photo = AsyncMock()
        msg.stop_propagation = MagicMock(side_effect=pyrogram.StopPropagation)
        with patch.object(m_mj, "MUST_JOIN", "testchan"):
            with self.assertRaises(pyrogram.StopPropagation):
                self.loop.run_until_complete(m_mj.must_join_channel(app_mock, msg))

        # 3. security.py must re-raise StopPropagation after deleting banned link
        sec_msg = MagicMock()
        sec_msg.chat = MagicMock(id=-100123456, type=pyrogram.enums.ChatType.SUPERGROUP)
        sec_msg.from_user = MagicMock(id=444555, mention="@spammer")
        sec_msg.sender_chat = None
        sec_msg.text = "join https://spam.example/group"
        sec_msg.caption = None
        sec_msg.entities = []
        sec_msg.caption_entities = []
        sec_msg.delete = AsyncMock()
        sec_msg.reply_text = AsyncMock(return_value=MagicMock(delete=AsyncMock()))
        sec_msg.stop_propagation = MagicMock(side_effect=pyrogram.StopPropagation)

        with patch.object(m_sec, "is_admin_or_sudo", AsyncMock(return_value=False)), \
             patch.object(m_sec, "is_antilink_enabled", AsyncMock(return_value=True)), \
             patch.object(m_sec.asyncio, "create_task", MagicMock()):
            with self.assertRaises(pyrogram.StopPropagation):
                self.loop.run_until_complete(m_sec.auto_security_guard(MagicMock(), sec_msg))
            sec_msg.delete.assert_awaited_once()

    def test_clone_sudoers_isolated_from_main_sudoers(self):
        import nexichat.mplugin.sudoers as p_sudo

        candidate_id = 777888999
        clone_bot_id = 555666
        other_clone_id = 555777
        SUDOERS.discard(candidate_id)

        client = MagicMock()
        client.me = MagicMock(id=clone_bot_id)
        client.get_users = AsyncMock(return_value=MagicMock(id=candidate_id, mention="@subadmin"))
        msg = MagicMock()
        msg.from_user = MagicMock(id=111222)
        msg.reply_to_message = None
        msg.command = ["addsudo", str(candidate_id)]
        msg.text = f"/addsudo {candidate_id}"
        msg.reply_text = AsyncMock()

        async def run():
            with patch.object(p_sudo, "is_strict_clone_owner", AsyncMock(return_value=True)):
                await p_sudo.useradd(client, msg)
            clone_list = await get_sudoers(bot_id=clone_bot_id)
            other_clone_list = await get_sudoers(bot_id=other_clone_id)
            main_list = await get_sudoers(bot_id=None)
            self.assertIn(candidate_id, clone_list)
            self.assertNotIn(candidate_id, other_clone_list)
            self.assertNotIn(candidate_id, main_list)
            self.assertNotIn(candidate_id, SUDOERS)
            await remove_sudo(candidate_id, bot_id=clone_bot_id)

        self.loop.run_until_complete(run())

    def test_voice_command_present_and_works(self):
        import nexichat.modules.chatbot as m_chat
        import nexichat.mplugin.chatbot as p_chat

        self.assertTrue(callable(m_chat.voice_command))
        self.assertTrue(callable(p_chat.voice_command))

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            tf.write(b"ID3test")
            voice_path = tf.name

        try:
            client = MagicMock()
            client.send_chat_action = AsyncMock()
            status_msg = MagicMock(delete=AsyncMock(), edit_text=AsyncMock())
            msg = MagicMock()
            msg.chat = MagicMock(id=-100999)
            msg.from_user = MagicMock(id=12345)
            msg.command = ["voice", "namaste", "bolo"]
            msg.reply_text = AsyncMock(return_value=status_msg)
            msg.reply_voice = AsyncMock()

            with patch.object(m_chat, "generate_voice_file", MagicMock(return_value=voice_path)):
                self.loop.run_until_complete(m_chat.voice_command(client, msg))
                msg.reply_voice.assert_awaited_once()
        finally:
            if os.path.exists(voice_path):
                os.remove(voice_path)

    def test_in_memory_db_operators_and_strict_qa(self):
        col = InMemoryCollection()

        async def run():
            await col.update_one(
                {"id": 1},
                {
                    "$set": {"name": "a", "score": 10},
                    "$inc": {"hits": 2},
                    "$addToSet": {"tags": "x"},
                    "$push": {"history": {"$each": [1, 2, 3, 4], "$slice": -2}},
                },
                upsert=True,
            )
            doc = await col.find_one({"id": 1, "score": {"$gte": 10, "$lt": 20}, "name": {"$regex": "^a$"}})
            self.assertIsNotNone(doc)
            self.assertEqual(doc["hits"], 2)
            self.assertEqual(doc["tags"], ["x"])
            self.assertEqual(doc["history"], [3, 4])

            # Ensure Q&A does not false-match unrelated questions sharing only 1 word
            _qa_cache.clear()
            await save_qa_pair("tum kaisa feel karti ho aaj", "Main bilkul mast feel kar rahi hoon")
            unrelated = await get_qa_answer("aaj mausam kaisa lagta")
            self.assertIsNone(unrelated)
            exact = await get_qa_answer("tum kaisa feel karti ho aaj")
            self.assertEqual(exact, "Main bilkul mast feel kar rahi hoon")

        self.loop.run_until_complete(run())

    def test_honest_offline_sentinel_and_api_health(self):
        import nexichat.modules.sentinel as m_sen

        async def run():
            from nexichat import db
            if getattr(db, "is_in_memory", False):
                mongo_stats = await m_sen.get_mongodb_stats()
                self.assertFalse(mongo_stats["online"])
                self.assertEqual(mongo_stats["mode"], "in_memory")

            with patch("nexichat.database.chatbot._ping_waterfall", MagicMock(return_value=(False, 0))):
                status = await check_live_ai_apis()
                self.assertIn("ᴏғғʟɪɴᴇ", status["waterfall"]["status"])
                if getattr(db, "is_in_memory", False):
                    self.assertIn("ɪɴ-ᴍᴇᴍᴏʀʏ", status["mongo"]["status"])

        self.loop.run_until_complete(run())

    def test_reaction_utils_unicode_and_word_boundary(self):
        emojis = parse_reaction_emojis("❤️👍🏽🔥 hello world 🇮🇳")
        self.assertEqual(emojis[:3], ["❤️", "👍🏽", "🔥"])
        self.assertIn("🇮🇳", emojis)
        # Ensure "hi" substring inside "nahi" does not false-trigger greeting reaction
        self.assertIsNone(detect_contextual_reaction("nahi bhai bilkul nahi"))
        # Whereas standalone "hi" triggers greeting reaction
        self.assertIn(detect_contextual_reaction("hi dost"), ["❤️", "🥰", "😍", "😘"])

    def test_ai_helpers_date_and_full_question_mode(self):
        ist_now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
        date_reply = _get_today_festival_reply()
        self.assertIn(str(ist_now.year), date_reply)
        self.assertNotIn("diwali", date_reply.lower())

        long_answer = " ".join(f"word{i}" for i in range(1, 35))
        cleaned = clean_modern_girl_reply(long_answer, max_words=120, single_line=False, apply_emoji_moderation=False)
        self.assertGreater(len(cleaned.split()), 25)

    def test_delclone_stops_running_client_and_delallclone_no_exit(self):
        import nexichat.modules.clone as m_clone

        clone_bid = 900123
        fake_cli = MagicMock(stop=AsyncMock())
        m_clone.CLONE_CLIENTS[clone_bid] = fake_cli

        fake_col = InMemoryCollection()

        async def run():
            await fake_col.insert_one({"token": "123:ABC", "bot_id": clone_bid, "user_id": 777})
            ok_msg = MagicMock(edit_text=AsyncMock())
            del_msg = MagicMock()
            del_msg.command = ["delclone", "123:ABC"]
            del_msg.from_user = MagicMock(id=777)
            del_msg.reply_text = AsyncMock(return_value=ok_msg)

            with patch.object(m_clone, "clonebotdb", fake_col), \
                 patch.object(m_clone, "delete_clone_owner", AsyncMock()):
                await m_clone.delete_cloned_bot(MagicMock(), del_msg)
            fake_cli.stop.assert_awaited_once()
            self.assertNotIn(clone_bid, m_clone.CLONE_CLIENTS)

            fake_cli2 = MagicMock(stop=AsyncMock())
            m_clone.CLONE_CLIENTS[900456] = fake_cli2
            owner_msg = MagicMock(reply_text=AsyncMock(return_value=MagicMock(edit_text=AsyncMock())))
            with patch.object(m_clone, "clonebotdb", fake_col), \
                 patch.object(m_clone, "cloneownerdb", InMemoryCollection()), \
                 patch("os._exit") as mock_exit:
                await m_clone.delete_all_cloned_bots(MagicMock(), owner_msg)
                mock_exit.assert_not_called()
            fake_cli2.stop.assert_awaited_once()
            self.assertEqual(len(m_clone.CLONE_CLIENTS), 0)

        self.loop.run_until_complete(run())


if __name__ == "__main__":
    unittest.main()

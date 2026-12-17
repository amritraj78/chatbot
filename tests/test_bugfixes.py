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
        try:
            from nexichat.core.tg_compat import cancel_tracked_tasks
            self.loop.run_until_complete(cancel_tracked_tasks())
        except Exception:
            pass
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
             patch.object(m_sec, "track_task", MagicMock()), \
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

    def test_tg_compat_kurigram_helpers_and_forum_types(self):
        from pyrogram.enums import ChatType
        from nexichat.core.tg_compat import (
            escape_code,
            escape_md,
            is_group_chat,
            is_userbot_me,
            normalize_peer,
            safe_edit_text,
            safe_reply_sticker,
            safe_reply_text,
        )

        self.assertEqual(normalize_peer("-100123456"), -100123456)
        self.assertEqual(normalize_peer("987654321"), 987654321)
        self.assertEqual(normalize_peer("@Villanns"), "Villanns")
        self.assertEqual(escape_code("a<b> `c`"), "a&lt;b&gt; 'c'")
        self.assertIn("\\_dev", escape_md("raj_dev"))
        self.assertTrue(is_group_chat(MagicMock(type=ChatType.FORUM)))
        self.assertFalse(is_userbot_me(MagicMock()))
        self.assertTrue(is_userbot_me(MagicMock(is_bot=False)))
        self.assertFalse(is_userbot_me(MagicMock(is_bot=True)))

        async def strict_kurigram_reply(text, reply_markup=None, parse_mode=None):
            return f"sent:{text}"

        async def strict_kurigram_edit(text, reply_markup=None, parse_mode=None):
            return f"edited:{text}"

        async def strict_kurigram_sticker(sticker):
            return f"stk:{sticker}"

        async def run():
            msg = MagicMock()
            msg.reply_text = strict_kurigram_reply
            msg.edit_text = strict_kurigram_edit
            msg.reply_sticker = strict_kurigram_sticker

            r1 = await safe_reply_text(msg, "hi", quote=True, disable_web_page_preview=True)
            self.assertEqual(r1, "sent:hi")
            r2 = await safe_edit_text(msg, "updated", disable_web_page_preview=True)
            self.assertEqual(r2, "edited:updated")
            r3 = await safe_reply_sticker(msg, "STK1", quote=True)
            self.assertEqual(r3, "stk:STK1")

        self.loop.run_until_complete(run())

    def test_handler_group_isolation_and_no_duplicate_decorators(self):
        import ast
        repo_root = os.path.dirname(os.path.dirname(__file__))

        expected_groups = {
            "security.py": 1,
            "afk.py": 2,
            "chatbot.py": 3,
            "reaction.py": 10,
        }
        for pkg in ("modules", "mplugin"):
            for fname, exp_group in expected_groups.items():
                fpath = os.path.join(repo_root, "nexichat", pkg, fname)
                with open(fpath, "r", encoding="utf-8") as f:
                    tree = ast.parse(f.read(), filename=fpath)

                groups_found = []
                callback_decs = 0
                for node in ast.walk(tree):
                    if isinstance(node, ast.AsyncFunctionDef):
                        for dec in node.decorator_list:
                            if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                                if dec.func.attr == "on_callback_query":
                                    callback_decs += 1
                                for kw in dec.keywords:
                                    if kw.arg == "group" and isinstance(kw.value, ast.Constant):
                                        groups_found.append(kw.value.value)
                self.assertIn(exp_group, groups_found, f"{pkg}/{fname} missing group={exp_group}")
                if fname == "chatbot.py":
                    self.assertEqual(callback_decs, 0, f"{pkg}/chatbot.py should not have duplicate on_callback_query decorators")

    def test_clone_bot_id_db_isolation_and_clonestats_guard(self):
        from nexichat.database import chatbot as cb_db
        from nexichat.database import clonestats
        from nexichat.database import reactions as rx_db

        async def run():
            # clonestats must reject missing bot_id
            res = await clonestats.add_served_cuser(None, 12345)
            self.assertIsNone(res)

            # Reactions, welcome, antilink isolated per bot_id
            await rx_db.set_reactions_enabled(-100777, False, bot_id=101)
            self.assertFalse(await rx_db.is_reactions_enabled(-100777, bot_id=101))
            self.assertTrue(await rx_db.is_reactions_enabled(-100777, bot_id=202))
            self.assertTrue(await rx_db.is_reactions_enabled(-100777))

            await rx_db.set_welcome_enabled(-100777, False, bot_id=101)
            self.assertFalse(await rx_db.is_welcome_enabled(-100777, bot_id=101))
            self.assertTrue(await rx_db.is_welcome_enabled(-100777, bot_id=202))

            # Chatbot toggle, nicknames, AFK, context, DM history, vivid memory isolated per bot_id & main bot (None)
            await cb_db.set_chatbot_enabled(-100777, False, bot_id=101)
            self.assertFalse(await cb_db.is_chatbot_enabled(-100777, bot_id=101))
            self.assertTrue(await cb_db.is_chatbot_enabled(-100777, bot_id=202))
            self.assertTrue(await cb_db.is_chatbot_enabled(-100777))

            await cb_db.save_user_nickname(8881, "NickA", bot_id=101)
            await cb_db.save_user_nickname(8881, "NickB", bot_id=202)
            self.assertEqual(await cb_db.get_user_nickname(8881, bot_id=101), "NickA")
            self.assertEqual(await cb_db.get_user_nickname(8881, bot_id=202), "NickB")
            self.assertIsNone(await cb_db.get_user_nickname(8881))

            await cb_db.set_user_afk(8881, "Sleep", bot_id=101)
            self.assertIsNotNone(await cb_db.get_user_afk(8881, bot_id=101))
            self.assertIsNone(await cb_db.get_user_afk(8881, bot_id=202))
            self.assertIsNone(await cb_db.get_user_afk(8881))
            await cb_db.remove_user_afk(8881, bot_id=101)

            cb_db.clear_user_context(8881, bot_id=101)
            cb_db.clear_user_context(8881, bot_id=202)
            cb_db.append_user_context(8881, "user", "hi from 101", bot_id=101)
            self.assertEqual(len(cb_db.get_user_context(8881, bot_id=101)), 1)
            self.assertEqual(len(cb_db.get_user_context(8881, bot_id=202)), 0)

            await cb_db.clear_dm_history(8881, bot_id=101)
            await cb_db.clear_dm_history(8881, bot_id=202)
            await cb_db.save_dm_message(8881, "user", "private 101", bot_id=101)
            self.assertEqual(len(await cb_db.get_dm_history(8881, bot_id=101)), 1)
            self.assertEqual(len(await cb_db.get_dm_history(8881, bot_id=202)), 0)
            self.assertEqual(len(await cb_db.get_dm_history(8881)), 0)

            await cb_db.clear_vivid_user_memory(8881, bot_id=101)
            await cb_db.clear_vivid_user_memory(8881, bot_id=202)
            await cb_db.update_vivid_user_memory(8881, "user", "hello", user_name="Alpha", bot_id=101)
            self.assertIn("Alpha", await cb_db.format_vivid_user_context(8881, bot_id=101))
            self.assertEqual(await cb_db.get_vivid_user_memory(8881, bot_id=202), {})
            self.assertNotIn("Alpha", await cb_db.format_vivid_user_context(8881, bot_id=202))
            self.assertEqual(await cb_db.get_vivid_user_memory(8881), {})

        self.loop.run_until_complete(run())

    @patch("nexichat.modules.helpers.media_gen._media_session.get")
    @patch("nexichat.modules.helpers.media_gen._media_session.post")
    def test_media_gen_streamlabs_referer_and_case_insensitive_headers(self, mock_post, mock_get):
        from nexichat.modules.helpers.media_gen import generate_ai_image, generate_voice_file

        class FakeCaseInsensitiveHeaders:
            def get(self, key, default=""):
                if str(key).lower() == "content-type":
                    return "image/jpeg"
                return default

        mock_post_resp = MagicMock(status_code=200)
        mock_post_resp.json.return_value = {"success": True, "speak_url": "https://streamlabs.com/polly/test.mp3"}
        mock_post.return_value = mock_post_resp

        mock_get_audio = MagicMock(status_code=200, content=b"ID3" + b"\x00" * 1024)
        mock_get.return_value = mock_get_audio

        vpath = generate_voice_file("Namaste", "hi")
        self.assertIsNotNone(vpath)
        if vpath and os.path.exists(vpath):
            os.remove(vpath)
        get_kwargs = mock_get.call_args.kwargs
        self.assertEqual(get_kwargs.get("headers", {}).get("Referer"), "https://streamlabs.com")

        mock_img_resp = MagicMock(status_code=200, content=b"\xff\xd8\xff" + b"a" * 3000)
        mock_img_resp.headers = FakeCaseInsensitiveHeaders()
        mock_get.return_value = mock_img_resp

        ipath = generate_ai_image("cute flower")
        self.assertIsNotNone(ipath)
        if ipath and os.path.exists(ipath):
            os.remove(ipath)

    def test_pollinations_models_json_health_ping(self):
        import urllib.request
        from nexichat.database.chatbot import _ping_waterfall

        class _FakeResp:
            def __init__(self, body: bytes, status: int = 200):
                self._body = body
                self.status = status

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, n: int = -1):
                return self._body[:n] if n and n > 0 else self._body

        with patch.object(urllib.request, "urlopen", return_value=_FakeResp(b'[{"name":"openai"}]')):
            ok, ms = _ping_waterfall()
            self.assertTrue(ok)
            self.assertGreaterEqual(ms, 0)

        with patch.object(urllib.request, "urlopen", return_value=_FakeResp(b"<html>docs</html>")):
            ok, ms = _ping_waterfall()
            self.assertFalse(ok)
            self.assertEqual(ms, 0)

    def test_strict_clone_owner_and_broadcast_flag_parsing(self):
        from nexichat.mplugin.helpers import cowner
        from nexichat.mplugin.broadcast import _parse_broadcast_flags

        flags_loud, text_loud = _parse_broadcast_flags("-pinloud Hello everyone!")
        self.assertTrue(flags_loud["-pinloud"])
        self.assertFalse(flags_loud["-pin"])
        self.assertEqual(text_loud, "Hello everyone!")

        flags_pin, text_pin = _parse_broadcast_flags("-pin -user Important news")
        self.assertTrue(flags_pin["-pin"])
        self.assertFalse(flags_pin["-pinloud"])
        self.assertTrue(flags_pin["-user"])
        self.assertEqual(text_pin, "Important news")

        async def run():
            with patch.object(cowner, "OWNER_ID", 1000), \
                 patch.object(cowner, "get_clone_owner", AsyncMock(return_value=2000)), \
                 patch.object(cowner, "get_sudoers", AsyncMock(return_value=[3000])):
                self.assertTrue(await cowner.is_strict_clone_owner(999, 1000))
                self.assertTrue(await cowner.is_strict_clone_owner(999, 2000))
                self.assertFalse(await cowner.is_strict_clone_owner(999, 3000))

        self.loop.run_until_complete(run())

    def test_webapp_hmac_init_data_verification(self):
        import hashlib
        import hmac
        import json
        import urllib.parse
        from nexichat.core.keepalive import _verify_telegram_webapp_user

        token = "123456:TEST_BOT_TOKEN_SECRET"
        user_json = json.dumps({"id": 54321, "first_name": "Aarav"})
        pairs = {"auth_date": "1700000000", "user": user_json}
        data_check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
        sig = hmac.new(secret, data_check.encode("utf-8"), hashlib.sha256).hexdigest()

        valid_init_data = urllib.parse.urlencode({**pairs, "hash": sig})
        uid, fname = _verify_telegram_webapp_user(valid_init_data, token)
        self.assertEqual(uid, 54321)
        self.assertEqual(fname, "Aarav")

        tampered_init_data = urllib.parse.urlencode({**pairs, "hash": "0" * 64})
        self.assertEqual(_verify_telegram_webapp_user(tampered_init_data, token), (None, None))
        self.assertEqual(_verify_telegram_webapp_user("", token), (None, None))

    def test_get_readable_time_hours_modulo_and_zero(self):
        from nexichat import get_readable_time
        self.assertEqual(get_readable_time(0), "0s")
        # 1 day (86400) + 1 hour (3600) + 1 min (60) + 1 sec (1) = 90061s
        res = get_readable_time(90061)
        self.assertEqual(res, "1days, 1h:1m:1s")
        self.assertNotIn("25h", res)

    def test_api_key_protection_redaction_and_round_robin(self):
        from nexichat.core.tg_compat import redact_secrets
        from nexichat.modules.helpers import ai

        leaked = (
            "Failed with " + "gsk_" + "AbCdEf1234567890XyZ123 "
            "and " + "AQ." + "Ab8RN6TestSecretKeyValue12345 "
            "and " + "AIza" + "SyDummySecretKey1234567890123 "
            "and " + "nvapi" + "-AbCdEf12345678901234567890 "
            "and 123456789:" + "ABCdefGhIJKlmNoPQRsTUVwxyZ12345 "
            "and mongodb+srv://user:SuperSecretPass@cluster0.mongodb.net/db"
        )
        scrubbed = redact_secrets(leaked)
        for secret in ("gsk_AbCdEf", "AQ.Ab8RN6", "AIzaSy", "nvapi-", "ABCdefGh", "SuperSecretPass"):
            self.assertNotIn(secret, scrubbed)
        self.assertIn("[REDACTED_GROQ_KEY]", scrubbed)
        self.assertIn("[REDACTED_GEMINI_KEY]", scrubbed)
        self.assertIn("[REDACTED_BOT_TOKEN]", scrubbed)
        self.assertIn("mongodb+srv://user:***@cluster0.mongodb.net/db", scrubbed)

        # Round-robin spreads start index across consecutive calls
        seq1 = [k for _, k in ai._iter_rotated_keys("gemini", ["k1", "k2", "k3"])]
        seq2 = [k for _, k in ai._iter_rotated_keys("gemini", ["k1", "k2", "k3"])]
        self.assertNotEqual(seq1[0], seq2[0])

        # Verify Groq sends reasoning_effort="low" for gpt-oss models so content is non-empty
        captured_payloads = []

        def fake_post(url, json=None, headers=None, timeout=6.0):
            captured_payloads.append(json)
            resp = MagicMock(status_code=200)
            resp.json.return_value = {
                "choices": [{"message": {"content": "Haanji kaise ho aap?"}}]
            }
            return resp

        async def run():
            with patch.object(ai.config, "GROQ_API_KEYS", ["gsk_testkey_1234567890"]), \
                 patch.object(ai, "_exec_post_guarded", side_effect=fake_post):
                out = await ai.query_groq_api("hi")
                self.assertIsNotNone(out)

        self.loop.run_until_complete(run())
        self.assertTrue(captured_payloads)
        self.assertEqual(captured_payloads[0]["model"], "openai/gpt-oss-20b")
        self.assertEqual(captured_payloads[0].get("reasoning_effort"), "low")

    def test_track_task_only_receives_coroutines_in_main(self):
        import ast
        repo_root = os.path.dirname(os.path.dirname(__file__))
        main_path = os.path.join(repo_root, "nexichat", "__main__.py")
        with open(main_path, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("track_task(configure_telegram_menu_button", src)
        tree = ast.parse(src, filename=main_path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "track_task":
                self.assertTrue(len(node.args) >= 1)
                self.assertIsInstance(node.args[0], ast.Call)


if __name__ == "__main__":
    unittest.main()

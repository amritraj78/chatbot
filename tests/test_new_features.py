import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import asyncio
import os

try:
    from tests.mock_helper import setup_mocks
    setup_mocks()
except ImportError:
    import mock_helper
    mock_helper.setup_mocks()

from nexichat import nexichat
nexichat.on_message = MagicMock(return_value=lambda f: f)
nexichat.on_callback_query = MagicMock(return_value=lambda f: f)
from nexichat.utils.leader_gate import install_central_leader_gate
install_central_leader_gate(client_instance=nexichat)


class TestNewFeatures(unittest.TestCase):
    def setUp(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

    def tearDown(self):
        self.loop.close()

    def test_nickname_storage(self):
        from nexichat.database import chatbot
        self.loop.run_until_complete(chatbot.save_user_nickname(999888, "Sweetie"))
        nick = self.loop.run_until_complete(chatbot.get_user_nickname(999888))
        self.assertEqual(nick, "Sweetie")

    def test_welcome_status(self):
        from nexichat.database import reactions
        self.loop.run_until_complete(reactions.set_welcome_enabled(-1001234, False))
        status = self.loop.run_until_complete(reactions.is_welcome_enabled(-1001234))
        self.assertFalse(status)

        self.loop.run_until_complete(reactions.set_welcome_enabled(-1001234, True))
        status = self.loop.run_until_complete(reactions.is_welcome_enabled(-1001234))
        self.assertTrue(status)

    @patch("nexichat.utils.media_gen._media_session.get")
    @patch("nexichat.utils.media_gen._media_session.post")
    def test_generate_voice_file(self, mock_post, mock_get):
        from nexichat.utils.media_gen import generate_voice_file
        # Mock Polly post failing over or succeeding
        mock_post_resp = MagicMock()
        mock_post_resp.status_code = 200
        mock_post_resp.json.return_value = {"speak_url": "https://streamlabs.com/polly/audio.mp3"}
        mock_post.return_value = mock_post_resp

        mock_get_resp = MagicMock()
        mock_get_resp.status_code = 200
        mock_get_resp.content = b"a" * 1024
        mock_get.return_value = mock_get_resp

        filepath = generate_voice_file("Namaste aap kaise hain?", "hi")
        self.assertIsNotNone(filepath)
        self.assertTrue(os.path.exists(filepath))
        self.assertTrue(filepath.endswith(".mp3"))
        if os.path.exists(filepath):
            os.remove(filepath)

    @patch("nexichat.utils.media_gen._safe_download_bytes")
    def test_generate_ai_image(self, mock_dl):
        from nexichat.utils.media_gen import generate_ai_image
        mock_dl.return_value = b"\xff\xd8\xff\xe0" + (b"a" * 3000)

        filepath = generate_ai_image("cute baby anime robot")
        self.assertIsNotNone(filepath)
        self.assertTrue(os.path.exists(filepath))
        self.assertTrue(filepath.endswith(".jpg"))
        if os.path.exists(filepath):
            os.remove(filepath)

    def test_games_commands(self):
        from nexichat.ai import games_evolution as _ge
        from nexichat.modules.chat import games
        mock_msg = MagicMock()
        mock_msg.reply_text = AsyncMock()

        _ge._GAME_COOLDOWNS.clear()
        self.loop.run_until_complete(games.truth_command(MagicMock(), mock_msg))
        mock_msg.reply_text.assert_called_once()
        truth_reply = mock_msg.reply_text.call_args[0][0]
        self.assertTrue("TRUTH" in truth_reply or "ᴛʀᴜᴛʜ" in truth_reply)

        _ge._GAME_COOLDOWNS.clear()
        mock_msg.reply_text.reset_mock()
        self.loop.run_until_complete(games.dare_command(MagicMock(), mock_msg))
        mock_msg.reply_text.assert_called_once()
        dare_reply = mock_msg.reply_text.call_args[0][0]
        self.assertTrue("DARE" in dare_reply or "ᴅᴀʀᴇ" in dare_reply)

        _ge._GAME_COOLDOWNS.clear()
        mock_msg.reply_text.reset_mock()
        self.loop.run_until_complete(games.toss_command(MagicMock(), mock_msg))
        mock_msg.reply_text.assert_called_once()
        self.assertIn("sɪᴋᴋᴀ", mock_msg.reply_text.call_args[0][0])

    def test_realistic_girl_banks_and_humanizer_upgrade(self):
        from nexichat.ai.knowledge_bank import (
            ANIMATION_REPLIES,
            GIRL_FALLBACK_REPLIES,
            GIRL_KNOWLEDGE_BASE,
            PHOTO_REPLIES,
            VIDEO_REPLIES,
        )
        from nexichat.ai.userbot_humanizer import (
            clear_chat_humanizer_history,
            diversify_overused_cliches,
            normalize_hinglish_chat_input,
        )

        all_bank_txt = " ".join(
            PHOTO_REPLIES
            + VIDEO_REPLIES
            + ANIMATION_REPLIES
            + GIRL_FALLBACK_REPLIES
            + [r for _, rs in GIRL_KNOWLEDGE_BASE for r in rs]
        ).lower()
        for robotic_phrase in ("nice click", "cute gif", "most welcome koi baat nhi", "/help"):
            self.assertNotIn(robotic_phrase, all_bank_txt)

        self.assertIn("kya kar rahe ho", normalize_hinglish_chat_input("wyd").lower())
        self.assertIn("kaise ho", normalize_hinglish_chat_input("hyd").lower())
        self.assertIn("theek", normalize_hinglish_chat_input("thk").lower())
        self.assertIn("batao", normalize_hinglish_chat_input("bta").lower())
        self.assertIn("take care", normalize_hinglish_chat_input("tc").lower())

        clear_chat_humanizer_history(bot_id=955, chat_id=956)
        first_w = diversify_overused_cliches("most welcome koi baat nhi")
        second_w = diversify_overused_cliches("most welcome koi baat nhi")
        self.assertNotEqual(first_w.lower(), second_w.lower())

    def test_caption_media_replies_and_offline_distill_polish(self):
        from nexichat.ai.engine import get_animation_reply, get_video_reply
        from nexichat.ai.offline_evolution import _OFFLINE_VAULT, distill_online_reply_for_offline

        vid_fun = get_video_reply("ye funny meme dekho 😂")
        self.assertTrue(any(k in vid_fun.lower() for k in ("😂", "🤣", "meme", "hahaha", "hasi")))
        gif_sad = get_animation_reply("sad miss")
        self.assertTrue(any(k in gif_sad.lower() for k in ("sad", "theek", "🥺")))

        self.assertIsNone(distill_online_reply_for_offline("support group link", "support group ka link /help me mil jayega"))
        eid = distill_online_reply_for_offline("kal movie dekhi kya", "haan samajh gaya bahut mast thi", user_id=55101)
        self.assertIsNotNone(eid)
        self.assertIn("samajh gayi", _OFFLINE_VAULT[eid]["reply"].lower())

    def test_smart_quota_routing_live_vs_background(self):
        from nexichat.ai.quota_router import rank_ai_providers

        live_order = [
            p
            for _, _, p in rank_ai_providers(
                has_gemini=True, gemini_avail=True, gemini_used=20.0,
                has_groq=True, groq_avail=True, groq_used=22.0,
                has_nvidia=True, nvidia_used=5.0,
                has_cf=True, cf_used=0.0,
                call_purpose="live",
            )
        ]
        self.assertIn(live_order[0], ("gemini", "groq", "nvidia"))
        self.assertEqual(live_order[-1], "cloudflare_ai")

        bg_order = [
            p
            for _, _, p in rank_ai_providers(
                has_gemini=True, gemini_avail=True, gemini_used=5.0,
                has_groq=True, groq_avail=True, groq_used=5.0,
                has_nvidia=True, nvidia_used=2.0,
                has_cf=True, cf_used=1.0,
                call_purpose="background",
            )
        ]
        self.assertEqual(bg_order[0], "cloudflare_ai")
        self.assertEqual(bg_order[1], "nvidia")

    def test_legacy_unsafe_sticker_purge_and_async_timeline(self):
        from nexichat.ai.safety_guards import is_safe_sticker_mood
        from nexichat.database import chatbot

        self.assertFalse(is_safe_sticker_mood("love"))
        self.assertFalse(is_safe_sticker_mood("kiss"))
        self.assertFalse(is_safe_sticker_mood("18+"))
        self.assertTrue(is_safe_sticker_mood("funny"))

        chatbot._stickers_cache.append("legacy_kiss_stk")
        chatbot._sticker_mood_map["legacy_kiss_stk"] = "kiss"
        self.loop.run_until_complete(chatbot.save_sticker("bad_stk_99", mood="romance", verified_safe=True))
        self.assertNotIn("bad_stk_99", chatbot._stickers_cache)
        res = self.loop.run_until_complete(chatbot.purge_low_quality_db_entries())
        self.assertNotIn("legacy_kiss_stk", chatbot._stickers_cache)
        self.assertGreaterEqual(res.get("stickers_removed", 0), 1)

        tl_ok = self.loop.run_until_complete(
            chatbot.record_timeline_event_async(
                "dm",
                user_id=987654,
                role="user",
                sender_name="Tester",
                text="aaj momos khaye sham ko",
            )
        )
        self.assertTrue(tl_ok)


if __name__ == "__main__":
    unittest.main()

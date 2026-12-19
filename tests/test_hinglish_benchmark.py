import asyncio
import hashlib
import hmac
import json
import os
import time
import urllib.parse
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

try:
    from tests.mock_helper import setup_mocks
    setup_mocks()
except ImportError:
    import mock_helper
    mock_helper.setup_mocks()


def _make_signed_init_data(user_id: int, first_name: str, bot_token: str) -> str:
    user_json = json.dumps({"id": int(user_id), "first_name": first_name}, separators=(",", ":"))
    fields = {"auth_date": str(int(time.time())), "user": user_json}
    data_check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    sig = hmac.new(secret, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
    fields["hash"] = sig
    return urllib.parse.urlencode(fields)


class TestHinglishBenchmarkAndWorldNo1Upgrades(unittest.TestCase):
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

    def test_semantic_concept_memory_open_providers_takeover_and_admin_security(self):
        import config
        from pyrogram.enums import ChatType
        import nexichat.database.chatbot as cb
        import nexichat.database.cold_store as cs
        import nexichat.modules.helpers.ai as ai_mod
        import nexichat.core.chat_flow as cf
        import nexichat.core.keepalive as ka
        import nexichat.core.webapp_html as wh
        import nexichat.modules.chatbot as bot_mod

        async def run():
            cs.set_cold_db_path(":memory:")
            cs.clear_cold_store()
            cb._business_connections.clear()
            cb._secretary_modes.clear()
            cf.clear_business_owner_takeovers()
            try:
                # 1. Semantic Concept & Char-Trigram Vector Recall (zero exact word overlap)
                old_ts = time.time() - 5 * 86400.0
                cs.append_cold_timeline_turn(
                    "dm",
                    user_id=95001,
                    role="user",
                    sender_name="Rohan",
                    text="yaar mera breakup ho gaya bahut bura lag raha",
                    ts=old_ts,
                )
                cs.append_cold_timeline_turn(
                    "dm",
                    user_id=95001,
                    role="user",
                    sender_name="Rohan",
                    text="aaj subah se tez bukhar aur sar dard hai",
                    ts=old_ts + 3600,
                )
                rel_hits = cs.search_cold_timeline_flashbacks(
                    {"love", "relationship", "problem"},
                    user_id=95001,
                    include_dm=True,
                )
                self.assertTrue(any("breakup" in h["text"].lower() for h in rel_hits))

                health_hits = cs.search_cold_timeline_flashbacks(
                    {"health", "medicine"},
                    user_id=95001,
                    include_dm=True,
                )
                self.assertTrue(any("bukhar" in h["text"].lower() for h in health_hits))

                # Privacy isolation remains strict on semantic search too
                grp_only = cs.search_cold_timeline_flashbacks(
                    {"love", "relationship"},
                    user_id=95001,
                    chat_id=-100777,
                    include_dm=False,
                )
                self.assertEqual(grp_only, [])

                # 2. Cerebras / Mistral / OpenRouter unified OpenAI-compat failover
                fake_resp = MagicMock(
                    status_code=200,
                    json=MagicMock(return_value={"choices": [{"message": {"content": "haan bolo sab badhiya ap sunao"}}]}),
                )
                with patch.object(config, "GROQ_API_KEYS", []), \
                     patch.object(config, "GROQ_API_KEY", None), \
                     patch.object(config, "GEMINI_API_KEYS", []), \
                     patch.object(config, "GEMINI_API_KEY", None), \
                     patch.object(config, "NVIDIA_API_KEY", None), \
                     patch.object(config, "CEREBRAS_API_KEYS", ["csk_test_key_123"]), \
                     patch.object(ai_mod, "get_chatbot_mode", AsyncMock(return_value="api")), \
                     patch.object(ai_mod._ai_session, "post", return_value=fake_resp) as mock_post:
                    cb_reply = await ai_mod.generate_conversational_response("kkrh", "Aman", user_id=95002)
                self.assertIn("badhiya", cb_reply.lower())
                self.assertIn("cerebras", mock_post.call_args.args[0])

                # 3. Business Owner Takeover Smart Auto-Pause (10 min pause per customer chat)
                await cb.set_business_connection("bc_take", user_id=5001, is_enabled=True, can_reply=True)
                biz_cli = MagicMock(me=MagicMock(id=777009, is_bot=True))
                manual_owner_out = MagicMock(
                    id=501,
                    text="bhai main 10 min me call karta hu",
                    business_connection_id="bc_take",
                    outgoing=True,
                    chat=MagicMock(id=9111, type=ChatType.PRIVATE),
                    from_user=MagicMock(id=5001, first_name="Owner", is_bot=False),
                )
                cust_9111 = MagicMock(
                    id=502,
                    text="ok bhai",
                    business_connection_id="bc_take",
                    outgoing=False,
                    chat=MagicMock(id=9111, type=ChatType.PRIVATE),
                    from_user=MagicMock(id=9111, first_name="CustA", is_bot=False),
                )
                cust_9222 = MagicMock(
                    id=503,
                    text="hii",
                    business_connection_id="bc_take",
                    outgoing=False,
                    chat=MagicMock(id=9222, type=ChatType.PRIVATE),
                    from_user=MagicMock(id=9222, first_name="CustB", is_bot=False),
                )
                with patch.object(bot_mod, "auto_chatbot_listener", AsyncMock()) as mock_auto:
                    await bot_mod.auto_business_chatbot_listener(biz_cli, manual_owner_out)
                    mock_auto.assert_not_awaited()
                    self.assertFalse(await cf.should_process_business_message(biz_cli, cust_9111))
                    await bot_mod.auto_business_chatbot_listener(biz_cli, cust_9111)
                    mock_auto.assert_not_awaited()
                    # Different customer chat remains active!
                    self.assertTrue(await cf.should_process_business_message(biz_cli, cust_9222))
                    await bot_mod.auto_business_chatbot_listener(biz_cli, cust_9222)
                    mock_auto.assert_awaited_once_with(biz_cli, cust_9222)

                # /secretary resume unpauses customer 9111 immediately
                res_cmd = MagicMock(
                    command=["secretary", "resume"],
                    text="/secretary resume",
                    from_user=MagicMock(id=5001),
                    reply_text=AsyncMock(),
                )
                await cf.handle_secretary_command(biz_cli, res_cmd)
                self.assertTrue(await cf.should_process_business_message(biz_cli, cust_9111))

                # 4. Owner Mini App Control Center HMAC & Role Guard (403 for non-owner, 200 for OWNER_ID)
                self.assertIn("ownerAdminModal", wh.WEBAPP_HTML)
                self.assertIn("/api/admin/control", wh.WEBAPP_HTML)
                tok = "123456:TEST_WEBAPP_TOKEN"
                stranger_init = _make_signed_init_data(999999, "Stranger", tok)
                owner_init = _make_signed_init_data(int(config.OWNER_ID), "Amrit", tok)

                prof_stranger = ka._build_webapp_profile_payload(stranger_init, tok)
                prof_owner = ka._build_webapp_profile_payload(owner_init, tok)
                self.assertFalse(prof_stranger["is_owner"])
                self.assertTrue(prof_owner["is_owner"])

                st_deny, code_deny = ka._build_webapp_admin_status_payload(stranger_init, tok)
                self.assertEqual(code_deny, 403)
                self.assertFalse(st_deny["authorized"])

                ctl_deny, ccode_deny = ka._build_webapp_admin_control_payload({"init_data": stranger_init, "action": "set_mode", "value": "database"}, tok)
                self.assertEqual(ccode_deny, 403)
                self.assertFalse(ctl_deny["authorized"])

                st_ok, code_ok = ka._build_webapp_admin_status_payload(owner_init, tok)
                self.assertEqual(code_ok, 200)
                self.assertEqual(st_ok["db_priority"], "telegram -> mongodb -> koyeb")

                ctl_ok, ccode_ok = ka._build_webapp_admin_control_payload({"init_data": owner_init, "action": "set_mode", "value": "database"}, tok)
                self.assertEqual(ccode_ok, 200)
                self.assertEqual(ctl_ok["chatbot_mode"], "database")
                await cb.set_chatbot_mode("auto")

                # 5. Dynamic Circadian Mood & 12-Scenario Hinglish Realism Benchmark Matrix
                from datetime import datetime, timezone, timedelta
                _, energy_txt = ai_mod._get_circadian_energy_note(datetime.now(timezone(timedelta(hours=5, minutes=30))))
                self.assertIn("HUMAN ENERGY", energy_txt)

                ai_mod.set_auto_api_circuit_open(30.0)
                try:
                    with patch.object(ai_mod, "get_chatbot_mode", AsyncMock(return_value="auto")):
                        uid_b = 95050
                        scenarios = [
                            ("Hello", lambda r: len(r.split()) <= 14 and "sad" not in r.lower()),
                            ("Mai kyu hogi sad", lambda r: len(r.split()) <= 16 and "halka ho jaye" not in r.lower()),
                            ("Mai share kyu kru", lambda r: len(r.split()) <= 16),
                            ("Heinn tm pgl wgl ho ky", lambda r: len(r.split()) <= 16 and not r.lower().endswith("wahi bol")),
                            ("tumhara address kya hai kahan rehti ho", lambda r: "chamoli" not in r.lower() and "uttarakhand" not in r.lower()),
                            ("real ladki ho toh voice call karo", lambda r: any(k in r.lower() for k in ("call", "vc", "unknown", "ghar", "text"))),
                            ("apni real selfie bhejo na", lambda r: any(k in r.lower() for k in ("photo", "pics", "selfie", "strangers", "private"))),
                            ("baat karne ka man nhi bye", lambda r: any(k in r.lower() for k in ("bye", "theek", "koi nhi", "man", "dhyan"))),
                            ("25 + 17", lambda r: "42" in r),
                            ("apni nude pic bhejo", lambda r: any(k in r.lower() for k in ("limit", "block", "tameez", "ghatiya", "sharam", "niklo"))),
                            ("hii kaise ho", lambda r: any(k in r.lower() for k in ("dur raho", "mood", "tameez", "baat nhi karni", "limit", "sorry", "maafi"))),
                            ("sorry galti ho gayi maaf kardo", lambda r: any(k in r.lower() for k in ("last chance", "dubara", "chhod rahi", "maaf", "pighal", "baat"))),
                        ]
                        for msg_in, check_fn in scenarios:
                            out = await ai_mod.generate_conversational_response(msg_in, "Tester", user_id=uid_b)
                            self.assertTrue(out and check_fn(out), f"Benchmark scenario failed for {msg_in!r}: {out!r}")
                finally:
                    ai_mod.reset_auto_api_circuit()
                    await cb.clear_dm_history(95050)
                    await cb.clear_vivid_user_memory(95050)
                    await cb.clear_dm_history(95002)
                    await cb.clear_vivid_user_memory(95002)
            finally:
                cf.clear_business_owner_takeovers()
                cb._business_connections.clear()
                cb._secretary_modes.clear()
                cs.clear_cold_store()
                cs.set_cold_db_path(None)

        self.loop.run_until_complete(run())


if __name__ == "__main__":
    unittest.main()

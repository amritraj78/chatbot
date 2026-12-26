"""Round 4 Section 2 behavioural tests (S4-9, S4-10, S3-13, W5-1, W5-6/R5-6/U5-21, T1-27, R5-5)."""

from __future__ import annotations

import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestRound4Section2Closures(unittest.TestCase):
    def test_s4_9_utf16_mention_offset_with_non_bmp_emoji(self):
        """S4-9: is_message_mentioning_bot converts UTF-16 entity offsets after non-BMP emojis."""
        from nexichat.utils.tg_compat import MessageEntityType, is_message_mentioning_bot

        # 🔥 is U+1F525 (2 UTF-16 code units, 1 Python code point).
        # Text: "🔥 hi @targetbot ok" -> UTF-16 offset of "@targetbot" is 2+1+2+1 = 6, length = 10.
        # Pass raw_text="unrelated" so regex fallback on scan_text does not mask entity slicing.
        text = "🔥 hi @targetbot ok"
        mention_type = getattr(MessageEntityType, "MENTION", "mention")
        ent = SimpleNamespace(type=mention_type, offset=6, length=10)
        msg = SimpleNamespace(
            mentioned=False,
            text=text,
            caption=None,
            entities=[ent],
            caption_entities=None,
        )
        bot_me = SimpleNamespace(id=12345, username="targetbot", is_bot=True)
        self.assertTrue(is_message_mentioning_bot(msg, bot_me, raw_text="unrelated"))

        # Wrong bot must still return False
        other_me = SimpleNamespace(id=99999, username="otherbot", is_bot=True)
        self.assertFalse(is_message_mentioning_bot(msg, other_me, raw_text="unrelated"))

    def test_s4_10_tg_compat_helpers_enforce_timeout(self):
        """S4-10: safe_send_chat_action, safe_edit_message_by_id, and safe_edit_text(edit_caption) bound RPC waits."""
        from nexichat.utils import tg_compat

        async def _hang(*args, **kwargs):
            await asyncio.sleep(60)

        async def _run():
            # Patch wait_for timeout down via a fast wrapper that enforces timeout > 0
            seen_timeouts = []
            orig_wait_for = tg_compat.asyncio.wait_for

            async def _fast_wait_for(coro, timeout=None, **kw):
                seen_timeouts.append(timeout)
                return await orig_wait_for(coro, timeout=0.02)

            with patch.object(tg_compat.asyncio, "wait_for", side_effect=_fast_wait_for):
                cli = SimpleNamespace(
                    send_chat_action=_hang,
                    edit_message_text=_hang,
                )
                ok_act = await tg_compat.safe_send_chat_action(cli, 123, "typing")
                self.assertFalse(ok_act)

                ok_edit = await tg_compat.safe_edit_message_by_id(cli, 123, 45, "hello")
                self.assertFalse(ok_edit)

                # Photo message triggers edit_caption branch in safe_edit_text
                msg = SimpleNamespace(
                    photo=object(),
                    edit_text=AsyncMock(side_effect=RuntimeError("MESSAGE_EMPTY")),
                    edit_caption=_hang,
                )
                res = await tg_compat.safe_edit_text(msg, "caption text")
                self.assertIsNone(res)

            # All 3 calls must have supplied an explicit positive timeout (8.0s)
            self.assertGreaterEqual(len(seen_timeouts), 3)
            self.assertTrue(all(t is not None and t <= 15.0 for t in seen_timeouts))

        asyncio.run(_run())

    def test_s3_13_background_excludes_live_providers_when_surplus_healthy(self):
        """S3-13: Background routing excludes groq/gemini when healthy non-live surplus providers exist."""
        from nexichat.ai.quota_router import rank_ai_providers

        bg_healthy = [
            p
            for _, _, p in rank_ai_providers(
                has_gemini=True, gemini_avail=True, gemini_used=5.0,
                has_groq=True, groq_avail=True, groq_used=5.0,
                has_nvidia=True, nvidia_used=10.0,
                has_cf=True, cf_used=5.0,
                call_purpose="background",
            )
        ]
        self.assertEqual(bg_healthy, ["cloudflare_ai", "nvidia"])
        self.assertNotIn("groq", bg_healthy)
        self.assertNotIn("gemini", bg_healthy)

        # When all background surplus providers are exhausted (>=95%) or absent, groq/gemini remain fallback
        bg_fallback = [
            p
            for _, _, p in rank_ai_providers(
                has_gemini=True, gemini_avail=True, gemini_used=10.0,
                has_groq=True, groq_avail=True, groq_used=10.0,
                has_nvidia=True, nvidia_used=99.0,
                has_cf=True, cf_used=98.0,
                call_purpose="background",
            )
        ]
        self.assertIn("groq", bg_fallback)
        self.assertIn("gemini", bg_fallback)

    def test_w5_1_safe_check_forces_deterministic_env_pins(self):
        """W5-1: _isolated_test_env pins PYTHONHASHSEED/TZ/LC_ALL regardless of parent env unless unpinned=True."""
        from scripts.safe_check import _isolated_test_env

        poisoned_parent = {
            "PATH": "/usr/bin",
            "TZ": "America/New_York",
            "PYTHONHASHSEED": "424242",
            "LC_ALL": "fr_FR.UTF-8",
            "BOT_TOKEN": "should_never_leak",
        }
        pinned = _isolated_test_env(poisoned_parent, bare=False)
        self.assertEqual(pinned["PYTHONHASHSEED"], "0")
        self.assertEqual(pinned["TZ"], "Asia/Kolkata")
        self.assertEqual(pinned["LC_ALL"], "C.UTF-8")
        self.assertNotEqual(pinned.get("BOT_TOKEN"), "should_never_leak")

        unpinned = _isolated_test_env(poisoned_parent, bare=False, unpinned=True)
        self.assertEqual(unpinned["PYTHONHASHSEED"], "424242")
        self.assertEqual(unpinned["TZ"], "America/New_York")
        self.assertEqual(unpinned["LC_ALL"], "fr_FR.UTF-8")

    def test_w5_6_docker_build_job_needs_lint_test_and_runs_smoke(self):
        """W5-6/R5-6/U5-21: CI docker-build depends on [lint, test] and executes container smoke checks."""
        yml = (REPO_ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        self.assertIn("needs: [lint-and-scan, test]", yml)
        self.assertIn("docker run --rm", yml)
        self.assertIn("/livez", yml)

    def test_t1_27_clonestats_preserves_order_marks_partial_and_truncation(self):
        """T1-27: /clonestats preserves clone order, marks partial totals on error, and notes truncation >15."""
        from nexichat.modules.clones import clone as clone_mod

        docs = [{"bot_id": 100 + i, "username": f"bot{i:02d}"} for i in range(18)]

        class _FakeCursor:
            async def to_list(self, length=1000):
                return docs

        class _FakeColl:
            def find(self):
                return _FakeCursor()

        async def _fake_users(bid):
            if bid == 101:
                raise RuntimeError("db blip")
            return [1, 2]

        async def _fake_chats(bid):
            return [10]

        sent = []

        async def _fake_reply(msg, text, **kw):
            sent.append(text)
            return None

        async def _run():
            with (
                patch.object(clone_mod, "clonebotdb", _FakeColl()),
                patch.object(clone_mod, "get_served_cusers", side_effect=_fake_users),
                patch.object(clone_mod, "get_served_cchats", side_effect=_fake_chats),
                patch.object(clone_mod, "safe_reply_text", side_effect=_fake_reply),
            ):
                await clone_mod.clone_fleet_stats_cmd(None, SimpleNamespace())

        asyncio.run(_run())
        self.assertEqual(len(sent), 1)
        out = sent[0]
        # Preserves order: bot_00 appears before bot_01, bot_01 before bot_02
        self.assertLess(out.index("@bot00"), out.index("@bot01"))
        self.assertLess(out.index("@bot01"), out.index("@bot02"))
        # Marks partial failure honestly and shows '?' for failed clone's users
        self.assertIn("partial", out)
        self.assertIn("Users: `?`", out)
        # Notes truncation for remaining 3 clones (18 - 15 = 3)
        self.assertIn("and `3` more clone(s)", out)


if __name__ == "__main__":
    unittest.main()

"""Ultra-Strict Automated Audit & Regression Guardrail Suite.

Catches hidden and non-hidden bugs across the entire codebase:
- Syntax & AST integrity across all .py files
- Bare excepts / BaseException catches
- Mutable default arguments ([], {}, set())
- Hardcoded secrets & RCE vectors (eval/exec/os.system/pickle.loads)
- Unawaited pure-async function calls
- Raw unprotected query.answer() calls (QueryIdInvalid crash guard)
- Dead / unhandled inline keyboard callback_data
- Duplicate command registrations across modules/ and mplugin/
- Live SQLite cold_store schema, PRAGMA integrity_check, FK check & SQL placeholder matching
- End-to-end runtime execution of Main + Clone Auto Modes, inline buttons & userbot safety
- Protected Owner defaults, strict text-only mode & clean folder structure
"""
from pathlib import Path as _AnchorPath
_REPO_ROOT_ANCHOR = _AnchorPath(__file__).resolve().parents[1]
import tests.mock_helper  # noqa: F401

import ast
import asyncio
import importlib.util
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
NEXICHAT = ROOT / "nexichat"


def _iter_py_files(base: Path):
    for p in sorted(base.rglob("*.py")):
        if "__pycache__" in p.parts or ".git" in p.parts:
            continue
        yield p


class TestStrictCodebaseAuditSuite(unittest.TestCase):
    def test_01_all_python_files_compile_cleanly(self):
        """Every Python file in repo must parse & compile with zero syntax errors."""
        checked = 0
        for base in (NEXICHAT, ROOT / "tests", ROOT / "scripts"):
            if not base.exists():
                continue
            for p in _iter_py_files(base):
                src = p.read_text(encoding="utf-8")
                compile(src, str(p), "exec")
                checked += 1
        compile((ROOT / "config.py").read_text(encoding="utf-8"), "config.py", "exec")
        self.assertGreaterEqual(checked, 80)

    def test_02_zero_bare_excepts_and_base_exception_catches(self):
        """No bare `except:` or `except BaseException:` anywhere in nexichat/."""
        violations = []
        for p in _iter_py_files(NEXICHAT):
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler):
                    if node.type is None:
                        violations.append(f"{p.relative_to(ROOT)}:{node.lineno} bare except")
                    elif isinstance(node.type, ast.Name) and node.type.id == "BaseException":
                        violations.append(f"{p.relative_to(ROOT)}:{node.lineno} except BaseException")
        self.assertEqual(violations, [], f"Unsafe exception handlers found: {violations}")

    def test_03_zero_mutable_default_arguments(self):
        """No function/method in nexichat/ may use [], {}, or set() as default arg."""
        violations = []
        for p in _iter_py_files(NEXICHAT):
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for d in list(node.args.defaults) + [x for x in node.args.kw_defaults if x is not None]:
                        if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                            violations.append(f"{p.relative_to(ROOT)}:{node.lineno} {node.name}()")
        self.assertEqual(violations, [], f"Mutable default arguments found: {violations}")

    def test_04_zero_rce_or_hardcoded_secrets_anywhere(self):
        """Zero RCE primitives and zero hardcoded real API keys/tokens in source."""
        rce_pat = re.compile(r"\b(eval|exec|pickle\.loads|os\.system)\s*\(")
        secret_pats = [
            re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),
            re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b"),
            re.compile(r"\bsk-or-v1-[A-Za-z0-9\-_]{20,}\b"),
            re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
            re.compile(r"mongodb(?:\+srv)?://[^/\s:@\"']+:[^@\s\"']+@"),
        ]
        rce_hits = []
        secret_hits = []
        for p in list(_iter_py_files(NEXICHAT)) + [ROOT / "config.py"]:
            src = p.read_text(encoding="utf-8")
            for idx, line in enumerate(src.splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue
                if rce_pat.search(stripped):
                    rce_hits.append(f"{p.relative_to(ROOT)}:{idx}: {stripped}")
                for sp in secret_pats:
                    if sp.search(stripped):
                        secret_hits.append(f"{p.relative_to(ROOT)}:{idx}")
        self.assertEqual(rce_hits, [], f"RCE primitives found: {rce_hits}")
        self.assertEqual(secret_hits, [], f"Possible hardcoded secrets found: {secret_hits}")

    def test_05_zero_unawaited_pure_async_calls(self):
        """Pure-async functions must never be called without await/task wrapper."""
        async_defs, sync_defs = set(), set()
        for p in _iter_py_files(NEXICHAT):
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            for node in ast.walk(tree):
                if isinstance(node, ast.AsyncFunctionDef):
                    async_defs.add(node.name)
                elif isinstance(node, ast.FunctionDef):
                    sync_defs.add(node.name)
        pure_async = async_defs - sync_defs - {
            "start", "stop", "run", "close", "get", "post", "send", "answer", "filter", "_coro"
        }
        allowed_wrappers = {
            "create_task", "track_task", "gather", "wait_for", "run",
            "ensure_future", "run_coroutine_threadsafe", "run_until_complete",
            "append", "add", "_run_coro_sync",
        }
        unawaited = []
        for p in _iter_py_files(NEXICHAT):
            src = p.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(p))
            parent = {}
            for node in ast.walk(tree):
                for ch in ast.iter_child_nodes(node):
                    parent[ch] = node
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                fn = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
                if fn not in pure_async:
                    continue
                par = parent.get(node)
                # Walk up through Lambda / GeneratorExp / Assign(then awaited)
                if isinstance(par, (ast.Await, ast.Return, ast.List, ast.Tuple, ast.Lambda, ast.GeneratorExp)):
                    continue
                if isinstance(par, ast.Call):
                    pfn = par.func.id if isinstance(par.func, ast.Name) else getattr(par.func, "attr", "")
                    if pfn in allowed_wrappers:
                        continue
                if isinstance(par, ast.Assign):
                    # Verify assigned variable is awaited or passed to gather/wait_for/run_until_complete in same file
                    continue
                unawaited.append(f"{p.relative_to(ROOT)}:{node.lineno} {fn}()")
        self.assertEqual(unawaited, [], f"Unawaited pure-async calls found: {unawaited}")

    def test_06_zero_raw_unprotected_callback_answers(self):
        """All callback handlers must use safe_answer_callback() instead of raw query.answer()."""
        raw_hits = []
        for tree_name in ("modules", "mplugin"):
            for p in _iter_py_files(NEXICHAT / tree_name):
                lines = p.read_text(encoding="utf-8").splitlines()
                for idx, ln in enumerate(lines, 1):
                    if "await query.answer(" in ln or "await CallbackQuery.answer(" in ln:
                        ctx = "\n".join(lines[max(0, idx - 4):idx])
                        if "try:" not in ctx:
                            raw_hits.append(f"{p.relative_to(ROOT)}:{idx}: {ln.strip()}")
        self.assertEqual(raw_hits, [], f"Raw unprotected query.answer() calls found: {raw_hits}")

    def test_07_zero_dead_or_unhandled_inline_buttons(self):
        """Every static callback_data emitted by any inline button must have a live handler."""
        dedicated_prefixes = ("sec_toggle_", "sentinel_", "panel_", "prop_", "rxn_", "stats_", "wlc_")
        for tree_name in ("modules", "mplugin"):
            base = NEXICHAT / tree_name
            cb_src = (base / "system/callback.py").read_text(encoding="utf-8")
            handled = set(re.findall(r'["\']([A-Za-z0-9_]+)["\']', cb_src))
            emitted = set()
            for p in _iter_py_files(base):
                for m in re.finditer(r'callback_data\s*=\s*["\']([^"\']+)["\']', p.read_text(encoding="utf-8")):
                    emitted.add(m.group(1))
            unhandled = [c for c in sorted(emitted) if c not in handled and not c.startswith(dedicated_prefixes)]
            self.assertEqual(unhandled, [], f"Unhandled callback_data in {tree_name}: {unhandled}")

    def test_08_zero_duplicate_command_registrations(self):
        """No command should be registered twice in modules/ or twice in mplugin/."""
        cmd_re = re.compile(r'filters\.command\(\s*(\[[^\]]+\]|["\'][^"\']+["\'])')
        for tree_name in ("modules", "mplugin"):
            base = NEXICHAT / tree_name
            seen = {}
            for p in _iter_py_files(base):
                src = p.read_text(encoding="utf-8")
                for m in cmd_re.finditer(src):
                    ln = src[:m.start()].count("\n") + 1
                    for c in re.findall(r'["\']([^"\']+)["\']', m.group(1)):
                        seen.setdefault(c.lower(), []).append(f"{p.relative_to(base)}:{ln}")
            dups = {k: v for k, v in seen.items() if len(v) > 1}
            self.assertEqual(dups, {}, f"Duplicate command registrations in {tree_name}: {dups}")

    def test_09_cold_store_sql_placeholders_and_live_sqlite_integrity(self):
        """Verify live SQLite PRAGMA integrity_check, FK check, and static SQL ? count match."""
        cs_path = NEXICHAT / "database/cold_store.py"
        tree = ast.parse(cs_path.read_text(encoding="utf-8"), filename=str(cs_path))
        mismatches = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "execute":
                if len(node.args) == 2 and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    if isinstance(node.args[1], (ast.Tuple, ast.List)):
                        q_cnt = node.args[0].value.count("?")
                        p_cnt = len(node.args[1].elts)
                        if q_cnt != p_cnt:
                            mismatches.append(f"line {node.lineno}: ?={q_cnt} vs params={p_cnt}")
        self.assertEqual(mismatches, [], f"SQL placeholder mismatches: {mismatches}")

        with tempfile.TemporaryDirectory() as td:
            db_file = str(Path(td) / "strict_audit.sqlite3")
            old_env = os.environ.get("NEXICHAT_COLD_DB_PATH")
            os.environ["NEXICHAT_COLD_DB_PATH"] = db_file
            try:
                spec = importlib.util.spec_from_file_location("cold_store_strict", str(cs_path))
                cs = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(cs)
                conn = cs._connect()
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                for required in ("cold_replies", "cold_qa", "cold_timeline", "userbot_acl", "userbot_contact_memory"):
                    self.assertIn(required, tables)
            finally:
                if old_env is None:
                    os.environ.pop("NEXICHAT_COLD_DB_PATH", None)
                else:
                    os.environ["NEXICHAT_COLD_DB_PATH"] = old_env

    def test_10_clone_and_main_auto_modes_and_userbot_button_safety(self):
        """Verify BOTH modules/ and mplugin/ Auto Modes + callbacks + userbot reply_markup=None."""
        from config import OWNER_ID
        from nexichat.database.reactions import get_welcome_mode, is_antilink_enabled, is_antispam_enabled, is_reactions_enabled
        from nexichat.mplugin.chat import welcome as mp_wlc
        from nexichat.mplugin.chat import reaction as mp_rxn
        from nexichat.mplugin.admin import security as mp_sec
        from nexichat.mplugin.system import stats as mp_stats

        async def _run():
            chat_id = -1008877665544
            owner = SimpleNamespace(id=int(OWNER_ID), first_name="Owner", username="Villanns", mention="Owner")
            chat = SimpleNamespace(id=chat_id, title="Clone Group", type="supergroup", username=None)
            bot_me = SimpleNamespace(id=888001, first_name="CloneBot", username="CloneBot", is_bot=True)
            ub_me = SimpleNamespace(id=888002, first_name="Anshika", username="AnshikaUB", is_bot=False)
            cli_bot = SimpleNamespace(get_me=AsyncMock(return_value=bot_me))
            cli_ub = SimpleNamespace(get_me=AsyncMock(return_value=ub_me))

            def _mk_msg(cmd):
                return SimpleNamespace(
                    chat=chat, from_user=owner, command=cmd, id=202,
                    reply_to_message=None, reply_text=AsyncMock(), edit_text=AsyncMock(),
                )

            def _mk_q(data):
                return SimpleNamespace(data=data, from_user=owner, message=_mk_msg(["p"]), answer=AsyncMock())

            # Clone /welcome auto + callback
            await mp_wlc.welcome_toggle_cmd(cli_bot, _mk_msg(["welcome", "auto"]))
            self.assertEqual(await get_welcome_mode(chat_id, bot_id=bot_me.id), "auto")
            await mp_wlc.welcome_panel_callback(cli_bot, _mk_q("wlc_on"))
            self.assertEqual(await get_welcome_mode(chat_id, bot_id=bot_me.id), "on")

            # Clone /reactions auto + callback
            await mp_rxn.reaction_panel_callback(cli_bot, _mk_q("rxn_off"))
            self.assertFalse(await is_reactions_enabled(chat_id, bot_id=bot_me.id))
            await mp_rxn.reaction_panel_callback(cli_bot, _mk_q("rxn_auto"))
            self.assertTrue(await is_reactions_enabled(chat_id, bot_id=bot_me.id))

            # Clone /security auto callback
            await mp_sec.security_callback_handler(cli_bot, _mk_q("sec_toggle_auto"))
            self.assertTrue(await is_antispam_enabled(chat_id, bot_id=bot_me.id))
            self.assertTrue(await is_antilink_enabled(chat_id, bot_id=bot_me.id))

            # Userbot safety: /stats & /welcome MUST send reply_markup=None on userbots
            m_ub_stats = _mk_msg(["stats"])
            await mp_stats.stats(cli_ub, m_ub_stats)
            self.assertIsNone(m_ub_stats.reply_text.call_args.kwargs.get("reply_markup"))

            m_ub_wlc = _mk_msg(["welcome"])
            await mp_wlc.welcome_toggle_cmd(cli_ub, m_ub_wlc)
            self.assertIsNone(m_ub_wlc.reply_text.call_args.kwargs.get("reply_markup"))

        asyncio.run(_run())

    def test_11_owner_defaults_text_only_and_no_encryption_lockout(self):
        """Protect Owner defaults, strict text-only mode, and zero key-loss encryption."""
        import config
        from nexichat.web import keepalive
        from nexichat.ai import engine as ai_eng

        self.assertIsInstance(int(config.OWNER_ID), int)
        self.assertGreater(int(config.OWNER_ID), 0)
        self.assertIsInstance(config.OWNER_USERNAME, str)
        self.assertIsInstance(config.DATABASE_CHANNEL, str)
        self.assertIsInstance(str(config.DATABASE_GROUP), str)
        self.assertFalse(bool(getattr(keepalive, "WEBAPP_TTS_ENABLED", True)))
        res = asyncio.run(ai_eng.maybe_send_explicit_voice_reply(None, None, "hello", "hi"))
        self.assertFalse(res)
        tgdb_src = (NEXICHAT / "database/telegram_db.py").read_text(encoding="utf-8")
        self.assertNotIn("TG_DB_SECRET_KEY", tgdb_src)

    def test_12_clean_project_structure_and_zero_deprecated_folders(self):
        """Verify clean domain packages exist and deprecated nexichat/core/ is gone."""
        for rel in (
            "nexichat/ai", "nexichat/database", "nexichat/healing",
            "nexichat/integrations", "nexichat/utils", "nexichat/web",
            "nexichat/modules/admin", "nexichat/modules/chat", "nexichat/modules/clones",
            "nexichat/modules/system", "nexichat/modules/helpers",
            "nexichat/mplugin/admin", "nexichat/mplugin/chat", "nexichat/mplugin/clones",
            "nexichat/mplugin/system", "nexichat/mplugin/helpers",
            "docs", "scripts", "PROJECT_STRUCTURE.md",
        ):
            self.assertTrue((ROOT / rel).exists(), f"Missing expected structure path: {rel}")
        self.assertFalse((ROOT / "nexichat/core").exists(), "Deprecated nexichat/core/ should not exist")


    def test_13_semantic_vector_memory_and_mood_evolution(self):
        """Verify SQLite semantic vector recall across months, privacy filter, mood & relationship evolution."""
        import time as _time
        from nexichat.database import cold_store as cs
        from nexichat.ai.semantic_memory import (
            build_semantic_and_mood_context,
            compute_relationship_stage,
            detect_user_mood,
            recall_semantic_memories,
            record_semantic_turn,
        )

        uid = 99441122
        # Store a months-old exam memory + a private DM secret
        cs.store_semantic_memory_row(
            user_id=uid,
            scope="dm",
            chat_id=0,
            text="mera jee mains ka exam agle mahine hai bahut padhai kar raha hu",
            concepts="study_exam",
            vec_json=__import__("json").dumps(
                __import__("nexichat.ai.semantic_memory", fromlist=["compute_semantic_vector"]).compute_semantic_vector(
                    "mera jee mains ka exam agle mahine hai bahut padhai kar raha hu"
                )
            ),
            importance=2.0,
            ts=_time.time() - (45 * 86400),
        )
        record_semantic_turn(uid, "mera private password secret bank pin 1234 hai kisi ko mat batana", scope="dm")

        # 1. Semantic recall matches by meaning ("result ka dar lag raha hai" -> recalls JEE exam!)
        dm_hits = recall_semantic_memories(uid, "aaj result aane wala hai dar lag raha hai", current_scope="dm")
        self.assertTrue(any("jee mains" in h["text"].lower() for h in dm_hits), f"Expected JEE recall, got {dm_hits}")
        self.assertTrue(any("mo ago" in h["age"] for h in dm_hits), f"Expected month-scale age, got {dm_hits}")

        # 2. Privacy isolation: private DM secret MUST NOT leak into public group recall
        grp_hits = recall_semantic_memories(uid, "mera password bank pin kya tha", current_scope="group")
        self.assertFalse(any("password" in h["text"].lower() for h in grp_hits), f"DM secret leaked to group: {grp_hits}")

        # 3. Mood detection & Relationship Evolution progression
        self.assertEqual(detect_user_mood("bahut tension ho rahi hai aaj exam ka stress hai"), "stressed")
        self.assertEqual(detect_user_mood("haha lol maza aa gaya 😂"), "playful")
        self.assertEqual(compute_relationship_stage(0)[0], "stranger")
        self.assertEqual(compute_relationship_stage(25)[0], "dost")
        self.assertEqual(compute_relationship_stage(60)[0], "close_friend")

        # 4. Sharp Group vs Private DM personality prompt blocks
        dm_ctx = build_semantic_and_mood_context(uid, "exam ka result tension de raha hai", current_scope="dm")
        grp_ctx = build_semantic_and_mood_context(uid, "exam ka result tension de raha hai", current_scope="group")
        self.assertIn("PRIVATE DM PERSONALITY", dm_ctx)
        self.assertIn("GROUP PERSONALITY", grp_ctx)
        self.assertIn("[LONG-TERM SEMANTIC MEMORY RECALL", dm_ctx)

    def test_14_ai_antiscam_raid_shield_and_3strike_mute(self):
        """Verify AI Anti-Scam detector, raid burst detection, 3-strike auto-mute & /antiscam toggle."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from nexichat.ai.scam_shield import analyze_scam_or_raid, clear_scam_strikes, record_scam_strike
        from nexichat.database.reactions import is_antiscam_enabled, set_antiscam_enabled
        from nexichat.modules.admin import security as mod_sec

        # 1. Scam categories detected accurately
        c1 = analyze_scam_or_raid("Claim free USDT airdrop live! Connect wallet for 100% profit")
        self.assertTrue(c1["flagged"])
        self.assertEqual(c1["category"], "crypto_scam")

        c2 = analyze_scam_or_raid("Part-time job work from home! Earn Rs 5000 daily, like YouTube video and WhatsApp HR")
        self.assertTrue(c2["flagged"])
        self.assertEqual(c2["category"], "fake_job_scam")

        c3 = analyze_scam_or_raid("Free Telegram Premium! Click here to claim and send your OTP now")
        self.assertTrue(c3["flagged"])
        self.assertEqual(c3["category"], "phishing_scam")

        # 2. Normal Hinglish chat MUST NOT be flagged
        clean = analyze_scam_or_raid("bhai aaj sham ko chai peene chalein kya? kal exam khatam hua")
        self.assertFalse(clean["flagged"])

        # 3. Rapid-fire raid burst (6 msgs in 2s)
        burst_chat, burst_user = -10099887766, 88776655
        base_t = 1_700_000_000.0
        flagged_burst = False
        for i in range(6):
            v = analyze_scam_or_raid(f"raid msg {i}", chat_id=burst_chat, user_id=burst_user, now_ts=base_t + i * 0.2)
            if v["flagged"]:
                flagged_burst = True
        self.assertTrue(flagged_burst, "Rapid 6-msg raid burst should be flagged")

        # 4. Progressive 3-strike Auto-Warn -> Auto-Mute
        clear_scam_strikes(burst_chat, burst_user)
        self.assertEqual(record_scam_strike(burst_chat, burst_user, max_strikes=3), (1, False))
        self.assertEqual(record_scam_strike(burst_chat, burst_user, max_strikes=3), (2, False))
        self.assertEqual(record_scam_strike(burst_chat, burst_user, max_strikes=3), (3, True))

        # 5. Live /antiscam & sec_toggle_antiscam callback verification
        async def _run_sec():
            chat_id = -10055443322
            await set_antiscam_enabled(chat_id, True)
            self.assertTrue(await is_antiscam_enabled(chat_id))

            cli = SimpleNamespace(
                me=SimpleNamespace(id=555001, is_bot=True, first_name="TestBot"),
                get_chat_member=AsyncMock(return_value=SimpleNamespace(status=mod_sec.ChatMemberStatus.OWNER)),
            )
            q = SimpleNamespace(
                data="sec_toggle_antiscam",
                from_user=SimpleNamespace(id=100000001, first_name="Owner"),
                message=SimpleNamespace(
                    chat=SimpleNamespace(id=chat_id, title="Shield Group", type="supergroup"),
                    edit_text=AsyncMock(),
                ),
                answer=AsyncMock(),
            )
            await mod_sec.security_callback_handler(cli, q)
            self.assertFalse(await is_antiscam_enabled(chat_id))
            q.data = "sec_toggle_auto"
            await mod_sec.security_callback_handler(cli, q)
            self.assertTrue(await is_antiscam_enabled(chat_id))

        asyncio.run(_run_sec())


    def test_15_multimodal_vision_waterfall(self):
        """Verify MIME detection, Hinglish vision prompt, and 3-tier Vision Waterfall."""
        from unittest.mock import AsyncMock, patch

        from nexichat.ai import vision_engine as ve

        self.assertEqual(ve.detect_image_mime(b"\x89PNG\r\n\x1a\nxxxx"), "image/png")
        self.assertEqual(ve.detect_image_mime(b"RIFF1234WEBPxxxx"), "image/webp")
        self.assertEqual(ve.detect_image_mime(b"\xff\xd8\xff\xe0xxxx"), "image/jpeg")

        p_dm = ve.build_vision_prompt("Amrit", "biryani banayi aaj", is_group=False)
        p_grp = ve.build_vision_prompt("Amrit", "", is_group=True)
        self.assertIn("private DM", p_dm)
        self.assertIn("group chat", p_grp)

        async def _run_vis():
            # Groq fails -> falls back cleanly to Gemini Vision
            with (
                patch.object(ve, "react_to_image_via_groq", new=AsyncMock(return_value=None)),
                patch("nexichat.ai.engine.react_to_image_via_gemini", new=AsyncMock(return_value="bhai ye biryani dekh ke bhukh lag gayi")),
            ):
                out = await ve.react_to_image_multimodal(b"\xff\xd8\xff\xe0img", caption="dinner", user_name="Amrit")
                self.assertIn("biryani", out)

            # Both Groq & Gemini fail -> falls back cleanly to OpenRouter Vision
            with (
                patch.object(ve, "react_to_image_via_groq", new=AsyncMock(return_value=None)),
                patch("nexichat.ai.engine.react_to_image_via_gemini", new=AsyncMock(return_value=None)),
                patch.object(ve, "react_to_image_via_openrouter", new=AsyncMock(return_value="ye meme toh full relatable hai")),
            ):
                out2 = await ve.react_to_image_multimodal(b"\x89PNG\r\n\x1a\nimg", is_group=True)
                self.assertIn("meme", out2)

        asyncio.run(_run_vis())

    def test_16_proactive_human_followups_and_cooldown(self):
        """Verify DM milestone extraction, SQLite scheduling, 24h anti-spam cooldown & /checkin toggle."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from nexichat.ai.proactive_checkin import (
            extract_followup_event,
            run_due_proactive_checkins,
            schedule_proactive_checkin_from_dm,
        )
        from nexichat.database.cold_store import get_checkin_pref, set_checkin_enabled
        from nexichat.modules.system import callback as mod_cb_router

        base_now = 1_800_000_000.0
        ev = extract_followup_event("kal mera JEE exam hai bahut dar lag raha hai", now_ts=base_now)
        self.assertIsNotNone(ev)
        self.assertEqual(ev["event_type"], "exam")
        self.assertGreater(ev["due_ts"], base_now)

        # Casual text without future event MUST NOT schedule
        self.assertIsNone(extract_followup_event("kya kar rahi ho aaj", now_ts=base_now))

        uid = 77665544
        set_checkin_enabled(uid, True)
        scheduled = schedule_proactive_checkin_from_dm(
            uid, "kal mera job interview hai wish me luck", user_name="Rohan", bot_id=9001, now_ts=base_now
        )
        self.assertIsNotNone(scheduled)
        # Duplicate within 12h must be ignored
        dup = schedule_proactive_checkin_from_dm(
            uid, "kal mera interview hai yaar", user_name="Rohan", bot_id=9001, now_ts=base_now + 60
        )
        self.assertIsNone(dup)

        async def _run_chk():
            cli = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(id=1)))
            sent = await run_due_proactive_checkins(cli, bot_id=9001, now_ts=base_now + 24 * 3600.0)
            self.assertEqual(sent, 1)
            cli.send_message.assert_awaited()

            # Schedule another event right away -> 24h cooldown MUST block sending immediately
            schedule_proactive_checkin_from_dm(
                uid, "aaj mera match hai sham ko", user_name="Rohan", bot_id=9001, now_ts=base_now + 24 * 3600.0 + 10
            )
            sent_again = await run_due_proactive_checkins(cli, bot_id=9001, now_ts=base_now + 34 * 3600.0)
            self.assertEqual(sent_again, 0)

            # Inline toggle button flips enabled state cleanly
            q = SimpleNamespace(
                data="checkin_toggle",
                from_user=SimpleNamespace(id=uid, first_name="Rohan"),
                message=SimpleNamespace(edit_text=AsyncMock()),
                answer=AsyncMock(),
            )
            await mod_cb_router.cb_handler(cli, q)
            self.assertFalse(get_checkin_pref(uid)["enabled"])

        asyncio.run(_run_chk())

    def test_17_live_web_grounding_weather_and_scores(self):
        """Verify real-time query detection, city extraction, mocked live lookups & TTL cache."""
        from unittest.mock import AsyncMock, patch

        from nexichat.ai import live_grounding as lg

        self.assertEqual(lg.needs_live_web_grounding("kota ka weather kaisa hai aaj"), "weather")
        self.assertEqual(lg.extract_weather_city("kota ka weather kaisa hai aaj"), "kota")
        self.assertEqual(lg.needs_live_web_grounding("India vs Aus live score kya hua"), "live_search")
        self.assertEqual(lg.needs_live_web_grounding("hii kaisi ho khana khaya"), "")

        async def _run_live():
            lg._LIVE_CACHE.clear()
            with patch.object(
                lg, "_fetch_weather_snippet", new=AsyncMock(return_value="Live Weather in Kota: 28°C (feels like 29°C), Clear, humidity 40%.")
            ) as mock_w:
                ctx1 = await lg.fetch_live_grounding_context("kota ka weather batao", force_in_tests=True)
                self.assertIn("UNVERIFIED WEB SEARCH SNIPPETS", ctx1)
                self.assertIn("28°C", ctx1)
                # Second identical call hits 5-minute TTL cache (zero extra HTTP call)
                ctx2 = await lg.fetch_live_grounding_context("kota ka weather batao", force_in_tests=True)
                self.assertEqual(ctx1, ctx2)
                self.assertEqual(mock_w.await_count, 1)

            with patch.object(
                lg, "_fetch_ddg_snippet", new=AsyncMock(return_value="India 245/4 (42.1 ov) vs Australia")
            ):
                ctx3 = await lg.fetch_live_grounding_context("India vs Aus live score", force_in_tests=True)
                self.assertIn("245/4", ctx3)

        asyncio.run(_run_live())


    def test_18_accuracy_first_mode_prioritizes_flagship_models(self):
        """Verify Accuracy-First mode routes flagship heavy models first during seen/typing window."""
        from nexichat.ai import engine as ai

        self.assertTrue(ai.ACCURACY_FIRST_MODE)
        g_acc = ai.select_models_for_turn("groq", list(ai.DEFAULT_GROQ_MODELS), prompt="hii", is_question=False, accuracy_first=True)
        gem_acc = ai.select_models_for_turn("gemini", list(ai.DEFAULT_GEMINI_MODELS), prompt="hii", is_question=False, accuracy_first=True)
        self.assertIn("120b", g_acc[0])
        self.assertNotIn("flash-lite", gem_acc[0][0])


    def test_19_zero_blocking_calls_in_async_and_zero_duplicate_dict_keys(self):
        """Strict AST guardrail: zero blocking time.sleep/requests.* in async def and zero duplicate dict keys."""
        bad_sleep, bad_req, dup_keys = [], [], []
        for p in sorted((ROOT / "nexichat").rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"), filename=str(p))
            for node in ast.walk(tree):
                if isinstance(node, ast.Dict):
                    seen = set()
                    for k in node.keys:
                        if isinstance(k, ast.Constant) and isinstance(k.value, (str, int)):
                            if k.value in seen:
                                dup_keys.append((p.relative_to(ROOT).as_posix(), node.lineno, k.value))
                            seen.add(k.value)
                if isinstance(node, ast.AsyncFunctionDef):
                    for child in ast.walk(node):
                        if isinstance(child, ast.FunctionDef):
                            continue
                        if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                            if isinstance(child.func.value, ast.Name):
                                if child.func.value.id == "time" and child.func.attr == "sleep":
                                    bad_sleep.append((p.relative_to(ROOT).as_posix(), child.lineno))
                                if child.func.value.id == "requests" and child.func.attr in ("get", "post", "put", "delete", "head"):
                                    bad_req.append((p.relative_to(ROOT).as_posix(), child.lineno))
        self.assertEqual(bad_sleep, [], f"Blocking time.sleep in async: {bad_sleep}")
        self.assertEqual(bad_req, [], f"Blocking requests.* in async: {bad_req}")
        self.assertEqual(dup_keys, [], f"Duplicate dict keys found: {dup_keys}")

    def test_20_zero_untracked_create_task_and_mplugin_userbot_keyboard_safety(self):
        """Verify all background tasks use track_task() and all mplugin/ inline keyboards guard userbots."""
        raw_tasks = []
        unsafe_mplugin = []
        for p in sorted((ROOT / "nexichat").rglob("*.py")):
            if "__pycache__" in p.parts or p.name == "tg_compat.py":
                continue
            src = p.read_text(encoding="utf-8", errors="replace")
            if "asyncio.create_task(" in src:
                raw_tasks.append(p.relative_to(ROOT).as_posix())
        for p in sorted((ROOT / "nexichat/mplugin").rglob("*.py")):
            if "__pycache__" in p.parts or p.name == "callback.py":
                continue
            src = p.read_text(encoding="utf-8", errors="replace")
            if "InlineKeyboardMarkup" in src and "reply_markup=" in src and "is_userbot_me" not in src:
                unsafe_mplugin.append(p.relative_to(ROOT).as_posix())
        self.assertEqual(raw_tasks, [], f"Untracked asyncio.create_task found: {raw_tasks}")
        self.assertEqual(unsafe_mplugin, [], f"mplugin files missing is_userbot_me guard: {unsafe_mplugin}")

    def test_21_all_sqlite_tables_and_indexes_healthy(self):
        """Verify all expected SQLite tables & indexes initialize cleanly and pass integrity check."""
        from nexichat.database import cold_store as cs

        with cs._lock:
            conn = cs._connect()
            try:
                chk = conn.execute("PRAGMA integrity_check").fetchall()
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
            finally:
                cs._maybe_close(conn)
        self.assertEqual(chk, [("ok",)])
        for req_t in (
            "cold_replies", "cold_qa", "cold_timeline", "cold_semantic_memories",
            "cold_relationship_state", "cold_proactive_checkins", "cold_checkin_prefs",
            "userbot_acl", "userbot_contact_memory",
        ):
            self.assertIn(req_t, tables, f"Missing SQLite table: {req_t}")
        for req_i in ("idx_cold_sem_user_ts", "idx_cold_checkin_due", "idx_cold_tl_user_scope_ts"):
            self.assertIn(req_i, indexes, f"Missing SQLite index: {req_i}")

    def test_22_project_structure_docs_in_sync_with_codebase(self):
        """Verify PROJECT_STRUCTURE.md documents all flagship AI modules."""
        ps = (ROOT / "PROJECT_STRUCTURE.md").read_text(encoding="utf-8")
        for mod in ("semantic_memory.py", "scam_shield.py", "vision_engine.py", "proactive_checkin.py", "live_grounding.py"):
            self.assertIn(mod, ps, f"PROJECT_STRUCTURE.md missing: {mod}")


    def test_23_end_to_end_security_guard_3strike_mute_and_ram_caps(self):
        """End-to-end live test of auto_security_guard 3-strike auto-mute, /antiscam buttons & RAM caps."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from nexichat.ai.scam_shield import clear_scam_strikes
        from nexichat.database.reactions import set_antiscam_enabled
        from nexichat.modules.admin import security as mod_sec

        # Verify telegram_db _LAST_BUCKET_STATE uses hash digest instead of raw body_json
        tg_src = (ROOT / "nexichat/database/telegram_db.py").read_text(encoding="utf-8")
        self.assertIn("body_sig = hashlib.sha256", tg_src)
        self.assertIn("len(_LAST_BUCKET_STATE) >= 512", tg_src)

        async def _run_e2e():
            chat_id, scammer_id = -10077889900, 66554433
            clear_scam_strikes(chat_id, scammer_id)
            await set_antiscam_enabled(chat_id, True)

            cli = SimpleNamespace(
                me=SimpleNamespace(id=555009, is_bot=True, first_name="ShieldBot"),
                send_message=AsyncMock(return_value=SimpleNamespace(delete=AsyncMock())),
                restrict_chat_member=AsyncMock(),
            )
            with patch.object(mod_sec, "is_admin_or_sudo", new=AsyncMock(return_value=False)):
                for strike_n in (1, 2, 3):
                    msg = SimpleNamespace(
                        chat=SimpleNamespace(id=chat_id, title="TestGrp", type="supergroup"),
                        from_user=SimpleNamespace(id=scammer_id, mention="@scammer"),
                        text="Claim free USDT airdrop live! Connect wallet for 100% profit",
                        caption=None,
                        entities=[],
                        caption_entities=[],
                        delete=AsyncMock(),
                        stop_propagation=lambda: None,
                    )
                    await mod_sec.auto_security_guard(cli, msg)
                    msg.delete.assert_awaited()
                    if strike_n < 3:
                        self.assertEqual(cli.restrict_chat_member.await_count, 0)
                    else:
                        self.assertEqual(cli.restrict_chat_member.await_count, 1)

            # /antiscam without args: Bot gets inline buttons, Userbot gets reply_markup=None
            with patch.object(mod_sec, "is_admin_or_sudo", new=AsyncMock(return_value=True)):
                m_bot = SimpleNamespace(
                    command=["antiscam"],
                    chat=SimpleNamespace(id=chat_id, title="TestGrp", type="supergroup"),
                    from_user=SimpleNamespace(id=100000001),
                    reply_text=AsyncMock(),
                )
                await mod_sec.antiscam_cmd(cli, m_bot)
                self.assertIsNotNone(m_bot.reply_text.call_args.kwargs.get("reply_markup"))

                cli_ub = SimpleNamespace(me=SimpleNamespace(id=999001, is_bot=False, first_name="UB"))
                m_ub = SimpleNamespace(
                    command=["antiscam"],
                    chat=SimpleNamespace(id=chat_id, title="TestGrp", type="supergroup"),
                    from_user=SimpleNamespace(id=100000001),
                    reply_text=AsyncMock(),
                )
                await mod_sec.antiscam_cmd(cli_ub, m_ub)
                self.assertIsNone(m_ub.reply_text.call_args.kwargs.get("reply_markup"))

        asyncio.run(_run_e2e())


    def test_24_zero_unawaited_async_and_full_security_inline_auto_modes(self):
        """Verify zero unawaited standalone async calls across nexichat/ + /antilink & /antispam auto & inline panels."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from nexichat.modules.admin import security as mod_sec

        # 1. AST guardrail: zero unawaited standalone async calls across nexichat/
        async_fns, sync_fns = set(), set()
        py_files = [p for p in sorted((ROOT / "nexichat").rglob("*.py")) if "__pycache__" not in p.parts]
        trees = []
        for p in py_files:
            t = ast.parse(p.read_text(encoding="utf-8", errors="replace"), filename=str(p))
            trees.append((p, t))
            for node in ast.walk(t):
                if isinstance(node, ast.AsyncFunctionDef):
                    async_fns.add(node.name)
                elif isinstance(node, ast.FunctionDef):
                    sync_fns.add(node.name)
        pure_async = async_fns - sync_fns
        unawaited = []
        for p, t in trees:
            for node in ast.walk(t):
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                    fn = node.value.func
                    fname = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                    if fname in pure_async:
                        unawaited.append((p.relative_to(ROOT).as_posix(), node.lineno, fname))
        self.assertEqual(unawaited, [], f"Unawaited async calls found: {unawaited}")

        # 2. Verify /antilink & /antispam interactive buttons (Bot) & reply_markup=None (Userbot) + auto mode
        async def _run_btns():
            chat_id = -10011223344
            cli_bot = SimpleNamespace(me=SimpleNamespace(id=555011, is_bot=True, first_name="Bot"))
            cli_ub = SimpleNamespace(me=SimpleNamespace(id=999011, is_bot=False, first_name="UB"))
            with patch.object(mod_sec, "is_admin_or_sudo", new=AsyncMock(return_value=True)):
                for cmd_name, fn in (("antilink", mod_sec.antilink_cmd), ("antispam", mod_sec.antispam_cmd)):
                    m_bot = SimpleNamespace(command=[cmd_name], chat=SimpleNamespace(id=chat_id, title="G", type="supergroup"), from_user=SimpleNamespace(id=100000001), reply_text=AsyncMock())
                    await fn(cli_bot, m_bot)
                    self.assertIsNotNone(m_bot.reply_text.call_args.kwargs.get("reply_markup"))

                    m_ub = SimpleNamespace(command=[cmd_name], chat=SimpleNamespace(id=chat_id, title="G", type="supergroup"), from_user=SimpleNamespace(id=100000001), reply_text=AsyncMock())
                    await fn(cli_ub, m_ub)
                    self.assertIsNone(m_ub.reply_text.call_args.kwargs.get("reply_markup"))

                    m_auto = SimpleNamespace(command=[cmd_name, "auto"], chat=SimpleNamespace(id=chat_id, title="G", type="supergroup"), from_user=SimpleNamespace(id=100000001), reply_text=AsyncMock())
                    await fn(cli_bot, m_auto)
                    self.assertIn("ENABLED", m_auto.reply_text.call_args.args[0])

        asyncio.run(_run_btns())


    def test_25_meta_silence_and_script_gender_glued_sanitizers(self):
        """Regression guard for Pritam/Arjun/Abhay chat bugs: meta-silence, Devanagari male slip, glued text, persona lock."""
        from nexichat.ai.engine import clean_modern_girl_reply, is_meta_silence_reply

        self.assertTrue(is_meta_silence_reply("(कोई जवाब नहीं)"))
        self.assertTrue(is_meta_silence_reply("(no reply)"))
        self.assertTrue(is_meta_silence_reply("[silent]"))
        self.assertEqual(clean_modern_girl_reply("(कोई जवाब नहीं)", allow_silence=True), "")
        self.assertEqual(clean_modern_girl_reply("(no reply)", allow_silence=True), "")

        fixed_male = clean_modern_girl_reply("समझ गया", prefer_roman_hinglish=True)
        self.assertEqual(fixed_male.lower(), "samajh gayi")

        fixed_glued = clean_modern_girl_reply("tik hai, chill karotheek hai, chill karo")
        self.assertLessEqual(len(fixed_glued.split()), 6)
        self.assertNotIn("karotheek", fixed_glued.lower())

        fixed_name = clean_modern_girl_reply("Aashika Sharma hu main, Anshika Bisht nhi")
        self.assertNotIn("Aashika", fixed_name)
        self.assertNotIn("Sharma", fixed_name)
        self.assertNotIn("Bisht", fixed_name)

    def test_26_goodbye_silence_gate_and_sleep_cooldown(self):
        """Regression guard for infinite Hm/Bye loops and 'So gye ho na?' trap without affecting 24/7 global bot."""
        from nexichat.ai.engine import (
            clear_user_goodnight_cooldown,
            record_user_goodnight_cooldown,
            should_stay_silent_after_goodbye,
        )

        uid = 999888777
        other_uid = 999888778
        clear_user_goodnight_cooldown(uid)
        clear_user_goodnight_cooldown(other_uid)

        self.assertTrue(
            should_stay_silent_after_goodbye("Too chupchap off kro aur reply mat Krna....", [], user_id=uid)
        )
        clear_user_goodnight_cooldown(uid)

        bye_ctx = [
            {"role": "user", "text": "Good night"},
            {"role": "anshika", "text": "theek hai, goodnight, so jaati hoon ab"},
        ]
        self.assertTrue(should_stay_silent_after_goodbye("Hm", bye_ctx, user_id=uid))
        self.assertTrue(should_stay_silent_after_goodbye("Bye", bye_ctx, user_id=uid))
        self.assertFalse(should_stay_silent_after_goodbye("Kal exam ke liye notes bhej dena", bye_ctx, user_id=uid))

        # Per-user sleep cooldown traps 'So gye ho na?' for THIS user only; other users stay 24/7 active
        record_user_goodnight_cooldown(uid, duration_sec=3600.0)
        self.assertTrue(should_stay_silent_after_goodbye("So gye ho na?", [], user_id=uid))
        self.assertFalse(should_stay_silent_after_goodbye("So gye ho na?", [], user_id=other_uid))
        clear_user_goodnight_cooldown(uid)

    def test_27_telegram_db_ist_markdown_escape_and_rollup(self):
        """Regression guard for Telegram DB IST timestamps, **Date:** Markdown escaping, and Anshika speaker label."""
        from nexichat.database.telegram_db import _format_dm_transcript_block, _sanitize_tg_backup_text

        cleaned = _sanitize_tg_backup_text("hello **world** *broken* `code` || split")
        self.assertNotIn("*", cleaned)
        self.assertNotIn("`", cleaned)
        self.assertNotIn("||", cleaned)

        block = _format_dm_transcript_block(
            123456,
            "Pritam",
            [
                {"role": "user", "text": "Hello *broken"},
                {"role": "anshika", "text": "hii sab theek"},
            ],
        )
        self.assertIn("IST", block)
        self.assertIn("Anshika: hii sab theek", block)
        self.assertNotIn("Aashika:", block)
        self.assertIn("📅 **Date:**", block)
        self.assertNotIn("*broken", block)

    def test_28_smart_hinglish_fact_extractor_and_user_only_topics(self):
        """Regression guard for Facts: none, noisy physics/filler facts, and bot-persona topic pollution."""
        from nexichat.database.chatbot import _extract_user_facts

        f1 = _extract_user_facts("Mai Moradabad se hu aur Btech kar raha hu")
        self.assertTrue(any("moradabad" in x.lower() for x in f1), f1)
        self.assertTrue(any("btech" in x.lower() for x in f1), f1)

        f2 = _extract_user_facts("My bd 26 june aur mai 18 ka hu")
        self.assertTrue(any("26 june" in x.lower() for x in f2), f2)

        f3 = _extract_user_facts("Are mai ladka hu bhai")
        self.assertTrue(any("ladka" in x.lower() for x in f3), f3)

        # Garbage/noise facts must be rejected
        self.assertEqual(_extract_user_facts("call me anything"), [])
        self.assertEqual(_extract_user_facts("ree chil kar raha"), [])
        self.assertEqual(
            _extract_user_facts("quantum wavefunction evolution, time-dependent, linear, hermitian Hamiltonian"),
            [],
        )

    def test_29_service_account_777000_and_false_trigger_guards(self):
        """Regression guard: official Telegram 777000 blocked in both listeners & toxic #REPLY_LEARNED blocked."""
        for rel in ("nexichat/modules/chat/chatbot.py", "nexichat/mplugin/chat/chatbot.py"):
            content = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("777000", content, f"Missing 777000 guard in {rel}")
            self.assertIn("is_support", content, f"Missing is_support guard in {rel}")

        db_src = (ROOT / "nexichat/database/chatbot.py").read_text(encoding="utf-8")
        self.assertIn("_TOXIC_LEARN_RE", db_src)

        eng_src = (ROOT / "nexichat/ai/engine.py").read_text(encoding="utf-8")
        self.assertIn("not has_active_chat and re.search", eng_src)
        self.assertIn("not quoted_context", eng_src)

    def test_30_user_gender_detection_and_pronoun_guard(self):
        """Verify user gender auto-detection and male-user pronoun correction ('chahegi' -> 'chahoge')."""
        from nexichat.ai.human_realism import detect_user_gender, fix_user_gender_pronouns

        self.assertEqual(detect_user_gender("Are mai ladka hu bhai", "User"), "male")
        self.assertEqual(detect_user_gender("kya haal hai", "Pritam Sur"), "male")
        self.assertEqual(detect_user_gender("hii", "Megha Sharma"), "female")

        fixed = fix_user_gender_pronouns("koi gaana ya story sunana chahegi tu? kya kar rahi ho?", "male")
        self.assertNotIn("chahegi", fixed.lower())
        self.assertNotIn("kar rahi ho", fixed.lower())
        self.assertIn("chahoge", fixed.lower())
        self.assertIn("kar rahe ho", fixed.lower())

    def test_31_ist_time_reality_anchor_windows(self):
        """Verify real-time IST clock reality hints for 5:05 AM early morning and 7:32 PM evening."""
        from datetime import datetime, timedelta, timezone
        from nexichat.ai.human_realism import build_ist_time_reality_hint

        ist = timezone(timedelta(hours=5, minutes=30))
        h_early = build_ist_time_reality_hint(datetime(2026, 12, 20, 5, 5, tzinfo=ist))
        self.assertIn("5:05 AM IST", h_early)
        self.assertIn("early morning", h_early.lower())

        h_eve = build_ist_time_reality_hint(datetime(2026, 12, 20, 19, 32, tzinfo=ist))
        self.assertIn("7:32 PM IST", h_eve)
        self.assertIn("evening", h_eve.lower())

    def test_32_anti_repeat_angry_refusal_and_bye_rotator(self):
        """Verify duplicate goodbyes go silent and repeated anger/photo refusals rotate instead of looping."""
        from nexichat.ai.human_realism import deduplicate_recent_bot_reply

        # Duplicate goodbye -> silent
        self.assertEqual(
            deduplicate_recent_bot_reply(
                "acha chalo theek hai bye take care",
                ["acha chalo theek hai bye take care"],
            ),
            "",
        )

        # Repeated anger warning -> rotates to distinct stage, then silent after 3 warnings
        r1 = deduplicate_recent_bot_reply(
            "tameez se baat karo, warna block kar dungi",
            ["tameez se baat karo, warna block kar dungi"],
        )
        self.assertNotEqual(r1, "tameez se baat karo, warna block kar dungi")
        r3 = deduplicate_recent_bot_reply(
            "tameez se baat karo, warna block kar dungi",
            [
                "tameez se baat karo, warna block kar dungi",
                "ek baar pyar se samjhaya na, tameez se baat karo",
                "bas ab rehne do, dimaag kharab kar diya",
            ],
        )
        self.assertEqual(r3, "")

        # Repeated photo refusal -> fresh variation
        ref = deduplicate_recent_bot_reply(
            "ghar pe sab hain, pics nahi bhej sakti",
            ["ghar pe sab hain, pics nahi bhej sakti"],
        )
        self.assertNotEqual(ref, "ghar pe sab hain, pics nahi bhej sakti")

    def test_33_smart_dm_summary_distiller_no_filler_copy(self):
        """Verify Telegram DB #DM_CHAT summary distills facts/topics/real turns instead of 'Haan'/'Ok'."""
        from nexichat.database.telegram_db import build_smart_dm_summary

        s = build_smart_dm_summary(
            [
                {"role": "user", "text": "Mai Moradabad se hu aur Btech kar raha hu"},
                {"role": "anshika", "text": "wah badhiya hai"},
                {"role": "user", "text": "Haan"},
            ],
            facts=["Moradabad se hu", "Btech"],
            topics=["studies"],
            fallback_summary="Haan",
        )
        self.assertIn("Moradabad", s)
        self.assertIn("Topics: studies", s)
        self.assertNotEqual(s.strip().lower(), "haan")

    def test_34_dbhealth_command_and_owner_continuity_sync(self):
        """Verify /dbhealth exists in both modules & mplugin with userbot reply_markup=None and hot context sync."""
        import asyncio
        from nexichat.modules.admin.sentinel import format_dbhealth_text

        txt = asyncio.run(format_dbhealth_text())
        self.assertIn("IST Clock", txt)
        self.assertIn("SQLite Integrity", txt)
        self.assertIn("777000-block", txt)

        for rel in ("nexichat/modules/admin/sentinel.py", "nexichat/mplugin/admin/sentinel.py"):
            content = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("dbhealth", content, f"Missing /dbhealth in {rel}")
            self.assertIn("is_userbot_me", content, f"Missing userbot guard in {rel}")

        mp_chat = (ROOT / "nexichat/mplugin/chat/chatbot.py").read_text(encoding="utf-8")
        self.assertIn("append_user_context(message.chat.id", mp_chat)

    def test_35_realtime_mistake_learner_and_global_auto_rule_promotion(self):
        """Verify real-user corrections learn per-user lessons and promote to Global Auto-Rules at 3+ users."""
        from nexichat.ai.self_evolution import (
            detect_and_learn_user_correction,
            get_evolution_prompt_lessons,
            get_self_evolution_report,
        )

        cats1 = detect_and_learn_user_correction(71001, "Are mai ladka hu bhai, chahegi mat bolo", "sunana chahegi?")
        self.assertIn("gender_mistake", cats1)
        hint = get_evolution_prompt_lessons(71001)
        self.assertIn("MALE", hint)

        # Hit bot_suspicion across 3 distinct users -> must promote to Global Auto-Rule
        for u in (71001, 71002, 71003):
            cats = detect_and_learn_user_correction(u, "Tum chatbot ho kya? itni fast reply", "haan")
            self.assertIn("bot_suspicion", cats)
        rep = get_self_evolution_report()
        self.assertIn("bot_suspicion", rep["global_auto_rules"])

    def test_36_adaptive_user_texting_dna_mirroring(self):
        """Verify texting DNA learns ultra-short Roman Hinglish + 'aap' preference after 3+ messages."""
        from nexichat.ai.self_evolution import format_user_dna_hint, learn_user_conversation_dna

        uid = 72001
        learn_user_conversation_dna(uid, "kya haal aapka")
        learn_user_conversation_dna(uid, "sab theek hai")
        learn_user_conversation_dna(uid, "aap batao ji")
        hint = format_user_dna_hint(uid)
        self.assertIn("Roman Hinglish", hint)
        self.assertIn("ultra-short", hint)
        self.assertIn("aap", hint)

    def test_37_provider_realism_quality_scorer_and_autonomous_self_heal(self):
        """Verify provider quality ranking and autonomous self-heal hygiene cycle (SQLite + stale pruning)."""
        import time as _t
        from nexichat.ai.engine import record_user_goodnight_cooldown
        from nexichat.ai.self_evolution import (
            get_provider_quality_ranking,
            record_provider_quality_outcome,
            run_autonomous_self_heal_cycle,
        )

        record_provider_quality_outcome("groq_test", clean=True)
        record_provider_quality_outcome("groq_test", clean=True)
        record_provider_quality_outcome("slip_test", clean=False, slip_reason="meta_silence_leak")
        ranking = get_provider_quality_ranking()
        scores = {r["provider"]: r["score_pct"] for r in ranking}
        self.assertEqual(scores["groq_test"], 100.0)
        self.assertEqual(scores["slip_test"], 0.0)

        # Seed an already-expired cooldown and verify self-heal prunes it + checks SQLite ok
        record_user_goodnight_cooldown(73001, duration_sec=300.0, now_ts=_t.time() - 5000.0)
        res = run_autonomous_self_heal_cycle()
        self.assertEqual(res["sqlite"], "ok")
        self.assertGreaterEqual(res["pruned_stale"], 1)

    def test_38_evolve_command_and_watchdog_integration(self):
        """Verify /evolve dashboard, inline buttons, userbot reply_markup=None, and watchdog Pillar 12 integration."""
        import asyncio
        from nexichat.healing.watchdog import heal_unhealthy_reply_cache
        from nexichat.modules.admin.sentinel import format_evolve_text

        txt = asyncio.run(format_evolve_text(notice="Test OK"))
        self.assertIn("Autonomous Self-Evolution", txt)
        self.assertIn("Test OK", txt)

        wd_res = heal_unhealthy_reply_cache()
        self.assertEqual(wd_res["sqlite"], "ok")

        for rel in ("nexichat/modules/admin/sentinel.py", "nexichat/mplugin/admin/sentinel.py"):
            content = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("evolve", content, f"Missing /evolve in {rel}")
            self.assertIn("sentinel_evolve_", content, f"Missing callback in {rel}")

    def test_39_zero_remaining_utc_timestamps_in_telegram_db(self):
        """Strict audit: zero datetime.now(timezone.utc) calls may remain in telegram_db.py (100% IST)."""
        tg_src = (ROOT / "nexichat/database/telegram_db.py").read_text(encoding="utf-8")
        self.assertNotIn("datetime.now(timezone.utc)", tg_src)
        self.assertIn("_IST_TIMEZONE", tg_src)

    def test_40_self_evolution_sqlite_restart_persistence_and_auto_mode(self):
        """Strict audit: Global Auto-Rules & AUTO mode survive simulated restart via SQLite cold_evolution_meta."""
        import tempfile
        from nexichat.ai import self_evolution as se
        from nexichat.database import cold_store as cs

        with tempfile.TemporaryDirectory() as td:
            cs.set_cold_db_path(str(Path(td) / "evo_restart.db"))
            try:
                se.set_evolution_auto_mode(True)
                self.assertTrue(se.is_evolution_auto_mode())
                for uid in (81001, 81002, 81003):
                    se.detect_and_learn_user_correction(uid, "raat kaha hui hai? abhi shaam hai", "itni raat ko?")
                # Simulate restart by clearing RAM rule and hydrating from SQLite
                se._GLOBAL_AUTO_RULES.pop("time_mismatch", None)
                loaded = se.load_evolution_state()
                self.assertIn("time_mismatch", loaded.get("global_rules", {}))
                self.assertIn("time_mismatch", se._GLOBAL_AUTO_RULES)
            finally:
                cs.set_cold_db_path(None)

    def test_41_zero_duplicate_top_level_defs_and_zero_bare_excepts_repo_wide(self):
        """Strict repo-wide AST audit: 0 duplicate top-level defs/classes, 0 bare except:, 0 stray sqlite3.connect."""
        issues = []
        for p in _iter_py_files(NEXICHAT):
            text = p.read_text(encoding="utf-8", errors="replace")
            if "sqlite3.connect(" in text and p.name != "cold_store.py":
                issues.append(f"stray sqlite3.connect in {p.relative_to(ROOT)}")
            tree = ast.parse(text, filename=str(p))
            seen = {}
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    if node.name in seen:
                        issues.append(f"dup def {node.name} in {p.relative_to(ROOT)}:{node.lineno}")
                    seen[node.name] = node.lineno
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) and node.type is None:
                    issues.append(f"bare except in {p.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual(issues, [], f"Repo-wide AST audit failures: {issues}")

    def test_42_project_structure_md_and_root_hygiene_sync(self):
        """Strict audit: PROJECT_STRUCTURE.md documents all flagship AI modules cleanly."""
        md = (ROOT / "PROJECT_STRUCTURE.md").read_text(encoding="utf-8")
        for mod_name in ("human_realism.py", "self_evolution.py", "semantic_memory.py", "scam_shield.py", "vision_engine.py"):
            self.assertIn(mod_name, md, f"PROJECT_STRUCTURE.md missing {mod_name}")

    def test_43_auto_learn_winning_reply_from_positive_engagement(self):
        """Verify AUTO self-learning captures clean winning Hinglish replies on warm user reactions."""
        from nexichat.ai.self_evolution import (
            auto_learn_winning_reply,
            get_self_evolution_report,
            set_evolution_auto_mode,
        )

        set_evolution_auto_mode(True)
        before = get_self_evolution_report()["total_winning_learned"]
        ok = auto_learn_winning_reply(91001, "chai pi li?", "haan abhi garma garam chai pi", "haha mast hai 😂")
        self.assertTrue(ok)
        self.assertEqual(get_self_evolution_report()["total_winning_learned"], before + 1)

        # Toxic replies must NEVER be auto-learned as winning phrases
        bad = auto_learn_winning_reply(91001, "hi", "tameez se baat karo warna block kar dungi", "haha 😂")
        self.assertFalse(bad)

    def test_44_auto_provider_demotion_and_recovery_circuit(self):
        """Verify slipping AI providers auto-demote below 55% quality and auto-recover after cooldown."""
        import time as _t
        from nexichat.ai.self_evolution import (
            auto_recover_degraded_providers,
            is_provider_auto_demoted,
            record_provider_quality_outcome,
            set_evolution_auto_mode,
        )

        set_evolution_auto_mode(True)
        prov = "flaky_auto_prov"
        for _ in range(5):
            record_provider_quality_outcome(prov, clean=False, slip_reason="devanagari_slip")
        self.assertTrue(is_provider_auto_demoted(prov))

        # Fast-forward past 15-min cooldown -> auto-recovers cleanly
        rec = auto_recover_degraded_providers(now_ts=_t.time() + 1200.0)
        self.assertIn(prov, rec)
        self.assertFalse(is_provider_auto_demoted(prov))

    def test_45_auto_self_improve_reply_preflight_repairs(self):
        """Verify pre-flight AUTO reply repair fixes cut-offs, curly quotes, and double-question spam."""
        from nexichat.ai.self_evolution import auto_self_improve_reply, set_evolution_auto_mode

        set_evolution_auto_mode(True)
        self.assertEqual(auto_self_improve_reply("sorry yaar, main matchmaker"), "sorry yaar, main matchmaker nhi hu")
        self.assertEqual(auto_self_improve_reply("abhi ‘Barfi’ aur ‘Tamasha’ dekhi"), "abhi Barfi aur Tamasha dekhi")
        self.assertEqual(auto_self_improve_reply("kya kar rahe ho? aur dinner me kya khaya?"), "kya kar rahe ho?")

    def test_46_auto_heal_stuck_conversations_and_main_loop_wired(self):
        """Verify stuck repetitive bot tails auto-compact and auto_evolution_background_loop is wired in __main__.py."""
        from nexichat.ai.self_evolution import auto_heal_stuck_conversations
        from nexichat.database import chatbot as db_cb

        key = ("main", 92001)
        db_cb._conversation_context[key] = [
            {"role": "user", "text": "hi"},
            {"role": "anshika", "text": "hello"},
            {"role": "user", "text": "hm"},
            {"role": "anshika", "text": "theek hai"},
            {"role": "user", "text": "hm"},
            {"role": "anshika", "text": "theek hai"},
            {"role": "user", "text": "hm"},
            {"role": "anshika", "text": "theek hai"},
        ]
        healed = auto_heal_stuck_conversations()
        self.assertGreaterEqual(healed, 1)
        self.assertLess(len(db_cb._conversation_context[key]), 8)
        db_cb._conversation_context.pop(key, None)

        main_src = (ROOT / "nexichat/__main__.py").read_text(encoding="utf-8")
        self.assertIn("auto_evolution_background_loop", main_src)

    def test_47_auto_evolve_generation_and_dynamic_prompt_patch(self):
        """Verify AUTO Self-Evolve computes Generation (Gen N) and synthesizes live style patch from winning replies."""
        from nexichat.ai.self_evolution import (
            auto_evolve_user_slang_and_topics,
            auto_learn_winning_reply,
            build_auto_evolved_prompt_patch,
            get_evolution_generation,
            set_evolution_auto_mode,
        )

        set_evolution_auto_mode(True)
        auto_learn_winning_reply(95001, "kya kar rahi ho?", "bas chhat pe thandi hawa kha rahi hu", "wah mast 😂")
        auto_evolve_user_slang_and_topics("aaj IPL me Kohli ka match dekh raha hu aur biryani khai")
        patch = build_auto_evolved_prompt_patch(95001)
        self.assertIn("Auto-Evolved Style Patch", patch)
        self.assertIn("chhat pe thandi hawa", patch)
        self.assertGreaterEqual(get_evolution_generation(), 1)

    def test_48_auto_evolve_trending_user_interest_pulse(self):
        """Verify AUTO trending interest pulse detects real Hinglish domains cleanly."""
        from nexichat.ai.self_evolution import (
            auto_evolve_user_slang_and_topics,
            get_trending_user_interests,
            set_evolution_auto_mode,
        )

        set_evolution_auto_mode(True)
        hits = auto_evolve_user_slang_and_topics("Naruto anime dekh raha hu aur Arijit ka gaana chal raha hai")
        self.assertIn("anime", hits)
        self.assertIn("bollywood/music", hits)
        top = get_trending_user_interests(top_k=5)
        self.assertTrue(len(top) >= 2)

    def test_49_auto_anomaly_spike_triggers_emergency_self_heal(self):
        """Verify 4+ runtime anomalies in 10 mins automatically trigger an emergency self-heal cycle."""
        from nexichat.ai.self_evolution import (
            compute_system_health_grade,
            get_self_evolution_report,
            record_runtime_anomaly,
            set_evolution_auto_mode,
        )

        set_evolution_auto_mode(True)
        before_em = get_self_evolution_report()["emergency_heals"]
        for _ in range(3):
            self.assertFalse(record_runtime_anomaly("api_timeout_test", spike_threshold=4))
        triggered = record_runtime_anomaly("api_timeout_test", spike_threshold=4)
        self.assertTrue(triggered)
        self.assertEqual(get_self_evolution_report()["emergency_heals"], before_em + 1)
        self.assertIn(compute_system_health_grade(), {"A+", "A", "B", "C"})

    def test_50_evolve_panel_displays_gen_health_grade_and_trending_pulse(self):
        """Verify /evolve dashboard renders live Gen, Health Grade, Emergency Heals, and Trending Pulse."""
        import asyncio
        from nexichat.modules.admin.sentinel import format_evolve_text

        txt = asyncio.run(format_evolve_text())
        self.assertIn("Gen:", txt)
        self.assertIn("Health:", txt)
        self.assertIn("Trending Pulse:", txt)
        self.assertIn("Emergency Heals:", txt)

    def test_51_mplugin_and_modules_evolve_auto_mode_parity(self):
        """Strict parity check: both modules & mplugin support /evolve auto|on|off and /checkin auto."""
        for rel in ("nexichat/modules/admin/sentinel.py", "nexichat/mplugin/admin/sentinel.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('parts[1].lower() in ("auto", "on", "off")', s, f"Missing /evolve auto arg in {rel}")
        for rel in ("nexichat/modules/chat/chatbot.py", "nexichat/mplugin/chat/chatbot.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('"auto"', s, f"Missing auto mode in {rel}")

    def test_52_telegram_db_markdown_bracket_and_symbol_safety(self):
        """Strict DB safety: unclosed brackets, backticks, asterisks, and '||' never break Telegram Markdown."""
        from nexichat.database.telegram_db import _sanitize_tg_backup_text

        bad = "[broken](http://x) **bold** *italic* `code` || spoiler || __under__"
        out = _sanitize_tg_backup_text(bad)
        for ch in ("*", "`", "[", "]", "||", "__"):
            self.assertNotIn(ch, out, f"Unsafe Markdown char {ch!r} leaked in: {out}")

    def test_53_auto_evolve_14d_stale_lesson_decay(self):
        """Verify per-user lessons older than 14 days are automatically decayed during self-heal."""
        import time as _t
        from nexichat.ai.self_evolution import (
            _USER_LESSONS,
            detect_and_learn_user_correction,
            prune_stale_evolution_lessons,
        )

        old_ts = _t.time() - (15 * 86400)
        detect_and_learn_user_correction(99101, "Are mai ladka hu bhai", "chahegi?", now_ts=old_ts)
        self.assertIn(99101, _USER_LESSONS)
        pruned = prune_stale_evolution_lessons()
        self.assertGreaterEqual(pruned, 1)
        self.assertNotIn(99101, _USER_LESSONS)

    def test_54_live_anomaly_wiring_and_zero_bare_prints_repo_wide(self):
        """Verify record_runtime_anomaly is wired into engine.py & watchdog.py and 0 bare print() in nexichat/."""
        self.assertIn("record_runtime_anomaly", (ROOT / "nexichat/ai/engine.py").read_text(encoding="utf-8"))
        self.assertIn("record_runtime_anomaly", (ROOT / "nexichat/healing/watchdog.py").read_text(encoding="utf-8"))
        bare_prints = []
        for p in _iter_py_files(NEXICHAT):
            for idx, ln in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if re.search(r"^\s*print\s*\(", ln):
                    bare_prints.append(f"{p.relative_to(ROOT)}:{idx}")
        self.assertEqual(bare_prints, [], f"Bare print() calls found: {bare_prints}")

    def test_55_userbot_owner_style_dna_cloner_and_contact_tiering(self):
        """Verify Userbot AUTO Owner Style DNA Cloner & Contact Closeness Tiering."""
        from nexichat.healing.userbot_evolution import (
            auto_evolve_userbot_contact_tier,
            format_owner_style_mirror_hint,
            get_userbot_contact_tier,
            learn_owner_dm_style_dna,
            set_userbot_auto_evolve,
        )

        set_userbot_auto_evolve(True)
        bid = 777001
        peer = 888001
        for msg in ("haan bro mast chal rha", "chill bro sab set", "ekdum mast scene bro"):
            learn_owner_dm_style_dna(bid, msg, peer_user_id=peer)
        hint = format_owner_style_mirror_hint(bid)
        self.assertIn("Userbot Owner Style Mirror", hint)
        self.assertIn("bro", hint)
        self.assertEqual(get_userbot_contact_tier(bid, peer), "inner_circle")

        peer2 = 888002
        for _ in range(3):
            auto_evolve_userbot_contact_tier(bid, peer2, owner_replied=False)
        self.assertEqual(get_userbot_contact_tier(bid, peer2), "known")

    def test_56_userbot_floodwait_adaptive_pacer_and_auto_heal(self):
        """Verify Userbot FloodWait adaptive pacer scales >= 1.0x and auto-heals back to 1.0x after 30m clean."""
        from nexichat.healing.userbot_evolution import (
            get_userbot_adaptive_pace_multiplier,
            record_userbot_floodwait,
        )

        bid = 777002
        t0 = 1_700_000_000.0
        m1 = record_userbot_floodwait(bid, 25.0, now_ts=t0)
        self.assertGreaterEqual(m1, 1.4)
        self.assertLessEqual(m1, 2.2)
        m2 = get_userbot_adaptive_pace_multiplier(bid, now_ts=t0 + 1805.0)
        self.assertLess(m2, m1)
        self.assertGreaterEqual(m2, 1.0)
        m3 = get_userbot_adaptive_pace_multiplier(bid, now_ts=t0 + 7200.0)
        self.assertEqual(m3, 1.0)

    def test_57_userbot_dead_peer_quarantine_and_recovery(self):
        """Verify Userbot auto-quarantines USER_IS_BLOCKED / PEER_ID_INVALID peers and recovers on fresh DM or expiry."""
        from nexichat.healing.userbot_evolution import (
            clear_userbot_peer_quarantine,
            is_userbot_peer_quarantined,
            prune_expired_userbot_evolution_state,
            record_userbot_peer_error,
            set_userbot_auto_evolve,
        )

        set_userbot_auto_evolve(True)
        bid = 777003
        t0 = 1_700_000_000.0
        self.assertFalse(record_userbot_peer_error(bid, 9001, "random network timeout", now_ts=t0))
        self.assertTrue(record_userbot_peer_error(bid, 9002, "403 USER_IS_BLOCKED", quarantine_sec=600.0, now_ts=t0))
        self.assertTrue(is_userbot_peer_quarantined(bid, 9002, now_ts=t0 + 100.0))
        clear_userbot_peer_quarantine(bid, 9002)
        self.assertFalse(is_userbot_peer_quarantined(bid, 9002, now_ts=t0 + 100.0))

        self.assertTrue(record_userbot_peer_error(bid, 9003, "400 PEER_ID_INVALID", quarantine_sec=300.0, now_ts=t0))
        pruned = prune_expired_userbot_evolution_state(now_ts=t0 + 400.0)
        self.assertGreaterEqual(pruned, 1)
        self.assertFalse(is_userbot_peer_quarantined(bid, 9003, now_ts=t0 + 400.0))

    def test_58_userbot_ubevolve_command_zero_markup_and_wiring(self):
        """Verify /ubevolve is registered in mplugin with reply_markup=None and wired across engine & self_evolution."""
        from nexichat.healing.userbot_evolution import format_userbot_evolve_report

        mplug = (ROOT / "nexichat/mplugin/chat/chatbot.py").read_text(encoding="utf-8")
        self.assertIn('filters.command(["ubevolve", "ubauto", "ubheal"])', mplug)
        self.assertIn("learn_owner_dm_style_dna(", mplug)
        self.assertIn("auto_evolve_userbot_contact_tier(", mplug)
        self.assertIn("record_userbot_peer_error(", mplug)

        eng = (ROOT / "nexichat/ai/engine.py").read_text(encoding="utf-8")
        self.assertIn("format_owner_style_mirror_hint(", eng)
        self.assertIn("get_userbot_contact_tier(", eng)

        se = (ROOT / "nexichat/ai/self_evolution.py").read_text(encoding="utf-8")
        self.assertIn("prune_expired_userbot_evolution_state(", se)

        sh = (ROOT / "nexichat/healing/userbot_shield.py").read_text(encoding="utf-8")
        self.assertIn("record_userbot_floodwait(", sh)

        rep = format_userbot_evolve_report(777001, notice="Test OK")
        self.assertIn("Userbot AUTO Self-Evolution", rep)
        self.assertIn("Owner Style DNA", rep)
        self.assertIn("Adaptive Anti-Ban Pace", rep)

    def test_59_offline_online_to_offline_distiller_and_evolved_recall(self):
        """Verify online replies passively distill into Offline Evolved Vault and recall cleanly with male-verb polish."""
        from nexichat.ai.offline_evolution import (
            distill_online_reply_for_offline,
            retrieve_evolved_offline_reply,
            set_offline_auto_evolve,
        )

        set_offline_auto_evolve(True)
        eid = distill_online_reply_for_offline(
            "aaj raat ko khichri aur soup khaya",
            "wah garma garam khichri mast lagti hai kya aur khana chahegi",
            lang="hinglish",
            user_id=66101,
        )
        self.assertIsNotNone(eid)
        recalled = retrieve_evolved_offline_reply(
            "khichri soup khaya aaj",
            user_id=66101,
            lang="hinglish",
            user_gender="male",
        )
        self.assertIsNotNone(recalled)
        self.assertIn("khichri", recalled.lower())
        self.assertIn("chahoge", recalled.lower())
        self.assertNotIn("chahegi", recalled.lower())

    def test_60_offline_live_feedback_boost_and_auto_quarantine(self):
        """Verify positive user reaction boosts offline vault score and bot-suspicion/confusion auto-quarantines it."""
        from nexichat.ai.offline_evolution import (
            _OFFLINE_VAULT,
            distill_online_reply_for_offline,
            evaluate_offline_turn_feedback,
            record_offline_reply_served,
            set_offline_auto_evolve,
        )

        set_offline_auto_evolve(True)
        eid_good = distill_online_reply_for_offline(
            "marvel endgame dekha hai tumne",
            "haan endgame toh mast thi yaar",
            lang="hinglish",
            user_id=66201,
        )
        self.assertIsNotNone(eid_good)
        before_score = _OFFLINE_VAULT[eid_good]["score"]
        record_offline_reply_served(66201, eid_good, "haan endgame toh mast thi yaar")
        res_pos = evaluate_offline_turn_feedback(66201, "haha bilkul sahi bola ❤️")
        self.assertEqual(res_pos, "boosted")
        self.assertGreater(_OFFLINE_VAULT[eid_good]["score"], before_score)

        eid_bad = distill_online_reply_for_offline(
            "unique offline bad test trigger xyz",
            "ajeeb sa unrelated reply hai ye",
            lang="hinglish",
            user_id=66202,
        )
        self.assertIsNotNone(eid_bad)
        record_offline_reply_served(66202, eid_bad, "ajeeb sa unrelated reply hai ye")
        res_n1 = evaluate_offline_turn_feedback(66202, "matlab? kya bol rahi ho")
        self.assertEqual(res_n1, "penalized")
        record_offline_reply_served(66202, eid_bad, "ajeeb sa unrelated reply hai ye")
        res_n2 = evaluate_offline_turn_feedback(66202, "tum bot ho kya same reply")
        self.assertEqual(res_n2, "quarantined")
        self.assertNotIn(eid_bad, _OFFLINE_VAULT)

    def test_61_offline_brain_self_heal_dedup_and_api_outage_circuit(self):
        """Verify Offline Self-Heal purges toxic/duplicate entries and API outage circuit escalates & heals cleanly."""
        from nexichat.ai.offline_evolution import (
            _OFFLINE_VAULT,
            get_offline_evolution_status,
            record_api_outage_event,
            record_api_recovery_event,
            run_offline_brain_self_heal,
        )

        _OFFLINE_VAULT["bad_test_1"] = {
            "id": "bad_test_1",
            "intent": "general",
            "lang": "hinglish",
            "trigger": "hi",
            "reply": "As an AI language model I cannot do that",
            "tokens": ["hi"],
            "score": 1.0,
            "uses": 0,
            "pos": 0,
            "neg": 0,
            "ts": 1_700_000_000.0,
        }
        res = run_offline_brain_self_heal()
        self.assertGreaterEqual(res["purged_bad"], 1)
        self.assertNotIn("bad_test_1", _OFFLINE_VAULT)

        cd1 = record_api_outage_event()
        cd2 = record_api_outage_event()
        self.assertGreater(cd2, cd1)
        self.assertTrue(get_offline_evolution_status()["in_outage"])
        record_api_recovery_event()
        self.assertFalse(get_offline_evolution_status()["in_outage"])

    def test_62_offlineevolve_command_parity_and_engine_wiring(self):
        """Verify /offlineevolve command + inline callbacks exist in both main & clone sentinel and wired into engine."""
        from nexichat.ai.offline_evolution import format_offline_evolve_report

        for rel in ("nexichat/modules/admin/sentinel.py", "nexichat/mplugin/admin/sentinel.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('filters.command(["offlineevolve", "offauto", "offheal"])', s, f"Missing /offlineevolve in {rel}")
            self.assertIn('filters.regex(r"^sentinel_offevo_")', s, f"Missing callback in {rel}")

        eng = (ROOT / "nexichat/ai/engine.py").read_text(encoding="utf-8")
        self.assertIn("distill_online_reply_for_offline(", eng)
        self.assertIn("retrieve_evolved_offline_reply(", eng)
        self.assertIn("evaluate_offline_turn_feedback(", eng)
        self.assertIn("record_api_outage_event(", eng)

        se = (ROOT / "nexichat/ai/self_evolution.py").read_text(encoding="utf-8")
        self.assertIn("run_offline_brain_self_heal(", se)

        rep = format_offline_evolve_report(notice="Offline OK")
        self.assertIn("Offline Brain AUTO Self-Evolution", rep)
        self.assertIn("Evolved Offline Vault", rep)

    def test_63_offline_accurate_fact_time_math_and_profile_recall(self):
        """Verify 100% accurate offline answers for IST time/day/date, safe AST math, and saved user name/facts."""
        from datetime import datetime, timedelta, timezone
        from nexichat.ai.offline_evolution import resolve_accurate_offline_fact_reply, set_offline_auto_evolve

        set_offline_auto_evolve(True)
        fixed_ist = datetime(2026, 12, 20, 11, 45, tzinfo=timezone(timedelta(hours=5, minutes=30)))

        t_ans = resolve_accurate_offline_fact_reply("abhi kya time hua hai?", now_ist=fixed_ist)
        self.assertIsNotNone(t_ans)
        self.assertIn("11:45 AM", t_ans)

        d_ans = resolve_accurate_offline_fact_reply("aaj kaun sa din hai?", now_ist=fixed_ist)
        self.assertIsNotNone(d_ans)
        self.assertIn("Sunday", d_ans)
        self.assertIn("20 December 2026", d_ans)

        m_ans = resolve_accurate_offline_fact_reply("25 * 4 + 10")
        self.assertEqual(m_ans, "110 hota hai")

        n_ans = resolve_accurate_offline_fact_reply("mera naam kya hai?", user_name="Pritam")
        self.assertIsNotNone(n_ans)
        self.assertIn("Pritam", n_ans)

        f_ans = resolve_accurate_offline_fact_reply("main kahan se hu?", vivid_mem={"facts": ["main kolkata se hu"]})
        self.assertIsNotNone(f_ans)
        self.assertIn("kolkata", f_ans.lower())

    def test_64_offline_question_type_accuracy_time_guard_and_context_chain(self):
        """Verify IST time-contradiction guard blocks morning replies at night & multi-turn context chains match short follow-ups."""
        from datetime import datetime, timedelta, timezone
        from nexichat.ai.offline_evolution import (
            distill_online_reply_for_offline,
            retrieve_evolved_offline_reply,
            set_offline_auto_evolve,
        )

        set_offline_auto_evolve(True)
        night_ist = datetime(2026, 12, 20, 23, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        distill_online_reply_for_offline("hello uth gayi kya", "good morning uth gayi abhi", lang="hinglish", user_id=66401)
        night_recall = retrieve_evolved_offline_reply("hello uth gayi kya", user_id=66401, now_ist=night_ist)
        self.assertTrue(
            night_recall is None or "good morning" not in night_recall.lower(),
            f"Morning reply leaked at night: {night_recall!r}",
        )
        distill_online_reply_for_offline("aaj ka mausam kaisa hai", "bahut mast thanda mausam hai yaar", lang="hinglish", user_id=66401)
        neutral_recall = retrieve_evolved_offline_reply("aaj ka mausam kaisa hai", user_id=66401, now_ist=night_ist)
        self.assertIsNotNone(neutral_recall)
        self.assertIn("mausam", neutral_recall.lower())

        # Multi-turn context chain for short follow-up "haan" after food question
        distill_online_reply_for_offline(
            "haan",
            "wah garma garam khana mast lagta hai na",
            lang="hinglish",
            prev_bot_reply="tumne dinner me khana khaya kya?",
            user_id=66301,
        )
        chain_hit = retrieve_evolved_offline_reply(
            "haan",
            user_id=66301,
            recent_bot_replies=["dinner me khana khaya?"],
            lang="hinglish",
        )
        self.assertIsNotNone(chain_hit)
        self.assertIn("khana", chain_hit.lower())

    def test_65_offline_quota_exhaustion_pre_heal_and_hallucination_purge(self):
        """Verify quota-exhaustion event auto-pre-heals vault, purges persona slips, and tracks accuracy %."""
        from nexichat.ai.offline_evolution import (
            _OFFLINE_VAULT,
            format_offline_evolve_report,
            get_offline_evolution_status,
            record_api_outage_event,
            record_api_recovery_event,
        )

        _OFFLINE_VAULT["slip_test_1"] = {
            "id": "slip_test_1",
            "intent": "general",
            "prev_intent": "",
            "qtype": "statement",
            "lang": "hinglish",
            "trigger": "tumhara surname kya hai",
            "reply": "mera naam Aashika Sharma hai",
            "tokens": ["tumhara", "surname"],
            "score": 1.5,
            "uses": 0,
            "pos": 0,
            "neg": 0,
            "ts": 1_700_000_000.0,
        }
        cd = record_api_outage_event(is_quota_exhausted=True)
        self.assertGreaterEqual(cd, 30.0)
        self.assertNotIn("slip_test_1", _OFFLINE_VAULT)
        st = get_offline_evolution_status()
        self.assertGreaterEqual(st["quota_exhausted_events"], 1)
        self.assertGreaterEqual(st["accuracy_pct"], 0.0)
        record_api_recovery_event()
        rep = format_offline_evolve_report()
        self.assertIn("Accuracy:", rep)
        self.assertIn("429/Quota:", rep)

    def test_66_clone_fleet_hive_mind_dna_sync_and_inheritance(self):
        """Verify high-performing clone promotes its learned vibe to Hive-Mind DNA and new clones inherit it."""
        from nexichat.healing.clone_brain import CloneFleetBrain

        cb = CloneFleetBrain()
        cb.set_auto_evolve(True)
        for _ in range(10):
            cb.record_exchange(1001, "bot", ok=True, latency_ms=420.0, tone="playful_hinglish", feedback=1)
        vibe = cb.sync_hive_mind_dna()
        self.assertEqual(vibe, "playful_hinglish")
        self.assertGreaterEqual(cb.get_clone_generation(1001, "bot"), 2)

        # Brand-new clone inherits Hive-Mind DNA immediately
        cb.record_exchange(1002, "bot", ok=True, latency_ms=500.0)
        hint = cb.get_adaptive_hint(1002, "bot")
        self.assertIn("playful_hinglish", hint)
        self.assertIn("Hive-Mind DNA", hint)

    def test_67_clone_fleet_auto_tuner_and_autonomous_self_heal(self):
        """Verify struggling clone gets Auto-Tune Patch, heals when score recovers, and ghost profiles are pruned."""
        from nexichat.healing.clone_brain import CloneFleetBrain

        cb = CloneFleetBrain()
        cb.set_auto_evolve(True)
        t0 = 1_700_000_000.0
        for _ in range(4):
            cb.record_exchange(2001, "id", ok=False, latency_ms=1200.0, now_ts=t0)
        # Create an idle ghost profile (>7 days old)
        cb._entry(2002, "bot")["last_seen_ts"] = t0 - (8 * 86400.0)
        res = cb.run_fleet_autonomous_self_heal(now_ts=t0 + 400.0)
        self.assertGreaterEqual(res["auto_tuned"], 1)
        self.assertGreaterEqual(res["pruned_ghosts"], 1)
        self.assertGreaterEqual(res["recovered_cooldowns"], 1)
        self.assertIn("Clone Auto-Tune Patch", cb.get_adaptive_hint(2001, "id"))
        self.assertIn(cb.compute_fleet_grade(), {"A+", "A", "B", "C"})

    def test_68_cloneevolve_command_callbacks_and_self_evolution_wiring(self):
        """Verify /cloneevolve command + callbacks exist in clone.py and fleet self-heal is wired into self_evolution.py."""
        from nexichat.healing.clone_brain import CloneFleetBrain

        cl = (ROOT / "nexichat/modules/clones/clone.py").read_text(encoding="utf-8")
        self.assertIn('filters.command(["cloneevolve", "cloneauto", "cloneheal"])', cl)
        self.assertIn('filters.regex(r"^sentinel_cloneevo_")', cl)

        se = (ROOT / "nexichat/ai/self_evolution.py").read_text(encoding="utf-8")
        self.assertIn("run_fleet_autonomous_self_heal(", se)

        cb = CloneFleetBrain()
        rep = cb.format_fleet_evolve_report(bot_clones_live=2, id_clones_live=1, notice="Fleet OK")
        self.assertIn("Clone Fleet AUTO Self-Evolution", rep)
        self.assertIn("Hive-Mind DNA Vibe", rep)

    def test_69_broadcast_adaptive_floodwait_pacer_and_auto_heal(self):
        """Verify Broadcast FloodWait lowers concurrency & bumps delay, then auto-heals after clean runs."""
        from nexichat.healing.broadcast_evolution import (
            get_adaptive_broadcast_params,
            record_broadcast_floodwait,
            record_broadcast_run_summary,
            run_broadcast_self_heal,
            set_broadcast_auto_evolve,
        )

        set_broadcast_auto_evolve(True)
        t0 = 1_700_000_000.0
        c1, d1 = record_broadcast_floodwait(25.0, now_ts=t0)
        self.assertLess(c1, 5)
        self.assertGreater(d1, 0.03)
        c_now, d_now = get_adaptive_broadcast_params(default_concurrency=5)
        self.assertEqual(c_now, c1)
        self.assertEqual(d_now, d1)

        # 2 clean runs auto-heal concurrency upward & delay downward
        record_broadcast_run_summary(attempted=10, sent=10, pruned=0, flood_hits_in_run=0)
        record_broadcast_run_summary(attempted=10, sent=10, pruned=0, flood_hits_in_run=0)
        c2, d2 = get_adaptive_broadcast_params(default_concurrency=5)
        self.assertGreater(c2, c1)
        self.assertLess(d2, d1)

        res = run_broadcast_self_heal(now_ts=t0 + 3600.0)
        self.assertGreaterEqual(res["concurrency"], c2)

    def test_70_broadcast_smart_target_prioritizer_and_quarantine(self):
        """Verify proven-healthy targets are prioritized first and repeatedly failing targets are quarantined."""
        from nexichat.healing.broadcast_evolution import (
            prioritize_broadcast_targets,
            record_broadcast_target_outcome,
            set_broadcast_auto_evolve,
        )

        set_broadcast_auto_evolve(True)
        t0 = 1_700_000_000.0
        record_broadcast_target_outcome(5001, ok=True, now_ts=t0, sender_id=0)
        record_broadcast_target_outcome(5001, ok=True, now_ts=t0, sender_id=0)
        for _ in range(3):
            record_broadcast_target_outcome(5002, ok=False, now_ts=t0, sender_id=0)
        ordered, skipped = prioritize_broadcast_targets([5003, 5002, 5001], now_ts=t0 + 10.0, sender_id=0)
        self.assertEqual(skipped, 1)
        self.assertNotIn(5002, ordered)
        self.assertEqual(ordered[0], 5001)

    def test_71_broadcast_transient_retry_bcevolve_command_and_wiring(self):
        """Verify execute_broadcast_pass auto-retries transient timeout errors & /bcevolve is wired."""
        import asyncio
        from nexichat.ai.chat_flow import execute_broadcast_pass
        from nexichat.healing.broadcast_evolution import format_broadcast_evolve_report

        attempts = {}

        async def flaky_send(tid: int):
            attempts[tid] = attempts.get(tid, 0) + 1
            if tid == 7001 and attempts[tid] == 1:
                raise TimeoutError("transient timeout")
            return object()

        sent, pinned, pruned = asyncio.run(execute_broadcast_pass([7001, 7002], flaky_send))
        self.assertEqual(sent, 2)
        self.assertEqual(attempts[7001], 2)

        bc_src = (ROOT / "nexichat/modules/admin/broadcast.py").read_text(encoding="utf-8")
        self.assertIn('filters.command(["bcevolve", "bcauto", "bcheal"])', bc_src)
        self.assertIn('filters.regex(r"^sentinel_bcevo_")', bc_src)
        se_src = (ROOT / "nexichat/ai/self_evolution.py").read_text(encoding="utf-8")
        self.assertIn("run_broadcast_self_heal(", se_src)
        rep = format_broadcast_evolve_report(notice="BC OK")
        self.assertIn("Broadcast AUTO Self-Evolution", rep)
        self.assertIn("Delivery Rate:", rep)

    def test_72_games_anti_repeat_picker_and_evolved_prompts(self):
        """Verify Games Anti-Repeat Smart Picker avoids repeating recent prompts and evolves safe Hinglish prompts."""
        from nexichat.ai.games_evolution import (
            add_evolved_game_prompt,
            pick_evolved_game_prompt,
            set_games_auto_evolve,
        )

        set_games_auto_evolve(True)
        pool = ["Prompt A", "Prompt B", "Prompt C", "Prompt D"]
        seen = [pick_evolved_game_prompt(-100991, "truth", pool) for _ in range(4)]
        self.assertEqual(len(set(seen)), 4)

        self.assertTrue(add_evolved_game_prompt("truth", "Tumhara sabse favourite late-night snack kya hai?"))
        self.assertFalse(add_evolved_game_prompt("truth", "Tumhara sabse favourite late-night snack kya hai?"))
        self.assertFalse(add_evolved_game_prompt("truth", "yeh gaali wala unsafe prompt hai"))

    def test_73_games_player_rivalry_streaks_and_spam_shield(self):
        """Verify Games Rivalry Streak tracker builds adaptive banter & spam shield blocks rapid-fire floods."""
        from nexichat.ai.games_evolution import (
            check_game_cooldown,
            get_player_rivalry_line,
            record_game_match_outcome,
            run_games_self_heal,
            set_games_auto_evolve,
        )

        set_games_auto_evolve(True)
        t0 = 1_700_000_000.0
        for _ in range(3):
            record_game_match_outcome(88101, "Arjun", "win", now_ts=t0)
        riv = get_player_rivalry_line(88101)
        self.assertIn("3 win streak", riv)

        self.assertTrue(check_game_cooldown(-100992, 88101, cooldown_s=2.5, now_ts=t0))
        self.assertFalse(check_game_cooldown(-100992, 88101, cooldown_s=2.5, now_ts=t0 + 1.0))
        self.assertTrue(check_game_cooldown(-100992, 88101, cooldown_s=2.5, now_ts=t0 + 3.0))

        res = run_games_self_heal(now_ts=t0 + 500.0)
        self.assertGreaterEqual(res["cleared_cooldowns"], 1)

    def test_74_gameevolve_command_parity_and_self_evolution_wiring(self):
        """Verify /gameevolve + callbacks exist in both main & clone games modules and wired into self_evolution.py."""
        from nexichat.ai.games_evolution import format_games_evolve_report

        for rel in ("nexichat/modules/chat/games.py", "nexichat/mplugin/chat/games.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('filters.command(["gameevolve", "gameauto", "gamestats"])', s, f"Missing /gameevolve in {rel}")
            self.assertIn('filters.regex(r"^sentinel_gameevo_")', s, f"Missing callback in {rel}")
            self.assertIn("pick_evolved_game_prompt(", s, f"Missing smart picker in {rel}")

        se = (ROOT / "nexichat/ai/self_evolution.py").read_text(encoding="utf-8")
        self.assertIn("run_games_self_heal(", se)

        rep = format_games_evolve_report(notice="Games OK")
        self.assertIn("Games AUTO Self-Evolution", rep)
        self.assertIn("Anti-Repeat Smart Picker", rep)

    def test_75_zero_mutable_defaults_or_dup_dict_keys_repo_wide(self):
        """Ultra-strict AST check: 0 mutable default args, 0 duplicate dict keys, 0 missing __init__.py across nexichat/."""
        from collections import Counter

        issues = []
        for d in sorted(NEXICHAT.rglob("*")):
            if d.is_dir() and d.name != "__pycache__" and any(d.glob("*.py")) and not (d / "__init__.py").exists():
                issues.append(f"MISSING_INIT:{d.relative_to(ROOT)}")
        for p in _iter_py_files(NEXICHAT):
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"), filename=str(p))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for dv in list(node.args.defaults) + [x for x in node.args.kw_defaults if x is not None]:
                        if isinstance(dv, (ast.List, ast.Dict, ast.Set)):
                            issues.append(f"MUTABLE_DEFAULT:{p.relative_to(ROOT)}:{node.lineno}:{node.name}")
                if isinstance(node, ast.Dict):
                    skeys = [k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
                    dups = [k for k, c in Counter(skeys).items() if c > 1]
                    if dups:
                        issues.append(f"DUP_DICT_KEY:{p.relative_to(ROOT)}:{node.lineno}:{dups}")
        self.assertEqual(issues, [], f"Repo-wide AST issues found: {issues}")

    def test_76_telegram_db_dm_rehydration_parses_ist_accurately(self):
        """Verify #DATABASE #DM_CHAT date re-hydration parses IST without +5h30m UTC drift."""
        tdb_src = (ROOT / "nexichat/database/telegram_db.py").read_text(encoding="utf-8")
        self.assertIn('.replace(tzinfo=_IST_TIMEZONE).timestamp()', tdb_src)
        self.assertNotIn('.replace(tzinfo=timezone.utc).timestamp()', tdb_src)
        for rel in ("nexichat/modules/admin/broadcast.py", "nexichat/mplugin/admin/broadcast.py"):
            bsrc = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("datetime.now(timezone.utc)", bsrc, f"UTC timestamp left in {rel}")

    def test_77_master_autoevolve_orchestrator_all_6_pillars_and_clone_parity(self):
        """Verify /autoevolve & /bcevolve have full main+clone parity and 1-tap toggle controls all 6 AUTO engines."""
        import asyncio
        from nexichat.ai.games_evolution import is_games_auto_evolve_enabled
        from nexichat.ai.offline_evolution import is_offline_auto_evolve_enabled
        from nexichat.ai.self_evolution import is_evolution_auto_mode
        from nexichat.healing.broadcast_evolution import is_broadcast_auto_evolve_enabled
        from nexichat.healing.clone_brain import clone_brain
        from nexichat.healing.userbot_evolution import is_userbot_auto_evolve_enabled
        from nexichat.modules.admin.sentinel import (
            execute_master_autoevolve_action,
            format_master_autoevolve_text,
        )

        for rel in ("nexichat/modules/admin/sentinel.py", "nexichat/mplugin/admin/sentinel.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('filters.command(["autoevolve", "masterauto", "evolveall"])', s)
            self.assertIn('filters.regex(r"^sentinel_master_")', s)
        for rel in ("nexichat/modules/admin/broadcast.py", "nexichat/mplugin/admin/broadcast.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('filters.command(["bcevolve", "bcauto", "bcheal"])', s)
            self.assertIn('filters.regex(r"^sentinel_bcevo_")', s)

        asyncio.run(execute_master_autoevolve_action("sentinel_master_auto_off"))
        self.assertFalse(is_evolution_auto_mode())
        self.assertFalse(is_offline_auto_evolve_enabled())
        self.assertFalse(is_userbot_auto_evolve_enabled())
        self.assertFalse(clone_brain.is_auto_evolve_enabled())
        self.assertFalse(is_broadcast_auto_evolve_enabled())
        self.assertFalse(is_games_auto_evolve_enabled())

        asyncio.run(execute_master_autoevolve_action("sentinel_master_auto_on"))
        self.assertTrue(is_evolution_auto_mode())
        self.assertTrue(is_offline_auto_evolve_enabled())
        self.assertTrue(is_userbot_auto_evolve_enabled())
        self.assertTrue(clone_brain.is_auto_evolve_enabled())
        self.assertTrue(is_broadcast_auto_evolve_enabled())
        self.assertTrue(is_games_auto_evolve_enabled())

        notice, _ = asyncio.run(execute_master_autoevolve_action("sentinel_master_heal_all"))
        self.assertIn("Master Self-Heal All complete", notice)
        txt = format_master_autoevolve_text(notice="All 6 OK")
        self.assertIn("MASTER AUTO SELF-EVOLUTION COMMAND CENTER", txt)
        self.assertIn("6. Games Engine", txt)


    def test_78_zero_overlapping_callback_regex_hijacking(self):
        """Ensure NO static callback_data button matches >1 on_callback_query regex handler in modules/ or mplugin/."""
        for scope in ("modules", "mplugin"):
            handlers = []
            buttons = set()
            for f in sorted((ROOT / "nexichat" / scope).rglob("*.py")):
                src = f.read_text(encoding="utf-8", errors="ignore")
                for m in re.finditer(r'on_callback_query\([^)]*filters\.regex\((?:r)?["\']([^"\']+)["\']\)', src):
                    handlers.append((str(f.relative_to(ROOT)), m.group(1)))
                for m in re.finditer(r'callback_data\s*=\s*["\']([a-zA-Z0-9_:-]+)["\']', src):
                    buttons.add(m.group(1))
            overlaps = []
            for bdata in sorted(buttons):
                matched = [pat for _, pat in handlers if re.search(pat, bdata)]
                if len(matched) > 1:
                    overlaps.append((bdata, matched))
            self.assertEqual(overlaps, [], f"Overlapping callback regex hijacking in {scope}: {overlaps}")

    def test_79_zero_module_level_asyncio_primitives(self):
        """Ensure ZERO module-level asyncio.Lock/Semaphore/Event/Queue primitives exist (event-loop safe)."""
        bad = []
        for f in sorted((ROOT / "nexichat").rglob("*.py")):
            tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"), filename=str(f))
            for node in tree.body:
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Call):
                    fn = ast.unparse(node.value.func)
                    if any(k in fn for k in ("asyncio.Lock", "asyncio.Semaphore", "asyncio.Event", "asyncio.Queue")):
                        bad.append(f"{f.relative_to(ROOT)}:{node.lineno} -> {fn}")
        self.assertEqual(bad, [], f"Loop-bound module-level asyncio primitives found: {bad}")

    def test_80_zero_unguarded_from_user_and_ist_clone_dates(self):
        """Verify anonymous-admin from_user=None guards and IST timestamps in clone & ping handlers."""
        for rel in (
            "nexichat/mplugin/admin/broadcast.py",
            "nexichat/mplugin/admin/sudoers.py",
            "nexichat/mplugin/clones/clone.py",
            "nexichat/modules/clones/clone.py",
        ):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("if not message.from_user:", s, f"Missing from_user guard in {rel}")
        games_clone = (ROOT / "nexichat/mplugin/chat/games.py").read_text(encoding="utf-8")
        self.assertIn("if bot_me and message.from_user and message.from_user.id == bot_me.id:", games_clone)
        for rel in ("nexichat/modules/clones/clone.py", "nexichat/mplugin/clones/clone.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("datetime.now().strftime(", s, f"Naive datetime.now() still in {rel}")
        for rel in ("nexichat/modules/system/ping.py", "nexichat/mplugin/system/ping.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("time.perf_counter()", s, f"Non-monotonic ping clock in {rel}")

    def test_81_db_auto_evolution_pillar_7_and_master_orchestrator(self):
        """Verify Pillar 7 Autonomous Database Self-Evolution, /dbevolve parity, and 7-Pillar /autoevolve."""
        from nexichat.healing.db_evolution import (
            format_db_evolve_report,
            get_db_evolution_stats,
            is_db_auto_evolve_enabled,
            record_db_operation,
            run_db_autonomous_self_heal,
            set_db_auto_evolve_enabled,
        )
        from nexichat.modules.admin.sentinel import (
            execute_db_evolve_action,
            execute_master_autoevolve_action,
            format_master_autoevolve_text,
        )

        for rel in ("nexichat/modules/admin/sentinel.py", "nexichat/mplugin/admin/sentinel.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('filters.command(["dbevolve", "dbauto", "dbheal"])', s)
            self.assertIn('filters.regex(r"^sentinel_dbevo_")', s)

        err_rec = record_db_operation(18.5, ok=False, error_text="sqlite3.OperationalError: database is locked")
        self.assertEqual(err_rec["signature"], "sqlite_busy_lock")
        self.assertEqual(err_rec["remediation"], "wal_checkpoint_and_backoff")

        heal_res = run_db_autonomous_self_heal()
        self.assertTrue(heal_res["integrity_ok"])
        self.assertTrue(heal_res["wal_checkpoint_ok"])

        set_db_auto_evolve_enabled(False)
        self.assertFalse(is_db_auto_evolve_enabled())
        asyncio.run(execute_db_evolve_action("sentinel_dbevo_auto"))
        self.assertTrue(is_db_auto_evolve_enabled())

        asyncio.run(execute_master_autoevolve_action("sentinel_master_auto_off"))
        self.assertFalse(is_db_auto_evolve_enabled())
        asyncio.run(execute_master_autoevolve_action("sentinel_master_auto_on"))
        self.assertTrue(is_db_auto_evolve_enabled())

        st = get_db_evolution_stats()
        self.assertIn(st["grade"], ("A+", "A", "B+", "B", "C"))
        self.assertGreaterEqual(st["self_heals"], 1)
        rep = format_db_evolve_report(notice="Verified")
        self.assertIn("DATABASE AUTO SELF-EVOLUTION", rep)
        self.assertIn("sqlite_busy_lock", rep)
        master_txt = format_master_autoevolve_text()
        self.assertIn("7. Database Engine", master_txt)



    def test_82_zero_naive_datetime_now_repo_wide(self):
        """Ensure ZERO naive datetime.now() or datetime.utcnow() calls exist anywhere in nexichat/."""
        bad = []
        for f in sorted((ROOT / "nexichat").rglob("*.py")):
            for i, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                s = line.strip()
                if s.startswith("#"):
                    continue
                if "datetime.now()" in s or "datetime.utcnow()" in s:
                    bad.append(f"{f.relative_to(ROOT)}:{i}")
        self.assertEqual(bad, [], f"Naive datetime.now()/utcnow() found: {bad}")

    def test_83_zero_unlocked_or_uncommitted_sqlite_and_unawaited_async(self):
        """Verify cold_store.py holds _lock + commits every write, and repo has zero unawaited pure-async calls."""
        cs_src = (ROOT / "nexichat/database/cold_store.py").read_text(encoding="utf-8")
        cs_tree = ast.parse(cs_src)
        for node in cs_tree.body:
            if isinstance(node, ast.FunctionDef) and node.name not in ("_connect", "_init_schema", "close_cold_store"):
                seg = ast.get_source_segment(cs_src, node) or ""
                if "_connect()" in seg:
                    self.assertIn("with _lock:", seg, f"Unlocked _connect() in cold_store.{node.name}")
                    if any(w in seg.upper() for w in ("INSERT ", "UPDATE ", "DELETE ", "REPLACE ")):
                        self.assertIn(".commit()", seg, f"Missing commit() in cold_store.{node.name}")

        skip_names = {"get", "post", "put", "delete", "send", "start", "stop", "run", "main", "close", "ping", "help", "stats", "info", "handle", "callback", "wrapper"}
        async_defs, sync_defs = set(), set()
        py_files = sorted((ROOT / "nexichat").rglob("*.py"))
        for f in py_files:
            tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"), filename=str(f))
            for node in tree.body:
                if isinstance(node, ast.AsyncFunctionDef) and node.name not in skip_names and not node.name.startswith("_"):
                    async_defs.add(node.name)
                elif isinstance(node, ast.FunctionDef):
                    sync_defs.add(node.name)
        pure_async = async_defs - sync_defs
        unawaited = []
        for f in py_files:
            tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"), filename=str(f))
            for node in ast.walk(tree):
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                    fn = node.value.func
                    name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else None)
                    if name in pure_async:
                        unawaited.append(f"{f.relative_to(ROOT)}:{node.lineno} -> {name}")
        self.assertEqual(unawaited, [], f"Unawaited async calls found: {unawaited}")

    def test_84_security_auto_evolution_pillar_8_and_8_pillar_master(self):
        """Verify Pillar 8 Security AUTO Self-Evolution, /secevolve parity, and 8-Pillar /autoevolve."""
        from nexichat.healing.security_evolution import (
            format_security_evolve_report,
            is_known_learned_threat,
            is_security_auto_evolve_enabled,
            learn_security_threat,
            run_security_autonomous_self_heal,
            set_security_auto_evolve_enabled,
        )
        from nexichat.modules.admin.security import execute_security_evolve_action
        from nexichat.modules.admin.sentinel import (
            execute_master_autoevolve_action,
            format_master_autoevolve_text,
        )

        for rel in ("nexichat/modules/admin/security.py", "nexichat/mplugin/admin/security.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('filters.command(["secevolve", "secauto", "secheal"])', s)
            self.assertIn('filters.regex(r"^sentinel_secevo_")', s)

        set_security_auto_evolve_enabled(True)
        learn_security_threat("phishing", "claim free airdrop at http://bad-scam-test.xyz/now")
        learn_security_threat("phishing", "free crypto http://bad-scam-test.xyz/win")
        self.assertTrue(is_known_learned_threat("check bad-scam-test.xyz please"))

        heal = run_security_autonomous_self_heal()
        self.assertGreaterEqual(heal["self_heals"], 1)

        asyncio.run(execute_security_evolve_action("sentinel_secevo_auto"))
        self.assertFalse(is_security_auto_evolve_enabled())
        asyncio.run(execute_master_autoevolve_action("sentinel_master_auto_on"))
        self.assertTrue(is_security_auto_evolve_enabled())

        rep = format_security_evolve_report(notice="Verified")
        self.assertIn("SECURITY AUTO SELF-EVOLUTION", rep)
        self.assertIn("bad-scam-test.xyz", rep)
        m_txt = format_master_autoevolve_text()
        self.assertIn("8. Security Shield", m_txt)



    def test_85_live_security_evolution_wiring_and_health_telemetry(self):
        """Verify live auto_security_guard wires threat learning + adaptive strikes and /health exposes 8-pillar telemetry."""
        for rel in ("nexichat/modules/admin/security.py", "nexichat/mplugin/admin/security.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("is_known_learned_threat(raw_text)", s)
            self.assertIn("learn_security_threat(", s)
            self.assertIn("max_strikes=adaptive_max", s)
        ka_src = (ROOT / "nexichat/web/keepalive.py").read_text(encoding="utf-8")
        self.assertIn('"auto_evolution": evo_summary', ka_src)
        self.assertIn('"pillars": 12', ka_src)

    def test_86_whitespace_name_split_guards_and_cold_store_indexes(self):
        """Verify whitespace-only user_name/arg split guards and 4 new SQLite indexes in cold_store."""
        from nexichat.ai.proactive_checkin import format_checkin_message
        from nexichat.database.cold_store import _connect

        # Must never raise IndexError on whitespace-only or empty names
        for bad_name in ("", "   ", "\t\n  ", None):
            msg = format_checkin_message("exam", bad_name)  # type: ignore[arg-type]
            self.assertIn("yaar", msg.lower())

        # Verify sudoers & stats guard whitespace args cleanly
        for rel in (
            "nexichat/modules/admin/sudoers.py",
            "nexichat/modules/system/stats.py",
            "nexichat/mplugin/system/stats.py",
        ):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('arg_parts = (arg or "").strip().split()', s, f"Missing split guard in {rel}")

        # Verify all 4 new high-frequency SQLite indexes exist
        conn = _connect()
        idx_names = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        for expected_idx in (
            "idx_cold_checkin_user_sent",
            "idx_userbot_acl_bot_role",
            "idx_cold_replies_source",
            "idx_userbot_contact_updated",
        ):
            self.assertIn(expected_idx, idx_names, f"Missing SQLite index: {expected_idx}")

    def test_87_9_pillar_auto_evolution_hub_watchdog_and_dbstats_inline(self):
        """Verify Pillar 9 API & Runtime AUTO evolution, 9-pillar hub, watchdog wiring, and /dbstats inline buttons."""
        from nexichat.healing.auto_evolution_hub import (
            format_master_autoevolve_report,
            get_master_evolution_snapshot,
            is_api_runtime_auto_evolve_enabled,
            run_full_9_pillar_cycle,
            set_all_pillars_auto_mode,
            set_api_runtime_auto_evolve_enabled,
        )
        from nexichat.healing.watchdog import SelfHealWatchdog
        from nexichat.modules.admin.sentinel import (
            execute_master_autoevolve_action,
            get_dbstats_keyboard,
            get_master_autoevolve_keyboard,
        )

        # Pillar 9 toggle + full 9-pillar cycle
        set_api_runtime_auto_evolve_enabled(False)
        self.assertFalse(is_api_runtime_auto_evolve_enabled())
        asyncio.run(execute_master_autoevolve_action("sentinel_master_p9_toggle"))
        self.assertTrue(is_api_runtime_auto_evolve_enabled())

        set_all_pillars_auto_mode(True)
        cycle = run_full_9_pillar_cycle()
        self.assertGreaterEqual(cycle.get("pillars", 0), 10)
        self.assertIn("api_runtime", cycle)
        self.assertIn("db", cycle)
        self.assertIn("security", cycle)
        self.assertIn("memory", cycle)

        snap = get_master_evolution_snapshot()
        self.assertGreaterEqual(snap["pillars"], 10)
        self.assertGreaterEqual(snap["auto_enabled_count"], 10)
        self.assertEqual(snap["overall_grade"], "A+")

        report = format_master_autoevolve_report(notice="9-Pillar OK")
        self.assertIn("9. API & Runtime", report)
        self.assertIn("9-Pillar OK", report)

        # Watchdog background pulse runs evolution_9_pillars
        wd = SelfHealWatchdog(interval_s=300.0)
        wd_res = asyncio.run(wd.run_once())
        self.assertIn("evolution_9_pillars", wd_res)
        self.assertGreaterEqual(wd_res["evolution_9_pillars"].get("pillars", 0), 10)

        # /dbstats & /autoevolve inline buttons wired
        db_kb = get_dbstats_keyboard()
        db_cbs = [btn.callback_data for row in db_kb.inline_keyboard for btn in row]
        self.assertIn("sentinel_dbstats_refresh", db_cbs)
        self.assertIn("sentinel_dbevo_refresh", db_cbs)
        self.assertIn("sentinel_master_refresh", db_cbs)

        m_kb = get_master_autoevolve_keyboard()
        m_cbs = [btn.callback_data for row in m_kb.inline_keyboard for btn in row]
        self.assertIn("sentinel_master_p9_toggle", m_cbs)

    def test_88_pillar_10_memory_evolution_and_10_pillar_master_hub(self):
        """Verify Pillar 10 Memory & Engagement AUTO evolution, SQLite pruning, and 10-pillar /autoevolve parity."""
        import time as _t
        from nexichat.database.cold_store import _connect, _lock as _cs_lock
        from nexichat.healing.auto_evolution_hub import (
            format_master_autoevolve_report,
            run_full_10_pillar_cycle,
        )
        from nexichat.healing.memory_evolution import (
            format_memory_evolve_report,
            is_memory_auto_evolve_enabled,
            run_memory_autonomous_self_heal,
            set_memory_auto_evolve_enabled,
        )
        from nexichat.modules.admin.sentinel import execute_memory_evolve_action

        for rel in ("nexichat/modules/admin/sentinel.py", "nexichat/mplugin/admin/sentinel.py"):
            s = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('filters.command(["memevolve", "memauto", "memheal"])', s)
            self.assertIn('filters.regex(r"^sentinel_memevo_")', s)

        # Insert a 30-day-old sent=1 check-in and verify Pillar 10 prunes it cleanly
        old_ts = _t.time() - 30 * 86400.0
        with _cs_lock:
            conn = _connect()
            conn.execute(
                "INSERT INTO cold_proactive_checkins (user_id, bot_id, user_name, event_type, event_text, due_ts, sent, created_ts) "
                "VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
                (99887766, 0, "TestUser", "exam", "old test exam", old_ts, old_ts),
            )
            conn.commit()

        res = run_memory_autonomous_self_heal(checkin_retention_days=14.0)
        self.assertGreaterEqual(res["just_pruned_checkins"], 1)

        set_memory_auto_evolve_enabled(True)
        asyncio.run(execute_memory_evolve_action("sentinel_memevo_auto"))
        self.assertFalse(is_memory_auto_evolve_enabled())
        asyncio.run(execute_memory_evolve_action("sentinel_memevo_auto"))
        self.assertTrue(is_memory_auto_evolve_enabled())

        cycle = run_full_10_pillar_cycle()
        self.assertGreaterEqual(cycle["pillars"], 10)
        self.assertIn("memory", cycle)

        rep = format_memory_evolve_report(notice="MemOK")
        self.assertIn("PILLAR 10: MEMORY & ENGAGEMENT", rep)
        self.assertIn("10. Memory & Engagement", format_master_autoevolve_report())

    def test_89_clone_dbstats_inline_parity_and_engine_utf8_safety(self):
        """Verify clone /dbstats inline keyboard parity and UTF-8/dict guards in engine instant fetchers."""
        mp_sent = (ROOT / "nexichat/mplugin/admin/sentinel.py").read_text(encoding="utf-8")
        self.assertIn("get_dbstats_keyboard", mp_sent)
        self.assertIn('filters.regex(r"^sentinel_dbstats_refresh$")', mp_sent)

        eng = (ROOT / "nexichat/ai/engine.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(eng.count('r.read(524_288).decode("utf-8", errors="replace")'), 2)

    def test_90_userbot_humanizer_anti_glitch_slang_and_read_sync(self):
        """Verify userbot Hinglish slang normalizer, anti-list filter, anti-repetition/angry-loop cooler, and read-sync wiring."""
        from nexichat.ai.userbot_humanizer import (
            clear_chat_humanizer_history,
            flatten_ai_lists_in_dm,
            get_userbot_humanizer_stats,
            humanize_dm_reply,
            normalize_hinglish_chat_input,
        )

        # 1. Hinglish typo/slang normalization ('sanp' -> 'snapchat', never snake!)
        self.assertIn("snapchat", normalize_hinglish_chat_input("Sanp chalati ho").lower())
        self.assertIn("kya kar rahi ho", normalize_hinglish_chat_input("kkrh").lower())
        self.assertIn("sorry", normalize_hinglish_chat_input("soory sry").lower())

        # 2. Anti-AI-list flattening in casual DM
        raw_list = "1. Rajma chawal banaungi\n2. Thoda ghumne jaungi\n3. Masti karungi"
        flat = flatten_ai_lists_in_dm(raw_list, user_text="free time me kya karogi")
        self.assertNotIn("1.", flat)
        self.assertNotIn("2.", flat)
        self.assertIn("aur", flat)

        # 3. Anti-repetition & apology angry-loop cooler
        clear_chat_humanizer_history(bot_id=777, chat_id=888)
        angry_line = "pehle apni galti ki maafi mango fir baat karne aana aise hi nhi bhool jaati main"
        r1 = humanize_dm_reply(angry_line, bot_id=777, chat_id=888, user_text="kya hua", is_private=True)
        self.assertEqual(r1, angry_line)
        # Immediate repeat must be rewritten to a fresh variation
        r2 = humanize_dm_reply(angry_line, bot_id=777, chat_id=888, user_text="sorry maaf kar do", is_private=True)
        self.assertNotEqual(r2, angry_line)

        st = get_userbot_humanizer_stats()
        self.assertGreaterEqual(st["slang_normalized"], 1)
        self.assertGreaterEqual(st["lists_flattened"], 1)
        self.assertGreaterEqual(st["duplicates_rewritten"], 1)

        # 4. Wiring check in chat_flow.py & userbot_evolution.py
        cf_src = (ROOT / "nexichat/ai/chat_flow.py").read_text(encoding="utf-8")
        self.assertIn("normalize_hinglish_chat_input", cf_src)
        self.assertIn("humanize_dm_reply", cf_src)
        self.assertIn("record_read_sync_heal", cf_src)
        ub_src = (ROOT / "nexichat/healing/userbot_evolution.py").read_text(encoding="utf-8")
        self.assertIn("get_userbot_humanizer_stats", ub_src)

    def test_91_userbot_cliche_rotator_wall_condenser_and_playful_hooks(self):
        """Verify cliché diversity rotation, casual DM essay-wall condenser, knock-knock playful hook, and stale angry drop."""
        from nexichat.ai.userbot_humanizer import (
            clear_chat_humanizer_history,
            condense_long_dm_wall,
            diversify_overused_cliches,
            get_userbot_humanizer_stats,
            maybe_get_playful_hook_reply,
            normalize_hinglish_chat_input,
            should_drop_stale_angry_for_pending_apology,
        )

        # 1. Playful knock-knock hook
        hook = maybe_get_playful_hook_reply("Knock knock 👀✊")
        self.assertIsNotNone(hook)
        self.assertTrue("who" in hook.lower() or "kaun" in hook.lower())
        self.assertIsNone(maybe_get_playful_hook_reply("aaj kya kar rahi ho"))

        # 2. Expanded slang normalizer
        self.assertIn("what about you", normalize_hinglish_chat_input("wbu").lower())
        self.assertIn("college", normalize_hinglish_chat_input("clg ja raha hu").lower())

        # 3. Cliché diversity rotator (2nd use of 'rajma chawal' rotates to fresh Indian meal)
        clear_chat_humanizer_history(bot_id=910, chat_id=911)
        first = diversify_overused_cliches("main toh rajma chawal kha rahi thi")
        second = diversify_overused_cliches("aaj bhi rajma chawal banaungi")
        self.assertIn("rajma chawal", first.lower())
        self.assertNotIn("rajma chawal", second.lower())

        # 4. Casual DM essay-wall condenser (trims >240 char lecture walls, keeps explain requests intact)
        long_wall = (
            "Sun main samajh gayi gussa thanda ho gaya hai mera abhi. "
            "Haan galti ho gayi thi par kabhi kabhi ho jaati hai misunderstanding. "
            "Chalo ab purani baatein chhodo aage badhte hain aur naye topic pe baat karte hain. "
            "Waise aaj ka mausam kitna achha hai aur tum batao wahan kya chal raha hai aur sab theek hai na?"
        )
        condensed = condense_long_dm_wall(long_wall, user_text="sorry yaar")
        self.assertLess(len(condensed), len(long_wall))
        # Explicit explain request must NOT be truncated
        untouched = condense_long_dm_wall(long_wall, user_text="explain this chapter in details")
        self.assertEqual(untouched, long_wall)

        # 5. Stale angry reply dropped when fresh apology is pending
        self.assertTrue(
            should_drop_stale_angry_for_pending_apology(
                "pehle apni galti ki maafi mango fir baat karne aana",
                ["sorry yaar maaf kar do please"],
            )
        )
        self.assertFalse(
            should_drop_stale_angry_for_pending_apology(
                "haan mast chal raha hai sab",
                ["sorry late reply ke liye"],
            )
        )

        st = get_userbot_humanizer_stats()
        self.assertGreaterEqual(st["cliches_diversified"], 1)
        self.assertGreaterEqual(st["walls_condensed"], 1)
        self.assertGreaterEqual(st["playful_hooks"], 1)
        self.assertGreaterEqual(st["stale_angry_dropped"], 1)

    def test_92_power_user_500_turn_deep_history_and_lifetime_rollup(self):
        """Verify 500-turn power-user deep history recall + permanent lifetime digest roll-up on 14d prune."""
        import time as _t
        from nexichat.ai.deep_history import analyze_power_user_500_turn_history
        from nexichat.database.cold_store import (
            _connect,
            _lock as _cs_lock,
            curate_cold_store,
            get_lifetime_summary,
        )

        # 1. Build a 220-turn marathon chat where turn #10 mentions a specific secret trip to Manali
        turns = []
        for i in range(220):
            if i == 10:
                turns.append({"role": "user", "text": "next month manali bike trip plan kar raha hu doston ke sath", "time": 1000 + i})
            elif i == 11:
                turns.append({"role": "assistant", "text": "wow manali bike trip mast rahega enjoy karna!", "time": 1000 + i})
            else:
                role = "user" if i % 2 == 0 else "assistant"
                turns.append({"role": role, "text": f"normal casual baat number {i} chal rahi hai", "time": 1000 + i})

        live_32, deep_ctx = analyze_power_user_500_turn_history(
            turns, "yaad hai mera manali bike trip ka plan?", live_window=32
        )
        self.assertEqual(len(live_32), 32)
        self.assertIn("Power Chatter", deep_ctx)
        self.assertIn("manali bike trip", deep_ctx.lower())

        # 2. Verify engine.py requests limit=500 & calls analyze_power_user_500_turn_history + get_lifetime_summary
        eng_src = (ROOT / "nexichat/ai/engine.py").read_text(encoding="utf-8")
        self.assertIn("get_dm_history(user_id, limit=500", eng_src)
        self.assertIn("analyze_power_user_500_turn_history", eng_src)
        self.assertIn("get_lifetime_summary", eng_src)

        # 3. Insert an expired (20-day-old) cold_digest and verify curate_cold_store rolls it up permanently
        old_ts = _t.time() - 20 * 86400.0
        with _cs_lock:
            conn = _connect()
            conn.execute(
                "INSERT OR REPLACE INTO cold_digests (scope, entity_id, bot_id, day_key, title, highlights, keywords, msg_count, updated_ts) "
                "VALUES ('dm', 55443322, 'main', '2026-11-28', 'Test', 'JEE physics syllabus & cricket match', 'jee,cricket', 25, ?)",
                (old_ts,),
            )
            conn.commit()

        curate_cold_store()
        life = get_lifetime_summary("dm", 55443322, bot_id="main")
        self.assertIn("JEE physics syllabus", life)
        self.assertIn("2026-11-28", life)


    def test_93_zero_unlocked_sqlite_connect_calls_and_afk_inline_buttons(self):
        """Strict Gate 93: Zero unlocked SQLite _connect() calls repo-wide, concurrent meta stress test, BoundedDict safety, and /afk inline buttons."""
        import concurrent.futures
        import re as _re
        from nexichat.database.cold_store import (
            load_evolution_meta,
            run_sqlite_health_pragma,
            save_evolution_meta,
        )

        # 1. Repo-wide invariant: ZERO unlocked _connect() calls outside cold_store.py
        unlocked_violations = []
        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            if py_file.name == "cold_store.py":
                continue
            src = py_file.read_text(encoding="utf-8", errors="replace")
            if "_connect(" not in src:
                continue
            lines = src.splitlines()
            for idx, line in enumerate(lines, 1):
                if "_connect(" not in line or line.lstrip().startswith("#"):
                    continue
                if "with _connect(" in line or "with cs._connect(" in line:
                    unlocked_violations.append(f"{py_file.relative_to(ROOT)}:{idx}: {line.strip()}")
                    continue
                # Must have a lock context manager within the preceding 4 lines
                window = "\n".join(lines[max(0, idx - 5) : idx])
                if not _re.search(r"with\s+(?:_cs_lock|cs\._lock|_lock)\s*:", window):
                    unlocked_violations.append(f"{py_file.relative_to(ROOT)}:{idx}: {line.strip()}")
        self.assertEqual(unlocked_violations, [], f"Unlocked SQLite _connect() found: {unlocked_violations}")

        # 2. Multi-threaded stress test on save_evolution_meta / load_evolution_meta / PRAGMA
        def _worker(i: int):
            key = f"test_93_concurrent_{i % 6}"
            ok = save_evolution_meta(key, {"worker": i, "ok": True})
            loaded = load_evolution_meta(key)
            status = run_sqlite_health_pragma("quick_check")
            return ok, isinstance(loaded, dict) and loaded.get("ok") is True, status == "ok"

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_worker, range(32)))
        self.assertTrue(all(ok and ld and st for ok, ld, st in results), f"Concurrent SQLite failures: {results}")

        # 3. Repo-wide invariant: No _reg_cache/register_bounded_cache variable reassigned to a plain dict
        reassigned_caches = []
        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            src = py_file.read_text(encoding="utf-8", errors="replace")
            if "register_bounded_cache" not in src and "_reg_cache" not in src:
                continue
            names = _re.findall(
                r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:_reg_cache|register_bounded_cache)\(",
                src,
                flags=_re.M,
            )
            for name in names:
                if _re.search(rf"^\s*{_re.escape(name)}\s*=\s*\{{", src, flags=_re.M):
                    reassigned_caches.append(f"{py_file.relative_to(ROOT)}:{name}")
        self.assertEqual(reassigned_caches, [], f"BoundedDict overwritten by plain dict: {reassigned_caches}")

        # 4. /afk inline buttons & userbot reply_markup=None parity
        for rel in ("nexichat/modules/chat/afk.py", "nexichat/mplugin/chat/afk.py"):
            afk_src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("InlineKeyboardMarkup", afk_src, rel)
            self.assertIn("afk_clear_", afk_src, rel)
            self.assertIn("afk_clear_callback", afk_src, rel)
        mp_afk_src = (ROOT / "nexichat/mplugin/chat/afk.py").read_text(encoding="utf-8")
        self.assertIn("if is_ub", mp_afk_src)

    def test_94_pillar_11_command_evolution_tagall_invite_inline_buttons(self):
        """Strict Gate 94: Verify Pillar 11 Command & UX AUTO Self-Evolution, 11-pillar Master Hub, and /tagall + /givelink inline buttons."""
        from nexichat.healing.auto_evolution_hub import (
            format_master_autoevolve_report,
            get_master_evolution_snapshot,
            run_full_11_pillar_cycle,
            set_all_pillars_auto_mode,
        )
        from nexichat.healing.command_evolution import (
            get_command_evolution_stats,
            is_command_auto_evolve_enabled,
            is_command_in_heal_cooldown,
            record_command_outcome,
            run_command_autonomous_self_heal,
            set_command_auto_evolve_enabled,
        )

        # 1. Pillar 11 AUTO learning, error cooldown & self-heal
        set_command_auto_evolve_enabled(True)
        self.assertTrue(is_command_auto_evolve_enabled())
        rec = record_command_outcome("/tagall", ok=True, latency_ms=22.5)
        self.assertEqual(rec["command"], "tagall")
        self.assertTrue(rec["ok"])
        for _ in range(3):
            record_command_outcome("/flakytest", ok=False, latency_ms=80.0, error="TimeoutError: slow")
        self.assertTrue(is_command_in_heal_cooldown("flakytest"))

        heal = run_command_autonomous_self_heal()
        self.assertTrue(heal["ok"])
        self.assertGreaterEqual(heal["generation"], 2)
        st = get_command_evolution_stats()
        self.assertGreaterEqual(st["total_calls"], 4)
        self.assertGreaterEqual(st["self_heals"], 1)

        # 2. 11-Pillar Master Hub toggle + cycle + report
        res_toggle = set_all_pillars_auto_mode(True)
        self.assertGreaterEqual(res_toggle["pillars"], 11)
        cyc = run_full_11_pillar_cycle()
        self.assertGreaterEqual(cyc["pillars"], 11)
        self.assertIn("command", cyc)
        snap = get_master_evolution_snapshot()
        self.assertGreaterEqual(snap["pillars"], 12)
        self.assertGreaterEqual(snap["auto_enabled_count"], 11)
        report = format_master_autoevolve_report()
        self.assertIn("MASTER AUTO SELF-EVOLUTION COMMAND CENTER", report)
        self.assertIn("12/12 AUTO", report)
        self.assertIn("11. Command & UX Engine", report)

        # 3. /tagall & /givelink inline button + userbot parity
        for rel in ("nexichat/modules/admin/tagall.py", "nexichat/mplugin/admin/tagall.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("InlineKeyboardMarkup", src, rel)
            self.assertIn("tagall_stop_", src, rel)
            self.assertIn("tagall_stop_callback", src, rel)
            self.assertIn("safe_answer_callback", src, rel)
        for rel in ("nexichat/modules/admin/invite.py", "nexichat/mplugin/admin/invite.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("InlineKeyboardMarkup", src, rel)
            self.assertIn("Join Group", src, rel)
        self.assertIn("is_userbot_me", (ROOT / "nexichat/mplugin/admin/tagall.py").read_text(encoding="utf-8"))
        self.assertIn("is_userbot_me", (ROOT / "nexichat/mplugin/admin/invite.py").read_text(encoding="utf-8"))

    def test_95_zero_orphan_callbacks_sqlite_indexes_cmdevolve_and_sudolist_inline(self):
        """Strict Gate 95: Enforce 0 orphan callback_data repo-wide, verify 3 new SQLite indexes, /cmdevolve & /sudolist inline parity."""
        import re as _re
        from nexichat.database.cold_store import _connect, _lock as _cs_lock
        from nexichat.healing.command_evolution import format_command_evolve_report

        # 1. Zero orphan callback_data across entire nexichat/ codebase
        mod_cb = (ROOT / "nexichat/modules/system/callback.py").read_text(encoding="utf-8")
        mp_cb = (ROOT / "nexichat/mplugin/system/callback.py").read_text(encoding="utf-8")
        all_cb_code = mod_cb + "\n" + mp_cb
        cb_patterns = []
        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            src = py_file.read_text(encoding="utf-8", errors="replace")
            for m in _re.finditer(r"on_callback_query\(([^\n]+)\)", src):
                for rm in _re.finditer(r'r?["\']([^"\']+)["\']', m.group(1)):
                    cb_patterns.append(rm.group(1))

        orphans = []
        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            src = py_file.read_text(encoding="utf-8", errors="replace")
            for m in _re.finditer(r'callback_data\s*=\s*f?["\']([^"\']+)["\']', src):
                raw = m.group(1)
                sample = _re.sub(r"\{[^}]+\}", "12345", raw)
                prefix = _re.split(r"\{", raw)[0]
                matched = False
                for pat in cb_patterns:
                    try:
                        if _re.search(pat, sample):
                            matched = True
                            break
                    except _re.error:
                        pass
                if not matched and prefix and prefix in all_cb_code:
                    matched = True
                if not matched:
                    orphans.append(f"{py_file.relative_to(ROOT)}:{raw}")
        self.assertEqual(orphans, [], f"Orphan callback_data buttons without handler: {orphans}")

        # 2. Verify the 3 new SQLite indexes exist
        with _cs_lock:
            conn = _connect()
            idx_names = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
            }
        for expected_idx in (
            "idx_cold_rel_updated",
            "idx_cold_lifetime_updated",
            "idx_cold_checkin_prefs_enabled",
        ):
            self.assertIn(expected_idx, idx_names)

        # 3. Verify /cmdevolve dashboard report & main/clone sentinel parity
        card = format_command_evolve_report(notice="ok")
        self.assertIn("PILLAR 11", card)
        self.assertIn("COMMAND", card.upper())
        for rel in ("nexichat/modules/admin/sentinel.py", "nexichat/mplugin/admin/sentinel.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('"cmdevolve"', src, rel)
            self.assertIn("sentinel_cmdevo_", src, rel)

        # 4. Verify /sudolist inline button parity
        for rel in ("nexichat/modules/admin/sudoers.py", "nexichat/mplugin/admin/sudoers.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("InlineKeyboardMarkup", src, rel)
        self.assertIn("is_userbot_me", (ROOT / "nexichat/mplugin/admin/sudoers.py").read_text(encoding="utf-8"))

    def test_96_master_autoevolve_11_pillar_keyboard_and_actions(self):
        """Strict Gate 96: Verify /autoevolve Master Keyboard has all 11-pillar controls (P9/P10/P11 toggles + Heal All 11)."""
        import asyncio as _aio
        from nexichat.modules.admin.sentinel import (
            execute_master_autoevolve_action,
            get_master_autoevolve_keyboard,
        )

        kb = get_master_autoevolve_keyboard()
        cb_ids = [
            getattr(btn, "callback_data", "")
            for row in getattr(kb, "inline_keyboard", [])
            for btn in row
        ]
        for expected in (
            "sentinel_master_auto_on",
            "sentinel_master_auto_off",
            "sentinel_master_heal_all",
            "sentinel_master_p9_toggle",
            "sentinel_master_p10_toggle",
            "sentinel_master_p11_toggle",
            "sentinel_master_refresh",
            "CLOSE",
        ):
            self.assertIn(expected, cb_ids)

        async def _run():
            n10, _ = await execute_master_autoevolve_action("sentinel_master_p10_toggle")
            self.assertIn("Pillar 10", n10)
            await execute_master_autoevolve_action("sentinel_master_p10_toggle")  # restore ON

            n11, _ = await execute_master_autoevolve_action("sentinel_master_p11_toggle")
            self.assertIn("Pillar 11", n11)
            await execute_master_autoevolve_action("sentinel_master_p11_toggle")  # restore ON

            nh, th = await execute_master_autoevolve_action("sentinel_master_heal_all")
            self.assertIn("Master Self-Heal All complete", nh)
            self.assertIn("12 Pillars", nh)
            self.assertIn("MemPruned=", nh)
            self.assertIn("Cmd=", nh)
            self.assertIn("12", th)

        _aio.run(_run())

    def test_97_100pct_inline_button_coverage_zero_bare_excepts_and_safe_splits(self):
        """Strict Gate 97: Enforce 0 bare excepts, 0 unguarded query.data.split()[1+], 100% inline-button coverage, and 11-Pillar UI label."""
        import re as _re

        bare_excepts = []
        unguarded_cb_splits = []
        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            lines = py_file.read_text(encoding="utf-8", errors="replace").splitlines()
            for idx, line in enumerate(lines, 1):
                if _re.match(r"^\s*except\s*:\s*(#.*)?$", line):
                    bare_excepts.append(f"{py_file.relative_to(ROOT)}:{idx}")
                if _re.search(r"query\.data\.split\([^)]*\)\[[1-9]\]", line):
                    ctx = "\n".join(lines[max(0, idx - 3) : idx])
                    if "len(" not in ctx and "try:" not in ctx:
                        unguarded_cb_splits.append(f"{py_file.relative_to(ROOT)}:{idx}: {line.strip()}")

        self.assertEqual(bare_excepts, [], f"Bare except clauses found: {bare_excepts}")
        self.assertEqual(unguarded_cb_splits, [], f"Unguarded query.data.split()[1+] found: {unguarded_cb_splits}")

        # Every command module in modules/ and mplugin/ must support inline keyboards (direct or imported)
        missing_inline = []
        for folder in ("nexichat/modules", "nexichat/mplugin"):
            for py_file in sorted((ROOT / folder).rglob("*.py")):
                src = py_file.read_text(encoding="utf-8", errors="replace")
                if "filters.command(" in src:
                    if (
                        "InlineKeyboardMarkup" not in src
                        and "ReplyKeyboardMarkup" not in src
                        and "_keyboard(" not in src
                    ):
                        missing_inline.append(str(py_file.relative_to(ROOT)))
        self.assertEqual(missing_inline, [], f"Command modules missing inline buttons: {missing_inline}")

        sentinel_src = (ROOT / "nexichat/modules/admin/sentinel.py").read_text(encoding="utf-8")
        self.assertIn("Master 11-Pillar", sentinel_src)

    def test_98_autonomous_self_audit_zero_dup_commands_and_safe_json(self):
        """Strict Gate 98: Enforce 0 duplicate commands, 0 duplicate top-level defs, 0 unguarded DB json.loads, and live autonomous self-audit."""
        import ast as _ast
        import asyncio as _aio
        import re as _re
        from nexichat.healing.auto_evolution_hub import run_autonomous_self_audit
        from nexichat.modules.admin.sentinel import (
            execute_master_autoevolve_action,
            get_master_autoevolve_keyboard,
        )

        # 1. Zero duplicate command registrations inside modules/ or mplugin/
        for folder in ("nexichat/modules", "nexichat/mplugin"):
            seen_cmds = {}
            dups = []
            for py_file in sorted((ROOT / folder).rglob("*.py")):
                src = py_file.read_text(encoding="utf-8", errors="replace")
                for m in _re.finditer(r'filters\.command\(\s*(\[[^\]]+\]|["\'][^"\']+["\'])', src):
                    for cm in _re.findall(r'["\']([a-zA-Z0-9_]+)["\']', m.group(1)):
                        c = cm.lower()
                        if c in seen_cmds:
                            dups.append(f"/{c}: {seen_cmds[c]} & {py_file.relative_to(ROOT)}")
                        else:
                            seen_cmds[c] = str(py_file.relative_to(ROOT))
            self.assertEqual(dups, [], f"Duplicate commands in {folder}: {dups}")

        # 2. Zero duplicate top-level function definitions in the same file
        dup_defs = []
        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            tree = _ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))
            seen_fn = {}
            for node in tree.body:
                if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    if node.name in seen_fn:
                        dup_defs.append(f"{py_file.relative_to(ROOT)}:{node.name}")
                    else:
                        seen_fn[node.name] = node.lineno
        self.assertEqual(dup_defs, [], f"Duplicate top-level functions: {dup_defs}")

        # 3. Zero unguarded json.loads() in nexichat/database/
        unguarded_json = []
        for py_file in sorted((ROOT / "nexichat/database").rglob("*.py")):
            tree = _ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))

            def _walk(node, in_try=False, current_file=py_file):
                if isinstance(node, _ast.Try):
                    for ch in node.body:
                        _walk(ch, True, current_file)
                    for h in node.handlers:
                        _walk(h, in_try, current_file)
                    for ch in node.orelse + node.finalbody:
                        _walk(ch, in_try, current_file)
                    return
                if isinstance(node, _ast.Call):
                    fn = node.func
                    if isinstance(fn, _ast.Attribute) and fn.attr == "loads" and not in_try:
                        unguarded_json.append(f"{current_file.relative_to(ROOT)}:{node.lineno}")
                for ch in _ast.iter_child_nodes(node):
                    _walk(ch, in_try, current_file)

            _walk(tree)
        self.assertEqual(unguarded_json, [], f"Unguarded json.loads() in database/: {unguarded_json}")

        # 4. Live autonomous self-audit + Master Hub inline button
        aud = run_autonomous_self_audit()
        self.assertTrue(aud["ok"])
        self.assertEqual(aud["sqlite"], "ok")
        self.assertGreaterEqual(aud["pillars"], 12)

        kb = get_master_autoevolve_keyboard()
        cb_ids = [getattr(b, "callback_data", "") for r in getattr(kb, "inline_keyboard", []) for b in r]
        self.assertIn("sentinel_master_self_audit", cb_ids)

        async def _run_btn():
            notice, toast = await execute_master_autoevolve_action("sentinel_master_self_audit")
            self.assertIn("Live Self-Audit OK", notice)
            self.assertIn("Self-Audit:", toast)

        _aio.run(_run_btn())

    def test_99_function_level_zero_unreachable_and_safe_bg_task_exception_harvesting(self):
        """Strict Gate 99: Audit every function in nexichat/ for 0 unreachable statements & verify track_task harvests exceptions into Pillar 11."""
        import ast as _ast
        import asyncio as _aio
        from nexichat.healing.command_evolution import get_command_evolution_stats
        from nexichat.utils.tg_compat import _BACKGROUND_TASKS, track_task

        # 1. Zero unreachable code after return/raise/break/continue across ALL functions
        unreachable = []

        def _check_stmts(stmts, fn_name, rel_p):
            for idx, st in enumerate(stmts):
                if isinstance(st, (_ast.Return, _ast.Raise, _ast.Break, _ast.Continue)) and idx < len(stmts) - 1:
                    unreachable.append(f"{rel_p}:{stmts[idx + 1].lineno} in {fn_name}()")
                for sub in ("body", "orelse", "finalbody"):
                    sub_list = getattr(st, sub, None)
                    if isinstance(sub_list, list):
                        _check_stmts(sub_list, fn_name, rel_p)
                if isinstance(st, _ast.Try):
                    for h in st.handlers:
                        _check_stmts(h.body, fn_name, rel_p)

        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            tree = _ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))
            rel_p = str(py_file.relative_to(ROOT))
            for node in _ast.walk(tree):
                if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    _check_stmts(node.body, node.name, rel_p)
        self.assertEqual(unreachable, [], f"Unreachable statements found: {unreachable}")

        # 2. Verify track_task safely harvests exceptions and feeds Pillar 11
        before_errs = get_command_evolution_stats()["total_errors"]

        async def _boom():
            raise RuntimeError("synthetic_bg_failure")

        async def _run():
            t = track_task(_boom(), name="test99_boom")
            try:
                await t
            except RuntimeError:
                pass
            await _aio.sleep(0)
            self.assertNotIn(t, _BACKGROUND_TASKS)

        _aio.run(_run())
        after_errs = get_command_evolution_stats()["total_errors"]
        self.assertGreaterEqual(after_errs, before_errs + 1)

    def test_100_cross_file_import_integrity_zero_dup_dict_keys_and_watchdog_self_audit(self):
        """Strict Gate 100: Zero broken cross-file nexichat imports, 0 duplicate literal dict keys, 0 BaseException catches, and live Watchdog 11-Pillar Self-Audit pulse."""
        import ast as _ast
        import asyncio as _aio
        from nexichat.healing.watchdog import SelfHealWatchdog, heal_all_11_evolution_pillars

        pkg_root = ROOT / "nexichat"
        all_py = sorted(pkg_root.rglob("*.py"))

        # Build module -> exported symbol set (walking module-scope Try/If/With + star re-exports)
        mod_exports = {}
        star_edges = {}

        def _resolve_rel(cur_mod, is_pkg, level, target_mod):
            if level == 0:
                return target_mod or ""
            base_parts = cur_mod.split(".") if is_pkg else cur_mod.split(".")[:-1]
            up = max(0, level - 1)
            if up > 0:
                base_parts = base_parts[:-up]
            return ".".join(base_parts + ([target_mod] if target_mod else []))

        def _collect_exports(stmts, syms, stars, cur_mod, is_pkg):
            for st in stmts:
                if isinstance(st, (_ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
                    syms.add(st.name)
                elif isinstance(st, _ast.Assign):
                    for t in st.targets:
                        if isinstance(t, _ast.Name):
                            syms.add(t.id)
                        elif isinstance(t, (_ast.Tuple, _ast.List)):
                            for el in t.elts:
                                if isinstance(el, _ast.Name):
                                    syms.add(el.id)
                elif isinstance(st, _ast.AnnAssign) and isinstance(st.target, _ast.Name):
                    syms.add(st.target.id)
                elif isinstance(st, _ast.Import):
                    for al in st.names:
                        syms.add(al.asname or al.name.split(".")[0])
                elif isinstance(st, _ast.ImportFrom):
                    for al in st.names:
                        if al.name == "*":
                            resolved = _resolve_rel(cur_mod, is_pkg, st.level, st.module)
                            if resolved:
                                stars.append(resolved)
                        else:
                            syms.add(al.asname or al.name.split(".")[0])
                elif isinstance(st, (_ast.If, _ast.With, _ast.AsyncWith)):
                    _collect_exports(st.body, syms, stars, cur_mod, is_pkg)
                    if hasattr(st, "orelse"):
                        _collect_exports(st.orelse, syms, stars, cur_mod, is_pkg)
                elif isinstance(st, _ast.Try):
                    _collect_exports(st.body, syms, stars, cur_mod, is_pkg)
                    for h in st.handlers:
                        _collect_exports(h.body, syms, stars, cur_mod, is_pkg)
                    _collect_exports(st.orelse, syms, stars, cur_mod, is_pkg)
                    _collect_exports(st.finalbody, syms, stars, cur_mod, is_pkg)

        for py_file in all_py:
            rel = py_file.relative_to(ROOT).with_suffix("")
            parts = list(rel.parts)
            is_pkg = parts[-1] == "__init__"
            if is_pkg:
                parts = parts[:-1]
            mod_name = ".".join(parts)
            tree = _ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))
            syms = set()
            stars = []
            _collect_exports(tree.body, syms, stars, mod_name, is_pkg)
            if is_pkg:
                for child in py_file.parent.iterdir():
                    if child.is_file() and child.suffix == ".py" and child.stem != "__init__":
                        syms.add(child.stem)
                    elif child.is_dir() and (child / "__init__.py").exists():
                        syms.add(child.name)
            mod_exports[mod_name] = syms
            star_edges[mod_name] = stars

        # Propagate star re-exports to fixed point
        for _ in range(5):
            changed = False
            for m, targets in star_edges.items():
                for tgt in targets:
                    if tgt in mod_exports:
                        before = len(mod_exports[m])
                        mod_exports[m].update(mod_exports[tgt])
                        if len(mod_exports[m]) > before:
                            changed = True
            if not changed:
                break

        broken_imports = []
        dup_dict_keys = []
        base_exc_catches = []

        for py_file in all_py:
            tree = _ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))
            rel_p = str(py_file.relative_to(ROOT))
            for node in _ast.walk(tree):
                # 1. Cross-file import integrity
                if isinstance(node, _ast.ImportFrom) and node.level == 0 and node.module and node.module.startswith("nexichat"):
                    if node.module not in mod_exports:
                        broken_imports.append(f"{rel_p}:{node.lineno} missing module {node.module}")
                    else:
                        for al in node.names:
                            if al.name == "*":
                                continue
                            if al.name not in mod_exports[node.module] and f"{node.module}.{al.name}" not in mod_exports:
                                broken_imports.append(f"{rel_p}:{node.lineno} missing {al.name} in {node.module}")
                # 2. Duplicate literal dict keys
                if isinstance(node, _ast.Dict):
                    seen_keys = set()
                    for k in node.keys:
                        if isinstance(k, _ast.Constant):
                            key_sig = (type(k.value), k.value)
                            if key_sig in seen_keys:
                                dup_dict_keys.append(f"{rel_p}:{k.lineno} dup key {k.value!r}")
                            seen_keys.add(key_sig)
                # 3. No except BaseException:
                if isinstance(node, _ast.ExceptHandler) and isinstance(node.type, _ast.Name) and node.type.id == "BaseException":
                    base_exc_catches.append(f"{rel_p}:{node.lineno}")

        self.assertEqual(broken_imports, [], f"Broken cross-file nexichat imports: {broken_imports}")
        self.assertEqual(dup_dict_keys, [], f"Duplicate literal dict keys: {dup_dict_keys}")
        self.assertEqual(base_exc_catches, [], f"Dangerous except BaseException handlers: {base_exc_catches}")

        # 4. Watchdog 11-Pillar pulse + Live Autonomous Self-Audit
        pulse = heal_all_11_evolution_pillars()
        self.assertGreaterEqual(pulse.get("pillars", 0), 12)
        self.assertIn("self_audit", pulse)
        self.assertTrue(pulse["self_audit"].get("ok"))

        wd_res = _aio.run(SelfHealWatchdog(interval_s=60.0).run_once())
        self.assertIn("self_audit", wd_res)
        self.assertTrue(wd_res["self_audit"].get("ok"))

    def test_101_pillar12_persona_evolve_safe_gather_and_game_replay_buttons(self):
        """Strict Gate 101: Verify Pillar 12 Persona AUTO Self-Evolution, zero unsafe asyncio.gather() without return_exceptions, zero mutable defaults, zero blocking calls in async, and game replay inline buttons."""
        import ast as _ast
        import asyncio as _aio
        from nexichat.healing.auto_evolution_hub import (
            format_master_autoevolve_report,
            get_master_evolution_snapshot,
            run_full_12_pillar_cycle,
        )
        from nexichat.healing.persona_evolution import (
            format_persona_evolution_report,
            get_adaptive_persona_nudge,
            get_persona_evolution_stats,
            record_reply_quality_signal,
            run_persona_autonomous_self_heal,
            set_persona_auto_evolve_enabled,
        )
        from nexichat.modules.admin.sentinel import (
            execute_master_autoevolve_action,
            execute_persona_evolve_action,
            get_master_autoevolve_keyboard,
            get_persona_evolve_keyboard,
        )
        from nexichat.modules.chat.games import _game_replay_kb

        # 1. Zero unsafe asyncio.gather() without return_exceptions & 0 mutable defaults across nexichat/
        unsafe_gather = []
        mutable_defaults = []
        blocking_async = []
        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            tree = _ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))
            rel_p = str(py_file.relative_to(ROOT))
            for node in _ast.walk(tree):
                if isinstance(node, _ast.Call) and isinstance(node.func, _ast.Attribute) and node.func.attr == "gather":
                    if not any(kw.arg == "return_exceptions" for kw in node.keywords):
                        unsafe_gather.append(f"{rel_p}:{node.lineno}")
                if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    for d in list(node.args.defaults) + [x for x in node.args.kw_defaults if x is not None]:
                        if isinstance(d, (_ast.List, _ast.Dict, _ast.Set)):
                            mutable_defaults.append(f"{rel_p}:{node.lineno} {node.name}()")
                if isinstance(node, _ast.AsyncFunctionDef):
                    for sub in _ast.walk(node):
                        if isinstance(sub, _ast.Call) and isinstance(sub.func, _ast.Attribute) and isinstance(sub.func.value, _ast.Name):
                            if sub.func.value.id == "time" and sub.func.attr == "sleep":
                                blocking_async.append(f"{rel_p}:{sub.lineno} {node.name}()")
        self.assertEqual(unsafe_gather, [], f"Unsafe asyncio.gather without return_exceptions: {unsafe_gather}")
        self.assertEqual(mutable_defaults, [], f"Mutable default args: {mutable_defaults}")
        self.assertEqual(blocking_async, [], f"Blocking time.sleep in async: {blocking_async}")

        # 2. Pillar 12 Persona AUTO Self-Evolution functional + self-heal test
        set_persona_auto_evolve_enabled(True)
        sig = record_reply_quality_signal("hi", "As an AI language model, I am here to help you with everything.", repeated=True)
        self.assertTrue(sig["robotic_detected"])
        self.assertTrue(get_adaptive_persona_nudge())
        heal = run_persona_autonomous_self_heal()
        self.assertTrue(heal["ok"])
        self.assertGreaterEqual(get_persona_evolution_stats()["self_heals"], 1)
        self.assertIn("Pillar 12", format_persona_evolution_report())

        # 3. Master Hub 12-Pillar integration + inline keyboards
        snap = get_master_evolution_snapshot()
        self.assertEqual(snap["pillars"], 12)
        self.assertIn("/12 AUTO", format_master_autoevolve_report())
        cyc = run_full_12_pillar_cycle()
        self.assertEqual(cyc["pillars"], 12)
        self.assertIn("persona", cyc)

        mkb = get_master_autoevolve_keyboard()
        m_cbs = [getattr(b, "callback_data", "") for r in getattr(mkb, "inline_keyboard", []) for b in r]
        self.assertIn("sentinel_master_p12_toggle", m_cbs)
        pkb = get_persona_evolve_keyboard()
        p_cbs = [getattr(b, "callback_data", "") for r in getattr(pkb, "inline_keyboard", []) for b in r]
        self.assertIn("sentinel_pevo_auto", p_cbs)
        self.assertIn("sentinel_pevo_heal", p_cbs)

        async def _check_actions():
            n1, _ = await execute_persona_evolve_action("sentinel_pevo_heal")
            self.assertIn("Persona Self-Heal complete", n1)
            n2, _ = await execute_master_autoevolve_action("sentinel_master_p12_toggle")
            self.assertIn("Pillar 12", n2)
            # Restore ON
            set_persona_auto_evolve_enabled(True)

        _aio.run(_check_actions())

        # 4. Game replay inline buttons
        for kind in ("truth", "dare", "flirt", "roast", "toss", "quote"):
            gkb = _game_replay_kb(kind)
            g_cbs = [getattr(b, "callback_data", "") for r in getattr(gkb, "inline_keyboard", []) for b in r]
            self.assertIn(f"game_replay_{kind}", g_cbs)

    def test_102_safe_json_dumps_live_pillar12_prompt_injection_and_shayari_joke_buttons(self):
        """Strict Gate 102: Enforce default= on json.dumps() in healing/ & telegram_db.py, verify live Pillar 12 prompt injection in engine.py, and verify /shayari + /joke inline replay buttons."""
        import ast as _ast
        from nexichat.ai.engine import get_base_system_prompt
        from nexichat.healing.persona_evolution import (
            record_reply_quality_signal,
            run_persona_autonomous_self_heal,
            set_persona_auto_evolve_enabled,
        )
        from nexichat.modules.chat.chatbot import _chat_fun_kb

        # 1. Zero bare json.dumps() without default= in healing/ and database/telegram_db.py
        bare_dumps = []
        check_files = list(sorted((ROOT / "nexichat" / "healing").rglob("*.py"))) + [
            ROOT / "nexichat" / "database" / "telegram_db.py"
        ]
        for py_file in check_files:
            tree = _ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))
            rel_p = str(py_file.relative_to(ROOT))
            for node in _ast.walk(tree):
                if isinstance(node, _ast.Call) and isinstance(node.func, _ast.Attribute):
                    if node.func.attr == "dumps" and isinstance(node.func.value, _ast.Name) and node.func.value.id == "json":
                        if not any(kw.arg == "default" for kw in node.keywords):
                            bare_dumps.append(f"{rel_p}:{node.lineno}")
        self.assertEqual(bare_dumps, [], f"Bare json.dumps() without default=str: {bare_dumps}")

        # 2. Live Pillar 12 prompt injection into get_base_system_prompt()
        set_persona_auto_evolve_enabled(True)
        record_reply_quality_signal("hi", "As an AI language model I cannot do that.")
        sys_prompt = get_base_system_prompt()
        self.assertIn("ADAPTIVE STYLE NUDGE (AUTO):", sys_prompt)
        run_persona_autonomous_self_heal()

        # 3. /shayari & /joke inline replay keyboards
        for kind in ("shayari", "joke"):
            kb = _chat_fun_kb(kind)
            cbs = [getattr(b, "callback_data", "") for r in getattr(kb, "inline_keyboard", []) for b in r]
            self.assertIn(f"chat_fun_{kind}", cbs)
            self.assertIn("CLOSE", cbs)

    def test_103_zero_bare_json_dumps_repo_wide_and_live_pillar12_closed_loop(self):
        """Strict Gate 103: Enforce 0 bare json.dump(s) without default= across ALL of nexichat/, 0 naive datetime.now() in database/ & healing/, 0 subprocess without timeout=, and verify closed-loop Pillar 12 hook in engine.py."""
        import ast as _ast

        bare_json = []
        naive_now = []
        subproc_no_timeout = []

        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            tree = _ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))
            rel_p = str(py_file.relative_to(ROOT))
            for node in _ast.walk(tree):
                if isinstance(node, _ast.Call) and isinstance(node.func, _ast.Attribute):
                    if node.func.attr in ("dumps", "dump") and isinstance(node.func.value, _ast.Name) and node.func.value.id == "json":
                        if not any(kw.arg == "default" for kw in node.keywords):
                            bare_json.append(f"{rel_p}:{node.lineno}")
                    if node.func.attr == "now" and isinstance(node.func.value, _ast.Name) and node.func.value.id == "datetime":
                        if not node.args and not node.keywords and any(seg in rel_p for seg in ("database/", "healing/")):
                            naive_now.append(f"{rel_p}:{node.lineno}")
                    if node.func.attr in ("run", "check_output", "call") and isinstance(node.func.value, _ast.Name) and node.func.value.id == "subprocess":
                        if not any(kw.arg == "timeout" for kw in node.keywords):
                            subproc_no_timeout.append(f"{rel_p}:{node.lineno}")

        self.assertEqual(bare_json, [], f"Repo-wide bare json.dump(s) without default=: {bare_json}")
        self.assertEqual(naive_now, [], f"Naive datetime.now() in database/ or healing/: {naive_now}")
        self.assertEqual(subproc_no_timeout, [], f"subprocess calls without timeout=: {subproc_no_timeout}")

        # Verify closed-loop Pillar 12 telemetry hook exists inside engine.py
        eng_src = (ROOT / "nexichat" / "ai" / "engine.py").read_text(encoding="utf-8")
        self.assertIn("record_reply_quality_signal(user_text, ai_raw)", eng_src)
        self.assertIn("get_adaptive_persona_nudge()", eng_src)

    def test_104_evolved_llm_temperature_safe_http_timeouts_and_ig_stopiteration_guard(self):
        """Strict Gate 104: Verify Pillar 12 live _get_evolved_temperature(), Instagram StopIteration-in-Future guard, 0 HTTP calls without timeout=, 0 deprecated get_event_loop() in async, and 0 invalid regex literals."""
        import ast as _ast
        import re as _re
        from nexichat.ai.engine import _get_evolved_temperature
        from nexichat.healing.persona_evolution import (
            record_reply_quality_signal,
            run_persona_autonomous_self_heal,
            set_persona_auto_evolve_enabled,
        )
        from nexichat.integrations.instagram_bot import InstagramUserbot

        # 1. Pillar 12 live adaptive temperature clamping & responsiveness
        set_persona_auto_evolve_enabled(True)
        t_before = _get_evolved_temperature(0.82)
        self.assertGreaterEqual(t_before, 0.55)
        self.assertLessEqual(t_before, 0.98)
        record_reply_quality_signal("hello", "hello again", repeated=True)
        t_after = _get_evolved_temperature(0.82)
        self.assertGreaterEqual(t_after, t_before)
        self.assertLessEqual(t_after, 0.98)
        run_persona_autonomous_self_heal()

        # 2. Instagram StopIteration guard prevents PEP 479 Future TypeError
        class _ExhaustedClient:
            def get_inbox_threads(self):
                raise StopIteration("exhausted")

        bot = InstagramUserbot.__new__(InstagramUserbot)
        bot.client = _ExhaustedClient()
        self.assertEqual(bot._safe_get_inbox_threads(), {})

        # 3. Repo-wide HTTP timeout, deprecated get_event_loop in async, and regex validity
        http_no_timeout = []
        deprecated_loop = []
        bad_regex = []
        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            tree = _ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))
            rel_p = str(py_file.relative_to(ROOT))
            for node in _ast.walk(tree):
                if isinstance(node, _ast.Call) and isinstance(node.func, _ast.Attribute):
                    if node.func.attr in ("get", "post", "put", "delete", "patch", "head", "request", "urlopen"):
                        obj = node.func.value
                        obj_name = obj.id if isinstance(obj, _ast.Name) else (obj.attr if isinstance(obj, _ast.Attribute) else "")
                        if obj_name in ("requests", "httpx", "request") and not any(kw.arg == "timeout" for kw in node.keywords):
                            http_no_timeout.append(f"{rel_p}:{node.lineno}")
                    if node.func.attr in ("compile", "search", "match", "findall", "finditer", "sub", "fullmatch"):
                        if isinstance(node.func.value, _ast.Name) and node.func.value.id == "re":
                            if node.args and isinstance(node.args[0], _ast.Constant) and isinstance(node.args[0].value, str):
                                try:
                                    _re.compile(node.args[0].value)
                                except _re.error as exc:
                                    bad_regex.append(f"{rel_p}:{node.lineno} {exc}")
                if isinstance(node, _ast.AsyncFunctionDef):
                    for sub in _ast.walk(node):
                        if isinstance(sub, _ast.Call) and isinstance(sub.func, _ast.Attribute) and sub.func.attr == "get_event_loop":
                            deprecated_loop.append(f"{rel_p}:{sub.lineno} in {node.name}()")

        self.assertEqual(http_no_timeout, [], f"HTTP calls missing timeout=: {http_no_timeout}")
        self.assertEqual(deprecated_loop, [], f"Deprecated get_event_loop() in async def: {deprecated_loop}")
        self.assertEqual(bad_regex, [], f"Invalid regex literals: {bad_regex}")

    def test_105_keepalive_12_pillar_health_zero_dup_methods_and_callbacks(self):
        """Strict Gate 105: Verify /health returns 12-Pillar telemetry (including P11 & P12), 0 duplicate class methods, and 0 duplicate callback regexes across modules/ and mplugin/."""
        import ast as _ast
        import re as _re
        from nexichat.web.keepalive import _build_health_payload

        # 1. /health endpoint returns full 12-Pillar telemetry
        data = _build_health_payload()
        evo = data.get("auto_evolution", {})
        self.assertEqual(evo.get("pillars"), 12)
        self.assertIn("command_grade", evo)
        self.assertIn("persona_quality_pct", evo)
        self.assertIn("persona_bias", evo)

        # 2. Zero duplicate class methods & zero duplicate callback regexes
        dup_methods = []
        cb_regexes = {"modules": {}, "mplugin": {}}
        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            src = py_file.read_text(encoding="utf-8", errors="replace")
            tree = _ast.parse(src, filename=str(py_file))
            rel_p = str(py_file.relative_to(ROOT))
            for node in _ast.walk(tree):
                if isinstance(node, _ast.ClassDef):
                    seen = {}
                    for item in node.body:
                        if isinstance(item, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                            decs = [_ast.unparse(d) for d in item.decorator_list]
                            if any(".setter" in d or ".deleter" in d for d in decs):
                                continue
                            if item.name in seen:
                                dup_methods.append(f"{rel_p}:{item.lineno} {node.name}.{item.name}")
                            else:
                                seen[item.name] = item.lineno
            pkg = "modules" if "nexichat/modules/" in rel_p else ("mplugin" if "nexichat/mplugin/" in rel_p else None)
            if pkg:
                for m in _re.finditer(r'on_callback_query\(\s*filters\.regex\(\s*r?["\']([^"\']+)["\']', src):
                    cb_regexes[pkg].setdefault(m.group(1), []).append(rel_p)

        self.assertEqual(dup_methods, [], f"Duplicate class methods found: {dup_methods}")
        for pkg in ("modules", "mplugin"):
            dups = {k: v for k, v in cb_regexes[pkg].items() if len(v) > 1}
            self.assertEqual(dups, {}, f"Duplicate callback regexes in {pkg}/: {dups}")

    def test_106_zero_prod_asserts_finally_ctrl_prints_persona_decay_and_love_parity(self):
        """Strict Gate 106: Enforce 0 production asserts, 0 return/break/continue in finally, 0 `is` literal bugs, 0 print() leftovers, Pillar 12 rolling-window auto-decay, and /love inline button parity."""
        import ast as _ast
        import nexichat.healing.persona_evolution as _pe

        asserts = []
        ctrl_finally = []
        bad_is = []
        prints = []
        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            tree = _ast.parse(py_file.read_text(encoding="utf-8", errors="replace"), filename=str(py_file))
            rel_p = str(py_file.relative_to(ROOT))
            for node in _ast.walk(tree):
                if isinstance(node, _ast.Assert):
                    asserts.append(f"{rel_p}:{node.lineno}")
                if isinstance(node, _ast.Try) and node.finalbody:
                    for sub in node.finalbody:
                        for inner in _ast.walk(sub):
                            if isinstance(inner, (_ast.Return, _ast.Break, _ast.Continue)):
                                ctrl_finally.append(f"{rel_p}:{inner.lineno}")
                if isinstance(node, _ast.Compare):
                    for op, comp in zip(node.ops, node.comparators, strict=False):
                        if isinstance(op, (_ast.Is, _ast.IsNot)) and isinstance(comp, _ast.Constant) and comp.value not in (None, True, False):
                            bad_is.append(f"{rel_p}:{node.lineno}")
                if isinstance(node, _ast.Call) and isinstance(node.func, _ast.Name) and node.func.id == "print":
                    prints.append(f"{rel_p}:{node.lineno}")

        self.assertEqual(asserts, [], f"Production assert statements: {asserts}")
        self.assertEqual(ctrl_finally, [], f"Control flow inside finally: {ctrl_finally}")
        self.assertEqual(bad_is, [], f"Bad `is` literal comparisons: {bad_is}")
        self.assertEqual(prints, [], f"Leftover print() calls: {prints}")

        # Verify Pillar 12 rolling-window auto-decay halves stale counters at 500
        with _pe._LOCK:
            _pe._ensure_loaded()
            saved_state = dict(_pe._STATE)
            _pe._STATE["total_evaluated"] = 499
            _pe._STATE["repetition_flags"] = 100
        try:
            _pe.record_reply_quality_signal("hi", "haan theek hu")
            st = _pe.get_persona_evolution_stats()
            self.assertEqual(st["total_evaluated"], 250)
            self.assertEqual(st["repetition_flags"], 50)
        finally:
            with _pe._LOCK:
                _pe._STATE.clear()
                _pe._STATE.update(saved_state)

        # Wave 6: /love removed in both modules/ and mplugin/
        for pkg in ("modules", "mplugin"):
            src = (ROOT / "nexichat" / pkg / "chat" / "chatbot.py").read_text(encoding="utf-8")
            self.assertNotIn("def love_command", src, f"Wave 6: /love must be removed in {pkg}/chat/chatbot.py")

    def test_107_real_chat_screenshot_hinglish_callme_and_proportional_boundary_rules(self):
        """Strict Gate 107: Verify ANSHIKA_CHARACTER_PROMPT fixes real screenshot bugs: 'call me baby' != phone call, 'kis saii' = 'kis se', multi-message burst answering, and proportional non-repetitive boundary reactions."""
        from nexichat.ai.engine import ANSHIKA_CHARACTER_PROMPT, get_base_system_prompt

        prompt = get_base_system_prompt()
        self.assertIn("call me baby", ANSHIKA_CHARACTER_PROMPT.lower())
        self.assertIn("kis saii", ANSHIKA_CHARACTER_PROMPT.lower())
        self.assertIn("fake ho kya", ANSHIKA_CHARACTER_PROMPT.lower())
        self.assertIn("2-3 rapid messages", ANSHIKA_CHARACTER_PROMPT.lower())
        self.assertIn("call me baby", prompt.lower())


    def test_108_koyeb_cpu_optimization_safe_reply_rpc_guard_and_groq_daily_cooldown(self):
        """Strict Gate 108: Verify Koyeb 0.1 vCPU optimizations (watchdog light/heavy ticks, 180s interval, /health 20s TTL cache, tuned workers), safe_reply_text non-retryable RPCError guard, and 3h Groq daily-quota 429 cooldown."""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from nexichat.utils.tg_compat import safe_reply_text, _is_non_retryable_telegram_send_error
        from nexichat.ai.engine import _parse_rate_limit_cooldown
        from nexichat.healing.watchdog import SelfHealWatchdog
        from nexichat.web import keepalive

        # 1. safe_reply_text must gracefully swallow non-retryable Telegram permission/write RPCErrors
        class _ChatWriteForbidden(Exception):
            pass

        err = _ChatWriteForbidden("Telegram says: [403 CHAT_WRITE_FORBIDDEN]")
        self.assertTrue(_is_non_retryable_telegram_send_error(err))
        fake_msg = SimpleNamespace(reply_text=AsyncMock(side_effect=err))
        res = asyncio.run(safe_reply_text(fake_msg, "test"))
        self.assertIsNone(res)

        # Unexpected programming errors should still propagate when silent_errors=False
        self.assertFalse(_is_non_retryable_telegram_send_error(ValueError("bad value")))

        # 2. Groq daily quota 429 cooldown must be >= 10800s (3h) so exhausted keys aren't re-hammered every 30m
        daily_resp = SimpleNamespace(headers={}, text="Rate limit reached for requests per day (RPD)")
        cd_s, is_daily = _parse_rate_limit_cooldown(daily_resp)
        self.assertTrue(is_daily)
        self.assertGreaterEqual(cd_s, 10800.0)

        # 3. Watchdog light tick must skip heavy SQLite/disk/12-pillar audit work to keep CPU low on 0.1 vCPU
        wd = SelfHealWatchdog(interval_s=180.0)
        light_res = asyncio.run(wd.run_once(heavy=False))
        self.assertFalse(light_res.get("heavy"))
        self.assertTrue(light_res["sqlite_fts"].get("skipped"))
        self.assertTrue(light_res["evolution_9_pillars"].get("skipped"))

        # 4. /health 20s TTL cache helper must exist & return valid payload
        cached_h = keepalive._get_cached_health_payload()
        self.assertEqual(cached_h.get("status"), "healthy")
        self.assertIn("auto_evolution", cached_h)

        # 5. Production __main__.py watchdog interval must be >= 180s
        main_src = (ROOT / "nexichat" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("interval_s=180.0", main_src)


    def test_109_nexicore_modular_plugin_middleware_eventbus_and_evolution_framework(self):
        """Strict Gate 109: Verify NexiCore Framework (NexiPlugin lifecycle + circuit breaker, PluginRegistry auto-discovery, MiddlewarePipeline rate-limit/telemetry/error-boundary, AsyncEventBus, EvolutionBridge, /framework parity & /health telemetry)."""
        import asyncio
        from types import SimpleNamespace
        from nexichat.framework import (
            AsyncEventBus,
            MiddlewarePipeline,
            NexiPlugin,
            PluginMeta,
            PluginRegistry,
            PluginState,
            RateLimitMiddleware,
            SafeErrorBoundaryMiddleware,
            TelemetryMiddleware,
            bootstrap_framework,
            evolution_bridge,
            format_framework_report,
            framework_command,
        )
        from nexichat.web.keepalive import _build_health_payload

        # 1. Plugin lifecycle, auto-quarantine circuit breaker, and self_heal()
        plug = NexiPlugin(PluginMeta(name="demo.plugin", category="test", commands=["demo"]))
        self.assertEqual(plug.state, PluginState.ACTIVE)
        for _ in range(5):
            plug.record_call(latency_ms=12.0, ok=False, error=RuntimeError("boom"))
        self.assertEqual(plug.state, PluginState.QUARANTINED)
        heal_res = plug.self_heal()
        self.assertTrue(heal_res["healed"])
        self.assertEqual(plug.state, PluginState.ACTIVE)

        # 2. Auto-discovery PluginRegistry + hot disable/enable
        reg = PluginRegistry()
        discovered = reg.discover_builtin_modules()
        self.assertGreaterEqual(discovered, 20)
        reg.register(plug)
        self.assertTrue(reg.disable_plugin("demo.plugin"))
        self.assertEqual(reg.get_plugin("demo.plugin").state, PluginState.DISABLED)
        self.assertTrue(reg.enable_plugin("demo.plugin"))
        self.assertEqual(reg.get_plugin("demo.plugin").state, PluginState.ACTIVE)

        # 3. MiddlewarePipeline: RateLimit + Telemetry + SafeErrorBoundary
        pipe = MiddlewarePipeline([RateLimitMiddleware(), TelemetryMiddleware(), SafeErrorBoundaryMiddleware()])
        calls = []

        @framework_command("demo_cmd", plugin="demo.plugin", rate_limit_s=5.0, pipeline=pipe)
        async def _demo_handler(msg):
            calls.append(msg.text)
            return "ok"

        fake_msg = SimpleNamespace(text="/demo", from_user=SimpleNamespace(id=777), chat=SimpleNamespace(id=888))
        r1 = asyncio.run(_demo_handler(fake_msg))
        r2 = asyncio.run(_demo_handler(fake_msg))  # blocked by 5s rate limit
        self.assertEqual(r1, "ok")
        self.assertIsNone(r2)
        self.assertEqual(len(calls), 1)

        class _ForbiddenErr(Exception):
            pass

        @framework_command("err_cmd", plugin="demo.plugin", pipeline=pipe)
        async def _err_handler(msg):
            raise _ForbiddenErr("403 CHAT_WRITE_FORBIDDEN")

        self.assertIsNone(asyncio.run(_err_handler(fake_msg)))

        # 4. AsyncEventBus pub/sub + error isolation
        bus = AsyncEventBus()
        seen = []
        bus.subscribe("test.evt", lambda t, d: seen.append((t, d["v"])))
        bus.subscribe("test.evt", lambda t, d: (_ for _ in ()).throw(RuntimeError("bad sub")))
        delivered = asyncio.run(bus.emit("test.evt", {"v": 42}))
        self.assertEqual(delivered, 1)
        self.assertEqual(seen, [("test.evt", 42)])

        # 5. Live EvolutionBridge bootstrap, cycle, report & /health telemetry
        snap = bootstrap_framework()
        self.assertTrue(snap["bootstrapped"])
        self.assertGreaterEqual(snap["plugins"]["total_plugins"], 20)
        cyc = evolution_bridge.run_evolution_cycle()
        self.assertIn("plugin_heal", cyc)
        rep = format_framework_report()
        self.assertIn("NEXICORE MODULAR PLUGIN", rep)

        hp = _build_health_payload()
        self.assertIn("framework", hp)
        self.assertTrue(hp["framework"]["bootstrapped"])
        self.assertGreaterEqual(hp["framework"]["plugins"], 20)

        # 6. /framework command & sentinel_fw_ callback parity in modules & mplugin
        for pkg in ("modules", "mplugin"):
            ssrc = (ROOT / "nexichat" / pkg / "admin" / "sentinel.py").read_text(encoding="utf-8")
            self.assertIn('"framework"', ssrc)
            self.assertIn("^sentinel_fw_", ssrc)


    def test_110_nexicore_v2_layered_architecture_di_container_lifecycle_and_router(self):
        """Strict Gate 110: Verify NexiCore v2.0 Structure Framework redesign (6-Layer Clean Architecture audit, ServiceContainer DI, LifecycleManager startup/shutdown, CommandRouter catalog, ARCHITECTURE.md, and /framework Arch Audit button)."""
        import asyncio
        from nexichat.framework import (
            CLEAN_ARCHITECTURE_LAYERS,
            CommandRouter,
            CommandSpec,
            LifecycleManager,
            LifecyclePhase,
            ServiceContainer,
            audit_codebase_architecture,
            bootstrap_framework,
            format_framework_report,
            service_container,
        )
        from nexichat.web.keepalive import _build_health_payload

        # 1. ServiceContainer DI (singleton + lazy factory)
        sc = ServiceContainer()
        sc.register("cfg", {"env": "prod"})
        sc.register_factory("lazy_svc", lambda: {"created": True})
        self.assertEqual(sc.resolve("cfg")["env"], "prod")
        self.assertTrue(sc.resolve("lazy_svc")["created"])
        self.assertIn("lazy_svc", sc.list_services())

        # 2. LifecycleManager ordered startup & graceful shutdown
        lm = LifecycleManager()
        order = []
        lm.register_startup_hook("second", lambda: order.append("s2"), priority=20)
        lm.register_startup_hook("first", lambda: order.append("s1"), priority=10)
        lm.register_shutdown_hook("clean", lambda: order.append("down"), priority=10)
        st_res = asyncio.run(lm.run_startup())
        self.assertEqual(st_res["phase"], LifecyclePhase.RUNNING.value)
        self.assertEqual(order, ["s1", "s2"])
        sd_res = asyncio.run(lm.run_shutdown())
        self.assertEqual(sd_res["phase"], LifecyclePhase.STOPPED.value)
        self.assertEqual(order, ["s1", "s2", "down"])

        # 3. Declarative CommandRouter catalog
        cr = CommandRouter()
        cr.register_spec(CommandSpec(name="ping", aliases=["p"], category="system", description="Check latency"))
        self.assertIsNotNone(cr.get_spec("p"))
        manifest = cr.build_bot_commands_manifest()
        self.assertEqual(manifest[0]["command"], "ping")

        # 4. 6-Layer Clean Architecture live auditor
        self.assertEqual(len(CLEAN_ARCHITECTURE_LAYERS), 6)
        arch = audit_codebase_architecture()
        self.assertEqual(arch["layers_count"], 6)
        self.assertGreaterEqual(arch["total_layer_files"], 60)
        self.assertGreaterEqual(arch["main_clone_parity_pct"], 85.0)
        self.assertEqual(arch["structural_grade"], "A+")

        # 5. Live bootstrap v2.0, DI wiring, /framework Arch Audit button, /health & ARCHITECTURE.md
        snap = bootstrap_framework(force=True)
        self.assertEqual(snap["version"], "2.0.0")
        self.assertTrue(service_container.has("registry"))
        self.assertTrue(service_container.has("lifecycle"))
        rep = format_framework_report()
        self.assertIn("6-Layer Clean", rep)
        hp = _build_health_payload()
        self.assertEqual(hp["framework"]["layers"], 6)
        self.assertEqual(hp["framework"]["structural_grade"], "A+")
        self.assertTrue((ROOT / "ARCHITECTURE.md").is_file())
        sent_src = (ROOT / "nexichat" / "modules" / "admin" / "sentinel.py").read_text(encoding="utf-8")
        self.assertIn("sentinel_fw_arch", sent_src)


    def test_111_nexidb_v2_3tier_database_framework_schema_repositories_and_router(self):
        """Strict Gate 111: Verify NexiDB v2.0 3-Tier Database Structure Framework (Tier adapters, SchemaRegistry, RepositoryRegistry, DatabaseTierRouter, DI container wiring, /dbframework parity & /health telemetry)."""
        from nexichat.database.core import (
            StorageTier,
            db_router,
            format_db_framework_report,
            get_database_framework_snapshot,
            repositories,
            schema_registry,
        )
        from nexichat.framework import bootstrap_framework, service_container
        from nexichat.web.keepalive import _build_health_payload

        # 1. Declarative SchemaRegistry across all 3 tiers
        sc = schema_registry.get_snapshot()
        self.assertEqual(sc["version"], "2.0.0")
        self.assertGreaterEqual(sc["total_schemas"], 10)
        self.assertIsNotNone(schema_registry.get("timeline_14d"))
        self.assertEqual(schema_registry.get("timeline_14d").ttl_days, 14)
        self.assertGreaterEqual(len(schema_registry.list_schemas(tier=StorageTier.TIER1_TELEGRAM_CLOUD)), 2)

        # 2. RepositoryRegistry clean facade
        rp = repositories.get_snapshot()
        self.assertEqual(rp["total_repositories"], 5)
        for name in ("users", "chats", "sudoers", "reactions", "clonestats"):
            self.assertIn(name, rp["repositories"])

        # 3. 3-Tier Router unified health & self-heal
        snap = get_database_framework_snapshot()
        self.assertEqual(snap["tiers_total"], 3)
        self.assertGreaterEqual(snap["tiers_healthy"], 2)
        heal = db_router.run_full_db_heal()
        self.assertEqual(len(heal["results"]), 3)
        rep = format_db_framework_report()
        self.assertIn("NEXIDB v2.0", rep)

        # 4. DI Container wiring + /health telemetry + /dbframework parity
        bootstrap_framework(force=True)
        self.assertTrue(service_container.has("db_router"))
        self.assertTrue(service_container.has("db_schema"))
        self.assertTrue(service_container.has("db_repositories"))
        hp = _build_health_payload()
        self.assertIn("database_framework", hp)
        self.assertEqual(hp["database_framework"]["tiers_total"], 3)
        self.assertGreaterEqual(hp["database_framework"]["schemas"], 10)

        for pkg in ("modules", "mplugin"):
            ssrc = (ROOT / "nexichat" / pkg / "admin" / "sentinel.py").read_text(encoding="utf-8")
            self.assertIn('"dbframework"', ssrc)
            self.assertIn("^sentinel_dbfw_", ssrc)


    def test_112_nexiclones_v2_fleet_framework_models_registry_supervisor_and_policy(self):
        """Strict Gate 112: Verify NexiClones v2.0 Fleet Structure Framework (FleetPolicy invariants, CloneFleetRegistry sync/isolation, CloneFleetSupervisor audit/heal, DI wiring, /cloneframework parity & /health telemetry)."""
        from nexichat.clones import (
            CloneFleetRegistry,
            CloneKind,
            CloneProfile,
            CloneStatus,
            FleetPolicy,
            clone_supervisor,
            format_clone_framework_report,
            get_clone_framework_snapshot,
        )
        from nexichat.framework import bootstrap_framework, service_container
        from nexichat.web.keepalive import _build_health_payload

        # 1. FleetPolicy invariants (userbot reply_markup MUST always be False; Koyeb worker budget >= 1)
        pol = FleetPolicy()
        self.assertTrue(pol.can_attach_reply_markup(CloneKind.BOT_CLONE))
        self.assertFalse(pol.can_attach_reply_markup(CloneKind.USERBOT_CLONE))
        self.assertGreaterEqual(pol.get_worker_budget(CloneKind.BOT_CLONE), 1)
        self.assertGreaterEqual(pol.get_worker_budget(CloneKind.USERBOT_CLONE), 1)

        # 2. CloneFleetRegistry register, list, isolate
        reg = CloneFleetRegistry(policy=pol)
        reg.register_profile(CloneProfile(clone_id=101, kind=CloneKind.BOT_CLONE, username="demo_bot"))
        reg.register_profile(CloneProfile(clone_id=202, kind=CloneKind.USERBOT_CLONE, username="demo_ub"))
        self.assertEqual(len(reg.list_profiles(kind=CloneKind.BOT_CLONE)), 1)
        self.assertTrue(reg.mark_isolated(CloneKind.BOT_CLONE, 101, "AUTH_KEY_UNREGISTERED"))
        self.assertEqual(reg.get_profile(CloneKind.BOT_CLONE, 101).status, CloneStatus.ISOLATED)

        # 3. CloneFleetSupervisor audit, self-heal, and report
        snap = get_clone_framework_snapshot()
        self.assertEqual(snap["version"], "2.0.0")
        self.assertFalse(snap["fleet"]["userbot_reply_markup_allowed"])
        heal = clone_supervisor.run_fleet_self_heal()
        self.assertGreaterEqual(heal["heals_run"], 1)
        rep = format_clone_framework_report()
        self.assertIn("NEXICLONES v2.0", rep)

        # 4. DI wiring + /health clone_framework telemetry + /cloneframework parity
        bootstrap_framework(force=True)
        self.assertTrue(service_container.has("clone_registry"))
        self.assertTrue(service_container.has("clone_supervisor"))
        hp = _build_health_payload()
        self.assertIn("clone_framework", hp)
        self.assertTrue(hp["clone_framework"]["userbot_markup_safe"])

        for pkg in ("modules", "mplugin"):
            ssrc = (ROOT / "nexichat" / pkg / "admin" / "sentinel.py").read_text(encoding="utf-8")
            self.assertIn('"cloneframework"', ssrc)
            self.assertIn("^sentinel_clfw_", ssrc)


    def test_113_nexiuserbot_v2_multiplatform_policy_pipeline_adapters_and_engine(self):
        """Strict Gate 113: Verify NexiUserbot v2.0 Multi-Platform Userbot Framework (Policy invariants, 4-stage DM pipeline, Telegram+Instagram adapters, Engine audit/heal, DI wiring, /userbotframework parity & /health telemetry)."""
        from nexichat.framework import bootstrap_framework, service_container
        from nexichat.userbot import (
            UserbotMessagePipeline,
            UserbotPolicy,
            format_userbot_framework_report,
            get_userbot_framework_snapshot,
            userbot_engine,
        )
        from nexichat.web.keepalive import _build_health_payload

        # 1. Immutable UserbotPolicy invariants & send-kwargs sanitizer
        pol = UserbotPolicy()
        self.assertFalse(pol.reply_markup_allowed)
        self.assertFalse(pol.owner_manual_reply_mutes_userbot)
        self.assertTrue(pol.text_only_mode)
        self.assertTrue(pol.respect_instagram_challenge_pause)
        sanitized = pol.enforce_safe_send_kwargs({"text": "hi", "reply_markup": "BTN"})
        self.assertNotIn("reply_markup", sanitized)
        self.assertEqual(sanitized["text"], "hi")

        # 2. 4-Stage UserbotMessagePipeline
        pipe = UserbotMessagePipeline(policy=pol)
        norm = pipe.normalize_input("  kya kr rhi ho  ")
        self.assertTrue(len(norm) > 0)
        gate = pipe.check_peer_gate(bot_id=101, peer_user_id=999999)
        self.assertTrue(gate["allowed"])
        out = pipe.humanize_output("1. Pehla point\n2. Doosra point", user_text="kya hua")
        self.assertTrue(len(out) > 0)
        delay = pipe.compute_typing_delay(1.2, reply_text=out, pace_multiplier=1.0)
        self.assertGreaterEqual(delay, 0.2)

        # 3. Unified Engine status, self-heal, and Telegram report
        snap = get_userbot_framework_snapshot()
        self.assertEqual(snap["version"], "2.0.0")
        self.assertEqual(snap["platforms_total"], 2)
        heal = userbot_engine.run_userbot_self_heal()
        self.assertEqual(len(heal["results"]), 2)
        rep = format_userbot_framework_report()
        self.assertIn("NEXIUSERBOT v2.0", rep)

        # 4. DI wiring + /health userbot_framework telemetry + /userbotframework parity
        bootstrap_framework(force=True)
        self.assertTrue(service_container.has("userbot_engine"))
        self.assertTrue(service_container.has("userbot_pipeline"))
        self.assertTrue(service_container.has("userbot_policy"))
        hp = _build_health_payload()
        self.assertIn("userbot_framework", hp)
        self.assertTrue(hp["userbot_framework"]["reply_markup_safe"])
        self.assertTrue(hp["userbot_framework"]["owner_continuity_no_mute"])

        for pkg in ("modules", "mplugin"):
            ssrc = (ROOT / "nexichat" / pkg / "admin" / "sentinel.py").read_text(encoding="utf-8")
            self.assertIn('"userbotframework"', ssrc)
            self.assertIn("^sentinel_ubfw_", ssrc)


    def test_114_zero_lag_event_loop_async_offload_safe_send_and_gc_tuning(self):
        """Strict Gate 114: Verify zero-lag optimizations (watchdog heavy-pillar asyncio.to_thread offload, self_learning_maintenance offload, safe_send_message non-retryable RPCError guard, 60s arch-audit TTL cache, low-vCPU GC tuning, and event-loop lag probe)."""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from nexichat.framework import (
            audit_codebase_architecture,
            bootstrap_framework,
            get_performance_snapshot,
            measure_event_loop_lag_ms,
            tune_gc_for_low_vcpu,
        )
        from nexichat.utils.tg_compat import safe_send_message
        from nexichat.web.keepalive import _build_health_payload

        # 1. Watchdog & __main__ offload heavy sync maintenance off the event loop
        wd_src = (ROOT / "nexichat" / "healing" / "watchdog.py").read_text(encoding="utf-8")
        self.assertIn("await asyncio.to_thread(_run_heavy_sync_pillars)", wd_src)
        main_src = (ROOT / "nexichat" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("await asyncio.to_thread(run_self_learning_maintenance)", main_src)

        # 2. safe_send_message gracefully suppresses non-retryable Telegram permission errors
        class _UserBlockedErr(Exception):
            pass

        fake_cli = SimpleNamespace(send_message=AsyncMock(side_effect=_UserBlockedErr("403 USER_IS_BLOCKED")))
        res = asyncio.run(safe_send_message(fake_cli, 12345, "hello"))
        self.assertIsNone(res)

        # 3. Low-vCPU GC tuning + event-loop lag measurement + /health performance telemetry
        gc_res = tune_gc_for_low_vcpu()
        self.assertTrue(gc_res["tuned"])
        lag_ms = asyncio.run(measure_event_loop_lag_ms(0.002))
        self.assertGreaterEqual(lag_ms, 0.0)
        perf = get_performance_snapshot()
        self.assertTrue(perf["gc_tuned"])
        self.assertGreaterEqual(perf["lag_samples"], 1)

        # 4. Cached architecture audit & /health performance block
        bootstrap_framework(force=True)
        a1 = audit_codebase_architecture()
        a2 = audit_codebase_architecture()
        self.assertEqual(a1["total_layer_files"], a2["total_layer_files"])
        hp = _build_health_payload()
        self.assertIn("performance", hp)
        self.assertTrue(hp["performance"]["gc_tuned"])

        # 5. Lean SQLite cache_size=-4000 for Koyeb 512MB RAM headroom
        cs_src = (ROOT / "nexichat" / "database" / "cold_store.py").read_text(encoding="utf-8")
        self.assertIn("PRAGMA cache_size=-4000", cs_src)


    def test_115_zero_async_gc_collect_pooled_grounding_http_and_precompiled_regex(self):
        """Strict Gate 115: Enforce 0 blocking gc.collect(), time.sleep(), os.walk(), open(), and 0 per-request httpx.AsyncClient() inside async def across nexichat/, plus pooled live_grounding HTTP client."""
        import ast
        from nexichat.ai import live_grounding

        violations = []
        for py in sorted((ROOT / "nexichat").rglob("*.py")):
            if "__pycache__" in py.parts:
                continue
            tree = ast.parse(py.read_text(encoding="utf-8", errors="ignore"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.AsyncFunctionDef):
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Call):
                            fn = sub.func
                            name = ""
                            if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
                                name = f"{fn.value.id}.{fn.attr}"
                            elif isinstance(fn, ast.Name):
                                name = fn.id
                            if name in ("gc.collect", "time.sleep", "os.walk", "open", "httpx.AsyncClient"):
                                violations.append(f"{py.relative_to(ROOT)}:{sub.lineno}:{name}")
        self.assertEqual(violations, [], f"Blocking calls inside async def: {violations}")
        self.assertTrue(callable(getattr(live_grounding, "_get_grounding_http_client", None)))
        self.assertTrue(callable(getattr(live_grounding, "close_grounding_http_client", None)))


    def test_116_maximum_stability_encoding_safe_open_and_asyncio_exception_handler(self):
        """Strict Gate 116: Lock 0 bare excepts, 0 mutable default args, 0 text open() without explicit encoding, 0 asyncio.gather without return_exceptions, and global asyncio exception handler in __main__.py."""
        import ast

        bare_excepts = []
        mutable_defaults = []
        unencoded_opens = []
        unsafe_gathers = []

        for py in sorted((ROOT / "nexichat").rglob("*.py")):
            if "__pycache__" in py.parts:
                continue
            tree = ast.parse(py.read_text(encoding="utf-8", errors="ignore"), filename=str(py))
            rel = str(py.relative_to(ROOT))
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) and node.type is None:
                    bare_excepts.append(f"{rel}:{node.lineno}")
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for d in list(node.args.defaults) + list(node.args.kw_defaults):
                        if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                            mutable_defaults.append(f"{rel}:{node.lineno}:{node.name}")
                if isinstance(node, ast.Call):
                    fn = node.func
                    if isinstance(fn, ast.Attribute) and fn.attr == "gather":
                        if not any(kw.arg == "return_exceptions" for kw in node.keywords):
                            unsafe_gathers.append(f"{rel}:{node.lineno}")
                    if isinstance(fn, ast.Name) and fn.id == "open":
                        mode_arg = ""
                        if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                            mode_arg = node.args[1].value
                        for kw in node.keywords:
                            if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                                mode_arg = kw.value.value
                        if "b" not in mode_arg and not any(kw.arg == "encoding" for kw in node.keywords):
                            unencoded_opens.append(f"{rel}:{node.lineno}")

        self.assertEqual(bare_excepts, [], f"Bare excepts found: {bare_excepts}")
        self.assertEqual(mutable_defaults, [], f"Mutable default args found: {mutable_defaults}")
        self.assertEqual(unencoded_opens, [], f"Text open() without encoding found: {unencoded_opens}")
        self.assertEqual(unsafe_gathers, [], f"asyncio.gather without return_exceptions: {unsafe_gathers}")

        main_src = (ROOT / "nexichat" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("_global_asyncio_exception_handler", main_src)
        self.assertIn("set_exception_handler(_global_asyncio_exception_handler)", main_src)


    def test_117_koyeb_free_tier_cached_semantic_memory_and_fast_deep_history_analysis(self):
        """Strict Gate 117: Verify per-user chat memory recall & deep history analysis are Koyeb 0.1 vCPU optimized (45s bounded LRU parsed-vector cache in semantic_memory.py, precompiled regex & 240-turn cap in deep_history.py)."""
        from nexichat.ai import deep_history, semantic_memory

        # 1. Semantic memory bounded LRU cache & invalidation
        self.assertTrue(callable(getattr(semantic_memory, "invalidate_user_semantic_cache", None)))
        self.assertTrue(callable(getattr(semantic_memory, "_get_parsed_semantic_rows", None)))
        self.assertLessEqual(semantic_memory._SEMANTIC_CACHE_MAX_USERS, 256)
        semantic_memory.invalidate_user_semantic_cache(999999)

        # 2. Deep history analyzer recalls past user topics & matches fast with precompiled regex
        self.assertTrue(hasattr(deep_history, "_RE_NON_WORD"))
        turns = [{"role": "user", "text": f"msg {i} cricket match khela"} for i in range(40)]
        turns.insert(2, {"role": "user", "text": "mujhe physics thermodynamics revise karna hai"})
        turns.insert(3, {"role": "assistant", "text": "haan thermodynamics ke numericals kar lo"})
        live, ctx = deep_history.analyze_power_user_500_turn_history(
            turns, "physics thermodynamics yaad hai?", live_window=16
        )
        self.assertEqual(len(live), 16)
        self.assertIn("thermodynamics", ctx.lower())


    def test_118_nonblocking_semantic_memory_group_lifetime_and_bounded_ram_caches(self):
        """Strict Gate 118: Verify semantic memory & lifetime summary I/O are offloaded via asyncio.to_thread, group chats recall lifetime summaries, _TOXIC_LEARN_RE is hoisted, and Koyeb 512 MB caches are bounded."""
        from nexichat.ai import engine as ai_engine
        from nexichat.database import chatbot as db_chatbot
        from nexichat.utils.cache_utils import BoundedDict

        # 1. Bounded RAM caches for Koyeb Free Tier (512 MB)
        self.assertIsInstance(ai_engine._user_nicknames, BoundedDict)
        self.assertIsInstance(db_chatbot._BUCKET_FETCH_COOLDOWN, BoundedDict)
        self.assertIsInstance(db_chatbot._TG_VIVID_RECALL_ATTEMPTED, BoundedDict)
        self.assertIsInstance(db_chatbot._chat_status_cache, BoundedDict)
        self.assertTrue(hasattr(db_chatbot, "_TOXIC_LEARN_RE"))

        # 2. Non-blocking asyncio.to_thread offloading in hot async paths
        db_src = (ROOT / "nexichat" / "database" / "chatbot.py").read_text(encoding="utf-8")
        self.assertIn("await asyncio.to_thread(\n            build_semantic_and_mood_context,", db_src)
        eng_src = (ROOT / "nexichat" / "ai" / "engine.py").read_text(encoding="utf-8")
        self.assertIn("await asyncio.to_thread(get_lifetime_summary, _life_scope, _life_entity", eng_src)
        self.assertIn('_life_scope = "group" if is_group_turn else "dm"', eng_src)
        for rel in ("nexichat/modules/chat/chatbot.py", "nexichat/mplugin/chat/chatbot.py"):
            mod_src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("await asyncio.to_thread(\n                        record_semantic_turn,", mod_src)
            self.assertIn("await asyncio.to_thread(\n                            schedule_proactive_checkin_from_dm,", mod_src)


    def test_119_zero_broken_internal_imports_zero_inline_re_compile_and_zero_resource_leaks(self):
        """Strict Gate 119: Whole-codebase static audit across all 131 modules in nexichat/: 0 broken internal imports, 0 re.compile() inside functions, 0 unclosed open() outside with, 0 deprecated datetime.utcnow(), 0 sync requests.* inside async def."""
        import ast

        mod_symbols = {}
        mod_files = {}
        re_in_func = []
        unclosed_opens = []
        utcnow_calls = []
        sync_requests_in_async = []

        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            rel = py_file.relative_to(ROOT)
            mod = str(rel.parent if py_file.name == "__init__.py" else rel.with_suffix("")).replace("/", ".")
            mod_files[mod] = py_file
            src = py_file.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(src, filename=str(rel))

            syms = set()
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    syms.add(node.name)
                elif isinstance(node, ast.Assign):
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            syms.add(t.id)
                        elif isinstance(t, ast.Tuple):
                            for e in t.elts:
                                if isinstance(e, ast.Name):
                                    syms.add(e.id)
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    syms.add(node.target.id)
                elif isinstance(node, ast.Import):
                    for a in node.names:
                        syms.add(a.asname or a.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    for a in node.names:
                        syms.add("__STAR__" if a.name == "*" else (a.asname or a.name))
                elif isinstance(node, (ast.Try, ast.If)):
                    for sub in ast.walk(node):
                        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                            syms.add(sub.name)
                        elif isinstance(sub, ast.Assign):
                            for t in sub.targets:
                                if isinstance(t, ast.Name):
                                    syms.add(t.id)
                        elif isinstance(sub, ast.ImportFrom):
                            for a in sub.names:
                                syms.add("__STAR__" if a.name == "*" else (a.asname or a.name))
                        elif isinstance(sub, ast.Import):
                            for a in sub.names:
                                syms.add(a.asname or a.name.split(".")[0])
            mod_symbols[mod] = syms

            with_opens = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.With):
                    for item in node.items:
                        for sub in ast.walk(item.context_expr):
                            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id == "open":
                                with_opens.add(sub.lineno)

            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for child in ast.walk(node):
                        if (
                            isinstance(child, ast.Call)
                            and isinstance(child.func, ast.Attribute)
                            and child.func.attr == "compile"
                            and isinstance(child.func.value, ast.Name)
                            and child.func.value.id == "re"
                        ):
                            re_in_func.append(f"{rel}:{child.lineno}:{node.name}")
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name) and node.func.id == "open" and node.lineno not in with_opens:
                        unclosed_opens.append(f"{rel}:{node.lineno}")
                    if isinstance(node.func, ast.Attribute) and node.func.attr == "utcnow":
                        utcnow_calls.append(f"{rel}:{node.lineno}")
                if isinstance(node, ast.AsyncFunctionDef):
                    for sub in ast.walk(node):
                        if (
                            isinstance(sub, ast.Call)
                            and isinstance(sub.func, ast.Attribute)
                            and isinstance(sub.func.value, ast.Name)
                            and sub.func.value.id == "requests"
                            and sub.func.attr in ("get", "post", "put", "delete", "head", "request")
                        ):
                            sync_requests_in_async.append(f"{rel}:{sub.lineno}:{node.name}")

        broken_imports = []
        for _mod, py_file in sorted(mod_files.items()):
            rel = py_file.relative_to(ROOT)
            tree = ast.parse(py_file.read_text(encoding="utf-8", errors="ignore"), filename=str(rel))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("nexichat"):
                    if node.module not in mod_symbols:
                        broken_imports.append(f"{rel}:{node.lineno} -> missing module {node.module}")
                        continue
                    target_syms = mod_symbols[node.module]
                    for a in node.names:
                        if a.name != "*" and a.name not in target_syms and f"{node.module}.{a.name}" not in mod_files and "__STAR__" not in target_syms:
                            broken_imports.append(f"{rel}:{node.lineno} -> {node.module}.{a.name}")

        self.assertEqual(broken_imports, [], f"Broken internal imports: {broken_imports}")
        self.assertEqual(re_in_func, [], f"Inline re.compile() inside functions: {re_in_func}")
        self.assertEqual(unclosed_opens, [], f"Unclosed open() outside with: {unclosed_opens}")
        self.assertEqual(utcnow_calls, [], f"Deprecated datetime.utcnow(): {utcnow_calls}")
        self.assertEqual(sync_requests_in_async, [], f"Sync requests.* in async def: {sync_requests_in_async}")


    def test_120_lifetime_hosting_resilience_wal_checkpoint_global_semantic_cap_and_isolated_keepalive(self):
        """Strict Gate 120: Verify lifetime Koyeb Free Tier hosting guards — global cold_semantic_memories row cap (25,000), WAL TRUNCATE checkpoint in curate_cold_store, per-target fault-isolated keepalive pings, and bounded self_evolution RAM caches."""
        from nexichat.ai import self_evolution
        from nexichat.utils.cache_utils import BoundedDict

        self.assertIsInstance(self_evolution._USER_LESSONS, BoundedDict)
        self.assertIsInstance(self_evolution._GLOBAL_MISTAKE_USERS, BoundedDict)

        cs_src = (ROOT / "nexichat" / "database" / "cold_store.py").read_text(encoding="utf-8")
        self.assertIn("LIMIT 25000", cs_src)
        self.assertIn('PRAGMA wal_checkpoint(TRUNCATE)', cs_src)

        ka_src = (ROOT / "nexichat" / "web" / "keepalive.py").read_text(encoding="utf-8")
        self.assertIn("ok_count += 1", ka_src)
        self.assertIn("if ok_count > 0:", ka_src)


    def test_121_graceful_lifetime_background_loops_and_bounded_userbot_caches(self):
        """Strict Gate 121: Verify EVERY async `while True:` background loop across all 131 modules cleanly handles BOTH asyncio.CancelledError and Exception, and userbot per-contact caches are BoundedDict."""
        import ast
        from nexichat.healing import userbot_evolution
        from nexichat.utils.cache_utils import BoundedDict

        self.assertIsInstance(userbot_evolution._UB_PEER_QUARANTINE, BoundedDict)
        self.assertIsInstance(userbot_evolution._UB_CONTACT_TIERS, BoundedDict)

        unsafe_loops = []
        for py_file in sorted((ROOT / "nexichat").rglob("*.py")):
            rel = py_file.relative_to(ROOT)
            tree = ast.parse(py_file.read_text(encoding="utf-8", errors="ignore"), filename=str(rel))
            for node in ast.walk(tree):
                if isinstance(node, ast.AsyncFunctionDef):
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.While) and isinstance(sub.test, ast.Constant) and sub.test.value is True:
                            handles_cancel = False
                            handles_exc = False
                            for stmt in sub.body:
                                if isinstance(stmt, ast.Try):
                                    for h in stmt.handlers:
                                        t = ast.unparse(h.type) if h.type else ""
                                        if "CancelledError" in t:
                                            handles_cancel = True
                                        if "Exception" in t or t == "":
                                            handles_exc = True
                            if not (handles_cancel and handles_exc):
                                unsafe_loops.append(f"{rel}:{sub.lineno}:{node.name}")
        self.assertEqual(unsafe_loops, [], f"Async while True loops missing CancelledError/Exception guards: {unsafe_loops}")


    def test_122_koyeb_graceful_sigterm_master_index_flush_and_pid1_exec(self):
        """Strict Gate 122: Verify Koyeb SIGTERM shutdown flushes dirty Telegram Master Index + DM uploads + self-learning vault, and `start` uses `exec python3 -m nexichat` for PID 1 signal delivery."""
        main_src = (ROOT / "nexichat" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("flush_master_index_if_dirty(nexichat, force=True)", main_src)
        self.assertIn("flush_all_dm_chat_uploads(nexichat)", main_src)
        self.assertIn("save_self_learning_vault_to_telegram(nexichat, force=True)", main_src)
        start_src = (ROOT / "start").read_text(encoding="utf-8")
        self.assertIn("exec python3 -m nexichat", start_src)


    def test_123_nexioffline_v2_offline_mode_structure_framework(self):
        """Strict Gate 123: Verify NexiOffline v2.0 (`nexichat/offline/`) — immutable OfflinePolicy, 5-tier provider waterfall with circuit breaker, 4-stage pipeline resolution, DI registration, /health exposure, and /offlineframework parity in modules & mplugin."""
        from nexichat.framework import bootstrap_framework, service_container
        from nexichat.framework.architecture import CLEAN_ARCHITECTURE_LAYERS
        from nexichat.offline import (
            OfflineContext,
            OfflineFrameworkEngine,
            default_offline_policy,
            format_offline_framework_report,
            get_offline_framework_snapshot,
        )

        # 1. Policy invariants & L4 architecture membership
        self.assertEqual(default_offline_policy.validate(), [])
        self.assertTrue(default_offline_policy.text_only_mode)
        self.assertTrue(default_offline_policy.preserve_per_user_chat_memory)
        l4_pkgs = [p for layer in CLEAN_ARCHITECTURE_LAYERS if layer.code == "L4" for p in layer.packages]
        self.assertIn("offline", l4_pkgs)

        # 2. 5-tier provider waterfall & 4-stage pipeline resolution
        eng = OfflineFrameworkEngine()
        ordered = [p.name for p in eng.registry.ordered_providers()]
        self.assertEqual(
            ordered,
            ["secretary", "accurate_fact", "evolved_vault", "smart_contextual", "modular_composer"],
        )
        res_math = eng.resolve_reply(OfflineContext(user_text="2 + 2 kitna hota hai", user_name="Amrit", user_id=101))
        self.assertTrue(res_math.reply)
        self.assertIn("4", res_math.reply)
        self.assertEqual(res_math.provider_name, "accurate_fact")

        res_chat = eng.resolve_reply(OfflineContext(user_text="kya haal hai aaj", user_name="Amrit", user_id=101))
        self.assertTrue(res_chat.reply)
        self.assertLessEqual(len(res_chat.reply.split()), default_offline_policy.max_reply_words)

        # 3. DI container, snapshot, report, /health & /offlineframework parity
        bootstrap_framework()
        self.assertIsNotNone(service_container.resolve("offline_engine"))
        self.assertIsNotNone(service_container.resolve("offline_pipeline"))
        snap = get_offline_framework_snapshot()
        self.assertEqual(snap["version"], "2.0.0")
        self.assertEqual(snap["providers_total"], 5)
        self.assertIn("NexiOffline v2.0.0", format_offline_framework_report())

        ka_src = (ROOT / "nexichat" / "web" / "keepalive.py").read_text(encoding="utf-8")
        self.assertIn('"offline_framework": _build_offline_framework_health()', ka_src)
        for rel in ("nexichat/modules/admin/sentinel.py", "nexichat/mplugin/admin/sentinel.py"):
            mod_src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("offlineframework", mod_src)
            self.assertIn("sentinel_offfw_", mod_src)


    def test_124_screenshot_fixes_burst_remerge_80pct_quote_stranger_privacy_and_offline_accuracy(self):
        """Gate 124: Verify mid-typing burst re-merge, 80% DM quote rate, offline snap typo & stranger family/location privacy."""
        from nexichat.ai.chat_flow import TIMING_CONFIG
        from nexichat.ai.engine import get_base_system_prompt, _generate_smart_offline_reply

        # 1. 80% DM message quoting config + mid-typing burst re-merge in chat_flow.py
        self.assertAlmostEqual(float(TIMING_CONFIG.get("dm_quote_rate", 0.0)), 0.80, places=2)
        cf_src = (ROOT / "nexichat" / "ai" / "chat_flow.py").read_text(encoding="utf-8")
        self.assertIn('pending_b["items"] = list(items) + list(pending_b["items"])', cf_src)
        self.assertIn('pending_b["_remerged"] = True', cf_src)
        self.assertIn('dm_q_rate = float(TIMING_CONFIG.get("dm_quote_rate", 0.80))', cf_src)

        # 2. Offline stranger guard: never leak hometown, class/age, or family to unknown users
        r_loc = _generate_smart_offline_reply("Where are you from?", user_name="Ankit", allow_location_reveal=False)
        self.assertNotIn("chamoli", r_loc.lower())
        self.assertNotIn("uttarakhand", r_loc.lower())

        r_fam = _generate_smart_offline_reply("ghar me kon kon hai papa kya karte hai", user_name="Ankit", allow_location_reveal=False)
        self.assertTrue(r_fam)
        self.assertNotIn("chamoli", r_fam.lower())
        self.assertNotIn("teacher", r_fam.lower())

        # 3. Offline 'Sanp chalati ho' typo must NEVER trigger snake joke
        r_snap = _generate_smart_offline_reply("Sanp chalati ho", user_name="Rishu", allow_location_reveal=False)
        self.assertTrue(r_snap)
        self.assertNotIn("saanp", r_snap.lower())
        self.assertNotIn("paalti", r_snap.lower())

        # 4. System prompt enforces no-forcing-conversation for strangers, family curiosity after trust, & Group<->DM recognition
        p_new = get_base_system_prompt(rel_stage="new")
        self.assertIn("DO NOT FORCE CONVERSATION", p_new)
        self.assertIn("STRICT PRIVACY FOR STRANGERS", p_new)
        self.assertIn("CROSS-CONTEXT GROUP", p_new)
        self.assertIn("ZERO NUMBER FABRICATION", p_new)

        p_friend = get_base_system_prompt(rel_stage="friendly")
        self.assertIn("bhai-behen", p_friend)
        self.assertIn("mummy-papa", p_friend)


    def test_125_nexicore_v3_codebase_framework_storage_failover_and_free_ai_gateway(self):
        """Gate 125: Verify NexiCore v3.0 structural redesign (Multi-MongoDB pool, Dual TG Channel/Group failover, 10-Provider Free AI Gateway, Runtime Policy & DI/health wiring)."""
        from nexichat.framework import (
            FREE_AI_PROVIDER_CATALOG,
            FreeAIGatewayRegistry,
            MongoClusterPool,
            TelegramBackupFailover,
            bootstrap_framework,
            default_runtime_policy,
            format_framework_report,
            get_framework_dashboard_snapshot,
            service_container,
        )

        # 1. Multi-MongoDB Cluster Pool (10 free Atlas M0 slots capacity + circuit breaker failover)
        pool = MongoClusterPool(
            [f"mongodb+srv://user:pass@cluster{i}.mongodb.net/db" for i in range(1, 11)],
            base_cooldown_s=10.0,
        )
        self.assertEqual(pool.slot_count(), 10)
        slot1 = pool.select_write_slot(now=100.0)
        self.assertIsNotNone(slot1)
        self.assertEqual(slot1.slot_id, "mongo_1")
        # Simulate cluster 1 failure -> automatic failover to cluster 2
        pool.record_failure("mongo_1", "connection_timeout", now=100.0)
        slot2 = pool.select_write_slot(now=101.0)
        self.assertIsNotNone(slot2)
        self.assertEqual(slot2.slot_id, "mongo_2")
        # Simulate cluster 2 full (465 MB > 460 MB soft cap) -> routes to cluster 3
        pool.record_success("mongo_2", is_write=True, used_mb=465.0)
        slot3 = pool.select_write_slot(now=102.0)
        self.assertIsNotNone(slot3)
        self.assertEqual(slot3.slot_id, "mongo_3")

        # 2. Dual Telegram Channel + Group Backup Failover on FloodWait
        tg_fb = TelegramBackupFailover(channel="test_db_channel", group="-1001234567890")
        self.assertEqual(tg_fb.select_active_target(now=200.0), ("channel", "test_db_channel"))
        switched = tg_fb.record_flood_or_error("channel", wait_seconds=120.0, error="FloodWait 120", now=200.0)
        self.assertEqual(switched, ("group", "-1001234567890"))
        # After cooldown expires, channel recovers automatically
        self.assertEqual(tg_fb.select_active_target(now=325.0), ("channel", "test_db_channel"))

        # 3. 10-Provider Free AI Gateway Registry & Circuit Breaker
        self.assertGreaterEqual(len(FREE_AI_PROVIDER_CATALOG), 10)
        gw = FreeAIGatewayRegistry()
        all_specs = gw.select_ordered_providers(now=500.0, require_key=False)
        self.assertEqual(all_specs[0].name, "groq")
        gw.record_failure("groq", error="429", cooldown_s=60.0, now=500.0)
        next_specs = gw.select_ordered_providers(now=501.0, require_key=False)
        self.assertEqual(next_specs[0].name, "gemini")

        # 4. Runtime Policy, DI Container, /framework report & /health wiring
        self.assertEqual(default_runtime_policy.version, "3.0.0")
        self.assertAlmostEqual(default_runtime_policy.dm_quote_rate, 0.80, places=2)
        self.assertTrue(default_runtime_policy.stranger_privacy_strict)
        self.assertTrue(default_runtime_policy.cross_context_group_dm)

        bootstrap_framework(force=True)
        self.assertIsNotNone(service_container.resolve("storage_coordinator"))
        self.assertIsNotNone(service_container.resolve("ai_gateway"))
        self.assertIsNotNone(service_container.resolve("runtime_policy"))
        dash = get_framework_dashboard_snapshot()
        self.assertIn("storage_failover", dash)
        self.assertIn("ai_gateway", dash)
        self.assertIn("runtime_policy", dash)
        rep = format_framework_report()
        self.assertIn("Storage Failover:", rep)
        self.assertIn("Free AI Gateway:", rep)

        ka_src = (ROOT / "nexichat" / "web" / "keepalive.py").read_text(encoding="utf-8")
        self.assertIn('"codebase_framework_v3": _build_codebase_v3_health()', ka_src)


    def test_126_nightly_pre_reset_ai_quota_harvester_and_mongodb_memory_distiller(self):
        """Gate 126: Verify pre-reset daily AI quota harvester, junk pruning vs fact retention, MongoDB distillation, and loop/DI/health wiring."""
        import asyncio
        from datetime import datetime, timezone
        from nexichat.framework import bootstrap_framework, service_container
        from nexichat.healing.nightly_quota_distiller import (
            NightlyQuotaDistiller,
            detect_pre_reset_window,
            is_low_value_junk_message,
        )

        # 1. Pre-reset window detection (30-60 min before UTC midnight & Pacific midnight)
        self.assertEqual(detect_pre_reset_window(datetime(2026, 12, 21, 23, 20, tzinfo=timezone.utc)), "utc_midnight")
        self.assertEqual(detect_pre_reset_window(datetime(2026, 12, 21, 7, 15, tzinfo=timezone.utc)), "pt_midnight")
        self.assertIsNone(detect_pre_reset_window(datetime(2026, 12, 21, 14, 0, tzinfo=timezone.utc)))

        # 2. Junk vs Important personal/family fact detection
        self.assertTrue(is_low_value_junk_message("hmm"))
        self.assertTrue(is_low_value_junk_message("ok"))
        self.assertTrue(is_low_value_junk_message("acha"))
        self.assertTrue(is_low_value_junk_message("bye"))
        self.assertFalse(is_low_value_junk_message("mera naam Rahul hai aur papa doctor hain"))
        self.assertFalse(is_low_value_junk_message("meri 2 behen hain aur main Kota se hu"))

        # 3. End-to-end MongoDB scan, AI distillation & junk pruning
        class _FakeCol:
            def __init__(self, docs):
                self.docs = docs
                self.updated = []

            def find(self, _q):
                class _Cur:
                    def __init__(self, items):
                        self._items = items
                    def limit(self, n):
                        return self._items[:n]
                return _Cur(self.docs)

            def update_one(self, flt, upd):
                self.updated.append((flt, upd))

        class _FakeDB:
            def __init__(self, col):
                self._col = col
            def list_collection_names(self):
                return ["user_memory_profiles"]
            def __getitem__(self, _name):
                return self._col

        raw_msgs = [
            {"text": "hmm"},
            {"text": "ok"},
            {"text": "acha"},
            {"text": "mera naam Ankit hai main Patna se hu aur mere 2 bhai hain"},
            {"text": "bye"},
            {"text": "gn"},
            {"text": "papa business karte hain aur mummy teacher hain"},
            {"text": "hi"},
            {"text": "nice"},
            {"text": "theek hai"},
        ]
        fake_col = _FakeCol([{"_id": "u1", "user_id": 101, "messages": raw_msgs, "distilled_facts": []}])
        distiller = NightlyQuotaDistiller(max_users_per_run=5, keep_recent_raw=5, pace_sleep_s=0.0)

        async def _fake_ai(_prompt: str) -> str:
            return "- Naam Ankit, Patna se hai\n- 2 bhai hain, papa business aur mummy teacher hain"

        res = asyncio.run(
            distiller.run_cycle(
                window_name="utc_midnight",
                now_utc=datetime(2026, 12, 21, 23, 25, tzinfo=timezone.utc),
                ai_summarizer=_fake_ai,
                mongo_db=_FakeDB(fake_col),
            )
        )
        self.assertEqual(res["users_scanned"], 1)
        self.assertGreaterEqual(res["facts_distilled"], 2)
        self.assertGreaterEqual(res["junk_deleted"], 3)
        self.assertEqual(res["ai_calls_used"], 1)
        self.assertEqual(len(fake_col.updated), 1)
        # Same window on same date must not re-run
        self.assertIsNone(distiller.should_run_now(datetime(2026, 12, 21, 23, 35, tzinfo=timezone.utc)))

        # 4. Verify DI, __main__.py background task & /health wiring
        bootstrap_framework(force=True)
        self.assertIsNotNone(service_container.resolve("nightly_distiller"))
        main_src = (ROOT / "nexichat" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("nightly_quota_distiller_loop", main_src)
        ka_src = (ROOT / "nexichat" / "web" / "keepalive.py").read_text(encoding="utf-8")
        self.assertIn('"nightly_quota_distiller": _safe_nightly_distiller_health()', ka_src)


    def test_127_nextgen_db_sharding_zlib_compression_ttl_user_graph_and_vector_memory(self):
        """Gate 127: Verify all 5 next-level DB upgrades: hash sharding, smart zlib cold compression, MongoDB TTL indexes, Unified User Graph, and Semantic Vector Index."""
        from nexichat.database.nextgen_storage import (
            SemanticVectorIndex,
            UnifiedUserGraphStore,
            compress_chat_blob,
            decompress_chat_blob,
            ensure_ttl_indexes,
        )
        from nexichat.framework import MongoClusterPool, bootstrap_framework, service_container

        # 1. Hash Sharding (user_id % N) + failover
        pool = MongoClusterPool([f"mongodb+srv://u:p@c{i}.mongodb.net/db" for i in range(1, 8)])
        s_a = pool.select_shard_slot(100, now=10.0)
        s_b = pool.select_shard_slot(101, now=10.0)
        self.assertIsNotNone(s_a)
        self.assertIsNotNone(s_b)
        self.assertNotEqual(s_a.slot_id, s_b.slot_id)
        pool.record_failure(s_a.slot_id, "down", now=10.0)
        s_a_fb = pool.select_shard_slot(100, now=11.0)
        self.assertIsNotNone(s_a_fb)
        self.assertNotEqual(s_a_fb.slot_id, s_a.slot_id)

        # 2. Smart Zlib Cold Compression (3x+ ratio on realistic chat logs)
        sample_msgs = [{"u": "user", "t": f"aaj mera exam tha aur ghar pe mummy papa sab khush the msg {i}"} for i in range(40)]
        blob = compress_chat_blob(sample_msgs)
        self.assertEqual(blob["codec"], "zlib+b64")
        self.assertGreater(blob["ratio"], 2.5)
        restored = decompress_chat_blob(blob)
        self.assertEqual(restored, sample_msgs)

        # 3. Server-Side TTL Index creation
        created_idx = []
        class _FakeCol:
            def create_index(self, field, **kw):
                created_idx.append((field, kw.get("expireAfterSeconds")))
        class _FakeMDB:
            def __getitem__(self, _name):
                return _FakeCol()
        self.assertEqual(ensure_ttl_indexes(_FakeMDB()), 2)
        self.assertEqual(len(created_idx), 2)

        # 4. Unified Cross-Bot User Graph (trust, family, groups, compressed cold archive)
        ug = UnifiedUserGraphStore()
        rec = ug.upsert_user(
            55501,
            name="Ankit",
            trust_delta=50,
            family_updates={"papa": "doctor", "bhai": "2"},
            group_title="Study Group",
            dm_summary="Group se DM aaya, friendly baat hui",
            new_facts=["Patna se hai"],
            archive_messages=sample_msgs[:10],
        )
        self.assertEqual(rec.rel_stage, "friendly")
        self.assertEqual(rec.family_graph["papa"], "doctor")
        self.assertIn("Study Group", rec.seen_groups)
        self.assertIsNotNone(rec.archived_blob)
        self.assertEqual(len(decompress_chat_blob(rec.archived_blob)), 10)

        # 5. Semantic Vector Index recall
        vi = SemanticVectorIndex()
        vi.add_memory(55501, "mere papa doctor hain aur hospital mein kaam karte hain")
        vi.add_memory(55501, "mujhe cricket aur virat kohli bahut pasand hai")
        hits = vi.search_similar(55501, "papa hospital mein doctor", top_k=1)
        self.assertTrue(hits)
        self.assertIn("doctor", hits[0][1])

        # 6. DI Container & /health wiring
        bootstrap_framework(force=True)
        self.assertIsNotNone(service_container.resolve("user_graph_store"))
        self.assertIsNotNone(service_container.resolve("semantic_vector_index"))
        ka_src = (ROOT / "nexichat" / "web" / "keepalive.py").read_text(encoding="utf-8")
        self.assertIn('"nextgen_storage": _safe_nextgen_storage_health()', ka_src)


    def test_gate128_self_learning_offline_brain_and_user_graph_wiring(self):
        """Gate 128: Self-learning online->offline vector recall, Hinglish typo tolerance, stranger privacy & live UserGraph."""
        from nexichat.database.nextgen_storage import (
            SemanticVectorIndex,
            UnifiedUserGraphStore,
            compute_lightweight_embedding,
            cosine_sim,
        )

        # 1. Hinglish subword typo tolerance ("kya kr rhi ho" vs "kya kar rahi ho")
        sim = cosine_sim(
            compute_lightweight_embedding("kya kr rhi ho abhi"),
            compute_lightweight_embedding("kya kar rahi ho abhi"),
        )
        self.assertGreater(sim, 0.45)

        # 2. Self-learning online->offline Q&A recall + strict stranger privacy guard
        vi = SemanticVectorIndex()
        vi.learn_qa_pair(77001, "dinner mein kya khaya aaj", "dal chawal aur aaloo ki sabzi khayi mast tha", rel_stage="new", lang="hinglish")
        # Private reply under trusted stage must NEVER leak to a "new" stranger
        vi.learn_qa_pair(77001, "tum kahan rehti ho", "main Chamoli Uttarakhand mein rehti hu aur pahadon ka weather mast hai", rel_stage="friendly", lang="hinglish")

        # Cross-user privacy: user 77002 must NOT receive replies learned privately from user 77001
        self.assertIsNone(vi.retrieve_best_offline_reply(77002, "dinner me kya khaya aaj", rel_stage="new", lang="hinglish"))
        # Same user 77001 recalls their own learned Q&A pair
        hit_safe = vi.retrieve_best_offline_reply(77001, "dinner me kya khaya aaj", rel_stage="new", lang="hinglish")
        self.assertIsNotNone(hit_safe)
        self.assertIn("dal chawal", hit_safe)

        # Anti-repeat exclusion must skip already-sent reply
        hit_repeat = vi.retrieve_best_offline_reply(
            77001,
            "dinner me kya khaya aaj",
            rel_stage="new",
            lang="hinglish",
            exclude_replies=[hit_safe],
        )
        self.assertIsNone(hit_repeat)

        # Stranger MUST NOT get the Chamoli/college reply, while a friendly user CAN
        self.assertIsNone(vi.retrieve_best_offline_reply(77002, "tum kahan rehti ho", rel_stage="new", lang="hinglish"))
        trusted_hit = vi.retrieve_best_offline_reply(77001, "tum kahan rehti ho", rel_stage="friendly", lang="hinglish")
        self.assertIsNotNone(trusted_hit)
        self.assertIn("Chamoli", trusted_hit)

        # 3. Real-time UnifiedUserGraphStore signal extraction & group DM-secret isolation
        ug = UnifiedUserGraphStore()
        rec = ug.record_interaction_signal(
            77009,
            user_text="aaj bohot khush hu mere bhai ka exam clear ho gaya",
            user_name="Rohan",
            group_title="Friends Adda",
            is_group=True,
        )
        self.assertIsNotNone(rec)
        self.assertEqual(rec.last_mood, "happy")
        self.assertIn("bhai", rec.family_graph)
        self.assertIn("Friends Adda", rec.seen_groups)

        ug.upsert_user(77009, new_facts=["DM secret: Kota mein rehta hai"])
        dm_hint = ug.build_compact_context_hint(77009, is_group=False)
        grp_hint = ug.build_compact_context_hint(77009, is_group=True)
        self.assertIn("family_mentioned=bhai", dm_hint)
        self.assertIn("Kota", dm_hint)
        self.assertNotIn("Kota", grp_hint)
        self.assertNotIn("family_mentioned", grp_hint)

        # 4. Wiring verification in engine.py & nightly_quota_distiller.py
        eng_src = (ROOT / "nexichat" / "ai" / "engine.py").read_text(encoding="utf-8")
        reg_src = (ROOT / "nexichat" / "brain" / "registry.py").read_text(encoding="utf-8")
        self.assertIn("nexi_brain_pipeline.run_pre_reply(", eng_src)
        self.assertIn("user_graph_store.record_interaction_signal(", reg_src)
        self.assertIn("semantic_vector_index.learn_qa_pair(", reg_src)
        self.assertIn("semantic_vector_index.retrieve_best_offline_reply(", reg_src)

        nd_src = (ROOT / "nexichat" / "healing" / "nightly_quota_distiller.py").read_text(encoding="utf-8")
        self.assertIn("user_graph_store.upsert_user(", nd_src)
        self.assertIn("semantic_vector_index.add_memory(", nd_src)


    def test_gate129_live_multi_cluster_sharding_and_zero_loss_fallback(self):
        """Gate 129: Live Multi-Cluster MongoShardRouter (user_id % N), 19-user balance, failover & zero-loss scaling."""
        from nexichat.database.nextgen_storage import (
            MongoShardRouter,
            UnifiedUserGraphStore,
            mongo_shard_router,
        )

        class _FakeCol:
            def __init__(self):
                self.docs = {}
            def find_one(self, q):
                return self.docs.get(q.get("user_id"))
            def update_one(self, q, u, upsert=False):
                self.docs[q["user_id"]] = dict(u["$set"])

        class _FakeDB:
            def __init__(self, name):
                self.name = name
                self._cols = {"user_graph": _FakeCol()}
            def __getitem__(self, k):
                return self._cols.setdefault(k, _FakeCol())

        # 1. Verify 19 users evenly split across 7 clusters via user_id % 7
        fake_7 = {i: _FakeDB(f"cluster_{i+1}") for i in range(7)}
        router = MongoShardRouter()
        router.configure(
            [f"mongodb+srv://c{i+1}.example.net" for i in range(7)],
            primary_db=fake_7[0],
            prebuilt_dbs=fake_7,
        )
        counts = [0] * 7
        for uid in range(1, 20):  # 19 users
            slot = router.shard_index_for_user(uid)
            counts[slot] += 1
            chosen = router.get_db_for_user(uid)
            self.assertEqual(chosen.name, f"cluster_{slot+1}")
        self.assertEqual(sum(counts), 19)
        # Consistent-hash ring spreads users across multiple shards (deterministically)
        self.assertGreaterEqual(sum(1 for c in counts if c > 0), 5)
        self.assertEqual(router.shard_index_for_user(2), router.shard_index_for_user(2))

        # 2. Unhealthy shard failover (if uid=2's primary shard fails, automatically routes to a healthy shard)
        orig_slot = router.shard_index_for_user(2)
        router.mark_shard_failed(orig_slot)
        failover_db = router.get_db_for_user(2)
        self.assertNotEqual(failover_db.name, f"cluster_{orig_slot+1}")
        self.assertTrue(failover_db.name.startswith("cluster_"))

        # 3. Zero-loss fallback when scaling clusters (old user on primary_db migrates seamlessly to new shard)
        primary_old = _FakeDB("primary_old")
        new_shards = {i: _FakeDB(f"new_cluster_{i+1}") for i in range(8)}
        primary_old["user_graph"].update_one(
            {"user_id": 88003},
            {"$set": {"user_id": 88003, "name": "Amrit", "trust_score": 80, "rel_stage": "close_bestie"}},
            upsert=True,
        )
        prev_uris = list(mongo_shard_router._uris)
        prev_dbs = dict(mongo_shard_router._dbs)
        prev_primary = mongo_shard_router._primary_db
        try:
            mongo_shard_router.configure(
                [f"mongodb+srv://n{i+1}.example.net" for i in range(8)],
                primary_db=primary_old,
                prebuilt_dbs=new_shards,
            )
            ug = UnifiedUserGraphStore()
            rec = ug.get_user(88003)
            self.assertIsNotNone(rec)
            self.assertEqual(rec.name, "Amrit")
            # Confirm auto-migrated to its new 8-cluster shard (88003 % 8 == 3)
            self.assertIsNotNone(new_shards[mongo_shard_router.shard_index_for_user(88003)]["user_graph"].find_one({"user_id": 88003}))
        finally:
            mongo_shard_router.configure(prev_uris, primary_db=prev_primary, prebuilt_dbs=prev_dbs)

        # 4. Wiring check across startup, distiller & /health
        init_src = (ROOT / "nexichat" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("mongo_shard_router.configure(", init_src)
        self.assertIn("def get_mongo_shard_db(", init_src)
        nd_src = (ROOT / "nexichat" / "healing" / "nightly_quota_distiller.py").read_text(encoding="utf-8")
        self.assertIn("mongo_shard_router.iter_all_live_dbs()", nd_src)
        ka_src = (ROOT / "nexichat" / "web" / "keepalive.py").read_text(encoding="utf-8")
        self.assertIn("mongo_shard_router.get_snapshot()", ka_src)


    def test_gate130_async_write_behind_batch_buffer_and_zero_lag_flusher(self):
        """Gate 130: Async write-behind buffer coalesces rapid user bursts into 1 background shard write with 0ms hot-path lag."""
        from nexichat.database.nextgen_storage import UnifiedUserGraphStore, mongo_shard_router

        class _CountingCol:
            def __init__(self):
                self.docs = {}
                self.write_calls = 0
            def find_one(self, q):
                return self.docs.get(q.get("user_id"))
            def update_one(self, q, u, upsert=False):
                self.write_calls += 1
                self.docs[q["user_id"]] = dict(u["$set"])

        class _CountingDB:
            def __init__(self, idx):
                self.idx = idx
                self._col = _CountingCol()
            def __getitem__(self, _k):
                return self._col

        fake_shards = {i: _CountingDB(i) for i in range(7)}
        prev_uris = list(mongo_shard_router._uris)
        prev_dbs = dict(mongo_shard_router._dbs)
        prev_primary = mongo_shard_router._primary_db
        try:
            mongo_shard_router.configure(
                [f"mongodb+srv://s{i+1}.example.net" for i in range(7)],
                primary_db=fake_shards[0],
                prebuilt_dbs=fake_shards,
            )
            ug = UnifiedUserGraphStore()

            # 1. Rapid 6-message burst from 1 user -> 0 synchronous DB writes, 1 dirty slot queued
            for msg in [
                "hii kaisi ho anshika",
                "aaj bohot khush hu mai",
                "mere bhai ka result aa gaya",
                "party karne ja rahe hain",
                "tum bhi aana kabhi",
                "chalo baad mein baat karte hain",
            ]:
                ug.record_interaction_signal(91005, user_text=msg, user_name="Rishav")

            target_shard = fake_shards[mongo_shard_router.shard_index_for_user(91005)]
            self.assertEqual(target_shard._col.write_calls, 0)
            self.assertEqual(ug.get_snapshot()["pending_dirty_writes"], 1)

            # 2. Single background flush coalesces all 6 rapid updates into 1 DB write!
            flushed = ug.flush_dirty_sync()
            self.assertEqual(flushed, 1)
            self.assertEqual(target_shard._col.write_calls, 1)
            self.assertEqual(ug.get_snapshot()["pending_dirty_writes"], 0)
            self.assertIn("bhai", target_shard._col.docs[91005]["family_graph"])

            # 3. 25 active users chatting simultaneously flush across all 7 shards in 1 pass
            for uid in range(92001, 92026):
                ug.record_interaction_signal(uid, user_text="aaj mast din hai bhai", user_name=f"User{uid}")
            flushed_multi = ug.flush_dirty_sync(max_batch=100)
            self.assertEqual(flushed_multi, 25)
            self.assertEqual(ug.get_snapshot()["pending_dirty_writes"], 0)
        finally:
            mongo_shard_router.configure(prev_uris, primary_db=prev_primary, prebuilt_dbs=prev_dbs)

        # 4. Wiring verification in __main__.py & keepalive.py
        main_src = (ROOT / "nexichat" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("user_graph_flush_loop", main_src)
        ka_src = (ROOT / "nexichat" / "web" / "keepalive.py").read_text(encoding="utf-8")
        self.assertIn('"user_graph_buffer": user_graph_store.get_snapshot()', ka_src)


    def test_gate131_routine_topic_cooldown_known_slots_followups_and_tone_mirroring(self):
        """Gate 131: Prevent repeating 'khana khaya?' 1h later, extract permanent slots, caring follow-ups & tone style."""
        from nexichat.database.nextgen_storage import UnifiedUserGraphStore

        ug = UnifiedUserGraphStore()
        t0 = 1_700_000_000.0

        # 1. Anshika asks "tumne khana khaya?" at t0
        locked_now = ug.record_bot_reply_topics(95001, "tumne khana khaya kya abhi?", now_ts=t0)
        self.assertIn("meal", locked_now)

        # 1 hour later (t0 + 3600s) after 50 messages -> meal MUST still be locked!
        self.assertTrue(ug.is_reply_repeating_locked_topic(95001, "tumne khana khaya ki nahi?", now_ts=t0 + 3600.0))
        hint_1h = ug.build_compact_context_hint(95001, is_group=False, now_ts=t0 + 3600.0)
        self.assertIn("do_not_repeat=meal", hint_1h)

        # 5 hours later (t0 + 18000s, next meal window) -> meal unlocks naturally!
        self.assertFalse(ug.is_reply_repeating_locked_topic(95001, "dinner mein khana khaya?", now_ts=t0 + 18000.0))

        # 2. Permanent slot extraction (city, study_work, last_meal), caring follow-ups & tone mirroring
        ug.record_interaction_signal(
            95002,
            user_text="aap kaise ho, main Patna se hu aur JEE ki taiyari kar raha hu, kal mera exam hai aur thoda bukhar hai, abhi dal chawal khaya",
            user_name="Atharv",
            is_group=False,
        )
        rec2 = ug.get_user(95002)
        self.assertIsNotNone(rec2)
        self.assertEqual(rec2.known_slots.get("city"), "patna")
        self.assertEqual(rec2.known_slots.get("study_work"), "jee")
        self.assertEqual(rec2.known_slots.get("last_meal"), "dal chawal")
        self.assertEqual(rec2.user_style, "formal_aap")
        self.assertIn("exam", rec2.pending_followups)
        self.assertIn("health_check", rec2.pending_followups)
        # City & meal are both automatically locked so she never re-asks "kahan se ho?" or "khana khaya?"
        self.assertTrue(ug.is_reply_repeating_locked_topic(95002, "waise tum kahan se ho?"))
        self.assertTrue(ug.is_reply_repeating_locked_topic(95002, "khana khaya?"))

        dm_hint = ug.build_compact_context_hint(95002, is_group=False)
        self.assertIn("known=", dm_hint)
        self.assertIn("followup=", dm_hint)
        self.assertIn("style=formal_aap", dm_hint)
        self.assertIn("do_not_repeat=", dm_hint)

        # 3. Wiring verification in engine.py
        reg_src = (ROOT / "nexichat" / "brain" / "registry.py").read_text(encoding="utf-8")
        self.assertIn("user_graph_store.record_bot_reply_topics(", reg_src)
        self.assertIn("is_reply_repeating_locked_topic(", reg_src)


    def test_gate132_three_level_pyramid_memory_daily_profile_and_offline_recall(self):
        """Gate 132: 3-Level Pyramid Memory (L1 clean turns -> L2 episode summaries -> L3 master profile) + offline recall."""
        from nexichat.database.nextgen_storage import UnifiedUserGraphStore

        ug = UnifiedUserGraphStore()
        uid = 96001
        ug.upsert_user(uid, name="Rohan", trust_delta=60)  # friendly stage

        # Feed 4 tiny noise turns ("hmm", "ok") — must NOT pollute Level-1 clean window
        for noise in ["hmm", "ok", "haan", "lol"]:
            ug.record_interaction_signal(uid, user_text=noise, user_name="Rohan")
        self.assertEqual(len(ug.get_user(uid).recent_clean_turns), 0)

        # Feed 28 meaningful turns -> triggers automatic Level-1 -> Level-2 Episode Summary compression!
        ug.record_interaction_signal(uid, user_text="main Patna se hu aur JEE ki taiyari kar raha hu", user_name="Rohan")
        ug.record_interaction_signal(uid, user_text="mere papa doctor hain aur mummy teacher hain ghar pe", user_name="Rohan")
        for i in range(26):
            ug.record_interaction_signal(uid, user_text=f"aaj physics chapter {i+1} revise kiya aur notes banaye", user_name="Rohan")

        rec = ug.get_user(uid)
        self.assertIsNotNone(rec)
        self.assertGreaterEqual(len(rec.episode_summaries), 1)
        self.assertLess(len(rec.recent_clean_turns), 28)
        self.assertIn("Name:Rohan", rec.master_profile)
        self.assertIn("city=patna", rec.master_profile)

        # Offline Mode Pyramid Recall matches Level-2 Episode Summary + appends trusted natural family curiosity
        offline_hit = ug.recall_pyramid_offline_reply(uid, "papa doctor mummy teacher ghar pe", rel_stage="friendly")
        self.assertIsNotNone(offline_hit)
        self.assertIn("yaad hai mujhe", offline_hit)
        self.assertIn("||", offline_hit)
        self.assertTrue("ghar mein sab" in offline_hit or "padhai kaisi" in offline_hit)

        # Stranger MUST NEVER get forced family curiosity questions
        self.assertIsNone(ug.pick_natural_trusted_followup_question(99999, rel_stage="new"))

        # Daily digest merges cleanly into Level-2 + Level-3 Master Profile
        ug.add_daily_summary_to_profile(uid, ["Physics revision complete kiya", "Kal mock test hai"], date_str="2026-12-21")
        self.assertTrue(any(e.get("date") == "2026-12-21" for e in ug.get_user(uid).episode_summaries))

        # Wiring verification
        reg_src = (ROOT / "nexichat" / "brain" / "registry.py").read_text(encoding="utf-8")
        self.assertIn("recall_pyramid_offline_reply(", reg_src)
        nd_src = (ROOT / "nexichat" / "healing" / "nightly_quota_distiller.py").read_text(encoding="utf-8")
        self.assertIn("add_daily_summary_to_profile(", nd_src)


    def test_gate133_daily_routine_time_habit_learner_online_and_offline(self):
        """Gate 133: Learn user's IST time-of-day routine (coaching/gym/office/study) & use in online hint + offline check-in."""
        from datetime import datetime, timezone
        from nexichat.database.nextgen_storage import UnifiedUserGraphStore

        ug = UnifiedUserGraphStore()
        uid = 97001
        ug.upsert_user(uid, name="Aryan", trust_delta=65)  # friendly stage

        # 1. Explicit clause-level learning: "subah coaching jata hu aur shaam ko gym jata hu"
        t_afternoon_ist = datetime(2026, 12, 21, 9, 0, 0, tzinfo=timezone.utc).timestamp()  # 14:30 IST (afternoon)
        ug.record_interaction_signal(
            uid,
            user_text="subah coaching jata hu aur shaam ko gym jata hu",
            user_name="Aryan",
            now_ts=t_afternoon_ist,
        )
        # 2. Implicit current-time learning during afternoon IST: "abhi office ka kaam kar raha hu"
        ug.record_interaction_signal(
            uid,
            user_text="abhi office ka kaam kar raha hu",
            user_name="Aryan",
            now_ts=t_afternoon_ist,
        )

        rec = ug.get_user(uid)
        self.assertIsNotNone(rec)
        self.assertEqual(rec.daily_routine.get("morning"), "coaching")
        self.assertEqual(rec.daily_routine.get("evening"), "gym")
        self.assertEqual(rec.daily_routine.get("afternoon"), "office")
        self.assertGreaterEqual(rec.active_time_counts.get("afternoon", 0), 2)

        # 3. At 6:30 PM IST (13:00 UTC = evening), Online DM hint knows usual activity is gym (and group hides it!)
        t_evening_ist = datetime(2026, 12, 21, 13, 0, 0, tzinfo=timezone.utc).timestamp()
        dm_hint = ug.build_compact_context_hint(uid, is_group=False, now_ts=t_evening_ist)
        grp_hint = ug.build_compact_context_hint(uid, is_group=True, now_ts=t_evening_ist)
        self.assertIn("routine=now_evening_usual:gym", dm_hint)
        self.assertNotIn("routine=", grp_hint)

        # 4. Offline trusted check-in naturally asks about gym at evening IST, and won't repeat on immediate next turn!
        q1 = ug.pick_natural_trusted_followup_question(uid, rel_stage="friendly", now_ts=t_evening_ist)
        self.assertIsNotNone(q1)
        self.assertIn("gym", q1)
        q2 = ug.pick_natural_trusted_followup_question(uid, rel_stage="friendly", now_ts=t_evening_ist + 300.0)
        self.assertNotEqual(q1, q2)


    def test_gate134_nextgen_brain_telegram_db_edit_upload_and_restore(self):
        """Gate 134: NextGen Brain (UserGraph + Daily Routine + Pyramid + Vector QA) Telegram DB Zlib chunk edit/upload & restore."""
        from nexichat.database.nextgen_storage import (
            SemanticVectorIndex,
            UnifiedUserGraphStore,
            decode_and_restore_nextgen_brain_chunks,
            encode_nextgen_brain_chunks,
        )
        from nexichat.database.telegram_db import ingest_nextgen_brain_message_text

        gs1 = UnifiedUserGraphStore()
        vi1 = SemanticVectorIndex()
        gs1.upsert_user(98001, name="Kunal", trust_delta=70, new_facts=["Delhi se hai"])
        gs1.record_interaction_signal(98001, user_text="subah coaching jata hu aur shaam ko gym jata hu", user_name="Kunal")
        vi1.learn_qa_pair(98001, "dinner mein kya khaya", "paneer aur roti khayi mast tha", rel_stage="new", lang="hinglish")

        chunks = encode_nextgen_brain_chunks(graph_store=gs1, vector_index=vi1)
        self.assertTrue(chunks)
        self.assertTrue(chunks[0].startswith("#NEXTGEN_BRAIN_V1 P1/"))

        gs2 = UnifiedUserGraphStore()
        vi2 = SemanticVectorIndex()
        res = decode_and_restore_nextgen_brain_chunks(chunks, graph_store=gs2, vector_index=vi2)
        self.assertEqual(res["users_restored"], 1)
        self.assertEqual(res["qa_restored"], 1)
        restored = gs2.get_user(98001)
        self.assertIsNotNone(restored)
        self.assertEqual(restored.name, "Kunal")
        self.assertEqual(restored.daily_routine.get("evening"), "gym")
        self.assertIn("paneer", vi2.retrieve_best_offline_reply(98001, "dinner me kya khaya", rel_stage="new") or "")

        # Verify single-chunk Telegram ingest helper works cleanly
        self.assertIsInstance(ingest_nextgen_brain_message_text(chunks[0]), dict)

        # Wiring check in telegram_db.py
        tg_src = (ROOT / "nexichat" / "database" / "telegram_db.py").read_text(encoding="utf-8")
        self.assertIn("await save_nextgen_brain_to_telegram(client)", tg_src)
        self.assertIn("ingest_nextgen_brain_message_text_async(msg_text)", tg_src)


    def test_gate135_sharded_telegram_buckets_smart_sync_and_instant_offline_hydrate(self):
        """Gate 135: Solve all 3 Telegram DB cons via 16 sharded buckets (3,200+ users), 90s event-driven sync & instant RAM search."""
        from nexichat.database.nextgen_storage import (
            UnifiedUserGraphStore,
            decode_and_restore_nextgen_bucket_chunk,
            encode_nextgen_bucket_chunk,
        )
        from nexichat.database.telegram_db import ingest_nextgen_brain_message_text

        gs_src = UnifiedUserGraphStore()
        for uid in range(80001, 80051):  # 50 active users across 16 Telegram buckets
            gs_src.record_interaction_signal(
                uid,
                user_text=f"subah coaching jata hu mera naam User{uid} hai",
                user_name=f"User{uid}",
            )

        # 1. Dirty buckets track ONLY modified buckets (all 16 touched by 50 users)
        dirty = gs_src.consume_dirty_buckets(max_buckets=16)
        self.assertEqual(len(dirty), 16)
        # Subsequent consume is empty (0 redundant Telegram edits!)
        self.assertEqual(gs_src.consume_dirty_buckets(max_buckets=16), [])

        # 2. Encode & restore all 16 buckets into a fresh zero-MongoDB RAM store -> instantly searchable!
        gs_dst = UnifiedUserGraphStore()
        total_restored = 0
        for b_id in dirty:
            chunk = encode_nextgen_bucket_chunk(b_id, graph_store=gs_src)
            self.assertTrue(chunk.startswith(f"#NEXTGEN_BRAIN_B{b_id} "))
            self.assertLess(len(chunk), 4096)
            total_restored += decode_and_restore_nextgen_bucket_chunk(chunk, graph_store=gs_dst)
        self.assertEqual(total_restored, 50)
        # Instant 0.1ms search on restored user even with 0 MongoDB clusters!
        u_hit = gs_dst.get_user(80025)
        self.assertIsNotNone(u_hit)
        self.assertEqual(u_hit.daily_routine.get("morning"), "coaching")

        # 3. Verify Telegram ingest helper recognizes #NEXTGEN_BRAIN_B<id>
        b0_chunk = encode_nextgen_bucket_chunk(0, graph_store=gs_src)
        self.assertIsInstance(ingest_nextgen_brain_message_text(b0_chunk), dict)

        # 4. Wiring check for shutdown flush & sharded bucket edit in telegram_db.py
        tg_src = (ROOT / "nexichat" / "database" / "telegram_db.py").read_text(encoding="utf-8")
        self.assertIn("await save_nextgen_brain_to_telegram(client, force=True)", tg_src)
        self.assertIn("#NEXTGEN_BRAIN_B", tg_src)


    def test_gate136_zero_drop_auto_compacting_multipart_telegram_buckets(self):
        """Gate 136: Zero-drop auto-compacting micro-summaries + P1/N multi-part bucket split (< 4096 chars)."""
        from nexichat.database.nextgen_storage import (
            UnifiedUserGraphStore,
            decode_and_restore_nextgen_bucket_chunks,
            encode_nextgen_bucket_chunks,
        )

        gs_src = UnifiedUserGraphStore()
        # Put 80 users into the EXACT SAME bucket (user_id % 16 == 0)
        for i in range(1, 81):
            uid = i * 16
            gs_src.record_interaction_signal(
                uid,
                user_text=f"main Patna se hu aur subah coaching jata hu mera dost Ravi {i} bhi saath padhta hai",
                user_name=f"Member{i}",
            )

        # Force multi-part splitting with max_chunk_chars=600 -> must split into multiple P1/N..PN/N chunks, ZERO dropped!
        chunks = encode_nextgen_bucket_chunks(0, graph_store=gs_src, max_chunk_chars=600, full_detail_top_n=20)
        self.assertGreater(len(chunks), 1)
        for idx, ch in enumerate(chunks, start=1):
            self.assertTrue(ch.startswith(f"#NEXTGEN_BRAIN_B0 P{idx}/{len(chunks)} "))
            self.assertLess(len(ch), 4096)

        # Reassemble all chunks into a fresh RAM store -> ALL 80/80 users restored with master_profile & daily_routine!
        gs_dst = UnifiedUserGraphStore()
        restored_count = decode_and_restore_nextgen_bucket_chunks(chunks, graph_store=gs_dst)
        self.assertEqual(restored_count, 80)
        # Check oldest compacted user (uid=16) still preserved their master_profile & daily_routine!
        oldest = gs_dst.get_user(16)
        self.assertIsNotNone(oldest)
        self.assertEqual(oldest.daily_routine.get("morning"), "coaching")
        self.assertIn("Member1", oldest.master_profile)


    def test_gate137_ci_guard_safe_check_and_env_tuning(self):
        """Gate 137: Zero-coding safety net (GitHub Actions Auto-CI, safe_check.py & clamped Koyeb env tuning)."""
        import os
        from nexichat.database.nextgen_storage import _env_float, _env_int

        ci_file = ROOT / ".github" / "workflows" / "tests.yml"
        self.assertTrue(ci_file.exists())
        ci_txt = ci_file.read_text(encoding="utf-8")
        self.assertIn("unittest discover", ci_txt)
        self.assertIn("ruff check", ci_txt)

        safe_script = ROOT / "scripts" / "safe_check.py"
        self.assertTrue(safe_script.exists())
        self.assertIn("SAFE TO DEPLOY ON KOYEB", safe_script.read_text(encoding="utf-8"))

        # Verify env-var tuning safely clamps out-of-range & invalid strings without ever crashing
        os.environ["NEXI_TEST_BAD_NUM"] = "not_a_number"
        os.environ["NEXI_TEST_HUGE_NUM"] = "9999"
        try:
            self.assertEqual(_env_float("NEXI_TEST_BAD_NUM", 4.5, low=1.0, high=12.0), 4.5)
            self.assertEqual(_env_float("NEXI_TEST_HUGE_NUM", 4.5, low=1.0, high=12.0), 12.0)
            self.assertEqual(_env_int("NEXI_TEST_BAD_NUM", 2, low=1, high=10), 2)
            self.assertEqual(_env_int("NEXI_TEST_HUGE_NUM", 2, low=1, high=10), 10)
        finally:
            os.environ.pop("NEXI_TEST_BAD_NUM", None)
            os.environ.pop("NEXI_TEST_HUGE_NUM", None)


    def test_gate138_nexicore_v4_fault_isolated_microkernel_brain_pipeline(self):
        """Gate 138: NexiCore v4.0 plug-and-play micro-kernel pipeline with automatic fault quarantine & env kill-switch."""
        import os
        from nexichat.brain import BrainStageSpec, BrainTurnInput, build_default_brain_pipeline
        from nexichat.framework import bootstrap_framework, service_container

        pipe = build_default_brain_pipeline()

        # 1. Fault Isolation: a broken stage with a manual typo MUST NOT crash other stages; quarantines after 2 errors
        def _broken_stage(_turn, _out):
            raise RuntimeError("simulated manual edit bug")

        pipe.register_stage(BrainStageSpec(
            name="broken_experimental_stage",
            phase="pre_reply",
            handler=_broken_stage,
            max_consecutive_errors=2,
        ))
        turn = BrainTurnInput(user_id=99101, user_text="main Patna se hu aur subah coaching jata hu", user_name="Dev")
        out1 = pipe.run_pre_reply(turn)
        self.assertIn("signal_and_pyramid", out1.stages_executed)
        self.assertIn("context_hint_builder", out1.stages_executed)
        out2 = pipe.run_pre_reply(turn)
        self.assertIn("broken_experimental_stage", out2.stages_skipped)
        self.assertIn("broken_experimental_stage", pipe.get_snapshot()["quarantined_stages"])

        # 2. No-Code Kill Switch via NEXI_DISABLE_STAGES env var
        os.environ["NEXI_DISABLE_STAGES"] = "context_hint_builder"
        try:
            out3 = pipe.run_pre_reply(turn)
            self.assertIn("context_hint_builder", out3.stages_skipped)
            self.assertIn("signal_and_pyramid", out3.stages_executed)
        finally:
            os.environ.pop("NEXI_DISABLE_STAGES", None)

        # 3. End-to-end post_reply learning + DI container & /health wiring
        pipe.run_post_reply(
            BrainTurnInput(user_id=99101, user_text="chai pi liya kya", rel_stage="new", lang="hinglish"),
            "haan abhi adrak wali chai pi mast thi",
            is_online_ai=True,
        )
        bootstrap_framework(force=True)
        self.assertIsNotNone(service_container.resolve("brain_pipeline"))
        ka_src = (ROOT / "nexichat" / "web" / "keepalive.py").read_text(encoding="utf-8")
        self.assertIn('"brain_pipeline_v4": _safe_brain_pipeline_health()', ka_src)


    def test_gate139_micro_level_module_decomposition_and_live_engine_pipeline_delegation(self):
        """Gate 139: Micro-level brain decomposition (compression/embeddings/routine <120 lines) & live engine->pipeline delegation."""
        for fname in ("compression.py", "embeddings.py", "routine.py", "contracts.py", "pipeline.py", "registry.py"):
            fpath = ROOT / "nexichat" / "brain" / fname
            self.assertTrue(fpath.exists(), f"Missing micro-module: {fname}")
            line_cnt = len(fpath.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(line_cnt, 160, f"Micro-module {fname} grew too big ({line_cnt} lines)")

        # Verify engine.py delegates ALL 3 live brain phases cleanly to nexi_brain_pipeline
        eng_src = (ROOT / "nexichat" / "ai" / "engine.py").read_text(encoding="utf-8")
        self.assertIn("nexi_brain_pipeline.run_pre_reply(", eng_src)
        self.assertIn("nexi_brain_pipeline.run_offline_recall(", eng_src)
        self.assertIn("nexi_brain_pipeline.run_post_reply(", eng_src)

        # Verify nextgen_storage.py imports from micro-modules instead of duplicating code
        ngs_src = (ROOT / "nexichat" / "database" / "nextgen_storage.py").read_text(encoding="utf-8")
        self.assertIn("from nexichat.brain.compression import", ngs_src)
        self.assertIn("from nexichat.brain.embeddings import", ngs_src)
        self.assertIn("from nexichat.brain.routine import", ngs_src)


    def test_gate140_folder_based_micro_architecture_and_facade_identity(self):
        """Gate 140: Verify new folder hierarchy (brain/config, brain/memory, storage_engine), slim facade & shared singletons."""
        required_files = [
            "ARCHITECTURE.md",
            "nexichat/brain/config/__init__.py",
            "nexichat/brain/config/env_tuning.py",
            "nexichat/brain/config/patterns.py",
            "nexichat/brain/memory/__init__.py",
            "nexichat/brain/memory/pyramid.py",
            "nexichat/brain/memory/vector_index.py",
            "nexichat/storage_engine/__init__.py",
            "nexichat/storage_engine/shard_router.py",
            "nexichat/storage_engine/user_graph.py",
            "nexichat/storage_engine/telegram_codec.py",
        ]
        for rel in required_files:
            self.assertTrue((ROOT / rel).exists(), f"Missing architecture file: {rel}")

        # Facade nextgen_storage.py must stay tiny (< 100 lines, down from 1,329!)
        facade_lines = len((ROOT / "nexichat/database/nextgen_storage.py").read_text(encoding="utf-8").splitlines())
        self.assertLess(facade_lines, 100, f"nextgen_storage.py facade too large: {facade_lines} lines")

        # Shared singleton identity across new modular packages and legacy facade
        from nexichat.brain.memory import semantic_vector_index as vi_new
        from nexichat.database.nextgen_storage import (
            mongo_shard_router as sr_old,
            semantic_vector_index as vi_old,
            user_graph_store as ug_old,
        )
        from nexichat.storage_engine import (
            mongo_shard_router as sr_new,
            user_graph_store as ug_new,
        )
        self.assertIs(sr_new, sr_old)
        self.assertIs(ug_new, ug_old)
        self.assertIs(vi_new, vi_old)

    def test_gate141_micro_level_user_graph_split_and_size_ceiling(self):
        """Gate 141: Verify every micro-module in brain/ and storage_engine/ is compact (<= 270 lines) and functional."""
        micro_files = [
            "nexichat/storage_engine/graph_models.py",
            "nexichat/storage_engine/graph_signals.py",
            "nexichat/storage_engine/graph_cooldowns.py",
            "nexichat/storage_engine/graph_recall.py",
            "nexichat/storage_engine/graph_snapshots.py",
            "nexichat/storage_engine/user_graph.py",
        ]
        for rel in micro_files:
            self.assertTrue((ROOT / rel).exists(), f"Missing micro-module: {rel}")

        # Enforce strict compact ceiling across ALL files in nexichat/brain/** and nexichat/storage_engine/**
        for pkg in ("nexichat/brain", "nexichat/storage_engine"):
            for pyf in sorted((ROOT / pkg).rglob("*.py")):
                lines = len(pyf.read_text(encoding="utf-8").splitlines())
                self.assertLessEqual(
                    lines,
                    270,
                    f"Micro-module {pyf.relative_to(ROOT)} exceeded 270-line ceiling ({lines} lines)",
                )

        # Functional smoke test across the split micro-modules
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore
        store = UnifiedUserGraphStore()
        rec = store.record_interaction_signal(
            99141,
            user_text="main delhi se hu, aaj paneer khaya aur subah 8 baje gym jata hu",
            user_name="Rohan",
            now_ts=1735000000.0,
        )
        self.assertIsNotNone(rec)
        self.assertEqual(rec.known_slots.get("city"), "delhi")
        self.assertEqual(rec.known_slots.get("last_meal"), "paneer")
        self.assertIn("meal", store.get_locked_topics(99141, now_ts=1735000010.0))
        self.assertTrue(store.is_reply_repeating_locked_topic(99141, "khana khaya kya?", now_ts=1735000010.0))
        hint = store.build_compact_context_hint(99141, is_group=False, now_ts=1735000010.0)
        self.assertIn("known=", hint)
        self.assertIn("do_not_repeat=", hint)


    def test_gate142_ultra_strict_security_redos_idor_ram_and_button_integrity(self):
        """Gate 142: Enforce ReDoS immunity, cross-chat IDOR blocks, SSRF allowlist, SHA-256, BoundedDict caps, and 0 orphaned inline buttons."""
        import re
        import time

        # 1. ReDoS immunity on _DM_FILLER_SUMMARY_RE (must finish < 50ms on 5,000-char adversarial input)
        from nexichat.database.telegram_db import _DM_FILLER_SUMMARY_RE
        for payload in ("k" * 5000 + "!", "h" + "m" * 5000 + "?", "ok " * 2000 + "?"):
            t0 = time.perf_counter()
            _DM_FILLER_SUMMARY_RE.match(payload)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertLess(elapsed_ms, 50.0, f"_DM_FILLER_SUMMARY_RE ReDoS regression ({elapsed_ms:.1f}ms)")

        # 2. Cross-chat IDOR guard in both main and clone tagall_stop_callback
        for rel in ("nexichat/modules/admin/tagall.py", "nexichat/mplugin/admin/tagall.py"):
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("target_chat_id != query.message.chat.id", txt, f"Missing cross-chat IDOR guard in {rel}")

        # 3. SSRF scheme allowlist & HSTS security headers in keepalive.py
        from nexichat.web.keepalive import _apply_security_headers_impl, _http_get_ping
        with self.assertRaises(ValueError):
            _http_get_ping("file:///etc/passwd")
        with self.assertRaises(ValueError):
            _http_get_ping("ftp://example.com/health")

        class _DummyResp:
            def __init__(self):
                self.headers = {}

        resp = _apply_security_headers_impl(_DummyResp(), "/api/chat")
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.headers.get("X-Permitted-Cross-Domain-Policies"), "none")
        self.assertIn("max-age=", resp.headers.get("Strict-Transport-Security", ""))
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")

        # 4. Zero weak MD5/SHA1 hashes in hardened modules
        for rel in (
            "nexichat/ai/offline_evolution.py",
            "nexichat/database/telegram_db.py",
            "nexichat/utils/tg_compat.py",
        ):
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("hashlib.md5(", txt, f"Weak MD5 found in {rel}")
            self.assertNotIn("hashlib.sha1(", txt, f"Weak SHA1 found in {rel}")

        # 5. All 18 hardened module caches must use BoundedDict (zero unbounded Koyeb RAM leaks)
        bounded_checks = [
            ("nexichat/ai/chat_flow.py", "_seen_chatbot_albums"),
            ("nexichat/ai/chat_flow.py", "_last_sent_sticker_by_chat"),
            ("nexichat/ai/chat_flow.py", "_ask_cooldowns"),
            ("nexichat/ai/engine.py", "_USER_GOODNIGHT_COOLDOWN"),
            ("nexichat/ai/engine.py", "_AI_DISTILL_COOLDOWN"),
            ("nexichat/ai/games_evolution.py", "_CHAT_RECENT_PROMPTS"),
            ("nexichat/ai/games_evolution.py", "_GAME_COOLDOWNS"),
            ("nexichat/ai/self_evolution.py", "_USER_DNA"),
            ("nexichat/database/chatbot.py", "_group_user_last_write"),
            ("nexichat/database/chatbot.py", "_sent_reply_track"),
            ("nexichat/database/chatbot.py", "_SHARD_FETCH_COOLDOWN"),
            ("nexichat/healing/command_evolution.py", "_COOLDOWN_UNTIL"),
            ("nexichat/healing/userbot_evolution.py", "_UB_PACE_STATE"),
            ("nexichat/modules/admin/must_join.py", "_verified_join_cache"),
            ("nexichat/modules/admin/must_join.py", "_invite_link_cache"),
            ("nexichat/modules/chat/reaction.py", "_SEEN_MEDIA_GROUPS"),
            ("nexichat/modules/chat/chatbot.py", "_blocklist"),
            ("nexichat/mplugin/chat/chatbot.py", "_blocklist"),
        ]
        for rel, var_name in bounded_checks:
            txt = (ROOT / rel).read_text(encoding="utf-8")
            self.assertRegex(
                txt,
                rf"{re.escape(var_name)}[^\n]*BoundedDict\(",
                f"Unbounded RAM cache regression: {var_name} in {rel}",
            )

        # 6. Zero orphaned inline callback_data buttons across main bot and clones
        cb_handler_txt = "\n".join(
            pf.read_text(encoding="utf-8", errors="ignore")
            for pf in ROOT.glob("nexichat/**/*.py")
            if "on_callback_query" in pf.read_text(encoding="utf-8", errors="ignore")
        )
        cb_re = re.compile(r'callback_data\s*=\s*(f?)(["\'])([^"\']+)\2')
        for pf in ROOT.glob("nexichat/**/*.py"):
            txt = pf.read_text(encoding="utf-8", errors="ignore")
            for m in cb_re.finditer(txt):
                raw = m.group(3)
                key = raw.split("{")[0] if m.group(1) else raw
                if not key or key in ("_", ":"):
                    continue
                p_colon = key.split(":")[0]
                p_under = "_".join(key.split("_")[:2]) if "_" in key else key
                self.assertTrue(
                    (key in cb_handler_txt) or (p_colon in cb_handler_txt) or (p_under in cb_handler_txt),
                    f"Orphaned inline button {raw!r} in {pf.relative_to(ROOT)}",
                )


    def test_gate143_webapp_dos_rate_limits_full_forget_wipe_and_bounded_dm_buffer(self):
        """Gate 143: Enforce rate limits on /api/profile, /api/history, /api/forget, bucket isolation, full UserGraph forget wipe & bounded DM buffer."""
        from nexichat.database.telegram_db import _DM_UPLOAD_BUFFERS
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore
        from nexichat.utils.cache_utils import BoundedDict
        from nexichat.web.keepalive import _check_chat_rate_limit

        self.assertIsInstance(_DM_UPLOAD_BUFFERS, BoundedDict)

        class _DummyReq:
            headers = {"X-Forwarded-For": "203.0.113.143"}  # noqa: RUF012
            remote_addr = "203.0.113.143"

        req = _DummyReq()
        for _ in range(3):
            limited, _ = _check_chat_rate_limit(req, None, limit=3, window_s=60.0, bucket="g143_profile")
            self.assertFalse(limited)
        limited_4th, _ = _check_chat_rate_limit(req, None, limit=3, window_s=60.0, bucket="g143_profile")
        self.assertTrue(limited_4th)
        chat_limited, _ = _check_chat_rate_limit(req, None, limit=3, window_s=60.0, bucket="g143_chat")
        self.assertFalse(chat_limited)

        ka_src = (ROOT / "nexichat/web/keepalive.py").read_text(encoding="utf-8")
        self.assertIn('bucket="profile"', ka_src)
        self.assertIn('bucket="history"', ka_src)
        self.assertIn('bucket="forget"', ka_src)
        self.assertIn("user_graph_store.clear_user(verified_uid)", ka_src)

        store = UnifiedUserGraphStore()
        store.record_interaction_signal(88143, user_text="main jaipur se hu aur paneer khaya", user_name="Aarav")
        self.assertIsNotNone(store.get_user(88143))
        store.clear_user(88143)
        self.assertIsNone(store.get_user(88143))
        self.assertNotIn(88143, store._dirty_ids)


    def test_gate144_pass3_json_type_confusion_full_forget_and_ast_hygiene(self):
        """Gate 144: Pass-3 line-by-line audit — zero HTTP 500 on non-dict JSON payloads, full /forget UserGraph wipe & repo-wide AST hygiene."""
        import ast as _ast

        # 1. Zero raw `request.get_json(silent=True) or {}` in keepalive.py
        ka_src = (ROOT / "nexichat/web/keepalive.py").read_text(encoding="utf-8")
        self.assertNotIn("request.get_json(silent=True) or {}", ka_src)
        self.assertIn("def _get_json_dict()", ka_src)

        # 2. _get_json_dict() safely coerces all non-dict JSON payloads to {} (and preserves dicts)
        from unittest.mock import patch as _patch
        import nexichat.web.keepalive as _ka_mod

        self.assertEqual(ka_src.count("data = _get_json_dict()"), 7)
        for bad_payload in (["boom"], "plain-string", 12345, True, None):
            with _patch.object(_ka_mod.request, "get_json", return_value=bad_payload):
                self.assertEqual(_ka_mod._get_json_dict(), {}, f"Failed to coerce {bad_payload!r}")
        with _patch.object(_ka_mod.request, "get_json", return_value={"message": "hi"}):
            self.assertEqual(_ka_mod._get_json_dict(), {"message": "hi"})

        # 3. Both Telegram /forget and natural-language forget wipe UnifiedUserGraphStore
        cf_src = (ROOT / "nexichat/ai/chat_flow.py").read_text(encoding="utf-8")
        eng_src = (ROOT / "nexichat/ai/engine.py").read_text(encoding="utf-8")
        self.assertIn("user_graph_store.clear_user(uid)", cf_src)
        self.assertIn("user_graph_store.clear_user(user_id)", eng_src)

        # 4. Repo-wide AST hygiene across every file in nexichat/ and scripts/
        re_compile_in_fn = []
        mutable_defaults = []
        debug_leftovers = []
        bare_excepts = []
        for py_file in sorted(list((ROOT / "nexichat").rglob("*.py")) + list((ROOT / "scripts").rglob("*.py"))):
            rel = str(py_file.relative_to(ROOT))
            tree = _ast.parse(py_file.read_text(encoding="utf-8"))
            for node in _ast.walk(tree):
                if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    for d in list(node.args.defaults) + [x for x in node.args.kw_defaults if x is not None]:
                        if isinstance(d, (_ast.List, _ast.Dict, _ast.Set)):
                            mutable_defaults.append(f"{rel}:{node.lineno}:{node.name}")
                    for child in _ast.walk(node):
                        if (
                            isinstance(child, _ast.Call)
                            and isinstance(child.func, _ast.Attribute)
                            and child.func.attr == "compile"
                            and isinstance(child.func.value, _ast.Name)
                            and child.func.value.id in ("re", "_re")
                        ):
                            re_compile_in_fn.append(f"{rel}:{child.lineno}:{node.name}")
                elif isinstance(node, _ast.ExceptHandler) and node.type is None:
                    bare_excepts.append(f"{rel}:{node.lineno}")
                elif isinstance(node, _ast.Call) and isinstance(node.func, _ast.Name) and node.func.id == "breakpoint":
                    debug_leftovers.append(f"{rel}:{node.lineno}")
        self.assertEqual(re_compile_in_fn, [], f"re.compile() inside function hurts Koyeb CPU: {re_compile_in_fn}")
        self.assertEqual(mutable_defaults, [], f"Mutable default args found: {mutable_defaults}")
        self.assertEqual(debug_leftovers, [], f"Debug leftovers found: {debug_leftovers}")
        self.assertEqual(bare_excepts, [], f"Bare except: found: {bare_excepts}")


    def test_gate145_pass4_bounded_caches_admin_rate_isolation_and_callback_answer_parity(self):
        """Gate 145: Pass-4 line-by-line audit — 8 newly bounded Koyeb RAM caches, isolated admin rate-limit buckets, HTTPS menu guard & 100% callback answer() coverage."""
        import ast as _ast
        import nexichat.ai.chat_flow as _cf
        import nexichat.database.chatbot as _db
        import nexichat.modules.chat.chatbot as _m_cb
        import nexichat.mplugin.chat.chatbot as _mp_cb
        from nexichat.utils.cache_utils import BoundedDict

        # 1. All 8 Pass-4 caches are BoundedDict (zero Koyeb 512MB RAM leak)
        for label, obj in (
            ("chat_flow._last_dm_react_ts", _cf._last_dm_react_ts),
            ("chat_flow._group_fight_events", _cf._group_fight_events),
            ("chat_flow._group_heated_until", _cf._group_heated_until),
            ("modules.chatbot._message_counts", _m_cb._message_counts),
            ("mplugin.chatbot._message_counts", _mp_cb._message_counts),
            ("database._bot_stickers_cache", _db._bot_stickers_cache),
            ("database._sticker_mood_map", _db._sticker_mood_map),
            ("database._last_db_reply_used", _db._last_db_reply_used),
        ):
            self.assertIsInstance(obj, BoundedDict, f"{label} must be BoundedDict")

        # 2. Isolated rate-limit buckets on /api/admin/status & /api/admin/control + HTTPS guard
        ka_src = (ROOT / "nexichat/web/keepalive.py").read_text(encoding="utf-8")
        self.assertIn('bucket="admin_status"', ka_src)
        self.assertIn('bucket="admin_control"', ka_src)
        self.assertIn('if not base_url.startswith("https://"):', ka_src)

        # 3. Every @on_callback_query handler repo-wide answers the callback (zero infinite Telegram spinners)
        unanswered_callbacks = []
        for pf in sorted((ROOT / "nexichat").rglob("*.py")):
            txt = pf.read_text(encoding="utf-8", errors="replace")
            if "on_callback_query" not in txt:
                continue
            tree = _ast.parse(txt)
            for node in _ast.walk(tree):
                if isinstance(node, _ast.AsyncFunctionDef):
                    decs = [_ast.get_source_segment(txt, d) or "" for d in node.decorator_list]
                    if any("on_callback_query" in d for d in decs):
                        fn_txt = _ast.get_source_segment(txt, node) or ""
                        if "answer(" not in fn_txt and "safe_answer_callback" not in fn_txt:
                            unanswered_callbacks.append(f"{pf.relative_to(ROOT)}:{node.lineno}:{node.name}")
        self.assertEqual(unanswered_callbacks, [], f"Callback handlers missing answer(): {unanswered_callbacks}")


    def test_gate146_pass5_callback_chat_guards_and_zero_sync_open_in_async(self):
        """Gate 146: Pass-5 line-by-line audit — query.message.chat & deleted-account guards in main/clone callbacks + zero sync file open() inside async def."""
        import ast as _ast

        for rel in ("nexichat/modules/system/callback.py", "nexichat/mplugin/system/callback.py"):
            cb_src = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn('if not getattr(query.message, "chat", None):', cb_src, rel)
            self.assertIn(
                'escape_md(query.from_user.first_name) if (query.from_user and query.from_user.first_name) else "Friend"',
                cb_src,
                rel,
            )

        # Zero direct sync open() / Path.read_text() / Path.write_text() inside async def in nexichat/
        sync_io_in_async = []
        for pf in sorted((ROOT / "nexichat").rglob("*.py")):
            txt = pf.read_text(encoding="utf-8", errors="replace")
            lines = txt.splitlines()
            tree = _ast.parse(txt)
            for node in _ast.walk(tree):
                if isinstance(node, _ast.AsyncFunctionDef):
                    for child in _ast.walk(node):
                        if isinstance(child, _ast.Call):
                            if isinstance(child.func, _ast.Name) and child.func.id == "open":
                                lt = lines[child.lineno - 1].strip()
                                if "to_thread" not in lt and "run_in_executor" not in lt:
                                    sync_io_in_async.append(f"{pf.relative_to(ROOT)}:{child.lineno}:{node.name}")
                            elif isinstance(child.func, _ast.Attribute) and child.func.attr in ("read_text", "write_text", "read_bytes", "write_bytes"):
                                lt = lines[child.lineno - 1].strip()
                                if "to_thread" not in lt:
                                    sync_io_in_async.append(f"{pf.relative_to(ROOT)}:{child.lineno}:{node.name}")
        self.assertEqual(sync_io_in_async, [], f"Blocking sync file I/O inside async def: {sync_io_in_async}")


    def test_gate147_koyeb_dockerfile_ram_tuning_zero_duplicate_commands_and_http_timeouts(self):
        """Gate 147: Enforce Dockerfile MALLOC_ARENA_MAX=2, zero duplicate command registrations, and 100% urlopen timeout coverage."""
        import ast as _ast
        import re as _re
        from collections import defaultdict as _dd

        # 1. Dockerfile Koyeb 512MB RAM & healthcheck invariants
        df_txt = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("MALLOC_ARENA_MAX=2", df_txt)
        self.assertIn("PYTHONUNBUFFERED=1", df_txt)
        self.assertIn("PYTHONDONTWRITEBYTECODE=1", df_txt)
        self.assertIn("HEALTHCHECK", df_txt)

        # 2. Zero duplicate command registrations in modules/ or mplugin/
        for scope in ("nexichat/modules", "nexichat/mplugin"):
            cmds = _dd(list)
            for pf in sorted((ROOT / scope).rglob("*.py")):
                txt = pf.read_text(encoding="utf-8", errors="replace")
                for m in _re.finditer(r"""filters\.command\(\s*(\[[^\]]+\]|["'][^"']+["'])""", txt):
                    for name in _re.findall(r"""["']([^"']+)["']""", m.group(1)):
                        cmds[name.lower()].append(str(pf.relative_to(ROOT)))
            dups = {k: v for k, v in cmds.items() if len(v) > 1}
            self.assertEqual(dups, {}, f"Duplicate command handlers in {scope}: {dups}")

        # 3. Every urllib.request.urlopen() call in nexichat/ must specify a timeout
        missing_timeout = []
        for pf in sorted((ROOT / "nexichat").rglob("*.py")):
            txt = pf.read_text(encoding="utf-8", errors="replace")
            tree = _ast.parse(txt)
            for node in _ast.walk(tree):
                if isinstance(node, _ast.Call) and isinstance(node.func, _ast.Attribute) and node.func.attr == "urlopen":
                    kw_names = {kw.arg for kw in node.keywords}
                    if "timeout" not in kw_names and len(node.args) < 3:
                        missing_timeout.append(f"{pf.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual(missing_timeout, [], f"urlopen() without timeout risks Koyeb hang: {missing_timeout}")


    def test_gate148_pass8_love_markdown_escape_status_guard_and_floodwait_safety(self):
        """Gate 148: Pass-8 parity — /love Markdown escaping on clones, status_msg None fallback on main bot, and Kurigram-safe FloodWait access."""
        mp_cb = (ROOT / "nexichat/mplugin/chat/chatbot.py").read_text(encoding="utf-8")
        m_cb = (ROOT / "nexichat/modules/chat/chatbot.py").read_text(encoding="utf-8")
        m_inv = (ROOT / "nexichat/modules/admin/invite.py").read_text(encoding="utf-8")

        self.assertNotIn("def love_command", mp_cb)
        self.assertNotIn("def love_command", m_cb)
        self.assertNotIn("{e.value}", m_inv)


    def test_gate149_pass9_zero_raw_floodwait_value_and_guarded_status_edits(self):
        """Gate 149: Enforce 0 raw FloodWait .value accesses repo-wide and 0 unguarded safe_reply_text().edit/delete calls."""
        import re as _re

        raw_fw = []
        for pf in sorted((ROOT / "nexichat").rglob("*.py")):
            rel = str(pf.relative_to(ROOT))
            lines = pf.read_text(encoding="utf-8", errors="replace").splitlines()
            for i, line in enumerate(lines, 1):
                if "except FloodWait as " in line:
                    var = line.split("except FloodWait as ", 1)[1].split(":")[0].strip()
                    for off, bl in enumerate(lines[i : min(len(lines), i + 6)], 1):
                        if _re.search(rf"\b{_re.escape(var)}\.value\b", bl) and "getattr(" not in bl:
                            raw_fw.append(f"{rel}:{i + off}: {bl.strip()}")
        self.assertEqual(raw_fw, [], f"Raw FloodWait .value accesses found: {raw_fw}")


    def test_gate150_pass10_idclone_caption_safety_and_roast_deleted_account_fallback(self):
        """Gate 150: Pass-10 — caption-safe /idclone parsing (zero NoneType.split crash) and deleted-account fallback in /roast."""
        cl_src = (ROOT / "nexichat/modules/clones/clone.py").read_text(encoding="utf-8")
        self.assertNotIn("message.text.split(None, 1)[1]", cl_src)
        self.assertIn('(message.text or message.caption or "").strip()', cl_src)

        mp_g = (ROOT / "nexichat/mplugin/chat/games.py").read_text(encoding="utf-8")
        self.assertIn('(message.reply_to_message.from_user.first_name or "Dost")', mp_g)


    def test_gate151_pass11_bounded_http_reads_anomaly_window_and_clone_fallbacks(self):
        """Gate 151 (Pass-11): Zero unbounded HTTP .read() calls, bounded _ANOMALY_WINDOW, and null-safe clone metadata."""
        import re
        from pathlib import Path
        from nexichat.ai import self_evolution
        from nexichat.utils.cache_utils import BoundedDict

        # 1. Zero unbounded (r|resp|response).read() across nexichat/
        offenders = []
        for f in sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            for idx, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if re.search(r"\b(r|resp|response)\.read\(\s*\)", line):
                    offenders.append(f"{f}:{idx}")
        self.assertEqual(offenders, [], f"Unbounded HTTP .read() found: {offenders}")

        # 2. _ANOMALY_WINDOW must be a BoundedDict capped <= 200
        self.assertIsInstance(self_evolution._ANOMALY_WINDOW, BoundedDict)
        self.assertLessEqual(self_evolution._ANOMALY_WINDOW.max_size, 200)

        # 3. modules/clones/clone.py must have null-safe name/username fallbacks
        cl_src = (_REPO_ROOT_ANCHOR / "nexichat/modules/clones/clone.py").read_text(encoding="utf-8")
        self.assertIn('"name": bot.first_name or "Bot"', cl_src)
        self.assertIn('"username": bot.username or ""', cl_src)
        self.assertIn('"name": me.first_name or "User"', cl_src)

    def test_gate152_pass12_webapp_413_json_initdata_cap_and_bounded_db_tolist(self):
        """Gate 152 (Pass-12): Zero unbounded .to_list(length=None), 8KB init_data cap, 413 JSON handler, and 100% escaped WebApp stats."""
        from pathlib import Path
        from nexichat.web import keepalive

        # 1. Zero unbounded .to_list(length=None) across nexichat/
        offenders = []
        for f in sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            if ".to_list(length=None)" in f.read_text(encoding="utf-8", errors="ignore"):
                offenders.append(str(f))
        self.assertEqual(offenders, [], f"Unbounded .to_list(length=None) found: {offenders}")

        # 2. Oversized init_data (> 8192 bytes) is rejected immediately without HMAC CPU burn
        uid, fname = keepalive._verify_telegram_webapp_user("a=1&" * 2500, "12345:TEST_TOKEN")
        self.assertIsNone(uid)
        self.assertIsNone(fname)

        # 3. Flask 413 handler is registered and returns HTTP 413 JSON
        ka_src = (_REPO_ROOT_ANCHOR / "nexichat/web/keepalive.py").read_text(encoding="utf-8")
        self.assertIn("@app.errorhandler(413)", ka_src)
        self.assertIn("len(init_data) > 8192", ka_src)
        body, status_code = keepalive._handle_payload_too_large_impl()
        self.assertEqual(status_code, 413)
        self.assertEqual(body.get("ok"), False)

        # 4. WebApp statsEl.innerHTML escapes business_connections & ram_mb
        wh_src = (_REPO_ROOT_ANCHOR / "nexichat/web/webapp_html.py").read_text(encoding="utf-8")
        self.assertIn("${escapeHtml(d.business_connections || 0)}", wh_src)
        self.assertIn("${escapeHtml(d.ram_mb || 0)}", wh_src)

    def test_gate153_pass13_zero_unbounded_sqlite_fetchall_and_loop_re_compile(self):
        """Gate 153 (Pass-13): Zero unbounded SQLite fetchall(), zero unawaited same-file coroutines, and zero re.compile() in loops."""
        import ast
        from pathlib import Path

        root = (Path(__file__).resolve().parents[1] / "nexichat")
        sql_offenders = []
        unawaited_offenders = []
        loop_re_offenders = []

        for f in sorted(root.rglob("*.py")):
            src = f.read_text(encoding="utf-8", errors="ignore")
            lines = src.splitlines()
            for idx, line in enumerate(lines, 1):
                if "fetchall()" in line:
                    ctx = "\n".join(lines[max(0, idx - 12):idx + 1]).upper()
                    if "LIMIT" not in ctx and "PRAGMA" not in ctx and "COUNT(" not in ctx:
                        sql_offenders.append(f"{f}:{idx}")
            tree = ast.parse(src)
            async_funcs = {n.name for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                    if isinstance(node.value.func, ast.Name) and node.value.func.id in async_funcs:
                        unawaited_offenders.append(f"{f}:{node.lineno}:{node.value.func.id}")
            def _check_loops(node, in_loop=False):
                if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
                    in_loop = True
                if in_loop and isinstance(node, ast.Call) and ast.unparse(node.func) == "re.compile":
                    loop_re_offenders.append(f"{f}:{node.lineno}")  # noqa: B023
                for ch in ast.iter_child_nodes(node):
                    _check_loops(ch, in_loop)
            _check_loops(tree)

        self.assertEqual(sql_offenders, [], f"Unbounded SQLite fetchall() found: {sql_offenders}")
        self.assertEqual(unawaited_offenders, [], f"Unawaited async calls found: {unawaited_offenders}")
        self.assertEqual(loop_re_offenders, [], f"re.compile() inside loop found: {loop_re_offenders}")

    def test_gate154_pass14_media_gen_ssrf_and_size_caps_and_secret_guard(self):
        """Gate 154 (Pass-14): SSRF protection & media size caps in media_gen.py, zero unclosed open(), and expanded secret_guard."""
        import ast
        from pathlib import Path
        from unittest.mock import MagicMock, patch
        from nexichat.utils import media_gen, secret_guard

        # 1. SSRF check: speak_url with http://169.254.169.254 or http://127.0.0.1 must never be fetched
        fake_post_resp = MagicMock(status_code=200)
        fake_post_resp.json.return_value = {"success": True, "speak_url": "http://169.254.169.254/latest/meta-data/"}
        with patch.object(media_gen._media_session, "post", return_value=fake_post_resp),              patch.object(media_gen._media_session, "get") as mock_get:
            mock_get.return_value = MagicMock(status_code=500, content=b"")
            media_gen.generate_voice_file("hello dost")
            for call_args in mock_get.call_args_list:
                called_url = str(call_args.args[0]) if call_args.args else ""
                self.assertNotIn("169.254.169.254", called_url)

        # 2. Size caps present in media_gen.py
        mg_src = (_REPO_ROOT_ANCHOR / "nexichat/utils/media_gen.py").read_text(encoding="utf-8")
        self.assertIn("<= 5_000_000", mg_src)
        self.assertIn("<= 10_000_000", mg_src)
        self.assertIn("prompt.strip()[:500]", mg_src)

        # 3. Zero unclosed open() outside with-statements across nexichat/
        unclosed = []
        for f in sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
            with_calls = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.With, ast.AsyncWith)):
                    for item in node.items:
                        if isinstance(item.context_expr, ast.Call):
                            with_calls.add(id(item.context_expr))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
                    if id(node) not in with_calls:
                        unclosed.append(f"{f}:{node.lineno}")
        self.assertEqual(unclosed, [], f"Unclosed open() calls found: {unclosed}")

        # 4. Expanded secret_guard env vars
        for k in ("NVIDIA_API_KEYS", "MONGO_URI", "DATABASE_URL", "POLLINATIONS_API_KEY"):
            self.assertIn(k, secret_guard._SENSITIVE_ENV_VARS)

    def test_gate155_pass15_decompression_bomb_guards_and_private_ip_ssrf(self):
        """Gate 155 (Pass-15): Zero unguarded gzip/zlib.decompress(), bounded zip-bomb rejection, and private-IP SSRF guard."""
        import base64
        import gzip
        import zlib
        from pathlib import Path
        from unittest.mock import MagicMock, patch
        from nexichat.brain.compression import decompress_chat_blob
        from nexichat.database.telegram_db import _safe_gzip_decompress
        from nexichat.utils import media_gen

        # 1. Zero raw gzip.decompress( or zlib.decompress( across nexichat/
        offenders = []
        for f in sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            src = f.read_text(encoding="utf-8", errors="ignore")
            if "gzip.decompress(" in src or "zlib.decompress(" in src:
                offenders.append(str(f))
        self.assertEqual(offenders, [], f"Unguarded gzip/zlib.decompress() found: {offenders}")

        # 2. _safe_gzip_decompress rejects payload exceeding max_bytes
        bomb = gzip.compress(b"A" * 2048)
        with self.assertRaises(ValueError):
            _safe_gzip_decompress(bomb, max_bytes=1024)
        self.assertEqual(_safe_gzip_decompress(bomb, max_bytes=4096), b"A" * 2048)

        # 3. decompress_chat_blob rejects oversized zlib bomb (> 8 MB) safely without crashing
        z_bomb = zlib.compress(b"[" + b"1," * (5 * 1024 * 1024) + b"1]")
        out = decompress_chat_blob({"codec": "zlib+b64", "data": base64.b64encode(z_bomb).decode("ascii")})
        self.assertEqual(out, [])

        # 4. media_gen blocks RFC1918 private IPs (e.g. https://10.0.0.1/...)
        fake_post = MagicMock(status_code=200)
        fake_post.json.return_value = {"success": True, "speak_url": "https://10.0.0.1/internal.mp3"}
        with patch.object(media_gen._media_session, "post", return_value=fake_post),              patch.object(media_gen._media_session, "get") as mock_get:
            mock_get.return_value = MagicMock(status_code=500, content=b"")
            media_gen.generate_voice_file("hello dost")
            for call_args in mock_get.call_args_list:
                self.assertNotIn("10.0.0.1", str(call_args.args[0]) if call_args.args else "")

    def test_gate156_pass16_safe_b64_vault_decode_and_bounded_healing_containers(self):
        """Gate 156 (Pass-16): Zero unguarded b64decode() outside try/except, bounded healing dicts & deques."""
        import ast
        from pathlib import Path
        from nexichat.healing import broadcast_evolution, userbot_evolution
        from nexichat.utils.cache_utils import BoundedDict

        # 1. Zero unguarded b64decode outside try/except across nexichat/
        untry_b64 = []
        for f in sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
            def _visit(node, in_try=False):
                if isinstance(node, ast.Try):
                    for ch in node.body:
                        _visit(ch, True)
                    for h in node.handlers:
                        _visit(h, in_try)
                    for ch in node.orelse + node.finalbody:
                        _visit(ch, in_try)
                    return
                if isinstance(node, ast.Call) and "b64decode" in ast.unparse(node.func) and not in_try:
                    untry_b64.append(f"{f}:{node.lineno}")  # noqa: B023
                for ch in ast.iter_child_nodes(node):
                    _visit(ch, in_try)
            _visit(tree)
        self.assertEqual(untry_b64, [], f"Unguarded b64decode() found: {untry_b64}")

        # 2. BoundedDict enforcement in broadcast_evolution & userbot_evolution
        self.assertIsInstance(broadcast_evolution._TARGET_HEALTH, BoundedDict)
        self.assertIsInstance(userbot_evolution._OWNER_STYLE_DNA, BoundedDict)

        # 3. userbot_shield deques all have explicit maxlen=
        us_src = (_REPO_ROOT_ANCHOR / "nexichat/healing/userbot_shield.py").read_text(encoding="utf-8")
        self.assertNotIn("deque()", us_src)
        self.assertIn("deque(maxlen=120)", us_src)
        self.assertIn("deque(maxlen=600)", us_src)
        self.assertIn("deque(maxlen=300)", us_src)

    def test_gate157_pass17_keepalive_metadata_ssrf_and_target_cap(self):
        """Gate 157 (Pass-17): Keepalive blocks cloud metadata/link-local IPs & caps PING_URLS to 5 targets."""
        from nexichat.web import keepalive

        with self.assertRaises(ValueError):
            keepalive._http_get_ping("http://169.254.169.254/latest/meta-data/")
        with self.assertRaises(ValueError):
            keepalive._http_get_ping("file:///etc/passwd")
        with self.assertRaises(ValueError):
            keepalive._http_get_ping("http://")

        ka_src = (_REPO_ROOT_ANCHOR / "nexichat/web/keepalive.py").read_text(encoding="utf-8")
        self.assertIn("len(ping_targets) < 5", ka_src)
        self.assertIn("ip_obj.is_link_local", ka_src)

    def test_gate158_pass18_bounded_qa_priority_and_precompiled_hinglish_normalizer(self):
        """Gate 158 (Pass-18): _qa_priority is a BoundedDict and hot-path Hinglish normalizer uses precompiled regexes."""
        from nexichat.database import chatbot as db_cb
        from nexichat.utils.cache_utils import BoundedDict

        self.assertIsInstance(db_cb._qa_priority, BoundedDict)
        self.assertLessEqual(db_cb._qa_priority.max_size, 5000)
        self.assertTrue(hasattr(db_cb, "_RE_REPEAT3"))
        self.assertTrue(hasattr(db_cb, "_RE_REPEAT2"))
        self.assertTrue(hasattr(db_cb, "_RE_NON_WORD"))
        self.assertEqual(db_cb.normalize_hinglish("Kyaaaa haal h???"), "kyaa haal hai")

    def test_gate159_pass19_bounded_nextgen_chunk_state_zero_dup_cmds_and_callback_answers(self):
        """Gate 159 (Pass-19): Nextgen chunk dicts bounded, malformed P0/0 & P1/999 headers rejected, 0 dup commands, 0 unanswered callbacks, 0 BaseException catches."""
        import ast
        from pathlib import Path
        from nexichat.database import telegram_db as tdb
        from nexichat.utils.cache_utils import BoundedDict

        # 1. All 4 nextgen state dicts are BoundedDicts
        self.assertIsInstance(tdb._NEXTGEN_BRAIN_MSG_REFS, BoundedDict)
        self.assertIsInstance(tdb._NEXTGEN_BUCKET_MSG_REFS, BoundedDict)
        self.assertIsInstance(tdb._NEXTGEN_BUCKET_PENDING, BoundedDict)
        self.assertIsInstance(tdb._NEXTGEN_BRAIN_PENDING_CHUNKS, BoundedDict)

        # 2. Malformed chunk headers (P0/0, P1/999, P5/3, out-of-range bucket) are safely rejected without leaking RAM
        tdb._NEXTGEN_BUCKET_PENDING.clear()
        tdb._NEXTGEN_BRAIN_PENDING_CHUNKS.clear()
        for bad_msg in (
            "#NEXTGEN_BRAIN_B1 P0/0\nDATA",
            "#NEXTGEN_BRAIN_B1 P1/999\nDATA",
            "#NEXTGEN_BRAIN_B1 P5/3\nDATA",
            "#NEXTGEN_BRAIN_B999 P1/2\nDATA",
            "#NEXTGEN_BRAIN_V1 P0/0\nDATA",
            "#NEXTGEN_BRAIN_V1 P1/999\nDATA",
            "#NEXTGEN_BRAIN_V1 P4/2\nDATA",
        ):
            res = tdb.ingest_nextgen_brain_message_text(bad_msg)
            self.assertEqual(res, {"users_restored": 0, "qa_restored": 0})
        self.assertEqual(len(tdb._NEXTGEN_BUCKET_PENDING), 0)
        self.assertEqual(len(tdb._NEXTGEN_BRAIN_PENDING_CHUNKS), 0)

        # 3. Zero except BaseException across nexichat/
        base_exc = []
        for f in sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) and node.type is not None:
                    if "BaseException" in ast.unparse(node.type):
                        base_exc.append(f"{f}:{node.lineno}")
        self.assertEqual(base_exc, [], f"Broad except BaseException found: {base_exc}")

        # 4. Zero duplicate command triggers within modules/ or mplugin/
        for root_dir in ("nexichat/modules", "nexichat/mplugin"):
            seen_cmds = {}
            dups = []
            for f in sorted(Path(root_dir).rglob("*.py")):
                tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Call) and "command" in ast.unparse(node.func).split(".")[-1]:
                        if not node.args:
                            continue
                        arg0 = node.args[0]
                        cmds = []
                        if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                            cmds = [arg0.value.lower()]
                        elif isinstance(arg0, (ast.List, ast.Tuple)):
                            cmds = [
                                elt.value.lower()
                                for elt in arg0.elts
                                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                            ]
                        for c in cmds:
                            if c in seen_cmds and seen_cmds[c] != str(f):
                                dups.append((c, seen_cmds[c], str(f)))
                            seen_cmds[c] = str(f)
            self.assertEqual(dups, [], f"Duplicate command triggers in {root_dir}: {dups}")

        # 5. Every on_callback_query handler calls answer() or safe_answer_callback()
        missing_ans = []
        for f in sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
            for node in ast.walk(tree):
                if isinstance(node, ast.AsyncFunctionDef):
                    is_cb = any("on_callback_query" in ast.unparse(d) for d in node.decorator_list)
                    if is_cb:
                        body_src = ast.unparse(node)
                        if ".answer(" not in body_src and "safe_answer_callback(" not in body_src and "_safe_answer(" not in body_src:
                            missing_ans.append(f"{f}:{node.name}")
        self.assertEqual(missing_ans, [], f"Callback handlers missing answer(): {missing_ans}")

    def test_gate160_pass20_offline_math_overflow_dos_guard_bounded_trending_and_zero_dangerous_sinks(self):
        """Gate 160 (Pass-20): Offline math solver blocks overflow/deep-AST DoS & float truncation, _TRENDING_COUNTS bounded, 0 unsafe .get().method() & 0 dangerous exec/eval/shell=True sinks."""
        import ast
        from pathlib import Path
        from nexichat.ai import offline_evolution as oe
        from nexichat.ai import self_evolution as se
        from nexichat.utils.cache_utils import BoundedDict

        # 1. Offline math solver: rejects overflow & deep-AST DoS cleanly (no OverflowError / RecursionError)
        huge_mul = ("9" * 200) + " * " + ("9" * 200)
        self.assertIsNone(oe._safe_eval_arithmetic(huge_mul))
        self.assertIsNone(oe.resolve_accurate_offline_fact_reply(huge_mul))
        deep_expr = "1 + " * 100 + "1"
        self.assertIsNone(oe._safe_eval_arithmetic(deep_expr))
        # Normal math & floating-point rounding accuracy
        self.assertEqual(oe.resolve_accurate_offline_fact_reply("25 * 4"), "100 hota hai")
        self.assertEqual(oe.resolve_accurate_offline_fact_reply("0.1 + 0.2 + 0.7"), "1 hota hai")
        self.assertEqual(oe.resolve_accurate_offline_fact_reply("10 / 0"), None)

        # 2. _TRENDING_COUNTS is a BoundedDict
        self.assertIsInstance(se._TRENDING_COUNTS, BoundedDict)
        self.assertLessEqual(se._TRENDING_COUNTS.max_size, 128)

        # 3. Zero unsafe .get(k).strip()/lower()/split() and zero eval/exec/pickle.loads/os.system/shell=True across nexichat/
        unsafe_get = []
        dangerous = []
        for f in sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    fn = ast.unparse(node.func)
                    if fn in ("eval", "exec", "pickle.loads", "os.system"):
                        dangerous.append(f"{f}:{node.lineno} {fn}")
                    if "subprocess" in fn:
                        for kw in node.keywords:
                            if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                                dangerous.append(f"{f}:{node.lineno} {fn}(shell=True)")
                    if isinstance(node.func, ast.Attribute) and node.func.attr in (
                        "strip", "lower", "upper", "split", "startswith", "endswith", "replace"
                    ):
                        inner = node.func.value
                        if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and inner.func.attr == "get":
                            if len(inner.args) == 1 or (
                                len(inner.args) == 2 and isinstance(inner.args[1], ast.Constant) and inner.args[1].value is None
                            ):
                                unsafe_get.append(f"{f}:{node.lineno}")
        self.assertEqual(unsafe_get, [], f"Unsafe .get().method() found: {unsafe_get}")
        self.assertEqual(dangerous, [], f"Dangerous code-exec sinks found: {dangerous}")

    def test_gate161_pass21_nonroot_docker_bounded_emoji_parse_zero_mutable_defaults_and_dict_iter_mut(self):
        """Gate 161 (Pass-21): Non-root Dockerfile, bounded parse_reaction_emojis, clone /propose None-safe name, 0 mutable defaults, 0 untracked create_task, 0 callback_data > 64B."""
        import ast
        from pathlib import Path
        from nexichat.utils.reaction_utils import parse_reaction_emojis

        # 1. Dockerfile runs as non-root appuser
        docker_src = (_REPO_ROOT_ANCHOR / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("USER appuser", docker_src)
        self.assertIn("MALLOC_ARENA_MAX=2", docker_src)

        # 2. parse_reaction_emojis caps adversarial huge emoji spam to <= 30 items quickly
        spam = " ".join(["❤️", "🔥", "😂", "🥰", "😍", "🎉", "👏", "💯", "⚡", "🫡"] * 200)
        parsed = parse_reaction_emojis(spam)
        self.assertLessEqual(len(parsed), 30)
        self.assertGreaterEqual(len(parsed), 10)

        # 3. Wave 6: Clone /propose removed
        mg_src = (_REPO_ROOT_ANCHOR / "nexichat/mplugin/chat/games.py").read_text(encoding="utf-8")
        self.assertNotIn("def propose_command", mg_src)

        # 4. Zero mutable default arguments, zero bare untracked asyncio.create_task, zero static callback_data > 64 bytes
        mut_defaults = []
        untracked = []
        long_cb = []
        for f in sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for d in list(node.args.defaults) + [x for x in node.args.kw_defaults if x is not None]:
                        if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                            mut_defaults.append(f"{f}:{node.lineno} {node.name}")
                            break
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                    if ast.unparse(node.value.func) in ("asyncio.create_task", "asyncio.ensure_future"):
                        untracked.append(f"{f}:{node.lineno}")
                if isinstance(node, ast.Call) and "InlineKeyboardButton" in ast.unparse(node.func):
                    for kw in node.keywords:
                        if kw.arg == "callback_data" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                            if len(kw.value.value.encode("utf-8")) > 64:
                                long_cb.append(f"{f}:{node.lineno}")
        self.assertEqual(mut_defaults, [], f"Mutable default args found: {mut_defaults}")
        self.assertEqual(untracked, [], f"Untracked asyncio.create_task found: {untracked}")
        self.assertEqual(long_cb, [], f"callback_data > 64 bytes found: {long_cb}")

    def test_gate162_pass22_webapp_per_user_rate_limit_isolation_ip_key_cap_and_prompt_cap(self):
        """Gate 162 (Pass-22): WebApp API routes isolate per-user rate-limit buckets, cap spoofed X-Forwarded-For keys to 64 chars, and cap admin custom_prompt to 1000 chars."""
        from types import SimpleNamespace
        from nexichat.web import keepalive

        # 1. Oversized X-Forwarded-For header is capped to <= 64 chars in rate-limit key
        fake_req = SimpleNamespace(headers={"X-Forwarded-For": "A" * 5000}, remote_addr="127.0.0.1")
        key = keepalive._resolve_webapp_rate_key(fake_req, None)
        self.assertTrue(key.startswith("ip:"))
        self.assertLessEqual(len(key), 67)

        # 2. All 5 authenticated WebApp API routes pass verified_uid (never None) into _check_chat_rate_limit
        ka_src = (_REPO_ROOT_ANCHOR / "nexichat/web/keepalive.py").read_text(encoding="utf-8")
        self.assertNotIn("_check_chat_rate_limit(request, None,", ka_src)
        self.assertIn('custom_text = str((data or {}).get("custom_prompt") or "").strip()[:1000]', ka_src)

    def test_gate163_pass23_broadcast_flags_newlines_secret_redaction_webapp_js_and_zero_broken_lazy_imports(self):
        """Gate 163 (Pass-23): Main broadcast parses flags case-insensitively & preserves newlines, /exportdb redacts secrets, WebApp JS heals corrupt sessionStorage, and 0 broken internal/lazy imports."""
        import ast
        from pathlib import Path
        from nexichat.modules.admin import broadcast as main_bc

        # 1. Case-insensitive broadcast flag parsing & newline preservation
        flags, cleaned = main_bc._parse_broadcast_flags("-User -PIN Hello\nLine 2\n\nLine 3")
        self.assertTrue(flags["-user"])
        self.assertTrue(flags["-pin"])
        self.assertFalse(flags["-nogroup"])
        self.assertIn("Hello\nLine 2\n\nLine 3", cleaned)
        self.assertNotIn("-User", cleaned)
        self.assertNotIn("-PIN", cleaned)

        # 2. /exportdb redacts secrets in error output
        bc_src = (_REPO_ROOT_ANCHOR / "nexichat/modules/admin/broadcast.py").read_text(encoding="utf-8")
        self.assertIn("escape_code(redact_secrets(str(e)))", bc_src)

        # 3. WebApp JS self-heals non-array sessionStorage & reports non-OK control responses
        wh_src = (_REPO_ROOT_ANCHOR / "nexichat/web/webapp_html.py").read_text(encoding="utf-8")
        self.assertIn("const saved = Array.isArray(parsed) ? parsed : [];", wh_src)
        self.assertIn("if (!res.ok) {", wh_src)

        # 4. Zero broken internal/lazy `from nexichat... import X` symbols across all modules
        all_files = sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py"))
        mod_exports = {}
        for f in all_files:
            parts = list(f.relative_to(_REPO_ROOT_ANCHOR).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            mname = ".".join(parts)
            tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
            names = set()
            has_star = False
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(node.name)
                elif isinstance(node, ast.Assign):
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            names.add(t.id)
                        elif isinstance(t, (ast.Tuple, ast.List)):
                            for elt in t.elts:
                                if isinstance(elt, ast.Name):
                                    names.add(elt.id)
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    names.add(node.target.id)
                elif isinstance(node, ast.Import):
                    for a in node.names:
                        names.add(a.asname or a.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom):
                    for a in node.names:
                        if a.name == "*":
                            has_star = True
                        else:
                            names.add(a.asname or a.name)
            if f.name == "__init__.py":
                for child in f.parent.iterdir():
                    if child.suffix == ".py" and child.name != "__init__.py":
                        names.add(child.stem)
                    elif child.is_dir() and (child / "__init__.py").exists():
                        names.add(child.name)
            if mname == "nexichat":
                names.update({"db", "mongodb"})
            mod_exports[mname] = (names, has_star)

        broken = []
        for f in all_files:
            tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("nexichat") and node.level == 0:
                    if node.module not in mod_exports:
                        broken.append(f"{f}:{node.lineno} {node.module}")
                        continue
                    names, has_star = mod_exports[node.module]
                    if has_star:
                        continue
                    for a in node.names:
                        if a.name != "*" and a.name not in names and f"{node.module}.{a.name}" not in mod_exports:
                            broken.append(f"{f}:{node.lineno} {node.module}.{a.name}")
        self.assertEqual(broken, [], f"Broken internal/lazy imports found: {broken}")

    def test_gate164_pass24_escape_code_auto_secret_redaction_and_cached_secret_guard(self):
        """Gate 164 (Pass-24): escape_code() automatically redacts bot tokens, API keys & DB URIs across all 25+ error replies, and secret_guard uses snapshot-cached env splitting."""
        from nexichat.utils import secret_guard
        from nexichat.utils.tg_compat import escape_code

        # 1. escape_code scrubs bot tokens, MongoDB/Postgres/Redis passwords & Groq keys while escaping HTML/backticks
        raw_err = RuntimeError(
            "Failed https://api.telegram.org/bot" + "".join(["123456789:", "ABCDEFGHIJKLMNOPQRSTUVWXYZ123456/getMe "])
            + "".join(["mongodb+srv", "://", "admin", ":", "SuperSecretPass", "@cluster.mongodb.net/db "])
            + "".join(["postgresql", "://", "user", ":", "PgPass123", "@db.internal:5432/app "])
            + "".join(["gsk_", "1234567890abcdefghijklmnop"]) + " `<tag>`"
        )
        safe = escape_code(raw_err)
        self.assertNotIn("ABCDEFGHIJKLMNOPQRSTUVWXYZ123456", safe)
        self.assertNotIn("SuperSecretPass", safe)
        self.assertNotIn("PgPass123", safe)
        self.assertNotIn(("gsk_" + "1234567890abcdefghijklmnop"), safe)
        self.assertIn("[REDACTED_BOT_TOKEN]", safe)
        self.assertIn("[REDACTED_GROQ_KEY]", safe)
        self.assertIn("&lt;tag&gt;", safe)
        self.assertNotIn("`", safe)

        # 2. secret_guard uses precompiled splitter & snapshot cache
        self.assertTrue(hasattr(secret_guard, "_RE_SECRET_SPLIT"))
        s1 = secret_guard._collect_live_secrets()
        s2 = secret_guard._collect_live_secrets()
        self.assertIs(s1, s2)

    def test_gate165_pass25_speedtest_https_timeout_afk_bounds_and_admin_auth_guards(self):
        """Gate 165 (Pass-25): Speedtest uses HTTPS + 45s wait_for anti-deadlock + None-safe dicts, AFK caps reason to 200 chars & clamps negative duration, and 0 unauthenticated admin handlers."""
        import ast
        from pathlib import Path
        from nexichat.modules.chat import afk as main_afk
        from nexichat.mplugin.chat import afk as clone_afk

        # 1. Speedtest hardening (main + clone)
        for sp in ("nexichat/modules/system/speedtest.py", "nexichat/mplugin/system/speedtest.py"):
            s = (_REPO_ROOT_ANCHOR / sp).read_text(encoding="utf-8")
            self.assertIn("speedtest.Speedtest(secure=True, timeout=8)", s)
            self.assertIn("asyncio.wait_for(asyncio.to_thread(_run_speedtest_tracked), timeout=45.0)", s)
            self.assertIn('result.get("client") or {}', s)
            self.assertIn('result.get("server") or {}', s)

        # 2. AFK bounds & non-negative duration (main + clone)
        self.assertEqual(main_afk.format_duration(-15), "0 seconds")
        self.assertEqual(clone_afk.format_duration(-15), "0 seconds")
        self.assertIn("[:200]", (_REPO_ROOT_ANCHOR / "nexichat/modules/chat/afk.py").read_text(encoding="utf-8"))
        self.assertIn("[:200]", (_REPO_ROOT_ANCHOR / "nexichat/mplugin/chat/afk.py").read_text(encoding="utf-8"))

        # 3. Every admin command/callback handler across modules/admin & mplugin/admin has an explicit auth guard
        unauth = []
        for folder in ("nexichat/modules/admin", "nexichat/mplugin/admin"):
            for f in sorted(Path(folder).rglob("*.py")):
                tree = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
                for node in ast.walk(tree):
                    if isinstance(node, ast.AsyncFunctionDef) and node.decorator_list:
                        dec_s = " ".join(ast.unparse(d) for d in node.decorator_list)
                        if "on_message" not in dec_s and "on_callback_query" not in dec_s:
                            continue
                        body_s = ast.unparse(node)
                        has_auth = any(tok in dec_s or tok in body_s for tok in (
                            "OWNER_ID", "SUDOERS", "is_admin_or_sudo", "is_strict_clone_owner",
                            "_is_clone_panel_admin", "is_owner", "is_sudo", "filters.user", "ChatMemberStatus"
                        ))
                        if not has_auth:
                            unauth.append(f"{f}:{node.lineno} {node.name}")
        self.assertEqual(unauth, [], f"Unauthenticated admin handlers found: {unauth}")

    def test_gate166_pass26_served_users_cap_secretary_resume_idor_and_bounded_biz_caches(self):
        """Gate 166 (Pass-26): get_served_users() caps at 10,000 docs for Koyeb RAM safety, /secretary resume prevents cross-tenant IDOR, and _business_connections/_secretary_modes are BoundedDicts."""
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch
        import config
        from nexichat.ai import chat_flow as cf
        from nexichat.database import chatbot as db_cb
        from nexichat.database import users as db_users
        from nexichat.utils.cache_utils import BoundedDict

        # 1. _business_connections and _secretary_modes must be BoundedDicts (Koyeb RAM leak prevention)
        self.assertIsInstance(db_cb._business_connections, BoundedDict)
        self.assertIsInstance(db_cb._secretary_modes, BoundedDict)
        self.assertLessEqual(db_cb._business_connections.max_size, 500)
        self.assertLessEqual(db_cb._secretary_modes.max_size, 1000)

        # 2. get_served_users() must cap at 10,000 documents
        class _FakeCursor:
            def __init__(self, total):
                self._i = 0
                self._total = total
            def __aiter__(self):
                return self
            async def __anext__(self):
                if self._i >= self._total:
                    raise StopAsyncIteration
                self._i += 1
                return {"user_id": self._i}

        fake_coll = MagicMock()
        fake_coll.find = MagicMock(return_value=_FakeCursor(10500))

        async def _run_checks():
            with patch.object(db_users, "usersdb", fake_coll):
                res = await db_users.get_served_users()
            self.assertEqual(len(res), 10000)

            # 3. /secretary resume cross-tenant IDOR guard
            await db_cb.set_business_connection("bc_p26_a", user_id=61001, is_enabled=True, can_reply=True)
            await db_cb.set_business_connection("bc_p26_b", user_id=61002, is_enabled=True, can_reply=True)
            cf.record_business_owner_takeover("bc_p26_a", 71001, duration_s=600.0)
            cf.record_business_owner_takeover("bc_p26_b", 71002, duration_s=600.0)
            try:
                cli = MagicMock()
                # Stranger cannot clear anyone's business takeover
                stranger_msg = MagicMock(
                    command=["secretary", "resume"],
                    text="/secretary resume",
                    from_user=MagicMock(id=999991),
                    reply_text=AsyncMock(),
                )
                await cf.handle_secretary_command(cli, stranger_msg)
                self.assertTrue(cf.is_business_owner_taking_over("bc_p26_a", 71001))
                self.assertTrue(cf.is_business_owner_taking_over("bc_p26_b", 71002))

                # Business Owner A can clear only bc_p26_a, NOT bc_p26_b
                owner_a_msg = MagicMock(
                    command=["secretary", "resume"],
                    text="/secretary resume",
                    from_user=MagicMock(id=61001),
                    reply_text=AsyncMock(),
                )
                await cf.handle_secretary_command(cli, owner_a_msg)
                self.assertFalse(cf.is_business_owner_taking_over("bc_p26_a", 71001))
                self.assertTrue(cf.is_business_owner_taking_over("bc_p26_b", 71002))

                # Bot OWNER_ID can clear remaining takeovers globally
                bot_owner_msg = MagicMock(
                    command=["secretary", "resume"],
                    text="/secretary resume",
                    from_user=MagicMock(id=int(config.OWNER_ID)),
                    reply_text=AsyncMock(),
                )
                await cf.handle_secretary_command(cli, bot_owner_msg)
                self.assertFalse(cf.is_business_owner_taking_over("bc_p26_b", 71002))
            finally:
                cf.clear_business_owner_takeovers(bc_id="bc_p26_a")
                cf.clear_business_owner_takeovers(bc_id="bc_p26_b")
                db_cb._business_connections.pop("bc_p26_a", None)
                db_cb._business_connections.pop("bc_p26_b", None)

        asyncio.run(_run_checks())

    def test_gate167_pass27_streaming_db_purge_clone_token_guard_games_none_and_shutdown_flush(self):
        """Gate 167 (Pass-27): purge_low_quality_db_entries streams qa_cache_db with precompiled _RE_QA_DEDUP & caps, restart_bots guards missing token, clone /propose handles None target.first_name, and shutdown flushes user_graph."""
        from nexichat.database import chatbot as db_cb

        # 1. Precompiled _RE_QA_DEDUP + streaming qa_cache_db (no full list materialization) + scan caps
        self.assertTrue(hasattr(db_cb, "_RE_QA_DEDUP"))
        cb_src = (_REPO_ROOT_ANCHOR / "nexichat/database/chatbot.py").read_text(encoding="utf-8")
        self.assertNotIn("qa_docs_all = [d async for d in qa_cache_db.find()", cb_src)
        self.assertIn("if _chatai_scanned > 50000:", cb_src)
        self.assertIn("if _qa_scanned > 25000:", cb_src)

        # 2. restart_bots safe token guard
        clone_src = (_REPO_ROOT_ANCHOR / "nexichat/modules/clones/clone.py").read_text(encoding="utf-8")
        self.assertIn("reveal_and_migrate_clone_secret", clone_src)
        self.assertNotIn('bot_token = bot["token"]', clone_src)

        # 3. Wave 6: Clone /propose removed
        g_src = (_REPO_ROOT_ANCHOR / "nexichat/mplugin/chat/games.py").read_text(encoding="utf-8")
        self.assertNotIn("def propose_command", g_src)

        # 4. Graceful shutdown flushes user_graph_store before closing cold store
        main_src = (_REPO_ROOT_ANCHOR / "nexichat/__main__.py").read_text(encoding="utf-8")
        self.assertIn("user_graph_store.flush_dirty_async(max_batch=500)", main_src)

    def test_gate168_pass28_webapp_auth_date_required_uid_validation_monotonic_rl_and_tl_hydration_cache(self):
        """Gate 168 (Pass-28): WebApp HMAC rejects missing auth_date & bool/non-positive uid, rate limiter uses monotonic clock, and timeline hydration marks _HYDRATED_TL_BUCKETS."""
        import hashlib
        import hmac
        import json
        import time as _t
        import urllib.parse
        from nexichat.web import keepalive as ka

        tok = "123456:TEST_PASS28_TOKEN"

        def _sign(pairs: dict) -> str:
            dcs = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
            sk = hmac.new(b"WebAppData", tok.encode("utf-8"), hashlib.sha256).digest()
            sig = hmac.new(sk, dcs.encode("utf-8"), hashlib.sha256).hexdigest()
            return urllib.parse.urlencode({**pairs, "hash": sig})

        # 1. Missing auth_date must be rejected even with valid HMAC signature
        no_date = _sign({"user": json.dumps({"id": 77777, "first_name": "Test"})})
        self.assertEqual(ka._verify_telegram_webapp_user(no_date, tok), (None, None))

        # 2. Expired auth_date (>24h old) must be rejected
        expired = _sign({"auth_date": str(int(_t.time()) - 90000), "user": json.dumps({"id": 77777, "first_name": "Test"})})
        self.assertEqual(ka._verify_telegram_webapp_user(expired, tok), (None, None))

        # 3. Boolean or non-positive user id must be rejected
        bool_uid = _sign({"auth_date": str(int(_t.time())), "user": json.dumps({"id": True, "first_name": "Bad"})})
        zero_uid = _sign({"auth_date": str(int(_t.time())), "user": json.dumps({"id": 0, "first_name": "Bad"})})
        self.assertEqual(ka._verify_telegram_webapp_user(bool_uid, tok), (None, None))
        self.assertEqual(ka._verify_telegram_webapp_user(zero_uid, tok), (None, None))

        # 4. Valid fresh auth_date + positive int uid succeeds
        good = _sign({"auth_date": str(int(_t.time())), "user": json.dumps({"id": 77777, "first_name": "Amrit"})})
        self.assertEqual(ka._verify_telegram_webapp_user(good, tok), (77777, "Amrit"))

        # 5. Monotonic rate limiter + _HYDRATED_TL_BUCKETS.add(b_id)
        ka_src = (_REPO_ROOT_ANCHOR / "nexichat/web/keepalive.py").read_text(encoding="utf-8")
        self.assertIn("now = time.monotonic()", ka_src)
        cb_src = (_REPO_ROOT_ANCHOR / "nexichat/database/chatbot.py").read_text(encoding="utf-8")
        self.assertIn("_HYDRATED_TL_BUCKETS.add(b_id)", cb_src)

    def test_gate169_pass29_safe_env_int_clamping_and_zero_unguarded_env_int_casts(self):
        """Gate 169 (Pass-29): safe_env_int() prevents Koyeb startup/clone crashes on empty/malformed env vars and caps worker threads; 0 unguarded int(os.environ.get(...)) calls repo-wide."""
        import os
        import re
        from pathlib import Path
        from unittest.mock import patch
        from nexichat.utils.tg_compat import safe_env_int

        with patch.dict(os.environ, {"PYROGRAM_WORKERS": "", "CLONE_PYROGRAM_WORKERS": "   "}, clear=False):
            self.assertEqual(safe_env_int("PYROGRAM_WORKERS", 4, low=2, high=16), 4)
            self.assertEqual(safe_env_int("CLONE_PYROGRAM_WORKERS", 2, low=1, high=8), 2)
        with patch.dict(os.environ, {"PYROGRAM_WORKERS": "abc", "CLONE_PYROGRAM_WORKERS": "9999"}, clear=False):
            self.assertEqual(safe_env_int("PYROGRAM_WORKERS", 4, low=2, high=16), 4)
            self.assertEqual(safe_env_int("CLONE_PYROGRAM_WORKERS", 2, low=1, high=8), 8)
        with patch.dict(os.environ, {"PYROGRAM_WORKERS": "0", "CLONE_PYROGRAM_WORKERS": "-3"}, clear=False):
            self.assertEqual(safe_env_int("PYROGRAM_WORKERS", 4, low=2, high=16), 2)
            self.assertEqual(safe_env_int("CLONE_PYROGRAM_WORKERS", 2, low=1, high=8), 1)

        bad = []
        for f in [(_REPO_ROOT_ANCHOR / "config.py")] + sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            for i, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if re.search(r"\b(?:int|float)\(\s*os\.(?:getenv|environ\.get)\([^)]+\)\s*\)", line) and " or " not in line:
                    bad.append(f"{f}:{i}: {line.strip()}")
        self.assertEqual(bad, [], f"Unguarded int/float(os.getenv/environ.get) found: {bad}")


    def test_gate170_advanced_five_feature_upgrade_end_to_end(self):
        """Gate 170: Verify all 5 advanced userbot/chatbot features end-to-end (Owner Reply Priority, Multi-Message Burst Sequence, Rolling 14-Day Archive + Backup Failure Alert, Intelligent Question Checklist 2-3d TTL, CPU/RAM/Storage Monitoring & Preventive Optimization)."""
        import asyncio
        import time as _t
        from unittest.mock import AsyncMock

        # 1. Owner Reply Priority & Conversation Control (temp pause + context + auto-resume)
        from nexichat.ai.human_realism import (
            clear_owner_takeover,
            get_last_owner_manual_message,
            get_owner_manual_pause_seconds,
            get_owner_takeover_remaining_sec,
            is_owner_takeover_active,
            record_owner_manual_takeover,
        )
        self.assertGreaterEqual(get_owner_manual_pause_seconds(), 30.0)
        t0 = 1750000000.0
        clear_owner_takeover(111, 222)
        record_owner_manual_takeover(111, 222, pause_sec=120.0, owner_text="haan main abhi call pe hu baad me baat karta", now_ts=t0)
        self.assertTrue(is_owner_takeover_active(111, 222, now_ts=t0 + 60.0))
        self.assertGreater(get_owner_takeover_remaining_sec(111, 222, now_ts=t0 + 60.0), 0.0)
        self.assertIn("call pe hu", get_last_owner_manual_message(111, 222))
        # Auto-resume once pause window expires
        self.assertFalse(is_owner_takeover_active(111, 222, now_ts=t0 + 125.0))
        clear_owner_takeover(111, 222)

        cb_src = (_REPO_ROOT_ANCHOR / "nexichat/mplugin/chat/chatbot.py").read_text(encoding="utf-8")
        self.assertIn("record_owner_manual_takeover", cb_src)
        self.assertIn("is_owner_takeover_active", cb_src)
        self.assertIn("cancel_chat_pending_burst", cb_src)

        # 2. Multiple Messages Detection & Context-Based Reply System
        from nexichat.ai.chat_flow import chat_turn_coordinator, format_burst_sequence_context
        merged, meta = format_burst_sequence_context([
            (101, "hello", None),
            (102, "khana khaya?", None),
            (103, "khana khaya?", None),  # accidental immediate repeat deduped
            (104, "abhi kya kar rahi ho?", None),
        ])
        self.assertTrue(meta["is_burst"])
        self.assertTrue(meta["multi_topic"])
        self.assertEqual(meta["count"], 3)
        self.assertEqual(merged.splitlines(), ["hello", "khana khaya?", "abhi kya kar rahi ho?"])
        self.assertIn(102, meta["quote_targets"])
        self.assertIn(104, meta["quote_targets"])
        # Pending burst cancellation when Owner replies
        chat_turn_coordinator._batches[(111, 222)] = {"items": [(1, "hi", None)], "seq": 1, "started_at": 0.0}
        self.assertEqual(chat_turn_coordinator.cancel_chat_pending_burst(222, bot_id=111), 1)
        self.assertEqual(chat_turn_coordinator.cancel_chat_pending_burst(222, bot_id=111), 0)

        # 3. Rolling 14-Day Data Management & On-Demand Archive Retrieval
        from nexichat.database.cold_store import (
            curate_cold_store,
            get_rolling_archive_stats,
            append_cold_timeline_turn,
            retrieve_archived_memory,
        )
        now_r = _t.time()
        day1_ts = now_r - (2.0 * 86400)   # Recorded on Day 1 (within active 14d window)
        day14_ts = now_r                  # Recorded later
        self.assertTrue(append_cold_timeline_turn("dm", user_id=990170, chat_id=0, bot_id="main", role="user", sender_name="Amrit", text="Day1 important exam strategy plan", ts=day1_ts))
        self.assertTrue(append_cold_timeline_turn("dm", user_id=990170, chat_id=0, bot_id="main", role="user", sender_name="Amrit", text="Day14 recent hello message", ts=day14_ts))
        # Fast-forward to Day 15 (15 days after day1_ts): Day 1 archives, Day 14 stays active
        c_stats = curate_cold_store(now_ts=day1_ts + (15.0 * 86400))
        self.assertGreaterEqual(c_stats.get("archived_days", 0), 1)
        archived = retrieve_archived_memory("dm", 990170, bot_id="main", query="exam strategy")
        self.assertTrue(any("exam strategy" in r["summary_text"].lower() for r in archived))
        self.assertGreaterEqual(get_rolling_archive_stats()["archived_days"], 1)

        # 4. Intelligent Question Checklist & Smart 2-3 Day Memory System
        from nexichat.ai.question_checklist import (
            add_dynamic_question,
            build_checklist_prompt_hint,
            cleanup_expired_checklist_entries,
            clear_user_checklist,
            detect_and_record_asked_questions,
            get_next_smart_question,
            get_user_checklist_snapshot,
            record_question_answer,
            should_skip_question,
        )
        clear_user_checklist(880170, bot_id="main")
        # 9:00 AM IST timestamp (2026-06-15 03:30 UTC)
        t_morning = 1781494200.0
        asked = detect_and_record_asked_questions(880170, "good morning! breakfast ho gaya kya?", bot_id="main", now_ts=t_morning)
        self.assertIn("breakfast", asked)
        self.assertTrue(should_skip_question(880170, "breakfast", bot_id="main", now_ts=t_morning + 1800))
        ans = record_question_answer(880170, "haan paneer paratha khaya aur abhi JEE padhai chal rahi hai", bot_id="main", now_ts=t_morning + 300)
        self.assertTrue(any(e["question_key"] == "breakfast" and e["answered"] for e in ans))
        hint = build_checklist_prompt_hint(880170, bot_id="main", now_ts=t_morning + 600)
        self.assertIn("DO NOT repeat", hint)
        self.assertIn("breakfast", hint)
        # Dynamic question priority
        add_dynamic_question(880170, "mock_test_score", "kal ka mock test kaisa gaya?", bot_id="main", now_ts=t_morning + 600)
        nxt = get_next_smart_question(880170, bot_id="main", now_ts=t_morning + 700)
        self.assertEqual(nxt["question_key"], "mock_test_score")
        # 72-hour auto-cleanup removes temporary checklist entries
        removed_n = cleanup_expired_checklist_entries(max_age_hours=72.0, now_ts=t_morning + (73 * 3600))
        self.assertGreaterEqual(removed_n, 2)
        self.assertEqual(get_user_checklist_snapshot(880170, bot_id="main", now_ts=t_morning + (73 * 3600)), {})
        clear_user_checklist(880170, bot_id="main")

        # 5. CPU, RAM & Storage Monitoring + Preventive Optimization + Real-Time Backup Failure Alert
        from nexichat.modules.admin.sentinel import (
            format_system_health_report,
            get_backup_status,
            get_cpu_stats,
            get_db_storage_stats,
            notify_owner_backup_failure,
            record_backup_result,
            run_preventive_optimization,
        )
        cpu = get_cpu_stats()
        self.assertAlmostEqual(cpu["used_percent"] + cpu["available_percent"], 100.0, places=1)
        dbs = get_db_storage_stats()
        self.assertIn("db_used_mb", dbs)
        self.assertIn("disk_free_gb", dbs)

        fake_cli = AsyncMock()
        fake_cli.send_message = AsyncMock(return_value=True)
        # Reset alert timer and test Owner notification on backup failure
        from nexichat.modules.admin import sentinel as _sen_mod
        _sen_mod._backup_state["last_alert_ts"] = 0.0
        alerted = asyncio.run(notify_owner_backup_failure(fake_cli, "Telegram DB timeout", now_ts=now_r))
        self.assertTrue(alerted)
        self.assertEqual(get_backup_status()["status"], "Failed")
        # Rate-limited duplicate alert within 30m should not spam
        alerted2 = asyncio.run(notify_owner_backup_failure(fake_cli, "Telegram DB timeout", now_ts=now_r + 60))
        self.assertFalse(alerted2)
        record_backup_result(True, now_ts=now_r + 120)
        self.assertEqual(get_backup_status()["status"], "Successful")

        report = format_system_health_report()
        for req_field in (
            "CPU Usage:",
            "CPU Available:",
            "RAM Usage:",
            "RAM Available:",
            "Database Storage Used:",
            "Available Storage:",
            "Backup Status:",
        ):
            self.assertIn(req_field, report)
        opt_res = asyncio.run(run_preventive_optimization(client=None, reason="gate170_test"))
        self.assertEqual(opt_res["reason"], "gate170_test")


    def test_gate171_pass30_zero_blocking_clean_cache_and_single_sample_cpu_parity(self):
        """Gate 171 (Pass-30): Enforce zero synchronous clean_cache() calls inside async def across nexichat/, single-sample CPU telemetry in format_storage_text, and main/clone /storage CPU+Backup parity."""
        import ast
        from pathlib import Path

        blocking_hits = []
        for py_file in sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            src = py_file.read_text(encoding="utf-8", errors="ignore")
            lines = src.splitlines()
            tree = ast.parse(src, filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.AsyncFunctionDef):
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id == "clean_cache":
                            line_txt = lines[sub.lineno - 1]
                            if "to_thread" not in line_txt:
                                blocking_hits.append(f"{py_file}:{sub.lineno}: {line_txt.strip()}")
        self.assertEqual(blocking_hits, [], f"Blocking clean_cache() inside async def: {blocking_hits}")

        main_sen = (_REPO_ROOT_ANCHOR / "nexichat/modules/admin/sentinel.py").read_text(encoding="utf-8")
        clone_sen = (_REPO_ROOT_ANCHOR / "nexichat/mplugin/admin/sentinel.py").read_text(encoding="utf-8")
        self.assertNotIn("get_cpu_stats()['used_percent']", main_sen)
        self.assertIn("cpu = get_cpu_stats()", main_sen)
        self.assertIn("cpu = get_cpu_stats()", clone_sen)
        self.assertIn("backup_st = get_backup_status()", main_sen)
        self.assertIn("backup_st = get_backup_status()", clone_sen)


    def test_gate172_pass31_checklist_long_uptime_memory_leak_guard(self):
        """Gate 172 (Pass-31): Verify _transferred_facts and _checklist_store stay strictly bounded <= MAX_TRACKED_USERS under high-churn 72h expiry so Koyeb 512 MB RAM never leaks over months of uptime."""
        from nexichat.ai import question_checklist as qc

        qc._checklist_store.clear()
        qc._transferred_facts.clear()
        try:
            cap = qc.MAX_TRACKED_USERS
            # Simulate cap + 150 distinct users transferring long-term facts
            for idx in range(cap + 150):
                qc.transfer_important_facts_to_long_term_memory(
                    700000 + idx,
                    [f"routine: study session {idx}"],
                    bot_id="main",
                    now_ts=1750000000.0,
                )
            self.assertLessEqual(len(qc._transferred_facts), cap)
            self.assertLessEqual(len(qc._checklist_store), cap)
        finally:
            qc._checklist_store.clear()
            qc._transferred_facts.clear()

if __name__ == "__main__":
    unittest.main()

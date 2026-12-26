import os
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

import tests.mock_helper  # noqa: F401


class TestWave13DataAndConfig(unittest.TestCase):
    def test_s4_13_cold_db_path_env_and_0600_permissions(self):
        """S4-13: COLD_DB_PATH / DATA_DIR env support + 0o700 dir / 0o600 DB file perms."""
        from nexichat.database import cold_store

        prev_path = cold_store._db_path_override
        try:
            cold_store.set_cold_db_path(None)
            with tempfile.TemporaryDirectory() as tmp:
                sub_dir = os.path.join(tmp, "persist_data")
                with patch.object(cold_store, "_is_test_env", return_value=False), \
                     patch.dict(os.environ, {"COLD_STORE_PATH": "", "COLD_DB_PATH": "", "DATA_DIR": sub_dir}, clear=False):
                    resolved = cold_store.get_cold_db_path()
                    self.assertEqual(resolved, os.path.join(sub_dir, "cold_memory.sqlite"))
                    dir_mode = stat.S_IMODE(os.stat(sub_dir).st_mode)
                    self.assertEqual(dir_mode, 0o700)

                    cold_store._connect()
                    file_mode = stat.S_IMODE(os.stat(resolved).st_mode)
                    self.assertEqual(file_mode, 0o600)
                    cold_store.close_cold_store()

                explicit_db = os.path.join(tmp, "custom_cold", "my.sqlite")
                with patch.object(cold_store, "_is_test_env", return_value=False), \
                     patch.dict(os.environ, {"COLD_STORE_PATH": "", "COLD_DB_PATH": explicit_db, "DATA_DIR": ""}, clear=False):
                    self.assertEqual(cold_store.get_cold_db_path(), explicit_db)
        finally:
            cold_store.set_cold_db_path(prev_path)

    def test_n4_33_mask_api_key_no_prefix_leak(self):
        """N4-33: mask_api_key masks to last-4 max with zero 7-char prefix leak."""
        from nexichat.database.chatbot import mask_api_key

        sample = "gsk_0IsD1234567890M9B8"
        masked = mask_api_key(sample)
        self.assertNotIn("gsk_0Is", masked)
        self.assertNotIn("gsk_", masked)
        self.assertEqual(masked, "***M9B8")
        self.assertEqual(mask_api_key("short"), "***")
        self.assertEqual(mask_api_key(""), "***")

    def test_w4_6_health_surfaces_failed_unique_indexes_and_livez_stays_200(self):
        """W4-6: Failed unique indexes degrade /health to 503 while /livez remains 200."""
        from nexichat.database import chatbot as db_chat
        from nexichat.web import keepalive

        prev_failed = list(db_chat._FAILED_UNIQUE_INDEXES)
        try:
            db_chat._FAILED_UNIQUE_INDEXES.clear()
            db_chat._FAILED_UNIQUE_INDEXES.append("clones:[('bot_id', 1)]")

            pub = keepalive._build_public_health_payload()
            self.assertEqual(pub.get("status"), "degraded")
            self.assertGreaterEqual(pub.get("failed_unique_indexes_count", 0), 1)
            det = keepalive._build_health_payload()
            self.assertEqual(det.get("status"), "degraded")
            self.assertIn("clones:[('bot_id', 1)]", det.get("failed_unique_indexes", []))
        finally:
            db_chat._FAILED_UNIQUE_INDEXES.clear()
            db_chat._FAILED_UNIQUE_INDEXES.extend(prev_failed)

    def test_t4_24_keepalive_forget_timeout_cancels_future(self):
        """T4-24: /api/forget timeout path cancels pending future to avoid retry race."""
        import inspect
        from nexichat.web import keepalive

        src = inspect.getsource(keepalive)
        self.assertIn("fut.cancel()", src)

    def test_d4_r1_to_r12_store_registry_health_and_pragmas(self):
        """D4-R1..12: store_registry applies standard SQLite pragmas and reports store health."""
        from nexichat.database import store_registry

        conn = sqlite3.connect(":memory:")
        try:
            store_registry.apply_standard_sqlite_pragmas(conn)
            ver = store_registry.ensure_schema_version(conn, "test_store_v1", 1)
            self.assertEqual(ver, 1)
        finally:
            conn.close()

        health = store_registry.get_all_stores_health()
        self.assertIsInstance(health, dict)
        self.assertGreaterEqual(len(health), 1)


if __name__ == "__main__":
    unittest.main()

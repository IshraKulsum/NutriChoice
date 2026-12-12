"""Tests for Vercel serverless configuration, security hardening, PostgreSQL adapter, and migration."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from services.who_standards import check_reference_status, clear_standards_cache
import nutripal
import app as nutricare_app
import config
import db
from scripts.migrate_sqlite_to_postgres import (
    TABLE_MIGRATION_ORDER,
    MigrationError,
    migrate_sqlite_to_postgres,
)
from scripts.sync_public_static import PUBLIC_STATIC, SRC_STATIC


class _FakeRawCursor:
    def __init__(self, one_row=None, all_rows=None, rowcount=1):
        self._one = one_row
        self._all = all_rows or []
        self.rowcount = rowcount
        self.executed = []
        self.many_executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def executemany(self, sql, seq):
        self.many_executed.append((sql, list(seq)))

    def fetchone(self):
        return self._one

    def fetchall(self):
        return list(self._all)

    def close(self):
        pass


class _FakeRawPgConnection:
    def __init__(self, cursor_one=None, cursor_all=None):
        self.cursor_one = cursor_one
        self.cursor_all = cursor_all
        self.cursors = []
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self, row_factory=None):
        cur = _FakeRawCursor(one_row=self.cursor_one, all_rows=self.cursor_all)
        self.cursors.append(cur)
        return cur

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


class VercelAndPostgresTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.test_db = Path(self.tmp_dir.name) / "test_deploy.db"
        shutil.copy2(config.DATABASE, self.test_db)
        self._orig_db = config.DATABASE
        config.DATABASE = self.test_db
        nutricare_app.app.config["TESTING"] = True
        self.client = nutricare_app.app.test_client()

    def tearDown(self):
        config.DATABASE = self._orig_db
        config.FORCE_SQLITE = False
        config.TEST_DATABASE_URL = ""
        self.tmp_dir.cleanup()

    def test_vercel_config_and_runtime_files(self):
        base = config.BASE_DIR
        self.assertTrue((base / "vercel.json").exists())
        self.assertTrue((base / ".python-version").exists())
        self.assertTrue((base / ".vercelignore").exists())
        self.assertEqual((base / ".python-version").read_text(encoding="utf-8").strip(), "3.12")

        vcfg = json.loads((base / "vercel.json").read_text(encoding="utf-8"))
        self.assertIn("functions", vcfg)
        self.assertIn("app.py", vcfg["functions"])
        self.assertGreaterEqual(vcfg["functions"]["app.py"]["maxDuration"], 30)
        excl = vcfg["functions"]["app.py"]["excludeFiles"]
        self.assertIn("tests/**", excl)
        self.assertIn("static/**", excl)
        self.assertNotIn("data/**", excl)

        reqs = (base / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("Flask", reqs)
        self.assertIn("psycopg[binary]", reqs)
        self.assertIn("google-genai", reqs)

        env_ex = (base / ".env.example").read_text(encoding="utf-8")
        for key in ("DATABASE_URL", "SECRET_KEY", "GEMINI_API_KEY", "ADMIN_PASSCODE"):
            self.assertIn(key, env_ex)
        self.assertNotIn("AIza", env_ex)

    def test_public_static_mirrors_static_byte_for_byte(self):
        self.assertTrue(PUBLIC_STATIC.is_dir())
        src_files = {
            p.relative_to(SRC_STATIC).as_posix(): p
            for p in SRC_STATIC.rglob("*")
            if p.is_file()
        }
        pub_files = {
            p.relative_to(PUBLIC_STATIC).as_posix(): p
            for p in PUBLIC_STATIC.rglob("*")
            if p.is_file()
        }
        self.assertEqual(set(src_files.keys()), set(pub_files.keys()))
        for rel, src_path in src_files.items():
            self.assertEqual(
                src_path.read_bytes(),
                pub_files[rel].read_bytes(),
                f"Mismatch between static/{rel} and public/static/{rel}",
            )

    def test_postgres_url_normalization_and_isolation(self):
        self.assertEqual(
            config.normalize_postgres_url("postgres://u:p%401@ep-pooler.neon.tech/neondb?pgbouncer=true"),
            "postgresql://u:p%401@ep-pooler.neon.tech/neondb?sslmode=require",
        )
        self.assertEqual(
            config.normalize_postgres_url("postgresql://u:p@localhost:5432/nutricare"),
            "postgresql://u:p@localhost:5432/nutricare",
        )
        # Isolated test DB override must prevent env DATABASE_URL from leaking into unit tests
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://u:p@example.neon.tech/db"}, clear=False):
            self.assertEqual(config.get_database_url(), "")

        # When DATABASE points to default DB, direct prefers UNPOOLED while runtime prefers POOLED
        config.DATABASE = config.DEFAULT_DATABASE
        try:
            with patch.dict(
                os.environ,
                {
                    "DATABASE_URL": "postgresql://u:p@ep-base.neon.tech/db",
                    "DATABASE_URL_POOLED": "postgresql://u:p@ep-pooler.neon.tech/db",
                    "DATABASE_URL_UNPOOLED": "postgresql://u:p@ep-direct.neon.tech/db",
                },
                clear=False,
            ):
                self.assertIn("ep-pooler.neon.tech", config.get_database_url(direct=False))
                self.assertIn("ep-direct.neon.tech", config.get_database_url(direct=True))
        finally:
            config.DATABASE = self.test_db

    def test_secret_key_required_on_vercel_without_file_writes(self):
        orig_vercel = config.IS_VERCEL
        try:
            config.IS_VERCEL = True
            with patch.dict(os.environ, {"SECRET_KEY": ""}, clear=False):
                with self.assertRaises(RuntimeError):
                    config.load_secret_key()
            with patch.dict(os.environ, {"SECRET_KEY": "a-very-strong-random-test-secret-key"}, clear=False):
                self.assertEqual(config.load_secret_key(), "a-very-strong-random-test-secret-key")
        finally:
            config.IS_VERCEL = orig_vercel

    def test_qmark_sql_translation_and_hybrid_row(self):
        sql = "SELECT 'what? 100%' AS note FROM children WHERE LOWER(name) LIKE LOWER(?) ESCAPE '\\' AND id = ?"
        translated = db.translate_qmark_sql(sql, has_params=True)
        self.assertEqual(
            translated,
            "SELECT 'what? 100%%' AS note FROM children WHERE LOWER(name) LIKE LOWER(%s) ESCAPE '\\' AND id = %s",
        )

        # Without params literal % must remain untouched
        no_param = db.translate_qmark_sql("SELECT '100%' AS pct", has_params=False)
        self.assertEqual(no_param, "SELECT '100%' AS pct")

        row = db.HybridRow({"id": 7, "name": "Test"})
        self.assertEqual(row[0], 7)
        self.assertEqual(row[1], "Test")
        self.assertEqual(row["id"], 7)
        self.assertEqual(row.get("name"), "Test")
        self.assertEqual(dict(row), {"id": 7, "name": "Test"})

    def test_postgres_wrapper_and_insert_returning_id(self):
        raw = _FakeRawPgConnection(cursor_one={"id": 42})
        wrapper = db.PostgresConnectionWrapper(raw)
        new_id = db.insert_returning_id(
            wrapper,
            "INSERT INTO food_items (name, food_group, short_description, detailed_description) VALUES (?, ?, ?, ?)",
            ("Ragi", "Cereals & Millets", "Millet", "Calcium-rich millet"),
        )
        self.assertEqual(new_id, 42)
        exec_sql, exec_params = raw.cursors[0].executed[0]
        self.assertTrue(exec_sql.endswith("RETURNING id"))
        self.assertEqual(exec_sql.count("%s"), 4)
        self.assertEqual(len(exec_params), 4)

        with self.assertRaises(NotImplementedError):
            _ = wrapper.execute("SELECT 1").lastrowid

    def test_healthz_favicon_and_cache_security_headers(self):
        health = self.client.get("/healthz")
        self.assertEqual(health.status_code, 200)
        payload = health.get_json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["database"], "connected")
        self.assertEqual(payload["engine"], "sqlite")
        # Never leak secret or child PII on health endpoint
        self.assertNotIn("max", health.get_data(as_text=True).lower())

        fav = self.client.get("/favicon.ico", follow_redirects=False)
        self.assertEqual(fav.status_code, 307)
        self.assertIn("/static/images/favicon.svg", fav.headers.get("Location", ""))

        dash = self.client.get("/dashboard")
        self.assertEqual(dash.status_code, 200)
        self.assertIn("no-store", dash.headers.get("Cache-Control", ""))
        self.assertEqual(dash.headers.get("X-Content-Type-Options"), "nosniff")

        # ProxyFix should trust X-Forwarded-Proto: https cleanly
        proxied = self.client.get(
            "/dashboard",
            headers={"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.9"},
        )
        self.assertEqual(proxied.status_code, 200)
        self.assertIn("max-age=31536000", proxied.headers.get("Strict-Transport-Security", ""))

    def test_migration_dry_run_verifies_all_tables_and_fks(self):
        result = migrate_sqlite_to_postgres(
            sqlite_path=self.test_db,
            postgres_url="",
            dry_run=True,
            skip_backup=True,
        )
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["fk_orphans"], 0)
        self.assertEqual(len(result["tables"]), len(TABLE_MIGRATION_ORDER))
        self.assertEqual(result["tables"]["children"]["sqlite_count"], 3)
        self.assertEqual(result["tables"]["growth_records"]["sqlite_count"], 7)
        self.assertEqual(result["tables"]["meal_plan_days"]["sqlite_count"], 210)
        self.assertEqual(result["tables"]["food_catalog"]["sqlite_count"], 16)

        with self.assertRaises(MigrationError):
            migrate_sqlite_to_postgres(sqlite_path=self.test_db, postgres_url="", dry_run=False, skip_backup=True)

    def test_nutripal_model_not_found_fallback_to_flash_lite(self):
        attempts = []

        class _FallbackModels:
            def generate_content(self, model, contents, config):
                attempts.append(model)
                if model == "gemini-2.5-flash":
                    raise RuntimeError("404 NOT_FOUND: model is no longer available to new users")
                return type("Resp", (), {"text": "Ragi belongs to Cereals & Millets."})()

        class _FallbackClient:
            def __init__(self, api_key, http_options=None):
                self.models = _FallbackModels()

        class _FallbackGenAI:
            Client = _FallbackClient

        nutripal.reset_rate_limiter()
        orig_key = nutripal.GEMINI_API_KEY
        orig_model = nutripal.GEMINI_MODEL
        orig_genai = nutripal.genai
        try:
            resp = self.client.get("/nutripal")
            self.assertEqual(resp.status_code, 200)
            with self.client.session_transaction() as sess:
                token = sess["_csrf_token"]

            nutripal.GEMINI_API_KEY = "test-only-dummy-key"
            nutripal.GEMINI_MODEL = "gemini-2.5-flash"
            nutripal.genai = _FallbackGenAI
            r = self.client.post(
                "/ask-nutripal",
                json={"question": "What food group does ragi belong to?"},
                headers={"X-CSRFToken": token},
            )
            self.assertEqual(r.status_code, 200)
            data = r.get_json()
            self.assertEqual(data["mode"], "gemini_ai")
            self.assertTrue(data["ai_generated"])
            self.assertEqual(attempts, ["gemini-2.5-flash", "gemini-3.5-flash-lite"])
        finally:
            nutripal.GEMINI_API_KEY = orig_key
            nutripal.GEMINI_MODEL = orig_model
            nutripal.genai = orig_genai
            nutripal.reset_rate_limiter()

    def test_who_standards_lf_and_crlf_checksums_and_tamper_guard(self):
        lf_dir = Path(self.tmp_dir.name) / "who_lf"
        shutil.copytree(config.WHO_STANDARDS_DIR, lf_dir)
        for fname in ("weianthro.txt", "lenanthro.txt", "wflanthro.txt", "wfhanthro.txt"):
            p = lf_dir / fname
            p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))

        clear_standards_cache()
        ok, reason = check_reference_status(lf_dir)
        self.assertTrue(ok, reason)

        # Tampering 1 byte must still fail verification cleanly
        wei = lf_dir / "weianthro.txt"
        wei.write_bytes(wei.read_bytes() + b"\n0\t0\t0\t0\t0\n")
        clear_standards_cache()
        ok_bad, reason_bad = check_reference_status(lf_dir)
        self.assertFalse(ok_bad)
        self.assertIn("Checksum mismatch", reason_bad)
        clear_standards_cache()


if __name__ == "__main__":
    unittest.main()

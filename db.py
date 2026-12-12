"""Dual-engine database wrapper (SQLite local / PostgreSQL production), retry logic, and migrations."""

from contextlib import contextmanager
import os
import sqlite3
import time

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # Graceful fallback when running SQLite-only without psycopg installed
    psycopg = None
    dict_row = None

import config

if psycopg is not None:
    DBIntegrityError = (sqlite3.IntegrityError, psycopg.IntegrityError)
    DBOperationalError = (sqlite3.OperationalError, psycopg.OperationalError, psycopg.InterfaceError)
else:
    DBIntegrityError = (sqlite3.IntegrityError,)
    DBOperationalError = (sqlite3.OperationalError,)


class HybridRow(dict):
    """Dict-like row supporting column names, .get(), dict(), and positional row[i] access."""

    def __init__(self, mapping):
        super().__init__(mapping)
        self._pos_values = tuple(mapping.values())

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._pos_values[key]
        return super().__getitem__(key)


def translate_qmark_sql(sql: str, has_params: bool = True) -> str:
    """Translate SQLite '?' placeholders outside quotes/comments to psycopg '%s' placeholders."""
    out: list[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_double = False
    in_line_comment = False
    in_block_comment = False

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        if in_line_comment:
            if has_params and ch == "%":
                out.append("%%")
            else:
                out.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue

        if in_block_comment:
            if ch == "*" and nxt == "/":
                out.append("*/")
                in_block_comment = False
                i += 2
                continue
            out.append("%%" if (has_params and ch == "%") else ch)
            i += 1
            continue

        if in_single:
            if ch == "'":
                if nxt == "'":
                    out.append("''")
                    i += 2
                    continue
                in_single = False
            out.append("%%" if (has_params and ch == "%") else ch)
            i += 1
            continue

        if in_double:
            if ch == '"':
                if nxt == '"':
                    out.append('""')
                    i += 2
                    continue
                in_double = False
            out.append("%%" if (has_params and ch == "%") else ch)
            i += 1
            continue

        # Outside literals and comments
        if ch == "-" and nxt == "-":
            out.append("--")
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            out.append("/*")
            in_block_comment = True
            i += 2
            continue
        if ch == "'":
            out.append(ch)
            in_single = True
            i += 1
            continue
        if ch == '"':
            out.append(ch)
            in_double = True
            i += 1
            continue
        if ch == "?":
            out.append("%s")
            i += 1
            continue
        if has_params and ch == "%":
            out.append("%%")
            i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


class PostgresCursorWrapper:
    """Wrap psycopg cursor so fetchone/fetchall return HybridRow (supporting row[0] and row['col'])."""

    def __init__(self, cursor):
        self._cur = cursor

    def fetchone(self):
        row = self._cur.fetchone()
        return HybridRow(row) if row is not None else None

    def fetchall(self):
        return [HybridRow(row) for row in self._cur.fetchall()]

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    @property
    def lastrowid(self):
        raise NotImplementedError(
            "Use db.insert_returning_id(conn, sql, params) for cross-engine primary key retrieval."
        )

    def close(self) -> None:
        self._cur.close()


class PostgresConnectionWrapper:
    """Expose a SQLite-compatible execute/executemany surface over a psycopg connection."""

    backend = "postgres"

    def __init__(self, raw_connection):
        self._raw = raw_connection

    def execute(self, sql: str, params=None) -> PostgresCursorWrapper:
        has_params = bool(params)
        translated = translate_qmark_sql(sql, has_params=has_params)
        cur = self._raw.cursor(row_factory=dict_row)
        if has_params:
            cur.execute(translated, tuple(params))
        else:
            cur.execute(translated)
        return PostgresCursorWrapper(cur)

    def executemany(self, sql: str, seq_of_params) -> PostgresCursorWrapper:
        items = list(seq_of_params)
        cur = self._raw.cursor(row_factory=dict_row)
        if not items:
            return PostgresCursorWrapper(cur)
        translated = translate_qmark_sql(sql, has_params=True)
        cur.executemany(translated, [tuple(p) for p in items])
        return PostgresCursorWrapper(cur)

    def commit(self) -> None:
        self._raw.commit()

    def rollback(self) -> None:
        self._raw.rollback()

    def close(self) -> None:
        self._raw.close()


def is_postgres_active(direct: bool = False) -> bool:
    """Return True when PostgreSQL (e.g. Neon) is configured as the active backend."""
    return bool(config.get_database_url(direct=direct))


def get_backend_name(connection=None) -> str:
    """Identify whether a connection or active runtime uses 'postgres' or 'sqlite'."""
    if connection is not None:
        return "postgres" if getattr(connection, "backend", "") == "postgres" else "sqlite"
    return "postgres" if is_postgres_active() else "sqlite"


@contextmanager
def get_connection(direct: bool = False):
    """Yield a SQLite or PostgreSQL connection with transaction commit/rollback and safe close."""
    pg_url = config.get_database_url(direct=direct)
    if pg_url:
        if psycopg is None:
            raise RuntimeError(
                "DATABASE_URL is configured for PostgreSQL, but psycopg is not installed. "
                "Install dependencies from requirements.txt (psycopg[binary])."
            )
        # Disable implicit prepared statements for serverless poolers (PgBouncer / Neon pooler).
        raw_conn = psycopg.connect(
            pg_url,
            connect_timeout=8,
            prepare_threshold=None,
        )
        wrapper = PostgresConnectionWrapper(raw_conn)
        try:
            yield wrapper
            wrapper.commit()
        except Exception:
            wrapper.rollback()
            raise
        finally:
            wrapper.close()
        return

    connection = sqlite3.connect(config.DATABASE, timeout=5.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    if os.environ.get("NUTRICARE_SQLITE_WAL", "").strip() == "1":
        connection.execute("PRAGMA journal_mode = WAL")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def insert_returning_id(connection, insert_sql: str, params=()) -> int:
    """Insert a row and return its generated integer ID cleanly on SQLite and PostgreSQL."""
    if get_backend_name(connection) == "postgres":
        sql_clean = insert_sql.strip().rstrip(";")
        if "returning" not in sql_clean.lower():
            sql_clean = f"{sql_clean} RETURNING id"
        row = connection.execute(sql_clean, params).fetchone()
        if row is None:
            raise RuntimeError("PostgreSQL INSERT ... RETURNING id did not return an identifier.")
        return int(row[0])

    cur = connection.execute(insert_sql, params)
    return int(cur.lastrowid)


def run_db_with_retry(operation, max_attempts: int = 3):
    """Execute a short DB callable with bounded retries on transient lock/connection errors."""
    last_exc = None
    for attempt in range(max_attempts):
        try:
            return operation()
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            if ("locked" in msg or "busy" in msg) and attempt + 1 < max_attempts:
                last_exc = exc
                time.sleep(0.08 * (attempt + 1))
                continue
            raise
        except DBOperationalError as exc:
            msg = str(exc).lower()
            transient = any(
                token in msg
                for token in ("timeout", "temporarily", "connection", "closed", "terminated", "reset")
            )
            if transient and attempt + 1 < max_attempts:
                last_exc = exc
                time.sleep(0.15 * (attempt + 1))
                continue
            raise
    if last_exc is not None:
        raise last_exc


def escape_like(value: str) -> str:
    """Escape SQL LIKE wildcard characters so user input matches literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _ensure_column(connection, table: str, column: str, definition: str) -> None:
    """Safely add a column to an existing SQLite or PostgreSQL table if missing."""
    if get_backend_name(connection) == "postgres":
        connection.execute(
            f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}"
        )
        return

    existing = {
        row["name"]
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column not in existing:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _ensure_postgres_schema(connection) -> None:
    """Create all PostgreSQL tables and indexes idempotently without dropping existing data."""
    utc_now_expr = "to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"

    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS children (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            name TEXT NOT NULL,
            age INTEGER NOT NULL CHECK(age BETWEEN 0 AND 72),
            gender TEXT NOT NULL CHECK(gender IN ('Male', 'Female', 'Other')),
            guardian TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT {utc_now_expr},
            date_of_birth TEXT NOT NULL DEFAULT '',
            child_notes TEXT NOT NULL DEFAULT ''
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS growth_records (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            child_id INTEGER NOT NULL REFERENCES children(id) ON DELETE CASCADE,
            measurement_date TEXT NOT NULL,
            height DOUBLE PRECISION NOT NULL CHECK(height > 0),
            weight DOUBLE PRECISION NOT NULL CHECK(weight > 0),
            measure_method TEXT NOT NULL DEFAULT '',
            muac_cm DOUBLE PRECISION,
            oedema_status TEXT NOT NULL DEFAULT 'unknown',
            recorded_by TEXT NOT NULL DEFAULT '',
            recorder_role TEXT NOT NULL DEFAULT '',
            measurement_notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT ''
        )
    """)

    # Non-destructive column checks in case tables pre-existed from an earlier schema revision
    _ensure_column(connection, "children", "date_of_birth", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(connection, "children", "child_notes", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(connection, "growth_records", "measure_method", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(connection, "growth_records", "muac_cm", "DOUBLE PRECISION")
    _ensure_column(connection, "growth_records", "oedema_status", "TEXT NOT NULL DEFAULT 'unknown'")
    _ensure_column(connection, "growth_records", "recorded_by", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(connection, "growth_records", "recorder_role", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(connection, "growth_records", "measurement_notes", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(connection, "growth_records", "created_at", "TEXT NOT NULL DEFAULT ''")

    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS meal_plan_days (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            meal_date TEXT NOT NULL,
            week_start TEXT NOT NULL,
            day_name TEXT NOT NULL,
            age_group TEXT NOT NULL,
            meal_type TEXT NOT NULL,
            meal_name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            ingredients TEXT NOT NULL DEFAULT '',
            food_groups TEXT NOT NULL DEFAULT '',
            source_note TEXT NOT NULL DEFAULT '',
            is_sample INTEGER NOT NULL DEFAULT 1 CHECK(is_sample IN (0, 1)),
            reviewed_on TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT {utc_now_expr}
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS food_items (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            food_group TEXT NOT NULL,
            short_description TEXT NOT NULL,
            detailed_description TEXT NOT NULL,
            local_note TEXT NOT NULL DEFAULT '',
            nutrition_points TEXT NOT NULL DEFAULT '',
            icon_key TEXT NOT NULL DEFAULT 'leaf',
            image_filename TEXT NOT NULL DEFAULT '',
            source_name TEXT NOT NULL DEFAULT '',
            source_url_or_reference TEXT NOT NULL DEFAULT '',
            reviewed_on TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS food_alternatives (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            food_item_id INTEGER NOT NULL REFERENCES food_items(id) ON DELETE CASCADE,
            alternative_name TEXT NOT NULL,
            context_note TEXT NOT NULL,
            source_note TEXT NOT NULL DEFAULT ''
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS recipes (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            title TEXT NOT NULL UNIQUE,
            description TEXT NOT NULL,
            age_suitability TEXT NOT NULL DEFAULT '1–6 years',
            prep_time TEXT NOT NULL DEFAULT '15 mins',
            ingredients TEXT NOT NULL,
            steps TEXT NOT NULL,
            food_groups TEXT NOT NULL DEFAULT '',
            icon_key TEXT NOT NULL DEFAULT 'bowl',
            safety_note TEXT NOT NULL,
            source_note TEXT NOT NULL DEFAULT '',
            reviewed_on TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS seasonal_foods (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            food_name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Fruit',
            season_name TEXT NOT NULL DEFAULT 'All-Year',
            month_or_season TEXT NOT NULL,
            region_note TEXT NOT NULL DEFAULT '',
            prep_tip TEXT NOT NULL DEFAULT '',
            icon_key TEXT NOT NULL DEFAULT 'fruit',
            source_note TEXT NOT NULL DEFAULT '',
            reviewed_on TEXT NOT NULL DEFAULT ''
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS quiz_questions (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            question TEXT NOT NULL UNIQUE,
            explanation TEXT NOT NULL,
            topic TEXT NOT NULL DEFAULT 'Food Groups',
            difficulty_label TEXT NOT NULL DEFAULT 'Beginner',
            is_active INTEGER NOT NULL DEFAULT 1,
            source_note TEXT NOT NULL DEFAULT ''
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS quiz_options (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            question_id INTEGER NOT NULL REFERENCES quiz_questions(id) ON DELETE CASCADE,
            option_text TEXT NOT NULL,
            is_correct INTEGER NOT NULL DEFAULT 0
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS daily_facts (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            fact_text TEXT NOT NULL UNIQUE,
            topic TEXT NOT NULL DEFAULT 'Healthy Eating',
            source_note TEXT NOT NULL DEFAULT '',
            reviewer TEXT NOT NULL DEFAULT 'Project Reviewer',
            reviewed_on TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS food_catalog (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            name TEXT NOT NULL,
            local_names TEXT NOT NULL DEFAULT '',
            food_group TEXT NOT NULL,
            age_min_months INTEGER NOT NULL CHECK(age_min_months >= 6),
            age_max_months INTEGER NOT NULL CHECK(age_max_months >= age_min_months),
            texture_guidance TEXT NOT NULL,
            preparation TEXT NOT NULL,
            nutritional_role TEXT NOT NULL,
            allergen_tags TEXT NOT NULL DEFAULT '',
            choking_notes TEXT NOT NULL DEFAULT '',
            safety_precautions TEXT NOT NULL DEFAULT '',
            vegetarian_flag TEXT NOT NULL DEFAULT 'vegetarian',
            local_availability_tags TEXT NOT NULL DEFAULT '',
            affordable_alternatives TEXT NOT NULL DEFAULT '',
            meal_example_title TEXT NOT NULL DEFAULT '',
            icon_key TEXT NOT NULL DEFAULT 'leaf',
            source_url TEXT NOT NULL DEFAULT '',
            reviewed_by TEXT NOT NULL DEFAULT '',
            reviewed_at TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 0,
            UNIQUE(name, age_min_months, age_max_months)
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS food_safety_rules (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            rule_code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            age_min_months INTEGER NOT NULL DEFAULT 0,
            age_max_months INTEGER NOT NULL DEFAULT 72,
            severity TEXT NOT NULL DEFAULT 'warning',
            rule_text TEXT NOT NULL,
            source_url TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            reviewed_by TEXT NOT NULL DEFAULT '',
            reviewed_at TEXT NOT NULL DEFAULT ''
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS play_activities (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            title TEXT NOT NULL UNIQUE,
            age_min_months INTEGER NOT NULL DEFAULT 0,
            age_max_months INTEGER NOT NULL DEFAULT 72,
            age_band_label TEXT NOT NULL,
            domain TEXT NOT NULL DEFAULT 'Play & Communication',
            activity_idea TEXT NOT NULL,
            caregiver_tip TEXT NOT NULL DEFAULT '',
            safety_note TEXT NOT NULL DEFAULT '',
            source_note TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1
        )
    """)
    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS child_food_profile (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            child_id INTEGER NOT NULL UNIQUE REFERENCES children(id) ON DELETE CASCADE,
            allergy_status TEXT NOT NULL DEFAULT 'unknown',
            known_allergens TEXT NOT NULL DEFAULT '',
            dietary_pattern TEXT NOT NULL DEFAULT 'unspecified',
            excluded_foods TEXT NOT NULL DEFAULT '',
            local_unavailable_foods TEXT NOT NULL DEFAULT '',
            feeding_or_swallowing_concerns TEXT NOT NULL DEFAULT 'no',
            medical_red_flags TEXT NOT NULL DEFAULT '',
            clinician_advice_note TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT {utc_now_expr}
        )
    """)
    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS food_suggestions_log (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            child_id INTEGER NOT NULL REFERENCES children(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL DEFAULT {utc_now_expr},
            age_months INTEGER,
            food_catalog_ids TEXT NOT NULL DEFAULT '',
            filters_applied TEXT NOT NULL DEFAULT '',
            disclaimer_version TEXT NOT NULL DEFAULT '',
            generated_by TEXT NOT NULL DEFAULT 'curated_rules',
            viewed_by TEXT NOT NULL DEFAULT ''
        )
    """)
    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS growth_reviews (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            child_id INTEGER NOT NULL REFERENCES children(id) ON DELETE CASCADE,
            measurement_id INTEGER REFERENCES growth_records(id) ON DELETE SET NULL,
            screening_status TEXT NOT NULL,
            overall_severity TEXT NOT NULL DEFAULT 'neutral',
            indicators_json TEXT NOT NULL DEFAULT '{{}}',
            triggers_json TEXT NOT NULL DEFAULT '[]',
            trend_summary TEXT NOT NULL DEFAULT '',
            reviewer_name TEXT NOT NULL DEFAULT '',
            reviewer_role TEXT NOT NULL DEFAULT '',
            review_notes TEXT NOT NULL DEFAULT '',
            referral_needed INTEGER NOT NULL DEFAULT 0,
            reference_version TEXT NOT NULL DEFAULT '',
            reviewed_at TEXT NOT NULL DEFAULT {utc_now_expr},
            created_at TEXT NOT NULL DEFAULT {utc_now_expr}
        )
    """)
    connection.execute(f"""
        CREATE TABLE IF NOT EXISTS referrals (
            id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
            child_id INTEGER NOT NULL REFERENCES children(id) ON DELETE CASCADE,
            growth_review_id INTEGER REFERENCES growth_reviews(id) ON DELETE SET NULL,
            referral_reason TEXT NOT NULL,
            priority_level TEXT NOT NULL DEFAULT 'Review',
            rule_code TEXT NOT NULL DEFAULT '',
            rule_source TEXT NOT NULL DEFAULT '',
            referred_to TEXT NOT NULL DEFAULT '',
            facility_type TEXT NOT NULL DEFAULT '',
            referral_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending Review',
            follow_up_date TEXT NOT NULL DEFAULT '',
            outcome_note TEXT NOT NULL DEFAULT '',
            next_action TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT '',
            reviewer_role TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT {utc_now_expr},
            created_at TEXT NOT NULL DEFAULT {utc_now_expr}
        )
    """)

    _create_shared_indexes(connection)

    # PostgreSQL requires COUNT(*) > 1 in HAVING instead of alias reference
    dup_slots = connection.execute("""
        SELECT week_start, day_name, age_group, meal_type, COUNT(*) AS cnt
        FROM meal_plan_days
        GROUP BY week_start, day_name, age_group, meal_type
        HAVING COUNT(*) > 1
    """).fetchall()
    if not dup_slots:
        connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_meal_unique_slot
            ON meal_plan_days (week_start, day_name, age_group, meal_type)
        """)


def _create_shared_indexes(connection) -> None:
    """Create beneficial secondary indexes supported identically by SQLite and PostgreSQL."""
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_growth_child_date
        ON growth_records (child_id, measurement_date DESC, id DESC)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_meal_week_age_date
        ON meal_plan_days (week_start, age_group, meal_date)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_food_alt_food_id
        ON food_alternatives (food_item_id)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_quiz_opt_q_id
        ON quiz_options (question_id)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_food_catalog_group_age
        ON food_catalog (active, food_group, age_min_months, age_max_months)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_growth_reviews_child
        ON growth_reviews (child_id, reviewed_at DESC, id DESC)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_referrals_child_status
        ON referrals (child_id, status, follow_up_date)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_referrals_status_followup
        ON referrals (status, follow_up_date)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_food_log_child
        ON food_suggestions_log (child_id, created_at DESC)
    """)


def ensure_schema(direct: bool = True):
    """Create missing tables, beneficial indexes, and safe constraints without dropping data."""
    with get_connection(direct=direct) as connection:
        if get_backend_name(connection) == "postgres":
            _ensure_postgres_schema(connection)
            return

        # Existing core tables (preserved verbatim — never dropped or altered destructively)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS children (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                age INTEGER NOT NULL CHECK(age BETWEEN 0 AND 72),
                gender TEXT NOT NULL,
                guardian TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS growth_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                child_id INTEGER NOT NULL,
                measurement_date TEXT NOT NULL,
                height REAL NOT NULL CHECK(height > 0),
                weight REAL NOT NULL CHECK(weight > 0),
                FOREIGN KEY (child_id) REFERENCES children(id) ON DELETE CASCADE
            )
        """)

        # Non-destructive column additions for Growth Support & Referrals
        _ensure_column(connection, "children", "date_of_birth", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(connection, "children", "child_notes", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(connection, "growth_records", "measure_method", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(connection, "growth_records", "muac_cm", "REAL")
        _ensure_column(connection, "growth_records", "oedema_status", "TEXT NOT NULL DEFAULT 'unknown'")
        _ensure_column(connection, "growth_records", "recorded_by", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(connection, "growth_records", "recorder_role", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(connection, "growth_records", "measurement_notes", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(connection, "growth_records", "created_at", "TEXT NOT NULL DEFAULT ''")

        # Weekly meal planner table
        connection.execute("""
            CREATE TABLE IF NOT EXISTS meal_plan_days (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                meal_date TEXT NOT NULL,
                week_start TEXT NOT NULL,
                day_name TEXT NOT NULL,
                age_group TEXT NOT NULL,
                meal_type TEXT NOT NULL,
                meal_name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                ingredients TEXT NOT NULL DEFAULT '',
                food_groups TEXT NOT NULL DEFAULT '',
                source_note TEXT NOT NULL DEFAULT '',
                is_sample INTEGER NOT NULL DEFAULT 1,
                reviewed_on TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Food explorer and local alternatives tables
        connection.execute("""
            CREATE TABLE IF NOT EXISTS food_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                food_group TEXT NOT NULL,
                short_description TEXT NOT NULL,
                detailed_description TEXT NOT NULL,
                local_note TEXT NOT NULL DEFAULT '',
                nutrition_points TEXT NOT NULL DEFAULT '',
                icon_key TEXT NOT NULL DEFAULT 'leaf',
                image_filename TEXT NOT NULL DEFAULT '',
                source_name TEXT NOT NULL DEFAULT '',
                source_url_or_reference TEXT NOT NULL DEFAULT '',
                reviewed_on TEXT NOT NULL DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS food_alternatives (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                food_item_id INTEGER NOT NULL,
                alternative_name TEXT NOT NULL,
                context_note TEXT NOT NULL,
                source_note TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (food_item_id) REFERENCES food_items(id) ON DELETE CASCADE
            )
        """)

        # Healthy recipe cards
        connection.execute("""
            CREATE TABLE IF NOT EXISTS recipes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL,
                age_suitability TEXT NOT NULL DEFAULT '1–6 years',
                prep_time TEXT NOT NULL DEFAULT '15 mins',
                ingredients TEXT NOT NULL,
                steps TEXT NOT NULL,
                food_groups TEXT NOT NULL DEFAULT '',
                icon_key TEXT NOT NULL DEFAULT 'bowl',
                safety_note TEXT NOT NULL,
                source_note TEXT NOT NULL DEFAULT '',
                reviewed_on TEXT NOT NULL DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1
            )
        """)

        # Seasonal food calendar
        connection.execute("""
            CREATE TABLE IF NOT EXISTS seasonal_foods (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                food_name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Fruit',
                season_name TEXT NOT NULL DEFAULT 'All-Year',
                month_or_season TEXT NOT NULL,
                region_note TEXT NOT NULL DEFAULT '',
                prep_tip TEXT NOT NULL DEFAULT '',
                icon_key TEXT NOT NULL DEFAULT 'fruit',
                source_note TEXT NOT NULL DEFAULT '',
                reviewed_on TEXT NOT NULL DEFAULT ''
            )
        """)

        # Quiz questions and options
        connection.execute("""
            CREATE TABLE IF NOT EXISTS quiz_questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question TEXT NOT NULL UNIQUE,
                explanation TEXT NOT NULL,
                topic TEXT NOT NULL DEFAULT 'Food Groups',
                difficulty_label TEXT NOT NULL DEFAULT 'Beginner',
                is_active INTEGER NOT NULL DEFAULT 1,
                source_note TEXT NOT NULL DEFAULT ''
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS quiz_options (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question_id INTEGER NOT NULL,
                option_text TEXT NOT NULL,
                is_correct INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (question_id) REFERENCES quiz_questions(id) ON DELETE CASCADE
            )
        """)

        # Daily rotating reviewed food facts
        connection.execute("""
            CREATE TABLE IF NOT EXISTS daily_facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fact_text TEXT NOT NULL UNIQUE,
                topic TEXT NOT NULL DEFAULT 'Healthy Eating',
                source_note TEXT NOT NULL DEFAULT '',
                reviewer TEXT NOT NULL DEFAULT 'Project Reviewer',
                reviewed_on TEXT NOT NULL DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1
            )
        """)

        # Growth Support, Safe Food Catalogue, Caregiver Preferences & Referrals
        connection.execute("""
            CREATE TABLE IF NOT EXISTS food_catalog (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                local_names TEXT NOT NULL DEFAULT '',
                food_group TEXT NOT NULL,
                age_min_months INTEGER NOT NULL CHECK(age_min_months >= 6),
                age_max_months INTEGER NOT NULL CHECK(age_max_months >= age_min_months),
                texture_guidance TEXT NOT NULL,
                preparation TEXT NOT NULL,
                nutritional_role TEXT NOT NULL,
                allergen_tags TEXT NOT NULL DEFAULT '',
                choking_notes TEXT NOT NULL DEFAULT '',
                safety_precautions TEXT NOT NULL DEFAULT '',
                vegetarian_flag TEXT NOT NULL DEFAULT 'vegetarian',
                local_availability_tags TEXT NOT NULL DEFAULT '',
                affordable_alternatives TEXT NOT NULL DEFAULT '',
                meal_example_title TEXT NOT NULL DEFAULT '',
                icon_key TEXT NOT NULL DEFAULT 'leaf',
                source_url TEXT NOT NULL DEFAULT '',
                reviewed_by TEXT NOT NULL DEFAULT '',
                reviewed_at TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 0,
                UNIQUE(name, age_min_months, age_max_months)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS food_safety_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_code TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                age_min_months INTEGER NOT NULL DEFAULT 0,
                age_max_months INTEGER NOT NULL DEFAULT 72,
                severity TEXT NOT NULL DEFAULT 'warning',
                rule_text TEXT NOT NULL,
                source_url TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1,
                reviewed_by TEXT NOT NULL DEFAULT '',
                reviewed_at TEXT NOT NULL DEFAULT ''
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS play_activities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL UNIQUE,
                age_min_months INTEGER NOT NULL DEFAULT 0,
                age_max_months INTEGER NOT NULL DEFAULT 72,
                age_band_label TEXT NOT NULL,
                domain TEXT NOT NULL DEFAULT 'Play & Communication',
                activity_idea TEXT NOT NULL,
                caregiver_tip TEXT NOT NULL DEFAULT '',
                safety_note TEXT NOT NULL DEFAULT '',
                source_note TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS child_food_profile (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                child_id INTEGER NOT NULL UNIQUE,
                allergy_status TEXT NOT NULL DEFAULT 'unknown',
                known_allergens TEXT NOT NULL DEFAULT '',
                dietary_pattern TEXT NOT NULL DEFAULT 'unspecified',
                excluded_foods TEXT NOT NULL DEFAULT '',
                local_unavailable_foods TEXT NOT NULL DEFAULT '',
                feeding_or_swallowing_concerns TEXT NOT NULL DEFAULT 'no',
                medical_red_flags TEXT NOT NULL DEFAULT '',
                clinician_advice_note TEXT NOT NULL DEFAULT '',
                updated_by TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (child_id) REFERENCES children(id) ON DELETE CASCADE
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS food_suggestions_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                child_id INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                age_months INTEGER,
                food_catalog_ids TEXT NOT NULL DEFAULT '',
                filters_applied TEXT NOT NULL DEFAULT '',
                disclaimer_version TEXT NOT NULL DEFAULT '',
                generated_by TEXT NOT NULL DEFAULT 'curated_rules',
                viewed_by TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (child_id) REFERENCES children(id) ON DELETE CASCADE
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS growth_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                child_id INTEGER NOT NULL,
                measurement_id INTEGER,
                screening_status TEXT NOT NULL,
                overall_severity TEXT NOT NULL DEFAULT 'neutral',
                indicators_json TEXT NOT NULL DEFAULT '{}',
                triggers_json TEXT NOT NULL DEFAULT '[]',
                trend_summary TEXT NOT NULL DEFAULT '',
                reviewer_name TEXT NOT NULL DEFAULT '',
                reviewer_role TEXT NOT NULL DEFAULT '',
                review_notes TEXT NOT NULL DEFAULT '',
                referral_needed INTEGER NOT NULL DEFAULT 0,
                reference_version TEXT NOT NULL DEFAULT '',
                reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (child_id) REFERENCES children(id) ON DELETE CASCADE,
                FOREIGN KEY (measurement_id) REFERENCES growth_records(id) ON DELETE SET NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS referrals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                child_id INTEGER NOT NULL,
                growth_review_id INTEGER,
                referral_reason TEXT NOT NULL,
                priority_level TEXT NOT NULL DEFAULT 'Review',
                rule_code TEXT NOT NULL DEFAULT '',
                rule_source TEXT NOT NULL DEFAULT '',
                referred_to TEXT NOT NULL DEFAULT '',
                facility_type TEXT NOT NULL DEFAULT '',
                referral_date TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Pending Review',
                follow_up_date TEXT NOT NULL DEFAULT '',
                outcome_note TEXT NOT NULL DEFAULT '',
                next_action TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL DEFAULT '',
                reviewer_role TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (child_id) REFERENCES children(id) ON DELETE CASCADE,
                FOREIGN KEY (growth_review_id) REFERENCES growth_reviews(id) ON DELETE SET NULL
            )
        """)

        _create_shared_indexes(connection)

        # Unique meal slot guard: inspect duplicates first and never silently discard data
        dup_slots = connection.execute("""
            SELECT week_start, day_name, age_group, meal_type, COUNT(*) AS cnt
            FROM meal_plan_days
            GROUP BY week_start, day_name, age_group, meal_type
            HAVING COUNT(*) > 1
        """).fetchall()
        if not dup_slots:
            connection.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_meal_unique_slot
                ON meal_plan_days (week_start, day_name, age_group, meal_type)
            """)

        # Defensive validation triggers for existing SQLite tables
        invalid_genders = connection.execute(
            "SELECT COUNT(*) FROM children WHERE gender NOT IN ('Male', 'Female', 'Other')"
        ).fetchone()[0]
        if invalid_genders == 0:
            connection.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_children_gender_insert
                BEFORE INSERT ON children
                WHEN NEW.gender NOT IN ('Male', 'Female', 'Other')
                BEGIN
                    SELECT RAISE(ABORT, 'Invalid gender value');
                END;
            """)
            connection.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_children_gender_update
                BEFORE UPDATE ON children
                WHEN NEW.gender NOT IN ('Male', 'Female', 'Other')
                BEGIN
                    SELECT RAISE(ABORT, 'Invalid gender value');
                END;
            """)

        invalid_sample_flags = connection.execute(
            "SELECT COUNT(*) FROM meal_plan_days WHERE is_sample NOT IN (0, 1)"
        ).fetchone()[0]
        if invalid_sample_flags == 0:
            connection.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_meal_sample_insert
                BEFORE INSERT ON meal_plan_days
                WHEN NEW.is_sample NOT IN (0, 1)
                BEGIN
                    SELECT RAISE(ABORT, 'Invalid is_sample flag');
                END;
            """)
            connection.execute("""
                CREATE TRIGGER IF NOT EXISTS trg_meal_sample_update
                BEFORE UPDATE ON meal_plan_days
                WHEN NEW.is_sample NOT IN (0, 1)
                BEGIN
                    SELECT RAISE(ABORT, 'Invalid is_sample flag');
                END;
            """)

"""Safe SQLite -> PostgreSQL migration and verification utility for NutriCare.

Features:
- Creates a timestamped backup of the SQLite source database before reading.
- Transfers all tables in foreign-key-safe order while preserving primary keys.
- Detects duplicate/conflicting records and fails loudly instead of silently dropping rows.
- Resets PostgreSQL IDENTITY sequences so future inserts continue seamlessly.
- Verifies exact record counts and foreign-key integrity without printing child PII.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sqlite3
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import psycopg

import config
from db import PostgresConnectionWrapper, _ensure_postgres_schema

# Topological parent -> child table order preserving all foreign keys
TABLE_MIGRATION_ORDER = [
    ("children", None),
    ("growth_records", None),
    ("meal_plan_days", ("week_start", "day_name", "age_group", "meal_type")),
    ("food_items", ("name",)),
    ("food_alternatives", None),
    ("recipes", ("title",)),
    ("seasonal_foods", None),
    ("quiz_questions", ("question",)),
    ("quiz_options", None),
    ("daily_facts", ("fact_text",)),
    ("food_catalog", ("name", "age_min_months", "age_max_months")),
    ("food_safety_rules", ("rule_code",)),
    ("play_activities", ("title",)),
    ("child_food_profile", ("child_id",)),
    ("food_suggestions_log", None),
    ("growth_reviews", None),
    ("referrals", None),
]

FOREIGN_KEY_CHECKS = [
    ("growth_records", "child_id", "children", "id", False),
    ("food_alternatives", "food_item_id", "food_items", "id", False),
    ("quiz_options", "question_id", "quiz_questions", "id", False),
    ("child_food_profile", "child_id", "children", "id", False),
    ("food_suggestions_log", "child_id", "children", "id", False),
    ("growth_reviews", "child_id", "children", "id", False),
    ("growth_reviews", "measurement_id", "growth_records", "id", True),
    ("referrals", "child_id", "children", "id", False),
    ("referrals", "growth_review_id", "growth_reviews", "id", True),
]


class MigrationError(RuntimeError):
    """Raised when preflight, duplicate detection, transfer, or verification fails."""


def create_sqlite_backup(sqlite_path: Path, backup_dir: Path | None = None) -> Path:
    """Create a safe timestamped backup copy of the SQLite database."""
    if not sqlite_path.exists():
        raise MigrationError(f"Source SQLite database not found: {sqlite_path}")
    target_dir = backup_dir or (ROOT_DIR / "backups")
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_path = target_dir / f"nutricare_pre_pg_{stamp}.db"
    # Use SQLite online backup API so WAL/active changes are captured consistently.
    src_conn = sqlite3.connect(sqlite_path)
    dst_conn = sqlite3.connect(backup_path)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    return backup_path


def _inspect_sqlite_source(sqlite_conn: sqlite3.Connection) -> dict[str, dict]:
    """Validate SQLite source schema parity, duplicates, and FK consistency before migrating."""
    sqlite_conn.row_factory = sqlite3.Row
    sqlite_conn.execute("PRAGMA foreign_keys = ON")

    fk_issues = sqlite_conn.execute("PRAGMA foreign_key_check").fetchall()
    if fk_issues:
        raise MigrationError(f"Source SQLite database has {len(fk_issues)} foreign-key issue(s).")

    snapshot: dict[str, dict] = {}
    for table_name, unique_cols in TABLE_MIGRATION_ORDER:
        exists = sqlite_conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        if not exists:
            raise MigrationError(f"Expected table missing in SQLite source: {table_name}")

        cols = [r["name"] for r in sqlite_conn.execute(f"PRAGMA table_info({table_name})").fetchall()]
        rows = sqlite_conn.execute(f"SELECT * FROM {table_name} ORDER BY id").fetchall()
        row_dicts = [dict(r) for r in rows]

        if unique_cols:
            seen_keys = set()
            dup_count = 0
            for rd in row_dicts:
                key = tuple(rd.get(c) for c in unique_cols)
                if key in seen_keys:
                    dup_count += 1
                seen_keys.add(key)
            if dup_count:
                raise MigrationError(
                    f"Duplicate unique key rows detected in source SQLite table '{table_name}': {dup_count} duplicate(s)."
                )

        snapshot[table_name] = {
            "columns": cols,
            "rows": row_dicts,
            "count": len(row_dicts),
        }
    return snapshot


def migrate_sqlite_to_postgres(
    sqlite_path: Path,
    postgres_url: str,
    dry_run: bool = False,
    allow_existing: bool = False,
    skip_backup: bool = False,
    hostaddr: str = "",
) -> dict:
    """Safely migrate all tables from SQLite to PostgreSQL and verify counts & foreign keys."""
    if not dry_run and not postgres_url:
        raise MigrationError(
            "PostgreSQL connection URL is missing. Set DATABASE_URL_UNPOOLED or DATABASE_URL, or pass --postgres-url."
        )

    backup_path = None
    if not dry_run and not skip_backup:
        backup_path = create_sqlite_backup(sqlite_path)

    sqlite_conn = sqlite3.connect(sqlite_path)
    try:
        snapshot = _inspect_sqlite_source(sqlite_conn)
    finally:
        sqlite_conn.close()

    summary: dict[str, object] = {
        "dry_run": dry_run,
        "backup_path": str(backup_path) if backup_path else None,
        "tables": {},
        "fk_orphans": 0,
    }

    if dry_run:
        for table_name, _ in TABLE_MIGRATION_ORDER:
            summary["tables"][table_name] = {
                "sqlite_count": snapshot[table_name]["count"],
                "postgres_before": None,
                "inserted": 0,
                "postgres_after": None,
            }
        return summary

    normalized_url = config.normalize_postgres_url(postgres_url)
    if not normalized_url:
        raise MigrationError("Provided PostgreSQL connection URL is invalid (must start with postgres:// or postgresql://).")

    connect_kwargs: dict = {
        "connect_timeout": 15,
        "prepare_threshold": None,
        "keepalives": 1,
        "keepalives_idle": 10,
        "keepalives_interval": 5,
        "keepalives_count": 3,
    }
    if hostaddr.strip():
        connect_kwargs["hostaddr"] = hostaddr.strip()

    with psycopg.connect(normalized_url, **connect_kwargs) as raw_pg:
        pg_wrapper = PostgresConnectionWrapper(raw_pg)
        _ensure_postgres_schema(pg_wrapper)
        raw_pg.commit()

        table_stats: dict[str, dict] = {}
        for table_name, unique_cols in TABLE_MIGRATION_ORDER:
            src_info = snapshot[table_name]
            cols = src_info["columns"]
            rows = src_info["rows"]

            pg_before = pg_wrapper.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
            if pg_before > 0 and not allow_existing:
                raise MigrationError(
                    f"Target PostgreSQL table '{table_name}' already contains {pg_before} row(s). "
                    "Use a clean target database or pass --allow-existing to merge non-conflicting IDs."
                )

            existing_ids = {
                int(r[0])
                for r in pg_wrapper.execute(f"SELECT id FROM {table_name}").fetchall()
            }
            existing_unique = set()
            if unique_cols:
                u_sql = ", ".join(unique_cols)
                for ur in pg_wrapper.execute(f"SELECT {u_sql} FROM {table_name}").fetchall():
                    existing_unique.add(tuple(ur[c] for c in unique_cols))

            rows_to_insert = []
            for rd in rows:
                row_id = int(rd["id"])
                if row_id in existing_ids:
                    continue
                if unique_cols:
                    ukey = tuple(rd.get(c) for c in unique_cols)
                    if ukey in existing_unique:
                        raise MigrationError(
                            f"Unique key collision on table '{table_name}' for row id={row_id} during merge."
                        )
                    existing_unique.add(ukey)
                rows_to_insert.append(tuple(rd[c] for c in cols))

            if rows_to_insert:
                col_list = ", ".join(cols)
                row_ph = "(" + ", ".join(["%s"] * len(cols)) + ")"
                batch_size = 50
                cur = raw_pg.cursor()
                for idx in range(0, len(rows_to_insert), batch_size):
                    chunk = rows_to_insert[idx : idx + batch_size]
                    values_sql = ", ".join([row_ph] * len(chunk))
                    flat_params = [val for row in chunk for val in row]
                    cur.execute(f"INSERT INTO {table_name} ({col_list}) VALUES {values_sql}", flat_params)

            # Synchronize identity sequence after explicit ID insertion
            pg_wrapper.execute(
                f"""
                SELECT setval(
                    pg_get_serial_sequence('{table_name}', 'id'),
                    GREATEST(COALESCE((SELECT MAX(id) FROM {table_name}), 1), 1),
                    EXISTS (SELECT 1 FROM {table_name})
                )
                """
            ).fetchone()

            pg_after = pg_wrapper.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
            expected_min = src_info["count"]
            if pg_after < expected_min:
                raise MigrationError(
                    f"Row count mismatch after migrating '{table_name}': "
                    f"SQLite={expected_min}, PostgreSQL={pg_after}"
                )
            if not allow_existing and pg_after != expected_min:
                raise MigrationError(
                    f"Exact row count verification failed on '{table_name}': "
                    f"SQLite={expected_min}, PostgreSQL={pg_after}"
                )

            table_stats[table_name] = {
                "sqlite_count": expected_min,
                "postgres_before": int(pg_before),
                "inserted": len(rows_to_insert),
                "postgres_after": int(pg_after),
            }

        # Verify all foreign-key relationships in PostgreSQL
        orphan_total = 0
        for child_tbl, fk_col, parent_tbl, pk_col, nullable in FOREIGN_KEY_CHECKS:
            null_guard = f"c.{fk_col} IS NOT NULL AND " if nullable else ""
            orphan_cnt = pg_wrapper.execute(
                f"""
                SELECT COUNT(*) FROM {child_tbl} c
                LEFT JOIN {parent_tbl} p ON c.{fk_col} = p.{pk_col}
                WHERE {null_guard}p.{pk_col} IS NULL
                """
            ).fetchone()[0]
            orphan_total += int(orphan_cnt)
            if orphan_cnt:
                raise MigrationError(
                    f"Foreign-key verification failed: {child_tbl}.{fk_col} has {orphan_cnt} orphan reference(s) to {parent_tbl}.{pk_col}."
                )

        raw_pg.commit()
        summary["tables"] = table_stats
        summary["fk_orphans"] = orphan_total

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate NutriCare SQLite data safely into PostgreSQL.")
    parser.add_argument(
        "--sqlite-path",
        type=Path,
        default=config.DEFAULT_DATABASE,
        help="Path to source SQLite database (default: nutricare.db)",
    )
    parser.add_argument(
        "--postgres-url",
        default="",
        help="Target PostgreSQL URL (defaults to DATABASE_URL_UNPOOLED / DATABASE_URL env vars)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate SQLite source counts, uniqueness, and FK integrity without writing to PostgreSQL.",
    )
    parser.add_argument(
        "--allow-existing",
        action="store_true",
        help="Allow merging missing row IDs when target tables already have records.",
    )
    parser.add_argument(
        "--skip-backup",
        action="store_true",
        help="Skip creating a SQLite backup before running migration (not recommended in production).",
    )
    parser.add_argument(
        "--hostaddr",
        default="",
        help="Optional pre-resolved IPv4/IPv6 host address for libpq TLS connection (preserving SNI).",
    )
    args = parser.parse_args()

    pg_url = args.postgres_url.strip() or config.get_database_url(direct=True)
    result = migrate_sqlite_to_postgres(
        sqlite_path=args.sqlite_path,
        postgres_url=pg_url,
        dry_run=args.dry_run,
        allow_existing=args.allow_existing,
        skip_backup=args.skip_backup,
        hostaddr=args.hostaddr,
    )

    print("Mode:", "DRY-RUN" if result["dry_run"] else "LIVE MIGRATION")
    if result["backup_path"]:
        print("Backup:", result["backup_path"])
    for tbl, info in result["tables"].items():
        if result["dry_run"]:
            print(f"  {tbl:24s} sqlite={info['sqlite_count']}")
        else:
            print(
                f"  {tbl:24s} sqlite={info['sqlite_count']:4d} inserted={info['inserted']:4d} postgres={info['postgres_after']:4d}"
            )
    print(f"Foreign-key orphan references: {result['fk_orphans']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

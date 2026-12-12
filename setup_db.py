"""Idempotent schema migration and validated JSON seed loader for NutriCare.

Running this script safely applies missing tables/indexes/triggers and loads
initial reviewed educational content ONLY into empty tables, preserving all
existing child records, growth history, and maintainer edits.
"""

import os
from datetime import date, timedelta
import json
from pathlib import Path

import config
from config import AGE_GROUP_LABELS, BASE_DIR, DAYS_OF_WEEK, FOOD_GROUP_MAP, MEAL_TYPES
from db import ensure_schema, get_connection, insert_returning_id, is_postgres_active

DATA_DIR = BASE_DIR / "data"

DAY_OFFSETS = {name: idx for idx, name in enumerate(DAYS_OF_WEEK)}


def _current_monday() -> date:
    """Return the Monday of the current calendar week."""
    today = date.today()
    return today - timedelta(days=today.weekday())


def _load_json(filename: str) -> list[dict]:
    path = DATA_DIR / filename
    if not path.exists():
        raise FileNotFoundError(f"Seed data file missing: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Seed data file must contain a JSON list: {path}")
    return data


def _seed_meal_plans(connection) -> None:
    if connection.execute("SELECT COUNT(*) FROM meal_plan_days").fetchone()[0] > 0:
        return

    base_monday = _current_monday()
    items = _load_json("meal_plans_seed.json")
    rows = []
    for item in items:
        week_idx = int(item.get("week_index", 0))
        day_name = str(item.get("day_name", "")).strip()
        age_group = str(item.get("age_group", "")).strip()
        meal_type = str(item.get("meal_type", "")).strip()
        meal_name = str(item.get("meal_name", "")).strip()
        if (
            day_name not in DAY_OFFSETS
            or age_group not in AGE_GROUP_LABELS
            or meal_type not in MEAL_TYPES
            or not meal_name
        ):
            raise ValueError(f"Invalid meal seed entry: {item}")

        week_start = base_monday + timedelta(days=7 * week_idx)
        meal_date = week_start + timedelta(days=DAY_OFFSETS[day_name])
        rows.append((
            meal_date.isoformat(),
            week_start.isoformat(),
            day_name,
            age_group,
            meal_type,
            meal_name,
            str(item.get("description", "")).strip(),
            str(item.get("ingredients", "")).strip(),
            str(item.get("food_groups", "")).strip(),
            str(item.get("source_note", "")).strip(),
            1 if int(item.get("is_sample", 1)) else 0,
            str(item.get("reviewed_on", "")).strip(),
        ))

    connection.executemany(
        """
        INSERT INTO meal_plan_days (
            meal_date, week_start, day_name, age_group, meal_type,
            meal_name, description, ingredients, food_groups,
            source_note, is_sample, reviewed_on
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def _seed_food_items(connection) -> None:
    if connection.execute("SELECT COUNT(*) FROM food_items").fetchone()[0] > 0:
        return

    for item in _load_json("food_items_seed.json"):
        name = str(item.get("name", "")).strip()
        group = str(item.get("food_group", "")).strip()
        if not name or group not in FOOD_GROUP_MAP:
            raise ValueError(f"Invalid food seed entry: {item}")

        food_id = insert_returning_id(
            connection,
            """
            INSERT INTO food_items (
                name, food_group, short_description, detailed_description,
                local_note, nutrition_points, icon_key, image_filename,
                source_name, source_url_or_reference, reviewed_on, is_active
            ) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, 1)
            """,
            (
                name,
                group,
                str(item.get("short_description", "")).strip(),
                str(item.get("detailed_description", "")).strip(),
                str(item.get("local_note", "")).strip(),
                str(item.get("nutrition_points", "")).strip(),
                str(item.get("icon_key", "leaf")).strip(),
                str(item.get("source_name", "")).strip(),
                str(item.get("source_url_or_reference", "")).strip(),
                str(item.get("reviewed_on", "")).strip(),
            ),
        )
        for alt in item.get("alternatives", []):
            connection.execute(
                """
                INSERT INTO food_alternatives (food_item_id, alternative_name, context_note, source_note)
                VALUES (?, ?, ?, ?)
                """,
                (
                    food_id,
                    str(alt.get("alternative_name", "")).strip(),
                    str(alt.get("context_note", "")).strip(),
                    str(alt.get("source_note", "")).strip(),
                ),
            )


def _seed_recipes(connection) -> None:
    if connection.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] > 0:
        return

    rows = [
        (
            str(r["title"]).strip(),
            str(r["description"]).strip(),
            str(r.get("age_suitability", "1–6 years")).strip(),
            str(r.get("prep_time", "15 mins")).strip(),
            str(r["ingredients"]).strip(),
            str(r["steps"]).strip(),
            str(r.get("food_groups", "")).strip(),
            str(r.get("icon_key", "bowl")).strip(),
            str(r["safety_note"]).strip(),
            str(r.get("source_note", "")).strip(),
            str(r.get("reviewed_on", "")).strip(),
        )
        for r in _load_json("recipes_seed.json")
    ]
    connection.executemany(
        """
        INSERT INTO recipes (
            title, description, age_suitability, prep_time, ingredients,
            steps, food_groups, icon_key, safety_note, source_note, reviewed_on, is_active
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
        """,
        rows,
    )


def _seed_seasonal_foods(connection) -> None:
    if connection.execute("SELECT COUNT(*) FROM seasonal_foods").fetchone()[0] > 0:
        return

    rows = [
        (
            str(s["food_name"]).strip(),
            str(s.get("category", "Fruit")).strip(),
            str(s.get("season_name", "All-Year")).strip(),
            str(s["month_or_season"]).strip(),
            str(s.get("region_note", "")).strip(),
            str(s.get("prep_tip", "")).strip(),
            str(s.get("icon_key", "fruit")).strip(),
            str(s.get("source_note", "")).strip(),
            str(s.get("reviewed_on", "")).strip(),
        )
        for s in _load_json("seasonal_foods_seed.json")
    ]
    connection.executemany(
        """
        INSERT INTO seasonal_foods (
            food_name, category, season_name, month_or_season,
            region_note, prep_tip, icon_key, source_note, reviewed_on
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def _seed_quiz(connection) -> None:
    if connection.execute("SELECT COUNT(*) FROM quiz_questions").fetchone()[0] > 0:
        return

    for q in _load_json("quiz_seed.json"):
        options = q.get("options", [])
        if sum(1 for o in options if o.get("is_correct")) != 1:
            raise ValueError(f"Quiz question must have exactly 1 correct option: {q.get('question')}")

        q_id = insert_returning_id(
            connection,
            """
            INSERT INTO quiz_questions (question, explanation, topic, difficulty_label, is_active, source_note)
            VALUES (?, ?, ?, ?, 1, ?)
            """,
            (
                str(q["question"]).strip(),
                str(q["explanation"]).strip(),
                str(q.get("topic", "Food Groups")).strip(),
                str(q.get("difficulty_label", "Beginner")).strip(),
                str(q.get("source_note", "")).strip(),
            ),
        )
        for opt in options:
            connection.execute(
                "INSERT INTO quiz_options (question_id, option_text, is_correct) VALUES (?, ?, ?)",
                (q_id, str(opt["option_text"]).strip(), 1 if opt.get("is_correct") else 0),
            )


def _seed_daily_facts(connection) -> None:
    if connection.execute("SELECT COUNT(*) FROM daily_facts").fetchone()[0] > 0:
        return

    rows = [
        (
            str(f["fact_text"]).strip(),
            str(f.get("topic", "Healthy Eating")).strip(),
            str(f.get("source_note", "")).strip(),
            str(f.get("reviewer", "Project Reviewer")).strip(),
            str(f.get("reviewed_on", "")).strip(),
        )
        for f in _load_json("daily_facts_seed.json")
    ]
    connection.executemany(
        """
        INSERT INTO daily_facts (fact_text, topic, source_note, reviewer, reviewed_on, is_active)
        VALUES (?, ?, ?, ?, ?, 1)
        """,
        rows,
    )


def _seed_food_catalog(connection) -> None:
    if connection.execute("SELECT COUNT(*) FROM food_catalog").fetchone()[0] > 0:
        return

    rows = []
    for item in _load_json("food_catalog_seed.json"):
        name = str(item.get("name", "")).strip()
        food_group = str(item.get("food_group", "")).strip()
        age_min = int(item.get("age_min_months", 6))
        age_max = int(item.get("age_max_months", 59))
        if not name or food_group not in FOOD_GROUP_MAP or age_min < 6 or age_max < age_min:
            raise ValueError(f"Invalid food_catalog seed entry: {item}")

        rows.append((
            name,
            str(item.get("local_names", "")).strip(),
            food_group,
            age_min,
            age_max,
            str(item.get("texture_guidance", "")).strip(),
            str(item.get("preparation", "")).strip(),
            str(item.get("nutritional_role", "")).strip(),
            str(item.get("allergen_tags", "")).strip(),
            str(item.get("choking_notes", "")).strip(),
            str(item.get("safety_precautions", "")).strip(),
            str(item.get("vegetarian_flag", "vegetarian")).strip(),
            str(item.get("local_availability_tags", "")).strip(),
            str(item.get("affordable_alternatives", "")).strip(),
            str(item.get("meal_example_title", "")).strip(),
            str(item.get("icon_key", "leaf")).strip(),
            str(item.get("source_url", "")).strip(),
            str(item.get("reviewed_by", "")).strip(),
            str(item.get("reviewed_at", "")).strip(),
            1 if int(item.get("active", 0)) else 0,
        ))
    connection.executemany(
        """
        INSERT INTO food_catalog (
            name, local_names, food_group, age_min_months, age_max_months,
            texture_guidance, preparation, nutritional_role, allergen_tags,
            choking_notes, safety_precautions, vegetarian_flag,
            local_availability_tags, affordable_alternatives, meal_example_title,
            icon_key, source_url, reviewed_by, reviewed_at, active
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def _seed_food_safety_rules(connection) -> None:
    if connection.execute("SELECT COUNT(*) FROM food_safety_rules").fetchone()[0] > 0:
        return

    rows = [
        (
            str(r["rule_code"]).strip(),
            str(r["title"]).strip(),
            int(r.get("age_min_months", 0)),
            int(r.get("age_max_months", 72)),
            str(r.get("severity", "warning")).strip(),
            str(r["rule_text"]).strip(),
            str(r.get("source_url", "")).strip(),
            1 if int(r.get("active", 1)) else 0,
            str(r.get("reviewed_by", "")).strip(),
            str(r.get("reviewed_at", "")).strip(),
        )
        for r in _load_json("food_safety_rules_seed.json")
    ]
    connection.executemany(
        """
        INSERT INTO food_safety_rules (
            rule_code, title, age_min_months, age_max_months, severity,
            rule_text, source_url, active, reviewed_by, reviewed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def _seed_play_activities(connection) -> None:
    if connection.execute("SELECT COUNT(*) FROM play_activities").fetchone()[0] > 0:
        return

    rows = [
        (
            str(p["title"]).strip(),
            int(p.get("age_min_months", 0)),
            int(p.get("age_max_months", 72)),
            str(p["age_band_label"]).strip(),
            str(p.get("domain", "Play & Communication")).strip(),
            str(p["activity_idea"]).strip(),
            str(p.get("caregiver_tip", "")).strip(),
            str(p.get("safety_note", "")).strip(),
            str(p.get("source_note", "")).strip(),
            1 if int(p.get("active", 1)) else 0,
        )
        for p in _load_json("play_activities_seed.json")
    ]
    connection.executemany(
        """
        INSERT INTO play_activities (
            title, age_min_months, age_max_months, age_band_label, domain,
            activity_idea, caregiver_tip, safety_note, source_note, active
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def ensure_database_seeded() -> None:
    """Apply safe schema migrations and seed empty educational tables idempotently."""
    # Fast cold-start path on Vercel when PostgreSQL schema & reference tables are already present.
    if (
        config.IS_VERCEL
        and os.environ.get("NUTRICARE_FORCE_SCHEMA_CHECK", "").strip() != "1"
        and is_postgres_active()
    ):
        with get_connection() as connection:
            status = connection.execute(
                "SELECT to_regclass('public.children') AS c, "
                "to_regclass('public.food_catalog') AS fc, "
                "to_regclass('public.referrals') AS rf"
            ).fetchone()
            if status and status["c"] and status["fc"] and status["rf"]:
                if connection.execute("SELECT 1 FROM food_catalog LIMIT 1").fetchone():
                    return

    ensure_schema()
    with get_connection(direct=True) as connection:
        _seed_meal_plans(connection)
        _seed_food_items(connection)
        _seed_recipes(connection)
        _seed_seasonal_foods(connection)
        _seed_quiz(connection)
        _seed_daily_facts(connection)
        _seed_food_catalog(connection)
        _seed_food_safety_rules(connection)
        _seed_play_activities(connection)


if __name__ == "__main__":
    ensure_database_seeded()
    print("NutriCare database schema, indexes, and validated educational content verified successfully.")

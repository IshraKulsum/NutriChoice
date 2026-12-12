"""Meal Planner, Food Explorer, Local Alternatives, Recipes & Seasonal Calendar routes."""

from flask import Blueprint, abort, render_template, request

from config import AGE_GROUPS, AGE_GROUP_LABELS, DAYS_OF_WEEK, FOOD_GROUP_MAP
from db import escape_like, get_connection, run_db_with_retry
from routes.helpers import current_monday_iso, parse_group_badges

food_bp = Blueprint("food", __name__)


@food_bp.route("/meal_planner")
@food_bp.route("/meal-planner")
def meal_planner():
    age_group = request.args.get("age_group", "1-3").strip()
    if age_group not in AGE_GROUP_LABELS:
        age_group = "1-3"
    today_monday = current_monday_iso()

    def _load():
        with get_connection() as conn:
            week_rows = conn.execute(
                "SELECT DISTINCT week_start FROM meal_plan_days ORDER BY week_start"
            ).fetchall()
            available_weeks = [r["week_start"] for r in week_rows]
            selected_week = request.args.get("week_start", "").strip()
            if selected_week not in available_weeks:
                if today_monday in available_weeks:
                    selected_week = today_monday
                else:
                    selected_week = available_weeks[-1] if available_weeks else ""

            entries = (
                conn.execute(
                    """
                    SELECT * FROM meal_plan_days
                    WHERE week_start = ? AND age_group = ?
                    ORDER BY meal_date, CASE meal_type
                        WHEN 'Breakfast' THEN 1
                        WHEN 'Mid-morning' THEN 2
                        WHEN 'Lunch' THEN 3
                        WHEN 'Evening' THEN 4
                        ELSE 5
                    END
                    """,
                    (selected_week, age_group),
                ).fetchall()
                if selected_week
                else []
            )
            return available_weeks, selected_week, entries

    available_weeks, selected_week, entries = run_db_with_retry(_load)

    day_map = {day: {"day_name": day, "meal_date": "", "entries": []} for day in DAYS_OF_WEEK}
    for row in entries:
        item = dict(row)
        item["group_badges"] = parse_group_badges(item.get("food_groups", ""))
        d_name = item["day_name"]
        if d_name in day_map:
            day_map[d_name]["meal_date"] = item["meal_date"]
            day_map[d_name]["entries"].append(item)

    days_with_meals = [day_map[d] for d in DAYS_OF_WEEK] if entries else []
    return render_template(
        "meal_planner.html",
        age_groups=AGE_GROUPS,
        age_group=age_group,
        age_group_label=AGE_GROUP_LABELS[age_group],
        available_weeks=available_weeks,
        selected_week=selected_week,
        is_historical_week=bool(selected_week and selected_week < today_monday),
        days_with_meals=days_with_meals,
    )


@food_bp.route("/food-guide")
def food_guide():
    search = request.args.get("q", "").strip()
    selected_group = request.args.get("group", "").strip()
    escaped = escape_like(search)

    def _load():
        with get_connection() as conn:
            query = "SELECT * FROM food_items WHERE is_active = 1"
            params: list[str] = []
            if selected_group:
                query += " AND food_group = ?"
                params.append(selected_group)
            if search:
                like = f"%{escaped}%"
                query += (
                    " AND (LOWER(name) LIKE LOWER(?) ESCAPE '\\' OR LOWER(short_description) LIKE LOWER(?) ESCAPE '\\' "
                    "OR LOWER(detailed_description) LIKE LOWER(?) ESCAPE '\\')"
                )
                params.extend([like, like, like])
            query += " ORDER BY food_group, name"
            return conn.execute(query, params).fetchall()

    foods = run_db_with_retry(_load)
    return render_template(
        "food_guide.html",
        foods=foods,
        search=search,
        selected_group=selected_group,
    )


@food_bp.route("/food-guide/<int:food_id>")
def food_detail(food_id: int):
    def _load():
        with get_connection() as conn:
            food = conn.execute(
                "SELECT * FROM food_items WHERE id = ? AND is_active = 1",
                (food_id,),
            ).fetchone()
            if not food:
                return None, []
            alternatives = conn.execute(
                "SELECT * FROM food_alternatives WHERE food_item_id = ? ORDER BY id",
                (food_id,),
            ).fetchall()
            return food, alternatives

    food, alternatives = run_db_with_retry(_load)
    if not food:
        abort(404)

    points = [line.strip() for line in (food["nutrition_points"] or "").splitlines() if line.strip()]
    group_meta = FOOD_GROUP_MAP.get(
        food["food_group"],
        {"name": food["food_group"], "role": "Food group", "badge_class": "tag-mint"},
    )
    return render_template(
        "food_detail.html",
        food=food,
        alternatives=alternatives,
        nutrition_points=points,
        group_meta=group_meta,
    )


@food_bp.route("/local-alternatives")
def local_alternatives():
    search = request.args.get("q", "").strip()
    selected_group = request.args.get("group", "").strip()
    escaped = escape_like(search)

    def _load():
        with get_connection() as conn:
            query = "SELECT * FROM food_items WHERE is_active = 1"
            params: list[str] = []
            if selected_group:
                query += " AND food_group = ?"
                params.append(selected_group)
            query += " ORDER BY food_group, name"
            foods = conn.execute(query, params).fetchall()

            if search:
                like = f"%{escaped}%"
                alts = conn.execute(
                    """
                    SELECT * FROM food_alternatives
                    WHERE LOWER(alternative_name) LIKE LOWER(?) ESCAPE '\\' OR LOWER(context_note) LIKE LOWER(?) ESCAPE '\\'
                    ORDER BY id
                    """,
                    (like, like),
                ).fetchall()
                # Also keep foods whose own name matches search
                matching_food_ids = {f["id"] for f in foods if search.lower() in f["name"].lower()}
                all_alts = conn.execute("SELECT * FROM food_alternatives ORDER BY id").fetchall()
                return foods, alts, all_alts, matching_food_ids
            alts = conn.execute("SELECT * FROM food_alternatives ORDER BY id").fetchall()
            return foods, alts, alts, set()

    foods, filtered_alts, all_alts, matching_food_ids = run_db_with_retry(_load)

    alts_by_food: dict[int, list] = {}
    for a in filtered_alts:
        alts_by_food.setdefault(a["food_item_id"], []).append(a)
    if search and matching_food_ids:
        for a in all_alts:
            if a["food_item_id"] in matching_food_ids and a not in alts_by_food.get(a["food_item_id"], []):
                alts_by_food.setdefault(a["food_item_id"], []).append(a)

    grouped_alternatives = [
        {"food": f, "alts": alts_by_food[f["id"]]}
        for f in foods
        if f["id"] in alts_by_food
    ]
    return render_template(
        "local_alternatives.html",
        grouped_alternatives=grouped_alternatives,
        search=search,
        selected_group=selected_group,
    )


@food_bp.route("/recipes")
def recipes():
    search = request.args.get("q", "").strip()
    selected_group = request.args.get("group", "").strip()
    escaped = escape_like(search)

    def _load():
        with get_connection() as conn:
            query = "SELECT * FROM recipes WHERE is_active = 1"
            params: list[str] = []
            if selected_group:
                query += " AND LOWER(food_groups) LIKE LOWER(?) ESCAPE '\\'"
                params.append(f"%{escape_like(selected_group)}%")
            if search:
                like = f"%{escaped}%"
                query += (
                    " AND (LOWER(title) LIKE LOWER(?) ESCAPE '\\' OR LOWER(description) LIKE LOWER(?) ESCAPE '\\' "
                    "OR LOWER(ingredients) LIKE LOWER(?) ESCAPE '\\')"
                )
                params.extend([like, like, like])
            query += " ORDER BY title"
            return conn.execute(query, params).fetchall()

    rows = run_db_with_retry(_load)
    recipe_list = []
    for row in rows:
        item = dict(row)
        item["group_badges"] = parse_group_badges(item.get("food_groups", ""))
        recipe_list.append(item)
    return render_template(
        "recipes.html",
        recipes=recipe_list,
        search=search,
        selected_group=selected_group,
    )


@food_bp.route("/recipes/<int:recipe_id>")
def recipe_detail(recipe_id: int):
    def _load():
        with get_connection() as conn:
            return conn.execute(
                "SELECT * FROM recipes WHERE id = ? AND is_active = 1",
                (recipe_id,),
            ).fetchone()

    recipe = run_db_with_retry(_load)
    if not recipe:
        abort(404)

    ingredients_list = [i.strip() for i in (recipe["ingredients"] or "").splitlines() if i.strip()]
    steps_list = [s.strip() for s in (recipe["steps"] or "").splitlines() if s.strip()]
    group_badges = parse_group_badges(recipe["food_groups"])
    return render_template(
        "recipe_detail.html",
        recipe=recipe,
        ingredients_list=ingredients_list,
        steps_list=steps_list,
        group_badges=group_badges,
    )


@food_bp.route("/seasonal-foods")
def seasonal_foods():
    selected_season = request.args.get("season", "All").strip()
    if selected_season not in {"All", "Summer", "Monsoon", "Winter", "All-Year"}:
        selected_season = "All"

    selected_category = request.args.get("category", "All").strip()
    if selected_category not in {"All", "Fruit", "Vegetable", "Greens & Herbs"}:
        selected_category = "All"

    search = request.args.get("q", "").strip()
    escaped = escape_like(search)

    def _load():
        with get_connection() as conn:
            query = "SELECT * FROM seasonal_foods WHERE 1=1"
            params: list[str] = []
            if selected_season != "All":
                query += " AND season_name = ?"
                params.append(selected_season)
            if selected_category != "All":
                query += " AND category = ?"
                params.append(selected_category)
            if search:
                like = f"%{escaped}%"
                query += " AND (LOWER(food_name) LIKE LOWER(?) ESCAPE '\\' OR LOWER(prep_tip) LIKE LOWER(?) ESCAPE '\\')"
                params.extend([like, like])
            query += " ORDER BY season_name, food_name"
            return conn.execute(query, params).fetchall()

    items = run_db_with_retry(_load)
    return render_template(
        "seasonal_foods.html",
        seasonal_items=items,
        selected_season=selected_season,
        selected_category=selected_category,
        search=search,
    )

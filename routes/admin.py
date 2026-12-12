"""Protected Maintainer Content Manager: login throttling, pagination, and full CRUD."""

from datetime import date
import hmac
import math
import threading
import time

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

import config
from db import DBIntegrityError, escape_like, get_connection, insert_returning_id, run_db_with_retry
from routes.helpers import (
    admin_required,
    current_monday_iso,
    get_csrf_token,
    parse_food_groups_form,
)

admin_bp = Blueprint("admin", __name__)

_ADMIN_LOCK = threading.Lock()
_ADMIN_ATTEMPTS: dict[str, dict[str, float | int]] = {}
MEALS_PER_PAGE = 20


def reset_admin_throttle() -> None:
    """Reset failed-login throttle state (used in automated tests)."""
    with _ADMIN_LOCK:
        _ADMIN_ATTEMPTS.clear()


def _check_login_cooldown(client_key: str) -> tuple[bool, int]:
    now = time.monotonic()
    with _ADMIN_LOCK:
        entry = _ADMIN_ATTEMPTS.get(client_key)
        if not entry:
            return True, 0
        locked_until = float(entry.get("locked_until", 0.0))
        if locked_until > now:
            return False, int(locked_until - now) + 1
        if locked_until and locked_until <= now:
            del _ADMIN_ATTEMPTS[client_key]
        return True, 0


def _record_login_failure(client_key: str) -> int:
    now = time.monotonic()
    with _ADMIN_LOCK:
        entry = _ADMIN_ATTEMPTS.get(client_key)
        if not entry or (now - float(entry.get("first_ts", now))) > config.ADMIN_LOGIN_COOLDOWN_SECONDS:
            entry = {"count": 0, "first_ts": now, "locked_until": 0.0}
        entry["count"] = int(entry["count"]) + 1
        if int(entry["count"]) >= config.ADMIN_LOGIN_MAX_ATTEMPTS:
            entry["locked_until"] = now + config.ADMIN_LOGIN_COOLDOWN_SECONDS
            _ADMIN_ATTEMPTS[client_key] = entry
            return config.ADMIN_LOGIN_COOLDOWN_SECONDS
        _ADMIN_ATTEMPTS[client_key] = entry
        return 0


def _clear_login_failures(client_key: str) -> None:
    with _ADMIN_LOCK:
        _ADMIN_ATTEMPTS.pop(client_key, None)


def _fetch_admin_overview_context(tab: str, meal_filters: dict[str, str], page: int) -> dict:
    """Load filtered/paginated meals and content tables for /admin."""
    today = date.today()
    monday = current_monday_iso()
    per_page = MEALS_PER_PAGE
    q_text = meal_filters.get("q", "")
    f_week = meal_filters.get("week_start", "")
    f_age = meal_filters.get("age_group", "")
    f_day = meal_filters.get("day_name", "")
    f_type = meal_filters.get("meal_type", "")

    def _load():
        with get_connection() as conn:
            available_weeks = [
                r["week_start"]
                for r in conn.execute(
                    "SELECT DISTINCT week_start FROM meal_plan_days ORDER BY week_start DESC"
                ).fetchall()
            ]
            where_clauses = ["1=1"]
            params: list = []
            if q_text:
                like = f"%{escape_like(q_text)}%"
                where_clauses.append("(LOWER(meal_name) LIKE LOWER(?) ESCAPE '\\' OR LOWER(ingredients) LIKE LOWER(?) ESCAPE '\\')")
                params.extend([like, like])
            if f_week:
                where_clauses.append("week_start = ?")
                params.append(f_week)
            if f_age:
                where_clauses.append("age_group = ?")
                params.append(f_age)
            if f_day:
                where_clauses.append("day_name = ?")
                params.append(f_day)
            if f_type:
                where_clauses.append("meal_type = ?")
                params.append(f_type)

            where_sql = " AND ".join(where_clauses)
            total_filtered_meals = conn.execute(
                f"SELECT COUNT(*) FROM meal_plan_days WHERE {where_sql}",
                params,
            ).fetchone()[0]
            total_all_meals = conn.execute("SELECT COUNT(*) FROM meal_plan_days").fetchone()[0]

            total_pages = max(1, math.ceil(total_filtered_meals / per_page))
            safe_page = max(1, min(page, total_pages))
            offset = (safe_page - 1) * per_page

            meals = conn.execute(
                f"""
                SELECT * FROM meal_plan_days
                WHERE {where_sql}
                ORDER BY week_start DESC, meal_date, CASE meal_type
                    WHEN 'Breakfast' THEN 1
                    WHEN 'Mid-morning' THEN 2
                    WHEN 'Lunch' THEN 3
                    WHEN 'Evening' THEN 4
                    ELSE 5
                END, id DESC
                LIMIT ? OFFSET ?
                """,
                [*params, per_page, offset],
            ).fetchall()

            foods = conn.execute("SELECT * FROM food_items ORDER BY name").fetchall()
            recipes_rows = conn.execute("SELECT * FROM recipes ORDER BY title").fetchall()
            seasonals = conn.execute(
                "SELECT * FROM seasonal_foods ORDER BY season_name, food_name"
            ).fetchall()
            facts = conn.execute("SELECT * FROM daily_facts ORDER BY id DESC").fetchall()
            quiz_questions = conn.execute(
                "SELECT * FROM quiz_questions ORDER BY id DESC"
            ).fetchall()
            quiz_options = conn.execute(
                "SELECT * FROM quiz_options ORDER BY question_id, id"
            ).fetchall()
            return {
                "meals": meals,
                "total_filtered_meals": total_filtered_meals,
                "total_all_meals": total_all_meals,
                "available_weeks": available_weeks,
                "page": safe_page,
                "total_pages": total_pages,
                "start_row": offset + 1 if total_filtered_meals else 0,
                "end_row": min(offset + per_page, total_filtered_meals),
                "foods": foods,
                "recipes": recipes_rows,
                "seasonals": seasonals,
                "facts": facts,
                "quiz_questions": quiz_questions,
                "quiz_options": quiz_options,
            }

    db_data = run_db_with_retry(_load)
    opts_by_q: dict[int, list] = {}
    for o in db_data["quiz_options"]:
        opts_by_q.setdefault(o["question_id"], []).append(o)

    return {
        "tab": tab,
        **db_data,
        "opts_by_q": opts_by_q,
        "meal_filters": meal_filters,
        "days_of_week": config.DAYS_OF_WEEK,
        "age_groups": config.AGE_GROUPS,
        "meal_types": config.MEAL_TYPES,
        "today": today.isoformat(),
        "default_week": monday,
        "show_floating_chat": False,
    }


def _meal_filters_from_args() -> tuple[dict[str, str], int]:
    filters = {
        "q": request.args.get("q", "").strip(),
        "week_start": request.args.get("week_start", "").strip(),
        "age_group": request.args.get("age_group", "").strip(),
        "day_name": request.args.get("day_name", "").strip(),
        "meal_type": request.args.get("meal_type", "").strip(),
    }
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1
    return filters, page


@admin_bp.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    passcode_configured = bool(config.ADMIN_PASSCODE)
    client_key = request.remote_addr or "local"
    allowed, retry_after = _check_login_cooldown(client_key)

    if request.method == "POST":
        if not passcode_configured:
            flash("Maintainer passcode is not configured on the server (.env or environment variables).", "error")
            return redirect(url_for("admin.admin_login"))

        if not allowed:
            flash(
                f"Too many failed sign-in attempts. Please wait about {retry_after} seconds before trying again.",
                "error",
            )
            return (
                render_template(
                    "admin_login.html",
                    passcode_configured=passcode_configured,
                    cooldown_seconds=retry_after,
                    show_floating_chat=False,
                ),
                429,
            )

        supplied = request.form.get("passcode", "")
        if hmac.compare_digest(supplied, config.ADMIN_PASSCODE):
            _clear_login_failures(client_key)
            # Rotate/clear session on login to prevent session fixation
            session.clear()
            session["is_admin"] = True
            get_csrf_token()
            flash("Signed in to Maintainer Content Manager.", "success")
            return redirect(url_for("admin.admin_panel"))

        lock_secs = _record_login_failure(client_key)
        if lock_secs:
            flash(
                f"Too many failed sign-in attempts. Sign-in is paused for {lock_secs} seconds.",
                "error",
            )
            return (
                render_template(
                    "admin_login.html",
                    passcode_configured=passcode_configured,
                    cooldown_seconds=lock_secs,
                    show_floating_chat=False,
                ),
                429,
            )

        flash("Invalid maintainer passcode.", "error")
        return (
            render_template(
                "admin_login.html",
                passcode_configured=passcode_configured,
                cooldown_seconds=0,
                show_floating_chat=False,
            ),
            401,
        )

    return render_template(
        "admin_login.html",
        passcode_configured=passcode_configured,
        cooldown_seconds=retry_after if not allowed else 0,
        show_floating_chat=False,
    )


@admin_bp.route("/admin/logout", methods=["POST"])
def admin_logout():
    session.clear()
    get_csrf_token()
    flash("Logged out of Maintainer Content Manager.", "success")
    return redirect(url_for("main.home"))


@admin_bp.route("/admin")
@admin_required
def admin_panel():
    tab = request.args.get("tab", "meals")
    if tab not in {"meals", "foods", "recipes", "seasonal", "facts", "quiz"}:
        tab = "meals"
    meal_filters, page = _meal_filters_from_args()
    ctx = _fetch_admin_overview_context(tab, meal_filters, page)
    return render_template("admin.html", **ctx, form_data={})


# ---------------------------------------------------------------------------
# Meal Plan CRUD
# ---------------------------------------------------------------------------
def _validate_meal_form(form) -> tuple[bool, dict, str]:
    week_start = form.get("week_start", "").strip()
    meal_date = form.get("meal_date", "").strip()
    day_name = form.get("day_name", "").strip()
    age_group = form.get("age_group", "").strip()
    meal_type = form.get("meal_type", "").strip()
    meal_name = form.get("meal_name", "").strip()
    ingredients = form.get("ingredients", "").strip()
    description = form.get("description", "").strip()
    food_groups = parse_food_groups_form(form)
    source_note = form.get("source_note", "").strip()
    is_sample = 0 if form.get("is_verified") == "1" else 1

    data = {
        "week_start": week_start,
        "meal_date": meal_date,
        "day_name": day_name,
        "age_group": age_group,
        "meal_type": meal_type,
        "meal_name": meal_name,
        "ingredients": ingredients,
        "description": description,
        "food_groups": food_groups,
        "food_groups_list": food_groups.split(",") if food_groups else [],
        "source_note": source_note,
        "is_sample": is_sample,
    }

    try:
        date.fromisoformat(week_start)
        date.fromisoformat(meal_date)
    except ValueError:
        return False, data, "Please provide valid dates in YYYY-MM-DD format."

    if (
        day_name not in config.DAYS_OF_WEEK
        or age_group not in config.AGE_GROUP_LABELS
        or meal_type not in config.MEAL_TYPES
        or not meal_name
        or len(meal_name) > 150
        or not ingredients
        or len(ingredients) > 300
    ):
        return False, data, "Please complete all required meal fields cleanly."

    return True, data, ""


@admin_bp.route("/admin/meals/add", methods=["POST"])
@admin_required
def admin_add_meal():
    valid, data, err = _validate_meal_form(request.form)
    if not valid:
        flash(err, "error")
        ctx = _fetch_admin_overview_context("meals", {}, 1)
        return render_template("admin.html", **ctx, form_data=data), 400

    try:
        def _insert():
            with get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO meal_plan_days (
                        meal_date, week_start, day_name, age_group, meal_type,
                        meal_name, description, ingredients, food_groups,
                        source_note, is_sample, reviewed_on
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        data["meal_date"], data["week_start"], data["day_name"],
                        data["age_group"], data["meal_type"], data["meal_name"],
                        data["description"], data["ingredients"], data["food_groups"],
                        data["source_note"], data["is_sample"], date.today().isoformat(),
                    ),
                )

        run_db_with_retry(_insert)
        flash("Meal plan entry saved.", "success")
        return redirect(url_for("admin.admin_panel", tab="meals", week_start=data["week_start"]))
    except DBIntegrityError:
        flash(
            "An entry already exists for that week, day, age group, and meal slot. Edit the existing row instead.",
            "error",
        )
        ctx = _fetch_admin_overview_context("meals", {}, 1)
        return render_template("admin.html", **ctx, form_data=data), 400


@admin_bp.route("/admin/meals/<int:meal_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_edit_meal(meal_id: int):
    def _get():
        with get_connection() as conn:
            return conn.execute("SELECT * FROM meal_plan_days WHERE id = ?", (meal_id,)).fetchone()

    meal = run_db_with_retry(_get)
    if not meal:
        abort(404)

    if request.method == "POST":
        valid, data, err = _validate_meal_form(request.form)
        if not valid:
            flash(err, "error")
            return (
                render_template(
                    "admin_edit.html",
                    kind="meal",
                    item=meal,
                    form_data=data,
                    days_of_week=config.DAYS_OF_WEEK,
                    age_groups=config.AGE_GROUPS,
                    meal_types=config.MEAL_TYPES,
                    show_floating_chat=False,
                ),
                400,
            )
        try:
            def _update():
                with get_connection() as conn:
                    conn.execute(
                        """
                        UPDATE meal_plan_days SET
                            meal_date = ?, week_start = ?, day_name = ?, age_group = ?,
                            meal_type = ?, meal_name = ?, description = ?, ingredients = ?,
                            food_groups = ?, source_note = ?, is_sample = ?, reviewed_on = ?
                        WHERE id = ?
                        """,
                        (
                            data["meal_date"], data["week_start"], data["day_name"],
                            data["age_group"], data["meal_type"], data["meal_name"],
                            data["description"], data["ingredients"], data["food_groups"],
                            data["source_note"], data["is_sample"], date.today().isoformat(),
                            meal_id,
                        ),
                    )

            run_db_with_retry(_update)
            flash("Meal entry updated.", "success")
            return redirect(url_for("admin.admin_panel", tab="meals", week_start=data["week_start"]))
        except DBIntegrityError:
            flash("Another entry already occupies that week/day/age/slot combination.", "error")
            return (
                render_template(
                    "admin_edit.html",
                    kind="meal",
                    item=meal,
                    form_data=data,
                    days_of_week=config.DAYS_OF_WEEK,
                    age_groups=config.AGE_GROUPS,
                    meal_types=config.MEAL_TYPES,
                    show_floating_chat=False,
                ),
                400,
            )

    initial = dict(meal)
    initial["food_groups_list"] = [g.strip() for g in (meal["food_groups"] or "").split(",") if g.strip()]
    return render_template(
        "admin_edit.html",
        kind="meal",
        item=meal,
        form_data=initial,
        days_of_week=config.DAYS_OF_WEEK,
        age_groups=config.AGE_GROUPS,
        meal_types=config.MEAL_TYPES,
        show_floating_chat=False,
    )


@admin_bp.route("/admin/meals/<int:meal_id>/toggle_verified", methods=["POST"])
@admin_required
def admin_toggle_meal_verified(meal_id: int):
    def _toggle():
        with get_connection() as conn:
            row = conn.execute("SELECT is_sample FROM meal_plan_days WHERE id = ?", (meal_id,)).fetchone()
            if not row:
                return False
            new_val = 0 if row["is_sample"] else 1
            conn.execute(
                "UPDATE meal_plan_days SET is_sample = ?, reviewed_on = ? WHERE id = ?",
                (new_val, date.today().isoformat(), meal_id),
            )
            return True

    if not run_db_with_retry(_toggle):
        abort(404)
    flash("Meal entry status updated.", "success")
    return redirect(request.referrer or url_for("admin.admin_panel", tab="meals"))


@admin_bp.route("/admin/meals/<int:meal_id>/delete", methods=["POST"])
@admin_required
def admin_delete_meal(meal_id: int):
    def _del():
        with get_connection() as conn:
            return conn.execute("DELETE FROM meal_plan_days WHERE id = ?", (meal_id,)).rowcount

    if run_db_with_retry(_del) == 0:
        abort(404)
    flash("Meal entry removed.", "success")
    return redirect(request.referrer or url_for("admin.admin_panel", tab="meals"))


# ---------------------------------------------------------------------------
# Food Explorer & Alternatives CRUD
# ---------------------------------------------------------------------------
@admin_bp.route("/admin/foods/add", methods=["POST"])
@admin_required
def admin_add_food():
    name = request.form.get("name", "").strip()
    food_group = request.form.get("food_group", "").strip()
    short_desc = request.form.get("short_description", "").strip()
    detail_desc = request.form.get("detailed_description", "").strip()
    local_note = request.form.get("local_note", "").strip()
    points = request.form.get("nutrition_points", "").strip()
    source_name = request.form.get("source_name", "").strip()
    alt_name = request.form.get("alt_name", "").strip()
    alt_note = request.form.get("alt_note", "").strip()

    form_data = {
        "name": name, "food_group": food_group, "short_description": short_desc,
        "detailed_description": detail_desc, "local_note": local_note,
        "nutrition_points": points, "source_name": source_name,
        "alt_name": alt_name, "alt_note": alt_note,
    }

    if not name or food_group not in config.FOOD_GROUP_MAP or not short_desc or not detail_desc:
        flash("Please provide food name, valid food group, and descriptions.", "error")
        ctx = _fetch_admin_overview_context("foods", {}, 1)
        return render_template("admin.html", **ctx, form_data=form_data), 400

    icon_key = config.FOOD_GROUP_MAP[food_group]["icon_key"]
    try:
        def _insert():
            with get_connection() as conn:
                food_id = insert_returning_id(
                    conn,
                    """
                    INSERT INTO food_items (
                        name, food_group, short_description, detailed_description,
                        local_note, nutrition_points, icon_key, image_filename,
                        source_name, source_url_or_reference, reviewed_on, is_active
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, 1)
                    """,
                    (
                        name[:120], food_group, short_desc[:300], detail_desc[:1500],
                        local_note[:400], points[:1000], icon_key,
                        source_name[:200], source_name[:200], date.today().isoformat(),
                    ),
                )
                if alt_name:
                    conn.execute(
                        "INSERT INTO food_alternatives (food_item_id, alternative_name, context_note, source_note) VALUES (?, ?, ?, ?)",
                        (food_id, alt_name[:120], (alt_note or "Local option to explore.")[:300], source_name[:200]),
                    )

        run_db_with_retry(_insert)
        flash("Food item added to Food Explorer.", "success")
        return redirect(url_for("admin.admin_panel", tab="foods"))
    except DBIntegrityError:
        flash("A food item with that name already exists.", "error")
        ctx = _fetch_admin_overview_context("foods", {}, 1)
        return render_template("admin.html", **ctx, form_data=form_data), 400


@admin_bp.route("/admin/foods/<int:food_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_edit_food(food_id: int):
    def _load():
        with get_connection() as conn:
            food = conn.execute("SELECT * FROM food_items WHERE id = ?", (food_id,)).fetchone()
            alts = conn.execute(
                "SELECT * FROM food_alternatives WHERE food_item_id = ? ORDER BY id", (food_id,)
            ).fetchall()
            return food, alts

    food, alts = run_db_with_retry(_load)
    if not food:
        abort(404)

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        food_group = request.form.get("food_group", "").strip()
        short_desc = request.form.get("short_description", "").strip()
        detail_desc = request.form.get("detailed_description", "").strip()
        local_note = request.form.get("local_note", "").strip()
        points = request.form.get("nutrition_points", "").strip()
        source_name = request.form.get("source_name", "").strip()
        data = {
            "name": name, "food_group": food_group, "short_description": short_desc,
            "detailed_description": detail_desc, "local_note": local_note,
            "nutrition_points": points, "source_name": source_name,
        }
        if not name or food_group not in config.FOOD_GROUP_MAP or not short_desc or not detail_desc:
            flash("Please complete all required food fields.", "error")
            return (
                render_template(
                    "admin_edit.html", kind="food", item=food, alternatives=alts,
                    form_data=data, show_floating_chat=False,
                ),
                400,
            )

        icon_key = config.FOOD_GROUP_MAP[food_group]["icon_key"]
        try:
            def _update():
                with get_connection() as conn:
                    conn.execute(
                        """
                        UPDATE food_items SET
                            name = ?, food_group = ?, short_description = ?, detailed_description = ?,
                            local_note = ?, nutrition_points = ?, icon_key = ?,
                            source_name = ?, source_url_or_reference = ?, reviewed_on = ?
                        WHERE id = ?
                        """,
                        (
                            name[:120], food_group, short_desc[:300], detail_desc[:1500],
                            local_note[:400], points[:1000], icon_key,
                            source_name[:200], source_name[:200], date.today().isoformat(),
                            food_id,
                        ),
                    )

            run_db_with_retry(_update)
            flash("Food item updated.", "success")
            return redirect(url_for("admin.admin_panel", tab="foods"))
        except DBIntegrityError:
            flash("Another food item already uses that name.", "error")
            return (
                render_template(
                    "admin_edit.html", kind="food", item=food, alternatives=alts,
                    form_data=data, show_floating_chat=False,
                ),
                400,
            )

    return render_template(
        "admin_edit.html",
        kind="food",
        item=food,
        alternatives=alts,
        form_data=dict(food),
        show_floating_chat=False,
    )


@admin_bp.route("/admin/foods/<int:food_id>/alternatives/add", methods=["POST"])
@admin_required
def admin_add_alternative(food_id: int):
    alt_name = request.form.get("alternative_name", "").strip()
    context_note = request.form.get("context_note", "").strip()
    source_note = request.form.get("source_note", "").strip()
    if not alt_name or not context_note:
        flash("Please provide both alternative name and context note.", "error")
        return redirect(url_for("admin.admin_edit_food", food_id=food_id))

    def _ins():
        with get_connection() as conn:
            if not conn.execute("SELECT id FROM food_items WHERE id = ?", (food_id,)).fetchone():
                return False
            conn.execute(
                "INSERT INTO food_alternatives (food_item_id, alternative_name, context_note, source_note) VALUES (?, ?, ?, ?)",
                (food_id, alt_name[:120], context_note[:300], (source_note or "Reviewed Local Option")[:200]),
            )
            return True

    if not run_db_with_retry(_ins):
        abort(404)
    flash("Local alternative added.", "success")
    return redirect(url_for("admin.admin_edit_food", food_id=food_id))


@admin_bp.route("/admin/alternatives/<int:alt_id>/delete", methods=["POST"])
@admin_required
def admin_delete_alternative(alt_id: int):
    def _del():
        with get_connection() as conn:
            row = conn.execute("SELECT food_item_id FROM food_alternatives WHERE id = ?", (alt_id,)).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM food_alternatives WHERE id = ?", (alt_id,))
            return row["food_item_id"]

    food_id = run_db_with_retry(_del)
    if food_id is None:
        abort(404)
    flash("Local alternative removed.", "success")
    return redirect(url_for("admin.admin_edit_food", food_id=food_id))


@admin_bp.route("/admin/foods/<int:food_id>/delete", methods=["POST"])
@admin_required
def admin_delete_food(food_id: int):
    def _del():
        with get_connection() as conn:
            return conn.execute("DELETE FROM food_items WHERE id = ?", (food_id,)).rowcount

    if run_db_with_retry(_del) == 0:
        abort(404)
    flash("Food item deleted.", "success")
    return redirect(url_for("admin.admin_panel", tab="foods"))


# ---------------------------------------------------------------------------
# Recipes CRUD
# ---------------------------------------------------------------------------
@admin_bp.route("/admin/recipes/add", methods=["POST"])
@admin_required
def admin_add_recipe():
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    age_suitability = request.form.get("age_suitability", "").strip()
    prep_time = request.form.get("prep_time", "").strip()
    ingredients = request.form.get("ingredients", "").strip()
    steps = request.form.get("steps", "").strip()
    food_groups = parse_food_groups_form(request.form)
    safety_note = request.form.get("safety_note", "").strip()
    source_note = request.form.get("source_note", "").strip()

    form_data = {
        "title": title, "description": description, "age_suitability": age_suitability,
        "prep_time": prep_time, "ingredients": ingredients, "steps": steps,
        "food_groups_list": food_groups.split(",") if food_groups else [],
        "safety_note": safety_note, "source_note": source_note,
    }

    if not title or not description or not ingredients or not steps or not safety_note:
        flash("Please complete all required recipe fields.", "error")
        ctx = _fetch_admin_overview_context("recipes", {}, 1)
        return render_template("admin.html", **ctx, form_data=form_data), 400

    try:
        def _insert():
            with get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO recipes (
                        title, description, age_suitability, prep_time, ingredients,
                        steps, food_groups, icon_key, safety_note, source_note, reviewed_on, is_active
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'bowl', ?, ?, ?, 1)
                    """,
                    (
                        title[:150], description[:400], age_suitability[:80], prep_time[:40],
                        ingredients[:2000], steps[:3000], food_groups, safety_note[:400],
                        source_note[:200], date.today().isoformat(),
                    ),
                )

        run_db_with_retry(_insert)
        flash("Recipe added.", "success")
        return redirect(url_for("admin.admin_panel", tab="recipes"))
    except DBIntegrityError:
        flash("A recipe with that title already exists.", "error")
        ctx = _fetch_admin_overview_context("recipes", {}, 1)
        return render_template("admin.html", **ctx, form_data=form_data), 400


@admin_bp.route("/admin/recipes/<int:recipe_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_edit_recipe(recipe_id: int):
    def _get():
        with get_connection() as conn:
            return conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()

    recipe = run_db_with_retry(_get)
    if not recipe:
        abort(404)

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        age_suitability = request.form.get("age_suitability", "").strip()
        prep_time = request.form.get("prep_time", "").strip()
        ingredients = request.form.get("ingredients", "").strip()
        steps = request.form.get("steps", "").strip()
        food_groups = parse_food_groups_form(request.form)
        safety_note = request.form.get("safety_note", "").strip()
        source_note = request.form.get("source_note", "").strip()

        data = {
            "title": title, "description": description, "age_suitability": age_suitability,
            "prep_time": prep_time, "ingredients": ingredients, "steps": steps,
            "food_groups_list": food_groups.split(",") if food_groups else [],
            "safety_note": safety_note, "source_note": source_note,
        }
        if not title or not description or not ingredients or not steps or not safety_note:
            flash("Please complete all required recipe fields.", "error")
            return (
                render_template("admin_edit.html", kind="recipe", item=recipe, form_data=data, show_floating_chat=False),
                400,
            )
        try:
            def _update():
                with get_connection() as conn:
                    conn.execute(
                        """
                        UPDATE recipes SET
                            title = ?, description = ?, age_suitability = ?, prep_time = ?,
                            ingredients = ?, steps = ?, food_groups = ?, safety_note = ?,
                            source_note = ?, reviewed_on = ?
                        WHERE id = ?
                        """,
                        (
                            title[:150], description[:400], age_suitability[:80], prep_time[:40],
                            ingredients[:2000], steps[:3000], food_groups, safety_note[:400],
                            source_note[:200], date.today().isoformat(), recipe_id,
                        ),
                    )

            run_db_with_retry(_update)
            flash("Recipe updated.", "success")
            return redirect(url_for("admin.admin_panel", tab="recipes"))
        except DBIntegrityError:
            flash("Another recipe already uses that title.", "error")
            return (
                render_template("admin_edit.html", kind="recipe", item=recipe, form_data=data, show_floating_chat=False),
                400,
            )

    initial = dict(recipe)
    initial["food_groups_list"] = [g.strip() for g in (recipe["food_groups"] or "").split(",") if g.strip()]
    return render_template("admin_edit.html", kind="recipe", item=recipe, form_data=initial, show_floating_chat=False)


@admin_bp.route("/admin/recipes/<int:recipe_id>/delete", methods=["POST"])
@admin_required
def admin_delete_recipe(recipe_id: int):
    def _del():
        with get_connection() as conn:
            return conn.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,)).rowcount

    if run_db_with_retry(_del) == 0:
        abort(404)
    flash("Recipe removed.", "success")
    return redirect(url_for("admin.admin_panel", tab="recipes"))


# ---------------------------------------------------------------------------
# Seasonal Foods CRUD
# ---------------------------------------------------------------------------
@admin_bp.route("/admin/seasonal/add", methods=["POST"])
@admin_required
def admin_add_seasonal():
    food_name = request.form.get("food_name", "").strip()
    category = request.form.get("category", "Fruit").strip()
    season_name = request.form.get("season_name", "All-Year").strip()
    month_or_season = request.form.get("month_or_season", "").strip()
    region_note = request.form.get("region_note", "").strip()
    prep_tip = request.form.get("prep_tip", "").strip()
    source_note = request.form.get("source_note", "").strip()

    form_data = {
        "food_name": food_name, "category": category, "season_name": season_name,
        "month_or_season": month_or_season, "region_note": region_note,
        "prep_tip": prep_tip, "source_note": source_note,
    }
    if not food_name or not month_or_season or category not in {"Fruit", "Vegetable", "Greens & Herbs"} or season_name not in {"Summer", "Monsoon", "Winter", "All-Year"}:
        flash("Please provide valid seasonal food name, category, season, and months.", "error")
        ctx = _fetch_admin_overview_context("seasonal", {}, 1)
        return render_template("admin.html", **ctx, form_data=form_data), 400

    icon_key = "fruit" if category == "Fruit" else ("leafy" if "Greens" in category else "carrot")
    def _insert():
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO seasonal_foods (
                    food_name, category, season_name, month_or_season,
                    region_note, prep_tip, icon_key, source_note, reviewed_on
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    food_name[:120], category, season_name, month_or_season[:100],
                    region_note[:300], prep_tip[:300], icon_key,
                    source_note[:200], date.today().isoformat(),
                ),
            )

    run_db_with_retry(_insert)
    flash("Seasonal food entry saved.", "success")
    return redirect(url_for("admin.admin_panel", tab="seasonal"))


@admin_bp.route("/admin/seasonal/<int:item_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_edit_seasonal(item_id: int):
    def _get():
        with get_connection() as conn:
            return conn.execute("SELECT * FROM seasonal_foods WHERE id = ?", (item_id,)).fetchone()

    item = run_db_with_retry(_get)
    if not item:
        abort(404)

    if request.method == "POST":
        food_name = request.form.get("food_name", "").strip()
        category = request.form.get("category", "Fruit").strip()
        season_name = request.form.get("season_name", "All-Year").strip()
        month_or_season = request.form.get("month_or_season", "").strip()
        region_note = request.form.get("region_note", "").strip()
        prep_tip = request.form.get("prep_tip", "").strip()
        source_note = request.form.get("source_note", "").strip()
        data = {
            "food_name": food_name, "category": category, "season_name": season_name,
            "month_or_season": month_or_season, "region_note": region_note,
            "prep_tip": prep_tip, "source_note": source_note,
        }
        if not food_name or not month_or_season:
            flash("Please provide food name and month/season notes.", "error")
            return render_template("admin_edit.html", kind="seasonal", item=item, form_data=data, show_floating_chat=False), 400

        icon_key = "fruit" if category == "Fruit" else ("leafy" if "Greens" in category else "carrot")
        def _update():
            with get_connection() as conn:
                conn.execute(
                    """
                    UPDATE seasonal_foods SET
                        food_name = ?, category = ?, season_name = ?, month_or_season = ?,
                        region_note = ?, prep_tip = ?, icon_key = ?, source_note = ?, reviewed_on = ?
                    WHERE id = ?
                    """,
                    (
                        food_name[:120], category, season_name, month_or_season[:100],
                        region_note[:300], prep_tip[:300], icon_key,
                        source_note[:200], date.today().isoformat(), item_id,
                    ),
                )

        run_db_with_retry(_update)
        flash("Seasonal entry updated.", "success")
        return redirect(url_for("admin.admin_panel", tab="seasonal"))

    return render_template("admin_edit.html", kind="seasonal", item=item, form_data=dict(item), show_floating_chat=False)


@admin_bp.route("/admin/seasonal/<int:item_id>/delete", methods=["POST"])
@admin_required
def admin_delete_seasonal(item_id: int):
    def _del():
        with get_connection() as conn:
            return conn.execute("DELETE FROM seasonal_foods WHERE id = ?", (item_id,)).rowcount

    if run_db_with_retry(_del) == 0:
        abort(404)
    flash("Seasonal item deleted.", "success")
    return redirect(url_for("admin.admin_panel", tab="seasonal"))


# ---------------------------------------------------------------------------
# Daily Facts CRUD
# ---------------------------------------------------------------------------
@admin_bp.route("/admin/facts/add", methods=["POST"])
@admin_required
def admin_add_fact():
    fact_text = request.form.get("fact_text", "").strip()
    topic = request.form.get("topic", "Healthy Eating").strip()
    source_note = request.form.get("source_note", "").strip()
    reviewer = request.form.get("reviewer", "Project Reviewer").strip()
    form_data = {"fact_text": fact_text, "topic": topic, "source_note": source_note, "reviewer": reviewer}

    if not fact_text or not source_note:
        flash("Please provide fact text and source note.", "error")
        ctx = _fetch_admin_overview_context("facts", {}, 1)
        return render_template("admin.html", **ctx, form_data=form_data), 400

    try:
        def _insert():
            with get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO daily_facts (fact_text, topic, source_note, reviewer, reviewed_on, is_active)
                    VALUES (?, ?, ?, ?, ?, 1)
                    """,
                    (fact_text[:500], topic[:80], source_note[:200], reviewer[:80], date.today().isoformat()),
                )

        run_db_with_retry(_insert)
        flash("Daily fact saved.", "success")
        return redirect(url_for("admin.admin_panel", tab="facts"))
    except DBIntegrityError:
        flash("This fact already exists.", "error")
        ctx = _fetch_admin_overview_context("facts", {}, 1)
        return render_template("admin.html", **ctx, form_data=form_data), 400


@admin_bp.route("/admin/facts/<int:fact_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_edit_fact(fact_id: int):
    def _get():
        with get_connection() as conn:
            return conn.execute("SELECT * FROM daily_facts WHERE id = ?", (fact_id,)).fetchone()

    fact = run_db_with_retry(_get)
    if not fact:
        abort(404)

    if request.method == "POST":
        fact_text = request.form.get("fact_text", "").strip()
        topic = request.form.get("topic", "Healthy Eating").strip()
        source_note = request.form.get("source_note", "").strip()
        reviewer = request.form.get("reviewer", "Project Reviewer").strip()
        data = {"fact_text": fact_text, "topic": topic, "source_note": source_note, "reviewer": reviewer}
        if not fact_text or not source_note:
            flash("Please provide fact text and source note.", "error")
            return render_template("admin_edit.html", kind="fact", item=fact, form_data=data, show_floating_chat=False), 400
        try:
            def _update():
                with get_connection() as conn:
                    conn.execute(
                        """
                        UPDATE daily_facts SET fact_text = ?, topic = ?, source_note = ?, reviewer = ?, reviewed_on = ?
                        WHERE id = ?
                        """,
                        (fact_text[:500], topic[:80], source_note[:200], reviewer[:80], date.today().isoformat(), fact_id),
                    )

            run_db_with_retry(_update)
            flash("Daily fact updated.", "success")
            return redirect(url_for("admin.admin_panel", tab="facts"))
        except DBIntegrityError:
            flash("Another fact already uses that wording.", "error")
            return render_template("admin_edit.html", kind="fact", item=fact, form_data=data, show_floating_chat=False), 400

    return render_template("admin_edit.html", kind="fact", item=fact, form_data=dict(fact), show_floating_chat=False)


@admin_bp.route("/admin/facts/<int:fact_id>/delete", methods=["POST"])
@admin_required
def admin_delete_fact(fact_id: int):
    def _del():
        with get_connection() as conn:
            return conn.execute("DELETE FROM daily_facts WHERE id = ?", (fact_id,)).rowcount

    if run_db_with_retry(_del) == 0:
        abort(404)
    flash("Daily fact deleted.", "success")
    return redirect(url_for("admin.admin_panel", tab="facts"))


# ---------------------------------------------------------------------------
# Quiz CRUD
# ---------------------------------------------------------------------------
@admin_bp.route("/admin/quiz/add", methods=["POST"])
@admin_required
def admin_add_quiz():
    question = request.form.get("question", "").strip()
    topic = request.form.get("topic", "Food Groups").strip()
    difficulty = request.form.get("difficulty_label", "Beginner").strip()
    opt1 = request.form.get("opt1", "").strip()
    opt2 = request.form.get("opt2", "").strip()
    opt3 = request.form.get("opt3", "").strip()
    opt4 = request.form.get("opt4", "").strip()
    correct_idx = request.form.get("correct_option", "1").strip()
    explanation = request.form.get("explanation", "").strip()
    source_note = request.form.get("source_note", "").strip()

    form_data = {
        "question": question, "topic": topic, "difficulty_label": difficulty,
        "opt1": opt1, "opt2": opt2, "opt3": opt3, "opt4": opt4,
        "correct_option": correct_idx, "explanation": explanation, "source_note": source_note,
    }

    if not all([question, opt1, opt2, opt3, opt4, explanation]) or correct_idx not in {"1", "2", "3", "4"}:
        flash("Please complete the question, all four options, select one correct option, and add the explanation.", "error")
        ctx = _fetch_admin_overview_context("quiz", {}, 1)
        return render_template("admin.html", **ctx, form_data=form_data), 400

    try:
        def _insert():
            with get_connection() as conn:
                q_id = insert_returning_id(
                    conn,
                    """
                    INSERT INTO quiz_questions (question, explanation, topic, difficulty_label, is_active, source_note)
                    VALUES (?, ?, ?, ?, 1, ?)
                    """,
                    (question[:300], explanation[:400], topic[:60], difficulty[:40], source_note[:200]),
                )
                for idx, txt in enumerate((opt1, opt2, opt3, opt4), start=1):
                    conn.execute(
                        "INSERT INTO quiz_options (question_id, option_text, is_correct) VALUES (?, ?, ?)",
                        (q_id, txt[:200], 1 if str(idx) == correct_idx else 0),
                    )

        run_db_with_retry(_insert)
        flash("Quiz question added.", "success")
        return redirect(url_for("admin.admin_panel", tab="quiz"))
    except DBIntegrityError:
        flash("A question with that wording already exists.", "error")
        ctx = _fetch_admin_overview_context("quiz", {}, 1)
        return render_template("admin.html", **ctx, form_data=form_data), 400


@admin_bp.route("/admin/quiz/<int:q_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_edit_quiz(q_id: int):
    def _load():
        with get_connection() as conn:
            q = conn.execute("SELECT * FROM quiz_questions WHERE id = ?", (q_id,)).fetchone()
            opts = conn.execute("SELECT * FROM quiz_options WHERE question_id = ? ORDER BY id", (q_id,)).fetchall()
            return q, opts

    q, opts = run_db_with_retry(_load)
    if not q:
        abort(404)

    if request.method == "POST":
        question = request.form.get("question", "").strip()
        topic = request.form.get("topic", "Food Groups").strip()
        difficulty = request.form.get("difficulty_label", "Beginner").strip()
        opt1 = request.form.get("opt1", "").strip()
        opt2 = request.form.get("opt2", "").strip()
        opt3 = request.form.get("opt3", "").strip()
        opt4 = request.form.get("opt4", "").strip()
        correct_idx = request.form.get("correct_option", "1").strip()
        explanation = request.form.get("explanation", "").strip()
        source_note = request.form.get("source_note", "").strip()
        data = {
            "question": question, "topic": topic, "difficulty_label": difficulty,
            "opt1": opt1, "opt2": opt2, "opt3": opt3, "opt4": opt4,
            "correct_option": correct_idx, "explanation": explanation, "source_note": source_note,
        }
        if not all([question, opt1, opt2, opt3, opt4, explanation]) or correct_idx not in {"1", "2", "3", "4"}:
            flash("Please complete the question, four options, one correct answer, and explanation.", "error")
            return render_template("admin_edit.html", kind="quiz", item=q, form_data=data, show_floating_chat=False), 400
        try:
            def _update():
                with get_connection() as conn:
                    conn.execute(
                        """
                        UPDATE quiz_questions SET question = ?, explanation = ?, topic = ?, difficulty_label = ?, source_note = ?
                        WHERE id = ?
                        """,
                        (question[:300], explanation[:400], topic[:60], difficulty[:40], source_note[:200], q_id),
                    )
                    conn.execute("DELETE FROM quiz_options WHERE question_id = ?", (q_id,))
                    for idx, txt in enumerate((opt1, opt2, opt3, opt4), start=1):
                        conn.execute(
                            "INSERT INTO quiz_options (question_id, option_text, is_correct) VALUES (?, ?, ?)",
                            (q_id, txt[:200], 1 if str(idx) == correct_idx else 0),
                        )

            run_db_with_retry(_update)
            flash("Quiz question updated.", "success")
            return redirect(url_for("admin.admin_panel", tab="quiz"))
        except DBIntegrityError:
            flash("Another question already uses that wording.", "error")
            return render_template("admin_edit.html", kind="quiz", item=q, form_data=data, show_floating_chat=False), 400

    initial = dict(q)
    for idx in range(4):
        key = f"opt{idx + 1}"
        initial[key] = opts[idx]["option_text"] if idx < len(opts) else ""
        if idx < len(opts) and opts[idx]["is_correct"]:
            initial["correct_option"] = str(idx + 1)
    initial.setdefault("correct_option", "1")
    return render_template("admin_edit.html", kind="quiz", item=q, form_data=initial, show_floating_chat=False)


@admin_bp.route("/admin/quiz/<int:q_id>/delete", methods=["POST"])
@admin_required
def admin_delete_quiz(q_id: int):
    def _del():
        with get_connection() as conn:
            return conn.execute("DELETE FROM quiz_questions WHERE id = ?", (q_id,)).rowcount

    if run_db_with_retry(_del) == 0:
        abort(404)
    flash("Quiz question deleted.", "success")
    return redirect(url_for("admin.admin_panel", tab="quiz"))

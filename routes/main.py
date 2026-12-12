"""Main public landing, dashboard, and NutriPal AI routes."""

from flask import Blueprint, jsonify, redirect, render_template, request, url_for

import config
from db import get_connection, run_db_with_retry
from nutripal import ask_nutripal
from routes.helpers import current_monday_iso, get_daily_fact, today_day_name
from services.growth_screening_service import screen_child_growth
from services.referral_service import summarize_dashboard_queue

main_bp = Blueprint("main", __name__)


@main_bp.route("/favicon.ico")
def favicon():
    return redirect(url_for("static", filename="images/favicon.svg"))


@main_bp.route("/")
def home():
    def _load():
        with get_connection() as conn:
            return get_daily_fact(conn)

    daily_fact = run_db_with_retry(_load)
    return render_template("home.html", daily_fact=daily_fact)


@main_bp.route("/dashboard")
def dashboard():
    today_monday = current_monday_iso()
    today_name = today_day_name()

    def _load():
        with get_connection() as conn:
            child_count = conn.execute("SELECT COUNT(*) FROM children").fetchone()[0]
            growth_count = conn.execute("SELECT COUNT(*) FROM growth_records").fetchone()[0]
            latest_growth_row = conn.execute(
                "SELECT MAX(measurement_date) AS latest_date FROM growth_records"
            ).fetchone()
            latest_growth_date = latest_growth_row["latest_date"] if latest_growth_row else None

            weeks = [
                r["week_start"]
                for r in conn.execute(
                    "SELECT DISTINCT week_start FROM meal_plan_days ORDER BY week_start"
                ).fetchall()
            ]
            if today_monday in weeks:
                active_week = today_monday
            elif weeks:
                active_week = weeks[-1]
            else:
                active_week = None

            weekly_meal_count = (
                conn.execute(
                    "SELECT COUNT(*) FROM meal_plan_days WHERE week_start = ?",
                    (active_week,),
                ).fetchone()[0]
                if active_week
                else 0
            )

            food_count = conn.execute("SELECT COUNT(*) FROM food_items WHERE is_active = 1").fetchone()[0]
            recipe_count = conn.execute("SELECT COUNT(*) FROM recipes WHERE is_active = 1").fetchone()[0]
            seasonal_count = conn.execute("SELECT COUNT(*) FROM seasonal_foods").fetchone()[0]
            quiz_count = conn.execute("SELECT COUNT(*) FROM quiz_questions WHERE is_active = 1").fetchone()[0]

            preview_day = today_name
            menu_preview = []
            if active_week:
                menu_preview = conn.execute(
                    """
                    SELECT * FROM meal_plan_days
                    WHERE week_start = ? AND age_group = '1-3' AND day_name = ?
                    ORDER BY CASE meal_type
                        WHEN 'Breakfast' THEN 1
                        WHEN 'Mid-morning' THEN 2
                        WHEN 'Lunch' THEN 3
                        WHEN 'Evening' THEN 4
                        ELSE 5
                    END
                    """,
                    (active_week, preview_day),
                ).fetchall()
                if not menu_preview:
                    # Fallback cleanly to first available day in that week if today's day has no entries
                    first_day_row = conn.execute(
                        "SELECT day_name FROM meal_plan_days WHERE week_start = ? AND age_group = '1-3' ORDER BY meal_date LIMIT 1",
                        (active_week,),
                    ).fetchone()
                    if first_day_row:
                        preview_day = first_day_row["day_name"]
                        menu_preview = conn.execute(
                            """
                            SELECT * FROM meal_plan_days
                            WHERE week_start = ? AND age_group = '1-3' AND day_name = ?
                            ORDER BY CASE meal_type
                                WHEN 'Breakfast' THEN 1
                                WHEN 'Mid-morning' THEN 2
                                WHEN 'Lunch' THEN 3
                                WHEN 'Evening' THEN 4
                                ELSE 5
                            END
                            """,
                            (active_week, preview_day),
                        ).fetchall()

            daily_fact = get_daily_fact(conn)
            children_all = conn.execute("SELECT * FROM children ORDER BY id").fetchall()
            growth_all = conn.execute("SELECT * FROM growth_records ORDER BY measurement_date, id").fetchall()
            referrals_all = conn.execute("SELECT * FROM referrals ORDER BY follow_up_date, id DESC").fetchall()
            reviews_latest = conn.execute(
                """
                SELECT gr.* FROM growth_reviews gr
                INNER JOIN (SELECT child_id, MAX(id) AS max_id FROM growth_reviews GROUP BY child_id) x
                ON gr.id = x.max_id
                """
            ).fetchall()

            recs_by_child: dict[int, list] = {}
            for r in growth_all:
                recs_by_child.setdefault(int(r["child_id"]), []).append(dict(r))
            revs_by_child = {int(rv["child_id"]): dict(rv) for rv in reviews_latest}
            gs_summary = summarize_dashboard_queue(
                [dict(c) for c in children_all],
                recs_by_child,
                [dict(rf) for rf in referrals_all],
                revs_by_child,
                screen_child_growth,
            )

            return {
                "child_count": child_count,
                "growth_count": growth_count,
                "latest_growth_date": latest_growth_date,
                "weekly_meal_count": weekly_meal_count,
                "food_and_learning_count": food_count + recipe_count,
                "recipe_count": recipe_count,
                "seasonal_count": seasonal_count,
                "quiz_count": quiz_count,
                "active_week": active_week,
                "preview_day": preview_day,
                "is_historical_week": bool(active_week and active_week < today_monday),
                "menu_preview": menu_preview,
                "daily_fact": daily_fact,
                "gs_counts": gs_summary["counts"],
            }

    data = run_db_with_retry(_load)
    return render_template(
        "dashboard.html",
        stats=data,
        menu_preview=data["menu_preview"],
        daily_fact=data["daily_fact"],
        show_floating_chat=False,
    )


@main_bp.route("/nutripal")
def nutripal_page():
    return render_template(
        "chat.html",
        ai_configured=bool(config.GEMINI_API_KEY),
        show_floating_chat=False,
    )


@main_bp.route("/ask-nutripal", methods=["POST"])
def ask_nutripal_route():
    if request.is_json:
        data = request.get_json(silent=True) or {}
        question = data.get("question", "")
    else:
        question = request.form.get("question", "")

    client_key = request.remote_addr or "local"
    payload, status_code = ask_nutripal(question, client_key=client_key)
    return jsonify(payload), status_code

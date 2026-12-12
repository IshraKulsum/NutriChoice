"""Learning Hub, Build-a-Plate, Quiz, Food Match, Safety, Hydration, and Printables."""

from flask import Blueprint, render_template

from config import FOOD_GROUP_MAP
from db import get_connection, run_db_with_retry

learning_bp = Blueprint("learning", __name__)


@learning_bp.route("/nutrition_awareness")
def nutrition_awareness():
    return render_template("nutrition_awareness.html")


@learning_bp.route("/food-safety")
def food_safety():
    return render_template("food_safety.html")


@learning_bp.route("/hydration")
def hydration():
    return render_template("hydration.html")


@learning_bp.route("/learning")
def learning():
    return render_template("learning.html")


@learning_bp.route("/learning/build-a-plate")
def build_a_plate():
    # Aligned with all 6 NutriCare food groups + safe drinking water habit
    plate_foods = [
        {"name": "Soft Rice", "group": "Cereals & Millets", "icon_key": "rice"},
        {"name": "Ragi Porridge", "group": "Cereals & Millets", "icon_key": "grains"},
        {"name": "Whole-Wheat Chapati", "group": "Cereals & Millets", "icon_key": "grains"},
        {"name": "Moong Dal", "group": "Pulses & Legumes", "icon_key": "pulses"},
        {"name": "Soft Cooked Chana", "group": "Pulses & Legumes", "icon_key": "pulses"},
        {"name": "Spinach (Palak)", "group": "Vegetables", "icon_key": "leafy"},
        {"name": "Steamed Carrot", "group": "Vegetables", "icon_key": "carrot"},
        {"name": "Golden Pumpkin", "group": "Vegetables", "icon_key": "pumpkin"},
        {"name": "Ripe Banana", "group": "Fruits", "icon_key": "banana"},
        {"name": "Ripe Papaya", "group": "Fruits", "icon_key": "fruit"},
        {"name": "Fresh Curd (Dahi)", "group": "Dairy & Animal-Source", "icon_key": "dairy"},
        {"name": "Boiled Egg / Paneer", "group": "Dairy & Animal-Source", "icon_key": "egg"},
        {"name": "Powdered Sesame / Groundnut", "group": "Nuts, Seeds & Fats", "icon_key": "seeds"},
        {"name": "Drop of Cooking Oil / Ghee", "group": "Nuts, Seeds & Fats", "icon_key": "seeds"},
    ]
    return render_template("build_a_plate.html", plate_foods=plate_foods, show_floating_chat=False)


@learning_bp.route("/learning/quiz")
def quiz():
    def _load():
        with get_connection() as conn:
            q_rows = conn.execute(
                "SELECT * FROM quiz_questions WHERE is_active = 1 ORDER BY id"
            ).fetchall()
            opt_rows = conn.execute("SELECT * FROM quiz_options ORDER BY id").fetchall()
            return q_rows, opt_rows

    q_rows, opt_rows = run_db_with_retry(_load)
    options_by_q: dict[int, list[dict]] = {}
    for o in opt_rows:
        options_by_q.setdefault(o["question_id"], []).append(
            {"option_text": o["option_text"], "is_correct": bool(o["is_correct"])}
        )

    questions_json = [
        {
            "id": q["id"],
            "question": q["question"],
            "explanation": q["explanation"],
            "topic": q["topic"],
            "difficulty_label": q["difficulty_label"],
            "source_note": q["source_note"],
            "options": options_by_q.get(q["id"], []),
        }
        for q in q_rows
    ]
    return render_template("quiz.html", questions_json=questions_json, show_floating_chat=False)


@learning_bp.route("/learning/match")
def food_match():
    def _load():
        with get_connection() as conn:
            return conn.execute(
                "SELECT name, food_group, icon_key FROM food_items WHERE is_active = 1 ORDER BY id"
            ).fetchall()

    db_foods = run_db_with_retry(_load)

    # Pick balanced up-to-2 items per group dynamically from DB so admin edits reflect cleanly
    per_group: dict[str, int] = {}
    match_items = []
    for f in db_foods:
        grp = f["food_group"]
        if grp in FOOD_GROUP_MAP and per_group.get(grp, 0) < 2 and len(match_items) < 10:
            per_group[grp] = per_group.get(grp, 0) + 1
            match_items.append({"name": f["name"], "group": grp, "icon_key": f["icon_key"]})

    if not match_items:
        match_items = [
            {"name": "Ragi (Finger Millet)", "group": "Cereals & Millets", "icon_key": "grains"},
            {"name": "Moong Dal", "group": "Pulses & Legumes", "icon_key": "pulses"},
            {"name": "Spinach (Palak)", "group": "Vegetables", "icon_key": "leafy"},
            {"name": "Ripe Banana", "group": "Fruits", "icon_key": "banana"},
            {"name": "Curd (Dahi)", "group": "Dairy & Animal-Source", "icon_key": "dairy"},
            {"name": "Powdered Sesame", "group": "Nuts, Seeds & Fats", "icon_key": "seeds"},
        ]

    match_buckets = [
        {"name": "Cereals & Millets", "hint": "Energy grains", "badge_class": "tag-butter", "panel_class": "card-butter"},
        {"name": "Pulses & Legumes", "hint": "Plant proteins", "badge_class": "tag-peach", "panel_class": "card-peach"},
        {"name": "Vegetables", "hint": "Colourful veggies & greens", "badge_class": "tag-mint", "panel_class": "card-mint"},
        {"name": "Fruits", "hint": "Fresh vitamin-rich fruits", "badge_class": "tag-coral", "panel_class": "card-peach"},
        {"name": "Dairy & Animal-Source", "hint": "Milk, curd, eggs", "badge_class": "tag-lavender", "panel_class": "card-lavender"},
        {"name": "Nuts, Seeds & Fats", "hint": "Finely powdered seeds & fats", "badge_class": "tag-teal", "panel_class": "card-mint"},
    ]
    return render_template(
        "food_match.html",
        match_items=match_items,
        match_buckets=match_buckets,
        show_floating_chat=False,
    )


@learning_bp.route("/printables")
def printables():
    return render_template("printables.html")


@learning_bp.route("/printables/food-groups")
def printable_food_groups():
    return render_template("printable_food_groups.html")


@learning_bp.route("/printables/food-safety")
def printable_food_safety():
    return render_template("printable_food_safety.html")

"""Child registration, profile details/edit, and growth-tracking routes."""

from datetime import date
import time

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

import config
from db import escape_like, get_connection, run_db_with_retry

children_bp = Blueprint("children", __name__)


def _validate_child_form(form) -> tuple[bool, dict[str, str], int, dict[str, str]]:
    name = form.get("name", "").strip()
    age_raw = form.get("age", "").strip()
    dob_raw = form.get("date_of_birth", "").strip()
    gender = form.get("gender", "").strip()
    guardian = form.get("guardian", "").strip()
    errors: dict[str, str] = {}

    if not name or len(name) > 100:
        errors["name"] = "Please enter a child name (1–100 characters)."
    if dob_raw:
        try:
            dob_dt = date.fromisoformat(dob_raw)
            if dob_dt > date.today():
                errors["date_of_birth"] = "Date of birth cannot be in the future."
        except ValueError:
            errors["date_of_birth"] = "Please enter a valid Date of Birth (YYYY-MM-DD)."
    try:
        age = int(age_raw)
    except ValueError:
        age = -1
    if not 0 <= age <= 72:
        errors["age"] = "Age must be a whole number between 0 and 72 months."
    if gender not in {"Male", "Female", "Other"}:
        errors["gender"] = "Please choose Male, Female, or Other."
    if not guardian or len(guardian) > 100:
        errors["guardian"] = "Please enter a guardian name (1–100 characters)."

    return (
        len(errors) == 0,
        {"name": name, "age": age_raw, "date_of_birth": dob_raw, "gender": gender, "guardian": guardian},
        age,
        errors,
    )


@children_bp.route("/children", methods=["GET", "POST"])
def children():
    form_data: dict[str, str] = {}
    errors: dict[str, str] = {}
    if request.method == "POST":
        valid, form_data, age, errors = _validate_child_form(request.form)
        if not valid:
            flash("Please check the highlighted fields. Age must be between 0 and 72 months.", "error")
            return (
                render_template(
                    "children.html",
                    form_data=form_data,
                    errors=errors,
                    show_floating_chat=False,
                ),
                400,
            )

        # Prevent rapid accidental double-submission of the exact same profile within 10s
        sig = f"{form_data['name'].lower()}|{age}|{form_data['gender']}|{form_data['guardian'].lower()}"
        now = time.time()
        last = session.get("_last_child_submit")
        if isinstance(last, dict) and last.get("sig") == sig and now - float(last.get("ts", 0)) < 10:
            flash("Child already registered (duplicate double-click prevented).", "success")
            return redirect(url_for("children.registered_children"))

        def _insert():
            with get_connection() as conn:
                conn.execute(
                    "INSERT INTO children (name, age, gender, guardian, date_of_birth) VALUES (?, ?, ?, ?, ?)",
                    (form_data["name"], age, form_data["gender"], form_data["guardian"], form_data.get("date_of_birth", "")),
                )

        run_db_with_retry(_insert)
        session["_last_child_submit"] = {"sig": sig, "ts": now}
        flash("Child registered successfully.", "success")
        return redirect(url_for("children.registered_children"))

    return render_template(
        "children.html",
        form_data=form_data,
        errors=errors,
        show_floating_chat=False,
    )


@children_bp.route("/registered_children")
def registered_children():
    search = request.args.get("search", "").strip()
    escaped = escape_like(search)

    def _load():
        with get_connection() as conn:
            return conn.execute(
                """
                SELECT * FROM children
                WHERE LOWER(name) LIKE LOWER(?) ESCAPE '\\' OR LOWER(guardian) LIKE LOWER(?) ESCAPE '\\'
                ORDER BY id DESC
                """,
                (f"%{escaped}%", f"%{escaped}%"),
            ).fetchall()

    records = run_db_with_retry(_load)
    return render_template(
        "registered_children.html",
        children=records,
        search=search,
        show_floating_chat=False,
    )


@children_bp.route("/children/<int:child_id>")
def child_detail(child_id: int):
    def _load():
        with get_connection() as conn:
            child = conn.execute("SELECT * FROM children WHERE id = ?", (child_id,)).fetchone()
            if not child:
                return None, []
            records = conn.execute(
                """
                SELECT id, child_id, measurement_date, height, weight
                FROM growth_records
                WHERE child_id = ?
                ORDER BY measurement_date DESC, id DESC
                """,
                (child_id,),
            ).fetchall()
            return child, records

    child, records = run_db_with_retry(_load)
    if not child:
        abort(404)

    chart_records = [
        {
            "child_id": r["child_id"],
            "child_name": child["name"],
            "date": r["measurement_date"],
            "height": r["height"],
            "weight": r["weight"],
        }
        for r in records
    ]
    return render_template(
        "child_detail.html",
        child=child,
        records=records,
        chart_records=chart_records,
        show_floating_chat=False,
    )


@children_bp.route("/children/<int:child_id>/edit", methods=["GET", "POST"])
def edit_child(child_id: int):
    def _fetch():
        with get_connection() as conn:
            return conn.execute("SELECT * FROM children WHERE id = ?", (child_id,)).fetchone()

    child = run_db_with_retry(_fetch)
    if not child:
        abort(404)

    form_data: dict[str, str] = {}
    errors: dict[str, str] = {}
    if request.method == "POST":
        valid, form_data, age, errors = _validate_child_form(request.form)
        if not valid:
            flash("Please check all fields. Age must be between 0 and 72 months.", "error")
            return (
                render_template(
                    "child_edit.html",
                    child=child,
                    form_data=form_data,
                    errors=errors,
                    show_floating_chat=False,
                ),
                400,
            )

        def _update():
            with get_connection() as conn:
                conn.execute(
                    "UPDATE children SET name = ?, age = ?, gender = ?, guardian = ?, date_of_birth = ? WHERE id = ?",
                    (form_data["name"], age, form_data["gender"], form_data["guardian"], form_data.get("date_of_birth", ""), child_id),
                )

        run_db_with_retry(_update)
        flash("Child profile updated.", "success")
        return redirect(url_for("children.child_detail", child_id=child_id))

    return render_template(
        "child_edit.html",
        child=child,
        form_data=form_data,
        errors=errors,
        show_floating_chat=False,
    )


@children_bp.route("/delete_child/<int:child_id>", methods=["POST"])
def delete_child(child_id: int):
    def _delete():
        with get_connection() as conn:
            cur = conn.execute("DELETE FROM children WHERE id = ?", (child_id,))
            return cur.rowcount

    deleted = run_db_with_retry(_delete)
    if deleted == 0:
        abort(404)
    flash("Child record deleted.", "success")
    return redirect(url_for("children.registered_children"))


@children_bp.route("/growth_tracking", methods=["GET", "POST"])
def growth_tracking():
    form_data: dict[str, str] = {}
    errors: dict[str, str] = {}
    selected_child_id = request.args.get("child_id", "").strip()
    status_code = 200

    if request.method == "POST":
        child_id = request.form.get("child_id", "").strip()
        measurement_date = request.form.get("measurement_date", "").strip()
        height_raw = request.form.get("height", "").strip()
        weight_raw = request.form.get("weight", "").strip()
        form_data = {
            "child_id": child_id,
            "measurement_date": measurement_date,
            "height": height_raw,
            "weight": weight_raw,
        }
        selected_child_id = child_id

        try:
            child_id_int = int(child_id)
        except ValueError:
            child_id_int = 0
            errors["child_id"] = "Please select a registered child."

        try:
            valid_date = date.fromisoformat(measurement_date)
            if valid_date > date.today():
                errors["measurement_date"] = "Measurement date cannot be in the future."
        except ValueError:
            errors["measurement_date"] = "Please enter a valid date (YYYY-MM-DD)."

        try:
            height = float(height_raw)
            if not config.GROWTH_MIN_HEIGHT_CM <= height <= config.GROWTH_MAX_HEIGHT_CM:
                errors["height"] = (
                    f"Height entry must be between {config.GROWTH_MIN_HEIGHT_CM:g} and {config.GROWTH_MAX_HEIGHT_CM:g} cm."
                )
        except ValueError:
            height = 0.0
            errors["height"] = "Please enter a numeric height in cm."

        try:
            weight = float(weight_raw)
            if not config.GROWTH_MIN_WEIGHT_KG <= weight <= config.GROWTH_MAX_WEIGHT_KG:
                errors["weight"] = (
                    f"Weight entry must be between {config.GROWTH_MIN_WEIGHT_KG:g} and {config.GROWTH_MAX_WEIGHT_KG:g} kg."
                )
        except ValueError:
            weight = 0.0
            errors["weight"] = "Please enter a numeric weight in kg."

        if not errors:
            def _save():
                with get_connection() as conn:
                    exists = conn.execute("SELECT id FROM children WHERE id = ?", (child_id_int,)).fetchone()
                    if not exists:
                        return False
                    conn.execute(
                        "INSERT INTO growth_records (child_id, measurement_date, height, weight) VALUES (?, ?, ?, ?)",
                        (child_id_int, measurement_date, round(height, 1), round(weight, 1)),
                    )
                    return True

            if run_db_with_retry(_save):
                flash("Growth measurement saved.", "success")
                return redirect(url_for("children.growth_tracking", child_id=child_id_int))
            errors["child_id"] = "Please select a registered child."

        flash("Please review the highlighted measurement fields.", "error")
        status_code = 400

    def _load():
        with get_connection() as conn:
            child_list = conn.execute("SELECT id, name, age FROM children ORDER BY name").fetchall()
            records = conn.execute(
                """
                SELECT g.id, g.child_id, c.name, g.measurement_date, g.height, g.weight
                FROM growth_records g
                JOIN children c ON c.id = g.child_id
                ORDER BY g.measurement_date DESC, g.id DESC
                """
            ).fetchall()
            return child_list, records

    child_list, records = run_db_with_retry(_load)

    # Smart default chart child: pick first child that actually has measurements when none selected
    if not selected_child_id and records:
        selected_child_id = str(records[0]["child_id"])

    chart_records = [
        {
            "child_id": r["child_id"],
            "child_name": r["name"],
            "date": r["measurement_date"],
            "height": r["height"],
            "weight": r["weight"],
        }
        for r in records
    ]
    return (
        render_template(
            "growth_tracking.html",
            children=child_list,
            records=records,
            chart_records=chart_records,
            selected_child_id=selected_child_id,
            form_data=form_data,
            errors=errors,
            min_height=config.GROWTH_MIN_HEIGHT_CM,
            max_height=config.GROWTH_MAX_HEIGHT_CM,
            min_weight=config.GROWTH_MIN_WEIGHT_KG,
            max_weight=config.GROWTH_MAX_WEIGHT_KG,
            today=date.today().isoformat(),
            show_floating_chat=False,
        ),
        status_code,
    )


@children_bp.route("/delete_growth/<int:record_id>", methods=["POST"])
def delete_growth(record_id: int):
    preserve_child = request.form.get("child_id", "").strip()

    def _delete():
        with get_connection() as conn:
            row = conn.execute("SELECT child_id FROM growth_records WHERE id = ?", (record_id,)).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM growth_records WHERE id = ?", (record_id,))
            return row["child_id"]

    deleted_child_id = run_db_with_retry(_delete)
    if deleted_child_id is None:
        abort(404)
    flash("Growth record deleted.", "success")
    target_child = preserve_child or str(deleted_child_id)
    return redirect(url_for("children.growth_tracking", child_id=target_child))

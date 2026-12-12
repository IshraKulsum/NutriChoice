"""Growth Support, WHO Growth Screening, Safe Food Suggestions & Referral Blueprint."""

from datetime import date
import json

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

import config
from db import get_connection, run_db_with_retry
from services.food_suggestion_service import (
    age_band_for_months,
    filter_safe_foods,
    get_age_guidance_summary,
    resolve_effective_age_months,
)
from services.growth_screening_service import screen_child_growth
from services.referral_service import evaluate_referral_recommendation, summarize_dashboard_queue

growth_support_bp = Blueprint("growth_support", __name__)


def _parse_child_and_records(child_id: int):
    with get_connection() as conn:
        child = conn.execute("SELECT * FROM children WHERE id = ?", (child_id,)).fetchone()
        if not child:
            return None, [], None, [], [], [], [], []
        records = conn.execute(
            """
            SELECT * FROM growth_records
            WHERE child_id = ?
            ORDER BY measurement_date DESC, id DESC
            """,
            (child_id,),
        ).fetchall()
        food_profile = conn.execute(
            "SELECT * FROM child_food_profile WHERE child_id = ?",
            (child_id,),
        ).fetchone()
        catalog = conn.execute(
            "SELECT * FROM food_catalog ORDER BY food_group, age_min_months, name"
        ).fetchall()
        safety_rules = conn.execute(
            "SELECT * FROM food_safety_rules WHERE active = 1 ORDER BY id"
        ).fetchall()
        play_items = conn.execute(
            "SELECT * FROM play_activities WHERE active = 1 ORDER BY age_min_months, id"
        ).fetchall()
        reviews = conn.execute(
            "SELECT * FROM growth_reviews WHERE child_id = ? ORDER BY reviewed_at DESC, id DESC",
            (child_id,),
        ).fetchall()
        referrals = conn.execute(
            "SELECT * FROM referrals WHERE child_id = ? ORDER BY created_at DESC, id DESC",
            (child_id,),
        ).fetchall()
        return child, records, food_profile, catalog, safety_rules, play_items, reviews, referrals


@growth_support_bp.route("/growth-support")
def overview():
    status_filter = request.args.get("status", "all").strip().lower()

    def _load():
        with get_connection() as conn:
            children = conn.execute("SELECT * FROM children ORDER BY id").fetchall()
            all_records = conn.execute(
                "SELECT * FROM growth_records ORDER BY measurement_date, id"
            ).fetchall()
            open_referrals = conn.execute(
                "SELECT * FROM referrals ORDER BY follow_up_date, id DESC"
            ).fetchall()
            latest_reviews = conn.execute(
                """
                SELECT gr.* FROM growth_reviews gr
                INNER JOIN (
                    SELECT child_id, MAX(id) AS max_id FROM growth_reviews GROUP BY child_id
                ) x ON gr.id = x.max_id
                """
            ).fetchall()
            return children, all_records, open_referrals, latest_reviews

    children, all_records, open_referrals, latest_reviews = run_db_with_retry(_load)

    records_by_child: dict[int, list] = {}
    for r in all_records:
        records_by_child.setdefault(int(r["child_id"]), []).append(dict(r))
    reviews_by_child = {int(rv["child_id"]): dict(rv) for rv in latest_reviews}

    summary = summarize_dashboard_queue(
        [dict(c) for c in children],
        records_by_child,
        [dict(rf) for rf in open_referrals],
        reviews_by_child,
        screen_child_growth,
    )

    triage_rows = summary["triage_rows"]
    if status_filter == "review":
        triage_rows = [
            row for row in triage_rows
            if row["screening"]["screening_status"]
            in {
                "Potential severe concern — prompt professional assessment",
                "Needs health-worker review",
                "Needs closer monitoring",
            }
        ]
    elif status_filter == "incomplete":
        triage_rows = [
            row for row in triage_rows
            if row["screening"]["screening_status"] in {"Incomplete measurement", "Invalid measurement"}
        ]
    elif status_filter == "overdue":
        triage_rows = [row for row in triage_rows if row["has_overdue"]]

    return render_template(
        "growth_support/overview.html",
        counts=summary["counts"],
        triage_rows=triage_rows,
        status_filter=status_filter,
        today_iso=summary["today_iso"],
        show_floating_chat=False,
    )


@growth_support_bp.route("/growth-support/child/<int:child_id>")
def child_workspace(child_id: int):
    section = request.args.get("section", "all").strip()
    food_q = request.args.get("fq", "").strip()
    food_group = request.args.get("fgroup", "").strip()

    data = run_db_with_retry(lambda: _parse_child_and_records(child_id))
    child, records, food_profile, catalog, safety_rules, play_items, reviews, referrals = data
    if not child:
        abort(404)

    child_dict = dict(child)
    records_list = [dict(r) for r in records]
    screening = screen_child_growth(child_dict, records_list)
    profile_dict = dict(food_profile) if food_profile else {
        "allergy_status": "unknown",
        "known_allergens": "",
        "dietary_pattern": "unspecified",
        "excluded_foods": "",
        "local_unavailable_foods": "",
        "feeding_or_swallowing_concerns": "no",
        "medical_red_flags": "",
        "clinician_advice_note": "",
    }
    known_allergens_list = [
        a.strip() for a in (profile_dict.get("known_allergens") or "").split(",") if a.strip()
    ]

    latest_rec = records_list[0] if records_list else None
    eff_age_months = resolve_effective_age_months(child_dict, latest_rec)

    food_result = filter_safe_foods(
        age_months=eff_age_months,
        allergy_status=profile_dict.get("allergy_status", "unknown"),
        known_allergens=known_allergens_list,
        dietary_pattern=profile_dict.get("dietary_pattern", "unspecified"),
        excluded_foods=profile_dict.get("excluded_foods", ""),
        local_unavailable_foods=profile_dict.get("local_unavailable_foods", ""),
        feeding_or_swallowing_concerns=profile_dict.get("feeding_or_swallowing_concerns", "no"),
        medical_red_flags=profile_dict.get("medical_red_flags", ""),
        catalog_rows=[dict(c) for c in catalog],
        safety_rules=[dict(s) for s in safety_rules],
        search_query=food_q,
        food_group_filter=food_group,
    )

    referral_advice = evaluate_referral_recommendation(screening, profile_dict)

    # Filter developmental play activities suitable for child's age (with all bands toggleable)
    play_list = [dict(p) for p in play_items]
    if eff_age_months is not None:
        age_rounded = int(round(eff_age_months))
        child_play = [p for p in play_list if p["age_min_months"] <= age_rounded <= p["age_max_months"]]
    else:
        child_play = []

    # Prepare chronological chart payloads: anthropometric + z-scores where eligible
    chart_records = []
    z_chart_records = []
    for item in screening["record_series"]:
        chart_records.append({
            "child_id": child_id,
            "child_name": child["name"],
            "date": item["date"],
            "height": item["height"],
            "weight": item["weight"],
        })
        w = item["who"]
        if any(w.get(k) is not None for k in ("waz", "haz", "whz")):
            z_chart_records.append({
                "date": item["date"],
                "waz": w.get("waz"),
                "haz": w.get("haz"),
                "whz": w.get("whz"),
            })

    band_key, band_label = age_band_for_months(eff_age_months)
    today_iso = date.today().isoformat()

    # Log deterministic non-personal food check once if a child_food_profile exists
    if food_profile and not food_q and not food_group:
        eligible_ids = ",".join(str(x["id"]) for x in food_result["eligible_foods"])
        run_db_with_retry(
            lambda: _log_food_suggestion(
                child_id,
                int(round(eff_age_months)) if eff_age_months is not None else None,
                eligible_ids,
                food_result["applied_filters_summary"],
            )
        )

    return render_template(
        "growth_support/child_workspace.html",
        child=child_dict,
        section=section,
        records=records_list,
        screening=screening,
        food_profile=profile_dict,
        known_allergens_list=known_allergens_list,
        food_result=food_result,
        referral_advice=referral_advice,
        eff_age_months=eff_age_months,
        age_band_key=band_key,
        age_band_label=band_label,
        age_guides=[get_age_guidance_summary(k) for k in ("0-5", "6-8", "9-11", "12-23", "24-59", "60+")],
        child_play=child_play,
        all_play=play_list,
        reviews=[dict(rv) for rv in reviews],
        referrals=[dict(rf) for rf in referrals],
        chart_records=chart_records,
        z_chart_records=z_chart_records,
        today=today_iso,
        food_q=food_q,
        food_group=food_group,
        allergen_choices=config.STANDARD_ALLERGENS,
        diet_choices=config.DIETARY_PATTERNS,
        allergy_status_choices=config.ALLERGY_STATUSES,
        recorder_roles=config.RECORDER_ROLES,
        referral_statuses=config.REFERRAL_STATUSES,
        min_height=config.GROWTH_MIN_HEIGHT_CM,
        max_height=config.GROWTH_MAX_HEIGHT_CM,
        min_weight=config.GROWTH_MIN_WEIGHT_KG,
        max_weight=config.GROWTH_MAX_WEIGHT_KG,
        muac_min=config.MUAC_MIN_CM,
        muac_max=config.MUAC_MAX_CM,
        show_floating_chat=False,
    )


def _log_food_suggestion(child_id: int, age_months: int | None, catalog_ids: str, filters_applied: str) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO food_suggestions_log (
                child_id, age_months, food_catalog_ids, filters_applied,
                disclaimer_version, generated_by, viewed_by
            ) VALUES (?, ?, ?, ?, ?, 'curated_rules', 'caregiver_or_worker')
            """,
            (
                child_id,
                age_months,
                catalog_ids,
                filters_applied,
                config.SUGGESTION_DISCLAIMER_VERSION,
            ),
        )


@growth_support_bp.route("/growth-support/child/<int:child_id>/profile-meta", methods=["POST"])
def update_child_meta(child_id: int):
    dob_raw = request.form.get("date_of_birth", "").strip()
    gender = request.form.get("gender", "").strip()
    child_notes = request.form.get("child_notes", "").strip()[:400]

    if dob_raw:
        try:
            dob_dt = date.fromisoformat(dob_raw)
            if dob_dt > date.today():
                flash("Date of birth cannot be in the future.", "error")
                return redirect(url_for("growth_support.child_workspace", child_id=child_id))
        except ValueError:
            flash("Please provide a valid Date of Birth in YYYY-MM-DD format.", "error")
            return redirect(url_for("growth_support.child_workspace", child_id=child_id))

    if gender not in {"Male", "Female", "Other"}:
        flash("Please choose Male, Female, or Other.", "error")
        return redirect(url_for("growth_support.child_workspace", child_id=child_id))

    def _update():
        with get_connection() as conn:
            row = conn.execute("SELECT age FROM children WHERE id = ?", (child_id,)).fetchone()
            if not row:
                return False
            new_age = int(row["age"])
            if dob_raw:
                dob_dt = date.fromisoformat(dob_raw)
                today = date.today()
                months = (today.year - dob_dt.year) * 12 + (today.month - dob_dt.month) - (1 if today.day < dob_dt.day else 0)
                if 0 <= months <= 72:
                    new_age = months
            conn.execute(
                "UPDATE children SET date_of_birth = ?, gender = ?, age = ?, child_notes = ? WHERE id = ?",
                (dob_raw, gender, new_age, child_notes, child_id),
            )
            return True

    if not run_db_with_retry(_update):
        abort(404)
    flash("Child birth date and reference sex updated.", "success")
    return redirect(url_for("growth_support.child_workspace", child_id=child_id))


@growth_support_bp.route("/growth-support/child/<int:child_id>/measurements", methods=["POST"])
def add_measurement(child_id: int):
    m_date = request.form.get("measurement_date", "").strip()
    weight_raw = request.form.get("weight", "").strip()
    height_raw = request.form.get("height", "").strip()
    method = request.form.get("measure_method", "").strip()
    muac_raw = request.form.get("muac_cm", "").strip()
    oedema = request.form.get("oedema_status", "unknown").strip().lower()
    recorded_by = request.form.get("recorded_by", "").strip()[:100]
    recorder_role = request.form.get("recorder_role", "").strip()[:60]
    notes = request.form.get("measurement_notes", "").strip()[:400]

    errors: list[str] = []
    try:
        m_dt = date.fromisoformat(m_date)
        if m_dt > date.today():
            errors.append("Measurement date cannot be in the future.")
    except ValueError:
        m_dt = None
        errors.append("Please enter a valid measurement date.")

    try:
        weight = round(float(weight_raw), 2)
        if not config.GROWTH_MIN_WEIGHT_KG <= weight <= config.GROWTH_MAX_WEIGHT_KG:
            errors.append(f"Weight must be between {config.GROWTH_MIN_WEIGHT_KG} and {config.GROWTH_MAX_WEIGHT_KG} kg.")
    except ValueError:
        weight = 0.0
        errors.append("Weight must be a valid number in kg.")

    try:
        height = round(float(height_raw), 1)
        if not config.GROWTH_MIN_HEIGHT_CM <= height <= config.GROWTH_MAX_HEIGHT_CM:
            errors.append(f"Height/length must be between {config.GROWTH_MIN_HEIGHT_CM} and {config.GROWTH_MAX_HEIGHT_CM} cm.")
    except ValueError:
        height = 0.0
        errors.append("Height/length must be a valid number in cm.")

    if method not in {"recumbent_length", "standing_height"}:
        errors.append("Please select measurement method: Recumbent length (lying down) or Standing height.")

    muac_val = None
    if muac_raw:
        try:
            muac_val = round(float(muac_raw), 1)
            if not config.MUAC_MIN_CM <= muac_val <= config.MUAC_MAX_CM:
                errors.append(f"MUAC must be between {config.MUAC_MIN_CM} and {config.MUAC_MAX_CM} cm.")
        except ValueError:
            errors.append("MUAC must be numeric in cm.")

    if oedema not in {"no", "yes", "unknown"}:
        oedema = "unknown"

    if oedema == "yes" and recorder_role not in {"Anganwadi Worker (AWW)", "ASHA / ANM", "Medical Officer / Paediatrician"}:
        notes = f"[Note: Oedema marked without trained-staff role confirmation — verify promptly with health worker] {notes}".strip()

    if not recorded_by:
        errors.append("Please enter the name or initials of the person recording this measurement.")

    def _save():
        with get_connection() as conn:
            child = conn.execute("SELECT id, age, date_of_birth FROM children WHERE id = ?", (child_id,)).fetchone()
            if not child:
                return "missing_child"
            dob_str = (child["date_of_birth"] or "").strip()
            if dob_str and m_dt is not None:
                try:
                    if m_dt < date.fromisoformat(dob_str):
                        return "date_before_dob"
                except ValueError:
                    pass
            conn.execute(
                """
                INSERT INTO growth_records (
                    child_id, measurement_date, height, weight, measure_method,
                    muac_cm, oedema_status, recorded_by, recorder_role,
                    measurement_notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (child_id, m_date, height, weight, method, muac_val, oedema, recorded_by, recorder_role, notes),
            )
            return "ok"

    if errors:
        flash(" ".join(errors), "error")
        return redirect(url_for("growth_support.child_workspace", child_id=child_id))

    result = run_db_with_retry(_save)
    if result == "missing_child":
        abort(404)
    if result == "date_before_dob":
        flash("Measurement date cannot be earlier than the child's Date of Birth.", "error")
        return redirect(url_for("growth_support.child_workspace", child_id=child_id))

    flash("Growth measurement recorded and screening indicators refreshed.", "success")
    return redirect(url_for("growth_support.child_workspace", child_id=child_id))


@growth_support_bp.route("/growth-support/child/<int:child_id>/food-profile", methods=["POST"])
def save_food_profile(child_id: int):
    allergy_status = request.form.get("allergy_status", "unknown").strip()
    if allergy_status not in {"unknown", "none_known", "has_allergies"}:
        allergy_status = "unknown"

    allergens = [
        a for a in request.form.getlist("known_allergens")
        if a in config.STANDARD_ALLERGEN_LABELS
    ]
    if allergy_status == "none_known":
        allergens = []
    elif allergens and allergy_status == "unknown":
        allergy_status = "has_allergies"

    dietary_pattern = request.form.get("dietary_pattern", "unspecified").strip()
    if dietary_pattern not in {"vegetarian", "eggetarian", "non_vegetarian", "unspecified"}:
        dietary_pattern = "unspecified"

    excluded_foods = request.form.get("excluded_foods", "").strip()[:300]
    local_unavailable = request.form.get("local_unavailable_foods", "").strip()[:300]
    swallow = request.form.get("feeding_or_swallowing_concerns", "no").strip()
    if swallow not in {"no", "yes", "unknown"}:
        swallow = "unknown"

    red_flags = [
        f.strip() for f in request.form.getlist("medical_red_flags")
        if f.strip() in {"swallowing_difficulty", "repeated_vomiting", "persistent_diarrhoea", "prescribed_diet", "severe_illness"}
    ]
    clinician_note = request.form.get("clinician_advice_note", "").strip()[:400]
    updated_by = request.form.get("updated_by", "").strip()[:100]

    def _upsert():
        with get_connection() as conn:
            if not conn.execute("SELECT id FROM children WHERE id = ?", (child_id,)).fetchone():
                return False
            conn.execute(
                """
                INSERT INTO child_food_profile (
                    child_id, allergy_status, known_allergens, dietary_pattern,
                    excluded_foods, local_unavailable_foods, feeding_or_swallowing_concerns,
                    medical_red_flags, clinician_advice_note, updated_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(child_id) DO UPDATE SET
                    allergy_status = excluded.allergy_status,
                    known_allergens = excluded.known_allergens,
                    dietary_pattern = excluded.dietary_pattern,
                    excluded_foods = excluded.excluded_foods,
                    local_unavailable_foods = excluded.local_unavailable_foods,
                    feeding_or_swallowing_concerns = excluded.feeding_or_swallowing_concerns,
                    medical_red_flags = excluded.medical_red_flags,
                    clinician_advice_note = excluded.clinician_advice_note,
                    updated_by = excluded.updated_by,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    child_id,
                    allergy_status,
                    ",".join(allergens),
                    dietary_pattern,
                    excluded_foods,
                    local_unavailable,
                    swallow,
                    ",".join(red_flags),
                    clinician_note,
                    updated_by,
                ),
            )
            return True

    if not run_db_with_retry(_upsert):
        abort(404)
    flash("Caregiver food preferences, allergy status & safety profile saved.", "success")
    return redirect(url_for("growth_support.child_workspace", child_id=child_id))


@growth_support_bp.route("/growth-support/child/<int:child_id>/reviews", methods=["POST"])
def add_review(child_id: int):
    reviewer_name = request.form.get("reviewer_name", "").strip()[:100]
    reviewer_role = request.form.get("reviewer_role", "").strip()[:80]
    review_notes = request.form.get("review_notes", "").strip()[:500]
    referral_needed = 1 if request.form.get("referral_needed") == "1" else 0

    if not reviewer_name or not reviewer_role:
        flash("Reviewer name and role are required to save a Health Worker Review.", "error")
        return redirect(url_for("growth_support.child_workspace", child_id=child_id))

    def _save():
        with get_connection() as conn:
            child = conn.execute("SELECT * FROM children WHERE id = ?", (child_id,)).fetchone()
            if not child:
                return False
            records = conn.execute(
                "SELECT * FROM growth_records WHERE child_id = ? ORDER BY measurement_date, id",
                (child_id,),
            ).fetchall()
            screening = screen_child_growth(dict(child), [dict(r) for r in records])
            latest_id = screening["latest_record"]["id"] if screening.get("latest_record") else None
            indicators_snapshot = json.dumps(
                {
                    "waz": screening["waz_screen"].get("label"),
                    "haz": screening["haz_screen"].get("label"),
                    "whz": screening["whz_screen"].get("label"),
                    "muac": screening["muac_screen"].get("label"),
                },
                ensure_ascii=False,
            )
            conn.execute(
                """
                INSERT INTO growth_reviews (
                    child_id, measurement_id, screening_status, overall_severity,
                    indicators_json, triggers_json, trend_summary, reviewer_name,
                    reviewer_role, review_notes, referral_needed, reference_version,
                    reviewed_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """,
                (
                    child_id,
                    latest_id,
                    screening["screening_status"],
                    screening["overall_severity"],
                    indicators_snapshot,
                    json.dumps(screening["triggers"], ensure_ascii=False),
                    screening["trend"]["summary"],
                    reviewer_name,
                    reviewer_role,
                    review_notes,
                    referral_needed,
                    screening["reference_version"],
                ),
            )
            return True

    if not run_db_with_retry(_save):
        abort(404)
    flash("Health Worker Review logged cleanly.", "success")
    return redirect(url_for("growth_support.child_workspace", child_id=child_id))


@growth_support_bp.route("/growth-support/child/<int:child_id>/referrals", methods=["POST"])
def create_referral(child_id: int):
    referral_reason = request.form.get("referral_reason", "").strip()[:300]
    referred_to = request.form.get("referred_to", "").strip()[:160]
    facility_type = request.form.get("facility_type", "").strip()[:80]
    priority_level = request.form.get("priority_level", "Health-Worker Review").strip()[:80]
    rule_code = request.form.get("rule_code", "MANUAL").strip()[:40]
    rule_source = request.form.get("rule_source", config.REFERRAL_RULE_VERSION).strip()[:200]
    referral_date = request.form.get("referral_date", date.today().isoformat()).strip()
    follow_up_date = request.form.get("follow_up_date", "").strip()
    next_action = request.form.get("next_action", "").strip()[:300]
    created_by = request.form.get("created_by", "").strip()[:100]
    reviewer_role = request.form.get("reviewer_role", "").strip()[:80]

    if not referral_reason or not referred_to or not created_by:
        flash("Referral reason, facility/destination, and staff name are required.", "error")
        return redirect(url_for("growth_support.child_workspace", child_id=child_id))

    for label, d_val in (("referral date", referral_date), ("follow-up date", follow_up_date)):
        if d_val:
            try:
                date.fromisoformat(d_val)
            except ValueError:
                flash(f"Please enter a valid {label} (YYYY-MM-DD).", "error")
                return redirect(url_for("growth_support.child_workspace", child_id=child_id))

    def _insert():
        with get_connection() as conn:
            if not conn.execute("SELECT id FROM children WHERE id = ?", (child_id,)).fetchone():
                return False
            latest_rev = conn.execute(
                "SELECT id FROM growth_reviews WHERE child_id = ? ORDER BY id DESC LIMIT 1",
                (child_id,),
            ).fetchone()
            conn.execute(
                """
                INSERT INTO referrals (
                    child_id, growth_review_id, referral_reason, priority_level,
                    rule_code, rule_source, referred_to, facility_type,
                    referral_date, status, follow_up_date, outcome_note,
                    next_action, created_by, reviewer_role, updated_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Open Referral', ?, '', ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                """,
                (
                    child_id,
                    latest_rev["id"] if latest_rev else None,
                    referral_reason,
                    priority_level,
                    rule_code,
                    rule_source,
                    referred_to,
                    facility_type,
                    referral_date,
                    follow_up_date,
                    next_action,
                    created_by,
                    reviewer_role,
                ),
            )
            return True

    if not run_db_with_retry(_insert):
        abort(404)
    flash("Referral & follow-up schedule saved.", "success")
    return redirect(url_for("growth_support.child_workspace", child_id=child_id))


@growth_support_bp.route("/growth-support/referrals/<int:referral_id>/update", methods=["POST"])
def update_referral(referral_id: int):
    status = request.form.get("status", "Pending Review").strip()
    if status not in config.REFERRAL_STATUSES:
        flash("Invalid referral status selected.", "error")
        return redirect(url_for("growth_support.overview"))

    follow_up_date = request.form.get("follow_up_date", "").strip()
    outcome_note = request.form.get("outcome_note", "").strip()[:400]
    next_action = request.form.get("next_action", "").strip()[:300]

    if follow_up_date:
        try:
            date.fromisoformat(follow_up_date)
        except ValueError:
            flash("Invalid follow-up date format.", "error")
            return redirect(url_for("growth_support.overview"))

    def _update():
        with get_connection() as conn:
            row = conn.execute("SELECT child_id FROM referrals WHERE id = ?", (referral_id,)).fetchone()
            if not row:
                return None
            conn.execute(
                """
                UPDATE referrals
                SET status = ?, follow_up_date = ?, outcome_note = ?,
                    next_action = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (status, follow_up_date, outcome_note, next_action, referral_id),
            )
            return int(row["child_id"])

    child_id = run_db_with_retry(_update)
    if child_id is None:
        abort(404)
    flash("Referral follow-up status updated.", "success")
    return redirect(url_for("growth_support.child_workspace", child_id=child_id))


@growth_support_bp.route("/growth-support/child/<int:child_id>/handout")
def caregiver_handout(child_id: int):
    data = run_db_with_retry(lambda: _parse_child_and_records(child_id))
    child, records, food_profile, catalog, safety_rules, play_items, _reviews, referrals = data
    if not child:
        abort(404)

    child_dict = dict(child)
    records_list = [dict(r) for r in records]
    screening = screen_child_growth(child_dict, records_list)
    profile_dict = dict(food_profile) if food_profile else {
        "allergy_status": "unknown",
        "known_allergens": "",
        "dietary_pattern": "unspecified",
        "excluded_foods": "",
        "local_unavailable_foods": "",
        "feeding_or_swallowing_concerns": "no",
        "medical_red_flags": "",
        "clinician_advice_note": "",
    }
    known_allergens_list = [
        a.strip() for a in (profile_dict.get("known_allergens") or "").split(",") if a.strip()
    ]
    latest_rec = records_list[0] if records_list else None
    eff_age_months = resolve_effective_age_months(child_dict, latest_rec)
    food_result = filter_safe_foods(
        age_months=eff_age_months,
        allergy_status=profile_dict.get("allergy_status", "unknown"),
        known_allergens=known_allergens_list,
        dietary_pattern=profile_dict.get("dietary_pattern", "unspecified"),
        excluded_foods=profile_dict.get("excluded_foods", ""),
        local_unavailable_foods=profile_dict.get("local_unavailable_foods", ""),
        feeding_or_swallowing_concerns=profile_dict.get("feeding_or_swallowing_concerns", "no"),
        medical_red_flags=profile_dict.get("medical_red_flags", ""),
        catalog_rows=[dict(c) for c in catalog],
        safety_rules=[dict(s) for s in safety_rules],
    )
    referral_advice = evaluate_referral_recommendation(screening, profile_dict)

    return render_template(
        "growth_support/caregiver_handout.html",
        child=child_dict,
        screening=screening,
        food_profile=profile_dict,
        food_result=food_result,
        referral_advice=referral_advice,
        eff_age_months=eff_age_months,
        open_referrals=[dict(rf) for rf in referrals if rf["status"] != "Completed / Closed"],
        show_floating_chat=False,
    )


@growth_support_bp.route("/growth-support/safe-foods")
def safe_foods_library():
    band = request.args.get("age_band", "12-23").strip()
    if band not in config.SAFE_FOOD_AGE_BAND_LABELS:
        band = "12-23"

    representative_age = {"0-5": 4.0, "6-8": 7.0, "9-11": 10.0, "12-23": 18.0, "24-59": 36.0, "60+": 67.0}[band]
    q = request.args.get("q", "").strip()
    selected_group = request.args.get("group", "").strip()
    diet = request.args.get("diet", "non_vegetarian").strip()
    allergy_status = request.args.get("allergy_status", "none_known").strip()
    exclude_allergens = [
        a for a in request.args.getlist("exclude_allergen") if a in config.STANDARD_ALLERGEN_LABELS
    ]
    if exclude_allergens:
        allergy_status = "has_allergies"

    def _load():
        with get_connection() as conn:
            cat = conn.execute("SELECT * FROM food_catalog ORDER BY food_group, age_min_months, name").fetchall()
            rules = conn.execute("SELECT * FROM food_safety_rules WHERE active = 1 ORDER BY id").fetchall()
            return cat, rules

    cat, rules = run_db_with_retry(_load)
    food_result = filter_safe_foods(
        age_months=representative_age,
        allergy_status=allergy_status,
        known_allergens=exclude_allergens,
        dietary_pattern=diet,
        excluded_foods="",
        local_unavailable_foods="",
        feeding_or_swallowing_concerns="no",
        medical_red_flags="",
        catalog_rows=[dict(c) for c in cat],
        safety_rules=[dict(r) for r in rules],
        search_query=q,
        food_group_filter=selected_group,
    )

    return render_template(
        "growth_support/safe_foods_library.html",
        age_bands=config.SAFE_FOOD_AGE_BANDS,
        selected_band=band,
        diet=diet,
        allergy_status=allergy_status,
        exclude_allergens=exclude_allergens,
        allergen_choices=config.STANDARD_ALLERGENS,
        search=q,
        selected_group=selected_group,
        food_result=food_result,
        show_floating_chat=False,
    )


@growth_support_bp.route("/growth-support/age-guidance")
def age_guidance_page():
    def _load():
        with get_connection() as conn:
            rules = conn.execute("SELECT * FROM food_safety_rules WHERE active = 1 ORDER BY id").fetchall()
            plays = conn.execute("SELECT * FROM play_activities WHERE active = 1 ORDER BY age_min_months, id").fetchall()
            return rules, plays

    rules, plays = run_db_with_retry(_load)
    return render_template(
        "growth_support/age_guidance.html",
        age_guides=[get_age_guidance_summary(k) for k in ("0-5", "6-8", "9-11", "12-23", "24-59", "60+")],
        safety_rules=[dict(r) for r in rules],
        play_activities=[dict(p) for p in plays],
        show_floating_chat=False,
    )

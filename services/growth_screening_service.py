"""Growth screening, longitudinal trend analysis, MUAC eligibility & data quality service.

Strictly separates screening indicators (WAZ, HAZ/LAZ, WHZ/WLZ, age-gated MUAC, oedema)
from clinical diagnosis, never collapses indicators into a single score, and never relies
on a single measurement as a definitive nutritional status verdict.
"""

from datetime import date
from typing import Any

import config
from services.who_standards import calculate_age_at_measurement, compute_who_indicators

SCREENING_STATUSES = (
    "No current screening flag",
    "Needs closer monitoring",
    "Needs health-worker review",
    "Potential severe concern — prompt professional assessment",
    "Incomplete measurement",
    "Invalid measurement",
)


def _classify_waz(waz: float | None, oedema_yes: bool) -> dict[str, Any]:
    if oedema_yes:
        return {"code": "oedema_excluded", "label": "Omitted (oedema present)", "severity": "severe", "detail": "Weight-for-age is withheld when bilateral pitting oedema is present."}
    if waz is None:
        return {"code": "unavailable", "label": "Not calculated", "severity": "incomplete", "detail": "Requires valid DOB, biological sex (Male/Female), weight, and age < 60 months."}
    if waz < -6.0 or waz > 5.0:
        return {"code": "outlier", "label": f"Implausible / re-measure ({waz:+.2f} SD)", "severity": "invalid", "detail": "Falls outside WHO plausible range (-6 to +5 SD). Re-check weighing scale and record."}
    if waz < -3.0:
        return {"code": "severe_underweight", "label": f"Severe low weight-for-age screen ({waz:+.2f} SD < -3)", "severity": "severe", "detail": "Below -3 SD WHO Weight-for-Age; requires prompt health-worker assessment."}
    if waz < -2.0:
        return {"code": "moderate_underweight", "label": f"Moderate low weight-for-age screen ({waz:+.2f} SD, -3 to <-2)", "severity": "review", "detail": "Between -3 and -2 SD WHO Weight-for-Age; needs closer monitoring and review."}
    if waz > 2.0:
        return {"code": "high_waz", "label": f"Above +2 SD ({waz:+.2f} SD — review in context)", "severity": "monitor", "detail": "Above +2 SD WHO Weight-for-Age; assess alongside WLZ/WHZ."}
    return {"code": "within_band", "label": f"No current WAZ flag ({waz:+.2f} SD)", "severity": "ok", "detail": "Within -2 to +2 SD on WHO Weight-for-Age."}


def _classify_haz(haz: float | None) -> dict[str, Any]:
    if haz is None:
        return {"code": "unavailable", "label": "Not calculated", "severity": "incomplete", "detail": "Requires valid DOB, sex (Male/Female), length/height, measurement method, and age < 60 months."}
    if abs(haz) > 6.0:
        return {"code": "outlier", "label": f"Implausible / re-measure ({haz:+.2f} SD)", "severity": "invalid", "detail": "Falls outside WHO plausible range (-6 to +6 SD). Re-measure lying/standing height carefully."}
    if haz < -3.0:
        return {"code": "severe_stunting", "label": f"Severe low length/height-for-age screen ({haz:+.2f} SD < -3)", "severity": "review", "detail": "Below -3 SD WHO Length/Height-for-Age; arrange health-worker/PHC evaluation."}
    if haz < -2.0:
        return {"code": "moderate_stunting", "label": f"Moderate low length/height-for-age screen ({haz:+.2f} SD, -3 to <-2)", "severity": "monitor", "detail": "Between -3 and -2 SD WHO Length/Height-for-Age; needs closer longitudinal monitoring."}
    return {"code": "within_band", "label": f"No current LAZ/HAZ flag ({haz:+.2f} SD)", "severity": "ok", "detail": "Within WHO Length/Height-for-Age expected range (-2 SD or above)."}


def _classify_whz(whz: float | None, oedema_yes: bool) -> dict[str, Any]:
    if oedema_yes:
        return {"code": "oedema_severe", "label": "Severe screening priority (bilateral pitting oedema)", "severity": "severe", "detail": "Oedema automatically triggers urgent health-worker assessment regardless of weight."}
    if whz is None:
        return {"code": "unavailable", "label": "Not calculated", "severity": "incomplete", "detail": "Requires valid weight, length/height, method, sex (Male/Female), and age < 60 months."}
    if abs(whz) > 5.0:
        return {"code": "outlier", "label": f"Implausible / re-measure ({whz:+.2f} SD)", "severity": "invalid", "detail": "Falls outside WHO plausible range (-5 to +5 SD). Re-measure child carefully."}
    if whz < -3.0:
        return {"code": "severe_wasting", "label": f"Severe low weight-for-length/height screen ({whz:+.2f} SD < -3)", "severity": "severe", "detail": "Below -3 SD WHO Weight-for-Length/Height (SAM screening threshold); requires urgent health-worker/NRC triage."}
    if whz < -2.0:
        return {"code": "moderate_wasting", "label": f"Moderate low weight-for-length/height screen ({whz:+.2f} SD, -3 to <-2)", "severity": "review", "detail": "Between -3 and -2 SD WHO Weight-for-Length/Height (MAM screening range); arrange health-worker review."}
    if whz > 3.0:
        return {"code": "above_3sd", "label": f"Weight-for-length/height > +3 SD ({whz:+.2f} SD)", "severity": "review", "detail": "Above +3 SD; arrange health-worker review."}
    if whz > 2.0:
        return {"code": "above_2sd", "label": f"Weight-for-length/height > +2 SD ({whz:+.2f} SD)", "severity": "monitor", "detail": "Above +2 SD; monitor growth trajectory alongside family food variety."}
    return {"code": "within_band", "label": f"No current WLZ/WHZ flag ({whz:+.2f} SD)", "severity": "ok", "detail": "Within -2 to +2 SD on WHO Weight-for-Length/Height."}


def _classify_muac(muac_cm: float | None, age_months: float | None, oedema_yes: bool) -> dict[str, Any]:
    if age_months is None:
        return {"applicable": False, "code": "age_unknown", "label": "MUAC not evaluated (age missing)", "severity": "incomplete", "detail": "Exact age is required to verify 6–59 month MUAC eligibility."}
    if age_months < 6.0 or age_months >= 60.0:
        if muac_cm is not None:
            return {"applicable": False, "code": "outside_age_band", "label": "MUAC not scored (outside 6–59m scope)", "severity": "invalid", "detail": "Under-five MUAC cut-offs (11.5 / 12.5 cm) apply strictly to 6–59 months and must not be used here."}
        return {"applicable": False, "code": "not_applicable_age", "label": "Not applicable outside 6–59 months", "severity": "ok", "detail": "Under-five MUAC screening applies strictly to children aged 6–59 months."}

    if muac_cm is None:
        return {"applicable": True, "code": "not_recorded", "label": "Not recorded", "severity": "ok", "detail": "Optional MUAC tape reading (applicable 6–59 months) not recorded for this visit."}
    if not (config.MUAC_MIN_CM <= float(muac_cm) <= config.MUAC_MAX_CM):
        return {"applicable": True, "code": "invalid_range", "label": f"Invalid MUAC entry ({muac_cm} cm)", "severity": "invalid", "detail": "MUAC reading falls outside plausible range (6–30 cm); re-measure."}
    if oedema_yes or float(muac_cm) < 11.5:
        return {"applicable": True, "code": "sam_muac", "label": f"MUAC < 11.5 cm ({muac_cm:.1f} cm)", "severity": "severe", "detail": "Meets MoHFW 6–59 month SAM screening threshold (< 11.5 cm); urgent health-worker/NRC triage."}
    if float(muac_cm) < 12.5:
        return {"applicable": True, "code": "mam_muac", "label": f"MUAC 11.5–12.4 cm ({muac_cm:.1f} cm)", "severity": "review", "detail": "Meets MoHFW 6–59 month MAM screening band (11.5–<12.5 cm); arrange Anganwadi/health review."}
    return {"applicable": True, "code": "within_band", "label": f"No current MUAC flag ({muac_cm:.1f} cm)", "severity": "ok", "detail": "MUAC >= 12.5 cm (6–59 months)."}


def analyze_longitudinal_trend(child: dict[str, Any], records_chronological: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluate historical trajectory (weight loss, height drop data-error, stagnant weight)."""
    if len(records_chronological) < 2:
        return {
            "has_trend": False,
            "faltering_flag": False,
            "data_inconsistency": False,
            "severity": "ok",
            "reasons": [],
            "summary": "Only one measurement is stored so far. A single measurement never establishes overall nutritional status; record follow-up measurements over time.",
        }

    reasons: list[str] = []
    data_inconsistency = False
    faltering_flag = False
    severity = "ok"

    # Check every consecutive measurement interval so earlier drops or height errors are visible
    for i in range(1, len(records_chronological)):
        p_rec = records_chronological[i - 1]
        c_rec = records_chronological[i]
        try:
            days = (date.fromisoformat(c_rec["measurement_date"]) - date.fromisoformat(p_rec["measurement_date"])).days
        except Exception:
            days = 0
        hd = round(float(c_rec["height"]) - float(p_rec["height"]), 2)
        wd = round(float(c_rec["weight"]) - float(p_rec["weight"]), 2)
        if hd < -0.5:
            data_inconsistency = True
            reasons.append(
                f"Recorded height/length dropped by {abs(hd):.1f} cm between {p_rec['measurement_date']} and {c_rec['measurement_date']} (technique check / re-measurement needed)."
            )
        if days >= 14 and wd <= -0.2:
            faltering_flag = True
            severity = "review"
            reasons.append(
                f"Weight decreased by {abs(wd):.1f} kg over {days} days ({p_rec['measurement_date']} -> {c_rec['measurement_date']}); health-worker review recommended."
            )
        elif days >= 60 and abs(wd) < 0.1 and float(child.get("age", 99)) < 24:
            faltering_flag = True
            if severity != "review":
                severity = "monitor"
            reasons.append(
                f"Flattened weight curve (no weight gain over {days} days under 24 months: {p_rec['measurement_date']} -> {c_rec['measurement_date']}); closer monitoring recommended."
            )

    prev = records_chronological[-2]
    curr = records_chronological[-1]
    try:
        days_apart = (date.fromisoformat(curr["measurement_date"]) - date.fromisoformat(prev["measurement_date"])).days
    except Exception:
        days_apart = 0
    w_delta = round(float(curr["weight"]) - float(prev["weight"]), 2)
    h_delta = round(float(curr["height"]) - float(prev["height"]), 2)

    summary = (
        " ".join(reasons)
        if reasons
        else f"Comparing {prev['measurement_date']} to {curr['measurement_date']} ({days_apart} days): weight change {w_delta:+.1f} kg, length/height change {h_delta:+.1f} cm."
    )
    return {
        "has_trend": True,
        "faltering_flag": faltering_flag,
        "data_inconsistency": data_inconsistency,
        "severity": severity,
        "reasons": reasons,
        "summary": summary,
        "days_apart": days_apart,
        "weight_delta_kg": w_delta,
        "height_delta_cm": h_delta,
    }


def screen_child_growth(
    child: dict[str, Any],
    records: list[dict[str, Any]],
    standards_dir=None,
) -> dict[str, Any]:
    """Produce complete separate screening indicators, longitudinal trend & neutral status for a child."""
    # Sort chronologically oldest -> newest
    ordered = sorted(records, key=lambda r: (str(r["measurement_date"]), int(r["id"])))
    profile_age_m = int(child["age"]) if child.get("age") is not None else None
    dob_str = (child.get("date_of_birth") or "").strip()

    if not ordered:
        return {
            "screening_status": "Incomplete measurement",
            "overall_severity": "incomplete",
            "has_measurements": False,
            "outside_under5_scope": bool(profile_age_m is not None and profile_age_m >= 60),
            "reference_version": config.GROWTH_REFERENCE_VERSION,
            "who_result": None,
            "waz_screen": _classify_waz(None, False),
            "haz_screen": _classify_haz(None),
            "whz_screen": _classify_whz(None, False),
            "muac_screen": _classify_muac(None, profile_age_m, False),
            "trend": analyze_longitudinal_trend(child, []),
            "triggers": ["No height/weight measurement recorded yet."],
            "quality_warnings": [],
            "record_series": [],
            "latest_record": None,
            "clinical_release_notice": (
                "Educational Screening Prototype: awaiting formal review by a qualified Indian "
                "paediatrician / ICDS nutrition reviewer before clinical or field use."
            ),
        }

    # Evaluate every record in series so charts can plot WAZ / HAZ / WHZ history too
    record_series: list[dict[str, Any]] = []
    for rec in ordered:
        who = compute_who_indicators(
            sex=child.get("gender"),
            dob_str=dob_str,
            measurement_date_str=rec.get("measurement_date"),
            weight_kg=rec.get("weight"),
            lenhei_cm=rec.get("height"),
            measure_method=rec.get("measure_method"),
            oedema_status=rec.get("oedema_status", "no"),
            known_profile_age_months=profile_age_m,
            standards_dir=standards_dir,
        )
        record_series.append({
            "id": rec["id"],
            "date": rec["measurement_date"],
            "height": float(rec["height"]),
            "weight": float(rec["weight"]),
            "method": rec.get("measure_method") or "",
            "muac_cm": rec.get("muac_cm"),
            "oedema_status": rec.get("oedema_status") or "unknown",
            "recorded_by": rec.get("recorded_by") or "",
            "recorder_role": rec.get("recorder_role") or "",
            "notes": rec.get("measurement_notes") or "",
            "who": who,
        })

    latest_item = record_series[-1]
    latest_who = latest_item["who"]
    oedema_yes = (latest_item["oedema_status"] or "").lower() == "yes"
    age_for_muac = latest_who.get("age_months") if latest_who.get("age_months") is not None else None
    muac_screen = _classify_muac(latest_item["muac_cm"], age_for_muac, oedema_yes)

    if latest_who["status"] == "outside_under5_scope":
        waz_screen = {"code": "outside_scope", "label": "Not applicable (>= 60 months)", "severity": "ok", "detail": latest_who["reason"]}
        haz_screen = {"code": "outside_scope", "label": "Not applicable (>= 60 months)", "severity": "ok", "detail": latest_who["reason"]}
        whz_screen = {"code": "outside_scope", "label": "Not applicable (>= 60 months)", "severity": "ok", "detail": latest_who["reason"]}
    else:
        waz_screen = _classify_waz(latest_who.get("waz"), oedema_yes)
        haz_screen = _classify_haz(latest_who.get("haz"))
        whz_screen = _classify_whz(latest_who.get("whz"), oedema_yes)

    trend = analyze_longitudinal_trend(child, ordered)

    triggers: list[str] = []
    quality_warnings: list[str] = list(latest_who.get("quality_warnings", []))
    if latest_who.get("reason") and latest_who["reason"] not in quality_warnings:
        quality_warnings.append(latest_who["reason"])
    for r in trend["reasons"]:
        if r not in triggers:
            triggers.append(r)

    severities = [
        waz_screen["severity"],
        haz_screen["severity"],
        whz_screen["severity"],
        muac_screen["severity"],
        trend["severity"],
    ]

    for block in (whz_screen, muac_screen, waz_screen, haz_screen):
        if block["severity"] in {"severe", "review", "monitor", "invalid", "incomplete"}:
            triggers.append(block["detail"])

    if "invalid" in severities or latest_who["status"] in {"invalid_input", "implausible_flagged"} or trend["data_inconsistency"]:
        status_label = "Invalid measurement"
        overall_sev = "invalid"
    elif oedema_yes or "severe" in severities:
        status_label = "Potential severe concern — prompt professional assessment"
        overall_sev = "severe"
    elif "review" in severities or trend["faltering_flag"]:
        status_label = "Needs health-worker review"
        overall_sev = "review"
    elif latest_who["status"] in {"incomplete_input", "partial", "reference_unavailable"}:
        status_label = "Incomplete measurement"
        overall_sev = "incomplete"
    elif "monitor" in severities:
        status_label = "Needs closer monitoring"
        overall_sev = "monitor"
    else:
        status_label = "No current screening flag"
        overall_sev = "ok"
        if latest_who["status"] == "outside_under5_scope":
            triggers.append(
                "Child is 60 months or older; WHO 0–59 month standards and MUAC thresholds were not applied. Arrange an age-appropriate school/5–19 year check with trained staff if there are growth concerns."
            )
        elif not trend["has_trend"]:
            triggers.append("Current indicators are within -2 to +2 SD based on this single visit. Continue routine periodic tracking.")

    return {
        "screening_status": status_label,
        "overall_severity": overall_sev,
        "has_measurements": True,
        "outside_under5_scope": latest_who["status"] == "outside_under5_scope",
        "reference_available": latest_who["status"] != "reference_unavailable",
        "reference_version": config.GROWTH_REFERENCE_VERSION,
        "who_result": latest_who,
        "waz_screen": waz_screen,
        "haz_screen": haz_screen,
        "whz_screen": whz_screen,
        "muac_screen": muac_screen,
        "trend": trend,
        "triggers": list(dict.fromkeys(triggers)),
        "quality_warnings": list(dict.fromkeys(quality_warnings)),
        "record_series": record_series,
        "latest_record": latest_item,
        "oedema_yes": oedema_yes,
        "clinical_release_notice": (
            "Educational Screening Prototype: indicators are automated screening signals, NOT medical diagnoses. "
            "Requires review by a qualified Indian paediatrician / ICDS nutrition professional before clinical or field use."
        ),
    }

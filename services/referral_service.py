"""Verified Indian National Referral Rules & Review/Follow-up workflow service.

Follows MoHFW / NHM Facility-Based Management of SAM & ICDS / MCP Growth Faltering
screening referral logic. If the verified referral rule metadata is missing or invalid,
fails safe cleanly to 'Manual health-worker review required'.
"""

from datetime import date, timedelta
from typing import Any

import config

VERIFIED_NATIONAL_REFERRAL_RULES: dict[str, dict[str, str]] = {
    "IN-SAM-OEDEMA": {
        "rule_code": "IN-SAM-OEDEMA",
        "priority": "Urgent Medical Assessment",
        "destination": "Nutrition Rehabilitation Centre (NRC) / PHC / CHC Medical Officer",
        "source": "MoHFW Facility-Based Management of Children with SAM Guidelines (NHM India)",
        "reason": "Bilateral pitting oedema recorded by trained staff (urgent SAM screening criterion).",
        "next_action": "Arrange immediate medical triage and facility referral; do not rely on a food list alone.",
        "default_followup_days": "2",
    },
    "IN-SAM-WHZ-MUAC": {
        "rule_code": "IN-SAM-WHZ-MUAC",
        "priority": "Urgent / Prompt Health-Worker Triage",
        "destination": "ASHA / ANM -> PHC Medical Officer / Nutrition Rehabilitation Centre (NRC)",
        "source": "MoHFW Operational Guidelines on Facility-Based Management of SAM (6-59m)",
        "reason": "Weight-for-Length/Height < -3 SD and/or 6–59 month MUAC < 11.5 cm.",
        "next_action": "Conduct trained appetite test and medical complications check; refer promptly to NRC/PHC if complications or poor appetite.",
        "default_followup_days": "3",
    },
    "IN-FEEDING-MEDICAL": {
        "rule_code": "IN-FEEDING-MEDICAL",
        "priority": "Prompt Clinical Assessment",
        "destination": "ANM / Paediatrician / PHC Medical Officer",
        "source": "NHM HBYC & WHO IYCF Guidance",
        "reason": "Caregiver or worker noted swallowing difficulty, persistent illness, oedema, or feeding concern under 6 months.",
        "next_action": "Route directly to clinician / paediatric assessment before any complementary-food counselling.",
        "default_followup_days": "3",
    },
    "IN-SEV-WAZ-HAZ": {
        "rule_code": "IN-SEV-WAZ-HAZ",
        "priority": "High Priority Health-Worker Review",
        "destination": "AWW + ANM / RBSK Mobile Health Team / PHC Medical Officer",
        "source": "ICDS / POSHAN / RBSK Under-5 Screening Guidance",
        "reason": "WHO WAZ < -3 SD or LAZ/HAZ < -3 SD indicator flagged.",
        "next_action": "Arrange clinical review to assess feeding history, underlying illness, or chronic growth drivers.",
        "default_followup_days": "7",
    },
    "IN-MAM-REVIEW": {
        "rule_code": "IN-MAM-REVIEW",
        "priority": "Health-Worker Review & Counselling",
        "destination": "Anganwadi Centre (AWC) / VHSND Checkup",
        "source": "ICDS Supplementary Nutrition & NHM HBYC Guidance",
        "reason": "Moderate low indicator (-3 to <-2 SD WAZ/HAZ/WHZ or 6–59m MUAC 11.5–12.4 cm).",
        "next_action": "Schedule Anganwadi worker review, home-visit follow-up, and VHSND clinical check.",
        "default_followup_days": "14",
    },
    "IN-FALTERING": {
        "rule_code": "IN-FALTERING",
        "priority": "Closer Monitoring & Follow-Up",
        "destination": "AWW / ASHA Home Visit (PHC Review if persistent over 2+ months)",
        "source": "ICDS / MCP Road-to-Health Growth Curve Guidance",
        "reason": "Consecutive measurements show weight drop or flat curve on longitudinal history.",
        "next_action": "Repeat weight measurement on scheduled follow-up date and inspect feeding/illness history.",
        "default_followup_days": "14",
    },
    "IN-DATA-REMEASURE": {
        "rule_code": "IN-DATA-REMEASURE",
        "priority": "Re-Measurement Verification",
        "destination": "Anganwadi Centre / Trained Worker Verification",
        "source": "WHO Anthropometry Data-Quality Protocol",
        "reason": "Missing DOB/sex/method, negative height change, or biological outlier z-score flagged.",
        "next_action": "Verify date of birth and repeat measurement using proper lying/standing technique.",
        "default_followup_days": "7",
    },
}


def evaluate_referral_recommendation(
    screening: dict[str, Any],
    food_profile: dict[str, Any] | None = None,
    rule_version: str | None = None,
) -> dict[str, Any]:
    """Deterministically map verified screening signals & medical flags to Indian referral rules."""
    version_str = (rule_version if rule_version is not None else config.REFERRAL_RULE_VERSION or "").strip()
    if not version_str or not VERIFIED_NATIONAL_REFERRAL_RULES:
        return {
            "fail_safe": True,
            "referral_recommended": True,
            "rule_code": "MANUAL-FAILSAFE",
            "priority": "Manual health-worker review required",
            "destination": "Qualified Health Worker / PHC",
            "source": "Fail-safe default (verified rule source/version missing)",
            "reason": "Verified national referral rule version is unavailable; manual health-worker review required.",
            "next_action": "Have an Anganwadi supervisor or health worker review child records manually.",
            "suggested_followup_date": (date.today() + timedelta(days=7)).isoformat(),
        }

    # Medical / swallowing concerns override everything cleanly
    has_medical_need = False
    if food_profile:
        flags = [f.strip() for f in (food_profile.get("medical_red_flags") or "").split(",") if f.strip() and f.strip() != "none"]
        has_medical_need = (food_profile.get("feeding_or_swallowing_concerns") == "yes") or len(flags) > 0

    oedema_yes = bool(screening.get("oedema_yes"))
    whz_sev = screening.get("whz_screen", {}).get("severity")
    muac_sev = screening.get("muac_screen", {}).get("severity")
    waz_sev = screening.get("waz_screen", {}).get("severity")
    haz_sev = screening.get("haz_screen", {}).get("severity")
    trend_falter = bool(screening.get("trend", {}).get("faltering_flag"))
    status = screening.get("screening_status", "")

    rule_key: str | None = None
    referral_needed = False

    if oedema_yes:
        rule_key = "IN-SAM-OEDEMA"
        referral_needed = True
    elif whz_sev == "severe" or muac_sev == "severe":
        rule_key = "IN-SAM-WHZ-MUAC"
        referral_needed = True
    elif has_medical_need:
        rule_key = "IN-FEEDING-MEDICAL"
        referral_needed = True
    elif waz_sev == "severe" or haz_sev == "severe":
        rule_key = "IN-SEV-WAZ-HAZ"
        referral_needed = True
    elif status == "Invalid measurement":
        rule_key = "IN-DATA-REMEASURE"
        referral_needed = False
    elif whz_sev == "review" or muac_sev == "review" or waz_sev == "review" or haz_sev == "review":
        rule_key = "IN-MAM-REVIEW"
        referral_needed = True
    elif trend_falter:
        rule_key = "IN-FALTERING"
        referral_needed = False

    if not rule_key:
        if status == "Incomplete measurement":
            return {
                "fail_safe": False,
                "referral_recommended": False,
                "rule_code": "IN-INCOMPLETE",
                "priority": "Complete Profile / Measurement Data",
                "destination": "Anganwadi Centre Record Update",
                "source": version_str,
                "reason": "Essential details (DOB, measurement method, or recent readings) are incomplete.",
                "next_action": "Confirm Date of Birth, sex, and lying/standing measurement method cleanly.",
                "suggested_followup_date": (date.today() + timedelta(days=14)).isoformat(),
            }
        return {
            "fail_safe": False,
            "referral_recommended": False,
            "rule_code": "NONE",
            "priority": "Routine Follow-Up",
            "destination": "Routine Scheduled Growth Monitoring",
            "source": version_str,
            "reason": "No current screening referral criterion triggered.",
            "next_action": "Continue routine monthly/periodic tracking and age-appropriate food education.",
            "suggested_followup_date": (date.today() + timedelta(days=30)).isoformat(),
        }

    rule = VERIFIED_NATIONAL_REFERRAL_RULES[rule_key]
    days = int(rule["default_followup_days"])
    return {
        "fail_safe": False,
        "referral_recommended": referral_needed or status in {"Potential severe concern — prompt professional assessment", "Needs health-worker review"},
        "rule_code": rule["rule_code"],
        "priority": rule["priority"],
        "destination": rule["destination"],
        "source": f"{rule['source']} ({version_str})",
        "reason": rule["reason"],
        "next_action": rule["next_action"],
        "suggested_followup_date": (date.today() + timedelta(days=days)).isoformat(),
    }


def summarize_dashboard_queue(
    children_rows: list[dict[str, Any]],
    records_by_child: dict[int, list[dict[str, Any]]],
    open_referrals_rows: list[dict[str, Any]],
    reviews_by_child: dict[int, dict[str, Any]],
    screen_fn,
) -> dict[str, Any]:
    """Compute central Growth Support dashboard KPIs and triage table rows."""
    today_iso = date.today().isoformat()
    counts = {
        "total_children": len(children_rows),
        "needing_review": 0,
        "incomplete_or_invalid": 0,
        "overdue_followups": 0,
        "open_referrals": 0,
    }

    open_ref_by_child: dict[int, list[dict[str, Any]]] = {}
    for ref in open_referrals_rows:
        st = (ref["status"] or "").strip()
        if st != "Completed / Closed":
            counts["open_referrals"] += 1
            fdate = (ref["follow_up_date"] or "").strip()
            if fdate and fdate < today_iso:
                counts["overdue_followups"] += 1
            open_ref_by_child.setdefault(int(ref["child_id"]), []).append(ref)

    triage_rows: list[dict[str, Any]] = []
    for child in children_rows:
        cid = int(child["id"])
        recs = records_by_child.get(cid, [])
        screen = screen_fn(dict(child), [dict(r) for r in recs])
        st = screen["screening_status"]
        if st in {"Potential severe concern — prompt professional assessment", "Needs health-worker review", "Needs closer monitoring"}:
            counts["needing_review"] += 1
        elif st in {"Incomplete measurement", "Invalid measurement"}:
            counts["incomplete_or_invalid"] += 1

        c_refs = open_ref_by_child.get(cid, [])
        has_overdue = any((r.get("follow_up_date") or "").strip() and (r["follow_up_date"] < today_iso) for r in c_refs)
        triage_rows.append({
            "child": child,
            "screening": screen,
            "latest_review": reviews_by_child.get(cid),
            "open_referrals": c_refs,
            "has_overdue": has_overdue,
        })

    # Prioritize children needing severe/urgent review, then overdue, then incomplete
    priority_rank = {
        "Potential severe concern — prompt professional assessment": 1,
        "Needs health-worker review": 2,
        "Invalid measurement": 3,
        "Incomplete measurement": 4,
        "Needs closer monitoring": 5,
        "No current screening flag": 6,
    }
    triage_rows.sort(
        key=lambda row: (
            priority_rank.get(row["screening"]["screening_status"], 9),
            0 if row["has_overdue"] else 1,
            int(row["child"]["id"]),
        )
    )

    return {"counts": counts, "triage_rows": triage_rows, "today_iso": today_iso}

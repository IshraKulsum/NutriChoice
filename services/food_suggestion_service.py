"""Deterministic Safe Food Recommendation & Age-Based Nutrition Guidance service.

Strictly enforces PDF rules:
- Never asks AI to invent foods; filters only active, reviewed catalogue records.
- Never accepts growth z-scores to prescribe foods or claim foods cure malnutrition.
- Withholds ALL complementary foods/snacks/recipes under 6 months (exclusive breastfeeding).
- Strictly excludes honey under 12 months and excludes choking hazards/sugary/tonic items.
- Distinguishes Unknown allergy status from No Known Allergies (shows caution, never guesses).
- Routes swallowing/medical red flags directly to health-worker/clinical care.
"""

from typing import Any

import config
from services.who_standards import calculate_age_at_measurement

DEFAULT_RECOMMENDATION_DISCLAIMER = (
    "General food ideas — not a treatment plan. Curated examples adapt everyday home foods to age and preferences; "
    "they do not replace health-worker assessment or prescribed clinical care."
)

CHOKING_FORBIDDEN_KEYWORDS = (
    "whole nut",
    "whole grape",
    "popcorn",
    "hard sweet",
    "raw carrot chunk",
    "raw apple chunk",
)


def age_band_for_months(age_months: float | None) -> tuple[str, str]:
    """Map numeric age in months into one explicit PDF guidance band."""
    if age_months is None:
        return "unknown", "Age unknown"
    if age_months < 6:
        return "0-5", config.SAFE_FOOD_AGE_BAND_LABELS["0-5"]
    if age_months < 9:
        return "6-8", config.SAFE_FOOD_AGE_BAND_LABELS["6-8"]
    if age_months < 12:
        return "9-11", config.SAFE_FOOD_AGE_BAND_LABELS["9-11"]
    if age_months < 24:
        return "12-23", config.SAFE_FOOD_AGE_BAND_LABELS["12-23"]
    if age_months < 60:
        return "24-59", config.SAFE_FOOD_AGE_BAND_LABELS["24-59"]
    return "60+", config.SAFE_FOOD_AGE_BAND_LABELS["60+"]


def get_age_guidance_summary(band_key: str) -> dict[str, Any]:
    """Structured age-band feeding and hygiene education blocks aligned with WHO (2023) & NHM IYCF."""
    guides = {
        "0-5": {
            "band_key": "0-5",
            "title": "Birth to 5 months — Exclusive Breastfeeding Window",
            "what_to_do": "Exclusive breastfeeding (or appropriate clinical infant feed where medically guided) meets nutritional and hydration needs for the first 6 months.",
            "texture": "Breastmilk only — no complementary solids, extra drinking water, honey, animal milk, juices, or cereal porridges.",
            "safety": "Consult an ASHA, ANM, Anganwadi worker, or doctor promptly for any latching pain, milk supply worry, or slow growth concern.",
        },
        "6-8": {
            "band_key": "6-8",
            "title": "6–8 months — Starting Soft Mashed Complementary Foods",
            "what_to_do": "Continue breastfeeding alongside 2–3 daily small meals of soft, mashed, thick home foods (never watery broth) across grains, pulses, cooked veggies/fruits.",
            "texture": "Smoothly mashed, thick-pureed consistency that stays gently on a spoon; supervised upright spoon-feeding.",
            "safety": "No honey under 12 months. No whole nuts, hard chunks, sugary drinks, tea/coffee, or added salt.",
        },
        "9-11": {
            "band_key": "9-11",
            "title": "9–11 months — Thicker Textures & Soft Finger-Food Exploration",
            "what_to_do": "Offer 3–4 thicker, finely chopped or mashed family-food meals plus 1–2 small nutritious snacks alongside continued breastmilk.",
            "texture": "Thicker/lumpier mashed meals plus very soft, pea-sized or finger-strip pieces that squish easily between thumb and finger.",
            "safety": "Stay seated beside child every bite; skip honey under 12 months, whole nuts, firm chickpeas/grapes, or fish bones.",
        },
        "12-23": {
            "band_key": "12-23",
            "title": "12–23 months — Varied Family Foods & Continued Breastfeeding",
            "what_to_do": "Include balanced family-pot foods (grains, dals, veggies, seasonal fruit, curd/egg if tolerated) adapted slightly soft alongside healthy snacks.",
            "texture": "Chopped or lightly mashed family foods; avoid hard/slippery round snacks.",
            "safety": "Keep serving fresh hygienically prepared food with safe drinking water in an open cup; encourage patiently without force-feeding.",
        },
        "24-59": {
            "band_key": "24-59",
            "title": "24–59 months (2–5 years) — Everyday Family Variety & Healthy Habits",
            "what_to_do": "Offer balanced family meals combining cereals/millets, pulses, seasonal vegetables/fruits, dairy or non-veg where eaten, and clean water.",
            "texture": "Regular family textures with rounded grapes/nuts/fish-bones still handled safely.",
            "safety": "Build handwashing routines before meals, protect food from flies, and avoid sugary sodas, tea/coffee, salty snacks, or tonics.",
        },
        "60+": {
            "band_key": "60+",
            "title": "60 months & above — General Healthy Family Food Literacy",
            "what_to_do": "Focus on colourful balanced family plates, hydration with safe water, local seasonal produce, and active daily play.",
            "texture": "Regular age-appropriate family food textures (WHO under-five feeding & screening rules do not apply).",
            "safety": "Use general food variety education only; consult qualified health staff if specific growth or medical concerns arise.",
        },
    }
    return guides.get(
        band_key,
        {
            "band_key": "unknown",
            "title": "Age Verification Needed",
            "what_to_do": "Verify exact child age in months before viewing age-specific texture guidance.",
            "texture": "Age-specific texture rules withheld until child age is verified.",
            "safety": "Never offer solids to infants under 6 months.",
        },
    )


def filter_safe_foods(
    *,
    age_months: float | None,
    allergy_status: str,
    known_allergens: list[str],
    dietary_pattern: str,
    excluded_foods: str,
    local_unavailable_foods: str,
    feeding_or_swallowing_concerns: str,
    medical_red_flags: str,
    catalog_rows: list[dict[str, Any]],
    safety_rules: list[dict[str, Any]] | None = None,
    search_query: str = "",
    food_group_filter: str = "",
) -> dict[str, Any]:
    """Deterministically filter reviewed catalogue foods without AI or z-score logic."""
    band_key, band_label = age_band_for_months(age_months)
    age_guide = get_age_guidance_summary(band_key)

    norm_allergy_status = (allergy_status or "unknown").strip().lower()
    if norm_allergy_status not in {"unknown", "none_known", "has_allergies"}:
        norm_allergy_status = "unknown"

    norm_diet = (dietary_pattern or "unspecified").strip().lower()
    if norm_diet not in {"vegetarian", "eggetarian", "non_vegetarian", "unspecified"}:
        norm_diet = "unspecified"

    clean_allergens = {a.strip().lower() for a in known_allergens if a and a.strip()}
    custom_exclusions = [e.strip().lower() for e in (excluded_foods or "").split(",") if e.strip()]
    unavailable_tokens = [u.strip().lower() for u in (local_unavailable_foods or "").split(",") if u.strip()]
    red_flags_list = [f.strip().lower() for f in (medical_red_flags or "").split(",") if f.strip() and f.strip().lower() != "none"]

    # Hard check 1: Swallowing / medical red flags immediately halt personalised suggestions
    has_medical_need = (feeding_or_swallowing_concerns or "").strip().lower() == "yes" or len(red_flags_list) > 0
    if has_medical_need:
        return {
            "mode": "medical_review_required",
            "age_band_key": band_key,
            "age_band_label": band_label,
            "age_guide": age_guide,
            "allergy_status": norm_allergy_status,
            "eligible_foods": [],
            "excluded_foods": [],
            "cautions": [
                "Feeding/swallowing concerns or medical red flags were reported. Personalised food suggestions are withheld.",
                "Arrange assessment with a qualified healthcare professional or local health worker before changing feeding practices.",
            ],
            "safety_rules": safety_rules or [],
            "disclaimer": DEFAULT_RECOMMENDATION_DISCLAIMER,
            "applied_filters_summary": f"medical_review_required | band={band_key}",
        }

    # Hard check 2: Missing child age -> withhold personalised suggestions safely
    if age_months is None:
        return {
            "mode": "age_missing_caution",
            "age_band_key": band_key,
            "age_band_label": band_label,
            "age_guide": age_guide,
            "allergy_status": norm_allergy_status,
            "eligible_foods": [],
            "excluded_foods": [],
            "cautions": [
                "Child age is missing. Age-specific food and texture guidance cannot be inferred safely without verifying age in months.",
            ],
            "safety_rules": safety_rules or [],
            "disclaimer": DEFAULT_RECOMMENDATION_DISCLAIMER,
            "applied_filters_summary": "age_missing",
        }

    # Hard check 3: Infants under 6 months -> ZERO complementary foods, recipes, or snacks
    if age_months < 6.0:
        return {
            "mode": "exclusive_breastfeeding_only",
            "age_band_key": band_key,
            "age_band_label": band_label,
            "age_guide": age_guide,
            "allergy_status": norm_allergy_status,
            "eligible_foods": [],
            "excluded_foods": [
                {"name": item["name"], "reason": "Withheld under 6 months (exclusive breastfeeding window)."}
                for item in catalog_rows
                if item.get("active")
            ],
            "cautions": [
                "Under 6 months: complementary solids, water, honey, and recipes are strictly hidden per WHO and Indian IYCF exclusive-breastfeeding guidance.",
                "If a caregiver has concerns about feeding or growth under 6 months, arrange prompt support from an ASHA, ANM, Anganwadi worker, or doctor.",
            ],
            "safety_rules": [
                r for r in (safety_rules or []) if r["age_min_months"] <= 5 <= r["age_max_months"]
            ],
            "disclaimer": DEFAULT_RECOMMENDATION_DISCLAIMER,
            "applied_filters_summary": f"exclusive_bf_under_6m | age={age_months:.1f}",
        }

    cautions: list[str] = []
    if norm_allergy_status == "unknown":
        cautions.append(
            "Allergy status is Unknown: NutriCare does not treat unknown status as 'no allergies'. "
            "Common allergen items carry an extra confirmation caution — verify known allergies with the caregiver before serving."
        )
    if norm_diet == "unspecified":
        cautions.append(
            "Family dietary preference is not yet specified; check vegetarian/eggetarian/non-vegetarian preferences with the caregiver."
        )

    effective_age = int(min(60, max(6, round(age_months))))
    eligible: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    q_low = (search_query or "").strip().lower()
    grp_filter = (food_group_filter or "").strip()

    for item in catalog_rows:
        # Must be active & reviewed
        if not int(item.get("active", 0)) or not (item.get("reviewed_by") or "").strip():
            excluded.append({"name": item["name"], "reason": "Unreviewed or inactive catalogue draft."})
            continue

        item_tags_low = (item.get("allergen_tags") or "").lower()
        item_allergens = {t.strip() for t in item_tags_low.split(",") if t.strip()}
        item_text_blob = " ".join([
            item.get("name", ""),
            item.get("local_names", ""),
            item.get("food_group", ""),
            item.get("preparation", ""),
            item.get("local_availability_tags", ""),
        ]).lower()

        # Hard exclusion: explicit honey under 12m or hazardous whole-choking phrase
        if age_months < 12.0 and "honey" in item_text_blob:
            excluded.append({"name": item["name"], "reason": "Honey is excluded under 12 months."})
            continue
        if any(bad in (item.get("name", "") + " " + item.get("preparation", "")).lower() for bad in CHOKING_FORBIDDEN_KEYWORDS):
            excluded.append({"name": item["name"], "reason": "Excluded by child choking-safety filter."})
            continue

        # Hard exclusion: Age suitability window (Note: 60+ uses family food examples <=60)
        if not (int(item["age_min_months"]) <= effective_age <= int(item["age_max_months"])):
            excluded.append({
                "name": item["name"],
                "reason": f"Outside child's age suitability ({item['age_min_months']}–{item['age_max_months']} months).",
            })
            continue

        # Hard exclusion: Known allergens
        matched_allergens = clean_allergens & item_allergens
        if matched_allergens:
            excluded.append({
                "name": item["name"],
                "reason": f"Excluded due to known allergy: {', '.join(sorted(matched_allergens))}.",
            })
            continue

        # Hard exclusion: Dietary pattern
        veg_flag = (item.get("vegetarian_flag") or "vegetarian").strip().lower()
        if norm_diet == "vegetarian" and veg_flag in {"eggetarian", "non_vegetarian"}:
            excluded.append({"name": item["name"], "reason": f"Excluded by Vegetarian preference ({veg_flag})."})
            continue
        if norm_diet == "eggetarian" and veg_flag == "non_vegetarian":
            excluded.append({"name": item["name"], "reason": "Excluded by Eggetarian preference (meat/fish)."})
            continue

        # Hard exclusion: Custom caregiver-excluded foods
        hit_custom = [ex for ex in custom_exclusions if ex in item_text_blob]
        if hit_custom:
            excluded.append({
                "name": item["name"],
                "reason": f"Excluded by family restriction ({', '.join(hit_custom)}).",
            })
            continue

        # Local availability exclusion (mark unavailable locally and surface affordable alternative!)
        hit_unavail = [u for u in unavailable_tokens if u in item["name"].lower() or u in (item.get("local_availability_tags") or "").lower()]
        if hit_unavail:
            excluded.append({
                "name": item["name"],
                "reason": f"Marked locally unavailable ({', '.join(hit_unavail)}); consider alternative: {item.get('affordable_alternatives') or 'other reviewed local staple'}.",
            })
            continue

        # Optional UI search/group filter (not a hard safety exclusion)
        if grp_filter and item.get("food_group") != grp_filter:
            continue
        if q_low and q_low not in item_text_blob:
            continue

        enriched = dict(item)
        enriched["allergen_list"] = sorted(item_allergens)
        enriched["needs_allergy_confirmation"] = norm_allergy_status == "unknown" and len(item_allergens) > 0
        eligible.append(enriched)

    relevant_rules = [
        r for r in (safety_rules or [])
        if int(r["age_min_months"]) <= effective_age <= int(r["age_max_months"])
    ]

    return {
        "mode": "general_food_education" if age_months < 60.0 else "older_child_general_education",
        "age_band_key": band_key,
        "age_band_label": band_label,
        "age_guide": age_guide,
        "allergy_status": norm_allergy_status,
        "eligible_foods": eligible,
        "excluded_foods": excluded,
        "cautions": cautions,
        "safety_rules": relevant_rules,
        "disclaimer": DEFAULT_RECOMMENDATION_DISCLAIMER,
        "applied_filters_summary": (
            f"band={band_key} | allergy={norm_allergy_status} ({','.join(sorted(clean_allergens)) or 'none'}) | "
            f"diet={norm_diet} | excluded_custom={len(custom_exclusions)} | unavail={len(unavailable_tokens)}"
        ),
    }


def resolve_effective_age_months(child: dict[str, Any], latest_record: dict[str, Any] | None = None) -> float | None:
    """Use exact DOB + measurement date if available; otherwise fallback to explicit profile age."""
    dob = (child.get("date_of_birth") or "").strip()
    if dob and latest_record and latest_record.get("measurement_date"):
        info = calculate_age_at_measurement(dob, latest_record["measurement_date"])
        if info["valid"] and info["age_months"] is not None:
            return float(info["age_months"])
    if dob:
        from datetime import date
        info = calculate_age_at_measurement(dob, date.today().isoformat())
        if info["valid"] and info["age_months"] is not None:
            return float(info["age_months"])
    raw_age = child.get("age")
    if raw_age is not None and str(raw_age).strip() != "":
        try:
            return float(int(raw_age))
        except ValueError:
            return None
    return None

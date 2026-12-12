"""Validated WHO Child Growth Standards (0-60 months) calculation service.

Implements the official World Health Organization Child Growth Standards LMS and
restricted-tail LMS calculations (WHO 2006 Technical Report / Chap 7) using verified
LMS reference tables stored under data/who_standards/ and checked by SHA-256 manifest.

This module strictly refuses to compute under-five z-scores when:
- reference files or checksums are missing/invalid,
- essential inputs (DOB, sex Male/Female, measurement date, method) are missing,
- child age at measurement is < 0 days or >= 60.0 months (e.g. 60+ months), or
- weight-based indicators involve bilateral pitting oedema.
"""

from datetime import date
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
from typing import Any

import config

DAYS_PER_MONTH = 30.4375


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


def _calendar_completed_months(dob: date, mdate: date) -> int:
    months = (mdate.year - dob.year) * 12 + (mdate.month - dob.month)
    if mdate.day < dob.day:
        months -= 1
    return months


def calculate_age_at_measurement(dob_str: str | None, measurement_date_str: str | None) -> dict[str, Any]:
    """Return exact days, WHO months (days/30.4375), and completed calendar months."""
    dob = _parse_iso_date(dob_str)
    mdate = _parse_iso_date(measurement_date_str)
    if dob is None or mdate is None:
        return {"valid": False, "missing": True, "age_days": None, "age_months": None, "completed_months": None, "error": "Missing or invalid date of birth or measurement date."}
    if mdate < dob:
        return {"valid": False, "missing": False, "age_days": None, "age_months": None, "completed_months": None, "error": "Measurement date cannot be earlier than date of birth."}
    age_days = (mdate - dob).days
    age_months = age_days / DAYS_PER_MONTH
    completed_months = _calendar_completed_months(dob, mdate)
    return {
        "valid": True,
        "missing": False,
        "age_days": age_days,
        "age_months": age_months,
        "completed_months": completed_months,
        "error": "",
    }


def standardize_sex(sex: str | None) -> int | None:
    """Map biological sex required by WHO 2006 LMS tables: 1=Male, 2=Female, None=unsupported."""
    cleaned = (sex or "").strip().lower()
    if cleaned in {"1", "m", "male"}:
        return 1
    if cleaned in {"2", "f", "female"}:
        return 2
    return None


@lru_cache(maxsize=4)
def _load_verified_standards(standards_dir_str: str) -> dict[str, Any]:
    """Load and SHA-256 verify the WHO LMS reference tables from disk."""
    sdir = Path(standards_dir_str)
    manifest_path = sdir / "manifest.json"
    if not sdir.exists() or not manifest_path.exists():
        return {"ok": False, "reason": "WHO growth reference directory or manifest.json is missing."}

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        files_meta = manifest.get("files", {})
        required = ("weianthro.txt", "lenanthro.txt", "wflanthro.txt", "wfhanthro.txt")
        for fname in required:
            fpath = sdir / fname
            if fname not in files_meta or not fpath.exists():
                return {"ok": False, "reason": f"Missing WHO reference file: {fname}"}
            expected_sha = files_meta[fname].get("sha256", "")
            expected_lf = files_meta[fname].get("sha256_lf", "")
            raw_bytes = fpath.read_bytes()
            actual_sha = hashlib.sha256(raw_bytes).hexdigest()
            actual_lf = hashlib.sha256(raw_bytes.replace(b"\r\n", b"\n")).hexdigest()
            if not (
                (expected_sha and actual_sha == expected_sha)
                or (expected_lf and actual_lf == expected_lf)
            ):
                return {"ok": False, "reason": f"Checksum mismatch for WHO reference file: {fname}"}
    except Exception as exc:
        return {"ok": False, "reason": f"Unable to verify WHO reference manifest: {exc}"}

    weianthro: dict[tuple[int, int], tuple[float, float, float]] = {}
    for line in (sdir / "weianthro.txt").read_text(encoding="utf-8").splitlines()[1:]:
        sex_s, age_s, l_s, m_s, s_s = line.split("\t")[:5]
        weianthro[(int(sex_s), int(age_s))] = (float(l_s), float(m_s), float(s_s))

    lenanthro: dict[tuple[int, int], tuple[float, float, float]] = {}
    for line in (sdir / "lenanthro.txt").read_text(encoding="utf-8").splitlines()[1:]:
        sex_s, age_s, l_s, m_s, s_s = line.split("\t")[:5]
        lenanthro[(int(sex_s), int(age_s))] = (float(l_s), float(m_s), float(s_s))

    wflanthro: dict[tuple[int, int], tuple[float, float, float]] = {}
    for line in (sdir / "wflanthro.txt").read_text(encoding="utf-8").splitlines()[1:]:
        sex_s, len_s, l_s, m_s, s_s = line.split("\t")[:5]
        len_tenths = int(round(float(len_s) * 10))
        wflanthro[(int(sex_s), len_tenths)] = (float(l_s), float(m_s), float(s_s))

    wfhanthro: dict[tuple[int, int], tuple[float, float, float]] = {}
    for line in (sdir / "wfhanthro.txt").read_text(encoding="utf-8").splitlines()[1:]:
        sex_s, h_s, l_s, m_s, s_s = line.split("\t")[:5]
        h_tenths = int(round(float(h_s) * 10))
        wfhanthro[(int(sex_s), h_tenths)] = (float(l_s), float(m_s), float(s_s))

    return {
        "ok": True,
        "reason": "",
        "version": config.GROWTH_REFERENCE_VERSION,
        "weianthro": weianthro,
        "lenanthro": lenanthro,
        "wflanthro": wflanthro,
        "wfhanthro": wfhanthro,
    }


def check_reference_status(standards_dir: Path | None = None) -> tuple[bool, str]:
    """Return whether valid verified WHO reference files are available."""
    target = str((standards_dir or config.WHO_STANDARDS_DIR).resolve())
    loaded = _load_verified_standards(target)
    return bool(loaded.get("ok")), str(loaded.get("reason", ""))


def clear_standards_cache() -> None:
    """Clear LRU cache (useful in tests exercising missing/corrupted reference files)."""
    _load_verified_standards.cache_clear()


def compute_unadjusted_zscore(y: float, l_val: float, m_val: float, s_val: float) -> float:
    """Standard WHO Box-Cox LMS transformation."""
    if abs(l_val) < 1e-12:
        return math.log(y / m_val) / s_val
    return ((y / m_val) ** l_val - 1.0) / (l_val * s_val)


def compute_adjusted_zscore(y: float, l_val: float, m_val: float, s_val: float) -> float:
    """WHO restricted-tail LMS transformation for skewed weight indicators."""
    z = compute_unadjusted_zscore(y, l_val, m_val, s_val)
    if z > 3.0:
        sd3pos = m_val * ((1.0 + l_val * s_val * 3.0) ** (1.0 / l_val))
        sd2pos = m_val * ((1.0 + l_val * s_val * 2.0) ** (1.0 / l_val))
        return 3.0 + ((y - sd3pos) / (sd3pos - sd2pos))
    if z < -3.0:
        sd3neg = m_val * ((1.0 + l_val * s_val * (-3.0)) ** (1.0 / l_val))
        sd2neg = m_val * ((1.0 + l_val * s_val * (-2.0)) ** (1.0 / l_val))
        return -3.0 + ((y - sd3neg) / (sd3neg - sd2neg))
    return z


def standardize_measurement_length(
    age_days: int,
    age_months: float,
    lenhei_cm: float,
    method: str,
) -> dict[str, Any]:
    """Apply official WHO 0.7 cm length/height conversion and <9m standing warning."""
    m = (method or "").strip().lower()
    if m not in {"recumbent_length", "standing_height", "l", "h"}:
        return {
            "valid": False,
            "clenhei": None,
            "cmeasure": None,
            "c9mo_flag": False,
            "adjustment_note": "Measurement method (recumbent length vs standing height) is required.",
        }

    norm_method = "l" if m in {"recumbent_length", "l"} else "h"
    if norm_method == "h" and age_months < 9.0:
        return {
            "valid": False,
            "clenhei": lenhei_cm,
            "cmeasure": None,
            "c9mo_flag": True,
            "adjustment_note": "Standing height recorded under 9 months is implausible under WHO standards; re-measure lying down (recumbent length).",
        }

    adjusted = lenhei_cm
    note = ""
    if age_days < 731 and norm_method == "h":
        adjusted = round(lenhei_cm + 0.7, 3)
        note = "Added 0.7 cm to convert standing height to recumbent length for child under 24 months (WHO standard)."
    elif age_days >= 731 and norm_method == "l":
        adjusted = round(lenhei_cm - 0.7, 3)
        note = "Subtracted 0.7 cm to convert recumbent length to standing height for child 24 months or older (WHO standard)."

    return {
        "valid": True,
        "clenhei": adjusted,
        "cmeasure": norm_method,
        "c9mo_flag": False,
        "adjustment_note": note,
    }


def _lookup_interpolated_wfl(table: dict[tuple[int, int], tuple[float, float, float]], sex_code: int, target_cm: float) -> tuple[float, float, float] | None:
    """Linearly interpolate LMS parameters for 0.1 cm WFL/WFH reference steps."""
    scaled = target_cm * 10.0
    low_key = int(math.floor(scaled + 1e-9))
    frac = scaled - low_key
    low_lms = table.get((sex_code, low_key))
    if low_lms is None:
        return None
    if frac <= 1e-9:
        return low_lms
    upp_lms = table.get((sex_code, low_key + 1))
    if upp_lms is None:
        return None
    l_v = low_lms[0] + frac * (upp_lms[0] - low_lms[0])
    m_v = low_lms[1] + frac * (upp_lms[1] - low_lms[1])
    s_v = low_lms[2] + frac * (upp_lms[2] - low_lms[2])
    return (l_v, m_v, s_v)


def compute_who_indicators(
    *,
    sex: str | None,
    dob_str: str | None,
    measurement_date_str: str | None,
    weight_kg: float | None,
    lenhei_cm: float | None,
    measure_method: str | None = None,
    oedema_status: str = "no",
    known_profile_age_months: int | None = None,
    standards_dir: Path | None = None,
) -> dict[str, Any]:
    """Compute validated WHO WAZ, HAZ/LAZ, and WHZ/WLZ separately with explicit completeness & flags."""
    target_dir = str((standards_dir or config.WHO_STANDARDS_DIR).resolve())
    standards = _load_verified_standards(target_dir)
    if not standards.get("ok"):
        return {
            "status": "reference_unavailable",
            "reference_version": config.GROWTH_REFERENCE_VERSION,
            "reason": standards.get("reason", "No valid WHO growth reference configured."),
            "waz": None,
            "haz": None,
            "whz": None,
            "outliers": {},
            "quality_warnings": ["No valid WHO growth reference is configured; automated z-scores cannot be computed."],
            "age_days": None,
            "age_months": None,
        }

    # If profile already documents age >= 60 months even when DOB is absent, do NOT apply under-5 standards
    age_info = calculate_age_at_measurement(dob_str, measurement_date_str)
    if not age_info["valid"]:
        if known_profile_age_months is not None and known_profile_age_months >= 60:
            return {
                "status": "outside_under5_scope",
                "reference_version": config.GROWTH_REFERENCE_VERSION,
                "reason": (
                    f"Child profile is {known_profile_age_months} months old (60 months or above). "
                    "WHO 0–60 month Child Growth Standards and under-five MUAC cut-offs do not apply."
                ),
                "waz": None,
                "haz": None,
                "whz": None,
                "outliers": {},
                "quality_warnings": ["Date of birth missing on profile; age is >= 60 months so under-five standards are withheld."],
                "age_days": None,
                "age_months": known_profile_age_months,
            }
        return {
            "status": "invalid_input" if not age_info["missing"] else "incomplete_input",
            "reference_version": config.GROWTH_REFERENCE_VERSION,
            "reason": age_info["error"],
            "waz": None,
            "haz": None,
            "whz": None,
            "outliers": {},
            "quality_warnings": [age_info["error"]],
            "age_days": None,
            "age_months": None,
        }

    age_days = int(age_info["age_days"])
    age_months = float(age_info["age_months"])
    completed_months = int(age_info.get("completed_months", 0))
    if age_months >= 60.0 or completed_months >= 60 or age_days > 1826:
        return {
            "status": "outside_under5_scope",
            "reference_version": config.GROWTH_REFERENCE_VERSION,
            "reason": (
                f"Age on measurement date is {age_months:.1f} months ({age_days} days), which is 60 months or older. "
                "Under-five WHO 2006 Child Growth Standards and under-five MUAC cut-offs are not applied."
            ),
            "waz": None,
            "haz": None,
            "whz": None,
            "outliers": {},
            "quality_warnings": [],
            "age_days": age_days,
            "age_months": age_months,
        }

    sex_code = standardize_sex(sex)
    if sex_code is None:
        return {
            "status": "incomplete_input",
            "reference_version": config.GROWTH_REFERENCE_VERSION,
            "reason": "Biological sex (Male or Female) required by WHO 2006 LMS tables is missing or marked Other; z-scores cannot be auto-calculated.",
            "waz": None,
            "haz": None,
            "whz": None,
            "outliers": {},
            "quality_warnings": ["WHO Child Growth Standards provide Male and Female LMS tables only; manual health-worker review required."],
            "age_days": age_days,
            "age_months": age_months,
        }

    warnings_list: list[str] = []
    outliers: dict[str, bool] = {"waz": False, "haz": False, "whz": False}
    oedema_yes = (oedema_status or "").strip().lower() in {"yes", "y", "1"}

    if known_profile_age_months is not None and abs(known_profile_age_months - age_months) > 12:
        warnings_list.append(
            f"Note: Profile age field ({known_profile_age_months}m) differs by >12 months from calculated age on measurement date ({age_months:.1f}m)."
        )

    # 1. Weight-for-age (WAZ) — valid even if measurement method missing (does not use length), excluded if oedema
    waz: float | None = None
    if oedema_yes:
        warnings_list.append(
            "Bilateral pitting oedema recorded: weight-based indicators (WAZ & WHZ/WLZ) are excluded because fluid retention masks weight loss."
        )
    elif weight_kg is not None and weight_kg > 0:
        lms_wei = standards["weianthro"].get((sex_code, age_days))
        if lms_wei is not None:
            raw_waz = compute_adjusted_zscore(float(weight_kg), *lms_wei)
            waz = round(raw_waz, 2)
            outliers["waz"] = waz < -6.0 or waz > 5.0
            if outliers["waz"]:
                warnings_list.append(f"WAZ ({waz}) falls outside WHO plausible range (-6 to +5 SD); verify scale and recording.")
    else:
        warnings_list.append("Weight is missing or non-positive; WAZ could not be calculated.")

    # 2. Height/Length-for-age (HAZ/LAZ) & 3. Weight-for-Height/Length (WHZ/WLZ)
    haz: float | None = None
    whz: float | None = None
    adjusted_lenhei: float | None = None

    if lenhei_cm is None or lenhei_cm <= 0:
        warnings_list.append("Length/height is missing or non-positive; LAZ/HAZ and WLZ/WHZ could not be calculated.")
    else:
        std_len = standardize_measurement_length(age_days, age_months, float(lenhei_cm), measure_method or "")
        if std_len["adjustment_note"]:
            warnings_list.append(std_len["adjustment_note"])

        if std_len["valid"]:
            adjusted_lenhei = float(std_len["clenhei"])
            lms_len = standards["lenanthro"].get((sex_code, age_days))
            if lms_len is not None:
                raw_haz = compute_unadjusted_zscore(adjusted_lenhei, *lms_len)
                haz = round(raw_haz, 2)
                outliers["haz"] = abs(haz) > 6.0
                if outliers["haz"]:
                    warnings_list.append(f"LAZ/HAZ ({haz}) falls outside WHO plausible range (-6 to +6 SD); verify length/height board measurement.")

            if not oedema_yes and weight_kg is not None and weight_kg > 0:
                if age_days < 731:
                    if 45.0 <= adjusted_lenhei <= 110.0:
                        lms_wfl = _lookup_interpolated_wfl(standards["wflanthro"], sex_code, adjusted_lenhei)
                        if lms_wfl is not None:
                            whz = round(compute_adjusted_zscore(float(weight_kg), *lms_wfl), 2)
                    else:
                        warnings_list.append(
                            f"Recumbent length ({adjusted_lenhei:.1f} cm) is outside WHO WFL reference range (45–110 cm); WHZ/WLZ withheld."
                        )
                else:
                    if 65.0 <= adjusted_lenhei <= 120.0:
                        lms_wfh = _lookup_interpolated_wfl(standards["wfhanthro"], sex_code, adjusted_lenhei)
                        if lms_wfh is not None:
                            whz = round(compute_adjusted_zscore(float(weight_kg), *lms_wfh), 2)
                    else:
                        warnings_list.append(
                            f"Standing height ({adjusted_lenhei:.1f} cm) is outside WHO WFH reference range (65–120 cm); WHZ/WLZ withheld."
                        )
                if whz is not None:
                    outliers["whz"] = abs(whz) > 5.0
                    if outliers["whz"]:
                        warnings_list.append(f"WLZ/WHZ ({whz}) falls outside WHO plausible range (-5 to +5 SD); verify measurements.")

    status = "ok"
    if any(outliers.values()) or std_len_has_c9mo(measure_method, age_months, lenhei_cm):
        status = "implausible_flagged"
    elif waz is None and haz is None and whz is None and not oedema_yes:
        status = "incomplete_input"
    elif haz is None or (not oedema_yes and (waz is None or whz is None)):
        status = "partial"

    return {
        "status": status,
        "reference_version": config.GROWTH_REFERENCE_VERSION,
        "reason": "",
        "waz": waz,
        "haz": haz,
        "whz": whz,
        "standardized_lenhei_cm": adjusted_lenhei,
        "expected_method": "recumbent_length" if age_days < 731 else "standing_height",
        "outliers": outliers,
        "quality_warnings": warnings_list,
        "age_days": age_days,
        "age_months": round(age_months, 2),
    }


def std_len_has_c9mo(method: str | None, age_months: float, lenhei_cm: float | None) -> bool:
    if lenhei_cm is None or lenhei_cm <= 0:
        return False
    m = (method or "").strip().lower()
    return m in {"standing_height", "h"} and age_months < 9.0

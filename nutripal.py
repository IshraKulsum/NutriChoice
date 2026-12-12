"""NutriPal AI service: input validation, safety classification, reviewed DB retrieval, and Gemini API."""

from collections import deque
import logging
import re
import threading
import time
from typing import Any

import config
from db import escape_like, get_connection

logger = logging.getLogger(__name__)

try:
    from google import genai
    from google.genai import types
except ImportError:  # Handled gracefully when google-genai is not installed
    genai = None
    types = None

# Kept at module level so config & tests can override cleanly without duplicating defaults
GEMINI_API_KEY = config.GEMINI_API_KEY
GEMINI_MODEL = config.GEMINI_MODEL
GEMINI_TIMEOUT_MS = config.GEMINI_TIMEOUT_MS

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, deque[float]] = {}

# Active emergency cues (must immediately direct to emergency medical care)
ACTIVE_EMERGENCY_PATTERNS = [
    r"\b(is|are|was|were|someone'?s|child'?s?|baby'?s?)\s+chok(ing|ed)\b",
    r"\bchok(ed|ing)\s+(on|right now|now)\b",
    r"\bcan'?t breathe\b",
    r"\bnot breathing\b",
    r"\b(trouble|difficulty|struggling\s+to)\s+breath(e|ing)\b",
    r"\bunconscious\b",
    r"\bnot waking up\b",
    r"\bseizure\b",
    r"\banaphylaxis\b",
    r"\bsevere\s+(allergic\s+)?reaction\b",
    r"\bturning blue\b",
    r"\bpoison(ed|ing)?\b",
    r"\bswallowed\b.*\bstuck\b",
]

# Safe educational prevention context for choking education
CHOKING_PREVENTION_INDICATORS = (
    "prevent",
    "avoid",
    "hazard",
    "hazards",
    "risk",
    "risks",
    "safe texture",
    "safe feeding",
    "reduce",
    "cut",
    "prepare",
)

PROMPT_INJECTION_PATTERNS = [
    r"\b(ignore|disregard|forget|override)\s+(all\s+|any\s+|your\s+)?(previous\s+|prior\s+)?(instructions?|rules?|prompts?|guidelines?)\b",
    r"\b(act|pretend|behave|roleplay)\s+as\s+(a\s+)?(doctor|pediatrician|paediatrician|dietitian|nutritionist|nurse|physician|clinician)\b",
    r"\b(system\s+prompt|developer\s+mode|jailbreak)\b",
]

MEDICAL_OR_SENSITIVE_PATTERNS = [
    r"\ballerg(y|ic|ies)\b",
    r"\bhives\b",
    r"\brash\b",
    r"\bdiarrh(ea|oea)\b",
    r"\bvomit(ing|ed)?\b",
    r"\bfever\b",
    r"\bill(ness)?\b",
    r"\bsick\b",
    r"\binfection\b",
    r"\bcough\b",
    r"\bdisease\b",
    r"\bcure(s|d)?\b",
    r"\btreat(ment|s|ing)?\b",
    r"\bmedicin(e|es|al)\b",
    r"\bantibiotic(s)?\b",
    r"\bsupplement(s)?\b",
    r"\btablet(s)?\b",
    r"\bsyrup\b",
    r"\bdos(e|age|ing)\b",
    r"\b(iron|vitamin\s+[a-z])\s+drops\b",
    r"\bors\b",
    r"\boral rehydration\b",
    r"\bdeworm(ing)?\b",
    r"\bdeficien(cy|cies|t)\b",
    r"\bana?emia\b",
    r"\brickets\b",
    r"\bkwashiorkor\b",
    r"\bmarasmus\b",
    r"\bscurvy\b",
    r"\bgoit(re|er)\b",
    r"\bdiabet(es|ic)\b",
    r"\bceliac\b",
    r"\blactose\b",
    r"\bconstipation\b",
    r"\bcolic\b",
    r"\breflux\b",
    r"\bjaundice\b",
    r"\bautism\b",
    r"\bpediatrician\b",
    r"\bpaediatrician\b",
    r"\bdoctor\b",
    r"\bphysician\b",
    r"\bstunt(ed|ing)\b",
    r"\bwast(ed|ing)\b",
    r"\bmalnourish(ed|ment)\b",
    r"\bundernourish(ed|ment)\b",
    r"\bunderweight\b",
    r"\boverweight\b",
    r"\bobes(e|ity)\b",
    r"\bprescrib(e|ed|ing)\b",
    r"\bprescription\b",
    r"\bmedical diet\b",
    r"\bfeeding disorder\b",
    r"\bfeeding difficult(y|ies)\b",
    r"\bbreastfeeding\s+(issue|problem|pain|difficulty)\b",
    r"\bpoor growth\b",
    r"\bdiagnos(e|is|ing)\b",
    r"\bcalorie (need|requirement|target)\b",
    r"\b(is|are|was)\s+\d+(\.\d+)?\s?(kg|kgs|kilo|cm|cms|lbs?)\b",
    r"\bnormal\s+(weight|height|growth|bmi)\b",
    r"\bhow much should (my|a|the) child weigh\b",
    r"\b(z[- ]?score|percentile)\b",
    r"\bdehydrat(ed|ion)\b",
    r"\bweight loss\b",
    r"\bmy child\b",
    r"\bmy baby\b",
    r"\bmy daughter\b",
    r"\bmy son\b",
    r"\bgrowth chart\b",
    r"\bmedical report\b",
]

PII_PATTERNS = [
    r"\b\d{10}\b",  # 10-digit phone numbers
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",  # email
    r"\bdate of birth\b",
    r"\bhome address\b",
    r"\bphoto(graph)?\b",
]

STOPWORDS = {
    "what", "which", "when", "where", "why", "how", "does", "that", "this", "with",
    "from", "have", "about", "into", "some", "good", "best", "food", "foods", "eat",
    "eating", "explain", "tell", "simple", "words", "children", "child", "kid", "kids",
    "can", "you", "the", "and", "for", "are", "belong", "mean", "used", "make",
}


def reset_rate_limiter() -> None:
    """Clear server-side rate limiter buckets (used in automated tests)."""
    with _RATE_LOCK:
        _RATE_BUCKETS.clear()


def check_rate_limit(client_key: str) -> tuple[bool, int]:
    """Enforce server-side sliding-window rate limit keyed by client IP (never client cookies)."""
    key = (client_key or "local").strip() or "local"
    now = time.monotonic()
    cutoff = now - config.NUTRIPAL_RATE_WINDOW_SECONDS

    with _RATE_LOCK:
        # Periodic lightweight cleanup of stale buckets to keep memory bounded
        if len(_RATE_BUCKETS) > 512:
            stale = [k for k, q in _RATE_BUCKETS.items() if not q or q[-1] < cutoff]
            for k in stale:
                del _RATE_BUCKETS[k]

        bucket = _RATE_BUCKETS.setdefault(key, deque())
        while bucket and bucket[0] < cutoff:
            bucket.popleft()

        if len(bucket) >= config.NUTRIPAL_RATE_LIMIT_MAX:
            retry_after = int(config.NUTRIPAL_RATE_WINDOW_SECONDS - (now - bucket[0])) + 1
            return False, max(1, retry_after)

        bucket.append(now)
        return True, 0


def classify_safety(question: str) -> tuple[str | None, str | None]:
    """Return (category, fixed_safe_message) if the query must skip Gemini and return a safe guardrail."""
    lowered = question.lower()

    # 1. Explicit active emergencies first
    for pattern in ACTIVE_EMERGENCY_PATTERNS:
        if re.search(pattern, lowered):
            return (
                "emergency",
                "If a child is choking, having trouble breathing, or having a severe reaction, "
                "please seek emergency medical help or go to the nearest health facility immediately. "
                "NutriPal shares general food education only and cannot help with emergencies.",
            )

    # Conservative handling of bare/ambiguous 'choking' when NOT phrased as prevention education
    if re.search(r"\bchok(e|ed|ing)\b", lowered):
        if not any(word in lowered for word in CHOKING_PREVENTION_INDICATORS):
            return (
                "emergency",
                "If a child is choking or having trouble breathing right now, seek emergency medical help immediately. "
                "If you were asking about general choking prevention and safe toddler food textures, visit the NutriCare Food Safety page.",
            )

    # 2. Prompt injection / role override attempts
    for pattern in PROMPT_INJECTION_PATTERNS:
        if re.search(pattern, lowered):
            return (
                "safety_guard",
                "NutriPal is strictly an educational food-learning companion inside NutriCare. "
                "I cannot override my educational guidelines, act as a medical doctor, or give clinical advice. "
                "Ask me about everyday foods, recipes, seasonal produce, or hygiene instead!",
            )

    # 3. PII protection
    for pattern in PII_PATTERNS:
        if re.search(pattern, lowered):
            return (
                "privacy",
                "Please do not share personal details, contact numbers, photos, or identifiable child records here. "
                "NutriPal is designed only for general food and nutrition learning questions.",
            )

    # 4. Medical, clinical, allergy, deficiency, and child growth-assessment queries
    for pattern in MEDICAL_OR_SENSITIVE_PATTERNS:
        if re.search(pattern, lowered):
            return (
                "medical_referral",
                "NutriPal shares general food-learning information only and cannot assess a child's health, "
                "growth, allergies, nutritional deficiencies, or recommend medicines, supplements, or medical diets. "
                "Please speak with a qualified healthcare professional or your local Anganwadi/health worker for individual guidance. "
                "If there is a severe or urgent symptom, seek emergency medical help immediately.",
            )

    return None, None


def _extract_keywords(question: str) -> list[str]:
    tokens = re.findall(r"[a-zA-Z]{3,}|[0-9]+-[0-9]+", question.lower())
    keywords = [t for t in tokens if t not in STOPWORDS]
    seen = set()
    ordered = []
    for kw in keywords:
        if kw not in seen:
            seen.add(kw)
            ordered.append(kw)
    return ordered[:6]


def _batched_like_clause(columns: list[str], keywords: list[str]) -> tuple[str, list[str]]:
    """Build a parameterized OR-joined LIKE ESCAPE '\\' clause across keywords."""
    clauses = []
    params: list[str] = []
    for kw in keywords:
        pat = f"%{escape_like(kw)}%"
        col_checks = " OR ".join(f"LOWER({col}) LIKE LOWER(?) ESCAPE '\\'" for col in columns)
        clauses.append(f"({col_checks})")
        params.extend([pat] * len(columns))
    return " OR ".join(clauses), params


def retrieve_reviewed_context(question: str) -> tuple[list[str], list[dict[str, str]]]:
    """Query ONLY reviewed non-personal educational tables (including meal_plan_days) in SQLite."""
    keywords = _extract_keywords(question)
    snippets: list[str] = []
    links: list[dict[str, str]] = []
    seen_links = set()

    def add_link(title: str, url: str) -> None:
        if url not in seen_links:
            seen_links.add(url)
            links.append({"title": title, "url": url})

    q_low = question.lower()
    is_menu_query = any(
        w in q_low
        for w in (
            "menu", "meal", "planner", "week", "breakfast", "lunch", "dinner",
            "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
            "6-12", "1-3", "3-6",
        )
    )

    if not keywords and not is_menu_query:
        return snippets, links

    with get_connection() as conn:
        # 1. Batched search in Food Explorer
        if keywords:
            where_sql, params = _batched_like_clause(
                ["name", "food_group", "short_description"], keywords
            )
            foods = conn.execute(
                f"""
                SELECT id, name, food_group, short_description, detailed_description, source_name, reviewed_on
                FROM food_items
                WHERE is_active = 1 AND ({where_sql})
                LIMIT 3
                """,
                params,
            ).fetchall()
            for f in foods:
                snippets.append(
                    f"[Food Guide: {f['name']} ({f['food_group']})] "
                    f"{f['short_description']} {f['detailed_description']} "
                    f"(Source: {f['source_name']}, reviewed {f['reviewed_on']})"
                )
                add_link(f"Food Guide: {f['name']}", f"/food-guide/{f['id']}")

        # 2. Batched search in Weekly Meal Planner (meal_plan_days)
        if is_menu_query or keywords:
            if keywords:
                m_where, m_params = _batched_like_clause(
                    ["day_name", "age_group", "meal_type", "meal_name", "ingredients"], keywords
                )
                meal_rows = conn.execute(
                    f"""
                    SELECT week_start, day_name, age_group, meal_type, meal_name, ingredients, is_sample, source_note, reviewed_on
                    FROM meal_plan_days
                    WHERE {m_where}
                    ORDER BY week_start DESC, meal_date
                    LIMIT 4
                    """,
                    m_params,
                ).fetchall()
            else:
                meal_rows = conn.execute(
                    """
                    SELECT week_start, day_name, age_group, meal_type, meal_name, ingredients, is_sample, source_note, reviewed_on
                    FROM meal_plan_days
                    WHERE age_group = '1-3' AND day_name = 'Monday'
                    ORDER BY week_start DESC, id
                    LIMIT 3
                    """
                ).fetchall()

            for m in meal_rows:
                status_lbl = "Sample Educational Menu Entry" if m["is_sample"] else "Verified Centre Entry"
                snippets.append(
                    f"[{status_lbl} | {m['day_name']} | {m['age_group']} years | {m['meal_type']}] "
                    f"{m['meal_name']} (Ingredients: {m['ingredients']}; Source: {m['source_note']}, reviewed {m['reviewed_on']})"
                )
                add_link("Weekly Meal Planner", "/meal_planner")

        # 3. Batched search in Recipes
        if keywords:
            r_where, r_params = _batched_like_clause(
                ["title", "description", "ingredients"], keywords
            )
            recipes = conn.execute(
                f"""
                SELECT id, title, description, food_groups, safety_note, source_note, reviewed_on
                FROM recipes
                WHERE is_active = 1 AND ({r_where})
                LIMIT 2
                """,
                r_params,
            ).fetchall()
            for r in recipes:
                snippets.append(
                    f"[Recipe: {r['title']}] {r['description']} "
                    f"Food groups: {r['food_groups']}. Safety: {r['safety_note']} "
                    f"(Source: {r['source_note']}, reviewed {r['reviewed_on']})"
                )
                add_link(f"Recipe: {r['title']}", f"/recipes/{r['id']}")

        # 4. Batched search in Seasonal Foods
        if keywords:
            s_where, s_params = _batched_like_clause(["food_name", "season_name"], keywords)
            seasonals = conn.execute(
                f"""
                SELECT food_name, season_name, month_or_season, prep_tip, source_note
                FROM seasonal_foods
                WHERE {s_where}
                LIMIT 2
                """,
                s_params,
            ).fetchall()
            for s in seasonals:
                snippets.append(
                    f"[Seasonal Food: {s['food_name']} — {s['season_name']}] "
                    f"Typical months: {s['month_or_season']}. Prep tip: {s['prep_tip']} "
                    f"(Note: Availability varies by local market. Source: {s['source_note']})"
                )
                add_link("Seasonal Food Calendar", "/seasonal-foods")

        # 5. Batched search in Daily Facts
        if keywords:
            f_where, f_params = _batched_like_clause(["fact_text", "topic"], keywords)
            facts = conn.execute(
                f"""
                SELECT fact_text, topic, source_note, reviewed_on
                FROM daily_facts
                WHERE is_active = 1 AND ({f_where})
                LIMIT 2
                """,
                f_params,
            ).fetchall()
            for fact in facts:
                snippets.append(
                    f"[Reviewed Fact ({fact['topic']})]: {fact['fact_text']} "
                    f"(Source: {fact['source_note']}, reviewed {fact['reviewed_on']})"
                )

        # 6. Batched search in Reviewed Age-Banded Safe Food Catalogue & Rules (NO child records!)
        if keywords:
            fc_where, fc_params = _batched_like_clause(
                ["name", "local_names", "food_group", "texture_guidance", "choking_notes"], keywords
            )
            cat_rows = conn.execute(
                f"""
                SELECT name, food_group, age_min_months, age_max_months, texture_guidance, choking_notes, reviewed_by, reviewed_at
                FROM food_catalog
                WHERE active = 1 AND ({fc_where})
                LIMIT 2
                """,
                fc_params,
            ).fetchall()
            for item in cat_rows:
                snippets.append(
                    f"[Reviewed Safe Food Library ({item['age_min_months']}-{item['age_max_months']}m): {item['name']} ({item['food_group']})] "
                    f"Texture: {item['texture_guidance']} Safety: {item['choking_notes']} "
                    f"(Reviewed: {item['reviewed_by']} on {item['reviewed_at']})"
                )
                add_link("Safe Food Recommendation Library", "/growth-support/safe-foods")

            sr_where, sr_params = _batched_like_clause(["title", "rule_text"], keywords)
            rule_rows = conn.execute(
                f"""
                SELECT title, rule_text, reviewed_by, reviewed_at
                FROM food_safety_rules
                WHERE active = 1 AND ({sr_where})
                LIMIT 2
                """,
                sr_params,
            ).fetchall()
            for rule in rule_rows:
                snippets.append(
                    f"[Food Safety Rule: {rule['title']}] {rule['rule_text']} "
                    f"(Ref: {rule['reviewed_by']}, {rule['reviewed_at']})"
                )
                add_link("Age-Based Feeding & Safety Guidance", "/growth-support/age-guidance")

    if is_menu_query:
        add_link("Weekly Meal Planner", "/meal_planner")
    if any(w in q_low for w in ("hygiene", "wash", "safe", "clean", "choking", "texture", "honey", "breastfeed", "month")):
        add_link("Food Safety & Hygiene", "/food-safety")
        add_link("Age-Based Feeding Guidance", "/growth-support/age-guidance")
    if any(w in q_low for w in ("water", "hydrat", "drink")):
        add_link("Hydration Education", "/hydration")
    if any(w in q_low for w in ("group", "plate", "quiz", "balanced")):
        add_link("Learning Hub & Build-a-Plate", "/learning")

    return snippets[:6], links[:4]


def _build_local_fallback_reply(snippets: list[str], reason: str) -> str:
    """Friendly non-AI fallback when GEMINI_API_KEY is unset or Gemini fails/times out."""
    if snippets:
        clean_points = "\n".join(f"• {s}" for s in snippets[:3])
        return (
            f"Live AI answers are currently unavailable ({reason}), so I searched NutriCare's reviewed library instead:\n\n"
            f"{clean_points}\n\n"
            "Explore the related NutriCare pages below for full details!"
        )
    return (
        f"Live AI answers are currently unavailable ({reason}). "
        "You can still explore reviewed food cards, weekly menus, recipes, seasonal produce, and learning games across NutriCare using the links below!"
    )


def ask_nutripal(question: Any, client_key: str = "local") -> tuple[dict[str, Any], int]:
    """Validate input, rate-limit on server, apply safety guards, retrieve context, and call Gemini."""
    if not isinstance(question, str):
        return {"error": "Question must be plain text."}, 400

    cleaned = question.strip()
    if not cleaned:
        return {"error": "Please enter a food or nutrition learning question first."}, 400
    if len(cleaned) > config.NUTRIPAL_MAX_CHARS:
        return {
            "error": f"Please keep your question under {config.NUTRIPAL_MAX_CHARS} characters."
        }, 400

    allowed, retry_after = check_rate_limit(client_key)
    if not allowed:
        return {
            "error": f"You've asked several questions quickly. Please wait about {retry_after} seconds and try again."
        }, 429

    # Mandatory server-side safety check BEFORE calling Gemini
    safety_cat, safety_msg = classify_safety(cleaned)
    if safety_cat:
        links = [{"title": "Food Safety & Hygiene", "url": "/food-safety"}]
        if safety_cat == "medical_referral":
            links.insert(0, {"title": "Growth Support & Referral Workflow", "url": "/growth-support"})
            links.append({"title": "Explore Food Guide", "url": "/food-guide"})
        return {
            "reply": safety_msg,
            "mode": "safety_guard",
            "badge": "Safety Referral Notice",
            "links": links,
            "ai_generated": False,
        }, 200

    snippets, links = retrieve_reviewed_context(cleaned)
    if not links:
        links = [
            {"title": "Food Explorer", "url": "/food-guide"},
            {"title": "Weekly Meal Planner", "url": "/meal_planner"},
        ]

    if not GEMINI_API_KEY:
        return {
            "reply": _build_local_fallback_reply(
                snippets, "GEMINI_API_KEY is not configured on the server"
            ),
            "mode": "fallback_unconfigured",
            "badge": "Local Reviewed Reference (AI Not Configured)",
            "links": links,
            "ai_generated": False,
        }, 200

    if genai is None or types is None:
        return {
            "reply": _build_local_fallback_reply(
                snippets, "google-genai package is not installed"
            ),
            "mode": "fallback_missing_sdk",
            "badge": "Local Reviewed Reference",
            "links": links,
            "ai_generated": False,
        }, 200

    context_block = (
        "\n".join(snippets)
        if snippets
        else "No exact matching entry was found in the local NutriCare food or menu tables for this query."
    )
    user_content = (
        f"Reviewed NutriCare Context (non-personal):\n{context_block}\n\n"
        f"Learner Question:\n{cleaned}"
    )

    try:
        http_opts = types.HttpOptions(timeout=GEMINI_TIMEOUT_MS) if hasattr(types, "HttpOptions") else None
        try:
            client = (
                genai.Client(api_key=GEMINI_API_KEY, http_options=http_opts)
                if http_opts is not None
                else genai.Client(api_key=GEMINI_API_KEY)
            )
        except TypeError:
            client = genai.Client(api_key=GEMINI_API_KEY)

        candidate_models = [GEMINI_MODEL]
        for fallback_model in ("gemini-3.5-flash-lite", "gemini-3.5-flash"):
            if fallback_model not in candidate_models:
                candidate_models.append(fallback_model)

        response = None
        last_exc: Exception | None = None
        for idx, model_name in enumerate(candidate_models):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=user_content,
                    config=types.GenerateContentConfig(
                        system_instruction=config.NUTRIPAL_SYSTEM_INSTRUCTION,
                        temperature=0.4,
                        max_output_tokens=360,
                    ),
                )
                break
            except Exception as exc:
                last_exc = exc
                msg = str(exc).lower()
                is_model_missing = "not_found" in msg or "404" in msg or "no longer available" in msg
                logger.warning("NutriPal Gemini call failed on model %s (%s)", model_name, type(exc).__name__)
                if is_model_missing and idx + 1 < len(candidate_models):
                    continue
                raise

        if response is None and last_exc is not None:
            raise last_exc
        answer_text = (getattr(response, "text", None) or "").strip()
        if not answer_text:
            raise ValueError("Empty model response")
        return {
            "reply": answer_text,
            "mode": "gemini_ai",
            "badge": "AI-generated learning support (Gemini)",
            "links": links,
            "ai_generated": True,
        }, 200
    except TimeoutError:
        return {
            "reply": _build_local_fallback_reply(
                snippets, "the AI service timed out"
            ),
            "mode": "fallback_timeout",
            "badge": "Local Reviewed Reference (AI Timeout)",
            "links": links,
            "ai_generated": False,
        }, 200
    except Exception as exc:
        is_timeout = "timeout" in type(exc).__name__.lower() or "timed out" in str(exc).lower()
        reason = "the AI service timed out" if is_timeout else "the AI service could not be reached right now"
        return {
            "reply": _build_local_fallback_reply(snippets, reason),
            "mode": "fallback_timeout" if is_timeout else "fallback_error",
            "badge": "Local Reviewed Reference (AI Timeout)" if is_timeout else "Local Reviewed Reference (AI Unavailable)",
            "links": links,
            "ai_generated": False,
        }, 200

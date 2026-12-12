"""Configuration, security defaults, validation bounds, and NutriPal metadata."""

import os
import secrets
import warnings
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

try:
    from dotenv import load_dotenv
except ImportError:  # Graceful fallback before optional deps are installed
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parent

if load_dotenv is not None:
    load_dotenv(BASE_DIR / ".env")

IS_VERCEL = (
    os.environ.get("VERCEL", "").strip() == "1"
    or bool(os.environ.get("VERCEL_ENV", "").strip())
)
VERCEL_ENV = os.environ.get("VERCEL_ENV", "").strip().lower()

DEFAULT_DATABASE = BASE_DIR / "nutricare.db"
DATABASE = DEFAULT_DATABASE
FORCE_SQLITE = False
TEST_DATABASE_URL = ""
WHO_STANDARDS_DIR = BASE_DIR / "data" / "who_standards"
GROWTH_REFERENCE_VERSION = "WHO Child Growth Standards 2006 (0-60 months)"
REFERRAL_RULE_VERSION = "MoHFW / ICDS SAM-MAM & ICDS Growth Faltering Protocol (Educational Prototype Draft)"
SUGGESTION_DISCLAIMER_VERSION = "NutriCare Safe-Food Guidance v1.0 (Educational Prototype - Not Medical Treatment)"

_PLACEHOLDER_SECRETS = {
    "replace-with-a-random-32-plus-character-secret-string",
    "replace-with-a-long-random-secret-string",
    "change-this-secret-key-for-deployment",
    "nutricare-local-dev-secret-change-me",
    "dev",
    "secret",
}

_LOCAL_PG_HOSTS = {"localhost", "127.0.0.1", "::1"}


def normalize_postgres_url(raw_url: str) -> str:
    """Normalize Postgres DSN schemes and enforce SSL for remote hosts."""
    url = (raw_url or "").strip()
    if not url:
        return ""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if not url.startswith("postgresql://"):
        return ""

    parts = urlsplit(url)
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() != "pgbouncer"
    ]
    query_keys = {k.lower() for k, _ in query_pairs}
    host = (parts.hostname or "").strip().lower()
    if host and host not in _LOCAL_PG_HOSTS and "sslmode" not in query_keys:
        query_pairs.append(("sslmode", "require"))

    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query_pairs), parts.fragment)
    )


def get_database_url(direct: bool = False) -> str:
    """Resolve the active PostgreSQL DSN, or '' when SQLite should be used."""
    if FORCE_SQLITE:
        return ""
    if TEST_DATABASE_URL:
        return normalize_postgres_url(TEST_DATABASE_URL)
    # Keep isolated SQLite test overrides pinned to SQLite even if .env defines DATABASE_URL.
    if Path(DATABASE) != DEFAULT_DATABASE:
        return ""

    env_order = (
        ("DATABASE_URL_UNPOOLED", "POSTGRES_URL_NON_POOLING", "DIRECT_URL", "DATABASE_URL", "POSTGRES_URL")
        if direct
        else ("DATABASE_URL_POOLED", "DATABASE_URL", "POSTGRES_URL")
    )
    for var_name in env_order:
        val = normalize_postgres_url(os.environ.get(var_name, ""))
        if val:
            return val
    return ""


def load_secret_key() -> str:
    """Return a strong, stable SECRET_KEY from env or a local gitignored dev file."""
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key and env_key not in _PLACEHOLDER_SECRETS and len(env_key) >= 16:
        return env_key

    require_env = (
        os.environ.get("FLASK_ENV", "").strip().lower() == "production"
        or os.environ.get("NUTRICARE_REQUIRE_SECRET", "").strip() == "1"
        or IS_VERCEL
    )
    if require_env:
        raise RuntimeError(
            "A strong, non-placeholder SECRET_KEY environment variable (>=16 chars) is required in production or on Vercel."
        )

    # Local dev convenience: persist one randomly generated CSPRNG key in a gitignored file
    # so sessions survive restarts without keeping a predictable hardcoded secret in code.
    secret_file = BASE_DIR / ".nutricare_secret"
    if secret_file.exists():
        stored = secret_file.read_text(encoding="utf-8").strip()
        if stored and len(stored) >= 24:
            return stored

    generated = secrets.token_urlsafe(32)
    secret_file.write_text(generated, encoding="utf-8")
    warnings.warn(
        "SECRET_KEY is not set in .env; created a local random key in .nutricare_secret for development.",
        RuntimeWarning,
        stacklevel=2,
    )
    return generated


SECRET_KEY = load_secret_key()
FLASK_DEBUG = (not IS_VERCEL) and os.environ.get("FLASK_DEBUG", "0").strip() == "1"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = os.environ.get(
    "SESSION_COOKIE_SECURE", "1" if IS_VERCEL else "0"
).strip() == "1"

GEMINI_API_KEY = (
    os.environ.get("GEMINI_API_KEY")
    or os.environ.get("Gemini_API_Key_NutriChoice")
    or ""
).strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
try:
    GEMINI_TIMEOUT_MS = max(2000, min(60000, int(os.environ.get("GEMINI_TIMEOUT_MS", "15000") or 15000)))
except ValueError:
    GEMINI_TIMEOUT_MS = 15000

ADMIN_PASSCODE = os.environ.get("ADMIN_PASSCODE", "").strip()
ADMIN_LOGIN_MAX_ATTEMPTS = 5
ADMIN_LOGIN_COOLDOWN_SECONDS = 300

# Growth entry sanity bounds for ages 0-72 months (data-entry validation only, NOT medical reference ranges)
GROWTH_MIN_HEIGHT_CM = 20.0
GROWTH_MAX_HEIGHT_CM = 200.0
GROWTH_MIN_WEIGHT_KG = 0.5
GROWTH_MAX_WEIGHT_KG = 100.0
MUAC_MIN_CM = 6.0
MUAC_MAX_CM = 30.0

SAFE_FOOD_AGE_BANDS = [
    ("0-5", "Birth to 5 months"),
    ("6-8", "6–8 months"),
    ("9-11", "9–11 months"),
    ("12-23", "12–23 months"),
    ("24-59", "24–59 months (2–5 years)"),
    ("60+", "60 months & above (general family foods)"),
]
SAFE_FOOD_AGE_BAND_LABELS = dict(SAFE_FOOD_AGE_BANDS)

STANDARD_ALLERGENS = [
    ("egg", "Egg"),
    ("dairy", "Milk / Dairy (Curd, Paneer, Milk)"),
    ("peanut", "Groundnut / Peanut"),
    ("tree_nut", "Tree Nuts (Almond, Cashew, Walnut)"),
    ("fish", "Fish / Seafood"),
    ("wheat", "Wheat / Gluten"),
    ("soy", "Soy"),
    ("sesame", "Sesame (Til)"),
]
STANDARD_ALLERGEN_LABELS = dict(STANDARD_ALLERGENS)

DIETARY_PATTERNS = [
    ("unspecified", "Not specified (family preference unknown)"),
    ("vegetarian", "Vegetarian (no egg, meat, or fish)"),
    ("eggetarian", "Eggetarian (vegetarian + egg)"),
    ("non_vegetarian", "Includes eggs, fish, or meat"),
]

ALLERGY_STATUSES = [
    ("unknown", "Unknown (allergies not yet confirmed with caregiver)"),
    ("none_known", "No known food allergies confirmed by caregiver"),
    ("has_allergies", "Child has one or more known food allergies"),
]

RECORDER_ROLES = [
    "Anganwadi Worker (AWW)",
    "ASHA / ANM",
    "Medical Officer / Paediatrician",
    "Parent / Caregiver",
    "Nutrition Student / Demo",
]

MEASUREMENT_METHODS = [
    ("recumbent_length", "Recumbent length (lying down — recommended under 24 months)"),
    ("standing_height", "Standing height (24 months and older)"),
]

REFERRAL_STATUSES = [
    "Pending Review",
    "Open Referral",
    "Appointment Scheduled",
    "Assessed at Facility",
    "Follow-up Due",
    "Completed / Closed",
]

# Meal planner and food-group reference metadata (shared across UI, DB seeding, and backend)
AGE_GROUPS = [
    ("6-12", "6–12 months"),
    ("1-3", "1–3 years"),
    ("3-6", "3–6 years"),
]
AGE_GROUP_LABELS = dict(AGE_GROUPS)

DAYS_OF_WEEK = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]

MEAL_TYPES = [
    "Breakfast",
    "Mid-morning",
    "Lunch",
    "Evening",
    "Dinner",
]

FOOD_GROUPS = [
    {
        "name": "Cereals & Millets",
        "role": "Energy-giving foods",
        "badge_class": "tag-butter",
        "icon_key": "grains",
        "summary": "Staple grains like rice, wheat, ragi, and jowar give everyday energy for play and learning.",
    },
    {
        "name": "Pulses & Legumes",
        "role": "Body-building foods",
        "badge_class": "tag-peach",
        "icon_key": "pulses",
        "summary": "Lentils, dals, beans, and chana provide plant protein to help growing bodies stay strong.",
    },
    {
        "name": "Vegetables",
        "role": "Protective foods",
        "badge_class": "tag-mint",
        "icon_key": "carrot",
        "summary": "Colourful vegetables and leafy greens add vitamins, minerals, and fibre to daily meals.",
    },
    {
        "name": "Fruits",
        "role": "Protective & fresh foods",
        "badge_class": "tag-coral",
        "icon_key": "fruit",
        "summary": "Seasonal fruits offer natural sweetness, vitamin C, and hydration in soft, safe pieces.",
    },
    {
        "name": "Dairy & Animal-Source",
        "role": "Body-building & bone foods",
        "badge_class": "tag-lavender",
        "icon_key": "dairy",
        "summary": "Milk, curd, paneer, and well-cooked eggs (where eaten) supply protein and calcium.",
    },
    {
        "name": "Nuts, Seeds & Fats",
        "role": "Concentrated energy",
        "badge_class": "tag-teal",
        "icon_key": "seeds",
        "summary": "Finely powdered seeds or nuts and small amounts of oil help make toddler portions energy-rich.",
    },
]
FOOD_GROUP_MAP = {item["name"]: item for item in FOOD_GROUPS}

# NutriPal AI configuration & safety limits
NUTRIPAL_MAX_CHARS = 500
NUTRIPAL_RATE_LIMIT_MAX = 15
NUTRIPAL_RATE_WINDOW_SECONDS = 300

NUTRIPAL_SYSTEM_INSTRUCTION = """You are NutriPal, the friendly food-learning assistant inside NutriCare.
You provide general, age-appropriate food education in simple language.
Use the reviewed NutriCare context supplied with the question when available.
Do not invent menu details, nutrient quantities, medical facts, or source references.
If the supplied context does not answer the question, say that the app does not have verified information and give only simple general educational background where safe.
When referencing weekly menu items marked as Sample Educational Entry, clearly note they are sample educational examples unless verified.
You are not a doctor, dietitian, or health worker.
Never diagnose, assess growth, prescribe a diet, calculate a child's calorie or nutrient needs, recommend supplements or medicines, or advise on allergies, choking emergencies, feeding disorders, poor growth, illness, or special medical diets.
For those topics, politely direct the user to a qualified health professional or appropriate local health worker.
For emergencies, advise seeking emergency medical help immediately.
Do not ask for or process names, photographs, addresses, phone numbers, exact measurements, or identifiable records of children.
Keep answers concise, kind, non-judgemental, and easy to understand. Explain unfamiliar words.
Do not shame users or label foods as morally good/bad. Clearly distinguish general education from personalised advice."""

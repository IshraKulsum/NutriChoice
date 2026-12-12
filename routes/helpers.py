"""Shared route helpers: CSRF, maintainer auth decorator, badges, and week resolution."""

from datetime import date, timedelta
from functools import wraps
import secrets

from flask import flash, redirect, session, url_for

from config import DAYS_OF_WEEK, FOOD_GROUP_MAP


def get_csrf_token() -> str:
    """Create or retrieve the per-session CSRF token."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def admin_required(view_func):
    """Protect maintainer content-management routes behind authenticated session login."""
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            flash("Please sign in as an authorised maintainer to manage content.", "error")
            return redirect(url_for("admin.admin_login"))
        return view_func(*args, **kwargs)
    return wrapped


def get_daily_fact(connection):
    """Select one rotating active daily fact deterministically by calendar day."""
    facts = connection.execute(
        "SELECT * FROM daily_facts WHERE is_active = 1 ORDER BY id"
    ).fetchall()
    if not facts:
        return None
    return facts[date.today().toordinal() % len(facts)]


def parse_group_badges(food_groups_str: str) -> list[dict]:
    """Map comma-separated food group names to consistent UI badge definitions."""
    badges = []
    for raw in (food_groups_str or "").split(","):
        name = raw.strip()
        if name in FOOD_GROUP_MAP:
            badges.append(FOOD_GROUP_MAP[name])
        elif name:
            badges.append({"name": name, "badge_class": "tag-mint"})
    return badges


def parse_food_groups_form(form) -> str:
    """Read multi-checkbox food_groups cleanly (falling back to comma text if supplied)."""
    selected = [g.strip() for g in form.getlist("food_groups") if g.strip()]
    if len(selected) == 1 and "," in selected[0]:
        selected = [part.strip() for part in selected[0].split(",") if part.strip()]
    cleaned = [g for g in selected if g in FOOD_GROUP_MAP]
    return ",".join(dict.fromkeys(cleaned))


def current_monday_iso() -> str:
    """Return ISO YYYY-MM-DD date of the Monday for the current calendar week."""
    today = date.today()
    return (today - timedelta(days=today.weekday())).isoformat()


def today_day_name() -> str:
    """Return weekday name ('Monday'..'Sunday') for the current calendar day."""
    return DAYS_OF_WEEK[date.today().weekday()]

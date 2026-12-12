"""NutriCare Flask application factory and WSGI entry point."""

from datetime import timedelta
import hmac
import logging

from flask import Flask, abort, jsonify, redirect, render_template, request, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

import config
from db import get_backend_name, get_connection
from routes.admin import admin_bp
from routes.children import children_bp
from routes.food import food_bp
from routes.growth_support import growth_support_bp
from routes.helpers import get_csrf_token
from routes.learning import learning_bp
from routes.main import main_bp
from setup_db import ensure_database_seeded

logger = logging.getLogger(__name__)


def create_app(seed_db: bool = True) -> Flask:
    """Create and configure the NutriCare Flask application."""
    flask_app = Flask(__name__)
    # Respect Vercel reverse-proxy headers (client IP and HTTPS protocol) safely.
    flask_app.wsgi_app = ProxyFix(flask_app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
    flask_app.secret_key = config.SECRET_KEY
    flask_app.config["SESSION_COOKIE_HTTPONLY"] = config.SESSION_COOKIE_HTTPONLY
    flask_app.config["SESSION_COOKIE_SAMESITE"] = config.SESSION_COOKIE_SAMESITE
    flask_app.config["SESSION_COOKIE_SECURE"] = config.SESSION_COOKIE_SECURE
    flask_app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=4)

    if seed_db:
        try:
            ensure_database_seeded()
        except Exception:
            logger.exception("Database startup check failed; continuing without overwriting data.")

    @flask_app.context_processor
    def inject_globals():
        return {
            "csrf_token": get_csrf_token,
            "food_groups": config.FOOD_GROUPS,
            "food_group_map": config.FOOD_GROUP_MAP,
            "is_admin": bool(session.get("is_admin")),
        }

    @flask_app.before_request
    def verify_csrf_on_post():
        if request.method != "POST":
            return None
        expected = session.get("_csrf_token", "")
        supplied = request.form.get("csrf_token") or request.headers.get("X-CSRFToken") or ""
        if not expected or not supplied or not hmac.compare_digest(str(expected), str(supplied)):
            if request.path == "/ask-nutripal":
                return jsonify({"error": "Security token expired. Please refresh the page and try again."}), 403
            abort(403)
        return None

    @flask_app.after_request
    def apply_safe_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if config.IS_VERCEL or request.is_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if not request.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "private, no-store")
        return response

    @flask_app.route("/favicon.ico")
    def favicon():
        return redirect(url_for("static", filename="images/favicon.svg"), code=307)

    @flask_app.route("/healthz")
    def healthz():
        engine = get_backend_name()
        try:
            with get_connection() as conn:
                conn.execute("SELECT 1").fetchone()
            return jsonify({"status": "ok", "database": "connected", "engine": engine}), 200
        except Exception:
            logger.exception("Health check database probe failed.")
            return jsonify({"status": "degraded", "database": "unavailable", "engine": engine}), 503

    flask_app.register_blueprint(main_bp)
    flask_app.register_blueprint(children_bp)
    flask_app.register_blueprint(food_bp)
    flask_app.register_blueprint(growth_support_bp)
    flask_app.register_blueprint(learning_bp)
    flask_app.register_blueprint(admin_bp)

    @flask_app.errorhandler(403)
    def forbidden(_err):
        if request.path == "/ask-nutripal":
            return jsonify({"error": "Security check failed. Please refresh and try again."}), 403
        return render_template("errors/403.html", show_floating_chat=False), 403

    @flask_app.errorhandler(404)
    def page_not_found(_err):
        return render_template("errors/404.html", show_floating_chat=False), 404

    @flask_app.errorhandler(405)
    def method_not_allowed(_err):
        if request.path == "/ask-nutripal":
            return jsonify({"error": "Method not allowed. Use POST."}), 405
        return render_template("errors/405.html", show_floating_chat=False), 405

    @flask_app.errorhandler(500)
    def server_error(err):
        logger.exception("Unhandled server error on %s: %s", request.path, err)
        if request.path == "/ask-nutripal":
            return jsonify({"error": "Unexpected server error. Please try again shortly."}), 500
        return render_template("errors/500.html", show_floating_chat=False), 500

    return flask_app


app = create_app(seed_db=True)

if __name__ == "__main__":
    app.run(debug=config.FLASK_DEBUG)

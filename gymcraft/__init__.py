import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import click
from flask import Flask, abort, jsonify, redirect, render_template, request, session, url_for
from flask.sessions import SecureCookieSessionInterface
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

from . import db
from .api import api
from .catalog import load_catalog


class GymcraftSessionInterface(SecureCookieSessionInterface):
    def get_cookie_secure(self, app):
        # Tailscale Serve terminates TLS and marks the request as HTTPS.
        # The proxy header can add Secure, never disable it.
        return (super().get_cookie_secure(app) or request.is_secure
                or request.headers.get("X-Forwarded-Proto") == "https")


def create_app(config=None):
    app = Flask(__name__)
    app.session_interface = GymcraftSessionInterface()
    app.config.from_mapping(
        DATABASE=os.environ.get("GYMCRAFT_DB", "data/gymcraft.sqlite3"),
        TIMEZONE=os.environ.get("GYMCRAFT_TZ", "Africa/Tunis"),
        REQUIRE_LOGIN=os.environ.get("GYMCRAFT_REQUIRE_LOGIN", "1") != "0",
        SESSION_COOKIE_SECURE=os.environ.get("GYMCRAFT_SECURE_COOKIE", "0") == "1",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        MAX_CONTENT_LENGTH=128 * 1024,
        NOW=lambda: datetime.now(timezone.utc),
    )
    if config:
        app.config.update(config)
    app.config["ZONE"] = ZoneInfo(app.config["TIMEZONE"])
    app.extensions["exercises"] = load_catalog()
    path = Path(app.config["DATABASE"])
    path.parent.mkdir(parents=True, exist_ok=True)
    db.initialize(path)
    app.teardown_appcontext(db.close_db)
    with app.app_context(), db.write() as connection:
        secret_key = db.setting(connection, "session_secret")
        if not secret_key:
            secret_key = secrets.token_hex(32)
            db.set_setting(connection, "session_secret", secret_key)
        app.secret_key = secret_key
    app.register_blueprint(api)

    def token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    def store_owner(connection, password):
        owner = {"hash": generate_password_hash(password), "version": secrets.token_hex(16)}
        db.set_setting(connection, "owner", owner)
        db.set_setting(connection, "login_attempts", [])
        return owner

    def sign_in(owner):
        session.clear()
        session.permanent = True
        session["owner_version"] = owner["version"]
        return redirect(url_for("index"))

    @app.before_request
    def protect():
        if request.endpoint in {None, "static", "health"}:
            return
        if request.endpoint not in {"login", "setup"} and app.config["REQUIRE_LOGIN"]:
            owner = db.setting(db.get_db(), "owner")
            if not owner or session.get("owner_version") != owner["version"]:
                if request.path.startswith("/api/"):
                    abort(401, "Sign in to continue.")
                return redirect(url_for("login"))
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
            if not hmac.compare_digest(token().encode(), supplied.encode()):
                abort(403, "Refresh the page and try again.")

    @app.after_request
    def headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Content-Security-Policy",
                                    "default-src 'self'; object-src 'none'; base-uri 'none'; "
                                    "form-action 'self'; frame-ancestors 'none'; style-src 'self'")
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        if request.path.startswith("/api/"):
            return jsonify(error=error.description), error.code
        return render_template("error.html", message=error.description), error.code

    @app.get("/")
    def index():
        return render_template("index.html", csrf=token(), require_login=app.config["REQUIRE_LOGIN"])

    @app.get("/health")
    def health():
        db.get_db().execute("SELECT name FROM settings LIMIT 1").fetchone()
        return {"status": "ok"}

    @app.post("/setup")
    def setup():
        if not app.config["REQUIRE_LOGIN"]:
            return redirect(url_for("index"))
        password = request.form.get("password", "")
        confirmation = request.form.get("confirm_password", "")
        with db.write() as connection:
            if db.setting(connection, "owner"):
                return redirect(url_for("login"))
            if not password or password != confirmation:
                error = "The passwords did not match." if password else "Enter a password."
                return render_template("login.html", csrf=token(), owner=None, error=error), 400
            owner = store_owner(connection, password)
        return sign_in(owner)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not app.config["REQUIRE_LOGIN"]:
            return redirect(url_for("index"))
        owner = db.setting(db.get_db(), "owner")
        if owner and session.get("owner_version") == owner["version"]:
            return redirect(url_for("index"))
        error = None
        if request.method == "POST" and owner:
            password = request.form.get("password", "")
            now = int(app.config["NOW"]().timestamp())
            with db.write() as connection:
                owner = db.setting(connection, "owner")
                attempts = db.setting(connection, "login_attempts", [])
                attempts = [seen for seen in attempts if now - seen < 60]
                if len(attempts) >= 8:
                    error = "Too many attempts. Try again in a minute."
                elif check_password_hash(owner["hash"], password):
                    db.set_setting(connection, "login_attempts", [])
                    return sign_in(owner)
                else:
                    db.set_setting(connection, "login_attempts", [*attempts, now])
                    error = "That password did not match."
        return render_template("login.html", csrf=token(), owner=owner, error=error), 401 if error else 200

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.cli.command("owner-password")
    @click.password_option(confirmation_prompt=True)
    def owner_password(password):
        """Set or rotate the single-owner login password."""
        if not password:
            raise click.UsageError("Enter a password.")
        with db.write() as connection:
            store_owner(connection, password)
        click.echo("Owner password saved.")

    return app

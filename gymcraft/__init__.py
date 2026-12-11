import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import click
from flask import Flask, abort, g, jsonify, make_response, redirect, render_template, request, session, url_for
from flask.sessions import SecureCookieSessionInterface
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

from . import db, public_access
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
        PUBLIC_ORIGIN=os.environ.get("GYMCRAFT_PUBLIC_ORIGIN", ""),
        SESSION_COOKIE_SECURE=os.environ.get("GYMCRAFT_SECURE_COOKIE", "0") == "1",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        MAX_CONTENT_LENGTH=128 * 1024,
        NOW=lambda: datetime.now(timezone.utc),
    )
    if config:
        app.config.update(config)
    public_origin = public_access.configure(app)
    owner_setting = "public_owner" if public_origin else "owner"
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
        db.set_setting(connection, owner_setting, owner)
        if public_origin:
            connection.execute("DELETE FROM public_sessions")
            connection.execute("DELETE FROM public_login_attempts")
        else:
            db.set_setting(connection, "login_attempts", [])
        return owner

    def now_seconds():
        return int(app.config["NOW"]().timestamp())

    def authenticated(connection, owner):
        if not owner or session.get("owner_version") != owner["version"]:
            return False
        return not public_origin or public_access.session_is_active(connection, now_seconds())

    def sign_in(owner, connection=None):
        session.clear()
        session.permanent = True
        session["owner_version"] = owner["version"]
        if public_origin:
            lifetime = int(app.permanent_session_lifetime.total_seconds())
            public_access.start_session(connection, now_seconds(), lifetime)
        return redirect(url_for("index"))

    @app.before_request
    def protect():
        public_access.check_request(public_origin)
        if public_origin and request.endpoint == "setup":
            abort(404)
        if request.endpoint in {None, "static", "health"}:
            return
        if request.endpoint not in {"login", "setup"} and app.config["REQUIRE_LOGIN"]:
            connection = db.get_db()
            if not authenticated(connection, db.setting(connection, owner_setting)):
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
        if getattr(g, "public_https", False):
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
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
        connection = db.get_db()
        owner = db.setting(connection, owner_setting)
        if public_origin and not owner:
            abort(503, "The owner needs to finish login setup on the server.")
        if authenticated(connection, owner):
            return redirect(url_for("index"))
        error = None
        status = 200
        if request.method == "POST" and owner:
            password = request.form.get("password", "")
            now = now_seconds()
            key = public_access.client_key(app.secret_key) if public_origin else None
            with db.write() as connection:
                owner = db.setting(connection, owner_setting)
                attempts = (public_access.get_attempts(connection, key, now) if key
                            else db.setting(connection, "login_attempts", []))
                attempts = [seen for seen in attempts if now - seen < 60]
                if len(attempts) >= 8:
                    error = "Too many attempts. Try again in a minute."
                    status = 429
                else:
                    valid = check_password_hash(owner["hash"], password)
                    attempts = [] if valid else [*attempts, now]
                    if key:
                        public_access.remember_attempts(connection, key, attempts)
                    else:
                        db.set_setting(connection, "login_attempts", attempts)
                    if valid:
                        return sign_in(owner, connection)
                    status = 401
                    error = "That password did not match."
        response = make_response(render_template("login.html", csrf=token(), owner=owner, error=error), status)
        if status == 429:
            response.headers["Retry-After"] = "60"
        return response

    @app.post("/logout")
    def logout():
        if public_origin:
            with db.write() as connection:
                connection.execute("DELETE FROM public_sessions WHERE token_hash = ?", (public_access.session_digest(),))
        session.clear()
        return redirect(url_for("login"))

    @app.cli.command("owner-password")
    @click.option("--generate", is_flag=True, help="Generate a random owner password.")
    @click.option("--password", hide_input=True)
    def owner_password(generate, password):
        """Set or rotate the single-owner login password."""
        if generate and password is not None:
            raise click.UsageError("Choose either --generate or --password.")
        if public_origin and password is not None:
            raise click.UsageError("Enter your public password at the prompt or use --generate.")
        if generate:
            password = secrets.token_urlsafe(24)
        elif password is None:
            password = click.prompt("Password", hide_input=True, confirmation_prompt=True)
        if not password:
            raise click.UsageError("Enter a password.")
        if public_origin and len(password) < 16:
            raise click.UsageError("Use at least 16 characters for public access.")
        with db.write() as connection:
            store_owner(connection, password)
        if generate:
            click.echo(f"Owner password: {password}")
        click.echo("Owner password saved.")

    return app

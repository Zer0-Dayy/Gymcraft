import hashlib
import hmac
import ipaddress
import json
import secrets
from urllib.parse import urlsplit

from flask import abort, g, request, session


def configure(app):
    value = app.config["PUBLIC_ORIGIN"]
    if not value:
        return ""
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.path not in ("", "/") or url.query or url.fragment or url.port == 0):
        raise ValueError("GYMCRAFT_PUBLIC_ORIGIN must be a single HTTPS origin.")
    authority = url.netloc.lower().removesuffix(":443")
    app.config.update(
        REQUIRE_LOGIN=True,
        SESSION_COOKIE_NAME="__Host-gymcraft",
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_DOMAIN=None,
        SESSION_COOKIE_PATH="/",
        SESSION_REFRESH_EACH_REQUEST=False,
    )
    return f"https://{authority}"


def check_request(origin):
    if not origin:
        if request.headers.get("Tailscale-Funnel-Request"):
            abort(403, "Public access is disabled.")
        return
    proxy_host = request.headers.get("X-Forwarded-Host", "")
    if request.endpoint == "health" and request.remote_addr in {"127.0.0.1", "::1"} and not proxy_host:
        return
    host = proxy_host if request.headers.get("X-Forwarded-Proto") == "https" else ""
    if not host and request.is_secure:
        host = request.host
    if (f"https://{host.lower().removesuffix(':443')}" != origin
            or f"https://{request.host.lower().removesuffix(':443')}" != origin):
        abort(421, "Open Gymcraft at its configured HTTPS address.")
    g.public_https = True


def client_key(secret):
    try:
        address = str(ipaddress.ip_address(request.headers.get("X-Forwarded-For", "")))
    except ValueError:
        address = request.remote_addr or "unknown"
    return hmac.digest(secret.encode(), address.encode(), "sha256").hex()


def get_attempts(connection, key, now):
    connection.execute("DELETE FROM public_login_attempts WHERE expires_at <= ?", (now,))
    row = connection.execute("SELECT attempts FROM public_login_attempts WHERE client = ?", (key,)).fetchone()
    return json.loads(row["attempts"]) if row else []


def remember_attempts(connection, key, attempts):
    if not attempts:
        connection.execute("DELETE FROM public_login_attempts WHERE client = ?", (key,))
        return
    connection.execute(
        """INSERT INTO public_login_attempts VALUES (?, ?, ?)
           ON CONFLICT(client) DO UPDATE SET attempts = excluded.attempts, expires_at = excluded.expires_at""",
        (key, json.dumps(attempts), attempts[-1] + 60),
    )


def session_digest():
    token = session.get("public_session")
    return hashlib.sha256(token.encode()).hexdigest() if token else None


def start_session(connection, now, lifetime):
    session["public_session"] = secrets.token_urlsafe(32)
    connection.execute("DELETE FROM public_sessions WHERE expires_at <= ?", (now,))
    connection.execute("INSERT INTO public_sessions VALUES (?, ?)", (session_digest(), now + lifetime))


def session_is_active(connection, now):
    return connection.execute("SELECT 1 FROM public_sessions WHERE token_hash = ? AND expires_at > ?",
                              (session_digest(), now)).fetchone() is not None

from http.cookies import SimpleCookie

import pytest
from test_security_phase1 import HEADERS, exchange
from test_security_phase1 import auth_app as auth_app

from app.core.config import get_settings
from app.modules.auth.browser_session import _firebase_sessions, _firebase_value


def cookie(headers):
    parsed = SimpleCookie()
    parsed.load(headers[b"set-cookie"].decode())
    assert set(parsed) == {"__session"}
    return "__session=" + parsed["__session"].value


def test_firebase_preserves_both_scopes_and_logout_only_revokes_the_selected_session(auth_app, monkeypatch):
    app, service = auth_app
    monkeypatch.setattr(get_settings(), "auth_cookie_transport", "firebase")
    status, headers, payload = exchange(
        app, "POST", "/api/auth/login", HEADERS, {"email": "client@example.test", "password": "Original1#"}
    )
    assert status == 200 and payload["token"] == ""
    value = cookie(headers)
    assert b"HttpOnly" in headers[b"set-cookie"] and b"Secure" in headers[b"set-cookie"]
    assert b"SameSite=lax" in headers[b"set-cookie"]
    status, headers, payload = exchange(
        app,
        "POST",
        "/api/admin/auth/login",
        {**HEADERS, "cookie": value, "x-nuvly-auth-scope": "internal"},
        {"email": "admin@example.test", "password": "Original1#"},
    )
    assert status == 200 and payload["token"] == ""
    value = cookie(headers)
    customer = {**HEADERS, "cookie": value}
    internal = {**customer, "x-nuvly-auth-scope": "internal"}
    assert exchange(app, "GET", "/api/auth/me", customer)[0] == 200
    assert exchange(app, "GET", "/api/auth/me", internal)[0] == 200
    status, headers, _ = exchange(app, "POST", "/api/auth/logout", internal, {})
    assert status == 200
    retained = cookie(headers)
    assert exchange(app, "GET", "/api/auth/me", {**customer, "cookie": retained})[0] == 200
    assert exchange(app, "GET", "/api/auth/me", {**internal, "cookie": retained})[0] == 401
    # The original browser cookie cannot revive the revoked server session.
    assert exchange(app, "GET", "/api/auth/me", internal)[0] == 401
    status, headers, _ = exchange(app, "POST", "/api/auth/logout", {**customer, "cookie": retained}, {})
    assert status == 200 and b"Max-Age=0" in headers[b"set-cookie"]


def test_modifying_the_envelope_never_changes_server_authorization(auth_app, monkeypatch):
    from starlette.requests import Request

    app, _ = auth_app
    monkeypatch.setattr(get_settings(), "auth_cookie_transport", "firebase")
    status, headers, _ = exchange(
        app,
        "POST",
        "/api/admin/auth/login",
        {**HEADERS, "x-nuvly-auth-scope": "internal"},
        {"email": "admin@example.test", "password": "Original1#"},
    )
    assert status == 200
    raw = cookie(headers)
    request = Request({"type": "http", "headers": [(b"cookie", raw.encode())]})
    token = _firebase_sessions(request)["internal"]
    forged = "__session=" + _firebase_value({"customer": token})
    assert exchange(app, "GET", "/api/auth/me", {**HEADERS, "cookie": forged})[0] == 403
    assert (
        exchange(app, "POST", "/api/auth/logout", {**HEADERS, "cookie": forged, "origin": "https://evil.test"}, {})[0]
        == 403
    )


@pytest.mark.parametrize(
    "value",
    ["invalid", "a" * 3000, _firebase_value({"customer": "not-a-valid-token"}), _firebase_value({"admin": "x" * 64})],
)
def test_malformed_firebase_cookie_fails_closed(auth_app, monkeypatch, value):
    app, _ = auth_app
    monkeypatch.setattr(get_settings(), "auth_cookie_transport", "firebase")
    assert exchange(app, "GET", "/api/auth/me", {**HEADERS, "cookie": "__session=" + value})[0] == 401

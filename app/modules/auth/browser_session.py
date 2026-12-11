"""Opaque browser sessions. Custom headers and exact origins protect cookie auth."""

import base64
import json
import re
from datetime import datetime, timezone

from fastapi import Request, Response

from app.core.config import get_settings
from app.core.errors import NuvlyError


def require_browser_origin(request: Request) -> None:
    origin = request.headers.get("origin", "")
    if not origin or origin == "null" or origin not in get_settings().cors_origin_list:
        raise NuvlyError("Origen de autenticación no permitido.", 403, "AUTH_ORIGIN_FORBIDDEN")


def cookie_name(scope: str) -> str:
    if get_settings().auth_cookie_transport == "firebase":
        return "__session"
    return f"nuvly_{scope}_session"


def _firebase_sessions(request: Request) -> dict[str, str]:
    """A transport envelope, never a source of identity or authorization claims."""
    raw = request.cookies.get("__session", "")
    if not raw or len(raw) > 2048:
        return {}
    try:
        sessions = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True))
        if not isinstance(sessions, dict) or any(
            key not in {"customer", "internal"}
            or not isinstance(token, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{16,512}", token)
            for key, token in sessions.items()
        ):
            return {}
        return sessions
    except ValueError, UnicodeError:
        return {}


def _firebase_value(sessions: dict[str, str]) -> str:
    return base64.urlsafe_b64encode(json.dumps(sessions, separators=(",", ":")).encode()).decode().rstrip("=")


def browser_scope(request: Request) -> str:
    scope = request.headers.get("x-nuvly-auth-scope", "")
    if scope not in {"customer", "internal"}:
        raise NuvlyError("Scope de autenticación requerido.", 403, "AUTH_SCOPE_REQUIRED")
    return scope


def cookie_token(request: Request) -> str | None:
    # Cookies alone never authorize a request. The custom header forces a CORS
    # preflight cross-origin; writes additionally require an exact trusted Origin.
    scope = browser_scope(request)
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD", "OPTIONS"} or origin is not None:
        require_browser_origin(request)
    if get_settings().auth_cookie_transport == "firebase":
        return _firebase_sessions(request).get(scope)
    return request.cookies.get(cookie_name(scope))


def _cookie_options() -> dict:
    settings = get_settings()
    secure = settings.app_env not in {"development", "test"}
    same_origin = settings.auth_cookie_transport == "firebase"
    return dict(
        httponly=True,
        secure=secure,
        samesite="none" if secure and not same_origin else "lax",
        path=settings.api_prefix or "/",
    )


def browser_session_response(request: Request, response: Response, session: dict) -> dict:
    if request.headers.get("x-nuvly-session-mode") != "cookie":
        return session  # Explicit bearer API clients remain supported.
    require_browser_origin(request)
    scope = browser_scope(request)
    if scope != session["authScope"]:
        raise NuvlyError("Scope de autenticación inválido.", 403, "AUTH_SCOPE_FORBIDDEN")
    expires = datetime.fromisoformat(session["expiresAt"].replace("Z", "+00:00"))
    value = session["token"]
    if get_settings().auth_cookie_transport == "firebase":
        sessions = _firebase_sessions(request)
        sessions[scope] = value
        value = _firebase_value(sessions)
    response.set_cookie(
        cookie_name(scope),
        value,
        expires=expires,
        max_age=max(0, int((expires - datetime.now(timezone.utc)).total_seconds())),
        **_cookie_options(),
    )
    response.headers["Cache-Control"] = "no-store"
    return {**session, "token": "", "sessionKind": "cookie"}


def clear_browser_session(request: Request, response: Response) -> None:
    scope = browser_scope(request)
    sessions = _firebase_sessions(request) if get_settings().auth_cookie_transport == "firebase" else {}
    sessions.pop(scope, None)
    if sessions:
        # Cookie retention never extends a server-side session's expiry/revocation.
        response.set_cookie(
            "__session",
            _firebase_value(sessions),
            max_age=get_settings().auth_session_ttl_days * 86400,
            **_cookie_options(),
        )
    else:
        response.delete_cookie(cookie_name(scope), **_cookie_options())
    response.headers["Cache-Control"] = "no-store"

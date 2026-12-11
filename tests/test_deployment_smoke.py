import json

import pytest

from app.operations.deployment_smoke import run, validate_origin


class Response:
    def __init__(self, status, payload, mime="application/json", **headers):
        self.status_code = status
        self.headers = {"content-type": mime, "x-content-type-options": "nosniff", **headers}
        self.body = payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def iter_content(self, _):
        yield self.body


class Session:
    def __init__(self, overrides=None):
        self.overrides = overrides or {}
        self.urls = []

    def get(self, url, **options):
        assert options == {"timeout": (5, 12), "allow_redirects": False, "stream": True}
        self.urls.append(url)
        path = url.removeprefix("https://staging.test")
        if path in self.overrides:
            result = self.overrides[path]
            if isinstance(result, Exception):
                raise result
            return result
        if path == "/api/health":
            return Response(200, {"status": "ready", "database": "ok"})
        if path == "/api/health/live":
            return Response(200, {"status": "alive"})
        if path == "/api/auth/me":
            return Response(401, {"error": {"code": "UNAUTHORIZED"}}, **{"cache-control": "no-store"})
        if "-templates" in path:
            return Response(200, [])
        if path.startswith("/api/public/"):
            return Response(200, {"snapshot": {"title": "Public synthetic fixture"}})
        if path.endswith("missing.js"):
            return Response(404, "missing", "text/plain")
        return Response(200, '<html><div id="app"></div></html>', "text/html")


@pytest.mark.parametrize(
    "origin",
    ["http://staging.test", "https://user:secret@staging.test", "https://x.test/api", "https://x.test?token=secret"],
)
def test_smoke_rejects_unsafe_origins_before_network(origin):
    session = Session()
    with pytest.raises(ValueError):
        run(origin, session=session)
    assert not session.urls


def test_http_exception_only_allows_explicit_loopback():
    assert validate_origin("http://127.0.0.1:8080", True) == "http://127.0.0.1:8080"
    with pytest.raises(ValueError):
        validate_origin("http://remote.test", True)


def test_smoke_checks_http_contracts_and_both_publications_without_writes():
    session = Session()
    result = run("https://staging.test", website="synthetic-web", invitation="synthetic-invitation", session=session)
    assert result["passed"]
    assert len(result["checks"]) == 13
    assert "save" in result["notExecuted"] and "browserRendering" in result["notExecuted"]
    assert len(session.urls) == 13


@pytest.mark.parametrize(
    "path,response",
    [
        ("/api/health", Response(200, {"status": "ready", "database": "error"})),
        ("/api/health", Response(503, {"secret": "PRIVATE_CANARY"})),
        ("/api/health", Response(200, '<div id="app"></div>', "text/html")),
        ("/api/health", Response(200, "malformed JSON")),
        ("/login", Response(302, "PRIVATE_CANARY", "text/html", location="https://private.test?token=secret")),
        ("/assets/nuvly-smoke-missing.js", Response(200, '<div id="app"></div>', "text/html")),
        ("/api/auth/me", Response(200, {"email": "PRIVATE_CANARY"})),
        ("/api/auth/me", Response(401, {"error": {}}, **{"cache-control": "public"})),
        ("/api/public/website-templates?limit=1", Response(200, {"error": "PRIVATE_CANARY"})),
        ("/api/health", OSError("mongodb://PRIVATE_CANARY@private-host")),
    ],
)
def test_smoke_fails_closed_and_does_not_record_bodies_or_sensitive_errors(path, response):
    result = run("https://staging.test", session=Session({path: response}))
    assert not result["passed"]
    assert "PRIVATE_CANARY" not in json.dumps(result)
    assert "private-host" not in json.dumps(result)

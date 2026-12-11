"""Small read-only HTTP checks; never log bodies, credentials or redirect URLs."""

import ipaddress
from urllib.parse import quote, urlsplit

import requests


def validate_origin(value, allow_local_http=False):
    parsed = urlsplit(value)
    local = parsed.hostname == "localhost"
    try:
        local = local or ipaddress.ip_address(parsed.hostname or "").is_loopback
    except ValueError:
        pass
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or not (parsed.scheme == "https" or (allow_local_http and local and parsed.scheme == "http"))
    ):
        raise ValueError("HTTPS_ORIGIN_REQUIRED")
    return value.rstrip("/")


def run(frontend, backend=None, *, allow_local_http=False, website=None, invitation=None, session=None):
    frontend = validate_origin(frontend, allow_local_http)
    backend = validate_origin(backend or frontend, allow_local_http)
    checks = {}
    owned = session is None
    session = session or requests.Session()

    def check(name, origin, path, expected, predicate, *, private=False):
        try:
            with session.get(origin + path, timeout=(5, 12), allow_redirects=False, stream=True) as response:
                body = bytearray()
                for chunk in response.iter_content(65536):
                    body.extend(chunk)
                    if len(body) > 2 * 1024 * 1024:
                        raise ValueError("RESPONSE_TOO_LARGE")
                content_type = response.headers.get("content-type", "").lower()
                ok = response.status_code == expected and predicate(bytes(body), content_type)
                if private:
                    ok = ok and "no-store" in response.headers.get("cache-control", "").lower()
                ok = ok and response.headers.get("x-content-type-options", "").lower() == "nosniff"
                checks[name] = {"status": "passed" if ok else "failed", "httpStatus": response.status_code}
        except Exception as error:
            checks[name] = {"status": "failed", "errorType": type(error).__name__}

    def json_matches(predicate):
        import json

        return lambda body, mime: "application/json" in mime and predicate(json.loads(body))

    def html(body, mime):
        return "text/html" in mime and b'id="app"' in body

    try:
        for name, path in (
            ("frontend", "/"),
            ("catalogRoute", "/catalogo/webs"),
            ("invitationCatalogRoute", "/catalogo/invitaciones"),
            ("loginRoute", "/login"),
            ("editorRoute", "/editor"),
        ):
            check(name, frontend, path, 200, html)
        check("missingAsset", frontend, "/assets/nuvly-smoke-missing.js", 404, lambda *_: True)
        check("liveness", backend, "/api/health/live", 200, json_matches(lambda p: p.get("status") == "alive"))
        check(
            "readiness",
            backend,
            "/api/health",
            200,
            json_matches(lambda p: p.get("status") == "ready" and p.get("database") == "ok"),
        )
        for kind in ("website", "invitation"):
            check(
                kind + "Templates",
                backend,
                f"/api/public/{kind}-templates?limit=1",
                200,
                json_matches(lambda p: isinstance(p, list)),
            )
        check(
            "anonymousSession",
            backend,
            "/api/auth/me",
            401,
            json_matches(lambda p: isinstance(p.get("error"), dict)),
            private=True,
        )
        for kind, slug in (("website", website), ("invitation", invitation)):
            if slug:
                check(
                    kind + "Publication",
                    backend,
                    f"/api/public/{kind}s/{quote(slug, safe='')}",
                    200,
                    json_matches(lambda p: isinstance(p.get("snapshot"), dict)),
                )
    finally:
        if owned:
            session.close()
    return {
        "mode": "read-only-http",
        "checks": checks,
        "passed": all(item["status"] == "passed" for item in checks.values()),
        "notExecuted": ["authenticatedEditor", "save", "upload", "publish", "restart", "restore", "browserRendering"],
    }

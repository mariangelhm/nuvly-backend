import json
import logging
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from test_security_phase1 import exchange

from app.core.config import get_settings
from app.core.logging import JsonFormatter
from app.core.request_context import RequestContextMiddleware, request_id
from app.modules.media import service
from app.modules.media.storage import write_immutable


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_deployed_environment_cannot_default_to_the_development_database(monkeypatch, environment):
    from pydantic import ValidationError

    from app.core.config import Settings

    monkeypatch.delenv("MONGODB_DB_NAME", raising=False)
    options = dict(
        _env_file=None,
        MONGODB_URI="mongodb://offline",
        APP_ENV=environment,
        PUBLIC_BASE_URL="https://synthetic.test",
        FRONTEND_PUBLIC_BASE_URL="https://synthetic.test",
        CORS_ORIGINS="https://synthetic.test",
    )
    with pytest.raises(ValidationError, match="explicit database"):
        Settings(**options)
    with pytest.raises(ValidationError, match="explicit database"):
        Settings(**options, MONGODB_DB_NAME="nuvly_dev")


def test_pool_initialization_is_shared_across_request_threads(monkeypatch):
    from time import sleep

    from app.core import database

    observed = []
    client = object()

    def connect(*args, **options):
        sleep(0.01)
        observed.append(options)
        return client

    monkeypatch.setattr(database, "_client", None)
    monkeypatch.setattr(database, "MongoClient", connect)
    with ThreadPoolExecutor(max_workers=16) as pool:
        assert all(result is client for result in pool.map(lambda _: database.get_client(), range(32)))
    assert len(observed) == 1 and observed[0]["minPoolSize"] == 0


def test_mounted_storage_preserves_immutable_content_across_application_directories(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "media_storage_backend", "gcsfuse")
    monkeypatch.setattr(settings, "media_storage_root", str(tmp_path / "mounted-bucket"))
    monkeypatch.setattr(settings, "media_storage_durable", True)
    monkeypatch.setattr(service, "STATIC_DIR", tmp_path / "revision-one")
    service.ensure_static_directories()
    destination = service.media_upload_root() / "_private/fixture/original.pdf"
    write_immutable(destination, b"synthetic-pdf")
    monkeypatch.setattr(service, "STATIC_DIR", tmp_path / "revision-two")
    service.ensure_static_directories()
    write_immutable(destination, b"synthetic-pdf")
    with pytest.raises(Exception, match="anterior"):
        write_immutable(destination, b"different-content")
    assert destination.read_bytes() == b"synthetic-pdf"
    assert not list(destination.parent.glob("*.tmp"))


def test_gcs_mount_cannot_silently_fall_back_to_ephemeral_storage(monkeypatch):
    monkeypatch.setattr(
        service,
        "get_settings",
        lambda: SimpleNamespace(media_storage_backend="gcsfuse", media_storage_root=None, media_storage_durable=False),
    )
    with pytest.raises(RuntimeError, match="GCS FUSE"):
        service.ensure_static_directories()


def test_deployed_gcs_mode_rejects_a_regular_ephemeral_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(
        service,
        "get_settings",
        lambda: SimpleNamespace(
            app_env="staging",
            media_storage_backend="gcsfuse",
            media_storage_root=str(tmp_path),
            media_storage_durable=True,
        ),
    )
    with pytest.raises(RuntimeError, match="ephemeral fallback is disabled"):
        service.ensure_static_directories()


def test_json_logs_redact_sensitive_inputs_and_keep_correlation():
    context = request_id.set("synthetic-correlation")
    try:
        record = logging.LogRecord(
            "fixture", logging.ERROR, "test", 1, "token=PRIVATE_CANARY", (), (OSError, OSError("PRIVATE_CANARY"), None)
        )
        payload = json.loads(JsonFormatter("%(message)s").format(record))
    finally:
        request_id.reset(context)
    assert payload["severity"] == "ERROR" and payload["requestId"] == "synthetic-correlation"
    assert "PRIVATE_CANARY" not in json.dumps(payload)


def test_request_correlation_does_not_log_private_paths_or_queries(caplog):
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)

    @app.get("/private/{identifier}")
    def endpoint(identifier: str):
        return {"ok": True}

    with caplog.at_level(logging.INFO):
        status, headers, _ = exchange(app, "GET", "/private/PRIVATE_CANARY?token=PRIVATE_CANARY")
    assert status == 200 and len(headers[b"x-request-id"]) == 32
    assert "PRIVATE_CANARY" not in caplog.text
    assert caplog.records[-1].route == "/private/{identifier}"
    assert request_id.get() is None


def test_handled_errors_use_route_templates_without_recording_private_identifiers(caplog):
    from app.core.errors import NuvlyError, register_exception_handlers

    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    @app.get("/private/{identifier}")
    def endpoint(identifier: str):
        raise NuvlyError("Unavailable", 404, "NOT_FOUND")

    with caplog.at_level(logging.INFO):
        status, headers, _ = exchange(app, "GET", "/private/PRIVATE_CANARY?token=PRIVATE_CANARY")
    assert status == 404 and len(headers[b"x-request-id"]) == 32
    assert "PRIVATE_CANARY" not in caplog.text
    assert "/private/{identifier}" in caplog.text


def test_deployed_urls_and_redirects_use_configured_https_origin_without_trusting_forwarded_headers():
    from fastapi import Request

    from app.core.public_origin import PublicOriginMiddleware

    app = FastAPI()
    app.add_middleware(PublicOriginMiddleware, origin="https://canonical.test")

    @app.get("/folder/")
    def endpoint(request: Request):
        return {"base": str(request.base_url), "client": request.client.host}

    forged = {
        "host": "evil.test",
        "x-forwarded-host": "evil.test",
        "x-forwarded-proto": "http",
        "x-forwarded-for": "1.2.3.4",
    }
    status, headers, _ = exchange(app, "GET", "/folder", forged)
    assert status == 307 and headers[b"location"] == b"https://canonical.test/folder/"
    status, _, payload = exchange(app, "GET", "/folder/", forged)
    assert status == 200 and payload == {"base": "https://canonical.test/", "client": "test"}


def test_unexpected_errors_keep_correlation_after_the_request_context_unwinds(caplog):
    import asyncio

    from test_error_handlers import _build_request

    from app.core.errors import handle_unexpected_error

    request = _build_request()
    request.scope["nuvly_request_id"] = "synthetic-correlation"
    with caplog.at_level(logging.ERROR):
        response = asyncio.run(handle_unexpected_error(request, OSError("PRIVATE_CANARY")))
    assert response.headers["X-Request-ID"] == "synthetic-correlation"
    payload = json.loads(JsonFormatter("%(message)s").format(caplog.records[-1]))
    assert payload["requestId"] == "synthetic-correlation"
    assert "PRIVATE_CANARY" not in json.dumps(payload)

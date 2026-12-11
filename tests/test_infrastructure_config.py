import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from test_security_phase1 import exchange

from app.core.config import Settings
from app.core.security_headers import SecurityHeadersMiddleware
from app.modules.health import routes as health


@pytest.mark.parametrize("environment", ["staging", "uat"])
@pytest.mark.parametrize("options", [{"PAYMENTS_ENVIRONMENT": "production"}, {"PAYMENTS_PRODUCTION_ENABLED": True}])
def test_staging_cannot_enable_real_payments(environment, options):
    with pytest.raises(ValidationError, match="integration payments"):
        Settings(
            _env_file=None,
            MONGODB_URI="mongodb://offline",
            APP_ENV=environment,
            MONGODB_DB_NAME="synthetic_staging_database",
            PUBLIC_BASE_URL="https://staging.test",
            FRONTEND_PUBLIC_BASE_URL="https://staging.test",
            CORS_ORIGINS="https://staging.test",
            **options,
        )


def test_liveness_is_independent_of_unavailable_database(monkeypatch):
    def fail():
        raise AssertionError("Liveness must not query MongoDB")

    monkeypatch.setattr(health, "ping_database", fail)
    app = FastAPI()
    app.include_router(health.router, prefix="/api")
    status, headers, payload = exchange(app, "GET", "/api/health/live")
    assert status == 200 and payload == {"status": "alive"}
    assert headers[b"cache-control"] == b"no-store"


def test_invalid_environment_traceback_does_not_expose_configuration_inputs(monkeypatch):
    import traceback

    from pydantic import BaseModel

    from app.core import config

    class InvalidConfig(BaseModel):
        port: int

    def fail():
        return InvalidConfig(port="PRIVATE_CONFIGURATION_CANARY")

    monkeypatch.setattr(config, "Settings", fail)
    with pytest.raises(RuntimeError, match="port") as error:
        config.get_settings.__wrapped__()
    rendered = "".join(traceback.format_exception(error.value))
    assert "PRIVATE_CONFIGURATION_CANARY" not in rendered


def test_editable_resources_and_snapshots_have_unique_persistent_ids_without_dropping_indexes(monkeypatch):
    from app.core import database

    created = {}

    class Collection:
        def __init__(self, name):
            self.name = name

        def create_index(self, keys, **options):
            created.setdefault(self.name, []).append((keys, options))

        def drop_index(self, *_):
            pytest.fail("Infrastructure correction must not drop existing indexes")

    class Database:
        def __getattr__(self, name):
            return Collection(name)

    monkeypatch.setattr(database, "get_database", Database)
    database.create_indexes()
    for name in (
        "customer_websites",
        "customer_invitations",
        "website_templates",
        "invitation_templates",
        "customer_website_snapshots",
        "customer_invitation_snapshots",
        "website_template_snapshots",
        "invitation_template_snapshots",
    ):
        assert ([("id", 1)], {"unique": True}) in created[name]


@pytest.mark.parametrize(
    "environment,path,noindex",
    [
        ("staging", "/api/public/websites/synthetic", True),
        ("uat", "/static/uploads/synthetic.jpg", True),
        ("production", "/api/auth/me", True),
        ("production", "/api/public/websites/synthetic", False),
    ],
)
def test_private_and_staging_responses_prevent_indexing_without_hiding_public_production(environment, path, noindex):
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware, api_prefix="/api", app_env=environment)
    _, headers, _ = exchange(app, "GET", path)
    assert (b"noindex" in headers.get(b"x-robots-tag", b"")) is noindex

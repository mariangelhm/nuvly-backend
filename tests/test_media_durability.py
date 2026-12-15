from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.modules.media import service


@pytest.mark.parametrize("root,durable", [(None, False), ("relative/path", True), (None, True)])
@pytest.mark.parametrize("environment", ["production", "staging", "uat"])
def test_production_refuses_unconfigured_durable_storage(monkeypatch, root, durable, environment):
    monkeypatch.setattr(
        service,
        "get_settings",
        lambda: SimpleNamespace(app_env=environment, media_storage_root=root, media_storage_durable=durable),
    )
    with pytest.raises(RuntimeError, match="durable volume"):
        service.ensure_static_directories()


def test_media_survives_a_new_application_directory(monkeypatch, tmp_path):
    root = tmp_path / "mounted-volume"
    settings = SimpleNamespace(app_env="production", media_storage_root=str(root), media_storage_durable=True)
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    monkeypatch.setattr(service, "STATIC_DIR", tmp_path / "deployment-one")
    service.ensure_static_directories()
    asset = service.ensure_upload_directory("customer_website") / "asset.png"
    asset.write_bytes(b"synthetic-image-canary")
    monkeypatch.setattr(service, "STATIC_DIR", tmp_path / "deployment-two")
    service.ensure_static_directories()
    assert (service.ensure_upload_directory("customer_website") / "asset.png").read_bytes() == b"synthetic-image-canary"


def ephemeral_settings(tmp_path, **overrides):
    options = dict(
        _env_file=None,
        MONGODB_URI="mongodb://offline",
        MONGODB_DB_NAME="offline_tests",
        APP_ENV="production",
        PUBLIC_BASE_URL="https://api.synthetic.test",
        FRONTEND_PUBLIC_BASE_URL="https://synthetic.test",
        CORS_ORIGINS="https://synthetic.test",
        MEDIA_STORAGE_BACKEND="filesystem",
        MEDIA_STORAGE_ROOT=str(tmp_path / "ephemeral"),
        MEDIA_STORAGE_DURABLE=False,
        MEDIA_ALLOW_EPHEMERAL_FOR_TESTING=True,
        PAYMENTS_ENVIRONMENT="integration",
        PAYMENTS_PRODUCTION_ENABLED=False,
    )
    return Settings(**(options | overrides))


def test_free_hosting_opt_in_keeps_secure_environment_and_does_not_claim_durability(monkeypatch, tmp_path):
    settings = ephemeral_settings(tmp_path)
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    monkeypatch.setattr(service, "STATIC_DIR", tmp_path / "static")
    service.ensure_static_directories()
    assert service.media_upload_root().is_dir()
    assert settings.app_env == "production"
    assert settings.media_storage_durable is False
    assert settings.auth_cookie_transport == "native"


@pytest.mark.parametrize(
    "overrides",
    [
        {"PAYMENTS_PRODUCTION_ENABLED": True},
        {"PAYMENTS_ENVIRONMENT": "production"},
        {"MEDIA_STORAGE_DURABLE": True},
        {"MEDIA_STORAGE_BACKEND": "gcsfuse"},
    ],
)
def test_free_hosting_cannot_enable_real_payments_or_claim_durable_storage(tmp_path, overrides):
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="Ephemeral testing requires"):
        ephemeral_settings(tmp_path, **overrides)


@pytest.mark.parametrize("root", [None, "relative/path"])
def test_free_hosting_requires_an_explicit_absolute_directory(monkeypatch, tmp_path, root):
    settings = ephemeral_settings(tmp_path, MEDIA_STORAGE_ROOT=root)
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    with pytest.raises(RuntimeError, match="durable volume"):
        service.ensure_static_directories()


def test_free_hosting_opt_in_can_be_removed_to_restore_durable_requirement(monkeypatch, tmp_path):
    settings = ephemeral_settings(tmp_path, MEDIA_ALLOW_EPHEMERAL_FOR_TESTING=False)
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    with pytest.raises(RuntimeError, match="durable volume"):
        service.ensure_static_directories()

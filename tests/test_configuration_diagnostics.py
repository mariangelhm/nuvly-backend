import traceback

import pytest

from app.core import config


@pytest.fixture
def configured_settings(monkeypatch):
    original_settings = config.Settings
    options = dict(
        _env_file=None,
        MONGODB_URI="mongodb://private-user:PRIVATE_PASSWORD_CANARY@offline:1",
        MONGODB_DB_NAME="offline_tests",
        APP_ENV="production",
        PUBLIC_BASE_URL="https://api.synthetic.test",
        FRONTEND_PUBLIC_BASE_URL="https://synthetic.test",
        CORS_ORIGINS="https://synthetic.test",
        MEDIA_STORAGE_BACKEND="filesystem",
        MEDIA_STORAGE_DURABLE=False,
        MEDIA_ALLOW_EPHEMERAL_FOR_TESTING=True,
        PAYMENTS_ENVIRONMENT="integration",
        PAYMENTS_PRODUCTION_ENABLED=False,
        SMTP_PASSWORD="PRIVATE_SMTP_CANARY",
    )
    monkeypatch.setattr(config, "Settings", lambda: original_settings(**options))
    config.get_settings.cache_clear()
    yield options
    config.get_settings.cache_clear()


@pytest.mark.parametrize(
    "overrides,expected",
    [
        ({"CORS_ORIGINS": "http://localhost:5173,https://synthetic.test"}, "remove HTTP origins"),
        ({"PUBLIC_BASE_URL": None}, "check PUBLIC_BASE_URL"),
        ({"FRONTEND_PUBLIC_BASE_URL": None}, "check FRONTEND_PUBLIC_BASE_URL"),
        ({"CORS_ORIGINS": "https://other.synthetic.test"}, "include FRONTEND_PUBLIC_BASE_URL"),
        ({"MONGODB_DB_NAME": "nuvly_dev"}, "explicit database"),
        ({"PAYMENTS_ENVIRONMENT": "production"}, "Ephemeral testing requires"),
        ({"PAYMENTS_PRODUCTION_ENABLED": True}, "Ephemeral testing requires"),
        ({"MEDIA_STORAGE_DURABLE": True}, "Ephemeral testing requires"),
        ({"MEDIA_STORAGE_BACKEND": "gcsfuse"}, "Ephemeral testing requires"),
        (
            {"MEDIA_ALLOW_EPHEMERAL_FOR_TESTING": False, "APP_ENV": "uat", "PAYMENTS_ENVIRONMENT": "production"},
            "Staging and UAT require",
        ),
        ({"SMTP_PORT": "PRIVATE_INVALID_PORT_CANARY"}, "Details: SMTP_PORT"),
        ({"PUBLIC_BASE_URL": "https://[PRIVATE_INVALID_HOST_CANARY"}, "Details: invalid configuration"),
    ],
)
def test_startup_identifies_invalid_configuration_without_logging_secrets(configured_settings, overrides, expected):
    configured_settings.update(overrides)
    with pytest.raises(RuntimeError, match=expected) as captured:
        config.get_settings()
    rendered = "".join(traceback.format_exception(captured.value))
    assert "PRIVATE_" not in rendered
    assert "mongodb://" not in rendered


def test_render_free_configuration_remains_valid(configured_settings):
    settings = config.get_settings()
    assert settings.app_env == "production"
    assert settings.media_allow_ephemeral_for_testing is True
    assert settings.media_storage_durable is False
    assert settings.payments_production_enabled is False

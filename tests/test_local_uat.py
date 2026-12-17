from pathlib import Path

from app.core.config import Settings
from scripts.run_local_uat import local_uat_environment


def test_local_uat_overrides_database_mail_and_payment_credentials_without_reusing_uploads():
    root = Path("workspace")
    environment = local_uat_environment(root)
    assert environment["MONGODB_DB_NAME"] == "nuvly_uat"
    assert environment["PAYMENTS_ENVIRONMENT"] == "integration"
    assert environment["PAYMENTS_PRODUCTION_ENABLED"] == "false"
    assert environment["AUTH_COOKIE_TRANSPORT"] == "firebase"
    for key in ("SMTP_HOST", "SMTP_PASSWORD", "TRANSBANK_API_KEY", "MERCADOPAGO_TEST_ACCESS_TOKEN"):
        assert environment[key] == ""
    assert environment["MEDIA_STORAGE_ROOT"] == str(root / ".test-temp" / "uat-media")
    assert environment["MEDIA_STORAGE_DURABLE"] == "false"
    assert "www.nuvlystudio.com" not in str(environment)


def test_local_uat_preserves_google_client_id_from_environment_or_dotenv(monkeypatch, tmp_path):
    environment = local_uat_environment(tmp_path)
    assert "GOOGLE_CLIENT_ID" not in environment
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text("GOOGLE_CLIENT_ID=local-uat.apps.googleusercontent.com\n", encoding="utf-8")
    settings = Settings(_env_file=dotenv, MONGODB_URI="mongodb://localhost:27017")
    assert settings.google_client_id == "local-uat.apps.googleusercontent.com"
    assert settings.mongodb_db_name == "nuvly_uat"
    assert settings.payments_production_enabled is False
    assert not settings.smtp_host
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "explicit-uat.apps.googleusercontent.com")
    assert Settings(_env_file=dotenv, MONGODB_URI="mongodb://localhost:27017").google_client_id == (
        "explicit-uat.apps.googleusercontent.com"
    )

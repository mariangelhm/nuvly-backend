from pathlib import Path

from scripts.run_local_uat import local_uat_environment


def test_local_uat_overrides_database_mail_and_payment_credentials_without_reusing_uploads():
    root = Path("workspace")
    environment = local_uat_environment(root)
    assert environment["MONGODB_DB_NAME"] == "nuvly_uat"
    assert environment["PAYMENTS_ENVIRONMENT"] == "integration"
    assert environment["PAYMENTS_PRODUCTION_ENABLED"] == "false"
    assert environment["AUTH_COOKIE_TRANSPORT"] == "firebase"
    for key in ("SMTP_HOST", "SMTP_PASSWORD", "TRANSBANK_API_KEY", "MERCADOPAGO_TEST_ACCESS_TOKEN", "GOOGLE_CLIENT_ID"):
        assert environment[key] == ""
    assert environment["MEDIA_STORAGE_ROOT"] == str(root / ".test-temp" / "uat-media")
    assert environment["MEDIA_STORAGE_DURABLE"] == "false"
    assert "www.nuvlystudio.com" not in str(environment)

"""Run the local UAT workbench against its isolated Atlas database."""

import argparse
import json
import os
from pathlib import Path


def local_uat_environment(root):
    """Local HTTP uses development cookies; deployed UAT still requires HTTPS."""
    return {
        "APP_NAME": "Nuvly UAT local",
        "APP_ENV": "development",
        "MONGODB_DB_NAME": "nuvly_uat",
        "PUBLIC_BASE_URL": "http://127.0.0.1:8081",
        "FRONTEND_PUBLIC_BASE_URL": "http://127.0.0.1:5181",
        "CORS_ORIGINS": "http://127.0.0.1:5181,http://localhost:5181",
        "AUTH_COOKIE_TRANSPORT": "firebase",
        "PAYMENTS_ENVIRONMENT": "integration",
        "PAYMENTS_PRODUCTION_ENABLED": "false",
        "TRANSBANK_COMMERCE_CODE": "",
        "TRANSBANK_API_KEY": "",
        "MERCADOPAGO_TEST_ACCESS_TOKEN": "",
        "MERCADOPAGO_TEST_WEBHOOK_SECRET": "",
        "SMTP_HOST": "",
        "SMTP_USERNAME": "",
        "SMTP_PASSWORD": "",
        "SMTP_FROM_EMAIL": "",
        "GOOGLE_CLIENT_ID": "",
        "MEDIA_STORAGE_BACKEND": "filesystem",
        "MEDIA_STORAGE_ROOT": str(root / ".test-temp" / "uat-media"),
        "MEDIA_STORAGE_DURABLE": "false",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    os.environ.update(local_uat_environment(root))

    from app.core.config import get_settings
    from app.core.database import close_database, get_database

    settings = get_settings()
    if settings.mongodb_db_name != "nuvly_uat" or settings.payments_production_enabled or settings.smtp_host:
        raise ValueError("UNSAFE_LOCAL_UAT_CONFIGURATION")
    try:
        marker = get_database().uat_setup.find_one({"_id": "initial"})
        if not marker or marker.get("status") != "ready":
            raise ValueError("PREPARED_UAT_REQUIRED")
    finally:
        close_database()
    print(
        json.dumps(
            {
                "mode": "local-uat-workbench",
                "database": settings.mongodb_db_name,
                "frontend": settings.frontend_public_base_url,
                "backend": settings.public_base_url,
                "payments": "integration",
                "email": "disabled",
            }
        ),
        flush=True,
    )
    if not args.check:
        import uvicorn

        uvicorn.run("app.main:app", host="127.0.0.1", port=8081, access_log=False)


if __name__ == "__main__":
    main()

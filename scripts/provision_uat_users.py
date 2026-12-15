"""Create the two requested UAT operators with private temporary credentials."""

import json
import secrets
from pathlib import Path

ACCOUNTS = (
    ("nuvlystudio@gmail.com", "Nuvly Studio", "admin"),
    ("mariangelhm.05@gmail.com", "Mariangel", "developer"),
)


def validate_uat(db):
    marker = db.uat_setup.find_one({"_id": "initial"})
    if db.name != "nuvly_uat" or not marker or marker.get("status") != "catalog_ready":
        raise ValueError("PREPARED_UAT_REQUIRED")


def main():
    from app.core.config import get_settings
    from app.core.database import close_database, get_client
    from app.core.errors import NuvlyError
    from app.modules.auth.dependencies import get_current_admin_user
    from app.modules.auth.schemas import InternalUserCreateRequest, LoginRequest
    from app.modules.auth.service import AuthService

    output = Path(__file__).resolve().parents[1] / ".env.uat.credentials.json"
    # The operator command creates this empty file with a restrictive Windows ACL first.
    if not output.exists() or output.stat().st_size:
        raise ValueError("PRIVATE_EMPTY_CREDENTIAL_FILE_REQUIRED")
    settings = get_settings()
    original = settings.mongodb_db_name
    try:
        db = get_client()["nuvly_uat"]
        validate_uat(db)
        if db.users.count_documents({}):
            raise ValueError("EXISTING_USERS_REFUSED")
        settings.mongodb_db_name = "nuvly_uat"
        service = AuthService()
        credentials = [
            {
                "email": email,
                "name": name,
                "role": role,
                "temporaryPassword": secrets.token_urlsafe(32).replace("_", "-") + "Aa1!",
            }
            for email, name, role in ACCOUNTS
        ]
        output.write_text(json.dumps({"database": "nuvly_uat", "accounts": credentials}, indent=2), encoding="utf-8")
        for account in credentials:
            payload = InternalUserCreateRequest(
                email=account["email"],
                name=account["name"],
                password=account["temporaryPassword"],
                internalRole=account["role"],
            )
            service.create_internal_user(
                email=payload.email, name=payload.name, password=payload.password, internal_role=payload.internalRole
            )
        for account in credentials:
            response = service.login_internal(
                LoginRequest(email=account["email"], password=account["temporaryPassword"])
            )
            token = response["token"]
            try:
                assert response["user"]["internalRole"] == account["role"]
                if account["role"] == "admin":
                    assert get_current_admin_user("Bearer " + token)["email"] == account["email"]
                else:
                    try:
                        get_current_admin_user("Bearer " + token)
                    except NuvlyError as error:
                        assert error.code == "ADMIN_ROLE_REQUIRED"
                    else:
                        raise ValueError("DEVELOPER_MUST_NOT_BE_ADMIN")
            finally:
                service.logout(token)
        db.uat_setup.update_one({"_id": "initial"}, {"$set": {"status": "ready", "operatorRolesVerified": True}})
        print(
            json.dumps(
                {
                    "database": "nuvly_uat",
                    "accounts": [{"email": a["email"], "role": a["role"]} for a in credentials],
                    "authenticationVerified": True,
                    "testSessionsRevoked": True,
                    "credentials": str(output),
                }
            )
        )
    finally:
        settings.mongodb_db_name = original
        close_database()


if __name__ == "__main__":
    main()

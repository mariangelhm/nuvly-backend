import asyncio
import logging
from types import SimpleNamespace

import pytest
from fastapi.exceptions import RequestValidationError
from test_error_handlers import _build_request

from app.core.errors import NuvlyError, handle_request_validation_error
from app.core.logging import SensitiveFormatter
from app.modules.auth import email_service


def test_auth_validation_logs_field_names_and_types_without_inputs(caplog):
    secret = "CANARY_PASSWORD_NOT_FOR_LOGS"
    error = RequestValidationError(
        [{"loc": ("body", "password"), "type": "value_error", "msg": secret, "input": secret}]
    )
    with caplog.at_level(logging.WARNING):
        response = asyncio.run(handle_request_validation_error(_build_request(), error))
    assert response.status_code == 422
    assert "password" in caplog.text
    assert secret not in caplog.text


def test_reset_url_is_never_logged_when_smtp_is_unavailable(monkeypatch, caplog):
    monkeypatch.setattr(email_service, "get_settings", lambda: SimpleNamespace(smtp_host=None, smtp_from_email=None))
    with caplog.at_level(logging.WARNING), pytest.raises(NuvlyError):
        email_service.AuthEmailService().send_password_reset_email(
            "user@example.test", "https://example.test/reset?token=PRIVATE_CANARY"
        )
    assert "PRIVATE_CANARY" not in caplog.text


def test_password_reset_flow_logs_neither_recipient_nor_user_id(caplog):
    from test_auth_service import InMemoryAuthRepository, StubAuthEmailService

    from app.modules.auth.schemas import ForgotPasswordRequest, RegisterRequest
    from app.modules.auth.service import AuthService

    repository = InMemoryAuthRepository()
    service = AuthService(repository, StubAuthEmailService())
    service.register(
        RegisterRequest(
            email="private-canary@example.test",
            confirmEmail="private-canary@example.test",
            password="Original1#",
            confirmPassword="Original1#",
            name="Synthetic",
        )
    )
    with caplog.at_level(logging.INFO):
        service.forgot_password(ForgotPasswordRequest(email="private-canary@example.test"))
    assert "private-canary@example.test" not in caplog.text
    assert repository.users[0]["id"] not in caplog.text


def test_sensitive_formatter_redacts_nested_fields_and_exception_message():
    record = logging.LogRecord(
        "audit",
        logging.ERROR,
        "test",
        1,
        "payload=%s",
        ({"password": "PRIVATE_CANARY", "nested": {"access_token": "PRIVATE_CANARY"}},),
        None,
    )
    assert "PRIVATE_CANARY" not in SensitiveFormatter().format(record)
    record = logging.LogRecord("audit", logging.ERROR, "test", 1, "token=%s", ("PRIVATE_CANARY",), None)
    assert "PRIVATE_CANARY" not in SensitiveFormatter().format(record)
    record = logging.LogRecord(
        "audit",
        logging.ERROR,
        "test",
        1,
        "Authorization: Bearer PRIVATE_CANARY",
        (),
        (RuntimeError, RuntimeError("PRIVATE_CANARY"), None),
    )
    assert "PRIVATE_CANARY" not in SensitiveFormatter().format(record)


@pytest.mark.parametrize("operation", ["insert", "replace"])
def test_duplicate_key_logs_do_not_include_private_key_values_or_driver_messages(monkeypatch, caplog, operation):
    from pymongo.errors import DuplicateKeyError

    from app.modules.domain.repository import DomainRepository

    def fail(*args, **kwargs):
        raise DuplicateKeyError(
            "PRIVATE_CANARY", details={"keyPattern": {"ownerEmail": 1}, "keyValue": {"ownerEmail": "PRIVATE_CANARY"}}
        )

    repository = DomainRepository()
    monkeypatch.setattr(repository, "collection", lambda _: SimpleNamespace(insert_one=fail, replace_one=fail))
    with caplog.at_level(logging.WARNING), pytest.raises(NuvlyError):
        if operation == "insert":
            repository.insert_document("customer_websites", {"id": "PRIVATE_CANARY"}, "Conflict")
        else:
            repository.replace_document("customer_websites", "PRIVATE_CANARY", {}, "Missing", "NOT_FOUND", "Conflict")
    assert "PRIVATE_CANARY" not in caplog.text
    assert "ownerEmail" in caplog.text

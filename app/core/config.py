from functools import lru_cache
from typing import List, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class _ConfigurationRuleError(ValueError):
    """Only static configuration guidance, safe to include in startup logs."""


class Settings(BaseSettings):
    app_name: str = Field(default="Nuvly Backend", alias="APP_NAME")
    app_env: str = Field(default="development", alias="APP_ENV")
    api_prefix: str = Field(default="/api", alias="API_PREFIX")
    mongodb_uri: str = Field(alias="MONGODB_URI")
    mongodb_db_name: str = Field(default="nuvly_dev", alias="MONGODB_DB_NAME")
    mongodb_max_pool_size: int = Field(default=20, ge=1, le=200, alias="MONGODB_MAX_POOL_SIZE")
    mongodb_wait_queue_timeout_ms: int = Field(default=5000, ge=100, le=30000, alias="MONGODB_WAIT_QUEUE_TIMEOUT_MS")
    mongodb_server_selection_timeout_ms: int = Field(
        default=20000, ge=100, le=30000, alias="MONGODB_SERVER_SELECTION_TIMEOUT_MS"
    )
    mongodb_connect_timeout_ms: int = Field(default=20000, ge=100, le=30000, alias="MONGODB_CONNECT_TIMEOUT_MS")
    mongodb_socket_timeout_ms: int = Field(default=20000, ge=100, le=30000, alias="MONGODB_SOCKET_TIMEOUT_MS")
    log_format: Literal["text", "json"] = Field(default="text", alias="LOG_FORMAT")
    auth_cookie_transport: Literal["native", "firebase"] = Field(default="native", alias="AUTH_COOKIE_TRANSPORT")
    cors_origins: str = Field(
        default="http://localhost:5173,http://localhost:3000",
        alias="CORS_ORIGINS",
    )
    public_base_url: str | None = Field(default=None, alias="PUBLIC_BASE_URL")
    frontend_public_base_url: str | None = Field(default=None, alias="FRONTEND_PUBLIC_BASE_URL")
    payments_environment: str = Field(default="integration", alias="PAYMENTS_ENVIRONMENT")
    payments_production_enabled: bool = Field(default=False, alias="PAYMENTS_PRODUCTION_ENABLED")
    transbank_commerce_code: str | None = Field(default=None, alias="TRANSBANK_COMMERCE_CODE")
    transbank_api_key: SecretStr | None = Field(default=None, alias="TRANSBANK_API_KEY")
    mercadopago_test_access_token: SecretStr | None = Field(default=None, alias="MERCADOPAGO_TEST_ACCESS_TOKEN")
    mercadopago_test_webhook_secret: SecretStr | None = Field(default=None, alias="MERCADOPAGO_TEST_WEBHOOK_SECRET")
    media_max_size_mb: int = Field(default=5, gt=0, alias="MEDIA_MAX_SIZE_MB")
    media_owner_daily_upload_mb: int = Field(default=100, gt=0, alias="MEDIA_OWNER_DAILY_UPLOAD_MB")
    media_storage_root: str | None = Field(default=None, alias="MEDIA_STORAGE_ROOT")
    media_storage_backend: Literal["filesystem", "gcsfuse"] = Field(default="filesystem", alias="MEDIA_STORAGE_BACKEND")
    media_storage_durable: bool = Field(default=False, alias="MEDIA_STORAGE_DURABLE")
    media_allow_ephemeral_for_testing: bool = Field(default=False, alias="MEDIA_ALLOW_EPHEMERAL_FOR_TESTING")
    smtp_host: str | None = Field(default=None, alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_username: str | None = Field(default=None, alias="SMTP_USERNAME")
    smtp_password: str | None = Field(default=None, alias="SMTP_PASSWORD")
    smtp_from_email: str | None = Field(default=None, alias="SMTP_FROM_EMAIL")
    smtp_from_name: str = Field(default="Nuvly", alias="SMTP_FROM_NAME")
    smtp_use_tls: bool = Field(default=True, alias="SMTP_USE_TLS")
    support_contact_email: str = Field(default="nuvlystudio@gmail.com", alias="SUPPORT_CONTACT_EMAIL")
    auth_session_ttl_days: int = Field(default=30, gt=0, alias="AUTH_SESSION_TTL_DAYS")
    google_client_id: str | None = Field(default=None, alias="GOOGLE_CLIENT_ID")
    auth_reset_password_ttl_minutes: int = Field(default=10, gt=0, alias="AUTH_RESET_PASSWORD_TTL_MINUTES")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @field_validator("app_env")
    @classmethod
    def normalize_app_env(cls, value: str) -> str:
        environment = value.strip().lower()
        if environment not in {"development", "test", "staging", "uat", "production", "prod"}:
            raise ValueError("APP_ENV must identify a supported local or deployed environment")
        return environment

    @field_validator("cors_origins")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        origins = [origin.strip() for origin in value.split(",") if origin.strip()]
        for origin in origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.path
                or parsed.query
                or parsed.fragment
                or "*" in origin
            ):
                raise ValueError("CORS_ORIGINS requires explicit HTTP(S) origins without paths or wildcards")
        if not origins:
            raise ValueError("At least one trusted frontend origin is required")
        return ",".join(origins)

    @model_validator(mode="after")
    def validate_production_origins(self):
        if self.media_allow_ephemeral_for_testing and (
            self.media_storage_durable
            or self.media_storage_backend != "filesystem"
            or self.payments_environment != "integration"
            or self.payments_production_enabled
        ):
            raise _ConfigurationRuleError(
                "Ephemeral testing requires MEDIA_STORAGE_BACKEND=filesystem, MEDIA_STORAGE_DURABLE=false, "
                "PAYMENTS_ENVIRONMENT=integration and PAYMENTS_PRODUCTION_ENABLED=false"
            )
        if self.app_env in {"production", "prod", "staging", "uat"}:
            if "mongodb_db_name" not in self.model_fields_set or self.mongodb_db_name == "nuvly_dev":
                raise _ConfigurationRuleError(
                    "Deployed environments require an explicit database distinct from nuvly_dev (MONGODB_DB_NAME)"
                )
            for name, value in (
                ("PUBLIC_BASE_URL", self.public_base_url),
                ("FRONTEND_PUBLIC_BASE_URL", self.frontend_public_base_url),
            ):
                parsed = urlsplit(value or "")
                if (
                    parsed.scheme != "https"
                    or not parsed.hostname
                    or parsed.username
                    or parsed.password
                    or parsed.path not in {"", "/"}
                    or parsed.query
                    or parsed.fragment
                ):
                    raise _ConfigurationRuleError(
                        f"Deployed environments require explicit HTTPS backend and frontend origins: check {name}"
                    )
            if any(not origin.startswith("https://") for origin in self.cors_origin_list):
                raise _ConfigurationRuleError(
                    "Deployed CORS origins must use HTTPS: remove HTTP origins from CORS_ORIGINS"
                )
            if self.frontend_public_base_url.rstrip("/") not in self.cors_origin_list:
                raise _ConfigurationRuleError(
                    "The deployed frontend must be an explicitly trusted CORS origin: "
                    "include FRONTEND_PUBLIC_BASE_URL in CORS_ORIGINS"
                )
        if self.app_env in {"staging", "uat"} and (
            self.payments_environment != "integration" or self.payments_production_enabled
        ):
            raise _ConfigurationRuleError(
                "Staging and UAT require integration payments with production disabled: "
                "PAYMENTS_ENVIRONMENT=integration and PAYMENTS_PRODUCTION_ENABLED=false"
            )
        return self

    @property
    def cors_origin_list(self) -> List[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def media_max_size_bytes(self) -> int:
        return self.media_max_size_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        missing_or_invalid = []
        for error in exc.errors():
            field_name = ".".join(str(part) for part in error.get("loc", ()))
            if field_name:
                missing_or_invalid.append(field_name)
            else:
                rule = (error.get("ctx") or {}).get("error")
                if isinstance(rule, _ConfigurationRuleError):
                    missing_or_invalid.append(str(rule))
        details = ", ".join(missing_or_invalid) if missing_or_invalid else "invalid configuration"
        raise RuntimeError(
            "Invalid environment configuration. Check MONGODB_URI, MONGODB_DB_NAME, API_PREFIX, CORS_ORIGINS, "
            "PUBLIC_BASE_URL, FRONTEND_PUBLIC_BASE_URL, MEDIA_STORAGE_*, MEDIA_ALLOW_EPHEMERAL_FOR_TESTING, "
            "PAYMENTS_*, MEDIA_MAX_SIZE_MB, SMTP_*, SUPPORT_CONTACT_EMAIL, AUTH_SESSION_TTL_DAYS "
            "and AUTH_RESET_PASSWORD_TTL_MINUTES. "
            f"Details: {details}"
        ) from None

"""Real route/service composition; only database, mail and payment transport are fakes.

Used by API tests and the loopback-only browser test server. Never imported by
the application. No dependency override bypasses authentication or validation.
"""

from copy import deepcopy
from types import SimpleNamespace

from test_auth_service import InMemoryAuthRepository, StubAuthEmailService
from test_business_profiles import BusinessRepository
from test_media_library import Collection
from test_payments_flow import _get_nested

from app.core.config import get_settings
from app.core.errors import NuvlyError
from app.modules.auth import dependencies as auth_dependencies
from app.modules.auth import routes as auth_routes
from app.modules.auth.schemas import RegisterRequest
from app.modules.auth.service import AuthService
from app.modules.catalog import routes as catalog_routes
from app.modules.domain import business_routes, customer_routes, public_routes, studio_routes
from app.modules.domain.business_profiles import BusinessProfileService
from app.modules.domain.product_listing import CARD_FIELDS
from app.modules.domain.services import (
    CUSTOMER_INVITATION_CONFIG,
    CUSTOMER_WEBSITE_CONFIG,
    INVITATION_TEMPLATE_CONFIG,
    WEBSITE_TEMPLATE_CONFIG,
    CustomerProjectService,
    TemplateService,
)
from app.modules.domain.website_versions import WebsiteVersionsService
from app.modules.media import library as media_library
from app.modules.media import service as media_service
from app.modules.payments import routes as payment_routes
from app.modules.payments.integration_service import IntegrationPaymentService
from app.modules.pricing import routes as pricing_routes
from app.modules.pricing.service import ensure_pricing_seed

TEST_PASSWORD = "Journey-test1#"


class JourneyRepository(BusinessRepository):
    def find_documents(
        self, collection_name, filters, limit=100, skip=0, sort_field="updatedAt", sort_direction=-1, sort_fields=None
    ):
        if sort_fields is None:
            return super().find_documents(collection_name, filters, limit, skip, sort_field, sort_direction)
        rows = [deepcopy(row) for row in self.collections.get(collection_name, []) if self._matches(row, filters)]
        for field, direction in reversed(sort_fields):
            rows.sort(key=lambda row: _get_nested(row, field) or "", reverse=direction == -1)
        return rows[skip : skip + limit] if limit > 0 else rows[skip:]

    def customer_product_page(self, collection_name, owner_id, limit, skip):
        rows = self.find_documents(collection_name, {"ownerId": owner_id}, limit=0)
        return {
            "items": [self._project_card(row) for row in rows[skip : skip + limit]],
            "total": len(rows),
        }

    @staticmethod
    def _project_card(row):
        # Match Mongo's dotted field projection, including payment and metadata.
        projected = {}
        for path in CARD_FIELDS:
            target = projected
            parts = path.split(".")
            for part in parts[:-1]:
                target = target.setdefault(part, {})
            target[parts[-1]] = deepcopy(_get_nested(row, path))
        return projected

    def archive_temporary_draft(self, collection_name, document, reason):
        # Fixture projects are fresh; this hook must never affect other owners.
        return None


class SimulatedGateway(IntegrationPaymentService):
    """Exercise real checkout/confirmation effects without contacting a gateway."""

    def __init__(self, repository):
        super().__init__(repository=repository, receipt_sender=lambda payment: "unavailable")
        self.gateway_states = {}

    def _create_gateway(self, provider, payment, callback, notification_url=None):
        token = "journey-" + payment["id"]
        self.gateway_states[token] = "pending"
        return {
            "gatewayToken": token,
            "gatewayUrl": "https://webpay3gint.transbank.cl/webpayserver/initTransaction",
            "redirectMethod": "POST",
            "redirectFields": {"token_ws": token},
        }

    def _verify_gateway(self, payment, token=None, commit=False):
        if token is not None and token != payment["gatewayToken"]:
            raise NuvlyError("Invalid simulated gateway token", 400, "PAYMENT_TOKEN_MISMATCH")
        return {"status": self.gateway_states[payment["gatewayToken"]], "providerPaymentId": payment["id"]}


def build_journey(monkeypatch, temporary, origin="http://127.0.0.1:5173"):
    """Fresh owners, real cookies and shared isolated repositories for every run."""
    from app.core import rate_limits
    from app.modules.media import routes as media_routes

    settings = get_settings()
    for key, value in {
        "app_env": "test",
        "payments_environment": "integration",
        "payments_production_enabled": False,
        "cors_origins": origin,
        "frontend_public_base_url": origin,
        "public_base_url": None,
        "media_storage_root": str(temporary / "uploads"),
        "smtp_host": None,
        "smtp_from_email": None,
        "google_client_id": None,
    }.items():
        monkeypatch.setattr(settings, key, value)
    repo = JourneyRepository()
    auth_repo = InMemoryAuthRepository()
    mail = StubAuthEmailService()
    auth = AuthService(repository=auth_repo, email_service=mail)
    owners = {}
    for name in ("owner-a", "owner-b"):
        session = auth.register(
            RegisterRequest(
                email=name + "@example.test",
                confirmEmail=name + "@example.test",
                password=TEST_PASSWORD,
                confirmPassword=TEST_PASSWORD,
                name=name,
            )
        )
        owners[name] = session["user"]
    for name, role in (("admin", "admin"), ("designer", "developer")):
        owners[name] = auth.create_internal_user(
            email=name + "@example.test", password=TEST_PASSWORD, name=name, internal_role=role
        )
    monkeypatch.setattr(auth_routes, "service", auth)
    monkeypatch.setattr(auth_dependencies, "service", auth)
    monkeypatch.setattr(studio_routes, "auth_service", auth)
    website_templates = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repo)
    invitation_templates = TemplateService(INVITATION_TEMPLATE_CONFIG, repository=repo)
    websites = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repo)
    invitations = CustomerProjectService(CUSTOMER_INVITATION_CONFIG, repository=repo)
    for module, mapping in (
        (
            studio_routes,
            {
                "website_service": website_templates,
                "invitation_service": invitation_templates,
                "website_versions": WebsiteVersionsService(repository=repo),
            },
        ),
        (
            public_routes,
            {
                "website_service": website_templates,
                "invitation_service": invitation_templates,
                "customer_website_service": websites,
                "customer_invitation_service": invitations,
            },
        ),
        (customer_routes, {"website_service": websites, "invitation_service": invitations, "billing_repository": repo}),
        (business_routes, {"service": BusinessProfileService(repo)}),
    ):
        for name, value in mapping.items():
            monkeypatch.setattr(module, name, value)
    for module in (pricing_routes, catalog_routes):
        for name, value in vars(module).copy().items():
            if not isinstance(value, type) and hasattr(value, "repository"):
                monkeypatch.setattr(module, name, type(value)(repository=repo))
    ensure_pricing_seed(repository=repo)
    payment = SimulatedGateway(repo)
    monkeypatch.setattr(payment_routes, "service", payment)
    collections = {}

    def collection(name):
        if name not in collections:
            collections[name] = Collection(repo.collections.setdefault(name, []))
        return collections[name]

    monkeypatch.setattr(media_library, "collection", collection)
    monkeypatch.setattr(media_service, "get_database", lambda: SimpleNamespace(media_assets=collection("media_assets")))
    monkeypatch.setattr(media_service, "STATIC_DIR", temporary / "static")
    # Rate limiting has its own atomic repository tests; no shared external DB.
    budgets = {}

    def budget(scope, subject, limit, seconds, *, cost=1, now=None):
        key = (scope, subject, limit, seconds)
        budgets[key] = budgets.get(key, 0) + cost
        if budgets[key] > limit:
            raise NuvlyError("Test request budget exceeded", 429, "RATE_LIMIT_EXCEEDED")

    for module in (rate_limits, auth_routes, customer_routes, media_routes):
        monkeypatch.setattr(module, "consume_rate_limit", budget)
    return SimpleNamespace(
        repository=repo,
        auth=auth,
        owners=owners,
        mail=mail,
        payment=payment,
        websites=websites,
        invitations=invitations,
        templates=website_templates,
        invitation_templates=invitation_templates,
    )

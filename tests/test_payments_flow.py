from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict

import pytest

from app.core.config import get_settings
from app.core.errors import NuvlyError
from app.modules.domain.schemas import (
    CustomerData,
    CustomerProjectCreate,
    InvitationTemplateCreate,
    WebsiteTemplateCreate,
)
from app.modules.domain.services import (
    CUSTOMER_INVITATION_CONFIG,
    CUSTOMER_WEBSITE_CONFIG,
    INVITATION_TEMPLATE_CONFIG,
    WEBSITE_TEMPLATE_CONFIG,
    CustomerProjectService,
    TemplateService,
)
from app.modules.payments.schemas import CheckoutPreviewRequest, CreateCheckoutRequest, PaymentWebhookPayload
from app.modules.payments.service import PaymentService
from app.modules.payments.terms import WEBSITE_TERMS
from app.modules.pricing.service import ensure_pricing_seed


@pytest.fixture
def future_catalog(monkeypatch):
    """Exercise retained future-phase product implementations explicitly."""
    from app.modules.domain.commercial_policy import POLICY

    monkeypatch.setitem(
        POLICY["availability"],
        "products",
        {
            "website": {"enabled": True, "plans": ["plus", "pro", "custom"]},
            "invitation": {"enabled": True, "plans": ["plus", "pro", "custom"]},
        },
    )


def _get_nested(document: Dict[str, Any], dotted_key: str) -> Any:
    value: Any = document
    for part in dotted_key.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


class InMemoryDomainRepository:
    def discard_unpublished_snapshot(self, collection_name, snapshot_id):
        self.collections[collection_name] = [
            s for s in self.collections.get(collection_name, []) if s["id"] != snapshot_id
        ]

    def __init__(self) -> None:
        self.collections: dict[str, list[dict[str, Any]]] = {}

    def database_name(self) -> str:
        return "in-memory"

    def enqueue_payment_email(self, document):
        existing = self.find_document("payment_receipt_emails", {"id": document["id"]})
        return existing or self.insert_document("payment_receipt_emails", document, "duplicate")

    def claim_payment_email(self, payment_id, now, lease_id, lease_until):
        record = self.find_document("payment_receipt_emails", {"id": payment_id})
        if not record:
            return None
        claimable = record["status"] in ("pending", "failed", "unavailable") and record["nextAttemptAt"] <= now
        claimable = claimable or (record["status"] == "sending" and record["leaseUntil"] <= now)
        if not claimable:
            return None
        return self.update_document_fields(
            "payment_receipt_emails",
            payment_id,
            {
                "status": "sending",
                "leaseId": lease_id,
                "leaseUntil": lease_until,
                "lastAttemptAt": now,
                "attempts": record.get("attempts", 0) + 1,
            },
            "missing",
            "missing",
        )

    def finish_payment_email(self, payment_id, lease_id, updates):
        record = self.find_document("payment_receipt_emails", {"id": payment_id})
        if record and record.get("leaseId") == lease_id and record["status"] == "sending":
            return self.update_document_fields("payment_receipt_emails", payment_id, updates, "missing", "missing")
        return record

    def insert_document(
        self,
        collection_name: str,
        document: Dict[str, Any],
        duplicate_message: str,
        duplicate_code: str = "DUPLICATED_SLUG",
    ) -> Dict[str, Any]:
        self.collections.setdefault(collection_name, []).append(deepcopy(document))
        return deepcopy(document)

    def find_documents(
        self,
        collection_name: str,
        filters: Dict[str, Any],
        limit: int = 20,
        skip: int = 0,
        sort_field: str = "updatedAt",
        sort_direction: int = -1,
    ) -> list[Dict[str, Any]]:
        documents = [
            deepcopy(document)
            for document in self.collections.get(collection_name, [])
            if self._matches(document, filters)
        ]
        documents.sort(key=lambda document: _get_nested(document, sort_field), reverse=sort_direction == -1)
        documents = documents[skip:]
        if limit > 0:
            documents = documents[:limit]
        return documents

    def find_document(self, collection_name: str, filters: Dict[str, Any]) -> Dict[str, Any] | None:
        for document in self.collections.get(collection_name, []):
            if self._matches(document, filters):
                return deepcopy(document)
        return None

    def find_document_by_slug(self, collection_name: str, slug: str) -> Dict[str, Any] | None:
        return self.find_document(collection_name, {"slug": slug})

    def replace_document(
        self,
        collection_name: str,
        document_id: str,
        document: Dict[str, Any],
        not_found_message: str,
        not_found_code: str,
        duplicate_message: str,
        duplicate_code: str = "DUPLICATED_SLUG",
        expected_updated_at: str | None = None,
    ) -> Dict[str, Any]:
        documents = self.collections.get(collection_name, [])
        for index, current in enumerate(documents):
            if current.get("id") == document_id:
                if expected_updated_at is not None and current.get("updatedAt") != expected_updated_at:
                    raise NuvlyError("Concurrent update", 409, "PROJECT_VERSION_CONFLICT")
                documents[index] = deepcopy(document)
                return deepcopy(document)
        raise AssertionError(f"Document not found in test repository: {collection_name}/{document_id}")

    def count_documents(self, collection_name: str, filters: Dict[str, Any]) -> int:
        return len(
            [document for document in self.collections.get(collection_name, []) if self._matches(document, filters)]
        )

    def update_document_fields(
        self,
        collection_name: str,
        document_id: str,
        updates: Dict[str, Any],
        not_found_message: str,
        not_found_code: str,
    ) -> Dict[str, Any]:
        documents = self.collections.get(collection_name, [])
        for index, current in enumerate(documents):
            if current.get("id") == document_id:
                updated = deepcopy(current)
                updated.update(deepcopy(updates))
                documents[index] = updated
                return deepcopy(updated)
        raise AssertionError(f"Document not found in test repository: {collection_name}/{document_id}")

    @staticmethod
    def _matches(document: Dict[str, Any], filters: Dict[str, Any]) -> bool:
        for key, expected in filters.items():
            value = _get_nested(document, key)
            if isinstance(expected, dict) and "$ne" in expected:
                if value == expected["$ne"]:
                    return False
                continue
            if isinstance(expected, dict) and "$in" in expected:
                if not any(item in expected["$in"] for item in (value if isinstance(value, list) else [value])):
                    return False
                continue
            if isinstance(expected, dict) and "$nin" in expected:
                if any(item in expected["$nin"] for item in (value if isinstance(value, list) else [value])):
                    return False
                continue
            if value != expected:
                return False
        return True


def _website_payload() -> Dict[str, Any]:
    return {
        "title": "Buildframe",
        "slug": "buildframe",
        "experienceType": "web",
        "styles": {"themeId": "sunrise"},
        "layout": {"sectionOrder": ["blk_hero"]},
        "blocks": [
            {
                "id": "blk_hero",
                "type": "hero",
                "variant": "H1",
                "enabled": True,
                "order": 1,
                "props": {},
                "settings": {},
            }
        ],
        "seo": {"title": "SEO title", "description": "SEO description", "noIndex": False},
        "metadata": {
            "catalogVisible": True,
            "approvalStatus": "visual_approved",
            "category": "landing",
            "coverImage": "/assets/cover.jpg",
            "tags": ["agency"],
            "basePrice": 149,
        },
        "websiteData": {"industry": "creative-services", "businessName": "Buildframe"},
    }


def _invitation_payload() -> Dict[str, Any]:
    return {
        "title": "Genesis Invitation",
        "slug": "genesis-invitation",
        "productType": "invitation",
        "planTier": "plus",
        "templateCategory": "wedding",
        "styles": {"themeId": "sunrise"},
        "layout": {"sectionOrder": ["blk_hero"]},
        "blocks": [
            {
                "id": "blk_hero",
                "type": "hero",
                "variant": "hero-a",
                "enabled": True,
                "order": 1,
                "props": {},
                "settings": {},
            }
        ],
        "seo": {"title": "SEO title", "description": "SEO description", "noIndex": False},
        "metadata": {
            "catalogVisible": True,
            "approvalStatus": "visual_approved",
            "category": "wedding",
            "coverImage": "/assets/cover.jpg",
            "tags": ["wedding"],
            "basePrice": 120000,
        },
        "invitationData": {"eventType": "wedding", "coupleNames": ["Lara", "Mati"]},
    }


def _create_customer_project(repository: InMemoryDomainRepository) -> Dict[str, Any]:
    ensure_pricing_seed(repository=repository)
    template_service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)
    customer_service = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repository)
    created = template_service.create(WebsiteTemplateCreate.model_validate(_website_payload()))
    template_service.publish(created["id"])
    project = customer_service.create_from_template(
        CustomerProjectCreate(
            templateId=created["id"],
            customerData=CustomerData(name="Lara", email="lara@test.dev", phone="123"),
        )
    )
    project["publicSlug"] = "buildframe-lara"
    return repository.replace_document(
        CUSTOMER_WEBSITE_CONFIG.collection,
        project["id"],
        project,
        CUSTOMER_WEBSITE_CONFIG.not_found_message,
        CUSTOMER_WEBSITE_CONFIG.not_found_code,
        CUSTOMER_WEBSITE_CONFIG.duplicate_message,
    )


def _create_customer_invitation_project(repository: InMemoryDomainRepository) -> Dict[str, Any]:
    ensure_pricing_seed(repository=repository)
    template_service = TemplateService(INVITATION_TEMPLATE_CONFIG, repository=repository)
    customer_service = CustomerProjectService(CUSTOMER_INVITATION_CONFIG, repository=repository)
    created = template_service.create(InvitationTemplateCreate.model_validate(_invitation_payload()))
    template_service.publish(created["id"])
    project = customer_service.create_from_template(
        CustomerProjectCreate(
            templateId=created["id"],
            customerData=CustomerData(name="Lara", email="lara@test.dev", phone="123"),
        )
    )
    project["publicSlug"] = "genesis-studio"
    return repository.replace_document(
        CUSTOMER_INVITATION_CONFIG.collection,
        project["id"],
        project,
        CUSTOMER_INVITATION_CONFIG.not_found_message,
        CUSTOMER_INVITATION_CONFIG.not_found_code,
        CUSTOMER_INVITATION_CONFIG.duplicate_message,
    )


def test_create_checkout_sets_project_to_pending_payment_and_creates_payment() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    service = PaymentService(repository=repository)

    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="website",
            projectId=project["id"],
            provider="mercadopago",
        )
    )

    stored_project = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    assert payment["status"] == "pending"
    assert payment["paymentId"] == payment["id"]
    assert payment["projectId"] == project["id"]
    assert payment["checkoutUrl"]
    assert payment["withCustomDomain"] is False
    assert payment["customDomainSurcharge"] == 0
    assert stored_project is not None
    assert stored_project["customerStatus"] == "pending_payment"
    assert stored_project["payment"]["status"] == "pending"
    assert stored_project["payment"]["provider"] == "mercadopago"
    assert stored_project["statusHistory"][-1]["status"] == "pending_payment"


def test_immersive_video_extra_is_added_to_checkout_amount() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    project["selectedComponentExtras"] = [
        {
            "componentCode": "immersiveVideo",
            "variantCode": "VIP1-Cinematic-Theater-Modal",
            "extraPrice": 3990,
        }
    ]
    repository.replace_document(
        CUSTOMER_WEBSITE_CONFIG.collection,
        project["id"],
        project,
        CUSTOMER_WEBSITE_CONFIG.not_found_message,
        CUSTOMER_WEBSITE_CONFIG.not_found_code,
        CUSTOMER_WEBSITE_CONFIG.duplicate_message,
    )
    service = PaymentService(repository=repository)
    preview = service.preview_checkout(CheckoutPreviewRequest(projectType="website", projectId=project["id"]))

    assert preview["extrasTotal"] == 3990
    assert preview["amount"] == preview["basePrice"] + 3990


def test_create_checkout_uses_request_host_url_when_public_base_url_missing() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    service = PaymentService(repository=repository)

    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="website",
            projectId=project["id"],
            provider="mercadopago",
        ),
        base_url="https://www.nuvlystudio.com",
    )

    assert payment["checkoutUrl"].startswith("https://www.nuvlystudio.com/checkout/mercadopago/")
    assert payment["checkoutBaseUrl"] == "https://www.nuvlystudio.com"


def test_create_checkout_with_custom_domain_adds_surcharge_and_persists_domain_choice() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    service = PaymentService(repository=repository)

    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="website",
            projectId=project["id"],
            provider="mercadopago",
            withCustomDomain=True,
            customDomain="www.buildframe.cl",
        )
    )

    stored_project = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    assert payment["withCustomDomain"] is True
    assert payment["customDomain"] == "www.buildframe.cl"
    assert payment["customDomainSurcharge"] == 15000
    assert payment["amount"] == 114900
    assert "dominio propio" in payment["domainOptionExplanation"].lower()
    assert stored_project is not None
    assert stored_project["customDomain"] == "www.buildframe.cl"


def test_create_checkout_applies_percentage_discount_code() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    repository.insert_document(
        "discount_codes",
        {
            "id": "dsc_1",
            "code": "NUVLY10",
            "codeNormalized": "NUVLY10",
            "discountType": "percentage",
            "value": 10,
            "appliesTo": "website",
            "active": True,
            "description": "10% descuento",
            "expiresAt": None,
            "createdAt": "2026-07-01T00:00:00+00:00",
            "updatedAt": "2026-07-01T00:00:00+00:00",
        },
        duplicate_message="duplicate",
    )
    service = PaymentService(repository=repository)

    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="website",
            projectId=project["id"],
            provider="mercadopago",
            discountCode="nuvly10",
        )
    )

    stored_project = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    assert payment["subtotalAmount"] == 99900
    assert payment["discountAmount"] == 9990
    assert payment["amount"] == 89910
    assert payment["discountCode"] == "NUVLY10"
    assert stored_project is not None
    assert stored_project["payment"]["discountCode"] == "NUVLY10"
    assert stored_project["payment"]["discountAmount"] == 9990


def test_preview_checkout_applies_discount_code_and_returns_recalculated_total() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    repository.insert_document(
        "discount_codes",
        {
            "id": "dsc_1",
            "code": "NUVLY10",
            "codeNormalized": "NUVLY10",
            "discountType": "percentage",
            "value": 10,
            "appliesTo": "website",
            "active": True,
            "description": "10% descuento",
            "expiresAt": None,
            "createdAt": "2026-07-01T00:00:00+00:00",
            "updatedAt": "2026-07-01T00:00:00+00:00",
        },
        duplicate_message="duplicate",
    )
    service = PaymentService(repository=repository)

    preview = service.preview_checkout(
        type(
            "CheckoutPreviewPayload",
            (),
            {
                "projectType": "website",
                "projectId": project["id"],
                "withCustomDomain": False,
                "customDomain": None,
                "discountCode": "nuvly10",
            },
        )()
    )

    assert preview["subtotalAmount"] == 99900
    assert preview["discountAmount"] == 9990
    assert preview["amount"] == 89910
    assert preview["discountCode"] == "NUVLY10"


def test_create_checkout_rejects_discount_code_for_wrong_project_type(future_catalog) -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_invitation_project(repository)
    repository.insert_document(
        "discount_codes",
        {
            "id": "dsc_1",
            "code": "SOLOWEB",
            "codeNormalized": "SOLOWEB",
            "discountType": "fixed",
            "value": 5000,
            "appliesTo": "website",
            "active": True,
            "description": None,
            "expiresAt": None,
            "createdAt": "2026-07-01T00:00:00+00:00",
            "updatedAt": "2026-07-01T00:00:00+00:00",
        },
        duplicate_message="duplicate",
    )
    service = PaymentService(repository=repository)

    try:
        service.create_checkout(
            CreateCheckoutRequest(
                termsAccepted=True,
                termsVersion=WEBSITE_TERMS["version"],
                projectType="invitation",
                projectId=project["id"],
                provider="mercadopago",
                discountCode="SOLOWEB",
            )
        )
        raise AssertionError("Expected create_checkout to reject the discount code")
    except Exception as exc:
        assert getattr(exc, "code", None) == "DISCOUNT_CODE_NOT_APPLICABLE"


def test_approved_webhook_uses_checkout_base_url_for_public_website_url() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    service = PaymentService(repository=repository)
    get_settings.cache_clear()
    get_settings().public_base_url = None
    get_settings().frontend_public_base_url = None

    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="website",
            projectId=project["id"],
            provider="transbank",
        ),
        base_url="https://www.nuvlystudio.com",
    )

    updated_payment = service.process_webhook(
        "transbank",
        PaymentWebhookPayload(paymentId=payment["id"], status="approved", providerPaymentId="tbk_123"),
    )

    assert updated_payment["status"] == "paid"
    assert updated_payment["websiteUrl"] == f"https://www.nuvlystudio.com/{project['id']}/buildframe-lara"
    assert updated_payment["publishedSnapshotId"] is not None


def test_approved_webhook_marks_payment_paid_and_project_paid() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    service = PaymentService(repository=repository)
    get_settings.cache_clear()
    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="website",
            projectId=project["id"],
            provider="transbank",
        )
    )

    updated_payment = service.process_webhook(
        "transbank",
        PaymentWebhookPayload(paymentId=payment["id"], status="approved", providerPaymentId="tbk_123"),
    )

    stored_project = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    assert updated_payment["status"] == "paid"
    assert updated_payment["websiteUrl"].endswith(f"/{project['id']}/buildframe-lara")
    assert stored_project is not None
    assert stored_project["customerStatus"] == "published"
    assert stored_project["payment"]["status"] == "paid"
    assert stored_project["payment"]["paidAt"] is not None
    assert stored_project["publishedSnapshotId"] is not None
    assert stored_project["statusHistory"][-1]["status"] == "published"


def test_approved_webhook_with_custom_domain_does_not_auto_publish_or_return_nuvly_url() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    service = PaymentService(repository=repository)
    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="website",
            projectId=project["id"],
            provider="transbank",
            withCustomDomain=True,
            customDomain="www.buildframe.cl",
        )
    )

    updated_payment = service.process_webhook(
        "transbank",
        PaymentWebhookPayload(paymentId=payment["id"], status="approved", providerPaymentId="tbk_123"),
    )

    stored_project = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    assert updated_payment["status"] == "paid"
    assert "websiteUrl" not in updated_payment
    assert stored_project is not None
    assert stored_project["customerStatus"] == "paid"
    assert stored_project["publishedSnapshotId"] is None


def test_failed_webhook_marks_payment_failed_and_project_payment_failed() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    service = PaymentService(repository=repository)
    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="website",
            projectId=project["id"],
            provider="mercadopago",
        )
    )

    updated_payment = service.process_webhook(
        "mercadopago",
        PaymentWebhookPayload(paymentId=payment["id"], status="failed", providerPaymentId="mp_123"),
    )

    stored_project = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    assert updated_payment["status"] == "failed"
    assert stored_project is not None
    assert stored_project["customerStatus"] == "payment_failed"
    assert stored_project["payment"]["status"] == "failed"
    assert stored_project["statusHistory"][-1]["status"] == "payment_failed"


def test_manual_confirmation_endpoint_returns_final_website_url() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    service = PaymentService(repository=repository)
    get_settings.cache_clear()
    get_settings().public_base_url = None
    get_settings().frontend_public_base_url = None
    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="website",
            projectId=project["id"],
            provider="mercadopago",
        ),
        base_url="https://www.nuvlystudio.com",
    )

    confirmation = service.confirm_payment_manually(payment["id"], "mercadopago")

    assert confirmation["ok"] is True
    assert confirmation["status"] == "paid"
    assert confirmation["finalUrl"] == f"https://www.nuvlystudio.com/{project['id']}/buildframe-lara"
    assert confirmation["websiteUrl"] == f"https://www.nuvlystudio.com/{project['id']}/buildframe-lara"


def test_manual_confirmation_endpoint_returns_final_invitation_url(future_catalog) -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_invitation_project(repository)
    service = PaymentService(repository=repository)
    get_settings.cache_clear()
    get_settings().public_base_url = None
    get_settings().frontend_public_base_url = None
    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="invitation",
            projectId=project["id"],
            provider="mercadopago",
        ),
        base_url="https://www.nuvlystudio.com",
    )

    confirmation = service.confirm_payment_manually(payment["id"], "mercadopago")

    assert confirmation["ok"] is True
    assert confirmation["status"] == "paid"
    assert confirmation["finalUrl"] == f"https://www.nuvlystudio.com/{project['id']}/genesis-studio"
    assert confirmation["invitationUrl"] == f"https://www.nuvlystudio.com/{project['id']}/genesis-studio"


def test_checkout_and_final_urls_prefer_frontend_public_base_url() -> None:
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    service = PaymentService(repository=repository)
    get_settings.cache_clear()
    get_settings().public_base_url = "https://nuvly-backend-nnrb.onrender.com"
    get_settings().frontend_public_base_url = "https://www.nuvlystudio.com"

    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="website",
            projectId=project["id"],
            provider="mercadopago",
        ),
        base_url="https://internal-backend.example",
    )
    confirmation = service.confirm_payment_manually(payment["id"], "mercadopago")

    assert payment["checkoutUrl"].startswith("https://www.nuvlystudio.com/checkout/mercadopago/")
    assert payment["checkoutBaseUrl"] == "https://www.nuvlystudio.com"
    assert confirmation["finalUrl"] == f"https://www.nuvlystudio.com/{project['id']}/buildframe-lara"


@pytest.mark.parametrize("tier,annual,monthly", [("plus", 99900, 9990), ("pro", 199900, 19990)])
def test_website_checkout_charges_first_year_and_preserves_renewal_terms(tier, annual, monthly, future_catalog):
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    stored = repository.collections[CUSTOMER_WEBSITE_CONFIG.collection][0]
    stored["planTier"] = tier
    # A stale monthly price in a draft must never become the first-year charge.
    stored["metadata"]["basePrice"] = monthly
    service = PaymentService(repository=repository)
    preview = service.preview_checkout(CheckoutPreviewRequest(projectType="website", projectId=project["id"]))
    assert preview["basePrice"] == annual
    assert preview["amount"] == annual
    assert preview["billingTerms"] == {
        "initialMonths": 12,
        "initialAmount": annual,
        "renewalAmount": monthly,
        "renewalPeriod": "monthly",
        "renewalStartsMonth": 13,
    }
    payment = service.create_checkout(
        CreateCheckoutRequest(
            termsAccepted=True,
            termsVersion=WEBSITE_TERMS["version"],
            projectType="website",
            projectId=project["id"],
            provider="transbank",
        )
    )
    assert payment["amount"] == preview["amount"]
    assert payment["billingTerms"] == preview["billingTerms"]
    updated = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    assert updated["payment"]["billingTerms"] == preview["billingTerms"]

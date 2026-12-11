from copy import deepcopy
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from test_website_versions import ApiClient

from app.core.errors import register_exception_handlers
from app.modules.auth.dependencies import get_current_user
from app.modules.domain import customer_routes
from app.modules.domain.repository import DomainRepository
from app.modules.payments.billing import service_renewal


def payment(**changes):
    return {
        "id": "paid-record",
        "projectId": "older-website",
        "projectType": "website",
        "projectTitle": "Web pagada",
        "status": "paid",
        "provider": "transbank",
        "amount": 99900,
        "currency": "CLP",
        "planTier": "plus",
        "paidAt": "2026-11-20T12:00:00Z",
        "environment": "integration",
        "testMode": True,
        **changes,
    }


def test_billing_query_is_owner_scoped_paid_only_bounded_and_sanitized(monkeypatch):
    calls = []

    class Collection:
        def aggregate(self, pipeline, **options):
            calls.append((deepcopy(pipeline), options))
            return iter([{"items": [payment()], "count": [{"total": 24}]}])

    repository = DomainRepository()
    monkeypatch.setattr(
        repository, "collection", lambda name: Collection() if name == "payments" else pytest.fail(name)
    )
    result = repository.customer_billing_page("customer-a", 10, 20)
    assert result == {"items": [payment()], "total": 24}
    pipeline, options = calls[0]
    assert pipeline[0] == {"$match": {"ownerId": "customer-a", "status": "paid"}}
    assert pipeline[1] == {"$sort": {"paidAt": -1, "createdAt": -1, "id": 1}}
    assert pipeline[2]["$facet"]["items"][:2] == [{"$skip": 20}, {"$limit": 10}]
    fields = pipeline[2]["$facet"]["items"][2]["$project"]
    assert not {"gatewayToken", "redirectFields", "termsAcceptance", "ownerEmail", "providerPaymentId"} & fields.keys()
    assert options == {"maxTimeMS": 10000}


def test_billing_without_owner_never_reads_database(monkeypatch):
    repository = DomainRepository()
    monkeypatch.setattr(repository, "collection", lambda *_: pytest.fail("Unauthenticated read"))
    assert repository.customer_billing_page(None, 10, 0) == {"items": [], "total": 0}


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(customer_routes.router, prefix="/api")
    calls = []

    def read(owner_id, limit, skip):
        calls.append((owner_id, limit, skip))
        return {
            "items": [
                payment(
                    gatewayToken="must-not-leak",
                    ownerEmail="private@example.test",
                    billingTerms={"initialMonths": 12, "renewalAmount": 9990, "renewalPeriod": "monthly"},
                )
            ],
            "total": 1,
        }

    monkeypatch.setattr(customer_routes.billing_repository, "customer_billing_page", read)
    monkeypatch.setattr(
        customer_routes.billing_repository,
        "customer_service_dates",
        lambda *args: {
            "firstPublishedAt": "2026-11-13T19:50:00Z",
            "publicationKnown": True,
        },
    )
    app.dependency_overrides[get_current_user] = lambda: {"id": "customer-a", "email": "customer@example.test"}
    return ApiClient(app), calls, app


def test_billing_route_uses_session_identity_and_returns_recorded_payment(client):
    api, calls, _ = client
    response = api.get("/api/customer/billing?ownerId=customer-b&limit=10&skip=0")
    assert response.status_code == 200
    assert calls == [("customer-a", 10, 0)]
    body = response.json()
    assert body["items"][0]["amount"] == 99900
    assert body["items"][0]["testMode"] is True
    assert "gatewayToken" not in body["items"][0] and "ownerEmail" not in body["items"][0]
    assert body["total"] == 1
    assert body["items"][0]["serviceRenewal"]["validUntil"] == "2027-11-13"
    assert body["items"][0]["serviceRenewal"]["renewalAmount"] == 9990


def test_renewal_uses_paid_contract_and_first_publication_not_payment_or_edits():
    record = payment(billingTerms={"initialMonths": 12, "renewalAmount": 9990.0, "renewalPeriod": "monthly"})
    result = service_renewal(
        record,
        {"firstPublishedAt": "2026-11-13T19:50:17Z", "updatedAt": "2026-12-25T12:00:00Z"},
        now=datetime(2026, 11, 25, tzinfo=timezone.utc),
    )
    assert result["validUntil"] == result["nextPaymentAt"] == "2027-11-13"
    assert result["renewalAmount"] == 9990 and result["renewalPeriod"] == "monthly"
    assert result["status"] == "active"


def test_explicit_renewal_dates_override_initial_period_and_keep_chilean_calendar_date():
    record = payment(billingTerms={"initialMonths": 12, "renewalAmount": 9990, "renewalPeriod": "monthly"})
    service = {
        "firstPublishedAt": "2025-11-13T12:00:00Z",
        "subscription": {
            "validUntil": "2027-12-13",
            "nextRenewalAt": "2027-12-13",
            "renewalAmount": 10990,
        },
    }
    result = service_renewal(record, service)
    assert result["validUntil"] == result["nextPaymentAt"] == "2027-12-13"
    assert result["renewalAmount"] == 10990


def test_missing_publication_does_not_start_service_from_payment_date():
    record = payment(billingTerms={"initialMonths": 12, "renewalAmount": 9990, "renewalPeriod": "monthly"})
    result = service_renewal(record, {"publicationKnown": True})
    assert result["validUntil"] is None and result["nextPaymentAt"] is None
    assert result["status"] == "awaiting_publication"
    assert result["renewalAmount"] == 9990


def test_missing_terms_do_not_invent_a_term_or_price_and_invitations_have_no_web_renewal():
    result = service_renewal(payment(), {"firstPublishedAt": "2026-11-13T12:00:00Z"})
    assert result["validUntil"] is None and result["renewalAmount"] is None
    assert result["status"] == "unknown"
    assert service_renewal(payment(projectType="invitation"), {}) is None


def test_renewal_handles_leap_day_chile_timezone_overdue_and_cancellation():
    record = payment(
        termsAcceptance={"billingTerms": {"initialMonths": 12, "renewalAmount": 0, "renewalPeriod": "monthly"}}
    )
    # UTC March 1 is still February 29 in Santiago.
    service = {"firstPublishedAt": "2024-03-01T01:00:00Z"}
    result = service_renewal(record, service, now=datetime(2025, 3, 1, 12, tzinfo=timezone.utc))
    assert result["validUntil"] == "2025-02-28"
    assert result["status"] == "renewal_due" and result["renewalAmount"] == 0
    service["subscription"] = {"status": "cancelled"}
    result = service_renewal(record, service)
    assert result["status"] == "cancelled" and result["nextPaymentAt"] is None


def test_service_dates_are_scoped_to_project_owner_and_fallback_to_first_snapshot(monkeypatch):
    calls = []

    class Collection:
        def __init__(self, name):
            self.name = name

        def find_one(self, filters, fields, **options):
            calls.append((self.name, filters, fields, options))
            return {} if self.name == "customer_websites" else {"publishedAt": "2026-11-13T12:00:00Z"}

    repository = DomainRepository()
    monkeypatch.setattr(repository, "collection", Collection)
    result = repository.customer_service_dates("website", "project-a", "owner-a")
    assert calls[0][1] == {"id": "project-a", "ownerId": "owner-a"}
    assert calls[1][3] == {"sort": [("version", 1)]}
    assert result["firstPublishedAt"] == "2026-11-13T12:00:00Z"


def test_billing_route_requires_authentication(client):
    api, calls, app = client
    app.dependency_overrides.clear()
    assert api.get("/api/customer/billing").status_code == 401
    assert calls == []


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "skip=-1"])
def test_billing_route_rejects_invalid_pagination(client, query):
    api, calls, _ = client
    assert api.get("/api/customer/billing?" + query).status_code == 422
    assert calls == []

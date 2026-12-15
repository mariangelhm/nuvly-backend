"""Phase-one routes reject direct purchases while retaining acquired products."""

from copy import deepcopy

import pytest
from test_commercial_journey import create_web, pay
from test_commercial_journey import journey as journey
from test_payments_flow import _invitation_payload, _website_payload
from test_security_phase1 import exchange

from app.modules.domain.commercial_policy import POLICY
from app.modules.payments.terms import WEBSITE_TERMS


@pytest.mark.parametrize(
    "approval", [None, "pending_visual_approval", "reviewing", "corrections_required", "awaiting_approval"]
)
def test_unapproved_templates_never_discovered_or_acquired(journey, approval):
    payload = _website_payload()
    payload["metadata"]["approvalStatus"] = approval
    template = journey.admin.request("POST", "/api/studio/website-templates", payload, expected=201)
    published = journey.admin.request("POST", f"/api/studio/website-templates/{template['id']}/publish", {})
    assert exchange(journey.app, "GET", "/api/public/website-templates?compact=true")[2] == []
    assert exchange(journey.app, "GET", "/api/public/website-templates/" + template["slug"])[0] == 404
    for selection in [template["id"], published["id"]]:
        journey.a.request("POST", "/api/customer/websites", {"templateId": selection}, expected=404)
    assert (
        journey.admin.request("GET", "/api/studio/website-templates/" + template["id"])["metadata"]["approvalStatus"]
        == approval
    )


@pytest.mark.parametrize("kind", ["pro", "custom", "specialized"])
def test_disabled_web_offers_block_direct_urls_and_selection(journey, kind):
    payload = _website_payload()
    payload["planTier"] = kind if kind != "specialized" else "plus"
    if kind == "specialized":
        payload["templateComponent"] = "web-nails-studio"
    template = journey.admin.request("POST", "/api/studio/website-templates", payload, expected=201)
    journey.admin.request("POST", f"/api/studio/website-templates/{template['id']}/publish", {})
    assert exchange(journey.app, "GET", "/api/public/website-templates?planTier=pro&compact=true")[2] == []
    assert exchange(journey.app, "GET", "/api/public/website-templates/" + template["slug"])[0] == 404
    journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=404)


def test_invitation_catalog_and_api_selection_are_disabled(journey):
    payload = _invitation_payload()
    template = journey.admin.request("POST", "/api/studio/invitation-templates", payload, expected=201)
    journey.admin.request("POST", f"/api/studio/invitation-templates/{template['id']}/publish", {})
    assert exchange(journey.app, "GET", "/api/public/invitation-templates")[2] == []
    assert exchange(journey.app, "GET", "/api/public/invitation-templates/" + template["slug"])[0] == 404
    assert (
        journey.a.request("POST", "/api/customer/invitations", {"templateId": template["id"]}, expected=403)["error"][
            "code"
        ]
        == "COMMERCIAL_PRODUCT_DISABLED"
    )
    xml = exchange(journey.app, "GET", "/api/public/sitemap.xml")[2]
    assert b"/catalogo/invitaciones" not in xml


def test_checkout_rechecks_canonical_availability_and_cannot_trust_customer_metadata(journey):
    template, project = create_web(journey)
    current = journey.repository.collections["website_templates"][0]
    current["metadata"]["approvalStatus"] = "awaiting_approval"
    project_path = "/api/customer/websites/" + project["id"]
    assert journey.a.request("GET", project_path)["id"] == project["id"]
    payload = {
        "projectType": "website",
        "projectId": project["id"],
        "provider": "transbank",
        "termsAccepted": True,
        "termsVersion": WEBSITE_TERMS["version"],
    }
    for endpoint in ["preview", "create-checkout"]:
        response = journey.a.request("POST", "/api/payments/" + endpoint, payload, expected=403)
        assert response["error"]["code"] == "COMMERCIAL_TEMPLATE_UNAVAILABLE"
    journey.b.request("GET", project_path, expected=403)
    current["metadata"]["approvalStatus"] = "visual_approved"
    current["metadata"]["catalogVisible"] = False
    journey.a.request("POST", "/api/payments/create-checkout", payload, expected=403)


@pytest.mark.parametrize("product", ["website", "invitation"])
def test_previously_acquired_disabled_products_keep_edit_publication_and_ownership(journey, monkeypatch, product):
    products = deepcopy(POLICY["availability"]["products"])
    products[product] = {"enabled": True, "plans": ["plus", "pro"]}
    with monkeypatch.context() as legacy:
        legacy.setitem(POLICY["availability"], "products", products)
        payload = _website_payload() if product == "website" else _invitation_payload()
        payload["planTier"] = "pro"
        templates = "website-templates" if product == "website" else "invitation-templates"
        customers = "websites" if product == "website" else "invitations"
        template = journey.admin.request("POST", "/api/studio/" + templates, payload, expected=201)
        journey.admin.request("POST", f"/api/studio/{templates}/{template['id']}/publish", {})
        project = journey.a.request("POST", "/api/customer/" + customers, {"templateId": template["id"]}, expected=201)
        path = "/api/customer/" + customers + "/" + project["id"]
        project = journey.a.request(
            "PUT",
            path,
            {"title": project["title"], "publicSlug": "legacy-acquired", "expectedUpdatedAt": project["updatedAt"]},
        )
        pay(journey, project)
    acquired = journey.a.request("GET", path)
    assert acquired["planTier"] == "pro" and acquired["payment"]["status"] == "paid"
    update = {"title": "Edición legítima conservada", "expectedUpdatedAt": acquired["updatedAt"]}
    if product == "website":
        update["saveAsDraft"] = True
    draft = journey.a.request("PUT", path, update)
    journey.a.request("POST", path + "/publish")
    assert journey.a.request("GET", path)["title"] == draft["title"]
    assert exchange(journey.app, "GET", f"/api/public/{customers}/legacy-acquired")[0] == 200
    journey.b.request("GET", path, expected=403)
    journey.a.request(
        "POST",
        "/api/customer/" + customers,
        {"templateId": template["id"]},
        expected=403 if product == "invitation" else 404,
    )

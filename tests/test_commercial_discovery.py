"""Public availability is independent of technical publication and acquired access."""

from copy import deepcopy

from test_commercial_journey import journey as journey
from test_payments_flow import _website_payload
from test_security_phase1 import exchange


def test_hidden_template_cannot_be_discovered_or_selected_but_existing_draft_survives(journey):
    source = _website_payload()
    source["metadata"].update(
        {
            "collection": "Beauty Collection",
            "description": "Página para peluquería",
            "suggestedThemeIds": ["lumiere-ivory", "lumiere-cocoa"],
            "visualReview": {"notes": "INTERNAL-ONLY"},
        }
    )
    template = journey.admin.request("POST", "/api/studio/website-templates", source, expected=201)
    journey.admin.request("POST", f"/api/studio/website-templates/{template['id']}/publish", {})
    visible = exchange(journey.app, "GET", "/api/public/website-templates")[2]
    assert len(visible) == 1
    assert visible[0]["metadata"]["collection"] == "Beauty Collection"
    assert visible[0]["metadata"]["suggestedThemeIds"] == ["lumiere-ivory", "lumiere-cocoa"]
    assert visible[0]["planTier"] == "plus"
    assert "INTERNAL-ONLY" not in str(visible)
    assert "blocks" not in visible[0] and "pages" not in visible[0]
    draft = journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=201)
    path = "/api/studio/website-templates/" + template["id"]
    current = journey.admin.request("GET", path)
    metadata = deepcopy(current["metadata"])
    metadata["catalogVisible"] = False
    journey.admin.request(
        "PUT",
        path,
        {
            "title": current["title"],
            "slug": current["slug"],
            "metadata": metadata,
            "expectedUpdatedAt": current["updatedAt"],
        },
    )
    assert exchange(journey.app, "GET", "/api/public/website-templates")[2] == []
    assert exchange(journey.app, "GET", "/api/public/website-templates/" + template["slug"])[0] == 404
    journey.b.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=404)
    journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=404)
    assert journey.a.request("GET", "/api/customer/websites/" + draft["id"])["id"] == draft["id"]
    journey.b.request("GET", "/api/customer/websites/" + draft["id"], expected=403)


def test_customer_summary_marks_private_changes_and_clears_after_publication(journey):
    from test_commercial_journey import create_web, pay

    _, project = create_web(journey)
    path = "/api/customer/websites/" + project["id"]
    project = journey.a.request(
        "PUT",
        path,
        {"title": project["title"], "publicSlug": "summary-draft", "expectedUpdatedAt": project["updatedAt"]},
    )
    pay(journey, project)
    published = journey.a.request("GET", path)
    assert published["hasUnpublishedChanges"] is False
    draft = journey.a.request(
        "PUT",
        path,
        {"title": "Nueva identidad privada", "saveAsDraft": True, "expectedUpdatedAt": published["updatedAt"]},
    )
    assert draft["hasUnpublishedChanges"] is True
    summary = journey.a.request("GET", "/api/customer/products")["websites"][0]
    assert summary["hasUnpublishedChanges"] is True
    assert (
        exchange(journey.app, "GET", "/api/public/websites/summary-draft")[2]["snapshot"]["title"] == published["title"]
    )
    journey.a.request("PUT", path, {"title": draft["title"], "expectedUpdatedAt": draft["updatedAt"]})
    assert journey.a.request("GET", "/api/customer/products")["websites"][0]["hasUnpublishedChanges"] is False


def test_sitemap_uses_public_inventory_and_configured_origin(journey):
    from xml.etree.ElementTree import fromstring

    from test_commercial_journey import create_web

    from app.core.config import get_settings

    template, _ = create_web(journey)
    status, headers, xml = exchange(journey.app, "GET", "/api/public/sitemap.xml", {"host": "attacker.test"})
    assert status == 200 and b"application/xml" in headers[b"content-type"]
    locations = [node.text for node in fromstring(xml).iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    origin = get_settings().frontend_public_base_url.rstrip("/")
    assert origin + "/catalogo/webs/" + template["slug"] in locations
    assert all(url.startswith(origin + "/") for url in locations)
    assert not any(part in xml.decode() for part in ["attacker.test", "/checkout", "/customer", "ownerId", "payment"])


def test_sitemap_rejects_unconfigured_origins_and_escapes_xml():
    import pytest

    from app.core.errors import NuvlyError
    from app.modules.domain.commercial_sitemap import build_commercial_sitemap

    for origin in [None, "", "javascript:example", "https://user:secret@example.test", "https://example.test/path"]:
        with pytest.raises(NuvlyError) as error:
            build_commercial_sitemap(origin)
        assert error.value.status_code == 503
    xml = build_commercial_sitemap(
        "https://front.test", [{"slug": "safe&name"}, {"slug": "hidden", "metadata": {"catalogVisible": False}}]
    )
    assert b"safe%26name" in xml and b"hidden" not in xml

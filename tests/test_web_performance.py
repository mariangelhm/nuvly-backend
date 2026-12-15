from copy import deepcopy

from test_commercial_journey import create_web, pay
from test_commercial_journey import journey as journey
from test_payments_flow import _website_payload
from test_security_phase1 import exchange


def test_compact_catalog_keeps_identity_visibility_and_full_detail(journey):
    payload = _website_payload()
    payload["metadata"]["linkedPages"] = [
        {
            "id": "detail",
            "kind": "linked",
            "title": "Details",
            "slug": "details",
            "path": "/details",
            "source": {"blockId": "blk_hero", "blockType": "hero", "sourceChildKey": "details"},
            "blocks": [{**deepcopy(payload["blocks"][0]), "id": "detail-hero"}],
        }
    ]
    template = journey.admin.request("POST", "/api/studio/website-templates", payload, expected=201)
    journey.admin.request("POST", f"/api/studio/website-templates/{template['id']}/publish", {})
    before = deepcopy(journey.repository.collections)
    full = exchange(journey.app, "GET", "/api/public/website-templates")[2]
    compact = exchange(journey.app, "GET", "/api/public/website-templates?compact=true")[2]
    assert compact[0]["id"] == full[0]["id"] == template["id"]
    assert full[0]["metadata"]["linkedPages"][0]["blocks"]
    assert "blocks" not in compact[0]["metadata"]["linkedPages"][0]
    assert compact[0]["metadata"]["linkedPages"][0]["id"] == "detail"
    detail = exchange(journey.app, "GET", "/api/public/website-templates/" + template["slug"])[2]
    assert detail["snapshot"]["pages"][1]["blocks"]
    assert journey.repository.collections == before


def test_public_etag_revalidates_after_visibility_and_publication_checks(journey):
    template, project = create_web(journey)
    url = "/api/public/website-templates/" + template["slug"]
    status, headers, _ = exchange(journey.app, "GET", url)
    assert status == 200 and b"must-revalidate" in headers[b"cache-control"]
    tag = headers[b"etag"].decode()
    status, _, body = exchange(journey.app, "GET", url, {"if-none-match": tag})
    assert status == 304 and body == b""
    path = "/api/studio/website-templates/" + template["id"]
    current = journey.admin.request("GET", path)
    journey.admin.request(
        "PUT",
        path,
        {
            "title": current["title"],
            "slug": current["slug"],
            "metadata": {**current["metadata"], "catalogVisible": False},
            "expectedUpdatedAt": current["updatedAt"],
        },
    )
    assert exchange(journey.app, "GET", url, {"if-none-match": tag})[0] == 404
    # Existing acquired drafts retain their owner protections.
    journey.b.request("GET", "/api/customer/websites/" + project["id"], expected=403)


def test_public_cache_tracks_snapshot_not_private_draft(journey):
    _, project = create_web(journey)
    path = "/api/customer/websites/" + project["id"]
    project = journey.a.request(
        "PUT",
        path,
        {"title": project["title"], "publicSlug": "performance-cache", "expectedUpdatedAt": project["updatedAt"]},
    )
    pay(journey, project)
    url = "/api/public/websites/performance-cache"
    status, headers, original = exchange(journey.app, "GET", url)
    assert status == 200
    tag = headers[b"etag"].decode()
    paid = journey.a.request("GET", path)
    draft = journey.a.request(
        "PUT", path, {"title": "Private new title", "saveAsDraft": True, "expectedUpdatedAt": paid["updatedAt"]}
    )
    assert exchange(journey.app, "GET", url, {"if-none-match": tag})[0] == 304
    journey.a.request("PUT", path, {"title": draft["title"], "expectedUpdatedAt": draft["updatedAt"]})
    status, headers, current = exchange(journey.app, "GET", url, {"if-none-match": tag})
    assert status == 200 and headers[b"etag"].decode() != tag
    assert current["snapshot"]["title"] != original["snapshot"]["title"]
    status, headers, _ = exchange(journey.app, "GET", path, {**journey.a.headers, "if-none-match": tag})
    assert status == 200 and headers[b"cache-control"] == b"no-store"


def test_card_projection_excludes_content_and_private_fields():
    from app.modules.domain.catalog_cards import CARD_PROJECTION

    assert CARD_PROJECTION["metadata.collection"] == 1
    assert CARD_PROJECTION["metadata.linkedPages.id"] == 1
    assert not any(
        key in CARD_PROJECTION
        for key in ["blocks", "pages", "styles", "ownerId", "payment", "metadata.linkedPages.blocks"]
    )

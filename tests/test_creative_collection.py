"""Creative presets retain the existing isolated Basic publication journey."""

import json
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest
from test_commercial_journey import (
    exchange,
    pay,
)
from test_commercial_journey import journey as journey
from test_commercial_journey import (
    test_beauty_basic_real_preset_edit_reload_quota_isolation_and_publication as exercise_preset,
)


@pytest.fixture(scope="module", params=[("epoque", 9, 16), ("prisma", 10, 16), ("gala", 9, 16)])
def creative_payload(request):
    slug, pages, images = request.param
    frontend = Path(__file__).parents[2] / "wedding_invitations_catalog"
    result = subprocess.run(
        ["node", "scripts/template-fixture.mjs", f"web-{slug}-01"],
        cwd=frontend,
        capture_output=True,
        encoding="utf-8",
        check=True,
        timeout=60,
    )
    return json.loads(result.stdout), pages, images


def test_creative_basic_edit_reload_quota_isolation_and_local_publication(journey, creative_payload):
    exercise_preset(journey, creative_payload)


def test_project_identity_edits_survive_api_and_public_snapshot(journey, creative_payload):
    source, _, _ = creative_payload
    source = deepcopy(source)
    source.setdefault("metadata", {})["catalogVisible"] = True
    source["metadata"]["approvalStatus"] = "visual_approved"  # Isolated fixture only.
    template = journey.admin.request("POST", "/api/studio/website-templates", source, expected=201)
    journey.admin.request("POST", f"/api/studio/website-templates/{template['id']}/publish", {})
    project = journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=201)
    path = "/api/customer/websites/" + project["id"]
    pages = deepcopy(project["pages"])
    portfolio = next(b for p in pages for b in p["blocks"] if b["id"].endswith("_portfolio"))
    collection = portfolio["props"]["collections"]["itemsText"]
    first = collection["items"][0]
    preserved = deepcopy(first)
    first.update(name="Mi proyecto creativo", description="", location="")
    removed = collection["items"].pop(2)["id"]
    collection["items"][1].update(media={"url": "", "enabled": False}, enabled=False)
    collection["items"].reverse()
    for index, row in enumerate(collection["items"]):
        row["order"] = index
    collection["categories"][0]["name"] = "Mi categoría"
    collection["categories"].reverse()
    for index, row in enumerate(collection["categories"]):
        row["order"] = index
    portfolio.update(variant="PE4-Filtered-Masonry", variantCode="PE4-Filtered-Masonry")

    def confirm(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "demoContent" and isinstance(item, dict):
                    fields = item.get("fields", item)
                    for field, state in fields.items():
                        if state == "demo":
                            fields[field] = "confirmed"
                else:
                    confirm(item)
        elif isinstance(value, list):
            for item in value:
                confirm(item)

    confirm(pages)
    saved = journey.a.request(
        "PUT",
        path,
        {
            "title": project["title"],
            "pages": pages,
            "publicSlug": "creative-projects-local",
            "expectedUpdatedAt": project["updatedAt"],
        },
    )
    reloaded = journey.a.request("GET", path)
    assert reloaded["pages"] == saved["pages"]
    block = next(b for p in reloaded["pages"] for b in p["blocks"] if b["id"] == portfolio["id"])
    rows = block["props"]["collections"]["itemsText"]["items"]
    edited = next(row for row in rows if row["id"] == preserved["id"])
    assert edited["name"] == "Mi proyecto creativo"
    assert edited["description"] == "" and edited["location"] == ""
    assert edited["media"] == preserved["media"]
    assert edited["categoryId"] == preserved["categoryId"]
    assert "action" not in edited and "action" not in preserved
    assert not any(row["id"] == removed for row in rows)
    assert any(
        page.get("sourceItemId") == edited["id"] and page["blockId"] == portfolio["id"] for page in reloaded["pages"]
    )
    journey.b.request(
        "PUT", path, {"title": saved["title"], "pages": pages, "expectedUpdatedAt": saved["updatedAt"]}, expected=403
    )
    pay(journey, saved)
    published = journey.a.request("GET", path)
    status, _, public = exchange(journey.app, "GET", "/api/public/websites/" + published["publicSlug"])
    assert status == 200
    public_block = next(b for p in public["snapshot"]["pages"] for b in p["blocks"] if b["id"] == portfolio["id"])
    public_rows = public_block["props"]["collections"]["itemsText"]["items"]
    assert [row["id"] for row in public_rows] == [row["id"] for row in rows if row.get("enabled") is not False]
    assert next(row for row in public_rows if row["id"] == edited["id"])["media"] == preserved["media"]

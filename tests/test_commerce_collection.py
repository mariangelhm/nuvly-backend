"""Commerce presets use the existing isolated Basic publication journey."""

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


@pytest.fixture(scope="module", params=[("flora", 4, 16), ("tierra", 4, 14), ("aura", 4, 16), ("atelier", 4, 16)])
def commerce_payload(request):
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


def test_commerce_basic_edit_reload_quota_isolation_and_local_publication(journey, commerce_payload):
    exercise_preset(journey, commerce_payload)


def test_product_identity_edits_persist_through_api_and_public_snapshot(journey, commerce_payload):
    source, _, _ = commerce_payload
    source = deepcopy(source)
    source.setdefault("metadata", {})["catalogVisible"] = True
    source["metadata"]["approvalStatus"] = "visual_approved"  # Isolated fixture only.
    template = journey.admin.request("POST", "/api/studio/website-templates", source, expected=201)
    journey.admin.request("POST", f"/api/studio/website-templates/{template['id']}/publish", {})
    project = journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=201)
    path = "/api/customer/websites/" + project["id"]
    pages = deepcopy(project["pages"])
    block = next(b for p in pages for b in p["blocks"] if b["type"] == "products")
    collection = block["props"]["collections"]["itemsText"]
    first = collection["items"][0]
    preserved = deepcopy(first)
    first.update(
        name="Mi producto personalizado",
        description="",
        priceMode="from",
        price="1234.50",
        currency="USD",
        availability="order",
    )
    duplicate = deepcopy(first)
    duplicate["id"] += "-copy"
    for key in ["gallery", "attributes", "tags"]:
        for row in duplicate.get(key, []):
            row["id"] += "-copy"
    removed_id = collection["items"].pop(2)["id"]
    collection["items"][1].update(
        media={"url": "", "enabled": False}, gallery=[], enabled=False, priceMode="fixed", price=""
    )
    collection["items"].append(duplicate)
    collection["items"].reverse()
    for order, item in enumerate(collection["items"]):
        item["order"] = order
    collection["categories"][0]["name"] = "Mi categoría"
    collection["categories"].reverse()
    for order, category in enumerate(collection["categories"]):
        category["order"] = order
    block.update(variant="PR3-List", variantCode="PR3-List")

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
            "publicSlug": "commerce-products-local",
            "expectedUpdatedAt": project["updatedAt"],
        },
    )
    reloaded = journey.a.request("GET", path)
    assert reloaded["pages"] == saved["pages"]
    products = next(b for p in reloaded["pages"] for b in p["blocks"] if b["type"] == "products")
    rows = products["props"]["collections"]["itemsText"]["items"]
    edited = next(row for row in rows if row["id"] == preserved["id"])
    assert edited["media"] == preserved["media"]
    assert edited["categoryId"] == preserved["categoryId"]
    assert edited["action"] == preserved["action"]
    assert edited["price"] == "1234.50" and edited["currency"] == "USD"
    assert edited["description"] == "" and edited["availability"] == "order"
    assert not any(row["id"] == removed_id for row in rows)
    assert len({row["id"] for row in rows}) == 8
    assert products["variant"] == "PR3-List"
    journey.b.request(
        "PUT", path, {"title": saved["title"], "pages": pages, "expectedUpdatedAt": saved["updatedAt"]}, expected=403
    )
    pay(journey, saved)
    published = journey.a.request("GET", path)
    status, _, public = exchange(journey.app, "GET", "/api/public/websites/" + published["publicSlug"])
    assert status == 200
    public_products = next(b for p in public["snapshot"]["pages"] for b in p["blocks"] if b["type"] == "products")

    # The public projection deliberately omits hidden products, unused
    # categories and private demonstration-review metadata.
    def without_demo(value):
        if isinstance(value, dict):
            return {key: without_demo(item) for key, item in value.items() if key != "demoContent"}
        if isinstance(value, list):
            return [without_demo(item) for item in value]
        return value

    visible = [row for row in rows if row.get("enabled") is not False]
    public_collection = public_products["props"]["collections"]["itemsText"]
    assert public_collection["items"] == without_demo(visible)
    used_categories = {row.get("categoryId") for row in visible}
    categories = products["props"]["collections"]["itemsText"]["categories"]
    assert public_collection["categories"] == without_demo(
        [
            category
            for category in categories
            if category["id"] in used_categories and category.get("enabled") is not False
        ]
    )

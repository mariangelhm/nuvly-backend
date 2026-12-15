"""Point 14 appearance through real authenticated APIs and isolated repositories."""

import json
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest
from test_catalog_refinements import confirm_fixture_demo
from test_commercial_journey import journey as journey
from test_commercial_journey import pay
from test_security_phase1 import exchange


@pytest.mark.parametrize("slug", ["lumiere", "savour", "singular"])
def test_personalized_appearance_draft_snapshot_and_conflict(journey, slug):
    frontend = Path(__file__).parents[2] / "wedding_invitations_catalog"
    source = json.loads(
        subprocess.run(
            ["node", "scripts/template-fixture.mjs", f"web-{slug}-01", "--customize"],
            cwd=frontend,
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=60,
        ).stdout
    )
    confirm_fixture_demo(source)
    source.setdefault("metadata", {})["catalogVisible"] = True
    source["metadata"]["approvalStatus"] = "visual_approved"  # Isolated fixture only.
    template = journey.admin.request("POST", "/api/studio/website-templates", source, expected=201)
    journey.admin.request("POST", f"/api/studio/website-templates/{template['id']}/publish", {})
    project = journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=201)
    path = "/api/customer/websites/" + project["id"]
    project = journey.a.request(
        "PUT",
        path,
        {
            "title": "Mi negocio",
            "publicSlug": "customization-" + slug,
            "styles": source["styles"],
            "pages": source["pages"],
            "expectedUpdatedAt": project["updatedAt"],
        },
    )
    pay(journey, project)
    paid = journey.a.request("GET", path)
    public_path = "/api/public/websites/" + paid["publicSlug"]
    public_a = exchange(journey.app, "GET", public_path)[2]["snapshot"]
    assert public_a["styles"]["colors"]["accentColor"] == "#234567"
    pages = deepcopy(paid["pages"])
    hero = next(b for b in pages[0]["blocks"] if b["type"] == "hero")
    assert hero["settings"]["titleColor"] == "#123456"
    assert hero["settings"]["mediaPresentation"]["mediaImage"]["focalPoint"] == {"x": 20, "y": 70}
    assert hero["props"]["subtitle"] == ""
    hero["props"]["title"] = "Mi borrador privado B"
    styles = deepcopy(paid["styles"])
    styles["colors"]["accentColor"] = "#345678"
    draft = journey.a.request(
        "PUT",
        path,
        {
            "title": paid["title"],
            "styles": styles,
            "pages": pages,
            "saveAsDraft": True,
            "expectedUpdatedAt": paid["updatedAt"],
        },
    )
    assert exchange(journey.app, "GET", public_path)[2]["snapshot"] == public_a
    reloaded = journey.a.request("GET", path)
    assert reloaded["styles"] == draft["styles"]
    assert reloaded["pages"] == draft["pages"]
    journey.a.request(
        "PUT", path, {"title": "Stale edit", "expectedUpdatedAt": paid["updatedAt"], "saveAsDraft": True}, expected=409
    )
    journey.b.request("PUT", path, {"title": "Wrong owner", "expectedUpdatedAt": draft["updatedAt"]}, expected=403)
    assert journey.a.request("GET", path)["pages"] == reloaded["pages"]
    journey.a.request("POST", path + "/publish")
    public_b = exchange(journey.app, "GET", public_path)[2]["snapshot"]
    assert public_b["styles"]["colors"]["accentColor"] == "#345678"
    public_hero = next(b for b in public_b["pages"][0]["blocks"] if b["id"] == hero["id"])
    assert public_hero["props"]["title"] == "Mi borrador privado B"
    assert public_hero["settings"]["mediaPresentation"] == hero["settings"]["mediaPresentation"]
    assert [p["id"] for p in public_b["pages"]] == [p["id"] for p in public_a["pages"]]

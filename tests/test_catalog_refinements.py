"""All initial catalogue compositions through isolated draft/publication APIs."""

import json
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest
from test_commercial_journey import journey as journey
from test_commercial_journey import pay
from test_payments_flow import future_catalog as future_catalog
from test_security_phase1 import exchange

SLUGS = "lumiere maison distrito muse serein miga savour ritual bonbon street-bite arista lexa norte forma calma vital impulso alba flora tierra aura atelier epoque prisma gala tempo agora patitas huella singular".split()


def confirm_fixture_demo(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "demoContent" and isinstance(item, dict):
                fields = item.get("fields", item)
                for name, state in fields.items():
                    if state == "demo":
                        fields[name] = "confirmed"
            else:
                confirm_fixture_demo(item)
    elif isinstance(value, list):
        for item in value:
            confirm_fixture_demo(item)


@pytest.mark.parametrize("slug", SLUGS)
def test_catalogue_draft_reload_private_edit_and_republication(journey, slug):
    frontend = Path(__file__).parents[2] / "wedding_invitations_catalog"
    source = json.loads(
        subprocess.run(
            ["node", "scripts/template-fixture.mjs", f"web-{slug}-01"],
            cwd=frontend,
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=60,
        ).stdout
    )
    assert_persistence(journey, source, slug)


def assert_persistence(journey, source, slug):
    source.setdefault("metadata", {})["catalogVisible"] = True
    source["metadata"]["approvalStatus"] = "visual_approved"  # Isolated fixture only.
    template = journey.admin.request("POST", "/api/studio/website-templates", source, expected=201)
    template_path = "/api/studio/website-templates/" + template["id"]
    journey.admin.request("POST", template_path + "/publish", {})
    original = journey.admin.request("GET", template_path)
    project = journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=201)
    path = "/api/customer/websites/" + project["id"]
    pages = deepcopy(project["pages"])
    confirm_fixture_demo(pages)
    hero = next(b for b in pages[0]["blocks"] if b["type"] == "hero")
    variant, image = hero["variant"], hero["props"]["mediaImage"]
    hero["props"]["title"] = f"Mi identidad {slug}"
    project = journey.a.request(
        "PUT",
        path,
        {
            "title": project["title"],
            "pages": pages,
            "publicSlug": f"refinement-{slug}",
            "expectedUpdatedAt": project["updatedAt"],
        },
    )
    restored = journey.a.request("GET", path)
    assert restored["pages"] == project["pages"]
    assert restored["planTier"] == source["planTier"]
    assert [p["id"] for p in restored["pages"]] == [p["id"] for p in pages]
    pay(journey, project)
    paid = journey.a.request("GET", path)
    public_path = "/api/public/websites/" + paid["publicSlug"]
    public = exchange(journey.app, "GET", public_path)[2]["snapshot"]
    visible = next(b for b in public["pages"][0]["blocks"] if b["id"] == hero["id"])
    assert visible["variant"] == variant
    assert visible["props"]["title"] == f"Mi identidad {slug}"
    assert visible["props"]["mediaImage"] == image
    hero["props"]["title"] = f"Borrador privado {slug}"
    hero["props"]["subtitle"] = ""
    hero["props"]["mediaImage"] = ""
    hero.setdefault("settings", {})["clearedMediaFields"] = ["mediaImage"]
    draft = journey.a.request(
        "PUT",
        path,
        {
            "title": paid["title"],
            "pages": pages,
            "saveAsDraft": True,
            "expectedUpdatedAt": paid["updatedAt"],
        },
    )
    assert exchange(journey.app, "GET", public_path)[2]["snapshot"] == public
    assert journey.a.request("GET", path)["pages"] == draft["pages"]
    journey.a.request("POST", path + "/publish")
    after = exchange(journey.app, "GET", public_path)[2]["snapshot"]
    visible = next(b for b in after["pages"][0]["blocks"] if b["id"] == hero["id"])
    assert visible["variant"] == variant
    assert visible["props"]["title"] == f"Borrador privado {slug}"
    assert visible["props"]["subtitle"] == ""
    assert visible["props"]["mediaImage"] == ""
    assert journey.admin.request("GET", template_path) == original


HISTORICAL_FOLDER = Path(__file__).parents[2] / "wedding_invitations_catalog/.test-temp/point13bc-historical-revisions"


@pytest.mark.skipif(not HISTORICAL_FOLDER.exists(), reason="Requires private local revisions from a read-only export")
@pytest.mark.usefixtures("future_catalog")
@pytest.mark.parametrize(
    "identifier", ["wtpl_8cfa7286fe0541f0", "wtpl_2cd7e465231d4c3b", "wtpl_dc29b28338bf4296", "wtpl_34756387b41d49b3"]
)
def test_historical_revision_isolated_publication(journey, identifier):
    frontend = HISTORICAL_FOLDER.parents[1]
    source = json.loads(
        subprocess.run(
            ["node", "scripts/template-fixture.mjs", "--revision", str(HISTORICAL_FOLDER / (identifier + ".json"))],
            cwd=frontend,
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=60,
        ).stdout
    )
    assert_persistence(journey, source, identifier.removeprefix("wtpl_"))

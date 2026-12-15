"""Comparison identity through existing isolated auth, draft and publication APIs."""

import json
import subprocess
from copy import deepcopy
from pathlib import Path

from test_commercial_journey import journey as journey
from test_commercial_journey import pay
from test_security_phase1 import exchange


def test_semantic_pair_survives_variants_publication_private_edit_and_republication(journey):
    frontend = Path(__file__).parents[2] / "wedding_invitations_catalog"
    source = json.loads(
        subprocess.run(
            ["node", "scripts/template-fixture.mjs", "web-lumiere-01"],
            cwd=frontend,
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=60,
        ).stdout
    )
    source.setdefault("metadata", {})["catalogVisible"] = True
    source["metadata"]["approvalStatus"] = "visual_approved"  # Isolated fixture only.
    template = journey.admin.request("POST", "/api/studio/website-templates", source, expected=201)
    journey.admin.request("POST", "/api/studio/website-templates/" + template["id"] + "/publish", {})
    project = journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=201)
    path = "/api/customer/websites/" + project["id"]
    pages = deepcopy(project["pages"])
    pair = next(block for block in pages[0]["blocks"] if block["type"] == "beforeAfter")
    pair["props"].update(
        beforeImage="/assets/comparison-demos/manicure/before.webp",
        afterImage="/assets/comparison-demos/manicure/after.webp",
        beforeAlt="Initial natural nails",
        afterAlt="Same hand with cosmetic polish",
        initialPosition=0,
    )

    def confirm(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "demoContent" and isinstance(item, dict):
                    for field, state in item.get("fields", item).items():
                        if state == "demo":
                            item.get("fields", item)[field] = "confirmed"
                else:
                    confirm(item)
        elif isinstance(value, list):
            for item in value:
                confirm(item)

    confirm(pages)
    for variant in [
        "BAE1-Slider-Classic",
        "BAE2-Fade-Interaction",
        "BAE3-Diagonal-Split",
        "BAA1-Lens-Magnifier-Effect",
        "BAA2-3D-Card-Flip",
        "BAP1-Curtain-Reveal-Parallax",
    ]:
        pair["variant"] = pair["variantCode"] = variant
        project = journey.a.request(
            "PUT",
            path,
            {
                "title": project["title"],
                "pages": pages,
                "publicSlug": "comparison-semantic-test",
                "expectedUpdatedAt": project["updatedAt"],
            },
        )
        restored = journey.a.request("GET", path)
        actual = next(block for block in restored["pages"][0]["blocks"] if block["id"] == pair["id"])
        assert actual["props"]["beforeImage"].endswith("/manicure/before.webp")
        assert actual["props"]["afterImage"].endswith("/manicure/after.webp")
        assert actual["props"]["beforeAlt"] == "Initial natural nails"
        assert actual["props"]["afterAlt"] == "Same hand with cosmetic polish"

    pay(journey, project)
    paid = journey.a.request("GET", path)
    public_path = "/api/public/websites/" + paid["publicSlug"]
    public = exchange(journey.app, "GET", public_path)[2]["snapshot"]
    before = next(block for block in public["pages"][0]["blocks"] if block["id"] == pair["id"])
    assert before["props"]["beforeImage"].endswith("/manicure/before.webp")
    pair["props"]["beforeImage"] = ""
    pair["settings"]["clearedMediaFields"] = ["beforeImage"]
    project = journey.a.request(
        "PUT",
        path,
        {"title": paid["title"], "pages": pages, "saveAsDraft": True, "expectedUpdatedAt": paid["updatedAt"]},
    )
    assert exchange(journey.app, "GET", public_path)[2]["snapshot"] == public
    journey.a.request("POST", path + "/publish")
    after = exchange(journey.app, "GET", public_path)[2]["snapshot"]
    actual = next(block for block in after["pages"][0]["blocks"] if block["id"] == pair["id"])
    assert actual["props"]["beforeImage"] == ""
    assert actual["props"]["afterImage"].endswith("/manicure/after.webp")
    assert (
        next(
            block
            for block in journey.admin.request("GET", "/api/studio/website-templates/" + template["id"])["pages"][0][
                "blocks"
            ]
            if block["id"] == pair["id"]
        )["props"]["beforeImage"]
        != ""
    )

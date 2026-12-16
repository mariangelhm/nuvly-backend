"""Final five Basic presets use the existing isolated API publication journey."""

import pytest
from frontend_fixtures import frontend_payload
from test_commercial_journey import (
    exchange,
)
from test_commercial_journey import journey as journey
from test_commercial_journey import (
    test_beauty_basic_real_preset_edit_reload_quota_isolation_and_publication as exercise_preset,
)


@pytest.fixture(
    scope="module",
    params=[("tempo", 4, 16), ("agora", 4, 12), ("patitas", 5, 16), ("huella", 5, 16), ("singular", 5, 14)],
)
def final_catalog_payload(request):
    slug, pages, images = request.param
    return frontend_payload(f"web-{slug}-01"), pages, images


def test_final_basic_edit_reload_permissions_quota_and_publication(journey, final_catalog_payload):
    exercise_preset(journey, final_catalog_payload)
    project = journey.repository.collections["customer_websites"][0]
    path = "/api/customer/websites/" + project["id"]
    current = journey.a.request("GET", path)
    public_path = "/api/public/websites/" + current["publicSlug"]
    previous = exchange(journey.app, "GET", public_path)[2]["snapshot"]
    updated = journey.a.request(
        "PUT",
        path,
        {
            "title": "Edición privada del catálogo final",
            "saveAsDraft": True,
            "expectedUpdatedAt": current["updatedAt"],
        },
    )
    assert exchange(journey.app, "GET", public_path)[2]["snapshot"]["title"] == previous["title"]
    journey.a.request("POST", path + "/publish")
    public = exchange(journey.app, "GET", public_path)[2]["snapshot"]
    assert public["title"] == updated["title"]
    assert public["planTier"] == "plus"

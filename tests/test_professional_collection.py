"""Real Professional presets through the isolated shared publication journey."""

import json
import subprocess
from pathlib import Path

import pytest
from test_commercial_journey import journey as journey
from test_commercial_journey import (
    test_beauty_basic_real_preset_edit_reload_quota_isolation_and_publication as exercise_preset,
)


@pytest.fixture(scope="module", params=[("arista", 8, 16), ("lexa", 3, 12), ("norte", 4, 12), ("forma", 8, 16)])
def professional_payload(request):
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


def test_professional_basic_edit_reload_quota_isolation_and_local_publication(journey, professional_payload):
    exercise_preset(journey, professional_payload)

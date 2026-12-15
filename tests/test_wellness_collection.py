"""Health & Wellness presets use the existing isolated publication journey."""

import json
import subprocess
from pathlib import Path

import pytest
from test_commercial_journey import journey as journey
from test_commercial_journey import (
    test_beauty_basic_real_preset_edit_reload_quota_isolation_and_publication as exercise_preset,
)


@pytest.fixture(scope="module", params=[("calma", 4, 10), ("vital", 4, 16), ("impulso", 5, 16), ("alba", 4, 14)])
def wellness_payload(request):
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


def test_wellness_basic_edit_reload_quota_isolation_and_local_publication(journey, wellness_payload):
    exercise_preset(journey, wellness_payload)

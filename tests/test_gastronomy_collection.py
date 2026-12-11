"""Real Gastronomy seeds through isolated auth, services and publication routes."""

import json
import subprocess
from pathlib import Path

import pytest
from test_commercial_journey import journey as journey
from test_commercial_journey import (
    test_beauty_basic_real_preset_edit_reload_quota_isolation_and_publication as exercise_preset,
)


@pytest.fixture(
    scope="module", params=[("miga", 14), ("savour", 16), ("ritual", 14), ("bonbon", 16), ("street-bite", 15)]
)
def gastronomy_payload(request):
    slug, images = request.param
    frontend = Path(__file__).parents[2] / "wedding_invitations_catalog"
    result = subprocess.run(
        ["node", "scripts/template-fixture.mjs", f"web-{slug}-01"],
        cwd=frontend,
        capture_output=True,
        encoding="utf-8",
        check=True,
        timeout=60,
    )
    return json.loads(result.stdout), 3, images


def test_gastronomy_basic_edit_reload_quota_isolation_and_local_publication(journey, gastronomy_payload):
    # Reuse the exact Beauty route journey: isolated DB and simulated gateway.
    # No external deployment, real payment, mail or application .env is used.
    exercise_preset(journey, gastronomy_payload)

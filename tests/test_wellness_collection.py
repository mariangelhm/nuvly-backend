"""Health & Wellness presets use the existing isolated publication journey."""

import pytest
from frontend_fixtures import frontend_payload
from test_commercial_journey import journey as journey
from test_commercial_journey import (
    test_beauty_basic_real_preset_edit_reload_quota_isolation_and_publication as exercise_preset,
)


@pytest.fixture(scope="module", params=[("calma", 4, 10), ("vital", 4, 16), ("impulso", 5, 16), ("alba", 4, 14)])
def wellness_payload(request):
    slug, pages, images = request.param
    return frontend_payload(f"web-{slug}-01"), pages, images


def test_wellness_basic_edit_reload_quota_isolation_and_local_publication(journey, wellness_payload):
    exercise_preset(journey, wellness_payload)

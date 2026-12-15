import json
from copy import deepcopy
from pathlib import Path

import pytest
from test_pricing_catalog import InMemoryPricingRepository

from app.core.errors import NuvlyError
from app.modules.domain.commercial_policy import POLICY, apply_website_visual_policy
from app.modules.domain.commercial_rules import CommercialRulesService
from app.modules.pricing.seed import COMPONENT_SEEDS
from app.modules.pricing.service import CatalogService, ensure_pricing_seed


def catalog():
    repository = InMemoryPricingRepository()
    ensure_pricing_seed(repository=repository)
    return repository, CatalogService(repository=repository).list_components_for_catalog(
        "website", "beauty_salon", "plus"
    )


def test_reviewed_informational_variants_are_included_without_extras_and_invitation_rules_unchanged():
    _, response = catalog()
    count = 0
    for component in response["components"]:
        for variant in component["variants"]:
            if variant["variantCode"] in POLICY["visualVariants"].get(component["componentCode"], []):
                assert variant["status"] == "included"
                assert not variant["locked"]
                assert variant["extraPrice"] is None
                count += 1
    assert count > 100
    for seed in COMPONENT_SEEDS:
        if seed["productType"] == "invitation":
            assert apply_website_visual_policy(deepcopy(seed)) == seed


@pytest.mark.parametrize(
    "component,variant",
    [
        ("mantenedor", "MTP1-Configurable-Maintainer"),
        ("dashboard", "DBP1-SaaS-Operations-Board"),
        ("navigation", "MP3-Organic-Login"),
        ("leadForm", "LFP1-Multi-Step"),
        ("leadForm", "LFP2-Map-Lead"),
    ],
)
def test_tampered_basic_documents_cannot_grant_operational_permissions(component, variant):
    repository, _ = catalog()
    document = {
        "productType": "website",
        "planTier": "plus",
        "templateCategory": "beauty_salon",
        "blocks": [{"type": component, "variant": variant, "tier": "core", "variantTier": "core"}],
    }
    with pytest.raises(NuvlyError):
        CommercialRulesService(repository).validate_document(document)


def test_policy_client_copy_and_existing_numeric_limits_are_identical():
    source = Path(__file__).parents[1] / "app/modules/domain/commercial_policy.json"
    client = Path(__file__).parents[2] / "wedding_invitations_catalog/src/modules/studio/data/commercialPolicy.json"
    assert json.loads(source.read_text(encoding="utf-8")) == json.loads(client.read_text(encoding="utf-8"))
    assert POLICY["resources"]["websiteImages"] == {"essential": 16, "plus": 16, "pro": 24, "custom": 60}
    assert POLICY["resources"]["invitationImages"] == {"essential": 8, "plus": 8, "pro": 16, "custom": 60}
    assert POLICY["resources"]["videos"] == {"essential": 0, "plus": 0, "pro": 1, "custom": 1}

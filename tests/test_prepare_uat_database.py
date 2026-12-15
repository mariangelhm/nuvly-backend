import pytest

from scripts.prepare_uat_database import complete_catalog, digest, validate_destination, validate_templates


@pytest.mark.parametrize("name", ["nuvly_prod", "nuvly_dev", "production", "nuvly_validation_test", ""])
def test_uat_provisioning_refuses_other_destinations(name):
    with pytest.raises(ValueError, match="UAT_DESTINATION_REQUIRED"):
        validate_destination(name, "nuvly_dev", [])


def test_uat_provisioning_refuses_existing_or_configured_destination():
    with pytest.raises(ValueError, match="EXISTING_DATABASE_REFUSED"):
        validate_destination("nuvly_uat", "nuvly_dev", ["nuvly_prod", "nuvly_uat"])
    with pytest.raises(ValueError, match="UAT_DESTINATION_REQUIRED"):
        validate_destination("nuvly_uat", "nuvly_uat", [])
    validate_destination("nuvly_uat", "nuvly_dev", ["nuvly_dev", "nuvly_prod"])


def test_reference_digest_detects_price_changes_without_order_dependency():
    original = [{"id": "a", "price": 100}, {"id": "b", "price": 200}]
    assert digest(original) == digest(list(reversed(original)))
    assert digest(original) != digest([{"id": "a", "price": 1}, original[1]])


def test_incomplete_template_inventory_is_refused():
    with pytest.raises(ValueError, match="EXPECTED_61_BASIC_TEMPLATES"):
        validate_templates([])


def test_catalog_completion_preserves_existing_prices_variants_and_source():
    source = {
        "pricing_plans": [{"id": "plan", "basePrice": 12345}],
        "pricing_components": [
            {
                "id": "hero",
                "productType": "website",
                "componentCode": "hero",
                "variants": [{"variantCode": "H1", "extraPrice": 456, "active": False}],
            }
        ],
        "template_categories": [],
    }
    before = digest([source])
    result = complete_catalog(source)
    assert digest([source]) == before
    assert result["pricing_plans"] == source["pricing_plans"]
    hero = result["pricing_components"][0]
    assert hero["variants"][0] == source["pricing_components"][0]["variants"][0]
    assert any(item["variantCode"] == "HE7-Boutique-Spread" for item in hero["variants"])
    assert complete_catalog(result) == result


def test_editor_whatsapp_counterpart_keeps_the_legacy_definition_and_prices():
    legacy = {
        "id": "legacy",
        "productType": "website",
        "componentCode": "whatsapp_floating",
        "variants": [{"variantCode": "WA1", "extraPrice": 123, "active": False}],
    }
    source = {"pricing_plans": [], "pricing_components": [legacy], "template_categories": []}
    result = complete_catalog(source)
    historical = next(item for item in result["pricing_components"] if item["componentCode"] == "whatsapp_floating")
    current = next(item for item in result["pricing_components"] if item["componentCode"] == "whatsappFloating")
    assert current["id"] != historical["id"]
    assert current["variants"] == historical["variants"]
    assert current["variants"][0] == legacy["variants"][0]

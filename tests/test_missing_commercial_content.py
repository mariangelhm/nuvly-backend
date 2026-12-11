from copy import deepcopy

import pytest
from pydantic import ValidationError
from test_payments_flow import InMemoryDomainRepository, _create_customer_project

from app.core.errors import NuvlyError
from app.modules.domain.component_contracts import CONTRACTS, assert_website_components, validate_component_instance
from app.modules.domain.configs import CUSTOMER_WEBSITE_CONFIG
from app.modules.domain.customer_project_service import CustomerProjectService
from app.modules.domain.schemas import CustomerWebsiteUpdate, ExperienceBlock

TYPES = ("products", "pricingPackages", "faq", "team", "promotions", "certifications", "documents")
VARIANTS = [(kind, variant) for kind in TYPES for variant in CONTRACTS["components"][kind]["variants"]]


def test_commercial_text_and_size_limits_preserve_unicode_and_never_truncate():
    block = content_block("faq")
    row = block["props"]["collections"]["itemsText"]["items"][0]
    row["answer"] = "😀" * 20000
    validate_component_instance(block)
    row["answer"] += "a"
    with pytest.raises(ValueError, match="20000"):
        validate_component_instance(block)
    assert len(row["answer"]) == 20001
    block["props"]["collections"]["itemsText"]["items"] = [
        {**row, "id": f"q-{i}", "order": i, "answer": "x" * 20000} for i in range(20)
    ]
    with pytest.raises(ValueError, match="256 KiB"):
        validate_component_instance(block)


def content_block(kind, variant=None):
    definition = CONTRACTS["components"][kind]
    variant = variant or definition["variants"][0]
    properties = {**definition["properties"], **definition.get("variantProperties", {}).get(variant, {})}
    props = {key: deepcopy(field["default"]) for key, field in properties.items() if "default" in field}
    row = props["collections"]["itemsText"]["items"][0]
    row["question" if kind == "faq" else "name"] = "Contenido propio | con ñ y &"
    row["description"] = ""
    if kind in ("products", "pricingPackages", "promotions"):
        row.update(priceMode="fixed", price="0", oldPrice="100", currency="CLP")
    if kind == "documents":
        row.update(externalDocumentUrl="https://example.test/catalog.pdf", publicAuthorized=True)
    return {
        "id": variant,
        "type": kind,
        "componentCode": kind,
        "variant": variant,
        "variantCode": variant,
        "contractVersion": 1,
        "enabled": True,
        "order": 1,
        "props": props,
        "settings": {},
    }


@pytest.mark.parametrize("kind,variant", VARIANTS)
def test_all_twenty_one_options_accept_save_reload_and_preserve_optional_values(kind, variant):
    original = content_block(kind, variant)
    restored = ExperienceBlock.model_validate_json(ExperienceBlock.model_validate(original).model_dump_json())
    assert restored.props == original["props"]
    validate_component_instance(original)
    assert_website_components({"blocks": [original]})


@pytest.mark.parametrize(
    "patch",
    [
        {"priceMode": "fixed", "price": "-1"},
        {"priceMode": "fixed", "price": "NaN"},
        {"priceMode": "fixed", "price": "200", "oldPrice": "100"},
        {"priceMode": "fixed", "price": "80", "oldPrice": "100", "percentage": "25"},
        {"percentage": "101"},
        {"startDate": "2026-02-30"},
        {"startDate": "2026-12-01", "endDate": "2026-11-30"},
        {"priceMode": "fixed", "price": "80", "oldPrice": "100", "discountAmount": "10"},
    ],
)
def test_invalid_offers_cannot_enter_a_draft_or_publication(patch):
    block = content_block("promotions")
    block["props"]["collections"]["itemsText"]["items"][0].update(patch)
    with pytest.raises(ValidationError):
        ExperienceBlock.model_validate(block)


def test_structured_features_align_by_identity_and_exclusion_is_not_omission():
    block = content_block("pricingPackages")
    block["props"]["collections"]["featuresText"]["items"] = [
        {"id": "feature-delivery", "name": "Entrega", "description": "", "order": 0, "enabled": True}
    ]
    row = block["props"]["collections"]["itemsText"]["items"][0]
    row["features"] = [
        {
            "id": "assignment",
            "featureId": "feature-delivery",
            "included": False,
            "value": "0",
            "enabled": True,
            "order": 0,
        }
    ]
    validate_component_instance(block)
    original = deepcopy(block)
    assert ExperienceBlock.model_validate(block).props == original["props"]
    row["features"][0]["featureId"] = "removed-feature"
    with pytest.raises(ValueError, match="Característica"):
        validate_component_instance(block)


def test_pdf_publication_requires_explicit_authorization_and_never_changes_draft_state():
    block = content_block("documents")
    row = block["props"]["collections"]["itemsText"]["items"][0]
    row["publicAuthorized"] = False
    validate_component_instance(block)  # Private draft editing remains available.
    with pytest.raises(NuvlyError, match="autorización"):
        assert_website_components({"blocks": [block]})
    assert row["publicAuthorized"] is False
    row["publicAuthorized"] = True
    assert_website_components({"blocks": [block]})
    row["externalDocumentUrl"] = "javascript:alert(1)"
    with pytest.raises(ValueError):
        validate_component_instance(block)


def test_hidden_nested_public_content_is_projected_without_mutating_the_draft():
    from app.modules.domain.collection_public import project_collection_block

    block = content_block("team")
    row = block["props"]["collections"]["itemsText"]["items"][0]
    row["socialLinks"] = [
        {"id": "public", "name": "Público", "url": "https://example.test/public", "order": 0, "enabled": True},
        {"id": "hidden", "name": "Oculto", "url": "https://example.test/hidden", "order": 1, "enabled": False},
    ]
    original = deepcopy(block)
    public = project_collection_block(block)
    assert [link["id"] for link in public["props"]["collections"]["itemsText"]["items"][0]["socialLinks"]] == ["public"]
    assert block == original


def test_all_components_publish_republish_and_keep_prior_snapshots_independent():
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    project["payment"] = {"status": "paid", "testMode": True}
    project["planTier"] = "plus"
    blocks = [content_block(kind, variant) for kind, variant in VARIANTS]
    project["blocks"] = blocks
    project["layout"] = {"sectionOrder": [block["id"] for block in blocks]}
    project["pages"] = [
        {"id": "primary", "kind": "primary", "title": "Inicio", "path": "/", "blocks": deepcopy(blocks)}
    ]
    repository.replace_document(
        CUSTOMER_WEBSITE_CONFIG.collection, project["id"], project, "missing", "missing", "duplicate"
    )
    service = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repository)
    service.publish(project["id"])
    first = deepcopy(service.get_published_by_slug(project["publicSlug"])["snapshot"])
    assert len(first["blocks"]) == 21
    current = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    edited = deepcopy(current["blocks"])
    for block in edited:
        block["props"]["collections"]["itemsText"]["items"] = []
    saved = service.update(
        project["id"],
        CustomerWebsiteUpdate.model_validate(
            {
                "title": "Contenido eliminado intencionalmente",
                "blocks": edited,
                "pages": [{**current["pages"][0], "blocks": edited}],
                "expectedUpdatedAt": current["updatedAt"],
                "saveAsDraft": True,
            }
        ),
    )
    assert all(not block["props"]["collections"]["itemsText"]["items"] for block in saved["blocks"])
    assert service.get_published_by_slug(project["publicSlug"])["snapshot"] == first
    service.publish(project["id"])
    second = service.get_published_by_slug(project["publicSlug"])["snapshot"]
    assert all(not block["props"]["collections"]["itemsText"]["items"] for block in second["blocks"])
    assert all(block["props"]["collections"]["itemsText"]["items"] for block in first["blocks"])

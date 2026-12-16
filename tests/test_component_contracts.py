import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_payments_flow import InMemoryDomainRepository, _create_customer_project

from app.core.errors import NuvlyError
from app.modules.domain.component_contracts import CONTRACTS, validate_component_instance
from app.modules.domain.schemas import CustomerWebsiteUpdate, ExperienceBlock, WebsiteTemplateResponse
from app.modules.domain.services import CUSTOMER_WEBSITE_CONFIG, CustomerProjectService


@pytest.mark.parametrize("kind", CONTRACTS["components"])
def test_all_component_contracts_accept_their_registered_defaults_and_preserve_extensions(kind):
    definition = CONTRACTS["components"][kind]
    props = {key: field["default"] for key, field in definition["properties"].items() if "default" in field}
    props["extensions"] = {"marca.extra": {"note": "Conservar"}}
    block = {"id": "test", "type": kind, "variant": definition["variants"][0], "contractVersion": 1, "props": props}
    original = deepcopy(block)
    validate_component_instance(block)
    assert block == original


@pytest.mark.parametrize(
    "props", [{"title": 42}, {"title": False}, {"title": []}, {"extensions": "bad"}, {"__proto__": {"polluted": True}}]
)
def test_invalid_properties_are_rejected_by_the_actual_block_write_model(props):
    with pytest.raises(ValidationError):
        ExperienceBlock.model_validate({"id": "hero", "type": "hero", "variant": "HE1-Modern-Impact", "props": props})


def test_image_removal_custom_properties_and_empty_values_survive_serialization():
    original = {
        "id": "hero",
        "type": "hero",
        "variant": "HE2-Split-Screen",
        "props": {"title": "", "mediaImage": "", "legacy": {"value": 0}, "destinations": {"primary": {"type": "none"}}},
        "settings": {"clearedMediaFields": ["mediaImage"], "retainedVariantProps": {"loginUrl": "/login-custom"}},
    }
    payload = CustomerWebsiteUpdate.model_validate({"title": "Mi web", "blocks": [original]})
    recovered = CustomerWebsiteUpdate.model_validate_json(payload.model_dump_json()).model_dump(mode="json")
    assert recovered["blocks"][0]["props"] == original["props"]
    assert recovered["blocks"][0]["settings"] == original["settings"]


def test_unknown_historical_components_are_retained_but_new_unknown_contracts_are_rejected():
    historic = {"id": "old", "type": "legacy_custom", "variant": "old", "props": {"custom": "Conservar"}}
    assert ExperienceBlock.model_validate(historic).props == historic["props"]
    with pytest.raises(ValidationError):
        ExperienceBlock.model_validate({**historic, "contractVersion": 1})
    original = {
        "id": "wtpl_old",
        "title": "Histórica",
        "slug": "old",
        "templateStatus": "published",
        "createdAt": "2026-11-26T00:00:00Z",
        "updatedAt": "2026-11-26T00:00:00Z",
        "blocks": [{"id": "hero", "type": "hero", "variant": "HE1-Modern-Impact", "props": {"title": 42}}],
    }
    assert WebsiteTemplateResponse.model_validate(original).blocks[0]["props"]["title"] == 42


def test_invalid_historical_draft_cannot_create_a_publication_or_change_storage():
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    project["payment"] = {"status": "paid", "testMode": True}
    project["blocks"][0]["props"]["title"] = 42
    repository.replace_document(
        CUSTOMER_WEBSITE_CONFIG.collection, project["id"], project, "missing", "missing", "duplicate"
    )
    original = deepcopy(repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]}))
    service = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repository)
    with pytest.raises(NuvlyError) as error:
        service.publish(project["id"])
    assert error.value.code == "INVALID_COMPONENT_CONTRACT"
    assert repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]}) == original
    assert repository.count_documents(CUSTOMER_WEBSITE_CONFIG.snapshot_collection, {"sourceId": project["id"]}) == 0


def test_frontend_and_backend_share_the_exported_contract_and_optional_workspace_copy():
    from frontend_fixtures import frontend_contract

    backend = Path(__file__).parents[1] / "app/modules/domain/web_component_schema.json"
    assert json.loads(backend.read_text(encoding="utf-8")) == frontend_contract("webComponentSchema")
    frontend = Path(__file__).parents[2] / "wedding_invitations_catalog/src/modules/studio/data/webComponentSchema.json"
    if frontend.exists():
        assert hashlib.sha256(backend.read_bytes()).digest() == hashlib.sha256(frontend.read_bytes()).digest()
    assert json.loads(backend.read_text(encoding="utf-8"))["version"] == 1


@pytest.mark.parametrize(
    "settings", [{"titleFont": 42}, {"clearedMediaFields": [42]}, {"clearedMediaFields": {"some": "invalid"}}]
)
def test_invalid_shared_visual_settings_are_rejected(settings):
    with pytest.raises(ValidationError):
        ExperienceBlock.model_validate(
            {"id": "hero", "type": "hero", "variant": "HE1-Modern-Impact", "settings": settings}
        )


@pytest.mark.parametrize("version", [2, True, "1"])
def test_unknown_or_malformed_contract_versions_are_rejected(version):
    with pytest.raises(ValidationError):
        ExperienceBlock.model_validate(
            {"id": "hero", "type": "hero", "variant": "HE1-Modern-Impact", "contractVersion": version}
        )


def test_new_extension_namespaces_and_variant_specific_required_fields(monkeypatch):
    with pytest.raises(ValidationError):
        ExperienceBlock.model_validate(
            {
                "id": "hero",
                "type": "hero",
                "variant": "HE1-Modern-Impact",
                "contractVersion": 1,
                "props": {"extensions": {"flat": "invalid"}},
            }
        )
    definition = CONTRACTS["components"]["hero"]
    monkeypatch.setitem(
        definition,
        "variantProperties",
        {"HE2-Split-Screen": {"requiredSize": {"type": "number", "required": True, "nullable": False}}},
    )
    with pytest.raises(ValueError):
        validate_component_instance({"type": "hero", "variant": "HE2-Split-Screen", "props": {}})
    validate_component_instance({"type": "hero", "variant": "HE2-Split-Screen", "props": {"requiredSize": 0}})
    validate_component_instance({"type": "hero", "variant": "HE1-Modern-Impact", "props": {}})


def test_publication_and_public_recovery_preserve_removed_image_and_custom_data():
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    project["payment"] = {"status": "paid", "testMode": True}
    project["blocks"][0]["props"] = {
        "title": "Mi contenido",
        "mediaImage": "",
        "extensions": {"marca.extra": {"value": 0}},
    }
    project["blocks"][0]["settings"] = {"clearedMediaFields": ["mediaImage"]}
    for page in project.get("pages") or []:
        if page.get("kind") == "primary":
            page["blocks"] = deepcopy(project["blocks"])
    repository.replace_document(
        CUSTOMER_WEBSITE_CONFIG.collection, project["id"], project, "missing", "missing", "duplicate"
    )
    service = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repository)
    service.publish(project["id"])
    public = service.get_published_by_slug(project["publicSlug"])
    hero = public["snapshot"]["blocks"][0]
    assert hero["props"] == project["blocks"][0]["props"]
    assert hero["settings"]["clearedMediaFields"] == ["mediaImage"]

import json
from copy import deepcopy
from pathlib import Path

import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from test_payments_flow import InMemoryDomainRepository, _create_customer_project
from test_security_phase1 import exchange

from app.core.errors import NuvlyError
from app.modules.domain.destinations import (
    assert_website_destinations,
    safe_external_url,
    safe_media_url,
    validate_destination,
    validate_website_destinations,
)
from app.modules.domain.schemas import CustomerWebsiteUpdate, ExperienceBlock, WebsiteTemplateResponse
from app.modules.domain.services import (
    CUSTOMER_WEBSITE_CONFIG,
    WEBSITE_TEMPLATE_CONFIG,
    CustomerProjectService,
    TemplateService,
)


@pytest.mark.parametrize(
    "entry", json.loads((Path(__file__).parent / "fixtures" / "destinationUrls.json").read_text(encoding="utf-8"))
)
def test_url_policy(entry):
    assert safe_external_url(entry["value"]) is entry["valid"]


def document(destination=None):
    props = {"title": "Contenido que se conserva"}
    if destination is not None:
        props["destinations"] = {"primary": destination}
    return {
        "title": "Mi web",
        "blocks": [
            {"id": "hero", "type": "hero", "variant": "HE1-Modern-Impact", "enabled": True, "props": props},
            {"id": "hidden", "type": "content", "variant": "COE1-Focus-Reveal", "enabled": False, "props": {}},
        ],
        "pages": [{"id": "about", "kind": "linked", "title": "Nosotros", "path": "/nosotros", "blocks": []}],
    }


@pytest.mark.parametrize(
    "destination",
    [
        {"type": "none"},
        {"type": "section", "blockId": "hero"},
        {"type": "page", "pageId": "about"},
        {"type": "external", "url": "https://example.com"},
        {"type": "document", "url": "https://example.com/menu.pdf"},
        {"type": "phone", "number": "+56 9 1234 5678"},
        {"type": "email", "address": "hola@negocio.cl"},
        {"type": "whatsapp", "number": "56912345678", "message": "¡Hola! Café & té: 50% + más"},
    ],
)
def test_valid_write_roundtrip(destination):
    original = document(destination)
    saved = CustomerWebsiteUpdate.model_validate(original).model_dump(mode="json")
    loaded = CustomerWebsiteUpdate.model_validate(json.loads(json.dumps(saved)))
    assert loaded.blocks[0].props["destinations"]["primary"] == destination
    assert original == document(destination)


@pytest.mark.parametrize(
    "destination",
    [
        {},
        {"type": "external", "url": ""},
        {"type": "external", "url": "javascript:void(0)"},
        {"type": "phone", "number": "123"},
        {"type": "email", "address": "bad@"},
        {"type": "whatsapp", "number": "invalid"},
        {"type": "section", "blockId": "missing"},
        {"type": "section", "blockId": "hidden"},
        {"type": "page", "pageId": "missing"},
        {"type": "none", "url": "https://example.com"},
    ],
)
def test_invalid_write_rejected(destination):
    with pytest.raises(ValidationError):
        CustomerWebsiteUpdate.model_validate(document(destination))


def test_original_block_vulnerability_and_nested_page_rejected():
    original = {
        "id": "contact",
        "type": "leadForm",
        "variant": "LFE1-Direct-Contact",
        "props": {"buttonUrl": "javascript:void(0)"},
    }
    with pytest.raises(ValidationError):
        ExperienceBlock.model_validate(original)
    project = document()
    project["pages"][0]["buttonUrl"] = "data:text/html,test"
    with pytest.raises(ValidationError):
        CustomerWebsiteUpdate.model_validate(project)
    project = document()
    project["blocks"][0].update(type="navigation", props={"itemsText": "Servicios|java\tscript:void(0)"})
    with pytest.raises(ValidationError):
        CustomerWebsiteUpdate.model_validate(project)


def test_direct_http_request_rejects_invalid_input_without_touching_saved_content():
    app = FastAPI()
    saved = document({"type": "external", "url": "https://example.com"})
    original = deepcopy(saved)

    @app.put("/website")
    def update(payload: CustomerWebsiteUpdate):
        saved.update(payload.model_dump(mode="json"))
        return saved

    status, _, _ = exchange(app, "PUT", "/website", body=document({"type": "external", "url": "javascript:void(0)"}))
    assert status == 422
    assert saved == original
    status, _, _ = exchange(app, "PUT", "/website", body=document({"type": "section", "blockId": "hero"}))
    assert status == 200
    assert saved["blocks"][0]["props"]["title"] == "Contenido que se conserva"


def test_historical_response_is_readable_without_migrating_storage_and_publication_rejects_it():
    original = document()
    original["blocks"][0]["props"]["buttonUrl"] = "javascript:void(0)"
    stored = deepcopy(original)
    response = WebsiteTemplateResponse.model_validate(
        {
            **original,
            "id": "wtpl_old",
            "slug": "old",
            "templateStatus": "published",
            "createdAt": "2026-11-26T00:00:00Z",
            "updatedAt": "2026-11-26T00:00:00Z",
        }
    )
    assert response.blocks[0]["props"]["buttonUrl"] == "javascript:void(0)"
    assert original == stored
    with pytest.raises(NuvlyError) as error:
        assert_website_destinations(original)
    assert error.value.code == "INVALID_DESTINATION"
    assert original == stored


def test_embeds_have_distinct_provider_policy():
    assert safe_media_url("https://www.google.com/maps/embed?pb=123", embed=True)
    assert safe_media_url("https://www.youtube.com/embed/abcdefghijk", embed=True)
    assert safe_media_url("https://cdn.example.com/movie.mp4")
    assert not safe_media_url("https://cdn.example.com/movie.mp4", embed=True)
    assert not safe_media_url("https://www.youtube.com.evil.test/embed/id", embed=True)


def test_disabled_page_and_links_in_content_are_rejected():
    project = document({"type": "page", "pageId": "about"})
    project["pages"][0]["settings"] = {"enabled": False}
    with pytest.raises(ValueError):
        validate_website_destinations(project)
    with pytest.raises(ValueError):
        validate_destination({"type": "email", "address": "a@example.com?bcc=other@example.com"})


def test_section_inside_disabled_page_is_rejected_without_mutation():
    project = document({"type": "section", "blockId": "linked_section"})
    project["pages"][0]["blocks"] = [{"id": "linked_section", "enabled": True}]
    validate_website_destinations(project)
    project["pages"][0]["enabled"] = False
    original = deepcopy(project)
    with pytest.raises(ValueError):
        validate_website_destinations(project)
    assert project == original


@pytest.mark.parametrize("field", ["elementVisibility", "retainedVariantVisibility"])
def test_visibility_flags_are_preserved_and_never_interpreted_as_links(field):
    project = document({"type": "none"})
    project["blocks"][0]["settings"] = {field: {"loginUrl": False, "mediaImage": None, "buttonUrl": True}}
    original = deepcopy(project)
    validate_website_destinations(project)
    assert project == original
    project["blocks"][0]["props"]["loginUrl"] = "javascript:alert(1)"
    with pytest.raises(ValueError):
        validate_website_destinations(project)


@pytest.mark.parametrize("field", ["elementVisibility", "retainedVariantVisibility"])
def test_unsafe_strings_disguised_as_visibility_flags_are_still_rejected(field):
    project = document({"type": "none"})
    project["blocks"][0]["settings"] = {field: {"loginUrl": "javascript:alert(1)"}}
    with pytest.raises(ValueError):
        validate_website_destinations(project)


@pytest.mark.parametrize("entity", ["template", "customer"])
def test_publication_service_rejects_unsafe_historical_draft_without_writing_snapshot(entity):
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    if entity == "customer":
        config = CUSTOMER_WEBSITE_CONFIG
        document = project
        document["payment"] = {"status": "paid", "testMode": True}
        service = CustomerProjectService(config, repository=repository)
    else:
        config = WEBSITE_TEMPLATE_CONFIG
        document = repository.find_documents(config.collection, {}, limit=1)[0]
        service = TemplateService(config, repository=repository)
    document["blocks"][0]["props"]["buttonUrl"] = "javascript:void(0)"
    repository.replace_document(config.collection, document["id"], document, "missing", "missing", "duplicate")
    stored_before = deepcopy(repository.find_document(config.collection, {"id": document["id"]}))
    snapshots_before = repository.count_documents(config.snapshot_collection, {"sourceId": document["id"]})
    with pytest.raises(NuvlyError) as error:
        service.publish(document["id"])
    assert error.value.code == "INVALID_DESTINATION"
    assert repository.find_document(config.collection, {"id": document["id"]}) == stored_before
    assert repository.count_documents(config.snapshot_collection, {"sourceId": document["id"]}) == snapshots_before

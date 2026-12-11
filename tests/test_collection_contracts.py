from copy import deepcopy

import pytest
from pydantic import ValidationError
from test_payments_flow import InMemoryDomainRepository, _create_customer_project

from app.core.errors import NuvlyError
from app.modules.domain.component_contracts import CONTRACTS, validate_component_instance
from app.modules.domain.configs import CUSTOMER_WEBSITE_CONFIG
from app.modules.domain.customer_project_service import CustomerProjectService
from app.modules.domain.schemas import CustomerWebsiteUpdate, ExperienceBlock


def collection():
    return {
        "version": 1,
        "categories": [{"id": "category-a", "name": "Entradas", "order": 0, "enabled": True}],
        "items": [
            {
                "id": "dish-a",
                "categoryId": "category-a",
                "name": "Sopa | especial 🥗",
                "price": "Desde $15.000",
                "description": "Con\nverduras",
                "order": 0,
                "enabled": True,
                "media": {"url": "/media/a.png", "crop": {"x": 0}},
                "action": {"type": "external", "url": "https://example.com/a"},
                "custom": {"keep": [False, 0, ""]},
            },
            {
                "id": "dish-b",
                "categoryId": "category-a",
                "name": "Pasta",
                "price": "Consultar",
                "order": 1,
                "enabled": False,
            },
        ],
        "legacy": {"raw": "Entradas|Sopa|Con verduras|Desde $15.000", "issues": []},
    }


def block(kind="cartas", key="itemsText"):
    return {
        "id": "collection-block",
        "enabled": True,
        "order": 1,
        "type": kind,
        "variant": CONTRACTS["components"][kind]["variants"][0],
        "props": {"collections": {key: collection()}},
        "settings": {},
    }


@pytest.mark.parametrize("field", ["phone", "whatsapp", "email", "hoursText", "mapUrl"])
def test_named_branch_fields_keep_their_type_without_changing_legacy_columns(field):
    value = block("branches")
    value["props"]["collections"]["itemsText"]["items"][0][field] = 42
    with pytest.raises(ValidationError):
        ExperienceBlock.model_validate(value)
    value["props"]["collections"]["itemsText"]["items"][0][field] = ""
    assert ExperienceBlock.model_validate(value).props["collections"]["itemsText"]["items"][0][field] == ""
    assert CONTRACTS["collectionContracts"]["branches"]["itemsText"] == ["city", "address", "coordinates"]


@pytest.mark.parametrize(
    "kind,field", [("projects", "description"), ("socialProof", "company"), ("socialProof", "date")]
)
def test_optional_named_commercial_values_are_validated_and_keep_explicit_empty_strings(kind, field):
    value = block(kind)
    value["props"]["collections"]["itemsText"]["items"][0][field] = 42
    with pytest.raises(ValidationError):
        ExperienceBlock.model_validate(value)
    value["props"]["collections"]["itemsText"]["items"][0][field] = ""
    assert (
        ExperienceBlock.model_validate_json(ExperienceBlock.model_validate(value).model_dump_json()).props[
            "collections"
        ]["itemsText"]["items"][0][field]
        == ""
    )


@pytest.mark.parametrize("rating", [True, -1, 6, 4.5, "5"])
def test_invalid_testimonial_ratings_are_rejected_without_changing_the_payload(rating):
    value = block("socialProof")
    value["props"]["collections"]["itemsText"]["items"][0]["rating"] = rating
    original = deepcopy(value)
    with pytest.raises(ValidationError):
        ExperienceBlock.model_validate(value)
    assert value == original


@pytest.mark.parametrize("rating", [None, 0, 5])
def test_optional_and_explicit_testimonial_ratings_survive_round_trip(rating):
    value = block("socialProof")
    value["props"]["collections"]["itemsText"]["items"][0]["rating"] = rating
    saved = ExperienceBlock.model_validate_json(ExperienceBlock.model_validate(value).model_dump_json())
    assert saved.props["collections"]["itemsText"]["items"][0]["rating"] == rating


@pytest.mark.parametrize(
    "kind,key", [(kind, key) for kind, fields in CONTRACTS["collectionContracts"].items() for key in fields]
)
def test_structured_collections_are_validated_without_rewriting_owned_data(kind, key):
    original = block(kind, key)
    # Give each schema only its semantic values; shared/opaque data remain valid.
    original["props"]["collections"][key]["items"][0].pop("categoryId")
    original["props"]["collections"][key]["items"][1].pop("categoryId")
    copied = deepcopy(original)
    validate_component_instance(original)
    assert original == copied
    parsed = ExperienceBlock.model_validate(original).model_dump(mode="json")
    assert parsed["props"] == original["props"]


@pytest.mark.parametrize(
    "mutation",
    [
        lambda c: c["items"].append(deepcopy(c["items"][0])),
        lambda c: c["items"][0].update(id=""),
        lambda c: c["items"][0].update(order=True),
        lambda c: c["items"][0].update(order=-1),
        lambda c: c["items"][0].update(enabled=1),
        lambda c: c["items"][0].update(name=42),
        lambda c: c["items"][0].update(price=15000),
        lambda c: c["items"][0].update(categoryId="missing"),
        lambda c: c["items"][0].update(media={"url": "javascript:alert(1)"}),
        lambda c: c["items"][0].update(action={"type": "external", "url": "javascript:alert(1)"}),
        lambda c: c.update(version=True),
        lambda c: c.update(items=[None]),
        lambda c: c.update(categories=[None]),
        lambda c: c["items"][0].update(extraValues=[42]),
    ],
)
def test_invalid_structured_collection_writes_are_rejected_by_the_write_dto(mutation):
    original = block()
    mutation(original["props"]["collections"]["itemsText"])
    with pytest.raises(ValidationError):
        CustomerWebsiteUpdate.model_validate({"title": "Prueba", "blocks": [original]})


def test_empty_collection_is_preserved_and_legacy_text_is_not_reactivated():
    original = block()
    original["props"]["itemsText"] = "Texto anterior que se conserva"
    original["props"]["collections"]["itemsText"]["items"] = []
    parsed = CustomerWebsiteUpdate.model_validate({"title": "Prueba", "blocks": [original]})
    recovered = CustomerWebsiteUpdate.model_validate_json(parsed.model_dump_json()).model_dump(mode="json")
    assert recovered["blocks"][0]["props"] == original["props"]


def test_reference_validation_checks_actions_against_the_current_website():
    original = block()
    original["props"]["collections"]["itemsText"]["items"][0]["action"] = {"type": "page", "pageId": "other-site"}
    with pytest.raises(ValidationError):
        CustomerWebsiteUpdate.model_validate({"title": "Prueba", "blocks": [original]})


def test_published_collection_is_isolated_from_drafts_and_republication_preserves_identity():
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    project["payment"] = {"status": "paid", "testMode": True}
    project["blocks"] = [block()]
    project["layout"] = {"sectionOrder": ["collection-block"]}
    project["pages"] = [
        {"id": "primary", "kind": "primary", "title": "Inicio", "path": "/", "blocks": deepcopy(project["blocks"])}
    ]
    repository.replace_document(
        CUSTOMER_WEBSITE_CONFIG.collection, project["id"], project, "missing", "missing", "duplicate"
    )
    service = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repository)
    service.publish(project["id"])
    first = deepcopy(service.get_published_by_slug(project["publicSlug"])["snapshot"])
    current = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    before = deepcopy(current)
    edited = deepcopy(current["blocks"])
    edited[0]["props"]["collections"]["itemsText"]["items"].reverse()
    for order, item in enumerate(edited[0]["props"]["collections"]["itemsText"]["items"]):
        item["order"] = order
    service.update(
        project["id"],
        CustomerWebsiteUpdate.model_validate(
            {
                "title": "Prueba",
                "blocks": edited,
                "pages": [{**current["pages"][0], "blocks": edited}],
                "expectedUpdatedAt": current["updatedAt"],
                "saveAsDraft": True,
            }
        ),
    )
    assert service.get_published_by_slug(project["publicSlug"])["snapshot"] == first
    with pytest.raises(NuvlyError) as conflict:
        service.update(
            project["id"],
            CustomerWebsiteUpdate.model_validate(
                {
                    "title": "Antigua",
                    "blocks": before["blocks"],
                    "expectedUpdatedAt": before["updatedAt"],
                    "saveAsDraft": True,
                }
            ),
        )
    assert conflict.value.code == "PROJECT_VERSION_CONFLICT"
    service.publish(project["id"])
    second = service.get_published_by_slug(project["publicSlug"])["snapshot"]
    expected_items = [item for item in edited[0]["props"]["collections"]["itemsText"]["items"] if item["enabled"]]
    assert second["blocks"][0]["props"]["collections"]["itemsText"]["items"] == expected_items
    assert "legacy" not in second["blocks"][0]["props"]["collections"]["itemsText"]
    assert first["blocks"][0]["props"]["collections"]["itemsText"]["items"] == [collection()["items"][0]]
    private = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    assert private["blocks"][0]["props"]["collections"]["itemsText"] == edited[0]["props"]["collections"]["itemsText"]

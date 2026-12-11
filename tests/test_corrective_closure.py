import json
from copy import deepcopy
from pathlib import Path

import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from test_payments_flow import InMemoryDomainRepository, _create_customer_project
from test_security_phase1 import exchange

from app.core.errors import register_exception_handlers
from app.modules.auth.dependencies import get_current_user
from app.modules.domain import customer_routes
from app.modules.domain.public_projection import public_experience
from app.modules.domain.schemas import CustomerWebsiteUpdate
from app.modules.domain.services import CUSTOMER_WEBSITE_CONFIG, CustomerProjectService

CASES = json.loads((Path(__file__).parent / "fixtures" / "collectionValidationParity.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("entry", CASES, ids=lambda entry: entry["id"])
def test_shared_collection_validation_parity(entry):
    if entry["expected"]:
        CustomerWebsiteUpdate.model_validate(entry["document"])
    else:
        with pytest.raises(ValidationError):
            CustomerWebsiteUpdate.model_validate(entry["document"])


@pytest.mark.parametrize("entry", [entry for entry in CASES if not entry["expected"]], ids=lambda entry: entry["id"])
def test_real_customer_endpoint_returns_controlled_422_for_invalid_collections(entry, monkeypatch):
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(customer_routes.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: {"id": "review-owner", "email": "owner@example.com"}

    def never_write(*args, **kwargs):
        raise AssertionError("Invalid input reached storage")

    monkeypatch.setattr(customer_routes.website_service, "update_for_owner", never_write)
    status, _, body = exchange(app, "PUT", "/api/customer/websites/review", body=entry["document"])
    assert status == 422
    assert body["error"]["code"] == "REQUEST_VALIDATION_ERROR"
    assert "Traceback" not in json.dumps(body)


def legacy_block():
    return {
        "id": "services",
        "type": "services",
        "variant": "SE1-Glass-Card",
        "enabled": True,
        "order": 1,
        "props": {
            "itemsText": "REMOVED A|Old description\nKept B|Description",
            "serviceImage1": "/media/removed-a.png",
            "serviceImage2": "/media/kept-b.png",
            "collections": {
                "itemsText": {
                    "version": 1,
                    "categories": [],
                    "items": [
                        {
                            "id": "a",
                            "name": "REMOVED A",
                            "description": "Old description",
                            "order": 0,
                            "enabled": True,
                            "media": {"url": "/media/removed-a.png"},
                        },
                        {
                            "id": "b",
                            "name": "Kept B",
                            "description": "Description",
                            "order": 1,
                            "enabled": True,
                            "media": {"url": "/media/kept-b.png"},
                        },
                    ],
                    "legacy": {"raw": "REMOVED A|Old description\nKept B|Description", "issues": []},
                }
            },
        },
        "settings": {},
    }


def test_public_projection_removes_origins_and_slots_without_mutating_private_state():
    block = legacy_block()
    block["props"]["collections"]["itemsText"]["items"] = block["props"]["collections"]["itemsText"]["items"][1:]
    private = {
        "blocks": [block],
        "pages": [{"id": "primary", "blocks": [deepcopy(block)]}],
        "metadata": {"linkedPages": [{"blocks": [deepcopy(block)]}]},
    }
    original = deepcopy(private)
    public = public_experience(private)
    encoded = json.dumps(public)
    assert "REMOVED A" not in encoded and "removed-a.png" not in encoded
    assert "legacy" not in encoded and 'itemsText": "' not in encoded
    assert "serviceImage" not in encoded
    assert "Kept B" in encoded and "kept-b.png" in encoded
    assert private == original
    old = {"blocks": [{**block, "props": {"itemsText": "Original|Compatible", "serviceImage1": "/media/original.png"}}]}
    assert public_experience(old) == old


def test_draft_deletion_republication_and_empty_collection_do_not_leak_old_payload(monkeypatch):
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    project["payment"] = {"status": "paid", "testMode": True}
    project["blocks"] = [legacy_block()]
    project["layout"] = {"sectionOrder": ["services"]}
    project["pages"] = [
        {"id": "primary", "kind": "primary", "title": "Inicio", "path": "/", "blocks": deepcopy(project["blocks"])}
    ]
    repository.replace_document(
        CUSTOMER_WEBSITE_CONFIG.collection, project["id"], project, "missing", "missing", "duplicate"
    )
    service = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repository)
    from app.modules.domain import public_routes

    monkeypatch.setattr(public_routes, "customer_website_service", service)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(public_routes.router, prefix="/api")
    service.publish(project["id"])
    first = deepcopy(service.get_published_by_slug(project["publicSlug"]))
    for remaining in (1, 0):
        current = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
        blocks = deepcopy(current["blocks"])
        blocks[0]["props"]["collections"]["itemsText"]["items"] = (
            blocks[0]["props"]["collections"]["itemsText"]["items"][-remaining:] if remaining else []
        )
        pages = [{**current["pages"][0], "blocks": deepcopy(blocks)}]
        service.update(
            project["id"],
            CustomerWebsiteUpdate.model_validate(
                {
                    "title": "Revisión",
                    "blocks": blocks,
                    "pages": pages,
                    "saveAsDraft": True,
                    "expectedUpdatedAt": current["updatedAt"],
                }
            ),
        )
        if remaining:
            assert service.get_published_by_slug(project["publicSlug"]) == first
        service.publish(project["id"])
        public = service.get_published_by_slug(project["publicSlug"])
        status, _, http_payload = exchange(app, "GET", "/api/public/websites/" + project["publicSlug"])
        assert status == 200
        assert "REMOVED A" not in json.dumps(http_payload) and "removed-a.png" not in json.dumps(http_payload)
        encoded = json.dumps(public)
        assert "REMOVED A" not in encoded and "removed-a.png" not in encoded
        assert "legacy" not in encoded and "serviceImage" not in encoded
        if not remaining:
            assert "Kept B" not in encoded and "kept-b.png" not in encoded
    # The private origin remains available, and old snapshots have not been overwritten.
    private = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    assert "REMOVED A" in private["blocks"][0]["props"]["itemsText"]
    assert repository.count_documents(CUSTOMER_WEBSITE_CONFIG.snapshot_collection, {"sourceId": project["id"]}) == 3


def test_lossless_recovery_after_all_authored_operations_with_compatible_reader():
    from app.modules.domain.collection_recovery import create_recovery_package, open_recovery_package

    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    project["payment"] = {"status": "paid", "testMode": True}
    origin = legacy_block()
    canonical = deepcopy(origin["props"].pop("collections"))
    project["blocks"] = [origin]
    project["layout"] = {"sectionOrder": ["services"]}
    project["pages"] = [
        {"id": "primary", "kind": "primary", "title": "Inicio", "path": "/", "blocks": deepcopy(project["blocks"])}
    ]
    repository.replace_document(
        CUSTOMER_WEBSITE_CONFIG.collection, project["id"], project, "missing", "missing", "duplicate"
    )
    service = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repository)
    service.publish(project["id"])
    current = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    blocks = deepcopy(current["blocks"])
    blocks[0]["props"]["collections"] = canonical
    collection = blocks[0]["props"]["collections"]["itemsText"]
    collection["items"] = [
        collection["items"][1],
        {
            "id": "new-item",
            "name": "Nuevo | servicio 🐱",
            "description": "Dos\nlíneas",
            "price": "A convenir",
            "order": 1,
            "enabled": True,
            "media": {"url": "/media/new.png"},
        },
    ]
    collection["items"][0].update(name="Editado", order=0, media={"url": "/media/changed-b.png"})
    service.update(
        project["id"],
        CustomerWebsiteUpdate.model_validate(
            {
                "title": "Editado",
                "blocks": blocks,
                "pages": [{**current["pages"][0], "blocks": blocks}],
                "saveAsDraft": True,
                "expectedUpdatedAt": current["updatedAt"],
            }
        ),
    )
    service.publish(project["id"])
    expected_public = deepcopy(service.get_published_by_slug(project["publicSlug"]))
    document = repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]})
    snapshots = repository.find_documents(
        CUSTOMER_WEBSITE_CONFIG.snapshot_collection, {"sourceId": project["id"]}, limit=0, sort_field="version"
    )
    package = json.loads(json.dumps(create_recovery_package(document, snapshots), ensure_ascii=False))
    with pytest.raises(ValueError, match="lector"):
        open_recovery_package(package, expected_site_id=project["id"], reader_version=0)
    with pytest.raises(ValueError, match="sitio"):
        open_recovery_package(package, expected_site_id="another-site", reader_version=1)
    damaged = deepcopy(package)
    damaged["payload"]["document"]["title"] = "tampered"
    with pytest.raises(ValueError, match="modificado"):
        open_recovery_package(damaged, expected_site_id=project["id"], reader_version=1)
    restored = open_recovery_package(package, expected_site_id=project["id"], reader_version=1)
    assert restored == {"document": document, "snapshots": snapshots}
    repository.replace_document(
        CUSTOMER_WEBSITE_CONFIG.collection,
        project["id"],
        restored["document"],
        "missing",
        "missing",
        "duplicate",
        expected_updated_at=document["updatedAt"],
    )
    assert service.get_published_by_slug(project["publicSlug"]) == expected_public
    recovered = restored["document"]["blocks"][0]["props"]["collections"]["itemsText"]["items"]
    assert [item["id"] for item in recovered] == ["b", "new-item"]
    assert recovered[1]["name"] == "Nuevo | servicio 🐱" and recovered[1]["description"] == "Dos\nlíneas"
    assert recovered[0]["media"]["url"] == "/media/changed-b.png"
    assert len(restored["snapshots"]) == 2


def test_cross_owner_update_cannot_use_collection_identity_as_authorization():
    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    project["ownerId"] = "owner-one"
    repository.replace_document(
        CUSTOMER_WEBSITE_CONFIG.collection, project["id"], project, "missing", "missing", "duplicate"
    )
    service = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repository)
    from app.core.errors import NuvlyError

    original = deepcopy(project)
    with pytest.raises(NuvlyError) as error:
        service.update_for_owner(
            project["id"],
            CustomerWebsiteUpdate.model_validate({"title": "Forbidden", "blocks": [legacy_block()]}),
            owner_id="owner-two",
        )
    assert error.value.status_code == 403
    assert repository.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": project["id"]}) == original

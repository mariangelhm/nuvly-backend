import json
from copy import deepcopy
from pathlib import Path

import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from test_payments_flow import InMemoryDomainRepository, _create_customer_project
from test_security_phase1 import exchange

from app.core.errors import NuvlyError, register_exception_handlers
from app.modules.auth.dependencies import get_current_user
from app.modules.domain import business_routes, customer_routes
from app.modules.domain.business_profiles import (
    BusinessProfile,
    BusinessProfileService,
    CreateBusiness,
    UpdateBusiness,
    business_source,
    public_business_data,
    validate_business_bindings,
    validate_business_references,
)
from app.modules.domain.public_projection import public_experience
from app.modules.domain.schemas import CustomerWebsiteUpdate
from app.modules.domain.services import CUSTOMER_WEBSITE_CONFIG, CustomerProjectService


class BusinessRepository(InMemoryDomainRepository):
    def insert_business_profile(self, document):
        existing = self.find_document(
            "business_profiles", {"ownerId": document["ownerId"], "requestId": document["requestId"]}
        )
        return existing or self.insert_document("business_profiles", document, "duplicate")


def profile(**patch):
    return {
        "name": "Negocio real",
        "phone": "+56 2 2345 6789",
        "whatsapp": "+56 9 1234 5678",
        "legal": {"name": "PRIVADO", "taxId": "SECRET-FISCAL"},
        **patch,
    }


def create(service, owner="owner", **patch):
    return service.create(
        CreateBusiness(
            requestId=f"request_{owner}_{len(service.repository.collections.get('business_profiles', []))}",
            profile=BusinessProfile(**profile(**patch)),
        ),
        owner,
    )


def block(kind="navigation", variant="ME1-Overlay-Nav", **bindings):
    return {
        "id": "nav",
        "type": kind,
        "variant": variant,
        "enabled": True,
        "order": 1,
        "props": {"title": "Mi nombre local", "buttonUrl": "https://example.com"},
        "settings": {"businessBindings": bindings},
    }


def test_lifecycle_multi_owner_retry_concurrency_and_archive():
    repo = BusinessRepository()
    service = BusinessProfileService(repo)
    first = create(service)
    second = create(service, name="Otro negocio")
    other = create(service, "other")
    assert len(service.list("owner")) == 2
    assert service.get(other["id"], "other")["name"] == "Negocio real"
    for foreign in (other["id"], "missing"):
        with pytest.raises(NuvlyError) as error:
            service.get(foreign, "owner")
        assert error.value.status_code == 404
    retry = CreateBusiness(requestId=first["requestId"], profile=BusinessProfile(**profile()))
    assert service.create(retry, "owner")["id"] == first["id"]
    assert len(service.list("owner")) == 2
    updated = service.update(
        first["id"],
        UpdateBusiness(
            expectedUpdatedAt=first["updatedAt"], profile=BusinessProfile(**profile(name="Nuevo", status="archived"))
        ),
        "owner",
    )
    assert updated["version"] == 2
    assert service.get(second["id"], "owner")["name"] == "Otro negocio"
    with pytest.raises(NuvlyError):
        service.get(first["id"], "owner", active=True)
    with pytest.raises(NuvlyError):
        service.update(
            first["id"], UpdateBusiness(expectedUpdatedAt="stale", profile=BusinessProfile(**profile())), "owner"
        )


@pytest.mark.parametrize(
    "patch",
    [
        {"name": ""},
        {"name": []},
        {"phone": []},
        {"phone": "123"},
        {"whatsapp": "javascript:123456789"},
        {"email": "a@b"},
        {"email": {}},
        {"websiteUrl": "javascript:alert(1)"},
        {"logo": "data:image/png;base64,xx"},
        {"regional": {"currency": "BAD"}},
        {"regional": {"country": "ZZ"}},
        {"regional": {"timezone": "Fake/Zone"}},
        {"regional": {"language": "../../es"}},
        {"status": []},
        {"ownerId": "other"},
        {"locations": [{"id": "a", "name": "A", "latitude": 91, "longitude": 0}]},
        {"locations": [{"id": "a", "name": "A", "latitude": 1}]},
        {"locations": [{"id": "a", "name": "A", "latitude": True, "longitude": 0}]},
        {"locations": [{"id": "a", "name": "A"}, {"id": "a", "name": "B"}]},
        {"primaryLocationId": "missing"},
        {"primaryLocationId": "a", "locations": [{"id": "a", "name": "A", "enabled": False}]},
        {"socialLinks": [{"id": "a", "platform": "instagram", "url": "https://user:secret@example.com"}]},
        {"hours": {"monday": {"mode": "intervals", "intervals": []}}},
        {"hours": {"monday": {"mode": "closed", "intervals": [{"start": "09:00", "end": "10:00"}]}}},
        {"hours": {"monday": {"mode": "intervals", "intervals": [{"start": "25:00", "end": "26:00"}]}}},
        {
            "hours": {
                "monday": {
                    "mode": "intervals",
                    "intervals": [{"start": "09:00", "end": "13:00"}, {"start": "12:00", "end": "14:00"}],
                }
            }
        },
        {
            "hours": {
                "sunday": {"mode": "intervals", "intervals": [{"start": "23:00", "end": "02:00", "nextDay": True}]},
                "monday": {"mode": "allDay"},
            }
        },
    ],
)
def test_profile_negative_contracts(patch):
    with pytest.raises(ValidationError):
        BusinessProfile(**profile(**patch))


def test_hours_locations_social_identity_and_public_projection():
    data = BusinessProfile(
        **profile(
            primaryLocationId="b",
            locations=[
                {"id": "a", "name": "A", "enabled": False, "order": 1},
                {
                    "id": "b",
                    "name": "B",
                    "order": 0,
                    "address": "Calle real",
                    "hoursMode": "hidden",
                    "hours": {"monday": {"mode": "allDay"}},
                },
            ],
            hours={
                "monday": {
                    "mode": "intervals",
                    "intervals": [{"start": "09:00", "end": "13:00"}, {"start": "14:00", "end": "18:00"}],
                },
                "sunday": {"mode": "intervals", "intervals": [{"start": "22:00", "end": "01:00", "nextDay": True}]},
            },
            socialLinks=[
                {"id": "social-b", "platform": "instagram", "url": "https://instagram.com/real", "order": 0},
                {"id": "social-a", "platform": "x", "url": "https://x.com/private", "enabled": False},
            ],
        )
    ).model_dump(mode="json")
    public = public_business_data({**data, "ownerId": "PRIVATE", "version": 3})
    assert [item["id"] for item in public["locations"]] == ["b"]
    assert [item["id"] for item in public["socialLinks"]] == ["social-b"]
    assert "legal" not in public and "ownerId" not in public
    assert business_source(public, "address", {}) == "Calle real"
    assert business_source(public, "hours", {}) == ""
    assert public["locations"][0]["hours"] == {}
    assert data["locations"][1]["hours"]["monday"]["mode"] == "allDay"
    assert business_source(public, "whatsappUrl", {}) == "https://wa.me/56912345678"
    assert business_source(public, "phoneUrl", {}) == "tel:+56223456789"


def test_two_sites_drafts_and_snapshots_are_independent(monkeypatch):
    repo = BusinessRepository()
    businesses = BusinessProfileService(repo)
    global_profile = create(businesses)
    projects = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repo)
    first = _create_customer_project(repo)
    second = deepcopy(first)
    second.update(id="cweb_second", slug="second", publicSlug="second")
    for index, site in enumerate((first, second)):
        site.update(
            ownerId="owner",
            businessProfileId=global_profile["id"],
            publicSlug=f"site-{index}",
            payment={"status": "paid", "testMode": True},
        )
        site["blocks"] = [block(title={"mode": "inherit", "source": "name"})]
        site["layout"]["sectionOrder"] = ["nav"]
        site["pages"] = [
            {"id": "primary", "kind": "primary", "title": "Inicio", "path": "/", "blocks": deepcopy(site["blocks"])}
        ]
        if index:
            repo.insert_document(CUSTOMER_WEBSITE_CONFIG.collection, site, "duplicate")
        else:
            repo.replace_document(
                CUSTOMER_WEBSITE_CONFIG.collection, site["id"], site, "missing", "missing", "duplicate"
            )
        projects.publish(site["id"])
    before = [deepcopy(projects.get_published_by_slug(site["publicSlug"])) for site in (first, second)]
    businesses.update(
        global_profile["id"],
        UpdateBusiness(
            expectedUpdatedAt=global_profile["updatedAt"],
            profile=BusinessProfile(**profile(name="Negocio actualizado", phone="+56 2 8765 4321")),
        ),
        "owner",
    )
    for site, old_public in zip((first, second), before):
        draft = projects.get_for_owner(site["id"], owner_id="owner")
        assert draft["businessProfileData"]["phone"] == "+56 2 8765 4321"
        assert draft["blocks"][0]["props"]["title"] == "Mi nombre local"
        assert projects.get_published_by_slug(site["publicSlug"]) == old_public
    projects.publish(first["id"])
    assert (
        projects.get_published_by_slug(first["publicSlug"])["snapshot"]["businessProfileData"]["name"]
        == "Negocio actualizado"
    )
    assert projects.get_published_by_slug(second["publicSlug"]) == before[1]
    public = json.dumps(projects.get_published_by_slug(first["publicSlug"]))
    assert "SECRET-FISCAL" not in public and "ownerId" not in public and "requestId" not in public
    assert "businessProfileData" not in repo.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": first["id"]})


def test_site_association_ownership_and_legacy_values():
    repo = BusinessRepository()
    profiles = BusinessProfileService(repo)
    own, other = create(profiles), create(profiles, "other")
    site = _create_customer_project(repo)
    site["ownerId"] = "owner"
    repo.replace_document(CUSTOMER_WEBSITE_CONFIG.collection, site["id"], site, "missing", "missing", "dup")
    projects = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repo)
    for invalid in (other["id"], "biz_missing"):
        with pytest.raises(NuvlyError):
            projects.update_for_owner(
                site["id"],
                CustomerWebsiteUpdate(
                    title=site["title"],
                    businessProfileId=invalid,
                    expectedUpdatedAt=site["updatedAt"],
                    saveAsDraft=True,
                ),
                owner_id="owner",
            )
    updated = projects.update_for_owner(
        site["id"],
        CustomerWebsiteUpdate(
            title=site["title"], businessProfileId=own["id"], expectedUpdatedAt=site["updatedAt"], saveAsDraft=True
        ),
        owner_id="owner",
    )
    assert updated["blocks"] == site["blocks"] and updated["websiteData"] == site["websiteData"]
    detached = projects.update_for_owner(
        site["id"],
        CustomerWebsiteUpdate(
            title=site["title"], businessProfileId=None, expectedUpdatedAt=updated["updatedAt"], saveAsDraft=True
        ),
        owner_id="owner",
    )
    assert detached["businessProfileId"] is None
    assert detached["blocks"] == site["blocks"]


@pytest.mark.parametrize(
    "bindings",
    [
        [],
        {"unknown": {"mode": "inherit", "source": "legal"}},
        {"title": {"mode": []}},
        {"title": {"mode": "inherit", "source": {}}},
        {"title": {"mode": "inherit", "source": "name", "locationIds": [1]}},
    ],
)
def test_invalid_binding_types_are_controlled(bindings):
    value = block()
    value["settings"]["businessBindings"] = bindings
    with pytest.raises(ValueError):
        validate_business_bindings(value)


def test_real_api_auth_isolation_and_invalid_types(monkeypatch):
    service = BusinessProfileService(BusinessRepository())
    own = create(service)
    other = create(service, "other")
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(business_routes.router, prefix="/api")
    app.include_router(customer_routes.router, prefix="/api")
    monkeypatch.setattr(business_routes, "service", service)
    app.dependency_overrides[get_current_user] = lambda: {"id": "owner"}
    status, _, body = exchange(app, "GET", "/api/customer/businesses")
    assert status == 200 and len(body) == 1
    status, _, _ = exchange(app, "GET", f"/api/customer/businesses/{other['id']}")
    assert status == 404
    for patch in ({"phone": []}, {"ownerId": "other"}, {"regional": {"timezone": {}}}):
        status, _, body = exchange(
            app,
            "PUT",
            f"/api/customer/businesses/{own['id']}",
            body={"expectedUpdatedAt": own["updatedAt"], "profile": profile(**patch)},
        )
        assert status == 422 and body["error"]["code"] == "REQUEST_VALIDATION_ERROR"
    status, _, body = exchange(
        app, "PUT", f"/api/customer/businesses/{own['id']}", body={"expectedUpdatedAt": "stale", "profile": profile()}
    )
    assert status == 409
    app.dependency_overrides.clear()
    assert exchange(app, "GET", "/api/customer/businesses")[0] == 401


def test_public_projection_never_accepts_profile_private_fields():
    payload = public_experience(
        {
            "businessProfileData": {
                **BusinessProfile(**profile()).model_dump(mode="json"),
                "ownerId": "secret",
                "requestId": "secret",
            }
        }
    )
    assert "SECRET-FISCAL" not in json.dumps(payload)
    assert "ownerId" not in json.dumps(payload)


PARITY = json.loads((Path(__file__).parent / "fixtures/businessProfileResolution.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("entry", PARITY["cases"])
def test_shared_js_python_business_resolution(entry):
    assert business_source(PARITY["profile"], entry["source"], entry.get("binding", {})) == entry["expected"]


def test_location_reference_modes_and_invalid_types():
    for selected in (None, [], ["north"]):
        value = block(
            "branches",
            "SUE1-Location-List",
            itemsText={"mode": "inherit", "source": "locations", "locationIds": selected},
        )
        validate_business_references({"blocks": [value]}, PARITY["profile"])
    for selected in ("north", {}, [1], [["north"]]):
        value = block(
            "branches",
            "SUE1-Location-List",
            itemsText={"mode": "inherit", "source": "locations", "locationIds": selected},
        )
        with pytest.raises(ValueError):
            validate_business_bindings(value)
    value = block(
        "branches",
        "SUE1-Location-List",
        itemsText={"mode": "inherit", "source": "locations", "locationIds": ["missing"]},
    )
    with pytest.raises(NuvlyError) as error:
        validate_business_references({"blocks": [value]}, PARITY["profile"])
    assert error.value.code == "BUSINESS_LOCATION_NOT_FOUND"


def test_referenced_location_removal_is_blocked_but_deactivation_preserves_references():
    repo = BusinessRepository()
    service = BusinessProfileService(repo)
    current = create(service, locations=[{"id": "branch", "name": "Real"}])
    site = {
        "id": "cweb_ref",
        "ownerId": "owner",
        "businessProfileId": current["id"],
        "blocks": [
            block(
                "branches",
                "SUE1-Location-List",
                itemsText={"mode": "inherit", "source": "locations", "locationIds": ["branch"]},
            )
        ],
    }
    repo.insert_document("customer_websites", site, "duplicate")
    with pytest.raises(NuvlyError) as error:
        service.update(
            current["id"],
            UpdateBusiness(expectedUpdatedAt=current["updatedAt"], profile=BusinessProfile(**profile(locations=[]))),
            "owner",
        )
    assert error.value.code == "BUSINESS_LOCATION_IN_USE"
    updated = service.update(
        current["id"],
        UpdateBusiness(
            expectedUpdatedAt=current["updatedAt"],
            profile=BusinessProfile(**profile(locations=[{"id": "branch", "name": "Real", "enabled": False}])),
        ),
        "owner",
    )
    assert updated["locations"][0]["id"] == "branch"
    assert repo.find_document("customer_websites", {"id": site["id"]}) == site


def test_omitted_fields_preserve_private_contact_regional_and_collection_customization():
    repo = BusinessRepository()
    service = BusinessProfileService(repo)
    current = create(
        service,
        locations=[{"id": "a", "name": "A", "address": "Conservar dirección", "phone": "+56 2 3456 7890"}],
        regional={"timezone": "Europe/Madrid", "country": "ES", "currency": "EUR"},
    )
    request = UpdateBusiness.model_validate(
        {
            "expectedUpdatedAt": current["updatedAt"],
            "profile": {
                "name": "Nombre editado",
                "locations": [{"id": "a", "name": "Sucursal editada"}],
                "regional": {"currency": "USD"},
            },
        }
    )
    updated = service.update(current["id"], request, "owner")
    assert updated["phone"] == current["phone"]
    assert updated["legal"] == current["legal"]
    assert updated["locations"][0]["address"] == "Conservar dirección"
    assert updated["locations"][0]["phone"] == "+56 2 3456 7890"
    assert updated["regional"]["timezone"] == "Europe/Madrid"
    assert updated["regional"]["country"] == "ES"
    assert updated["regional"]["currency"] == "USD"


def test_explicit_empty_values_clear_only_the_intended_fields():
    service = BusinessProfileService(BusinessRepository())
    current = create(
        service,
        locations=[{"id": "a", "name": "A"}],
        hours={"monday": {"mode": "allDay"}},
        socialLinks=[{"id": "ig", "platform": "instagram", "url": "https://instagram.com/real"}],
    )
    request = UpdateBusiness.model_validate(
        {
            "expectedUpdatedAt": current["updatedAt"],
            "profile": {
                "name": current["name"],
                "phone": "",
                "hours": {},
                "locations": [],
                "socialLinks": [],
                "legal": {"taxId": ""},
            },
        }
    )
    updated = service.update(current["id"], request, "owner")
    assert (
        updated["phone"] == ""
        and updated["hours"] == {}
        and updated["locations"] == []
        and updated["socialLinks"] == []
    )
    assert updated["whatsapp"] == current["whatsapp"]
    assert updated["legal"]["taxId"] == "" and updated["legal"]["name"] == "PRIVADO"


def test_omission_cannot_silently_drop_the_primary_location_and_errors_are_controlled():
    service = BusinessProfileService(BusinessRepository())
    current = create(service, primaryLocationId="a", locations=[{"id": "a", "name": "A"}])
    request = UpdateBusiness.model_validate(
        {"expectedUpdatedAt": current["updatedAt"], "profile": {"name": current["name"], "locations": []}}
    )
    with pytest.raises(NuvlyError) as error:
        service.update(current["id"], request, "owner")
    assert error.value.status_code == 422 and error.value.code == "BUSINESS_PROFILE_INVALID"
    assert service.get(current["id"], "owner")["primaryLocationId"] == "a"


def test_restoring_a_publication_keeps_its_frozen_business_revision():
    from test_website_versions import Repo as VersionsRepository

    from app.modules.domain.website_versions import WebsiteVersionsService

    class Repository(BusinessRepository, VersionsRepository):
        pass

    repo = Repository()
    businesses = BusinessProfileService(repo)
    business = create(businesses)
    site = _create_customer_project(repo)
    site.update(
        ownerId="owner",
        businessProfileId=business["id"],
        publicSlug="restore-business",
        payment={"status": "paid", "testMode": True},
    )
    repo.replace_document(CUSTOMER_WEBSITE_CONFIG.collection, site["id"], site, "missing", "missing", "duplicate")
    projects = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repo)
    first = projects.publish(site["id"])
    businesses.update(
        business["id"],
        UpdateBusiness(expectedUpdatedAt=business["updatedAt"], profile=BusinessProfile(**profile(name="Actualizado"))),
        "owner",
    )
    second = projects.publish(site["id"])
    versions = WebsiteVersionsService(repo)
    versions.restore(site["id"], first["id"], second["id"], {"id": "internal-admin"})
    restored = projects.get_published_by_slug("restore-business")
    assert restored["snapshot"]["businessProfileData"]["name"] == "Negocio real"
    assert projects.get_for_owner(site["id"], owner_id="owner")["businessProfileData"]["name"] == "Actualizado"
    assert "businessProfileData" not in repo.find_document(CUSTOMER_WEBSITE_CONFIG.collection, {"id": site["id"]})

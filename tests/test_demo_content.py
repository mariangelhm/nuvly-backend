from copy import deepcopy

import pytest
from pydantic import ValidationError
from test_payments_flow import InMemoryDomainRepository, _create_customer_project
from test_published_website_updates import website

from app.core.errors import NuvlyError
from app.modules.domain.demo_content import assert_demo_reviewed, markers, pending_fields
from app.modules.domain.public_projection import public_experience
from app.modules.domain.schemas import CustomerWebsiteUpdate, ExperienceBlock
from app.modules.domain.services import CUSTOMER_WEBSITE_CONFIG, CustomerProjectService
from app.modules.payments.schemas import CheckoutPreviewRequest
from app.modules.payments.service import PaymentService


def demo_block():
    return {
        "id": "hero",
        "type": "hero",
        "variant": "HE1-Modern-Impact",
        "enabled": True,
        "order": 1,
        "props": {"title": "Mi negocio", "buttonUrl": "https://example.test/contact"},
        "settings": {"demoContent": {"version": 1, "fields": {"field:buttonUrl": "demo"}}},
    }


def store_demo(repo, project):
    project["blocks"] = [demo_block()]
    project["layout"]["sectionOrder"] = ["hero"]
    project["pages"][0]["blocks"] = deepcopy(project["blocks"])
    repo.replace_document(CUSTOMER_WEBSITE_CONFIG.collection, project["id"], project, "missing", "missing", "duplicate")
    return project


def test_checkout_and_publication_reject_unreviewed_data_without_payment_or_snapshot_writes():
    repo = InMemoryDomainRepository()
    project = store_demo(repo, _create_customer_project(repo))
    project["payment"] = {"status": "paid", "testMode": True}
    store_demo(repo, project)
    before = deepcopy(repo.collections)
    service = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repo)
    for operation in (
        lambda: service.publish(project["id"]),
        lambda: PaymentService(repository=repo).preview_checkout(
            CheckoutPreviewRequest(projectType="website", projectId=project["id"])
        ),
    ):
        with pytest.raises(NuvlyError) as error:
            operation()
        assert error.value.code == "DEMO_CONTENT_REVIEW_REQUIRED"
        assert repo.collections == before


@pytest.mark.parametrize("pages_only", [False, True])
def test_stripping_markers_does_not_bypass_review_but_editing_and_confirmation_are_persisted(pages_only):
    repo = InMemoryDomainRepository()
    project = store_demo(repo, _create_customer_project(repo))
    service = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repo)
    block = demo_block()
    block["settings"] = {}

    def save(block):
        content = {"blocks": [block]}
        if pages_only:
            pages = deepcopy(project["pages"])
            pages[0]["blocks"] = [block]
            content = {"pages": pages}
        return service.update(project["id"], CustomerWebsiteUpdate(title=project["title"], saveAsDraft=True, **content))

    saved = save(block)
    assert pending_fields(saved["blocks"][0]) == ["field:buttonUrl"]
    confirmed = demo_block()
    confirmed["settings"]["demoContent"]["fields"]["field:buttonUrl"] = "confirmed"
    saved = save(confirmed)
    assert saved["blocks"][0]["props"] == block["props"]
    assert_demo_reviewed(saved)
    store_demo(repo, project)
    block["props"]["buttonUrl"] = ""
    saved = save(block)
    assert saved["blocks"][0]["props"]["buttonUrl"] == ""
    assert not markers(saved["blocks"][0])
    assert_demo_reviewed(saved)


def test_pending_draft_cannot_replace_a_previous_publication():
    repo, service, project = website()
    before = service.get_published_by_slug(project["publicSlug"])
    saved = service.update(
        project["id"],
        CustomerWebsiteUpdate(
            title=project["title"], blocks=[demo_block()], layout={"sectionOrder": ["hero"]}, saveAsDraft=True
        ),
    )
    assert pending_fields(saved["blocks"][0])
    assert service.get_published_by_slug(project["publicSlug"]) == before
    with pytest.raises(NuvlyError, match="demostración"):
        service.update(project["id"], CustomerWebsiteUpdate(title=project["title"], blocks=[demo_block()]))
    assert service.get_published_by_slug(project["publicSlug"]) == before


def test_disabled_inherited_and_empty_fields_and_historical_documents_do_not_require_review():
    for change in (
        lambda block: block.update(enabled=False),
        lambda block: block["settings"].update(elementVisibility={"buttonUrl": False}),
        lambda block: block["settings"].update(businessBindings={"buttonUrl": {"mode": "inherit"}}),
        lambda block: block["settings"].update(businessBindings={"buttonUrl": {"mode": "hidden"}}),
        lambda block: block["props"].update(buttonUrl=""),
        lambda block: block.update(settings={}),
    ):
        block = demo_block()
        change(block)
        assert_demo_reviewed({"blocks": [block]})
    assert_demo_reviewed({"experienceType": "invitation", "blocks": [demo_block()]})


def test_row_markers_use_ids_and_ignore_hidden_categories_without_mutating_private_snapshots():
    block = demo_block()
    block.update(type="services", variant="S1-Glass-Card")
    block["settings"] = {}
    block["props"] = {
        "collections": {
            "itemsText": {
                "version": 1,
                "categories": [{"id": "hidden", "enabled": False}],
                "items": [
                    {"id": "one", "price": "0", "enabled": True, "demoContent": {"price": "demo"}},
                    {
                        "id": "two",
                        "price": "200",
                        "enabled": True,
                        "categoryId": "hidden",
                        "demoContent": {"price": "demo"},
                    },
                ],
            }
        }
    }
    assert pending_fields(block) == ["row:itemsText:one:price"]
    block["props"]["collections"]["itemsText"]["items"].reverse()
    assert pending_fields(block) == ["row:itemsText:one:price"]
    original = deepcopy(block)
    public = public_experience({"blocks": [block]})
    assert "demoContent" not in str(public)
    assert block == original
    assert public["blocks"][0]["props"]["collections"]["itemsText"]["items"][0]["price"] == "0"


@pytest.mark.parametrize(
    "value",
    [
        {"version": True, "fields": {}},
        {"version": 2, "fields": {}},
        {"version": 1, "fields": []},
        {"version": 1, "fields": {"field:buttonUrl": "verified"}},
    ],
)
def test_invalid_provenance_is_rejected_by_write_models(value):
    block = demo_block()
    block["settings"]["demoContent"] = value
    with pytest.raises(ValidationError):
        ExperienceBlock.model_validate(block)


def test_linked_pages_are_reviewed_independently_even_with_repeated_block_ids():
    first, second = demo_block(), demo_block()
    first["settings"]["demoContent"]["fields"]["field:buttonUrl"] = "confirmed"
    with pytest.raises(NuvlyError):
        assert_demo_reviewed(
            {
                "pages": [{"id": "home", "blocks": [first]}],
                "metadata": {"linkedPages": [{"id": "other", "blocks": [second]}]},
            }
        )


def test_public_projection_tolerates_opaque_historic_collections_and_preserves_authored_extension_data():
    block = demo_block()
    block["props"]["collections"] = "historic opaque value"
    extension = {"props": {"custom": "value"}, "settings": {"demoContent": "authored text"}}
    block["props"]["extensions"] = {"brand.data": extension}
    public = public_experience({"blocks": [block]})
    assert public["blocks"][0]["props"]["collections"] == "historic opaque value"
    assert public["blocks"][0]["props"]["extensions"]["brand.data"] == extension
    assert "demoContent" not in public["blocks"][0]["settings"]

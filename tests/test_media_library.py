"""Media processing, access and retained-publication invariants without external services."""

from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, UploadFile
from PIL import Image
from pypdf import PdfWriter
from test_media_upload import _build_request
from test_security_phase1 import exchange

from app.core.errors import NuvlyError, register_exception_handlers
from app.modules.auth.dependencies import get_current_user
from app.modules.media import library, routes, service
from app.modules.media.schemas import MediaMetadataUpdate, MediaResolveRequest


def matches(doc, query):
    import re

    for key, expected in query.items():
        if key == "$or":
            if not any(matches(doc, branch) for branch in expected):
                return False
            continue
        actual = doc.get(key)
        if isinstance(expected, dict):
            if "$in" in expected and actual not in expected["$in"]:
                return False
            if "$ne" in expected and actual == expected["$ne"]:
                return False
            if "$regex" in expected and not re.search(expected["$regex"], actual or "", re.I):
                return False
        elif isinstance(actual, list):
            if expected not in actual:
                return False
        elif actual != expected:
            return False
    return True


class Cursor(list):
    def sort(self, order):
        result = list(self)
        for key, direction in reversed(order):
            result.sort(key=lambda doc: doc.get(key) or "", reverse=direction == -1)
        return Cursor(result)

    def skip(self, offset):
        return Cursor(self[offset:])

    def limit(self, limit):
        return Cursor(self[:limit])


class Collection:
    def __init__(self, documents=None):
        self.documents = documents if documents is not None else []

    def find(self, filters):
        return Cursor(deepcopy([doc for doc in self.documents if matches(doc, filters)]))

    def find_one(self, filters):
        return next(iter(self.find(filters)), None)

    def count_documents(self, filters):
        return len(self.find(filters))

    def find_one_and_update(self, filters, update, upsert=False, return_document=None):
        if not self.find_one(filters) and upsert:
            self.documents.append(deepcopy(update["$setOnInsert"]))
        return self.find_one(filters)

    def update_one(self, filters, update):
        for doc in self.documents:
            if matches(doc, filters):
                doc.update(deepcopy(update["$set"]))
                return SimpleNamespace(matched_count=1)
        return SimpleNamespace(matched_count=0)


@pytest.fixture
def media(monkeypatch, tmp_path):
    collections = {name: Collection() for name in ("media_assets",) + library.ENTITIES + library.SNAPSHOTS}
    monkeypatch.setattr(library, "collection", lambda name: collections[name])
    monkeypatch.setattr(service, "get_database", lambda: SimpleNamespace(media_assets=collections["media_assets"]))
    monkeypatch.setattr(service, "STATIC_DIR", tmp_path / "static")
    return collections


def image(size=(1400, 700), mode="RGB", color=None):
    output = BytesIO()
    Image.new(mode, size, color).save(output, "PNG")
    return output.getvalue()


def upload(content=None, owner="owner", name="image.png", mime="image/png", scope="general"):
    return service.upload_media_asset(
        file=UploadFile(filename=name, file=BytesIO(content or image()), headers={"content-type": mime}),
        scope=scope,
        owner_id=owner,
        request=_build_request(),
    )


def test_real_variants_transparency_orientation_and_no_upscale(media):
    item = upload(image(mode="RGBA", color=(255, 0, 0, 64)))
    raw = library.owned(item["id"], "owner")
    folder = service.media_upload_root() / raw["storage"]["directory"]
    with Image.open(folder / raw["variants"]["thumbnail"]["path"]) as thumbnail:
        assert thumbnail.size == (320, 160)
        assert thumbnail.getpixel((0, 0))[3] == 64
        assert not thumbnail.getexif()
    assert raw["variants"]["thumbnail"]["size"] < raw["size"]
    small = upload(image((12, 6)))
    assert small["variants"]["thumbnail"]["width"] == 12
    source = Image.new("RGB", (40, 20))
    exif = source.getexif()
    exif[274] = 6
    output = BytesIO()
    source.save(output, "JPEG", exif=exif)
    turned = upload(output.getvalue(), mime="image/jpeg")
    assert (turned["width"], turned["height"]) == (20, 40)


def test_dedup_is_owner_scoped_and_does_not_reprocess_validated_bytes(media, monkeypatch):
    original = upload(name="one.png")
    upload(owner="other", name="same.png")
    monkeypatch.setattr(
        service, "image_variants", lambda *args: pytest.fail("identical validated bytes must not be processed again")
    )
    repeat = upload(name="different-name.png")
    assert repeat["id"] == original["id"]
    assert len(media["media_assets"].documents) == 2
    assert len(list(service.media_upload_root().glob("_private/*/original.png"))) == 2


def test_partial_batch_retains_successes_and_correlates_client_keys(media):
    data = image()
    result = service.upload_media_assets_batch(
        files=[
            UploadFile(filename="ok.png", file=BytesIO(data), headers={"content-type": "image/png"}),
            UploadFile(filename="broken.png", file=BytesIO(b"executable"), headers={"content-type": "image/png"}),
        ],
        scope="general",
        owner_id="owner",
        client_keys=["row-id-a", "row-id-b"],
        request=_build_request(),
        partial=True,
    )
    assert [item["clientKey"] for item in result["assets"]] == ["row-id-a"]
    assert [item["clientKey"] for item in result["errors"]] == ["row-id-b"]
    assert len(media["media_assets"].documents) == 1
    assert upload(data)["id"] == result["assets"][0]["id"]


def pdf(script=False, encrypted=False):
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    if script:
        from pypdf.generic import DictionaryObject, NameObject, TextStringObject

        writer.root_object[NameObject("/OpenAction")] = DictionaryObject(
            {NameObject("/S"): NameObject("/JavaScript"), NameObject("/JS"): TextStringObject("app.alert(1)")}
        )
    if encrypted:
        writer.encrypt("secret")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_pdf_policy_rejects_active_encrypted_corrupt_and_disguised_files(media):
    result = upload(pdf(), mime="application/pdf", name="menu.pdf")
    assert result["kind"] == "document"
    assert result["thumbnailUrl"] == ""
    for content in (pdf(script=True), pdf(encrypted=True), b"%PDF-1.7\ninvalid\n%%EOF", b"MZ renamed executable"):
        with pytest.raises(NuvlyError) as failure:
            upload(content, mime="application/pdf", name="menu.pdf")
        assert failure.value.code == "INVALID_PDF"
    with pytest.raises(NuvlyError):
        upload(pdf(), mime="image/png")


def test_private_content_owner_signed_previews_and_publication_gate(media):
    item = upload()
    raw = library.owned(item["id"], "owner")
    assert library.valid_preview(raw, "display", item["previewUrl"].split("preview=")[1])
    assert not library.valid_preview(raw, "original", item["previewUrl"].split("preview=")[1])
    assert not library.valid_preview(raw, "display", "1.invalid")
    with pytest.raises(NuvlyError) as denied:
        routes.asset_content(item["id"], "display", "", {"id": "other"})
    assert denied.value.status_code == 404
    response = routes.asset_content(item["id"], "display", "", {"id": "owner"})
    assert response.headers["cache-control"] == "private, no-store"
    media["customer_websites"].documents.append(
        {"id": "web", "customerStatus": "published", "publishedMediaAssetIds": [item["id"]]}
    )
    assert routes.asset_content(item["id"], "display", "", None).headers["content-type"] == "image/webp"
    with pytest.raises(NuvlyError):
        routes.asset_content(item["id"], "original", "", None)
    assert (
        routes.asset_content(item["id"], "original", "", {"id": "owner"})
        .headers["content-disposition"]
        .startswith("attachment")
    )
    assert "previewSecret" not in str(library.public_resources({"image": item["url"]}))
    assert "originalName" not in str(library.public_resources({"image": item["url"]}))


def test_reference_validation_does_not_grant_access_by_identifier(media):
    item = upload()
    with pytest.raises(NuvlyError):
        library.validate_references({"image": item["url"]}, "other")
    with pytest.raises(NuvlyError):
        library.validate_references({"image": item["url"]}, system=True)
    with pytest.raises(NuvlyError):
        routes.system_reference(item["id"], {"id": "owner", "accountType": "customer"})
    routes.system_reference(item["id"], {"id": "owner", "accountType": "internal"})
    library.validate_references({"image": item["url"]}, system=True)
    assert (
        routes.resolve_assets(MediaResolveRequest(ids=[item["id"]]), {"id": "other", "accountType": "customer"})[
            "items"
        ]
        == []
    )


def test_search_filter_pagination_rename_and_conflict(media):
    first = upload(name="Alpha.png")
    upload(image((20, 10)), name="Beta.png")
    upload(pdf(), mime="application/pdf", name="menu.pdf")
    upload(owner="other", name="private.png")
    user = {"id": "owner"}
    query = dict(q="a", kind="image", sort="name", limit=1, skip=0, current_user=user)
    result = routes.list_assets(**query)
    assert result["total"] == 2
    assert result["items"][0]["displayName"] == "Alpha.png"
    assert routes.list_assets(**{**query, "skip": 1})["items"][0]["displayName"] == "Beta.png"
    saved = routes.edit_asset(
        first["id"], MediaMetadataUpdate(displayName="Renamed", expectedUpdatedAt=first["updatedAt"]), user
    )
    assert saved["url"] == first["url"]
    with pytest.raises(NuvlyError):
        routes.edit_asset(first["id"], MediaMetadataUpdate(displayName="Stale", expectedUpdatedAt="stale"), user)
    with pytest.raises(NuvlyError):
        library.retire(first["id"], "other", saved["updatedAt"])
    result = library.retire(first["id"], "owner", saved["updatedAt"])
    assert result["physicalDeletion"] is False
    assert (service.media_upload_root() / "_private" / first["id"] / "original.png").exists()


@pytest.mark.parametrize("collection_name", library.ENTITIES + library.SNAPSHOTS)
def test_retirement_protects_every_reference_domain(media, collection_name):
    item = upload()
    media[collection_name].documents.append(
        {"id": "content", "ownerId": "owner", "mediaAssetIds": [item["id"]], "image": item["url"]}
    )
    with pytest.raises(NuvlyError) as failure:
        library.retire(item["id"], "owner", item["updatedAt"])
    assert failure.value.code == "MEDIA_IN_USE"
    assert library.usages(library.owned(item["id"], "owner"), "owner")["used"]


def test_routes_require_authentication_and_private_storage_is_not_static(media):

    from app.modules.media.limits import UploadedAssetHeadersMiddleware

    app = FastAPI()
    register_exception_handlers(app)

    async def modern_asgi(scope, receive, send):
        # The shared auth fixture has an immediate receive; use the modern ASGI
        # file-send contract instead of its legacy disconnect-listener loop.
        await app({**scope, "asgi": {"version": "3.0", "spec_version": "2.4"}}, receive, send)

    app.include_router(routes.router, prefix="/api")
    app.add_middleware(UploadedAssetHeadersMiddleware)
    from starlette.staticfiles import StaticFiles

    item = upload()
    app.mount("/static/uploads", StaticFiles(directory=str(service.media_upload_root())))
    (service.media_upload_root() / "legacy.json").write_text('{"legacy": true}')
    assert exchange(modern_asgi, "GET", "/static/uploads/legacy.json")[0] == 200
    assert exchange(modern_asgi, "GET", f"/static/uploads/_private/{item['id']}/original.png")[0] == 404
    assert exchange(modern_asgi, "GET", f"/static/uploads/_PRIVATE/{item['id']}/original.png")[0] == 404
    assert exchange(modern_asgi, "GET", f"/static/uploads/general/../_private/{item['id']}/original.png")[0] == 404
    assert exchange(modern_asgi, "GET", "/api/media/assets")[0] == 401
    for path in (
        "/static/uploads/_private/asset_fake/original.png",
        "/static/uploads/_PRIVATE/asset_fake/original.png",
        "/static/uploads/general/../_private/asset_fake/original.png",
        "/static/uploads/general\\..\\_private/asset_fake/original.png",
    ):
        assert exchange(modern_asgi, "GET", path)[0] == 404
    app.dependency_overrides[get_current_user] = lambda: {"id": "owner"}
    assert exchange(modern_asgi, "GET", "/api/media/assets")[0] == 200


def test_published_a_remains_public_when_draft_uses_b_and_after_republication(media):
    from test_payments_flow import InMemoryDomainRepository, _create_customer_project

    from app.modules.domain.schemas import CustomerWebsiteUpdate
    from app.modules.domain.services import CUSTOMER_WEBSITE_CONFIG, CustomerProjectService

    repo = InMemoryDomainRepository()
    project = _create_customer_project(repo)
    for name in library.ENTITIES + library.SNAPSHOTS:
        media[name] = Collection(repo.collections.setdefault(name, []))
    # The fixture repository replaces collection lists; resolve them on each query.
    original_collection = library.collection

    def fresh(name):
        if name == "media_assets":
            return original_collection(name)
        return Collection(repo.collections.setdefault(name, []))

    # This test controls only its fixture lookup, never the application database.
    previous = library.collection
    library.collection = fresh
    try:
        a, b = upload(name="a.png"), upload(image((20, 10)), name="b.png")
        project["ownerId"] = "owner"
        project["payment"] = {"status": "paid", "testMode": True}
        project["blocks"][0]["props"]["mediaImage"] = a["url"]
        for page in project.get("pages", []):
            page["blocks"][0]["props"]["mediaImage"] = a["url"]
        repo.replace_document("customer_websites", project["id"], project, "missing", "missing", "duplicate")
        projects = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repo)
        published_a = projects.publish(project["id"])
        current = repo.find_document("customer_websites", {"id": project["id"]})
        current["blocks"][0]["props"]["mediaImage"] = b["url"]
        for page in current.get("pages", []):
            page["blocks"][0]["props"]["mediaImage"] = b["url"]
        projects.update(project["id"], CustomerWebsiteUpdate.model_validate({**current, "saveAsDraft": True}))
        saved = repo.find_document("customer_websites", {"id": project["id"]})
        assert saved["publishedMediaAssetIds"] == [a["id"]]
        assert a["id"] in str(published_a["snapshot"])
        assert b["id"] not in str(published_a["snapshot"])
        assert library.public_use(a["id"])
        assert not library.public_use(b["id"])
        with pytest.raises(NuvlyError) as failure:
            library.retire(a["id"], "owner", a["updatedAt"])
        assert failure.value.code == "MEDIA_IN_USE"
        published_b = projects.publish(project["id"])
        assert b["id"] in str(published_b["snapshot"])
        assert a["id"] not in library.referenced_ids(published_b["snapshot"])
        stored_b = repo.find_document("customer_website_snapshots", {"id": published_b["id"]})
        assert "preview=" not in str(stored_b["snapshot"])
        assert library.public_use(b["id"])
        # Historic snapshots still retain A, even after the current publication changes.
        assert library.usages(library.owned(a["id"], "owner"), "owner")["used"]
    finally:
        library.collection = previous


def test_retired_content_can_be_reused_without_overwriting_originals(media, monkeypatch):
    item = upload()
    before = (service.media_upload_root() / "_private" / item["id"] / "original.png").read_bytes()
    library.retire(item["id"], "owner", item["updatedAt"])
    monkeypatch.setattr(
        service, "image_variants", lambda *args: pytest.fail("A retained validated resource needs no reprocessing")
    )
    restored = upload()
    assert restored["id"] == item["id"]
    assert restored["state"] == "available"
    assert (service.media_upload_root() / "_private" / item["id"] / "original.png").read_bytes() == before


def test_pdf_download_headers_and_identical_variants_share_one_file(media):
    item = upload(pdf(), mime="application/pdf", name="menu.pdf")
    result = routes.asset_content(item["id"], "display", "", {"id": "owner"})
    assert result.headers["content-disposition"].startswith("attachment")
    assert result.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in result.headers["content-security-policy"]
    assert len(list((service.media_upload_root() / "_private" / item["id"]).iterdir())) == 1


def test_public_pdf_view_and_download_keep_the_same_authorization_and_sandbox(media):
    item = upload(pdf(), mime="application/pdf", name="catalog.pdf")
    with pytest.raises(NuvlyError):
        routes.asset_content(item["id"], "display", "", None, "inline")
    with pytest.raises(NuvlyError):
        routes.asset_content(item["id"], "display", "", {"id": "other"}, "inline")
    viewed = routes.asset_content(item["id"], "display", "", {"id": "owner"}, "inline")
    downloaded = routes.asset_content(item["id"], "display", "", {"id": "owner"}, "attachment")
    assert viewed.headers["content-disposition"].startswith("inline")
    assert downloaded.headers["content-disposition"].startswith("attachment")
    assert viewed.path == downloaded.path
    assert viewed.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in viewed.headers["content-security-policy"]
    media["customer_websites"].documents.append(
        {"id": "public", "customerStatus": "published", "publishedMediaAssetIds": [item["id"]]}
    )
    assert routes.asset_content(item["id"], "display", "", None, "inline").status_code == 200
    assert library.public_resources({"documentUrl": item["url"]})["mediaResources"][item["id"]]["size"] == item["size"]
    image_item = upload()
    with pytest.raises(NuvlyError) as invalid:
        library.validate_references({"documentUrl": image_item["url"]}, "owner")
    assert invalid.value.code == "MEDIA_TYPE_MISMATCH"


def test_published_pdf_stays_available_while_the_draft_replaces_its_reference(media, monkeypatch):
    from test_missing_commercial_content import content_block
    from test_payments_flow import InMemoryDomainRepository, _create_customer_project

    from app.modules.domain.schemas import CustomerWebsiteUpdate
    from app.modules.domain.services import CUSTOMER_WEBSITE_CONFIG, CustomerProjectService

    repository = InMemoryDomainRepository()
    project = _create_customer_project(repository)
    original_collection = library.collection
    monkeypatch.setattr(
        library,
        "collection",
        lambda name: (
            original_collection(name)
            if name == "media_assets"
            else Collection(repository.collections.setdefault(name, []))
        ),
    )
    first_pdf = upload(pdf(), mime="application/pdf", name="catalog.pdf")
    # A distinct valid PDF gives the draft a different physical resource.
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=400)
    output = BytesIO()
    writer.write(output)
    second_pdf = upload(output.getvalue(), mime="application/pdf", name="updated.pdf")
    block = content_block("documents")
    row = block["props"]["collections"]["itemsText"]["items"][0]
    row.pop("externalDocumentUrl")
    row.update(documentUrl=first_pdf["url"], publicAuthorized=True)
    project.update(
        ownerId="owner",
        payment={"status": "paid", "testMode": True},
        blocks=[block],
        layout={"sectionOrder": [block["id"]]},
    )
    project["pages"] = [
        {"id": "primary", "kind": "primary", "title": "Inicio", "path": "/", "blocks": deepcopy(project["blocks"])}
    ]
    repository.replace_document("customer_websites", project["id"], project, "missing", "missing", "duplicate")
    projects = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG, repository=repository)
    first = deepcopy(projects.publish(project["id"]))
    current = repository.find_document("customer_websites", {"id": project["id"]})
    for blocks in (current["blocks"], current["pages"][0]["blocks"]):
        blocks[0]["props"]["collections"]["itemsText"]["items"][0]["documentUrl"] = second_pdf["url"]
    projects.update(project["id"], CustomerWebsiteUpdate.model_validate({**current, "saveAsDraft": True}))
    assert library.public_use(first_pdf["id"])
    assert not library.public_use(second_pdf["id"])
    assert routes.asset_content(first_pdf["id"], "display", "", None, "inline").status_code == 200
    with pytest.raises(NuvlyError):
        routes.asset_content(second_pdf["id"], "display", "", None, "inline")
    with pytest.raises(NuvlyError) as used:
        library.retire(first_pdf["id"], "owner", first_pdf["updatedAt"])
    assert used.value.code == "MEDIA_IN_USE"
    second = projects.publish(project["id"])
    assert second_pdf["id"] in str(second["snapshot"])
    assert second_pdf["id"] not in str(first["snapshot"])
    assert library.public_use(second_pdf["id"])


def test_template_withdrawal_preserves_authorized_existing_instances_only(media):
    item = upload(owner="designer", scope="website_template")
    media["website_templates"].documents.append(
        {"id": "template", "templateStatus": "published", "publishedMediaAssetIds": [item["id"]]}
    )
    library.validate_references({"image": item["url"]}, "customer")
    media["customer_websites"].documents.append(
        {"id": "site", "ownerId": "customer", "mediaAssetIds": [item["id"]], "image": item["url"]}
    )
    media["website_templates"].documents[0]["templateStatus"] = "archived"
    library.validate_references({"image": item["url"]}, "customer")
    resolved = routes.resolve_assets(
        MediaResolveRequest(ids=[item["id"]]), {"id": "customer", "accountType": "customer"}
    )
    assert "preview=" in resolved["items"][0]["previewUrl"]
    with pytest.raises(NuvlyError):
        library.validate_references({"image": item["url"]}, "unrelated")


def test_pdf_cannot_be_associated_with_an_image_property(media):
    item = upload(pdf(), mime="application/pdf", name="menu.pdf")
    library.validate_references({"documentUrl": item["url"]}, "owner")
    for document in (
        {"logo": item["url"]},
        {"props": {"heroImage": item["url"]}},
        {"props": {"collections": {"itemsText": {"items": [{"media": {"url": item["url"]}}]}}}},
    ):
        with pytest.raises(NuvlyError) as failure:
            library.validate_references(document, "owner")
        assert failure.value.code == "MEDIA_TYPE_MISMATCH"


def test_reference_normalization_never_replaces_surrounding_user_text(media):
    item = upload()
    text = "Texto personalizado: " + item["previewUrl"]
    assert library.canonical_tree({"description": text})["description"] == text
    assert library.private_previews({"description": text}, "owner")["description"] == text

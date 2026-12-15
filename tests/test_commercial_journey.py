"""Cross-route commercial regressions using real auth and isolated repositories."""

import json
import subprocess
from copy import deepcopy
from io import BytesIO
from pathlib import Path

import pytest
from commercial_journey_support import TEST_PASSWORD, build_journey
from pypdf import PdfWriter
from test_business_profiles import block as business_block
from test_media_library import image
from test_payments_flow import InMemoryDomainRepository, _invitation_payload, _website_payload
from test_payments_flow import future_catalog as future_catalog
from test_security_phase1 import HEADERS, exchange
from test_security_phase1 import auth_app as auth_app

from app.core.config import get_settings
from app.core.errors import NuvlyError
from app.modules.domain import studio_routes
from app.modules.domain.services import WEBSITE_TEMPLATE_CONFIG, TemplateService
from app.modules.payments.terms import WEBSITE_TERMS


class Session:
    def __init__(self, app, name, *, internal=False):
        self.app = app
        self.headers = {
            "origin": "https://front.test",
            "x-nuvly-session-mode": "cookie",
            "x-nuvly-auth-scope": "internal" if internal else "customer",
        }
        status, headers, _ = exchange(
            app,
            "POST",
            "/api/admin/auth/login" if internal else "/api/auth/login",
            self.headers,
            {"email": name + "@example.test", "password": TEST_PASSWORD},
        )
        assert status == 200
        assert "HttpOnly" in headers[b"set-cookie"].decode()
        self.headers["cookie"] = headers[b"set-cookie"].decode().split(";", 1)[0]

    def request(self, method, path, body=None, expected=200):
        status, _, payload = exchange(self.app, method, path, self.headers, body)
        assert status == expected, payload
        return payload


@pytest.fixture(params=["native", "firebase"])
def journey(monkeypatch, tmp_path, request):
    import app.main as main

    state = build_journey(monkeypatch, tmp_path, "https://front.test")
    monkeypatch.setattr(get_settings(), "auth_cookie_transport", request.param)
    state.app = main.app
    state.admin = Session(main.app, "admin", internal=True)
    state.a = Session(main.app, "owner-a")
    state.b = Session(main.app, "owner-b")
    return state


def create_web(journey, *, publish_template=True):
    template = journey.admin.request("POST", "/api/studio/website-templates", _website_payload(), expected=201)
    if publish_template:
        journey.admin.request("POST", f"/api/studio/website-templates/{template['id']}/publish", {})
    project = journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=201)
    return template, project


def pay(journey, project):
    payment = journey.a.request(
        "POST",
        "/api/payments/create-checkout",
        {
            "projectType": project["productType"],
            "projectId": project["id"],
            "provider": "transbank",
            "termsAccepted": True,
            "termsVersion": WEBSITE_TERMS["version"],
        },
    )
    journey.payment.gateway_states["journey-" + payment["paymentId"]] = "paid"
    return journey.a.request("GET", f"/api/payments/{payment['paymentId']}?provider=transbank")


@pytest.fixture(
    scope="module",
    params=[
        ("web-lumiere-01", 7, 16),
        ("web-maison-01", 4, 15),
        ("web-distrito-01", 7, 16),
        ("web-muse-01", 4, 6),
        ("web-serein-01", 4, 6),
    ],
)
def beauty_payload(request):
    frontend = Path(__file__).parents[2] / "wedding_invitations_catalog"
    result = subprocess.run(
        ["node", "scripts/template-fixture.mjs", request.param[0]],
        cwd=frontend,
        capture_output=True,
        encoding="utf-8",
        check=True,
        timeout=45,
    )
    return json.loads(result.stdout), request.param[1], request.param[2]


def test_beauty_basic_real_preset_edit_reload_quota_isolation_and_publication(journey, beauty_payload):
    source, page_count, image_count = beauty_payload
    payload = deepcopy(source)
    payload.setdefault("metadata", {})["catalogVisible"] = True
    payload["metadata"]["approvalStatus"] = "visual_approved"  # Isolated fixture only.
    template = journey.admin.request("POST", "/api/studio/website-templates", payload, expected=201)
    assert template["planTier"] == "plus"
    assert len(template["pages"]) == page_count
    journey.admin.request("POST", f"/api/studio/website-templates/{template['id']}/publish", {})
    project = journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=201)
    path = "/api/customer/websites/" + project["id"]
    assert project["planTier"] == "plus"
    from app.modules.domain.image_limits import website_image_quota

    assert website_image_quota(project)["used"] == image_count
    pages = deepcopy(project["pages"])
    hero = next(block for block in pages[0]["blocks"] if block["type"] == "hero")
    hero["props"]["title"] = "Mi salón personalizado"

    # Confirming demo data is an explicit customer action; only this fixture does it.
    def confirm(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "demoContent" and isinstance(item, dict):
                    fields = item.get("fields", item)
                    for field, state in fields.items():
                        if state == "demo":
                            fields[field] = "confirmed"
                else:
                    confirm(item)
        elif isinstance(value, list):
            for item in value:
                confirm(item)

    confirm(pages)
    saved = journey.a.request(
        "PUT",
        path,
        {
            "title": project["title"],
            "pages": pages,
            "publicSlug": "lumiere-local-test",
            "expectedUpdatedAt": project["updatedAt"],
        },
    )
    reloaded = journey.a.request("GET", path)
    assert reloaded["pages"] == saved["pages"]
    assert (
        next(b for b in reloaded["pages"][0]["blocks"] if b["type"] == "hero")["props"]["title"]
        == "Mi salón personalizado"
    )
    assert journey.admin.request("GET", "/api/studio/website-templates/" + template["id"])["pages"] == template["pages"]
    journey.b.request("GET", path, expected=403)

    attack = deepcopy(reloaded["pages"])
    for index in range(17):
        attack[0]["blocks"][0]["props"][f"imageAttack{index}"] = f"/assets/uncontracted-{index}.webp"
    rejection = journey.a.request(
        "PUT",
        path,
        {"title": saved["title"], "pages": attack, "planTier": "pro", "expectedUpdatedAt": saved["updatedAt"]},
        expected=422,
    )
    assert rejection["error"]["code"] == "IMAGE_QUOTA_EXCEEDED"
    assert journey.a.request("GET", path)["planTier"] == "plus"
    assert journey.a.request("GET", path)["pages"] == saved["pages"]
    pay(journey, saved)  # Isolated, simulated gateway; no real payment.
    published = journey.a.request("GET", path)
    public = exchange(journey.app, "GET", "/api/public/websites/" + published["publicSlug"])
    assert public[0] == 200
    assert public[2]["snapshot"]["planTier"] == "plus"
    assert len(public[2]["snapshot"]["pages"]) == page_count


def upload(session, data, *, name="image.png", mime="image/png", expected=201, scope=None):
    boundary = "nuvly-journey-boundary"
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\nContent-Type: {mime}\r\n\r\n'.encode()
        + data
        + (
            f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="scope"\r\n\r\n{scope}'.encode()
            if scope
            else b""
        )
        + f"\r\n--{boundary}--\r\n".encode()
    )
    status, _, result = exchange(
        session.app,
        "POST",
        "/api/media/upload",
        {**session.headers, "content-type": "multipart/form-data; boundary=" + boundary},
        body,
    )
    assert status == expected, result
    return result


def test_api_purchase_draft_reload_publication_and_owner_isolation(journey):
    template, project = create_web(journey)
    identifier = project["id"]
    path = "/api/customer/websites/" + identifier
    # Creation retry recovers the owner's existing temporary draft.
    assert (
        journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=201)["id"]
        == identifier
    )
    journey.b.request("GET", path, expected=403)
    journey.b.request("PUT", path, {"title": "Attack", "expectedUpdatedAt": project["updatedAt"]}, expected=403)
    journey.a.request("POST", path + "/publish", expected=402)
    saved = journey.a.request(
        "PUT", path, {"title": "Journey draft A", "publicSlug": "journey-a", "expectedUpdatedAt": project["updatedAt"]}
    )
    assert journey.a.request("GET", path)["title"] == "Journey draft A"
    checkout = {
        "projectType": "website",
        "projectId": identifier,
        "provider": "transbank",
        "termsAccepted": True,
        "termsVersion": WEBSITE_TERMS["version"],
    }
    payment = journey.a.request("POST", "/api/payments/create-checkout", checkout)
    payment_path = f"/api/payments/{payment['paymentId']}?provider=transbank"
    assert journey.a.request("GET", payment_path)["status"] == "pending"
    journey.b.request("GET", payment_path, expected=403)
    journey.payment.gateway_states["journey-" + payment["paymentId"]] = "paid"
    assert journey.a.request("GET", payment_path)["status"] == "paid"
    paid = journey.a.request("GET", path)
    public_path = "/api/public/websites/" + paid["publicSlug"]
    status, _, public = exchange(journey.app, "GET", public_path)
    assert status == 200 and public["snapshot"]["title"] == "Journey draft A"
    count = len(journey.repository.collections["customer_website_snapshots"])
    assert journey.a.request("GET", payment_path)["status"] == "paid"
    assert len(journey.repository.collections["customer_website_snapshots"]) == count
    changed = journey.a.request(
        "PUT", path, {"title": "Journey private B", "expectedUpdatedAt": paid["updatedAt"], "saveAsDraft": True}
    )
    assert exchange(journey.app, "GET", public_path)[2]["snapshot"]["title"] == "Journey draft A"
    assert journey.a.request("GET", path)["title"] == "Journey private B"
    journey.a.request(
        "PUT",
        path,
        {"title": "Stale overwrite", "expectedUpdatedAt": saved["updatedAt"], "saveAsDraft": True},
        expected=409,
    )
    journey.a.request("POST", path + "/publish")
    assert exchange(journey.app, "GET", public_path)[2]["snapshot"]["title"] == changed["title"]
    assert journey.admin.request("GET", "/api/studio/website-templates/" + template["id"])["title"] == template["title"]


def test_registration_ui_endpoint_issues_cookie_and_rejects_duplicate_accounts(auth_app):
    app, _ = auth_app
    payload = {
        "name": "New owner",
        "email": "new-owner@example.test",
        "confirmEmail": "new-owner@example.test",
        "password": TEST_PASSWORD,
        "confirmPassword": TEST_PASSWORD,
    }
    status, headers, session = exchange(app, "POST", "/api/auth/register", HEADERS, payload)
    assert status == 201
    assert session["token"] == "" and session["user"]["accountType"] == "customer"
    assert "HttpOnly" in headers[b"set-cookie"].decode()
    assert exchange(app, "POST", "/api/auth/register", HEADERS, payload)[0] == 409
    assert exchange(app, "POST", "/api/auth/register", HEADERS, {**payload, "email": "invalid"})[0] == 422


def test_same_origin_session_restore_does_not_require_origin_on_safe_get(auth_app):
    app, _ = auth_app
    status, headers, _ = exchange(
        app, "POST", "/api/auth/login", HEADERS, {"email": "client@example.test", "password": "Original1#"}
    )
    assert status == 200
    credentials = {key: value for key, value in HEADERS.items() if key != "origin"}
    credentials["cookie"] = headers[b"set-cookie"].decode().split(";", 1)[0]
    assert exchange(app, "GET", "/api/auth/me", credentials)[0] == 200
    assert exchange(app, "GET", "/api/auth/me", {**credentials, "origin": "https://evil.test"})[0] == 403
    assert exchange(app, "POST", "/api/auth/logout", credentials)[0] == 403


def test_internal_author_and_invitation_purchase_edit_reload_and_publication(journey, future_catalog):
    designer = Session(journey.app, "designer", internal=True)
    template = designer.request("POST", "/api/studio/invitation-templates", _invitation_payload(), expected=201)
    designer.request("POST", f"/api/studio/invitation-templates/{template['id']}/publish", {})
    cards = exchange(journey.app, "GET", "/api/public/invitation-templates")[2]
    assert any(card["id"] == template["id"] for card in cards)
    project = journey.a.request("POST", "/api/customer/invitations", {"templateId": template["id"]}, expected=201)
    path = "/api/customer/invitations/" + project["id"]
    project = journey.a.request(
        "PUT",
        path,
        {"title": "Boda de prueba ñ", "publicSlug": "boda-journey", "expectedUpdatedAt": project["updatedAt"]},
    )
    assert journey.a.request("GET", path)["title"] == "Boda de prueba ñ"
    journey.b.request("GET", path, expected=403)
    pay(journey, project)
    status, _, public = exchange(journey.app, "GET", "/api/public/invitations/boda-journey")
    assert status == 200 and public["snapshot"]["title"] == project["title"]
    assert designer.request("GET", "/api/studio/invitation-templates/" + template["id"])["title"] == template["title"]
    # Guest administration / durable RSVP are not exposed by these routes.
    # This covers only the implemented invitation commerce/publication segment.


def test_failed_purchase_and_invalid_save_do_not_publish_or_destroy_draft(journey):
    _, project = create_web(journey)
    path = "/api/customer/websites/" + project["id"]
    project = journey.a.request(
        "PUT",
        path,
        {"title": "Retener borrador", "publicSlug": "failed-journey", "expectedUpdatedAt": project["updatedAt"]},
    )
    journey.a.request("PUT", path, {"title": "", "expectedUpdatedAt": project["updatedAt"]}, expected=422)
    assert journey.a.request("GET", path)["title"] == "Retener borrador"
    payment = journey.a.request(
        "POST",
        "/api/payments/create-checkout",
        {
            "projectType": "website",
            "projectId": project["id"],
            "provider": "transbank",
            "termsAccepted": True,
            "termsVersion": WEBSITE_TERMS["version"],
        },
    )
    journey.payment.gateway_states["journey-" + payment["paymentId"]] = "failed"
    result = journey.a.request("GET", f"/api/payments/{payment['paymentId']}?provider=transbank")
    assert result["status"] == "failed"
    assert exchange(journey.app, "GET", "/api/public/websites/failed-journey")[0] == 404
    failed = journey.a.request("GET", path)
    assert failed["title"] == "Retener borrador" and not failed.get("publishedSnapshotId")
    assert pay(journey, failed)["status"] == "paid"
    assert exchange(journey.app, "GET", "/api/public/websites/failed-journey")[0] == 200


def test_designer_pages_media_preview_catalog_and_later_template_changes_preserve_acquired_sites(journey):
    designer = Session(journey.app, "designer", internal=True)
    asset = upload(designer, image(size=(48, 32), color="purple"), scope="website_template")
    payload = _website_payload()
    hero = {**payload["blocks"][0], "props": {"title": "Diseño A", "mediaImage": asset["url"]}}
    payload["blocks"] = [hero]
    payload["pages"] = [
        {"id": "home", "kind": "primary", "path": "/", "title": "Inicio", "blocks": [hero]},
        {
            "id": "services",
            "kind": "linked",
            "path": "/servicios",
            "slug": "servicios",
            "title": "Servicios",
            "parentPageId": "home",
            "blocks": [{**hero, "id": "linked-hero", "props": {"title": "Servicio propio"}}],
        },
    ]
    template = designer.request("POST", "/api/studio/website-templates", payload, expected=201)
    path = "/api/studio/website-templates/" + template["id"]
    assert designer.request("GET", path)["pages"][1]["blocks"][0]["props"]["title"] == "Servicio propio"
    designer.request("POST", path + "/publish")
    assert (
        exchange(journey.app, "GET", "/api/public/website-templates/" + template["slug"])[2]["snapshot"]["pages"][1][
            "id"
        ]
        == "services"
    )
    cards = exchange(journey.app, "GET", "/api/public/website-templates?tags=agency")[2]
    assert any(card["id"] == template["id"] for card in cards)
    site = journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=201)
    acquired = deepcopy(journey.a.request("GET", "/api/customer/websites/" + site["id"]))
    current = designer.request("GET", path)
    changed = deepcopy(payload)
    changed.update(title="Diseño B", expectedUpdatedAt=current["updatedAt"])
    changed["styles"]["colors"] = {"primary": "#123456"}
    changed["blocks"][0]["props"]["title"] = "Cambio del diseñador"
    changed["pages"][0]["blocks"] = changed["blocks"]
    designer.request("PUT", path, changed)
    designer.request("POST", path + "/publish")
    recovered = journey.a.request("GET", "/api/customer/websites/" + site["id"])
    for field in ("blocks", "pages", "styles", "templateSnapshotId"):
        assert recovered[field] == acquired[field]
    assert recovered["blocks"][0]["props"]["title"] == "Diseño A"


def test_upload_and_publication_failures_preserve_the_previous_publication_and_allow_retry(journey, monkeypatch):
    from app.modules.media import service as media_service

    _, project = create_web(journey)
    path = "/api/customer/websites/" + project["id"]
    project = journey.a.request(
        "PUT",
        path,
        {"title": "Versión pública A", "publicSlug": "recovery-route", "expectedUpdatedAt": project["updatedAt"]},
    )
    pay(journey, project)
    public_path = "/api/public/websites/recovery-route"
    published = exchange(journey.app, "GET", public_path)[2]
    current = journey.a.request("GET", path)
    journey.a.request(
        "PUT", path, {"title": "Borrador B", "expectedUpdatedAt": current["updatedAt"], "saveAsDraft": True}
    )
    writer = media_service.write_immutable
    monkeypatch.setattr(
        media_service, "write_immutable", lambda *args: (_ for _ in ()).throw(OSError("Controlled storage failure"))
    )
    failed = upload(journey.a, image(size=(32, 24), color="orange"), expected=500)
    assert failed["error"]["code"] == "UPLOAD_FAILED"
    assert exchange(journey.app, "GET", public_path)[2] == published
    monkeypatch.setattr(media_service, "write_immutable", writer)
    asset = upload(journey.a, image(size=(32, 24), color="orange"))
    assert asset["state"] == "available"
    insert = journey.repository.insert_document

    def unavailable(collection, *args, **kwargs):
        if collection == "customer_website_snapshots":
            raise NuvlyError("Publicación temporalmente no disponible", 503, "CONTROLLED_PUBLICATION_FAILURE")
        return insert(collection, *args, **kwargs)

    monkeypatch.setattr(journey.repository, "insert_document", unavailable)
    journey.a.request("POST", path + "/publish", expected=503)
    assert exchange(journey.app, "GET", public_path)[2] == published
    assert journey.a.request("GET", path)["title"] == "Borrador B"
    monkeypatch.setattr(journey.repository, "insert_document", insert)
    journey.a.request("POST", path + "/publish")
    recovered = exchange(journey.app, "GET", public_path)[2]
    assert recovered["snapshot"]["title"] == "Borrador B" and recovered["version"] == published["version"] + 1


def test_api_media_collection_associations_survive_reorder_copy_remove_and_publication(journey):
    _, project = create_web(journey)
    images = [
        upload(journey.a, image(size=(40, 24), color=color), name=f"photo-{index}.png")
        for index, color in enumerate(("red", "green", "blue"))
    ]
    assert upload(journey.a, image(size=(40, 24), color="red"))["id"] == images[0]["id"]
    assert upload(journey.b, image(size=(40, 24), color="red"))["id"] != images[0]["id"]
    journey.b.request("GET", "/api/media/assets/" + images[0]["id"], expected=404)
    rows = [
        {
            "id": f"item-{index}",
            "name": f"Producto {index}",
            "description": "Detalle",
            "price": "$1.000",
            "order": index,
            "enabled": True,
            "media": {"url": asset["url"]},
            "action": {"type": "external", "url": f"https://example.test/product-{index}"},
        }
        for index, asset in enumerate(images)
    ]
    catalog = {
        "id": "products",
        "type": "products",
        "variant": "PR1-Grid",
        "enabled": True,
        "order": 1,
        "props": {"collections": {"itemsText": {"version": 1, "items": rows, "categories": []}}},
        "settings": {},
    }
    path = "/api/customer/websites/" + project["id"]
    saved = journey.a.request(
        "PUT",
        path,
        {
            "title": "Collections test",
            "publicSlug": "collections-test",
            "expectedUpdatedAt": project["updatedAt"],
            "layout": {"sectionOrder": ["products"]},
            "blocks": [catalog],
            "pages": [{"id": "primary", "kind": "primary", "title": "Inicio", "path": "/", "blocks": [catalog]}],
        },
    )
    edited = deepcopy(saved["blocks"][0])
    collection = edited["props"]["collections"]["itemsText"]
    original = deepcopy(collection["items"])
    collection["items"] = [original[2], original[0], original[1]]
    collection["items"][0].update(name="Producto editado", media={"url": images[1]["url"]})
    duplicate = {**deepcopy(collection["items"][1]), "id": "item-copy"}
    collection["items"].append(duplicate)
    collection["items"] = [row for row in collection["items"] if row["id"] != "item-1"]
    for index, row in enumerate(collection["items"]):
        row["order"] = index
    changed = journey.a.request(
        "PUT",
        path,
        {
            "title": saved["title"],
            "expectedUpdatedAt": saved["updatedAt"],
            "blocks": [edited],
            "pages": [{"id": "primary", "kind": "primary", "title": "Inicio", "path": "/", "blocks": [edited]}],
        },
    )
    assert (
        journey.a.request("GET", path)["blocks"][0]["props"]["collections"]
        == changed["blocks"][0]["props"]["collections"]
    )
    pay(journey, changed)
    published = exchange(journey.app, "GET", "/api/public/websites/collections-test")[2]["snapshot"]
    actual = published["blocks"][0]["props"]["collections"]["itemsText"]["items"]
    assert [row["id"] for row in actual] == ["item-2", "item-0", "item-copy"]
    assert actual[0]["name"] == "Producto editado" and images[1]["id"] in actual[0]["media"]["url"]
    assert actual[0]["action"]["url"] == "https://example.test/product-2"
    assert images[0]["id"] in actual[2]["media"]["url"] and actual[2]["action"] == actual[1]["action"]
    # A previous publication keeps its media available after the private draft changes.
    current = journey.a.request("GET", path)
    empty = deepcopy(edited)
    empty["props"]["collections"]["itemsText"]["items"] = []
    journey.a.request(
        "PUT",
        path,
        {
            "title": current["title"],
            "expectedUpdatedAt": current["updatedAt"],
            "saveAsDraft": True,
            "blocks": [empty],
            "pages": [{"id": "primary", "kind": "primary", "title": "Inicio", "path": "/", "blocks": [empty]}],
        },
    )
    assert (
        len(
            exchange(journey.app, "GET", "/api/public/websites/collections-test")[2]["snapshot"]["blocks"][0]["props"][
                "collections"
            ]["itemsText"]["items"]
        )
        == 3
    )
    assert journey.a.request("GET", path)["blocks"][0]["props"]["collections"]["itemsText"]["items"] == []
    status, headers, content = exchange(journey.app, "GET", images[0]["url"])
    assert status == 200 and headers[b"content-type"].startswith(b"image/") and content
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.write(output)
    document = upload(journey.a, output.getvalue(), name="condiciones.pdf", mime="application/pdf")
    assert document["kind"] == "document"
    assert exchange(journey.app, "GET", document["url"])[0] == 404


def test_api_profile_inheritance_and_two_sites_keep_public_revision_independent(journey):
    template, first = create_web(journey)
    first_path = "/api/customer/websites/" + first["id"]
    first = journey.a.request(
        "PUT",
        first_path,
        {"title": first["title"], "publicSlug": "profile-first", "expectedUpdatedAt": first["updatedAt"]},
    )
    pay(journey, first)
    second = journey.a.request("POST", "/api/customer/websites", {"templateId": template["id"]}, expected=201)
    assert second["id"] != first["id"]
    profile = journey.a.request(
        "POST",
        "/api/customer/businesses",
        {"requestId": "profile-journey", "profile": {"name": "Global A", "phone": "+56912345678"}},
        expected=201,
    )
    journey.b.request("GET", "/api/customer/businesses/" + profile["id"], expected=404)
    blocks = [
        business_block(title={"mode": "inherit", "source": "name"}),
        {**business_block("hero", "HE1-Modern-Impact", title={"mode": "custom", "source": "name"}), "id": "local"},
        {
            **business_block("footer", "FTE1-Industrial-Dark", title={"mode": "hidden", "source": "name"}),
            "id": "hidden",
        },
    ]
    for site in (journey.a.request("GET", first_path), second):
        journey.a.request(
            "PUT",
            "/api/customer/websites/" + site["id"],
            {
                "title": site["title"],
                "businessProfileId": profile["id"],
                "expectedUpdatedAt": site["updatedAt"],
                "saveAsDraft": True,
                "layout": {"sectionOrder": [b["id"] for b in blocks]},
                "blocks": blocks,
                "pages": [{"id": "primary", "kind": "primary", "title": "Inicio", "path": "/", "blocks": blocks}],
            },
        )
    journey.a.request("POST", first_path + "/publish")
    public_before = exchange(journey.app, "GET", "/api/public/websites/profile-first")[2]
    journey.a.request(
        "PUT",
        "/api/customer/businesses/" + profile["id"],
        {"expectedUpdatedAt": profile["updatedAt"], "profile": {"name": "Global B"}},
    )
    for site in (first, second):
        draft = journey.a.request("GET", "/api/customer/websites/" + site["id"])
        assert draft["businessProfileData"]["name"] == "Global B"
        assert draft["blocks"][1]["props"]["title"] == "Mi nombre local"
        assert draft["blocks"][2]["settings"]["businessBindings"]["title"]["mode"] == "hidden"
    assert exchange(journey.app, "GET", "/api/public/websites/profile-first")[2] == public_before
    assert public_before["snapshot"]["businessProfileData"]["name"] == "Global A"


@pytest.mark.parametrize("path", ["website-templates", "invitation-templates"])
def test_internal_template_routes_reject_anonymous_and_customer_sessions(auth_app, monkeypatch, path):
    app, _ = auth_app
    repo = InMemoryDomainRepository()
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repo)
    monkeypatch.setattr(
        studio_routes, "website_service" if path.startswith("website") else "invitation_service", service
    )
    app.include_router(studio_routes.router, prefix="/api")
    url = "/api/studio/" + path
    assert exchange(app, "GET", url)[0] == 401
    status, headers, _ = exchange(
        app, "POST", "/api/auth/login", HEADERS, {"email": "client@example.test", "password": "Original1#"}
    )
    assert status == 200
    credentials = {**HEADERS, "cookie": headers[b"set-cookie"].decode().split(";", 1)[0]}
    assert exchange(app, "GET", url, credentials)[0] in {401, 403}
    status, headers, _ = exchange(
        app,
        "POST",
        "/api/admin/auth/login",
        {**HEADERS, "x-nuvly-auth-scope": "internal"},
        {"email": "admin@example.test", "password": "Original1#"},
    )
    assert status == 200
    internal = {**HEADERS, "x-nuvly-auth-scope": "internal", "cookie": headers[b"set-cookie"].decode().split(";", 1)[0]}
    assert exchange(app, "GET", url, internal)[0] == 200

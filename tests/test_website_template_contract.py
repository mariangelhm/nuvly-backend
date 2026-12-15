from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict

import pytest
from test_payments_flow import future_catalog as future_catalog

from app.core.errors import NuvlyError
from app.modules.domain.schemas import (
    PublishRequest,
    WebsiteTemplateCreate,
    WebsiteTemplateResponse,
    WebsiteTemplateUpdate,
)
from app.modules.domain.services import WEBSITE_TEMPLATE_CONFIG, TemplateService
from app.modules.pricing.service import ensure_pricing_seed


def _get_nested(document: Dict[str, Any], dotted_key: str) -> Any:
    value: Any = document
    for part in dotted_key.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


class InMemoryDomainRepository:
    def __init__(self) -> None:
        self.collections: dict[str, list[dict[str, Any]]] = {}

    def database_name(self) -> str:
        return "in-memory"

    def insert_document(
        self,
        collection_name: str,
        document: Dict[str, Any],
        duplicate_message: str,
        duplicate_code: str = "DUPLICATED_SLUG",
    ) -> Dict[str, Any]:
        self.collections.setdefault(collection_name, []).append(deepcopy(document))
        return deepcopy(document)

    def find_documents(
        self,
        collection_name: str,
        filters: Dict[str, Any],
        limit: int = 20,
        skip: int = 0,
        sort_field: str = "updatedAt",
        sort_direction: int = -1,
    ) -> list[Dict[str, Any]]:
        documents = [
            deepcopy(document)
            for document in self.collections.get(collection_name, [])
            if self._matches(document, filters)
        ]
        documents.sort(key=lambda document: _get_nested(document, sort_field), reverse=sort_direction == -1)
        documents = documents[skip:]
        if limit > 0:
            documents = documents[:limit]
        return documents

    def find_document(self, collection_name: str, filters: Dict[str, Any]) -> Dict[str, Any] | None:
        for document in self.collections.get(collection_name, []):
            if self._matches(document, filters):
                return deepcopy(document)
        return None

    def find_document_by_slug(self, collection_name: str, slug: str) -> Dict[str, Any] | None:
        return self.find_document(collection_name, {"slug": slug})

    def replace_document(
        self,
        collection_name: str,
        document_id: str,
        document: Dict[str, Any],
        not_found_message: str,
        not_found_code: str,
        duplicate_message: str,
        duplicate_code: str = "DUPLICATED_SLUG",
        expected_updated_at: str | None = None,
    ) -> Dict[str, Any]:
        documents = self.collections.get(collection_name, [])
        for index, current in enumerate(documents):
            if current.get("id") == document_id:
                if expected_updated_at is not None and current.get("updatedAt") != expected_updated_at:
                    raise NuvlyError("Concurrent update", 409, "PROJECT_VERSION_CONFLICT")
                documents[index] = deepcopy(document)
                return deepcopy(document)
        raise AssertionError(f"Document not found in test repository: {collection_name}/{document_id}")

    def count_documents(self, collection_name: str, filters: Dict[str, Any]) -> int:
        return len(
            [document for document in self.collections.get(collection_name, []) if self._matches(document, filters)]
        )

    @staticmethod
    def _matches(document: Dict[str, Any], filters: Dict[str, Any]) -> bool:
        for key, expected in filters.items():
            value = _get_nested(document, key)
            if isinstance(expected, dict) and "$in" in expected:
                if not isinstance(value, list) or not any(item in expected["$in"] for item in value):
                    return False
                continue
            if value != expected:
                return False
        return True


def _build_full_website_payload() -> Dict[str, Any]:
    block_types = [
        "navigation",
        "hero",
        "services",
        "projects",
        "beforeAfter",
        "process",
        "socialProof",
        "content",
        "leadForm",
        "footer",
    ]
    blocks = []
    for index, block_type in enumerate(block_types, start=1):
        blocks.append(
            {
                "id": f"blk_{block_type}",
                "type": block_type,
                "label": block_type.title(),
                "category": "marketing",
                "description": f"Block {block_type} description",
                "variant": f"{block_type}-variant-a",
                "enabled": True,
                "order": index,
                "props": {
                    "headline": f"Headline for {block_type}",
                    "image": f"/assets/web-pages/image-{index}.png",
                    "items": [{"title": f"Item {index}", "image": f"/assets/web-pages/image-{index}.png"}],
                },
                "settings": {
                    "spacing": {"top": 24 + index, "bottom": 24 + index},
                    "visibility": {"mobile": True, "desktop": True},
                },
            }
        )

    linked_page_blocks = [
        {
            "id": "blk_linked_intro",
            "type": "content",
            "variant": "content-variant-b",
            "enabled": True,
            "order": 1,
            "props": {"headline": "Detalle del servicio"},
            "settings": {},
        }
    ]

    return {
        "title": "Studio Contract Template",
        "slug": "studio-contract-template",
        "experienceType": "web",
        "planTier": "custom",
        "templateCategory": "corporate",
        "styles": {
            "themeId": "solarized-studio",
            "colors": {
                "background": "#f5efe6",
                "surface": "#fffdf9",
                "text": "#1e1b18",
                "accent": "#d97706",
            },
            "typography": {
                "headingFont": "Fraunces",
                "bodyFont": "Source Sans 3",
            },
            "effects": {
                "borderRadius": {"card": 20, "button": 999},
                "shadows": {"hero": "0 24px 60px rgba(30,27,24,0.12)"},
            },
        },
        "layout": {
            "sectionOrder": [block["id"] for block in blocks],
            "canvas": {"maxWidth": 1280, "gutter": 24},
        },
        "pages": [
            {
                "id": "main",
                "kind": "primary",
                "title": "Web Principal",
                "slug": "",
                "path": "/",
                "parentPageId": None,
                "source": {
                    "blockId": None,
                    "blockType": None,
                    "sourceItemIndex": None,
                    "sourceChildKey": None,
                },
                "seo": {},
                "settings": {},
                "blocks": blocks,
            },
            {
                "id": "navigation_services::nav-0::overview",
                "kind": "linked",
                "title": "Servicios overview",
                "slug": "servicios-overview",
                "path": "/servicios-overview",
                "parentPageId": "main",
                "source": {
                    "blockId": "blk_navigation",
                    "blockType": "navigation",
                    "sourceItemIndex": 0,
                    "sourceChildKey": "overview",
                },
                "seo": {"title": "Servicios overview"},
                "settings": {"enabled": True, "tier": "pro"},
                "blocks": linked_page_blocks,
            },
        ],
        "seo": {
            "title": "Studio Contract Template",
            "description": "Website template round-trip contract.",
            "noIndex": True,
            "openGraph": {
                "image": "/assets/web-pages/image-1.png",
            },
        },
        "metadata": {
            "category": "landing",
            "style": "editorial",
            "purpose": "lead-generation",
            "coverImage": "/assets/web-pages/image-1.png",
            "badge": "Nuevo",
            "featured": True,
            "level": "premium",
            "basePrice": 149,
            "tags": ["agency", "portfolio", "services"],
            "approvalStatus": "visual_approved",
            "catalogVisible": True,
            "previewVariant": "desktop",
            "previewStyle": {"frame": "browser", "accent": "#d97706"},
            "customFlag": "preserve-me",
        },
    }


def _response_json(document: Dict[str, Any]) -> Dict[str, Any]:
    return WebsiteTemplateResponse.model_validate(document).model_dump(mode="json")


def _expect_custom_flags(blocks: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
    expected = deepcopy(blocks)
    for block in expected:
        block["customVariant"] = True
    return expected


def _assert_contract_subset(document: Dict[str, Any]) -> None:
    assert document["experienceType"] == "web"
    assert document["templateStatus"] == "draft"
    assert document["status"] == "draft"
    assert document["layout"]["sectionOrder"] == [block["id"] for block in document["blocks"]]
    assert document["pages"][0]["id"] == "main"
    assert document["pages"][1]["path"] == "/servicios-overview"
    assert document["metadata"]["previewVariant"] == "desktop"
    assert document["metadata"]["linkedPages"][0]["id"] == "navigation_services::nav-0::overview"
    assert document["blocks"][0]["label"] == "Navigation"
    assert document["blocks"][0]["category"] == "marketing"
    assert document["blocks"][0]["description"] == "Block navigation description"
    assert document["blocks"][0]["props"]["image"] == "/assets/web-pages/image-1.png"


def test_website_template_contract_preserves_complete_shape() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)

    created = service.create(WebsiteTemplateCreate.model_validate(_build_full_website_payload()))
    response = _response_json(created)

    _assert_contract_subset(response)
    assert response["styles"]["effects"]["borderRadius"]["card"] == 20
    assert response["metadata"]["customFlag"] == "preserve-me"
    assert response["metadata"]["coverImage"] == "/assets/web-pages/image-1.png"
    assert response["seo"]["openGraph"]["image"] == "/assets/web-pages/image-1.png"
    assert response["blocks"][4]["props"]["items"][0]["image"] == "/assets/web-pages/image-5.png"
    assert "websiteData" not in response


def test_website_template_saves_band_story_content_for_standard_plans() -> None:
    for plan_tier in ("plus", "pro"):
        repository = InMemoryDomainRepository()
        ensure_pricing_seed(repository=repository)
        service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)
        block = {
            "id": "story",
            "type": "content",
            "variant": "COA3-Band-Story-Split",
            "enabled": True,
            "order": 1,
            "props": {"title": "Nuestra historia", "body": "Contenido editorial"},
        }
        payload = {
            "title": "Historia editorial",
            "slug": "historia-editorial",
            "productType": "website",
            "planTier": plan_tier,
            "templateCategory": "beauty",
            "blocks": [block],
        }

        created = service.create(WebsiteTemplateCreate.model_validate(payload))
        first_read = _response_json(service.get(created["id"]))
        service.update(created["id"], WebsiteTemplateUpdate.model_validate(first_read))
        saved = _response_json(service.get(created["id"]))

        assert saved["blocks"][0]["variant"] == block["variant"]
        assert saved["blocks"][0]["props"] == block["props"]
        assert saved["pages"][0]["blocks"][0]["variant"] == block["variant"]
        assert saved["selectedComponentExtras"] == []


@pytest.mark.usefixtures("future_catalog")
def test_published_template_preserves_renderer_identity_and_content() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)
    payload = _build_full_website_payload()
    payload["templateComponent"] = "web-manicura-bienestar"
    payload["content"] = {"templateComponent": "web-manicura-bienestar", "customText": "Contenido publicado"}
    created = service.create(WebsiteTemplateCreate.model_validate(payload))
    snapshot = service.publish(created["id"])["snapshot"]
    assert snapshot["templateComponent"] == payload["templateComponent"]
    assert snapshot["content"] == payload["content"]
    response = service.get_public_by_slug(created["slug"])["snapshot"]
    assert response["templateComponent"] == payload["templateComponent"]
    assert response["content"] == payload["content"]


def test_website_template_custom_plan_preserves_manual_base_price_and_does_not_default() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)

    payload = _build_full_website_payload()
    payload["metadata"]["basePrice"] = 123456
    created = service.create(WebsiteTemplateCreate.model_validate(payload))

    assert created["planTier"] == "custom"
    assert created["metadata"]["basePrice"] == 123456

    snapshot = service.publish(created["id"])
    assert snapshot["snapshot"]["metadata"]["basePrice"] == 123456


def test_website_template_plus_plan_without_base_price_defaults_to_plan_base_price() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)

    payload = {
        "title": "Plus Website Template",
        "slug": "plus-website-template",
        "experienceType": "web",
        "productType": "website",
        "planTier": "plus",
        "templateCategory": "corporate",
        "styles": {"themeId": "sunrise"},
        "layout": {"sectionOrder": ["blk_hero"]},
        "blocks": [
            {
                "id": "blk_hero",
                "type": "hero",
                "variant": "H1",
                "enabled": True,
                "order": 1,
                "props": {},
                "settings": {},
            }
        ],
        "pages": [
            {
                "id": "page_home",
                "kind": "primary",
                "title": "Inicio",
                "slug": "",
                "path": "/",
                "parentPageId": None,
                "source": {},
                "seo": {},
                "settings": {},
                "blocks": [
                    {
                        "id": "blk_hero",
                        "type": "hero",
                        "variant": "H1",
                        "enabled": True,
                        "order": 1,
                        "props": {},
                        "settings": {},
                    }
                ],
            }
        ],
        "seo": {"title": "SEO title", "description": "SEO description", "noIndex": False},
        "metadata": {"category": "landing", "coverImage": "/assets/cover.jpg", "tags": ["agency"]},
    }
    created = service.create(WebsiteTemplateCreate.model_validate(payload))

    assert created["metadata"]["basePrice"] == 9990

    snapshot = service.publish(created["id"])
    assert snapshot["snapshot"]["metadata"]["basePrice"] == 9990


def test_website_template_refreshes_plan_price_without_overwriting_manual_price() -> None:
    for price_source in ("plan_base", "manual"):
        repository = InMemoryDomainRepository()
        ensure_pricing_seed(repository=repository)
        service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)
        payload = {
            "title": "Precio actualizado",
            "slug": "precio-actualizado",
            "productType": "website",
            "planTier": "pro",
            "templateCategory": "beauty",
            "blocks": [{"id": "hero", "type": "hero", "variant": "H1"}],
            "metadata": {"basePrice": 49990, "basePriceSource": price_source},
        }
        created = service.create(WebsiteTemplateCreate.model_validate(payload))
        saved = service.update(created["id"], WebsiteTemplateUpdate.model_validate(payload))
        assert saved["metadata"]["basePrice"] == (19990 if price_source == "plan_base" else 49990)
        assert saved["metadata"]["basePriceSource"] == price_source


def test_website_template_custom_plan_without_base_price_defaults_to_plan_base_price() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)

    payload = _build_full_website_payload()
    payload["metadata"].pop("basePrice", None)
    created = service.create(WebsiteTemplateCreate.model_validate(payload))

    assert created["planTier"] == "custom"
    assert created["metadata"]["basePrice"] == 399990

    snapshot = service.publish(created["id"])
    assert snapshot["snapshot"]["metadata"]["basePrice"] == 399990


def test_website_template_publish_allows_manual_base_price_override() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)

    payload = _build_full_website_payload()
    payload["metadata"].pop("basePrice", None)
    created = service.create(WebsiteTemplateCreate.model_validate(payload))

    snapshot = service.publish(created["id"], publish_request=PublishRequest(priceMode="manual", basePrice=0))

    assert snapshot["snapshot"]["metadata"]["basePrice"] == 0
    assert snapshot["snapshot"]["metadata"]["basePriceSource"] == "manual"


def test_website_template_get_put_round_trip_is_lossless_for_editor_contract() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)

    created = service.create(WebsiteTemplateCreate.model_validate(_build_full_website_payload()))
    first_read = _response_json(service.get(created["id"]))

    update_payload = WebsiteTemplateUpdate.model_validate(first_read)
    service.update(created["id"], update_payload)
    second_read = _response_json(service.get(created["id"]))

    first_without_updated_at = deepcopy(first_read)
    second_without_updated_at = deepcopy(second_read)
    first_without_updated_at.pop("updatedAt", None)
    second_without_updated_at.pop("updatedAt", None)

    assert second_without_updated_at == first_without_updated_at


def test_website_template_put_prefers_explicit_root_blocks_when_pages_are_stale() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)

    created = service.create(WebsiteTemplateCreate.model_validate(_build_full_website_payload()))
    first_read = _response_json(service.get(created["id"]))

    update_payload = deepcopy(first_read)
    update_payload["blocks"][2]["props"]["image"] = (
        "http://localhost:8000/static/uploads/website_template/asset_services.png"
    )
    update_payload["blocks"][2]["props"]["items"][0]["image"] = (
        "http://localhost:8000/static/uploads/website_template/asset_services_item.png"
    )

    service.update(created["id"], WebsiteTemplateUpdate.model_validate(update_payload))
    second_read = _response_json(service.get(created["id"]))

    assert (
        second_read["blocks"][2]["props"]["image"]
        == "http://localhost:8000/static/uploads/website_template/asset_services.png"
    )
    assert (
        second_read["pages"][0]["blocks"][2]["props"]["image"]
        == "http://localhost:8000/static/uploads/website_template/asset_services.png"
    )
    assert (
        second_read["blocks"][2]["props"]["items"][0]["image"]
        == "http://localhost:8000/static/uploads/website_template/asset_services_item.png"
    )
    assert (
        second_read["pages"][0]["blocks"][2]["props"]["items"][0]["image"]
        == "http://localhost:8000/static/uploads/website_template/asset_services_item.png"
    )


def test_website_template_put_prefers_pages_when_root_blocks_are_omitted() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)

    created = service.create(WebsiteTemplateCreate.model_validate(_build_full_website_payload()))
    first_read = _response_json(service.get(created["id"]))

    update_payload = deepcopy(first_read)
    update_payload.pop("blocks", None)
    update_payload["pages"][0]["blocks"][0]["props"]["image"] = (
        "http://localhost:8000/static/uploads/website_template/asset_from_pages.png"
    )
    update_payload["pages"][0]["blocks"][0]["props"]["logoImage"] = (
        "http://localhost:8000/static/uploads/website_template/asset_logo_from_pages.png"
    )

    service.update(created["id"], WebsiteTemplateUpdate.model_validate(update_payload))
    second_read = _response_json(service.get(created["id"]))

    assert (
        second_read["blocks"][0]["props"]["image"]
        == "http://localhost:8000/static/uploads/website_template/asset_from_pages.png"
    )
    assert (
        second_read["blocks"][0]["props"]["logoImage"]
        == "http://localhost:8000/static/uploads/website_template/asset_logo_from_pages.png"
    )
    assert (
        second_read["pages"][0]["blocks"][0]["props"]["logoImage"]
        == "http://localhost:8000/static/uploads/website_template/asset_logo_from_pages.png"
    )


def test_website_template_put_preserves_existing_pages_when_root_blocks_are_empty() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)

    created = service.create(WebsiteTemplateCreate.model_validate(_build_full_website_payload()))
    first_read = _response_json(service.get(created["id"]))

    update_payload = deepcopy(first_read)
    update_payload["blocks"] = []
    update_payload.pop("pages", None)

    service.update(created["id"], WebsiteTemplateUpdate.model_validate(update_payload))
    second_read = _response_json(service.get(created["id"]))

    assert second_read["pages"][0]["blocks"] == first_read["pages"][0]["blocks"]
    assert second_read["blocks"] == first_read["blocks"]


def test_website_template_preserves_website_data_when_front_persists_it() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)
    payload = _build_full_website_payload()
    payload["websiteData"] = {
        "businessName": "Nuvly Studio",
        "industry": "creative-services",
        "contactEmail": "studio@nuvly.test",
        "customAnalytics": {"provider": "ga4"},
    }

    created = service.create(WebsiteTemplateCreate.model_validate(payload))
    response = _response_json(service.get(created["id"]))

    assert response["websiteData"] == payload["websiteData"]


def test_website_template_legacy_blocks_are_exposed_as_pages() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)
    payload = _build_full_website_payload()
    legacy_blocks = deepcopy(payload["pages"][0]["blocks"])
    payload.pop("pages")
    payload["blocks"] = legacy_blocks

    created = service.create(WebsiteTemplateCreate.model_validate(payload))
    response = _response_json(service.get(created["id"]))
    snapshot = service.publish(created["id"])

    assert response["pages"][0]["id"] == "main"
    assert response["pages"][0]["blocks"] == _expect_custom_flags(legacy_blocks)
    assert response["metadata"]["linkedPages"] == []
    assert snapshot["snapshot"]["pages"][0]["blocks"] == _expect_custom_flags(legacy_blocks)


def test_website_template_legacy_put_with_blocks_only_preserves_pages_contract() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)
    payload = _build_full_website_payload()
    legacy_blocks = deepcopy(payload["pages"][0]["blocks"])
    linked_pages = deepcopy(payload["pages"][1:])
    payload.pop("pages")
    payload["blocks"] = legacy_blocks
    payload["metadata"]["linkedPages"] = linked_pages

    created = service.create(WebsiteTemplateCreate.model_validate(payload))
    updated = service.update(
        created["id"],
        WebsiteTemplateUpdate.model_validate(
            {
                "title": created["title"],
                "slug": created["slug"],
                "planTier": "custom",
                "templateCategory": "corporate",
                "styles": created["styles"],
                "layout": created["layout"],
                "blocks": legacy_blocks,
                "seo": created["seo"],
                "metadata": created["metadata"],
            }
        ),
    )

    assert updated["pages"][0]["blocks"] == _expect_custom_flags(legacy_blocks)
    assert updated["pages"][1]["id"] == "navigation_services::nav-0::overview"


def test_pages_validation_rejects_duplicate_paths() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)
    payload = _build_full_website_payload()
    payload["pages"][1]["path"] = "/"

    try:
        service.create(WebsiteTemplateCreate.model_validate(payload))
    except NuvlyError as exc:
        assert exc.code in {"DUPLICATED_PAGE_PATH", "INVALID_LINKED_PAGE_PATH"}
    else:
        raise AssertionError("Expected duplicate or invalid path validation error")


def test_pages_validation_rejects_missing_parent_reference() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)
    payload = _build_full_website_payload()
    payload["pages"][1]["parentPageId"] = "missing-page"

    try:
        service.create(WebsiteTemplateCreate.model_validate(payload))
    except NuvlyError as exc:
        assert exc.code == "PAGE_PARENT_NOT_FOUND"
    else:
        raise AssertionError("Expected PAGE_PARENT_NOT_FOUND")


def test_pages_validation_rejects_two_primary_pages() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)
    payload = _build_full_website_payload()
    payload["pages"][1]["kind"] = "primary"
    payload["pages"][1]["path"] = "/secondary-home"
    payload["pages"][1]["parentPageId"] = None

    try:
        service.create(WebsiteTemplateCreate.model_validate(payload))
    except NuvlyError as exc:
        assert exc.code in {"INVALID_PRIMARY_PAGE_COUNT", "INVALID_PRIMARY_PAGE_PATH"}
    else:
        raise AssertionError("Expected primary page validation error")


def test_website_template_normalizes_legacy_metadata_level_names() -> None:
    repository = InMemoryDomainRepository()
    ensure_pricing_seed(repository=repository)
    service = TemplateService(WEBSITE_TEMPLATE_CONFIG, repository=repository)
    payload = _build_full_website_payload()
    payload["metadata"]["level"] = "pro"

    created = service.create(WebsiteTemplateCreate.model_validate(payload))

    assert created["metadata"]["level"] == "advanced"

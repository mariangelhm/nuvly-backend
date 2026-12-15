from typing import Optional

from fastapi import APIRouter, Query, Request, Response

from app.core.catalog import VariantLevel
from app.core.config import get_settings
from app.modules.domain.commercial_sitemap import build_commercial_sitemap
from app.modules.domain.public_cache import conditional_public_snapshot
from app.modules.domain.schemas import PublicTemplateCardResponse, SnapshotResponse
from app.modules.domain.services import (
    CUSTOMER_INVITATION_CONFIG,
    CUSTOMER_WEBSITE_CONFIG,
    INVITATION_TEMPLATE_CONFIG,
    WEBSITE_TEMPLATE_CONFIG,
    CustomerProjectService,
    TemplateService,
)

router = APIRouter(prefix="/public", tags=["public"])
invitation_service = TemplateService(INVITATION_TEMPLATE_CONFIG)
website_service = TemplateService(WEBSITE_TEMPLATE_CONFIG)
customer_invitation_service = CustomerProjectService(CUSTOMER_INVITATION_CONFIG)
customer_website_service = CustomerProjectService(CUSTOMER_WEBSITE_CONFIG)


@router.get("/sitemap.xml", response_class=Response)
def commercial_sitemap():
    origin = get_settings().frontend_public_base_url
    # Validate the configured origin before reading any catalog data. Never use Host.
    build_commercial_sitemap(origin)

    def records(service):
        result = []
        skip = 0
        while True:
            batch = service.list_public(limit=100, skip=skip, compact=True)
            result.extend(batch)
            if len(batch) < 100:
                return result
            skip += 100

    return Response(
        build_commercial_sitemap(origin, records(website_service), records(invitation_service)),
        media_type="application/xml",
    )


def parse_csv(value: Optional[str]) -> list[str] | None:
    if not value:
        return None
    parts = [part.strip() for part in value.split(",") if part.strip()]
    return parts or None


@router.get("/invitation-templates", response_model=list[PublicTemplateCardResponse])
def list_public_invitation_templates(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    category: str | None = Query(default=None),
    level: VariantLevel | None = Query(default=None),
    tags: str | None = Query(default=None),
    eventType: str | None = Query(default=None),
):
    return invitation_service.list_public(
        limit, skip, category, level, parse_csv(tags), eventType, base_url=str(request.base_url).rstrip("/")
    )


@router.get("/invitation-templates/{slug}", response_model=SnapshotResponse)
def get_public_invitation_template(slug: str, request: Request):
    return invitation_service.get_public_by_slug(slug, base_url=str(request.base_url).rstrip("/"))


@router.get("/website-templates", response_model=list[PublicTemplateCardResponse])
def list_public_website_templates(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    category: str | None = Query(default=None),
    level: VariantLevel | None = Query(default=None),
    tags: str | None = Query(default=None),
    industry: str | None = Query(default=None),
    compact: bool = Query(default=False),
):
    return website_service.list_public(
        limit,
        skip,
        category,
        level,
        parse_csv(tags),
        industry,
        base_url=str(request.base_url).rstrip("/"),
        compact=compact,
    )


@router.get("/website-templates/{slug}", response_model=SnapshotResponse)
def get_public_website_template(slug: str, request: Request, response: Response):
    record = website_service.get_public_by_slug(slug, base_url=str(request.base_url).rstrip("/"))
    return conditional_public_snapshot(request, response, record)


@router.get("/invitations/{publicSlug}", response_model=SnapshotResponse)
def get_public_customer_invitation(publicSlug: str, request: Request):
    return customer_invitation_service.get_published_by_slug(publicSlug, base_url=str(request.base_url).rstrip("/"))


@router.get("/websites/{publicSlug}", response_model=SnapshotResponse)
def get_public_customer_website(publicSlug: str, request: Request, response: Response):
    record = customer_website_service.get_published_by_slug(publicSlug, base_url=str(request.base_url).rstrip("/"))
    return conditional_public_snapshot(request, response, record)

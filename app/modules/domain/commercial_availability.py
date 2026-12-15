"""Launch gates apply to discovery and NEW acquisitions, never acquired access."""

from app.core.errors import NuvlyError
from app.modules.domain.commercial_policy import POLICY


def product_enabled(product_type, plan_tier=None):
    product = POLICY["availability"]["products"].get(product_type, {})
    return product.get("enabled") is True and (plan_tier is None or plan_tier in product.get("plans", []))


def document_enabled(document):
    metadata = document.get("metadata") or {}
    component = document.get("templateComponent") or (document.get("content") or {}).get("templateComponent")
    return (
        product_enabled(document.get("productType"), document.get("planTier"))
        and component not in POLICY["availability"]["specializedComponents"]
        and metadata.get("specializedApplication") is not True
        and (metadata.get("localPresetId") or document.get("id")) not in POLICY["availability"]["internalTemplates"]
    )


def template_available(document):
    metadata = document.get("metadata") or {}
    return (
        document_enabled(document)
        and document.get("templateStatus") == "published"
        and bool(document.get("publishedSnapshotId"))
        and metadata.get("catalogVisible") is True
        and metadata.get("approvalStatus") == "visual_approved"
    )


def public_filters(product_type):
    """Filter in Mongo before pagination/projection; no catalog-wide snapshot reads."""
    return {
        "productType": product_type,
        "planTier": {"$in": POLICY["availability"]["products"].get(product_type, {}).get("plans", [])},
        "templateStatus": "published",
        "publishedSnapshotId": {"$ne": None},
        "metadata.catalogVisible": True,
        "metadata.approvalStatus": "visual_approved",
        "metadata.specializedApplication": {"$ne": True},
        "templateComponent": {"$nin": POLICY["availability"]["specializedComponents"]},
        "content.templateComponent": {"$nin": POLICY["availability"]["specializedComponents"]},
        "id": {"$nin": POLICY["availability"]["internalTemplates"]},
        "metadata.localPresetId": {"$nin": POLICY["availability"]["internalTemplates"]},
    }


def assert_new_acquisition(document):
    if not document_enabled(document):
        raise NuvlyError(
            "Este producto o plan no está disponible para nuevas adquisiciones.",
            403,
            "COMMERCIAL_PRODUCT_DISABLED",
        )

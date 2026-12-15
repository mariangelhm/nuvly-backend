"""Opt-in public card projection; full legacy list/detail contracts remain unchanged."""

from copy import deepcopy

from app.modules.domain.public_projection import PUBLIC_METADATA_FIELDS

CARD_FIELDS = (
    "id",
    "schemaVersion",
    "title",
    "slug",
    "templateStatus",
    "productType",
    "planTier",
    "templateCategory",
    "seo",
    "updatedAt",
    "lastPublishedAt",
    "publishedSnapshotId",
)
PAGE_FIELDS = ("id", "kind", "title", "slug", "path", "parentPageId", "source", "seo", "settings")
CARD_PROJECTION = {field: 1 for field in CARD_FIELDS}
CARD_PROJECTION.update({"metadata." + key: 1 for key in PUBLIC_METADATA_FIELDS if key != "linkedPages"})
CARD_PROJECTION.update({"metadata.linkedPages." + key: 1 for key in PAGE_FIELDS})
CARD_PROJECTION["_id"] = 0


def compact_catalog_card(document):
    result = {key: deepcopy(value) for key, value in document.items() if key in CARD_FIELDS}
    metadata = document.get("metadata") or {}
    result["metadata"] = {
        key: deepcopy(value)
        for key, value in metadata.items()
        if key in PUBLIC_METADATA_FIELDS and key != "linkedPages"
    }
    if "linkedPages" in metadata:
        result["metadata"]["linkedPages"] = [
            {key: deepcopy(value) for key, value in page.items() if key in PAGE_FIELDS}
            for page in metadata["linkedPages"]
        ]
    return result

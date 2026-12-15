"""Public views are projections, never copies of a private project document."""

from copy import deepcopy

from app.modules.domain.collection_public import public_collection_tree
from app.modules.domain.demo_content import public_demo_tree

PUBLIC_EXPERIENCE_FIELDS = frozenset(
    {
        "id",
        "title",
        "slug",
        "publicSlug",
        "experienceType",
        "productType",
        "planTier",
        "templateCategory",
        "templateStatus",
        "customerStatus",
        "templateComponent",
        "content",
        "styles",
        "layout",
        "blocks",
        "pages",
        "seo",
        "metadata",
        "invitationData",
        "websiteData",
        "mediaResources",
        "businessProfileData",
        "templateId",
        "templateSnapshotId",
        "version",
        "schemaVersion",
        "publishedAt",
    }
)
PUBLIC_METADATA_FIELDS = frozenset(
    {
        "category",
        "collection",
        "description",
        "name",
        "subcategory",
        "suggestedThemeIds",
        "previewMobileImage",
        "style",
        "purpose",
        "eventType",
        "coverImage",
        "badge",
        "featured",
        "level",
        "basePrice",
        "basePriceSource",
        "tags",
        "catalogVisible",
        "approvalStatus",
        "previewVariant",
        "previewStyle",
        "previewImage",
        "previewKicker",
        "previewTitle",
        "previewMeta",
        "previewNames",
        "previewDate",
        "localPresetId",
        "productType",
        "planTier",
        "templateCategory",
        "linkedPages",
    }
)
PRIVATE_KEYS = frozenset(
    {
        "ownerId",
        "ownerEmail",
        "customerData",
        "payment",
        "externalAuthSubject",
        "externalAuthProvider",
        "guests",
        "rsvpResponses",
        "personalizedMessages",
        "formSubmissions",
        "statusHistory",
        "password",
        "passwordHash",
        "token",
        "tokenHash",
        "refreshToken",
        "accessToken",
        "providerLinks",
    }
)


def remove_private_fields(value):
    if isinstance(value, dict):
        return {key: remove_private_fields(item) for key, item in value.items() if key not in PRIVATE_KEYS}
    if isinstance(value, list):
        return [remove_private_fields(item) for item in value]
    return deepcopy(value)


def public_metadata(metadata: dict) -> dict:
    return remove_private_fields({key: value for key, value in metadata.items() if key in PUBLIC_METADATA_FIELDS})


def public_experience(document: dict) -> dict:
    projected = {key: value for key, value in document.items() if key in PUBLIC_EXPERIENCE_FIELDS}
    if "businessProfileData" in projected:
        from app.modules.domain.business_profiles import public_business_data

        projected["businessProfileData"] = public_business_data(projected["businessProfileData"])
    if "metadata" in projected:
        projected["metadata"] = public_metadata(projected["metadata"] or {})
    from app.modules.media.library import canonical_tree

    return canonical_tree(public_demo_tree(public_collection_tree(remove_private_fields(projected))))

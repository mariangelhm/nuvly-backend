"""Stable media IRIs, private previews, dependencies and non-destructive retirement."""

import hashlib
import hmac
import re
import time
from copy import deepcopy
from urllib.parse import parse_qsl, urlencode, urlsplit

from app.core.config import get_settings
from app.core.database import get_database
from app.core.errors import NuvlyError
from app.core.utils import utc_now_iso

ASSET_PATTERN = re.compile(r"/media/assets/(asset_[a-f0-9]{32})/content")
ENTITIES = (
    "business_profiles",
    "customer_websites",
    "customer_invitations",
    "website_templates",
    "invitation_templates",
)
SNAPSHOTS = (
    "customer_website_snapshots",
    "customer_invitation_snapshots",
    "website_template_snapshots",
    "invitation_template_snapshots",
)


def asset_id(value):
    match = ASSET_PATTERN.search(value) if isinstance(value, str) else None
    return match[1] if match else None


def is_asset_url(value):
    if not isinstance(value, str) or not value.startswith(("/", "http://", "https://")):
        return False
    try:
        return bool(re.fullmatch(r"/(?:[a-zA-Z0-9_-]+/)*media/assets/asset_[a-f0-9]{32}/content", urlsplit(value).path))
    except ValueError:
        return False


def canonical_url(value):
    if not is_asset_url(value):
        return value
    parts = urlsplit(value)
    variant = dict(parse_qsl(parts.query)).get("variant")
    return parts.path + (
        "?" + urlencode({"variant": variant}) if variant in ("thumbnail", "medium", "original") else ""
    )


def canonical_tree(value):
    # Preserve shared root/page block identities established by the normalizer.
    result = deepcopy(value)
    visited = set()

    def walk(node):
        if not isinstance(node, (dict, list)):
            return canonical_url(node) if isinstance(node, str) else node
        if id(node) in visited:
            return node
        visited.add(id(node))
        for key, item in node.items() if isinstance(node, dict) else enumerate(node):
            node[key] = walk(item)
        return node

    return walk(result)


def referenced_ids(value):
    if isinstance(value, dict):
        return set().union(
            *(
                referenced_ids(item)
                for key, item in value.items()
                if key not in ("mediaResources", "publishedMediaAssetIds", "mediaAssetIds")
            ),
            set(),
        )
    if isinstance(value, list):
        return set().union(*(referenced_ids(item) for item in value), set())
    return {match[1] for match in ASSET_PATTERN.finditer(value)} if isinstance(value, str) else set()


def collection(name):
    return get_database()[name]


def public_use(identifier, *, templates_only=False):
    for name in ("website_templates", "invitation_templates") + (
        () if templates_only else ("customer_websites", "customer_invitations")
    ):
        status = "templateStatus" if name.endswith("_templates") else "customerStatus"
        if collection(name).find_one({"publishedMediaAssetIds": identifier, status: "published"}):
            return True
    return False


def authorized_system_use(identifier, owner_id):
    if not owner_id:
        return False
    for name in ("business_profiles", "customer_websites", "customer_invitations"):
        if collection(name).find_one(
            {"ownerId": owner_id, "$or": [{"mediaAssetIds": identifier}, {"publishedMediaAssetIds": identifier}]}
        ):
            return True
    for name in ("customer_website_snapshots", "customer_invitation_snapshots"):
        if collection(name).find_one({"snapshot.ownerId": owner_id, "mediaAssetIds": identifier}):
            return True
    return False


def image_references(value, context=""):
    if isinstance(value, dict):
        return set().union(
            *(
                image_references(item, context + "." + key)
                for key, item in value.items()
                if key not in ("mediaResources", "mediaAssetIds", "publishedMediaAssetIds")
            ),
            set(),
        )
    if isinstance(value, list):
        return set().union(*(image_references(item, context) for item in value), set())
    return (
        referenced_ids(value)
        if re.search(
            r"image|logo|avatar|photo|poster|thumbnail|gallery|background|collections\.[^.]+\.items\.media\.url",
            context,
            re.I,
        )
        else set()
    )


def validate_references(document, owner_id=None, *, system=False):
    identifiers = referenced_ids(document)
    images = image_references(document)

    def document_ids(node, context=""):
        if isinstance(node, dict):
            return set().union(
                *(
                    document_ids(value, key)
                    for key, value in node.items()
                    if key not in ("mediaResources", "mediaAssetIds", "publishedMediaAssetIds")
                ),
                set(),
            )
        if isinstance(node, list):
            return set().union(*(document_ids(value, context) for value in node), set())
        return referenced_ids(node) if context in ("documentUrl", "externalDocumentUrl") else set()

    documents = document_ids(document)
    if not identifiers:
        return
    assets = {item["id"]: item for item in collection("media_assets").find({"id": {"$in": sorted(identifiers)}})}
    for identifier in identifiers:
        item = assets.get(identifier)
        allowed = item and (
            item.get("systemResource")
            if system
            else (owner_id and item.get("ownerId") == owner_id)
            or public_use(identifier, templates_only=True)
            or (item.get("systemResource") and authorized_system_use(identifier, owner_id))
        )
        if not allowed or item.get("state", "available") != "available":
            raise NuvlyError(
                "El recurso no está disponible o no pertenece a este propietario.", 422, "MEDIA_REFERENCE_FORBIDDEN"
            )
        if identifier in documents and item.get("mimeType") != "application/pdf":
            raise NuvlyError("Esta propiedad requiere un PDF.", 422, "MEDIA_TYPE_MISMATCH")
        if identifier in images and item.get("mimeType") == "application/pdf":
            raise NuvlyError("Esta propiedad requiere una imagen; no admite PDF.", 422, "MEDIA_TYPE_MISMATCH")


def sign_preview(item, variant="display"):
    expires = int(time.time()) + 3600
    message = f"{item['id']}:{variant}:{expires}"
    signature = hmac.new(item["previewSecret"].encode(), message.encode(), hashlib.sha256).hexdigest()
    path = f"{get_settings().api_prefix}/media/assets/{item['id']}/content"
    return f"{path}?variant={variant}&preview={expires}.{signature}"


def valid_preview(item, variant, token):
    try:
        expiry, supplied = token.split(".", 1)
        expires = int(expiry)
        if expires < time.time() or expires > time.time() + 3700:
            return False
        expected = hmac.new(
            item["previewSecret"].encode(), f"{item['id']}:{variant}:{expires}".encode(), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, supplied)
    except ValueError, KeyError, AttributeError:
        return False


def owned(identifier, owner_id):
    item = collection("media_assets").find_one({"id": identifier, "ownerId": owner_id})
    if not item:
        raise NuvlyError("No se encontró el archivo.", 404, "MEDIA_NOT_FOUND")
    return item


def descriptor(item, *, preview=False):
    keys = (
        "id",
        "url",
        "thumbnailUrl",
        "mimeType",
        "width",
        "height",
        "size",
        "scope",
        "createdAt",
        "updatedAt",
        "originalName",
        "displayName",
        "kind",
        "state",
        "defaultAlt",
    )
    result = {key: deepcopy(item[key]) for key in keys if key in item}
    result.setdefault("displayName", item.get("originalName") or "Archivo")
    result.setdefault("kind", "document" if item.get("mimeType") == "application/pdf" else "image")
    result.setdefault("state", "available")
    result.setdefault("defaultAlt", "")
    if item.get("mediaVersion") == 2:
        result["variants"] = {
            key: {k: v for k, v in data.items() if k in ("url", "width", "height", "size", "mimeType")}
            for key, data in item["variants"].items()
            if key != "original"
        }
        if preview:
            for name, version in result["variants"].items():
                version["url"] = sign_preview(item, name)
            result["previewUrl"] = sign_preview(item)
            result["thumbnailPreviewUrl"] = sign_preview(item, "thumbnail") if result["kind"] == "image" else ""
    else:
        # Historical originals are never downloaded for a library thumbnail.
        result["thumbnailUrl"] = ""
        result["previewUrl"] = item.get("url", "") if preview else ""
    return result


def private_previews(value, owner_id=None, *, system=False):
    identifiers = referenced_ids(value)
    if not identifiers:
        return value
    assets = {item["id"]: item for item in collection("media_assets").find({"id": {"$in": sorted(identifiers)}})}

    def walk(node):
        if isinstance(node, dict):
            return {key: walk(item) for key, item in node.items()}
        if isinstance(node, list):
            return [walk(item) for item in node]
        identifier = asset_id(node)
        item = assets.get(identifier)
        if (
            is_asset_url(node)
            and item
            and item.get("mediaVersion") == 2
            and (
                (owner_id and item.get("ownerId") == owner_id)
                or (item.get("systemResource") and (system or authorized_system_use(identifier, owner_id)))
            )
        ):
            variant = dict(parse_qsl(urlsplit(node).query)).get("variant", "display")
            return sign_preview(item, variant if variant in item["variants"] else "display")
        return node

    result = walk(value)
    if isinstance(result, dict):
        result["mediaResources"] = {identifier: descriptor(item) for identifier, item in assets.items()}
    return result


def public_resources(document):
    identifiers = referenced_ids(document)
    if not identifiers:
        return document
    document["mediaAssetIds"] = sorted(identifiers)
    document["mediaResources"] = {
        item["id"]: {
            key: value
            for key, value in descriptor(item).items()
            if key
            in ("id", "url", "thumbnailUrl", "mimeType", "width", "height", "variants", "defaultAlt", "size", "kind")
        }
        for item in collection("media_assets").find({"id": {"$in": sorted(identifiers)}})
    }
    return canonical_tree(document)


def usages(item, owner_id):
    matches = []
    old_path = urlsplit(item.get("url", "")).path
    scanned = 0
    for name in ENTITIES + SNAPSHOTS:
        # New records have an indexed manifest. Historical URLs need a conservative scan.
        query = {"mediaAssetIds": item["id"]} if item.get("mediaVersion") == 2 else {}
        for document in collection(name).find(query):
            scanned += 1
            if scanned > 10000:
                return {"used": True, "uncertain": True, "locations": matches[:30]}
            serialized = str(document)
            if item["id"] not in referenced_ids(document) and not (old_path and old_path in serialized):
                continue
            same_owner = (
                document.get("ownerId") == owner_id or (document.get("snapshot") or {}).get("ownerId") == owner_id
            )
            matches.append(
                {
                    "kind": name,
                    "name": (document.get("title") or (document.get("snapshot") or {}).get("title") or "Contenido")
                    if same_owner
                    else "Contenido que utiliza este recurso",
                }
            )
    return {"used": bool(matches), "uncertain": False, "locations": matches[:30]}


def retire(identifier, owner_id, expected_updated_at):
    item = owned(identifier, owner_id)
    usage = usages(item, owner_id)
    if usage["used"]:
        raise NuvlyError(
            "El archivo se utiliza en contenido o publicaciones conservadas y no puede retirarse.", 409, "MEDIA_IN_USE"
        )
    result = collection("media_assets").update_one(
        {"id": identifier, "ownerId": owner_id, "updatedAt": expected_updated_at},
        {"$set": {"state": "retired", "updatedAt": utc_now_iso()}},
    )
    if not result.matched_count:
        raise NuvlyError("El archivo cambió. Actualiza la biblioteca.", 409, "MEDIA_VERSION_CONFLICT")
    # No unlink: a concurrent association can never destroy a published resource.
    return {"id": identifier, "state": "retired", "physicalDeletion": False}

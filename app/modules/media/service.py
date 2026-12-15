from __future__ import annotations

import hashlib
import re
import secrets
import struct
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

from fastapi import Request, UploadFile
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.config import get_settings
from app.core.database import get_database
from app.core.errors import NuvlyError
from app.core.utils import utc_now_iso
from app.modules.media.library import descriptor
from app.modules.media.processing import image_variants, inspect_pdf
from app.modules.media.storage import write_immutable

STATIC_DIR = Path("static")
ALLOWED_CONTENT_TYPES: Final[dict[str, str]] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "application/pdf": "pdf",
}
DEFAULT_SCOPE = "general"
MAX_BATCH_FILES = 20


def media_upload_root() -> Path:
    settings = get_settings()
    return Path(settings.media_storage_root) if settings.media_storage_root else STATIC_DIR / "uploads"


def ensure_static_directories() -> None:
    settings = get_settings()
    if getattr(settings, "media_storage_backend", "filesystem") == "gcsfuse" and (
        not settings.media_storage_durable
        or not settings.media_storage_root
        or not Path(settings.media_storage_root).is_absolute()
    ):
        raise RuntimeError("GCS FUSE requires an absolute MEDIA_STORAGE_ROOT on a configured durable volume.")
    if (
        getattr(settings, "media_storage_backend", "filesystem") == "gcsfuse"
        and settings.app_env in {"production", "prod", "staging", "uat"}
        and not media_upload_root().is_mount()
    ):
        raise RuntimeError("Configured Cloud Storage root is not a mounted filesystem; ephemeral fallback is disabled.")
    if settings.app_env.lower() in {"production", "prod", "staging", "uat"} and (
        not settings.media_storage_durable
        or not settings.media_storage_root
        or not Path(settings.media_storage_root).is_absolute()
    ):
        ephemeral_testing = (
            getattr(settings, "media_allow_ephemeral_for_testing", False)
            and getattr(settings, "media_storage_backend", "filesystem") == "filesystem"
            and not settings.media_storage_durable
            and bool(settings.media_storage_root)
            and Path(settings.media_storage_root).is_absolute()
            and getattr(settings, "payments_environment", None) == "integration"
            and not getattr(settings, "payments_production_enabled", True)
        )
        if not ephemeral_testing:
            raise RuntimeError(
                "Deployed media requires an absolute MEDIA_STORAGE_ROOT on a durable volume and MEDIA_STORAGE_DURABLE=true."
            )
    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    media_upload_root().mkdir(parents=True, exist_ok=True)


def ensure_upload_directory(scope: str) -> Path:
    directory = media_upload_root() / scope
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def build_public_url(request: Request, relative_path: str) -> str:
    settings = get_settings()
    if settings.public_base_url:
        return f"{settings.public_base_url.rstrip('/')}/{relative_path.lstrip('/')}"

    base_url = str(request.base_url).rstrip("/")
    return f"{base_url}/{relative_path.lstrip('/')}"


def _extract_png_dimensions(content: bytes) -> tuple[int, int]:
    if len(content) < 24 or content[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Invalid PNG file")
    return struct.unpack(">II", content[16:24])


def _extract_jpeg_dimensions(content: bytes) -> tuple[int, int]:
    if len(content) < 4 or content[:2] != b"\xff\xd8":
        raise ValueError("Invalid JPEG file")

    offset = 2
    while offset < len(content):
        if content[offset] != 0xFF:
            offset += 1
            continue
        while offset < len(content) and content[offset] == 0xFF:
            offset += 1
        if offset >= len(content):
            break
        marker = content[offset]
        offset += 1
        if marker in {0xD8, 0xD9}:
            continue
        if offset + 2 > len(content):
            break
        segment_length = struct.unpack(">H", content[offset : offset + 2])[0]
        if segment_length < 2 or offset + segment_length > len(content):
            break
        if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
            if offset + 7 > len(content):
                break
            height, width = struct.unpack(">HH", content[offset + 3 : offset + 7])
            return width, height
        offset += segment_length

    raise ValueError("JPEG dimensions not found")


def _extract_webp_dimensions(content: bytes) -> tuple[int, int]:
    if len(content) < 30 or content[:4] != b"RIFF" or content[8:12] != b"WEBP":
        raise ValueError("Invalid WEBP file")

    chunk_type = content[12:16]
    if chunk_type == b"VP8 ":
        if len(content) < 30:
            raise ValueError("Invalid WEBP VP8 file")
        width, height = struct.unpack("<HH", content[26:30])
        return width & 0x3FFF, height & 0x3FFF

    if chunk_type == b"VP8L":
        if len(content) < 25:
            raise ValueError("Invalid WEBP VP8L file")
        bits = int.from_bytes(content[21:25], "little")
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return width, height

    if chunk_type == b"VP8X":
        if len(content) < 30:
            raise ValueError("Invalid WEBP VP8X file")
        width = int.from_bytes(content[24:27], "little") + 1
        height = int.from_bytes(content[27:30], "little") + 1
        return width, height

    raise ValueError("Unsupported WEBP chunk type")


def _parse_svg_length(value: str | None) -> int | None:
    if not value:
        return None
    numeric = "".join(character for character in value if character.isdigit() or character in {".", "-"})
    if not numeric:
        return None
    return max(int(float(numeric)), 0)


def _extract_svg_dimensions(content: bytes) -> tuple[int, int]:
    root = ET.fromstring(content.decode("utf-8"))
    width = _parse_svg_length(root.attrib.get("width"))
    height = _parse_svg_length(root.attrib.get("height"))
    if width and height:
        return width, height

    view_box = root.attrib.get("viewBox")
    if view_box:
        parts = view_box.replace(",", " ").split()
        if len(parts) == 4:
            return max(int(float(parts[2])), 0), max(int(float(parts[3])), 0)

    raise ValueError("SVG dimensions not found")


def extract_dimensions(content_type: str, content: bytes) -> tuple[int, int]:
    if content_type == "image/png":
        return _extract_png_dimensions(content)
    if content_type == "image/jpeg":
        return _extract_jpeg_dimensions(content)
    if content_type == "image/webp":
        return _extract_webp_dimensions(content)
    if content_type == "image/svg+xml":
        return _extract_svg_dimensions(content)
    raise ValueError("Unsupported content type")


def _raise_invalid_file_type() -> None:
    raise NuvlyError(
        "Invalid file type. Allowed types: image/jpeg, image/png, image/webp.",
        status_code=400,
        code="INVALID_FILE_TYPE",
    )


def _resolve_scope(scope: str | None) -> str:
    return scope or DEFAULT_SCOPE


def _validate_batch_size(files: list[UploadFile]) -> None:
    if len(files) > MAX_BATCH_FILES:
        raise NuvlyError(
            f"Batch upload supports a maximum of {MAX_BATCH_FILES} files per request.",
            status_code=400,
            code="TOO_MANY_FILES",
        )


def _safe_name(value):
    return re.sub(r"[\x00-\x1f\x7f]", "", (value or "Archivo").replace("\\", "/").rsplit("/", 1)[-1])[:180] or "Archivo"


def _build_asset_payload(*, file, scope, owner_id, request, client_key=None, reuse=False):
    settings = get_settings()
    if scope not in {"general", "customer_website", "customer_invitation", "website_template", "invitation_template"}:
        raise NuvlyError("Ámbito multimedia no válido.", 400, "INVALID_MEDIA_SCOPE")
    content_type = (file.content_type or "").lower().strip()
    extension = ALLOWED_CONTENT_TYPES.get(content_type)
    if extension is None:
        _raise_invalid_file_type()
    content = file.file.read(settings.media_max_size_bytes + 1)
    if len(content) > settings.media_max_size_bytes:
        raise NuvlyError(f"El archivo supera el máximo de {settings.media_max_size_mb} MB.", 400, "FILE_TOO_LARGE")
    digest = hashlib.sha256(content).hexdigest()
    if reuse:
        existing = get_database().media_assets.find_one({"ownerId": owner_id, "sha256": digest})
        if existing and existing.get("state") in ("available", "retired") and existing.get("mimeType") == content_type:
            existing = {
                **existing,
                "systemResource": existing.get("systemResource")
                or scope in {"website_template", "invitation_template"},
            }
            if existing["state"] == "retired":
                existing.update(state="processing", operationId=secrets.token_hex(16), updatedAt=utc_now_iso())
            return {"document": existing, "files": [], "clientKey": client_key}
    if content_type == "application/pdf":
        pages = inspect_pdf(content)
        width, height = 0, 0
        versions = {
            "display": {"content": content, "width": 0, "height": 0, "extension": "pdf", "mimeType": content_type}
        }
    else:
        pages = None
        width, height, versions = image_variants(content, content_type)
    digest = hashlib.sha256(content).hexdigest()
    identifier = "asset_" + hashlib.sha256(f"{owner_id}:{digest}".encode()).hexdigest()[:32]
    base = f"{settings.api_prefix}/media/assets/{identifier}/content"
    versions["original"] = {
        "content": content,
        "width": width,
        "height": height,
        "extension": extension,
        "mimeType": content_type,
    }
    directory = media_upload_root() / "_private" / identifier
    document = {
        "id": identifier,
        "ownerId": owner_id,
        "mediaVersion": 2,
        "sha256": digest,
        "scope": scope,
        "systemResource": scope in {"website_template", "invitation_template"},
        "url": base,
        "thumbnailUrl": base + "?variant=thumbnail" if width else "",
        "kind": "image" if width else "document",
        "mimeType": content_type,
        "width": width,
        "height": height,
        "size": len(content),
        "format": extension,
        "originalName": _safe_name(file.filename),
        "displayName": _safe_name(file.filename),
        "defaultAlt": "",
        "createdAt": datetime.now(timezone.utc),
        "updatedAt": utc_now_iso(),
        "state": "processing",
        "operationId": secrets.token_hex(16),
        "previewSecret": secrets.token_urlsafe(32),
        "storage": {"provider": settings.media_storage_backend, "directory": f"_private/{identifier}"},
        "variants": {},
    }
    if pages:
        document["pages"] = pages
    prepared = []
    content_paths = {}
    for name, version in versions.items():
        key = f"{name}.{version['extension']}"
        document["variants"][name] = {k: v for k, v in version.items() if k not in ("content", "extension")}
        version_hash = hashlib.sha256(version["content"]).hexdigest()
        physical_key = content_paths.setdefault(version_hash, key)
        document["variants"][name].update(
            path=physical_key,
            size=len(version["content"]),
            url=base + (f"?variant={name}" if name != "display" else ""),
        )
        if physical_key == key:
            prepared.append((directory / key, version["content"]))
    return {"document": document, "files": prepared, "clientKey": client_key}


def _persist_prepared_assets(prepared_assets, *, error_code, error_message):
    assets = get_database().media_assets
    saved = []
    for prepared in prepared_assets:
        document = prepared["document"]
        filters = {"ownerId": document["ownerId"], "sha256": document["sha256"]}
        try:
            try:
                current = assets.find_one_and_update(
                    filters, {"$setOnInsert": document}, upsert=True, return_document=ReturnDocument.AFTER
                )
            except DuplicateKeyError:
                current = assets.find_one(filters)
            if current and current.get("state") == "available":
                if document["systemResource"] and not current.get("systemResource"):
                    assets.update_one({"id": current["id"]}, {"$set": {"systemResource": True}})
                saved.append(current)
                continue
            if current and current.get("state") in ("retired", "failed"):
                result = assets.update_one(
                    {"id": current["id"], "state": current["state"]},
                    {
                        "$set": {
                            "state": "processing",
                            "operationId": document["operationId"],
                            "updatedAt": document["updatedAt"],
                        }
                    },
                )
                if result.matched_count:
                    current = {**current, "operationId": document["operationId"]}
            if not current or current.get("operationId") != document["operationId"]:
                raise NuvlyError(
                    "El archivo se está procesando. Actualiza la biblioteca o reintenta.", 409, "MEDIA_PROCESSING"
                )
            for destination, content in prepared["files"]:
                write_immutable(destination, content)
            available = {**document, "state": "available", "createdAt": current["createdAt"]}
            # A retirement while processing cannot resurrect the library record.
            result = assets.update_one(
                {"id": document["id"], "operationId": document["operationId"], "state": "processing"},
                {"$set": available},
            )
            if not result.matched_count:
                raise NuvlyError(
                    "El archivo cambió durante el procesamiento. Actualiza la biblioteca.",
                    409,
                    "MEDIA_VERSION_CONFLICT",
                )
            saved.append(available)
        except NuvlyError:
            raise
        except Exception as exc:
            try:
                assets.update_one(
                    {"id": document["id"], "operationId": document["operationId"], "state": "processing"},
                    {"$set": {"state": "failed"}},
                )
            except Exception:
                pass  # Preserve files and the processing record for a safe retry; never delete shared content.
            raise NuvlyError(error_message, 500, error_code) from exc
    return saved


def _upload_response(document, client_key=None):
    response = descriptor(document, preview=True)
    response["ownerId"] = document.get("ownerId")
    if client_key is not None:
        response["clientKey"] = client_key
    return response


def upload_media_asset(*, file, scope, owner_id, request):
    ensure_static_directories()
    try:
        prepared = _build_asset_payload(
            file=file, scope=_resolve_scope(scope), owner_id=owner_id, request=request, reuse=True
        )
        return _upload_response(
            _persist_prepared_assets(
                [prepared], error_code="UPLOAD_FAILED", error_message="No se pudo guardar el archivo."
            )[0]
        )
    finally:
        file.file.close()


def upload_media_assets_batch(*, files, scope, owner_id, client_keys, request, partial=False):
    ensure_static_directories()
    try:
        _validate_batch_size(files)
        if client_keys is not None and (len(client_keys) != len(files) or len(set(client_keys)) != len(client_keys)):
            raise NuvlyError("Cada archivo necesita una referencia de carga única.", 400, "UPLOAD_BATCH_FAILED")
        prepared = []
        assets = []
        errors = []
        for index, file in enumerate(files):
            key = client_keys[index] if client_keys is not None else str(index)
            try:
                item = _build_asset_payload(
                    file=file,
                    scope=_resolve_scope(scope),
                    owner_id=owner_id,
                    request=request,
                    client_key=key,
                    reuse=True,
                )
                if partial:
                    document = _persist_prepared_assets(
                        [item], error_code="UPLOAD_FAILED", error_message="No se pudo guardar el archivo."
                    )[0]
                    assets.append(_upload_response(document, key))
                else:
                    prepared.append(item)
            except NuvlyError as error:
                if not partial:
                    raise
                errors.append(
                    {"clientKey": key, "name": _safe_name(file.filename), "code": error.code, "message": error.message}
                )
        if not partial:
            documents = _persist_prepared_assets(
                prepared, error_code="UPLOAD_BATCH_FAILED", error_message="No se pudo guardar la carga."
            )
            assets = [_upload_response(document, item["clientKey"]) for document, item in zip(documents, prepared)]
        return {"assets": assets, "errors": errors}
    finally:
        for file in files:
            file.file.close()

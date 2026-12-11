from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from fastapi.responses import FileResponse

from app.core.config import get_settings
from app.core.errors import NuvlyError
from app.core.rate_limits import consume_rate_limit
from app.core.utils import utc_now_iso
from app.modules.auth.dependencies import get_current_user, get_current_user_optional
from app.modules.media import library
from app.modules.media.schemas import (
    MediaAssetResponse,
    MediaBatchUploadResponse,
    MediaMetadataUpdate,
    MediaResolveRequest,
    MediaScope,
)
from app.modules.media.service import upload_media_asset, upload_media_assets_batch

router = APIRouter(prefix="/media", tags=["media"])


@router.post(
    "/upload",
    response_model=MediaAssetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload an image asset",
)
def upload_media(
    request: Request,
    file: UploadFile = File(...),
    scope: Annotated[MediaScope | None, Form()] = None,
    ownerId: Annotated[str | None, Form()] = None,
    current_user: dict = Depends(get_current_user),
):
    _authorize_scope(scope, current_user)
    _limit_owner(current_user, [file])
    return upload_media_asset(file=file, scope=scope, owner_id=current_user["id"], request=request)


@router.post(
    "/upload-batch",
    response_model=MediaBatchUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload multiple image assets",
)
def upload_media_batch(
    request: Request,
    files: list[UploadFile] = File(...),
    scope: Annotated[MediaScope | None, Form()] = None,
    ownerId: Annotated[str | None, Form()] = None,
    clientKeys: Annotated[list[str] | None, Form()] = None,
    partial: Annotated[bool, Form()] = False,
    current_user: dict = Depends(get_current_user),
):
    _authorize_scope(scope, current_user)
    _limit_owner(current_user, files)
    return upload_media_assets_batch(
        files=files,
        scope=scope,
        owner_id=current_user["id"],
        client_keys=clientKeys,
        request=request,
        partial=partial,
    )


def _authorize_scope(scope, user):
    if scope in {"website_template", "invitation_template"} and user.get("accountType") != "internal":
        raise NuvlyError("Solo usuarios internos pueden subir recursos de templates.", 403, "MEDIA_SCOPE_FORBIDDEN")


def _limit_owner(user, files):
    consume_rate_limit("media-owner", user["id"], 20, 60)
    total = sum(file.size or 0 for file in files)
    if total:
        consume_rate_limit(
            "media-owner-bytes", user["id"], get_settings().media_owner_daily_upload_mb * 1024 * 1024, 86400, cost=total
        )


@router.get("/assets")
def list_assets(
    q: str = Query("", max_length=100),
    kind: str = Query("all", pattern="^(all|image|document)$"),
    sort: str = Query("date", pattern="^(date|name|size)$"),
    limit: int = Query(24, ge=1, le=100),
    skip: int = Query(0, ge=0),
    current_user: dict = Depends(get_current_user),
):
    filters = {"ownerId": current_user["id"], "state": {"$ne": "retired"}}
    if q:
        filters["$or"] = [
            {"displayName": {"$regex": re.escape(q), "$options": "i"}},
            {"originalName": {"$regex": re.escape(q), "$options": "i"}},
        ]
    if kind != "all":
        filters["mimeType"] = (
            "application/pdf" if kind == "document" else {"$in": ["image/jpeg", "image/png", "image/webp"]}
        )
    assets = library.collection("media_assets")
    order = {"date": ("createdAt", -1), "name": ("displayName", 1), "size": ("size", -1)}[sort]
    cursor = assets.find(filters).sort([order, ("id", 1)]).skip(skip).limit(limit)
    return {
        "items": [library.descriptor(item, preview=True) for item in cursor],
        "total": assets.count_documents(filters),
        "limit": limit,
        "skip": skip,
        "limits": {"maxFileSizeMb": get_settings().media_max_size_mb, "maxBatchFiles": 20},
    }


@router.post("/assets/resolve")
def resolve_assets(payload: MediaResolveRequest, current_user: dict = Depends(get_current_user)):
    result = []
    for item in library.collection("media_assets").find({"id": {"$in": payload.ids}}):
        own = item.get("ownerId") == current_user["id"]
        internal = item.get("systemResource") and (
            current_user.get("accountType") == "internal"
            or library.authorized_system_use(item["id"], current_user["id"])
        )
        if own or internal or library.public_use(item["id"], templates_only=True):
            result.append(library.descriptor(item, preview=bool(own or internal)))
    return {"items": result}


@router.post("/assets/{identifier}/system-reference")
def system_reference(identifier: str, current_user: dict = Depends(get_current_user)):
    if current_user.get("accountType") != "internal":
        raise NuvlyError(
            "Solo usuarios internos pueden administrar recursos del sistema.", 403, "MEDIA_SCOPE_FORBIDDEN"
        )
    library.owned(identifier, current_user["id"])
    library.collection("media_assets").update_one(
        {"id": identifier, "ownerId": current_user["id"]}, {"$set": {"systemResource": True}}
    )
    return {"id": identifier}


@router.get("/assets/{identifier}")
def get_asset(identifier: str, current_user: dict = Depends(get_current_user)):
    return library.descriptor(library.owned(identifier, current_user["id"]), preview=True)


@router.get("/assets/{identifier}/usage")
def get_asset_usage(identifier: str, current_user: dict = Depends(get_current_user)):
    return library.usages(library.owned(identifier, current_user["id"]), current_user["id"])


@router.patch("/assets/{identifier}")
def edit_asset(identifier: str, payload: MediaMetadataUpdate, current_user: dict = Depends(get_current_user)):
    item = library.owned(identifier, current_user["id"])
    patch = payload.model_dump(exclude_unset=True)
    patch.pop("expectedUpdatedAt", None)
    if any(value is None for value in patch.values()) or ("displayName" in patch and not patch["displayName"].strip()):
        raise NuvlyError("Escribe un nombre válido o una descripción vacía explícita.", 422, "INVALID_MEDIA_METADATA")
    expected = item.get("updatedAt")
    if expected != payload.expectedUpdatedAt:
        raise NuvlyError("El archivo cambió. Actualiza la biblioteca.", 409, "MEDIA_VERSION_CONFLICT")
    patch["updatedAt"] = utc_now_iso()
    result = library.collection("media_assets").update_one(
        {"id": identifier, "ownerId": current_user["id"], "updatedAt": expected}, {"$set": patch}
    )
    if not result.matched_count:
        raise NuvlyError("El archivo cambió. Actualiza la biblioteca.", 409, "MEDIA_VERSION_CONFLICT")
    return library.descriptor({**item, **patch}, preview=True)


@router.delete("/assets/{identifier}")
def retire_asset(identifier: str, expectedUpdatedAt: str | None = None, current_user: dict = Depends(get_current_user)):
    return library.retire(identifier, current_user["id"], expectedUpdatedAt)


@router.get("/assets/{identifier}/content")
def asset_content(
    identifier: str,
    variant: str = Query("display", pattern="^(display|thumbnail|medium|original)$"),
    preview: str = Query("", max_length=300),
    current_user: dict | None = Depends(get_current_user_optional),
    disposition: str = Query("attachment", pattern="^(attachment|inline)$"),
):
    item = library.collection("media_assets").find_one({"id": identifier, "mediaVersion": 2})
    if not item:
        raise NuvlyError("No se encontró el archivo.", 404, "MEDIA_NOT_FOUND")
    own = current_user and item["ownerId"] == current_user["id"]
    permitted = own or library.valid_preview(item, variant, preview)
    public = not permitted and variant != "original" and library.public_use(identifier)
    if not permitted and not public:
        raise NuvlyError("No se encontró el archivo.", 404, "MEDIA_NOT_FOUND")
    from app.modules.media.service import media_upload_root

    data = item.get("variants", {}).get(variant)
    if not data:
        raise NuvlyError("Versión no disponible.", 404, "MEDIA_VARIANT_NOT_FOUND")
    root = media_upload_root().resolve() / "_private"
    path = (root / identifier / data["path"]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise NuvlyError("El archivo no está disponible temporalmente.", 404, "MEDIA_FILE_UNAVAILABLE")
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "private, no-store" if permitted else "public, max-age=3600",
    }
    attachment = item["kind"] == "document" and disposition != "inline" or variant == "original"
    if attachment or item["kind"] == "document":
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return FileResponse(
        path,
        media_type=data["mimeType"],
        filename="documento.pdf" if item["kind"] == "document" else "imagen." + path.suffix.lstrip("."),
        content_disposition_type="attachment" if attachment else "inline",
        headers=headers,
    )

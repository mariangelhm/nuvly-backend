from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MediaScope = Literal[
    "website_template",
    "invitation_template",
    "customer_website",
    "customer_invitation",
    "general",
]


class MediaAssetResponse(BaseModel):
    id: str
    url: str
    thumbnailUrl: str
    mimeType: str
    width: int
    height: int
    size: int
    scope: str
    ownerId: str | None = None
    createdAt: datetime
    updatedAt: str | None = None
    originalName: str = ""
    displayName: str = "Archivo"
    kind: str = "image"
    state: str = "available"
    defaultAlt: str = ""
    previewUrl: str = ""
    thumbnailPreviewUrl: str = ""
    variants: dict = Field(default_factory=dict)


class MediaMetadataUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expectedUpdatedAt: str | None = None
    displayName: str | None = Field(default=None, min_length=1, max_length=180)
    defaultAlt: str | None = Field(default=None, max_length=500)


class MediaResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    ids: list[str] = Field(min_length=1, max_length=100)


class BatchMediaAssetResponse(MediaAssetResponse):
    clientKey: str | None = None


class MediaBatchUploadResponse(BaseModel):
    assets: list[BatchMediaAssetResponse]
    errors: list[dict[str, str]]

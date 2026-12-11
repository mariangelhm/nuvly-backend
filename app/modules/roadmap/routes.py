"""Administrator-only product planning, separate from the commercial catalog."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.database import get_database
from app.core.errors import NuvlyError
from app.modules.auth.dependencies import get_current_admin_user

router = APIRouter(prefix="/admin/roadmap", tags=["admin-roadmap"])
DEFAULT_ITEMS = json.loads(Path(__file__).with_name("web_defaults.json").read_text(encoding="utf-8"))


class RoadmapItem(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=3000)
    product: Literal["basic", "advanced"] = "advanced"
    status: Literal["idea", "defined", "development", "validation", "available"] = "idea"
    priority: Literal["first", "next", "later"] = "later"
    acceptance: str = Field(default="", max_length=4000)
    notes: str = Field(default="", max_length=4000)


class RoadmapResponse(BaseModel):
    revision: int = Field(ge=0)
    items: list[RoadmapItem]
    updatedAt: datetime | None = None


class RoadmapWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expectedRevision: int = Field(ge=0)
    items: list[RoadmapItem] = Field(min_length=1, max_length=200)

    @field_validator("items")
    @classmethod
    def unique_ids(cls, items):
        if len({item.id for item in items}) != len(items):
            raise ValueError("Each roadmap item must have a unique ID")
        return items


@router.get("/web", response_model=RoadmapResponse)
def read_web_roadmap(_user: dict = Depends(get_current_admin_user)):
    return get_database().product_roadmaps.find_one({"_id": "web"}) or {"revision": 0, "items": DEFAULT_ITEMS}


@router.put("/web", response_model=RoadmapResponse)
def save_web_roadmap(payload: RoadmapWrite, user: dict = Depends(get_current_admin_user)):
    try:
        document = get_database().product_roadmaps.find_one_and_update(
            {"_id": "web", "revision": payload.expectedRevision},
            {
                "$set": {
                    "items": [item.model_dump() for item in payload.items],
                    "updatedAt": datetime.now(timezone.utc),
                    "updatedBy": user["id"],
                },
                "$inc": {"revision": 1},
            },
            upsert=payload.expectedRevision == 0,
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        document = None
    if document is None:
        raise NuvlyError(
            "Otro administrador actualizó la lista. Conserva tus cambios y recarga la versión guardada antes de reconciliar.",
            409,
            "ROADMAP_CONFLICT",
        )
    return document

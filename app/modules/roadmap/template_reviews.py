"""Private visual reviews, stored beside product planning, never on a template."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.core.database import get_database
from app.core.errors import NuvlyError
from app.modules.auth.dependencies import get_current_admin_user

router = APIRouter(prefix="/admin/template-reviews", tags=["admin-template-reviews"])
ReviewKey = Annotated[
    str, Path(min_length=1, max_length=200, pattern=r"^(local|saved):(website|invitation):[A-Za-z0-9_.-]+$")
]


class ReviewFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["pending", "reviewing", "corrections_required", "corrected", "awaiting_approval", "approved"]
    notes: str = Field(default="", max_length=6000)


class ReviewWrite(ReviewFields):
    expectedRevision: int = Field(ge=0)


class ReviewResponse(ReviewFields):
    model_config = ConfigDict(extra="ignore")
    key: str
    revision: int
    updatedAt: datetime


@router.get("", response_model=list[ReviewResponse])
def list_reviews(_user: dict = Depends(get_current_admin_user)):
    return list(get_database().product_roadmaps.find({"kind": "template_visual_review"}).limit(2000))


@router.put("/{review_key}", response_model=ReviewResponse)
def save_review(review_key: ReviewKey, payload: ReviewWrite, user: dict = Depends(get_current_admin_user)):
    try:
        document = get_database().product_roadmaps.find_one_and_update(
            {"_id": "template-review:" + review_key, "revision": payload.expectedRevision},
            {
                "$set": {
                    "kind": "template_visual_review",
                    "key": review_key,
                    "status": payload.status,
                    "notes": payload.notes,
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
            "La revisión cambió en otra sesión. Conserva tus notas y recarga antes de reconciliar.",
            409,
            "TEMPLATE_REVIEW_CONFLICT",
        )
    return document

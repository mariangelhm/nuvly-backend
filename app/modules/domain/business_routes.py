from fastapi import APIRouter, Depends, Query

from app.modules.auth.dependencies import get_current_user
from app.modules.domain.business_profiles import BusinessProfileService, CreateBusiness, UpdateBusiness
from app.modules.media.library import private_previews

router = APIRouter(prefix="/customer/businesses", tags=["businesses"])
service = BusinessProfileService()


@router.get("")
def list_businesses(
    current_user: dict = Depends(get_current_user), limit: int = Query(50, ge=1, le=200), skip: int = Query(0, ge=0)
):
    return [private_previews(item, current_user["id"]) for item in service.list(current_user["id"], limit, skip)]


@router.post("", status_code=201)
def create_business(payload: CreateBusiness, current_user: dict = Depends(get_current_user)):
    return private_previews(service.create(payload, current_user["id"]), current_user["id"])


@router.get("/{profile_id}")
def get_business(profile_id: str, current_user: dict = Depends(get_current_user)):
    return private_previews(service.get(profile_id, current_user["id"]), current_user["id"])


@router.put("/{profile_id}")
def update_business(profile_id: str, payload: UpdateBusiness, current_user: dict = Depends(get_current_user)):
    return private_previews(service.update(profile_id, payload, current_user["id"]), current_user["id"])

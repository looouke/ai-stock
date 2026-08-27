from fastapi import APIRouter

from app.core.config import settings

router = APIRouter()


@router.get("")
async def get_quota(is_paid_user: bool = False) -> dict:
    limit = 5 if is_paid_user else 3
    return {
        "is_paid_user": is_paid_user,
        "daily_limit": limit if is_paid_user else None,
        "used_today": 0,
        "remaining_today": limit,
        "quota_type": "daily" if is_paid_user else "lifetime",
    }

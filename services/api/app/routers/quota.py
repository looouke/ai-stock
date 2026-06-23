from fastapi import APIRouter

from app.core.config import settings

router = APIRouter()


@router.get("")
async def get_quota(is_paid_user: bool = False) -> dict[str, int | bool]:
    limit = settings.paid_daily_limit if is_paid_user else settings.free_daily_limit
    return {
        "is_paid_user": is_paid_user,
        "daily_limit": limit,
        "used_today": 0,
        "remaining_today": limit,
    }

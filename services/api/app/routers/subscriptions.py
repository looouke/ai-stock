from fastapi import APIRouter

from app.models.schemas import EmailSubscriptionRequest, EmailSubscriptionResponse
from app.services.subscription_service import SubscriptionService

router = APIRouter()


@router.post("/email", response_model=EmailSubscriptionResponse)
async def create_email_subscription(request: EmailSubscriptionRequest) -> EmailSubscriptionResponse:
    return await SubscriptionService().create_email_subscription(request)

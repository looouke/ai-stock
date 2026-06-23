from uuid import uuid4

from app.models.schemas import EmailSubscriptionRequest, EmailSubscriptionResponse


class SubscriptionService:
    async def create_email_subscription(self, request: EmailSubscriptionRequest) -> EmailSubscriptionResponse:
        if not request.is_paid_user:
            return EmailSubscriptionResponse(
                subscription_id=str(uuid4()),
                status="requires_membership",
                email=request.email,
                daily_report_limit=0,
                message="邮箱订阅仅限付费用户使用。",
            )
        return EmailSubscriptionResponse(
            subscription_id=str(uuid4()),
            status="active",
            email=request.email,
            daily_report_limit=1,
            message="已创建每日 1 支股票分析报告的邮箱订阅。",
        )

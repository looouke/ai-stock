from fastapi import APIRouter, Depends, HTTPException

from app.models.schemas import QuestionRequest, QuestionResponse
from app.routers.auth import current_user
from app.services.account_service import account_service
from app.services.question_service import QuestionService

router = APIRouter()


@router.post("", response_model=QuestionResponse)
async def ask_question(request: QuestionRequest, user: dict = Depends(current_user)) -> QuestionResponse:
    if not account_service.consume(user, "question"):
        raise HTTPException(status_code=429, detail="今日财经问答额度已用完，可使用积分兑换额外次数")
    try:
        response = await QuestionService().answer(request, user)
        response.remaining_today = account_service.entitlements(account_service.get_user(user["id"]))["question"]["remaining_today"]
        return response
    except Exception:
        account_service.refund(user["id"], "question")
        raise

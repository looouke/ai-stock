from fastapi import APIRouter, Depends, HTTPException

from app.models.schemas import QuestionRequest, QuestionResponse
from app.routers.auth import current_user
from app.services.account_service import account_service
from app.services.question_service import QuestionService

router = APIRouter()


@router.post("", response_model=QuestionResponse)
async def ask_question(request: QuestionRequest, user: dict = Depends(current_user)) -> QuestionResponse:
    if not account_service.consume(user, "question"):
        raise HTTPException(status_code=429, detail="注册赠送的财经问答次数已用完，请充值开通付费会员后继续使用")
    try:
        response = await QuestionService().answer(request, user)
        response.remaining_today = account_service.entitlements(account_service.get_user(user["id"]))["question"]["remaining_today"]
        return response
    except Exception as exc:
        account_service.refund(user["id"], "question")
        raise HTTPException(status_code=502, detail="财经问答智能体暂时未返回有效内容，请稍后重试。") from exc

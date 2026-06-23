from fastapi import APIRouter

from app.models.schemas import QuestionRequest, QuestionResponse
from app.services.question_service import QuestionService

router = APIRouter()


@router.post("", response_model=QuestionResponse)
async def ask_question(request: QuestionRequest) -> QuestionResponse:
    return await QuestionService().answer(request)

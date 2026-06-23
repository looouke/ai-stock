from fastapi import APIRouter

from app.models.schemas import ReportRequest, ReportResponse
from app.services.report_service import ReportService

router = APIRouter()


@router.post("", response_model=ReportResponse)
async def create_report(request: ReportRequest) -> ReportResponse:
    return await ReportService().create_report(request)

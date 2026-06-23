from fastapi import APIRouter, Query

from app.models.schemas import CalendarEventsResponse, CalendarRangeResponse, CalendarSummary
from app.services.calendar_service import CalendarService

router = APIRouter()
service = CalendarService()


@router.get("/events", response_model=CalendarEventsResponse)
async def get_calendar_events(date: str = Query(..., description="Event date in YYYY-MM-DD")) -> CalendarEventsResponse:
    return await service.get_events(date)


@router.get("/summary", response_model=CalendarSummary)
async def get_calendar_summary(date: str = Query(..., description="Summary date in YYYY-MM-DD")) -> CalendarSummary:
    return service.get_summary(date)


@router.get("/range", response_model=CalendarRangeResponse)
async def get_calendar_range(
    start: str = Query(..., description="Start date in YYYY-MM-DD"),
    end: str = Query(..., description="End date in YYYY-MM-DD"),
) -> CalendarRangeResponse:
    return service.get_range(start, end)


@router.get("/summary/today", response_model=CalendarSummary)
async def get_today_calendar_summary() -> CalendarSummary:
    return service.get_today_summary()

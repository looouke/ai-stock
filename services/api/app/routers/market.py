from fastapi import APIRouter, HTTPException, Query

from app.routers.admin import market_service
from app.services.market_chart_service import market_chart_service

router = APIRouter()


@router.get("/latest")
async def latest_market_report() -> dict:
    item = market_service.latest_published()
    if not item:
        raise HTTPException(status_code=404, detail="No published market report")
    return item.model_dump()


@router.get("/history")
async def market_report_history(limit: int = Query(6, ge=1, le=20)) -> dict:
    items = market_service.published_history(limit)
    return {"count": len(items), "items": [item.model_dump() for item in items]}


@router.get("/recent")
async def market_recent_reports(days: int = Query(5, ge=1, le=10)) -> dict:
    groups = market_service.published_recent_days(days)
    return {
        "count": len(groups),
        "days": [
            {"date": group["date"], "items": [item.model_dump() for item in group["items"]]}
            for group in groups
        ],
    }


@router.get("/chart")
async def market_chart(
    market: str = Query("sh", pattern="^(sh|sz|cyb)$"),
    period: str = Query("day", pattern="^(day|intraday)$"),
    limit: int = Query(60, ge=30, le=240),
) -> dict:
    try:
        return await market_chart_service.get_chart(market, limit, period)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Market chart unavailable: {str(exc)[:160]}") from exc


@router.get("/reports/{item_id}")
async def market_report(item_id: str) -> dict:
    items = [item for item in market_service._content_service.list_ai_content(module="market", status="published").items if market_service._is_structured_report(item)]
    for item in items:
        if item.id == item_id:
            return item.model_dump()
    raise HTTPException(status_code=404, detail="Market report not found")

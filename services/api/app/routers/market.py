from fastapi import APIRouter, HTTPException, Query

from app.routers.admin import market_service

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


@router.get("/reports/{item_id}")
async def market_report(item_id: str) -> dict:
    items = [item for item in market_service._content_service.list_ai_content(module="market", status="published").items if market_service._is_structured_report(item)]
    for item in items:
        if item.id == item_id:
            return item.model_dump()
    raise HTTPException(status_code=404, detail="Market report not found")

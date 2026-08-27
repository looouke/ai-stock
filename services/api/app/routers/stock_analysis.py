from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.routers.auth import current_user
from app.services.account_service import account_service
from app.services import stock_analysis_service as stock_service_module
from app.services.stock_data_service import stock_data_service

router = APIRouter()


class StockJobRequest(BaseModel):
    stock: str = Field(min_length=1, max_length=24)
    market: str = "CN"
    personalized: bool | None = None
    position_percent: int = Field(default=0, ge=0, le=100)
    profit_loss_percent: int = Field(default=0, ge=-100, le=300)


def service():
    if stock_service_module.stock_analysis_service is None:
        raise HTTPException(status_code=503, detail="个股分析服务未启动")
    return stock_service_module.stock_analysis_service


@router.post("/jobs")
async def create_job(payload: StockJobRequest, user: dict = Depends(current_user)) -> dict:
    try:
        job = await service().create_job(user, payload.stock, payload.market, payload.position_percent, payload.profit_loss_percent, personalized=payload.personalized)
    except PermissionError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"job": job, "quota": account_service.quota(user)}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        return {"job": service().get_job(user["id"], job_id), "quota": account_service.quota(user)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        service().delete_user_job(user["id"], job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="报告不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"deleted": True, "job_id": job_id}


@router.get("/reports/{report_id}")
async def get_report(report_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        return service().get_report(user["id"], report_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="报告不存在") from exc


@router.get("/masters")
async def masters(user: dict = Depends(current_user)) -> dict:
    return {"masters": service().list_masters(), "quota": account_service.quota(user)}


@router.post("/reports/{report_id}/master-reviews")
async def create_master_review(report_id: str, payload: dict, user: dict = Depends(current_user)) -> dict:
    try:
        review = service().create_master_review(user, report_id, str(payload.get("master_id") or "").strip())
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="报告或大师不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"review": review, "quota": account_service.quota(user)}


@router.get("/reports/{report_id}/master-reviews")
async def list_master_reviews(report_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        service().get_report(user["id"], report_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="报告不存在") from exc
    return {"reviews": service().list_master_reviews(user["id"], report_id), "quota": account_service.quota(user)}


@router.get("/master-reviews/{review_id}")
async def get_master_review(review_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        review = service()._review_dict_by_id(review_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="点评不存在") from exc
    owned = service().list_master_reviews(user["id"], review["report_id"])
    if not any(item["review_id"] == review_id for item in owned):
        raise HTTPException(status_code=404, detail="点评不存在")
    return {"review": review}


@router.get("/history")
async def history(user: dict = Depends(current_user)) -> dict:
    return {"items": service().history(user["id"]), "quota": account_service.quota(user)}


@router.get("/data/{stock_code}")
async def stock_research_data(stock_code: str, period: str = Query("day", pattern="^(day|intraday)$"), user: dict = Depends(current_user)) -> dict:
    """Return only verified market-derived data for progressive UI refreshes."""
    return await stock_data_service.get_chart(stock_code, period)

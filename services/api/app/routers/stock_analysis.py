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
    position_percent: int = Field(default=0, ge=0, le=100)
    profit_loss_percent: int = Field(default=0, ge=-100, le=300)


def service():
    if stock_service_module.stock_analysis_service is None:
        raise HTTPException(status_code=503, detail="个股分析服务未启动")
    return stock_service_module.stock_analysis_service


@router.post("/jobs")
async def create_job(payload: StockJobRequest, user: dict = Depends(current_user)) -> dict:
    try:
        job = service().create_job(user, payload.stock, payload.market, payload.position_percent, payload.profit_loss_percent)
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


@router.get("/reports/{report_id}")
async def get_report(report_id: str, user: dict = Depends(current_user)) -> dict:
    try:
        return service().get_report(user["id"], report_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="报告不存在") from exc


@router.get("/history")
async def history(user: dict = Depends(current_user)) -> dict:
    return {"items": service().history(user["id"]), "quota": account_service.quota(user)}


@router.get("/data/{stock_code}")
async def stock_research_data(stock_code: str, period: str = Query("day", pattern="^(day|intraday)$"), user: dict = Depends(current_user)) -> dict:
    """Return only verified market-derived data for progressive UI refreshes."""
    return await stock_data_service.get_chart(stock_code, period)

from fastapi import APIRouter, Header, HTTPException, Query

from app.models.schemas import (
    AdminAgentSettings,
    AdminAgentStatus,
    AdminCalendarSchedulerSettings,
    AdminMarketChartSettings,
    AdminMarketSchedulerSettings,
    AdminAgentTaskPromptResponse,
    AdminAIContentCreate,
    AdminAIContentGenerateRequest,
    AdminAIContentItem,
    AdminAIContentResponse,
    AdminAIContentUpdate,
    AdminMarketReportGenerateRequest,
    AdminCalendarActionResponse,
    AdminCalendarBulkAction,
    AdminCalendarCollectionSettings,
    AdminCalendarNewsItem,
    AdminCalendarNewsResponse,
    AdminCalendarNewsUpdate,
    CalendarSummary,
    MemberBenefitAdjust,
    MemberExchangeRulesUpdate,
    MemberPointsAdjust,
    MemberStatusUpdate,
)
from app.core.config import settings
from app.agents.openclaw_client import OpenClawAgentClient
from app.routers.calendar import service as calendar_service
from app.services.admin_content_service import AdminContentService
from app.services.market_service import MarketReportService
from app.services.market_chart_service import market_chart_service
from app.services import stock_analysis_service as stock_service_module
from app.services.account_service import account_service
from app.services.market_guess_service import market_guess_service

router = APIRouter()
content_service = AdminContentService()
market_service = MarketReportService(content_service)
calendar_service.set_content_service(content_service)


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    if x_admin_token not in {"dev-admin", "admin"}:
        raise HTTPException(status_code=401, detail="Admin permission required")


@router.get("/market-activity/history")
async def market_activity_history(limit: int = 12, x_admin_token: str | None = Header(default=None)) -> dict:
    require_admin(x_admin_token)
    return market_guess_service.admin_history(limit)


@router.get("/members/overview")
async def member_overview(x_admin_token: str | None = Header(default=None)) -> dict:
    require_admin(x_admin_token)
    return account_service.admin_overview()


@router.get("/members")
async def list_members(
    query: str = "", status: str = "", page: int = 1, page_size: int = 20,
    x_admin_token: str | None = Header(default=None),
) -> dict:
    require_admin(x_admin_token)
    return account_service.admin_users(query=query, status=status, page=max(1, page), page_size=min(max(1, page_size), 100))


@router.get("/members/expiring")
async def expiring_members(x_admin_token: str | None = Header(default=None)) -> dict:
    require_admin(x_admin_token)
    return account_service.expiring_users()


@router.get("/members/exchange-rules")
async def get_member_exchange_rules(x_admin_token: str | None = Header(default=None)) -> dict:
    require_admin(x_admin_token)
    return {"rules": account_service.rules()}


@router.put("/members/exchange-rules")
async def update_member_exchange_rules(payload: MemberExchangeRulesUpdate, x_admin_token: str | None = Header(default=None)) -> dict:
    require_admin(x_admin_token)
    try:
        return {"rules": account_service.update_rules([item.model_dump() for item in payload.rules])}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/members/{user_id}")
async def member_detail(user_id: str, x_admin_token: str | None = Header(default=None)) -> dict:
    require_admin(x_admin_token)
    try:
        return account_service.admin_detail(user_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="会员不存在") from exc


@router.put("/members/{user_id}")
async def update_member(user_id: str, payload: MemberStatusUpdate, x_admin_token: str | None = Header(default=None)) -> dict:
    require_admin(x_admin_token)
    try:
        return account_service.admin_update_member(user_id, payload.status, payload.expires_at, payload.note)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/members/{user_id}/points")
async def adjust_member_points(user_id: str, payload: MemberPointsAdjust, x_admin_token: str | None = Header(default=None)) -> dict:
    require_admin(x_admin_token)
    try:
        return account_service.admin_adjust_points(user_id, payload.delta, payload.note)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/members/{user_id}/benefits")
async def adjust_member_benefits(user_id: str, payload: MemberBenefitAdjust, x_admin_token: str | None = Header(default=None)) -> dict:
    require_admin(x_admin_token)
    try:
        account_service.admin_adjust_benefit(user_id, payload.feature, payload.units, payload.note)
        return account_service.admin_detail(user_id)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/members/{user_id}")
async def delete_member(user_id: str, x_admin_token: str | None = Header(default=None)) -> dict:
    require_admin(x_admin_token)
    try:
        service = stock_service_module.stock_analysis_service
        if service:
            service.delete_user_data(user_id)
        account_service.admin_delete_user(user_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="会员不存在") from exc
    return {"status": "ok", "user_id": user_id}



@router.get("/agent/settings", response_model=AdminAgentSettings)
async def get_agent_settings(
    x_admin_token: str | None = Header(default=None),
) -> AdminAgentSettings:
    require_admin(x_admin_token)
    return content_service.get_agent_settings()


@router.put("/agent/settings", response_model=AdminAgentSettings)
async def update_agent_settings(
    payload: AdminAgentSettings,
    x_admin_token: str | None = Header(default=None),
) -> AdminAgentSettings:
    require_admin(x_admin_token)
    return content_service.update_agent_settings(payload)


@router.get("/agent/status", response_model=AdminAgentStatus)
async def get_agent_status(
    x_admin_token: str | None = Header(default=None),
) -> AdminAgentStatus:
    require_admin(x_admin_token)
    return await content_service.check_agent_status()


@router.get("/agent/task-prompts", response_model=AdminAgentTaskPromptResponse)
async def get_agent_task_prompts(
    x_admin_token: str | None = Header(default=None),
) -> AdminAgentTaskPromptResponse:
    require_admin(x_admin_token)
    return content_service.list_agent_task_prompts()


@router.put("/agent/task-prompts", response_model=AdminAgentTaskPromptResponse)
async def update_agent_task_prompts(
    payload: AdminAgentTaskPromptResponse,
    x_admin_token: str | None = Header(default=None),
) -> AdminAgentTaskPromptResponse:
    require_admin(x_admin_token)
    return content_service.update_agent_task_prompts(payload)


@router.get("/ai-content", response_model=AdminAIContentResponse)
async def list_ai_content(
    module: str | None = None,
    status: str | None = None,
    x_admin_token: str | None = Header(default=None),
) -> AdminAIContentResponse:
    require_admin(x_admin_token)
    return content_service.list_ai_content(module=module, status=status)


@router.post("/ai-content/generate-sample", response_model=AdminAIContentItem)
async def generate_sample_ai_content(
    payload: AdminAIContentGenerateRequest,
    x_admin_token: str | None = Header(default=None),
) -> AdminAIContentItem:
    require_admin(x_admin_token)
    try:
        return await content_service.generate_sample_ai_content(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/ai-content", response_model=AdminAIContentItem)
async def create_ai_content(
    payload: AdminAIContentCreate,
    x_admin_token: str | None = Header(default=None),
) -> AdminAIContentItem:
    require_admin(x_admin_token)
    return content_service.add_agent_output(
        module=payload.module,
        title=payload.title,
        summary=payload.summary,
        body=payload.body,
        target_ref=payload.target_ref,
        task_name=payload.task_name,
        risk_level=payload.risk_level,
    )


@router.patch("/ai-content/{item_id}", response_model=AdminAIContentItem)
async def update_ai_content(
    item_id: str,
    payload: AdminAIContentUpdate,
    x_admin_token: str | None = Header(default=None),
) -> AdminAIContentItem:
    require_admin(x_admin_token)
    try:
        return content_service.update_ai_content(item_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="AI content item not found") from exc


@router.post("/ai-content/publish", response_model=AdminCalendarActionResponse)
async def publish_ai_content(
    payload: AdminCalendarBulkAction,
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarActionResponse:
    require_admin(x_admin_token)
    return content_service.publish_ai_content(payload)


@router.post("/ai-content/unpublish", response_model=AdminCalendarActionResponse)
async def unpublish_ai_content(
    payload: AdminCalendarBulkAction,
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarActionResponse:
    require_admin(x_admin_token)
    return content_service.unpublish_ai_content(payload)


@router.post("/ai-content/delete", response_model=AdminCalendarActionResponse)
async def delete_ai_content(
    payload: AdminCalendarBulkAction,
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarActionResponse:
    require_admin(x_admin_token)
    return content_service.delete_ai_content(payload)


@router.post("/ai-content/auto-review", response_model=AdminCalendarActionResponse)
async def auto_review_ai_content(
    module: str | None = None,
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarActionResponse:
    require_admin(x_admin_token)
    return content_service.auto_review_ai_content(module=module)


@router.post("/market/reports/generate", response_model=AdminAIContentItem)
async def generate_market_report(
    payload: AdminMarketReportGenerateRequest,
    x_admin_token: str | None = Header(default=None),
) -> AdminAIContentItem:
    require_admin(x_admin_token)
    return await market_service.generate(payload.report_date, payload.session, force=payload.force)


@router.get("/market/scheduler/status")
async def get_market_scheduler_status(
    x_admin_token: str | None = Header(default=None),
) -> dict[str, object]:
    require_admin(x_admin_token)
    from app.main import market_scheduler

    return market_scheduler.status()


@router.put("/market/scheduler/settings")
async def update_market_scheduler_settings(
    payload: AdminMarketSchedulerSettings,
    x_admin_token: str | None = Header(default=None),
) -> dict[str, object]:
    require_admin(x_admin_token)
    from app.main import market_scheduler

    return await market_scheduler.set_enabled(payload.enabled)


@router.post("/market/scheduler/run")
async def run_market_scheduler_job(
    session: str = Query("收盘", description="早盘|午间|收盘"),
    x_admin_token: str | None = Header(default=None),
) -> dict[str, object]:
    require_admin(x_admin_token)
    from app.main import market_scheduler

    return await market_scheduler.run_now(session)


@router.get("/market/chart-settings")
async def get_market_chart_settings(
    x_admin_token: str | None = Header(default=None),
) -> dict[str, object]:
    require_admin(x_admin_token)
    return market_chart_service.get_settings()


@router.put("/market/chart-settings")
async def update_market_chart_settings(
    payload: AdminMarketChartSettings,
    x_admin_token: str | None = Header(default=None),
) -> dict[str, object]:
    require_admin(x_admin_token)
    try:
        return market_chart_service.update_settings(
            payload.provider,
            payload.cache_seconds,
            payload.intraday_cache_seconds,
            payload.tushare_token,
            payload.stock_public_fallback_enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/stock-jobs")
async def list_stock_jobs(
    status: str | None = None,
    x_admin_token: str | None = Header(default=None),
) -> dict[str, object]:
    require_admin(x_admin_token)
    service = stock_service_module.stock_analysis_service
    if not service:
        raise HTTPException(status_code=503, detail="个股分析服务未启动")
    items = service.admin_jobs(status)
    return {"count": len(items), "items": items}


@router.post("/stock-jobs/generate")
async def generate_stock_job(payload: dict[str, object], x_admin_token: str | None = Header(default=None)) -> dict[str, object]:
    require_admin(x_admin_token)
    service = stock_service_module.stock_analysis_service
    if not service:
        raise HTTPException(status_code=503, detail="个股分析服务未启动")
    try:
        return {"job": service.create_admin_job(str(payload.get("stock") or ""))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/stock-jobs/{job_id}")
async def get_stock_job_detail(job_id: str, x_admin_token: str | None = Header(default=None)) -> dict[str, object]:
    require_admin(x_admin_token)
    service = stock_service_module.stock_analysis_service
    if not service:
        raise HTTPException(status_code=503, detail="个股分析服务未启动")
    try:
        return service.admin_job_detail(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc


@router.post("/stock-jobs/{job_id}/retry")
async def retry_stock_job(job_id: str, x_admin_token: str | None = Header(default=None)) -> dict[str, object]:
    require_admin(x_admin_token)
    service = stock_service_module.stock_analysis_service
    if not service:
        raise HTTPException(status_code=503, detail="个股分析服务未启动")
    try:
        return service.admin_retry(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc


@router.put("/stock-jobs/{job_id}")
async def update_stock_job(job_id: str, payload: dict[str, object], x_admin_token: str | None = Header(default=None)) -> dict[str, object]:
    require_admin(x_admin_token)
    service = stock_service_module.stock_analysis_service
    if not service:
        raise HTTPException(status_code=503, detail="个股分析服务未启动")
    try:
        return service.admin_update_payload(job_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/stock-jobs/{job_id}")
async def delete_stock_job(job_id: str, x_admin_token: str | None = Header(default=None)) -> dict[str, object]:
    require_admin(x_admin_token)
    service = stock_service_module.stock_analysis_service
    if not service:
        raise HTTPException(status_code=503, detail="个股分析服务未启动")
    try:
        service.admin_delete(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    return {"status": "ok", "job_id": job_id}


@router.post("/calendar/collect", response_model=AdminCalendarNewsResponse)
async def collect_calendar_news(
    date: str = Query(..., description="Event date in YYYY-MM-DD"),
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarNewsResponse:
    require_admin(x_admin_token)
    return await calendar_service.collect_for_review(date)


@router.post("/calendar/events/extract", response_model=AdminCalendarNewsResponse)
async def extract_calendar_events(
    date: str = Query(..., description="Event date in YYYY-MM-DD"),
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarNewsResponse:
    require_admin(x_admin_token)
    return await calendar_service.extract_events_for_review(date)


@router.get("/calendar/settings", response_model=AdminCalendarCollectionSettings)
async def get_calendar_settings(
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarCollectionSettings:
    require_admin(x_admin_token)
    return calendar_service.get_collection_settings()


@router.put("/calendar/settings", response_model=AdminCalendarCollectionSettings)
async def update_calendar_settings(
    payload: AdminCalendarCollectionSettings,
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarCollectionSettings:
    require_admin(x_admin_token)
    return calendar_service.update_collection_settings(payload)


@router.get("/calendar/news", response_model=AdminCalendarNewsResponse)
async def list_calendar_news(
    date: str = Query(..., description="Event date in YYYY-MM-DD"),
    status: str | None = None,
    source_name: str | None = None,
    item_kind: str | None = None,
    q: str | None = None,
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarNewsResponse:
    require_admin(x_admin_token)
    return calendar_service.list_review_items(
        date,
        status=status,
        source_name=source_name,
        query=q,
        item_kind=item_kind,
    )


@router.patch("/calendar/news/{item_id}", response_model=AdminCalendarNewsItem)
async def update_calendar_news(
    item_id: str,
    payload: AdminCalendarNewsUpdate,
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarNewsItem:
    require_admin(x_admin_token)
    try:
        return calendar_service.update_review_item(item_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="News item not found") from exc


@router.post("/calendar/news/publish", response_model=AdminCalendarActionResponse)
async def publish_calendar_news(
    payload: AdminCalendarBulkAction,
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarActionResponse:
    require_admin(x_admin_token)
    return calendar_service.publish_items(payload)


@router.post("/calendar/news/unpublish", response_model=AdminCalendarActionResponse)
async def unpublish_calendar_news(
    payload: AdminCalendarBulkAction,
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarActionResponse:
    require_admin(x_admin_token)
    return calendar_service.unpublish_items(payload)


@router.post("/calendar/news/delete", response_model=AdminCalendarActionResponse)
async def delete_calendar_news(
    payload: AdminCalendarBulkAction,
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarActionResponse:
    require_admin(x_admin_token)
    return calendar_service.delete_items(payload)


@router.post("/calendar/auto-review", response_model=AdminCalendarActionResponse)
async def auto_review_calendar_news(
    date: str = Query(..., description="Event date in YYYY-MM-DD"),
    x_admin_token: str | None = Header(default=None),
) -> AdminCalendarActionResponse:
    require_admin(x_admin_token)
    return await calendar_service.auto_review(date)


@router.post("/calendar/summary/generate", response_model=CalendarSummary)
async def generate_calendar_summary(
    date: str = Query(..., description="Event date in YYYY-MM-DD"),
    x_admin_token: str | None = Header(default=None),
) -> CalendarSummary:
    require_admin(x_admin_token)
    return await calendar_service.generate_summary(date)


@router.get("/calendar/scheduler/status")
async def get_calendar_scheduler_status(
    x_admin_token: str | None = Header(default=None),
) -> dict[str, object]:
    require_admin(x_admin_token)
    from app.main import calendar_scheduler

    return calendar_scheduler.status()


@router.put("/calendar/scheduler/settings")
async def update_calendar_scheduler_settings(
    payload: AdminCalendarSchedulerSettings,
    x_admin_token: str | None = Header(default=None),
) -> dict[str, object]:
    require_admin(x_admin_token)
    from app.main import calendar_scheduler

    return await calendar_scheduler.set_enabled(payload.enabled)


@router.post("/calendar/scheduler/run")
async def run_calendar_scheduler_job(
    job: str = Query("morning_collect", description="morning_collect|midday_collect|evening_preview"),
    x_admin_token: str | None = Header(default=None),
) -> dict[str, object]:
    require_admin(x_admin_token)
    from app.main import calendar_scheduler

    return await calendar_scheduler.run_now(job)


@router.get("/openclaw/status")
async def get_openclaw_status(
    x_admin_token: str | None = Header(default=None),
) -> dict[str, str | bool]:
    require_admin(x_admin_token)
    if not settings.openclaw_endpoint:
        return {"configured": False, "ok": False, "message": "OPENCLAW_ENDPOINT is not configured"}
    client = OpenClawAgentClient(
        settings.openclaw_endpoint,
        api_key=settings.openclaw_api_key,
        timeout_seconds=min(settings.openclaw_timeout_seconds, 15),
    )
    try:
        await client.run_task(
            "health_check",
            input_payload={"ping": "hello"},
            output_schema={"status": "string"},
            tools=[],
        )
    except Exception as exc:
        return {"configured": True, "ok": False, "message": str(exc)}
    return {"configured": True, "ok": True, "message": "OpenClaw endpoint responded"}

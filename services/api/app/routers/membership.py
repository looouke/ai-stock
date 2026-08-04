from fastapi import APIRouter, Depends, HTTPException

from app.models.schemas import MarketGuessPredictionRequest, MemberRedeemRequest, ScreeningRequest
from app.routers.auth import current_user
from app.services.account_service import account_service
from app.services.market_guess_service import market_guess_service
from app.services.admin_content_service import AdminContentService
from app.agents.openclaw_client import OpenClawAgentClient

router = APIRouter()


def summary(user: dict) -> dict:
    current = account_service.get_user(user["id"])
    return {
        "user": current,
        "entitlements": account_service.entitlements(current),
        "rules": account_service.rules(),
    }


@router.get("/summary")
async def get_summary(user: dict = Depends(current_user)) -> dict:
    return summary(user)


@router.get("/points")
async def get_points(user: dict = Depends(current_user)) -> dict:
    return account_service.admin_detail(user["id"])["points"]


@router.get("/exchange-rules")
async def get_exchange_rules(user: dict = Depends(current_user)) -> dict:
    return {"rules": account_service.rules()}


@router.post("/check-in")
async def check_in(user: dict = Depends(current_user)) -> dict:
    try:
        result = account_service.check_in(user)
        return {**result, **summary(user), "activity": market_guess_service.member_state(user["id"])}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/market-activity")
async def market_activity() -> dict:
    return market_guess_service.public_state()


@router.get("/market-activity/me")
async def market_activity_me(user: dict = Depends(current_user)) -> dict:
    return market_guess_service.member_state(user["id"])


@router.post("/market-activity/prediction")
async def submit_market_prediction(payload: MarketGuessPredictionRequest, user: dict = Depends(current_user)) -> dict:
    try:
        return market_guess_service.submit_prediction(user["id"], payload.direction)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/redeem")
async def redeem(payload: MemberRedeemRequest, user: dict = Depends(current_user)) -> dict:
    try:
        account_service.redeem(user, payload.feature)
        return summary(user)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/screening")
async def screening(payload: ScreeningRequest, user: dict = Depends(current_user)) -> dict:
    if not account_service.consume(user, "screening"):
        raise HTTPException(status_code=429, detail="今日量化选股额度已用完，可使用积分兑换额外次数")
    content = AdminContentService()
    cfg = content.get_agent_settings()
    route = content.get_agent_task_prompt("screening")
    try:
        if not cfg.enabled or not cfg.endpoint or not route or not route.enabled:
            raise RuntimeError("智能体未配置量化选股任务")
        client = OpenClawAgentClient(cfg.endpoint, api_key=cfg.api_key or None, timeout_seconds=cfg.timeout_seconds)
        data = await client.run_task(
            route.task_name or cfg.stock_screening_task,
            input_payload={"filters": payload.model_dump(), "market": "A股", "member_level": user["member_status"]},
            tools=route.tools,
            instructions=[route.prompt, "只返回严格 JSON。候选仅作研究线索，必须包含风险提示。"],
            output_schema={"summary": "string", "candidates": [{"code": "string", "name": "string", "reason": "string", "risks": ["string"]}], "risk_notes": ["string"], "sources": [{"title": "string", "url": "string"}]},
        )
        candidates = data.get("candidates") if isinstance(data, dict) else None
        if not isinstance(candidates, list):
            raise RuntimeError("智能体未返回有效候选结果")
        return {"status": "completed", "result": {"summary": str(data.get("summary") or ""), "candidates": candidates[:10], "risk_notes": data.get("risk_notes") or []}, "entitlements": account_service.entitlements(account_service.get_user(user["id"]))}
    except Exception as exc:
        account_service.refund(user["id"], "screening")
        raise HTTPException(status_code=502, detail=str(exc) or "量化选股生成失败") from exc

from uuid import uuid4

from app.agents.openclaw_client import OpenClawAgentClient
from app.compliance.guard import DISCLAIMER, review_text, soften_compliance_risk
from app.core.config import settings
from app.models.schemas import QuestionRequest, QuestionResponse


class QuestionService:
    async def answer(self, request: QuestionRequest) -> QuestionResponse:
        daily_limit = 10 if request.is_paid_user else 1
        answer = await self._answer_with_agent(request)
        if not answer:
            answer = self._fallback_answer()
        status, hits = review_text([request.question, answer])
        if hits:
            answer = soften_compliance_risk(answer)
        return QuestionResponse(
            answer_id=str(uuid4()),
            status="completed",
            answer=answer,
            remaining_today=daily_limit - 1,
            disclaimer=DISCLAIMER,
            compliance_status=status,
        )

    async def _answer_with_agent(self, request: QuestionRequest) -> str | None:
        if settings.analysis_provider.lower() != "openclaw" or not settings.openclaw_endpoint:
            return None
        client = OpenClawAgentClient(
            settings.openclaw_endpoint,
            api_key=settings.openclaw_api_key,
            timeout_seconds=settings.openclaw_timeout_seconds,
        )
        output_schema = {
            "answer": "string",
            "key_points": ["string"],
            "risk_notes": ["string"],
            "sources": [{"title": "string", "url": "string|null"}],
        }
        try:
            data = await client.run_task(
                settings.openclaw_question_task,
                input_payload={
                    "question": request.question,
                    "is_paid_user": request.is_paid_user,
                    "scope": "financial_market_question",
                },
                output_schema=output_schema,
                tools=[
                    "multi-search-engine",
                    "news-search",
                    "announcement-search",
                    "market-data",
                ],
            )
        except Exception:
            return None
        answer = data.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            return None
        key_points = data.get("key_points") or []
        risk_notes = data.get("risk_notes") or []
        parts = [answer.strip()]
        if key_points:
            parts.append("要点：" + "；".join(str(item) for item in key_points[:4]))
        if risk_notes:
            parts.append("风险提示：" + "；".join(str(item) for item in risk_notes[:3]))
        return "\n".join(parts)

    def _fallback_answer(self) -> str:
        answer = (
            "这个问题会由财经 AI Agent 结合行情、公告、新闻、搜索、舆情和行业数据综合回答。"
            "当前为接口骨架示例：正式环境将调用 OpenClaw / OpenAI Agent / MCP 工具链，"
            "并对回答做合规审查，避免给出确定性交易指令或收益承诺。"
        )
        return answer

from uuid import uuid4

from app.agents.unified_client import create_agent_client
from app.compliance.guard import DISCLAIMER, review_text, soften_compliance_risk
from app.services.admin_content_service import AdminContentService
from app.models.schemas import QuestionRequest, QuestionResponse


class QuestionService:
    async def answer(self, request: QuestionRequest, user: dict) -> QuestionResponse:
        answer = await self._answer_with_agent(request, user)
        if not answer:
            raise RuntimeError("智能体未返回有效财经问答，请稍后重试")
        status, hits = review_text([request.question, answer])
        if hits:
            answer = soften_compliance_risk(answer)
        return QuestionResponse(
            answer_id=str(uuid4()),
            status="completed",
            answer=answer,
            remaining_today=0,
            disclaimer=DISCLAIMER,
            compliance_status=status,
        )

    async def _answer_with_agent(self, request: QuestionRequest, user: dict) -> str | None:
        content = AdminContentService()
        cfg = content.get_agent_settings()
        route = content.get_agent_task_prompt("question")
        if not cfg.enabled or (cfg.provider not in {"mock", "hermes_local"} and not cfg.endpoint) or not route or not route.enabled:
            return None
        client = create_agent_client(cfg, timeout_seconds=cfg.timeout_seconds)
        output_schema = {
            "answer": "string",
            "key_points": ["string"],
            "risk_notes": ["string"],
            "sources": [{"title": "string", "url": "string|null"}],
        }
        try:
            data = await client.run_task(
                route.task_name or cfg.question_answer_task,
                input_payload={
                    "question": request.question,
                    "scope": "financial_market_question",
                    "member_level": user["member_status"],
                },
                output_schema=output_schema,
                tools=route.tools,
                instructions=[route.prompt, "只返回符合 output_schema 的严格 JSON。"],
            )
        except Exception:
            return None
        answer = data.get("answer") or data.get("summary") or data.get("content")
        if not isinstance(answer, str) or not answer.strip():
            sections = data.get("sections") or data.get("blocks") or []
            if isinstance(sections, list):
                for section in sections:
                    if isinstance(section, dict):
                        candidate = section.get("body") or section.get("content") or section.get("summary")
                    else:
                        candidate = section
                    if isinstance(candidate, str) and candidate.strip():
                        answer = candidate
                        break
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

from app.models.schemas import IntelligenceBrief, MarketSnapshot, ReportRequest, ReportSection
from app.agents.openclaw_client import OpenClawAgentClient
from app.core.config import settings


class OpenClawProvider:
    def __init__(
        self,
        endpoint: str | None,
        api_key: str | None = None,
        timeout_seconds: float = 90,
    ) -> None:
        self.client = OpenClawAgentClient(endpoint, api_key=api_key, timeout_seconds=timeout_seconds)

    async def generate_sections(
        self,
        request: ReportRequest,
        market_snapshot: MarketSnapshot,
        intelligence: IntelligenceBrief,
    ) -> tuple[str, list[ReportSection], list[str], str | None]:
        input_payload = {
            "request": request.model_dump(),
            "market_snapshot": market_snapshot.model_dump(),
            "intelligence": intelligence.model_dump(),
        }
        output_schema = {
            "summary": "string",
            "sections": [{"title": "string", "body": "string"}],
            "risk_factors": ["string"],
            "personalized_analysis": "string|null",
        }
        data = await self.client.run_task(
            settings.openclaw_report_task,
            input_payload=input_payload,
            output_schema=output_schema,
            tools=[
                "multi-search-engine",
                "market-data",
                "announcement-search",
                "news-search",
                "sentiment-search",
            ],
        )

        sections = [ReportSection(**item) for item in data.get("sections", [])]
        return (
            data.get("summary", ""),
            sections,
            data.get("risk_factors", []),
            data.get("personalized_analysis"),
        )

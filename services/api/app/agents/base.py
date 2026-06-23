from typing import Protocol

from app.models.schemas import IntelligenceBrief, MarketSnapshot, ReportRequest, ReportSection


class AnalysisProvider(Protocol):
    async def generate_sections(
        self,
        request: ReportRequest,
        market_snapshot: MarketSnapshot,
        intelligence: IntelligenceBrief,
    ) -> tuple[str, list[ReportSection], list[str], str | None]:
        """Return summary, report sections, risk factors, and optional personalized analysis."""

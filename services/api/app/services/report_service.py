from uuid import uuid4

from app.agents.factory import get_analysis_provider
from app.agents.mock_provider import MockAnalysisProvider
from app.compliance.guard import DISCLAIMER, review_text, soften_compliance_risk
from app.data_sources.mock_market_data import MockMarketDataSource
from app.intelligence.collector import IntelligenceCollector
from app.models.schemas import ReportRequest, ReportResponse


class ReportService:
    def __init__(self) -> None:
        self.market_data = MockMarketDataSource()
        self.intelligence_collector = IntelligenceCollector()
        self.analysis_provider = get_analysis_provider()

    async def create_report(self, request: ReportRequest) -> ReportResponse:
        stock_code = request.stock_code.strip().upper()
        snapshot = await self.market_data.get_snapshot(stock_code, request.market)
        intelligence = await self.intelligence_collector.collect(snapshot)
        try:
            summary, sections, risks, personalized = await self.analysis_provider.generate_sections(request, snapshot, intelligence)
        except Exception:
            summary, sections, risks, personalized = await MockAnalysisProvider().generate_sections(
                request,
                snapshot,
                intelligence,
            )

        intelligence_groups = [
            intelligence.company_updates,
            intelligence.announcements,
            intelligence.news,
            intelligence.patents,
            intelligence.public_opinion,
            intelligence.search_results,
        ]
        intelligence_text = [item.summary for group in intelligence_groups for item in group]
        text_parts = [summary, *(section.body for section in sections), *(risks or []), personalized or "", *intelligence_text]
        compliance_status, hits = review_text(text_parts)
        if hits:
            summary = soften_compliance_risk(summary)
            sections = [section.model_copy(update={"body": soften_compliance_risk(section.body)}) for section in sections]
            personalized = soften_compliance_risk(personalized) if personalized else None

        return ReportResponse(
            report_id=str(uuid4()),
            status="completed",
            stock=snapshot,
            summary=summary,
            sections=sections,
            intelligence=intelligence,
            personalized_analysis=personalized,
            risk_factors=risks,
            disclaimer=DISCLAIMER,
            compliance_status=compliance_status,
        )

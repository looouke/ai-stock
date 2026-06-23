from statistics import mean

from app.models.schemas import IntelligenceBrief, IntelligenceItem, MarketSnapshot
from app.intelligence.mock_sources import (
    MockAnnouncementSource,
    MockCompanyUpdateSource,
    MockNewsSource,
    MockPatentSource,
    MockPublicOpinionSource,
    MockSearchSource,
)


class IntelligenceCollector:
    def __init__(self) -> None:
        self.sources = [
            MockCompanyUpdateSource(),
            MockAnnouncementSource(),
            MockNewsSource(),
            MockPatentSource(),
            MockPublicOpinionSource(),
            MockSearchSource(),
        ]

    async def collect(self, snapshot: MarketSnapshot) -> IntelligenceBrief:
        items_by_category: dict[str, list[IntelligenceItem]] = {
            "company_updates": [],
            "announcements": [],
            "news": [],
            "patents": [],
            "public_opinion": [],
            "search_results": [],
        }
        for source in self.sources:
            items_by_category[source.category].extend(await source.collect(snapshot))

        all_items = [item for items in items_by_category.values() for item in items]
        sentiment_score = mean([item.sentiment_score for item in all_items]) if all_items else 0
        if sentiment_score > 0.18:
            sentiment_label = "positive"
        elif sentiment_score < -0.18:
            sentiment_label = "negative"
        else:
            sentiment_label = "neutral"

        return IntelligenceBrief(
            **items_by_category,
            sentiment_label=sentiment_label,
            sentiment_score=round(sentiment_score, 3),
            source_count=len(all_items),
        )

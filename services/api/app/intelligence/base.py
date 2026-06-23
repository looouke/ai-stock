from typing import Protocol

from app.models.schemas import IntelligenceItem, MarketSnapshot


class IntelligenceSource(Protocol):
    name: str
    category: str

    async def collect(self, snapshot: MarketSnapshot) -> list[IntelligenceItem]:
        ...

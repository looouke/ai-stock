from typing import Protocol

from app.models.schemas import MarketSnapshot


class MarketDataSource(Protocol):
    async def get_snapshot(self, stock_code: str, market: str = "CN") -> MarketSnapshot:
        ...

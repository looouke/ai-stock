from fastapi import APIRouter

from app.data_sources.mock_market_data import MockMarketDataSource
from app.intelligence.collector import IntelligenceCollector
from app.models.schemas import IntelligenceBrief

router = APIRouter()


@router.get("/{stock_code}", response_model=IntelligenceBrief)
async def get_intelligence(stock_code: str, market: str = "CN") -> IntelligenceBrief:
    snapshot = await MockMarketDataSource().get_snapshot(stock_code.upper(), market)
    return await IntelligenceCollector().collect(snapshot)

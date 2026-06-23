from fastapi import APIRouter

from app.models.schemas import MarketSnapshot
from app.data_sources.mock_market_data import MockMarketDataSource

router = APIRouter()


@router.get("/search")
async def search(q: str) -> list[dict[str, str]]:
    samples = [
        {"code": "600519", "name": "贵州茅台", "market": "CN"},
        {"code": "000001", "name": "平安银行", "market": "CN"},
        {"code": "300750", "name": "宁德时代", "market": "CN"},
    ]
    query = q.strip().lower()
    return [item for item in samples if query in item["code"].lower() or query in item["name"].lower()]


@router.get("/{stock_code}/snapshot", response_model=MarketSnapshot)
async def snapshot(stock_code: str, market: str = "CN") -> MarketSnapshot:
    return await MockMarketDataSource().get_snapshot(stock_code.upper(), market)

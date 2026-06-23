from app.models.schemas import MarketSnapshot


class MockMarketDataSource:
    async def get_snapshot(self, stock_code: str, market: str = "CN") -> MarketSnapshot:
        demo = {
            "600519": ("贵州茅台", 1688.0, -1.24, "82.4 亿", 24.6),
            "000001": ("平安银行", 10.86, 0.74, "18.6 亿", 5.2),
            "300750": ("宁德时代", 214.3, 2.18, "96.1 亿", 28.8),
        }
        name, price, change, turnover, pe = demo.get(stock_code, ("示例股票", 18.42, -0.36, "3.2 亿", 18.1))
        return MarketSnapshot(
            stock_code=stock_code,
            stock_name=name,
            last_price=price,
            change_percent=change,
            turnover=turnover,
            pe_ttm=pe,
        )

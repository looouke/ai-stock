from app.models.schemas import IntelligenceItem, MarketSnapshot


class TavilySearchSource:
    name = "tavily-search"
    category = "search_results"

    def __init__(self, api_key: str | None) -> None:
        self.api_key = api_key

    async def collect(self, snapshot: MarketSnapshot) -> list[IntelligenceItem]:
        if not self.api_key:
            return []
        raise NotImplementedError("Connect Tavily search API here and map results to IntelligenceItem.")


class BaiduSearchSource:
    name = "baidu-search"
    category = "search_results"

    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key

    async def collect(self, snapshot: MarketSnapshot) -> list[IntelligenceItem]:
        if not self.api_key:
            return []
        raise NotImplementedError("Connect Baidu search API here and map results to IntelligenceItem.")

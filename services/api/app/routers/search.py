from fastapi import APIRouter, Query

from app.models.schemas import SearchLinksResponse
from app.services.openclaw_search_service import OpenClawSearchService

router = APIRouter()
service = OpenClawSearchService()


@router.get("/links", response_model=SearchLinksResponse)
async def build_search_links(
    q: str = Query(..., min_length=1, max_length=500),
    engines: str = Query("baidu,sogou,toutiao,wechat,bing-cn"),
    site: str | None = None,
    exact: str | None = None,
    filetype: str | None = None,
) -> SearchLinksResponse:
    return service.build_links(q, engines=engines, site=site, exact=exact, filetype=filetype)


@router.get("/calendar", response_model=SearchLinksResponse)
async def build_calendar_search_links(
    date: str = Query(..., description="Event date in YYYY-MM-DD"),
    engines: str = Query("baidu,sogou,toutiao,wechat,bing-cn"),
) -> SearchLinksResponse:
    query = f"{date} A股 财经新闻 宏观政策 交易所公告 股市 收盘分析"
    return service.build_links(query, engines=engines)


@router.get("/market", response_model=SearchLinksResponse)
async def build_market_search_links(
    keyword: str = Query("A股 大盘 沪深 创业板 收盘分析"),
    engines: str = Query("baidu,sogou,toutiao,wechat,bing-cn"),
) -> SearchLinksResponse:
    return service.build_links(keyword, engines=engines)


@router.get("/stock", response_model=SearchLinksResponse)
async def build_stock_search_links(
    stock: str = Query(..., min_length=1, max_length=80),
    engines: str = Query("baidu,sogou,toutiao,wechat,jisilu,bing-cn"),
) -> SearchLinksResponse:
    query = f"{stock} 公告 新闻 股吧 研报 专利 业绩 分红"
    return service.build_links(query, engines=engines)


@router.get("/question", response_model=SearchLinksResponse)
async def build_question_search_links(
    q: str = Query(..., min_length=1, max_length=500),
    engines: str = Query("baidu,sogou,wechat,bing-cn"),
) -> SearchLinksResponse:
    return service.build_links(q, engines=engines)

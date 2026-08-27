from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.requests import Request

from app.routers import admin, auth, calendar, intelligence, membership, questions, quota, reports, search, stock_analysis, stocks, subscriptions, market
from app.services.calendar_scheduler import CalendarScheduler
from app.services.market_scheduler import MarketScheduler
from app.services.market_guess_service import MarketGuessScheduler, market_guess_service
from app.services import stock_analysis_service as stock_service_module
from app.services.stock_analysis_service import StockAnalysisService
from app.core.request_context import session_token

app = FastAPI(title="AI Stock Analysis API", version="0.1.0")
calendar_scheduler = CalendarScheduler(calendar.service)
market_scheduler = MarketScheduler(admin.market_service)
market_guess_scheduler = MarketGuessScheduler(market_guess_service)


@app.middleware("http")
async def capture_session_cookie(request: Request, call_next):
    token = session_token.set(request.cookies.get("stock_session"))
    try:
        return await call_next(request)
    finally:
        session_token.reset(token)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:3000",
        "http://localhost:3000",
        "http://127.0.0.1:4173",
        "http://localhost:4173",
        "http://127.0.0.1:4400",
        "http://localhost:4400",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(stocks.router, prefix="/api/stocks", tags=["stocks"])
app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(membership.router, prefix="/api/membership", tags=["membership"])
app.include_router(stock_analysis.router, prefix="/api/stock-analysis", tags=["stock-analysis"])
app.include_router(calendar.router, prefix="/api/calendar", tags=["calendar"])
app.include_router(admin.router, prefix="/api/admin", tags=["admin"])
app.include_router(search.router, prefix="/api/search", tags=["search"])
app.include_router(intelligence.router, prefix="/api/intelligence", tags=["intelligence"])
app.include_router(quota.router, prefix="/api/quota", tags=["quota"])
app.include_router(reports.router, prefix="/api/reports", tags=["reports"])
app.include_router(questions.router, prefix="/api/questions", tags=["questions"])
app.include_router(subscriptions.router, prefix="/api/subscriptions", tags=["subscriptions"])
app.include_router(market.router, prefix="/api/market", tags=["market"])


@app.on_event("startup")
async def startup_calendar_scheduler() -> None:
    calendar_scheduler.start()
    market_scheduler.start()
    market_guess_scheduler.start()
    stock_service_module.stock_analysis_service = StockAnalysisService(admin.content_service)
    stock_service_module.stock_analysis_service.start()


@app.on_event("shutdown")
async def shutdown_calendar_scheduler() -> None:
    await calendar_scheduler.stop()
    await market_scheduler.stop()
    await market_guess_scheduler.stop()
    if stock_service_module.stock_analysis_service:
        await stock_service_module.stock_analysis_service.stop()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}

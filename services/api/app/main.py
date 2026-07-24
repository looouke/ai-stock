from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routers import admin, calendar, intelligence, questions, quota, reports, search, stocks, subscriptions, market
from app.services.calendar_scheduler import CalendarScheduler
from app.services.market_scheduler import MarketScheduler

app = FastAPI(title="AI Stock Analysis API", version="0.1.0")
calendar_scheduler = CalendarScheduler(calendar.service)
market_scheduler = MarketScheduler(admin.market_service)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(stocks.router, prefix="/api/stocks", tags=["stocks"])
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


@app.on_event("shutdown")
async def shutdown_calendar_scheduler() -> None:
    await calendar_scheduler.stop()
    await market_scheduler.stop()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}

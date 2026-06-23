from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.routers import admin, calendar, intelligence, questions, quota, reports, search, stocks, subscriptions

app = FastAPI(title="AI Stock Analysis API", version="0.1.0")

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


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}

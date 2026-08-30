import os
from dataclasses import dataclass
from pathlib import Path


def load_local_env() -> None:
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_local_env()


@dataclass(frozen=True)
class Settings:
    analysis_provider: str = os.getenv("ANALYSIS_PROVIDER", "mock")
    openclaw_endpoint: str | None = os.getenv("OPENCLAW_ENDPOINT")
    openclaw_api_key: str | None = os.getenv("OPENCLAW_API_KEY")
    openclaw_timeout_seconds: float = float(os.getenv("OPENCLAW_TIMEOUT_SECONDS", "90"))
    openclaw_report_task: str = os.getenv("OPENCLAW_REPORT_TASK", "stock_report_v3_generate")
    openclaw_question_task: str = os.getenv("OPENCLAW_QUESTION_TASK", "financial_question_answer")
    openclaw_calendar_task: str = os.getenv("OPENCLAW_CALENDAR_TASK", "calendar_news_collect")
    openclaw_calendar_summary_task: str = os.getenv("OPENCLAW_CALENDAR_SUMMARY_TASK", "calendar_summary_generate")
    tavily_api_key: str | None = os.getenv("TAVILY_API_KEY")
    baidu_search_api_key: str | None = os.getenv("BAIDU_SEARCH_API_KEY")
    baidu_search_endpoint: str = os.getenv(
        "BAIDU_SEARCH_ENDPOINT",
        "https://qianfan.baidubce.com/v2/ai_search/chat/completions",
    )
    calendar_news_provider: str = os.getenv("CALENDAR_NEWS_PROVIDER", "mock")
    calendar_scheduler_enabled: bool = os.getenv("CALENDAR_SCHEDULER_ENABLED", "true").lower() not in {"0", "false", "no"}
    calendar_scheduler_morning_time: str = os.getenv("CALENDAR_SCHEDULER_MORNING_TIME", "08:30")
    calendar_scheduler_midday_time: str = os.getenv("CALENDAR_SCHEDULER_MIDDAY_TIME", "12:30")
    calendar_scheduler_evening_time: str = os.getenv("CALENDAR_SCHEDULER_EVENING_TIME", "20:30")
    market_scheduler_enabled: bool = os.getenv("MARKET_SCHEDULER_ENABLED", "true").lower() not in {"0", "false", "no"}
    market_scheduler_morning_time: str = os.getenv("MARKET_SCHEDULER_MORNING_TIME", "09:45")
    market_scheduler_midday_time: str = os.getenv("MARKET_SCHEDULER_MIDDAY_TIME", "13:30")
    market_scheduler_close_time: str = os.getenv("MARKET_SCHEDULER_CLOSE_TIME", "15:20")
    free_daily_limit: int = int(os.getenv("FREE_DAILY_LIMIT", "3"))
    paid_daily_limit: int = int(os.getenv("PAID_DAILY_LIMIT", "10"))
    admin_legacy_token: str | None = os.getenv("ADMIN_LEGACY_TOKEN") or None
    session_cookie_secure: bool = os.getenv("SESSION_COOKIE_SECURE", "false").lower() in {"1", "true", "yes"}


settings = Settings()

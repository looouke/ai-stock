from app.agents.base import AnalysisProvider
from app.agents.mock_provider import MockAnalysisProvider
from app.core.config import settings


def get_analysis_provider() -> AnalysisProvider:
    if settings.analysis_provider.lower() == "openclaw":
        from app.agents.openclaw_provider import OpenClawProvider

        return OpenClawProvider(
            endpoint=settings.openclaw_endpoint,
            api_key=settings.openclaw_api_key,
            timeout_seconds=settings.openclaw_timeout_seconds,
        )
    return MockAnalysisProvider()

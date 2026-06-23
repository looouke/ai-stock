from __future__ import annotations

from datetime import datetime
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from app.agents.openclaw_client import OpenClawAgentClient
from app.core.config import settings
from app.models.schemas import CalendarEvent


SEARCH_OR_LOW_VALUE_DOMAINS = {
    "www.baidu.com",
    "baidu.com",
    "www.google.com",
    "google.com",
    "duckduckgo.com",
    "search.brave.com",
    "www.sogou.com",
    "sogou.com",
    "www.so.com",
    "so.com",
    "so.toutiao.com",
    "www.wolframalpha.com",
    "wolframalpha.com",
    "www.youtube.com",
    "youtube.com",
}


def is_usable_content_url(url: str | None) -> bool:
    if not url:
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = parsed.netloc.lower()
    if host in SEARCH_OR_LOW_VALUE_DOMAINS:
        return False
    if "search" in parsed.path.lower() and host in {"cn.bing.com", "www.bing.com"}:
        return False
    return True


class CalendarEventSource(Protocol):
    async def collect(self, event_date: str, query_template: str, max_results: int) -> list[CalendarEvent]:
        ...


class TavilyCalendarNewsSource:
    def __init__(self, api_key: str | None) -> None:
        self.api_key = api_key

    async def collect(self, event_date: str, query_template: str, max_results: int) -> list[CalendarEvent]:
        if not self.api_key:
            return []

        query = query_template.format(date=event_date)
        payload = {
            "query": query,
            "search_depth": "basic",
            "topic": "general",
            "max_results": max_results,
            "include_answer": False,
            "include_raw_content": False,
        }
        async with httpx.AsyncClient(timeout=12) as client:
            response = await client.post(
                "https://api.tavily.com/search",
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
            response.raise_for_status()
            data = response.json()

        events: list[CalendarEvent] = []
        for index, item in enumerate(data.get("results", [])[:max_results], start=1):
            title = str(item.get("title") or "财经新闻").strip()
            summary = str(item.get("content") or item.get("snippet") or "暂无摘要。").strip()
            source_url = item.get("url")
            if not is_usable_content_url(source_url):
                continue
            published = str(item.get("published_date") or "")
            time_text = self._format_time(published, index)
            events.append(
                CalendarEvent(
                    id=f"tavily-{event_date}-{index}",
                    date=event_date,
                    time=time_text,
                    category="news",
                    title=title,
                    summary=summary[:240],
                    impact="neutral",
                    importance=4 if index <= 3 else 3,
                    source_name="Tavily 新闻搜索",
                    source_url=source_url,
                    tags=["新闻", "搜索", "Tavily"],
                )
            )
        return events

    def _format_time(self, published: str, index: int) -> str:
        if published:
            for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
                try:
                    parsed = datetime.strptime(published[:19], fmt)
                    return parsed.strftime("%H:%M")
                except ValueError:
                    continue
        fallback_hours = ["09:30", "10:30", "11:30", "13:30", "14:30", "15:00", "16:00", "18:00"]
        return fallback_hours[min(index - 1, len(fallback_hours) - 1)]


class BaiduCalendarNewsSource:
    def __init__(self, api_key: str | None, endpoint: str) -> None:
        self.api_key = api_key
        self.endpoint = endpoint

    async def collect(self, event_date: str, query_template: str, max_results: int) -> list[CalendarEvent]:
        if not self.api_key:
            return []

        query = query_template.format(date=event_date)
        payload = {
            "messages": [
                {
                    "role": "user",
                    "content": query,
                }
            ]
        }
        async with httpx.AsyncClient(timeout=16) as client:
            response = await client.post(
                self.endpoint,
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
            response.raise_for_status()
            data = response.json()

        references = data.get("references") or []
        events: list[CalendarEvent] = []
        for index, item in enumerate(references[:max_results], start=1):
            title = str(item.get("title") or "财经新闻").strip()
            summary = str(item.get("content") or "暂无摘要。").strip()
            source_url = item.get("url")
            if not is_usable_content_url(source_url):
                continue
            published = str(item.get("date") or "")
            events.append(
                CalendarEvent(
                    id=f"baidu-{event_date}-{index}",
                    date=event_date,
                    time=self._format_time(published, index),
                    category="news",
                    title=title,
                    summary=summary[:240],
                    impact="neutral",
                    importance=4 if index <= 3 else 3,
                    source_name="百度 AI 搜索",
                    source_url=source_url,
                    tags=["新闻", "搜索", "Baidu"],
                )
            )
        return events

    def _format_time(self, published: str, index: int) -> str:
        if published:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
                try:
                    parsed = datetime.strptime(published[:19], fmt)
                    return parsed.strftime("%H:%M")
                except ValueError:
                    continue
        fallback_hours = ["09:40", "10:40", "11:40", "13:40", "14:40", "15:10", "16:10", "18:10"]
        return fallback_hours[min(index - 1, len(fallback_hours) - 1)]


class AgentCalendarNewsSource:
    def __init__(self) -> None:
        self.client = OpenClawAgentClient(
            settings.openclaw_endpoint,
            api_key=settings.openclaw_api_key,
            timeout_seconds=settings.openclaw_timeout_seconds,
        )
        self._task_config_provider = None
        self._agent_settings_provider = None

    def set_task_config_provider(self, provider) -> None:
        self._task_config_provider = provider

    def set_agent_settings_provider(self, provider) -> None:
        self._agent_settings_provider = provider

    async def collect(self, event_date: str, query_template: str, max_results: int) -> list[CalendarEvent]:
        agent_settings = self._agent_settings_provider() if self._agent_settings_provider else None
        endpoint = agent_settings.endpoint if agent_settings and agent_settings.enabled else settings.openclaw_endpoint
        api_key = agent_settings.api_key if agent_settings and agent_settings.enabled else settings.openclaw_api_key
        timeout_seconds = agent_settings.timeout_seconds if agent_settings and agent_settings.enabled else settings.openclaw_timeout_seconds
        if not endpoint:
            return []

        query = query_template.format(date=event_date)
        task_config = self._task_config_provider("calendar_collect") if self._task_config_provider else None
        task_name = (
            task_config.task_name
            if task_config and task_config.enabled
            else agent_settings.calendar_collect_task
            if agent_settings and agent_settings.enabled
            else settings.openclaw_calendar_task
        )
        tools = task_config.tools if task_config and task_config.enabled else [
            "web-search",
            "news-search",
            "announcement-search",
            "exchange-search",
            "calendar-search",
        ]
        prompt = task_config.prompt if task_config and task_config.enabled else ""
        instructions = [
            prompt,
            "Return only public, verifiable finance and stock-market information.",
            "Prefer original news pages, official announcements, exchange notices, and regulator releases.",
            "Do not return search engine result pages as source_url.",
            "Each item must include title, summary, source_name, source_url, time, category, importance, and tags.",
        ]
        client = OpenClawAgentClient(
            endpoint,
            api_key=api_key or None,
            timeout_seconds=timeout_seconds,
        )
        data = await client.run_task(
            task_name,
            input_payload={
                "date": event_date,
                "query": query,
                "market": "CN-A",
                "max_results": max_results,
                "requirements": [item for item in instructions if item],
            },
            output_schema={
                "items": [
                    {
                        "title": "string",
                        "summary": "string",
                        "source_name": "string",
                        "source_url": "string",
                        "time": "HH:MM",
                        "category": "macro|market|company|industry|policy|news",
                        "impact": "positive|neutral|negative",
                        "importance": "integer 1-5",
                        "tags": ["string"],
                    }
                ]
            },
            tools=tools,
            instructions=[item for item in instructions if item],
        )

        raw_items = data.get("items") or data.get("events") or []
        events: list[CalendarEvent] = []
        for index, item in enumerate(raw_items[:max_results], start=1):
            if not isinstance(item, dict):
                continue
            source_url = item.get("source_url") or item.get("url")
            if not is_usable_content_url(source_url):
                continue
            original_source = str(item.get("source_name") or item.get("source") or "").strip()
            tags = item.get("tags")
            if original_source:
                tags = [*(tags if isinstance(tags, list) else []), original_source]
            events.append(
                CalendarEvent(
                    id=f"agent-{event_date}-{index}",
                    date=event_date,
                    time=self._safe_time(item.get("time"), index),
                    category=str(item.get("category") or "news"),
                    title=str(item.get("title") or "财经新闻").strip(),
                    summary=str(item.get("summary") or "暂无摘要。").strip()[:240],
                    impact=str(item.get("impact") or "neutral"),
                    importance=self._safe_importance(item.get("importance"), index),
                    source_name="PicoClaw 智能体",
                    source_url=str(source_url),
                    tags=self._safe_tags(tags),
                )
            )
        return events

    def _safe_time(self, value: object, index: int) -> str:
        text = str(value or "").strip()
        if len(text) == 5 and text[2] == ":":
            return text
        fallback_hours = ["09:50", "10:50", "11:50", "13:50", "14:50", "15:20", "16:20", "18:20"]
        return fallback_hours[min(index - 1, len(fallback_hours) - 1)]

    def _safe_importance(self, value: object, index: int) -> int:
        try:
            importance = int(value)
        except (TypeError, ValueError):
            importance = 4 if index <= 3 else 3
        return min(5, max(1, importance))

    def _safe_tags(self, value: object) -> list[str]:
        if isinstance(value, list):
            return [str(item) for item in value[:6] if str(item).strip()]
        return ["新闻", "Agent"]

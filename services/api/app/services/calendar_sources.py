from __future__ import annotations

from datetime import datetime
import hashlib
from html import unescape
from html.parser import HTMLParser
import re
from types import SimpleNamespace
from typing import Protocol
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from app.agents.unified_client import create_agent_client, provider_label
from app.core.config import settings
from app.models.schemas import CalendarEvent, FixedPageSource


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


class _SimpleHTMLExtractor(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.title_parts: list[str] = []
        self.description = ""
        self.links: list[str] = []
        self.paragraphs: list[str] = []
        self._active_tag = ""
        self._buffer: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_map = {key.lower(): value or "" for key, value in attrs}
        if tag in {"script", "style", "noscript"}:
            self._skip_depth += 1
            return
        if tag == "meta":
            name = (attrs_map.get("name") or attrs_map.get("property") or "").lower()
            if name in {"description", "og:description"} and attrs_map.get("content"):
                self.description = attrs_map["content"].strip()
        if tag == "a" and attrs_map.get("href"):
            self.links.append(urljoin(self.base_url, attrs_map["href"].strip()))
        if tag in {"title", "p", "h1"}:
            self._active_tag = tag
            self._buffer = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._skip_depth:
            self._skip_depth -= 1
            return
        if tag != self._active_tag:
            return
        text = " ".join("".join(self._buffer).split())
        self._active_tag = ""
        self._buffer = []
        if not text:
            return
        if tag == "title":
            self.title_parts.append(text)
        elif tag == "h1":
            self.title_parts.insert(0, text)
        elif tag == "p" and len(text) >= 18:
            self.paragraphs.append(text)

    def handle_data(self, data: str) -> None:
        if self._skip_depth or not self._active_tag:
            return
        self._buffer.append(data)


class FixedPageCalendarNewsSource:
    def __init__(self, sources: list[FixedPageSource]) -> None:
        self.sources = [source for source in sources if source.enabled and is_usable_content_url(source.url)]

    async def collect(self, event_date: str, query_template: str, max_results: int) -> list[CalendarEvent]:
        if not self.sources:
            return []
        events: list[CalendarEvent] = []
        async with httpx.AsyncClient(timeout=12, follow_redirects=True) as client:
            for source in self.sources:
                remaining = max(0, source.max_items - len([item for item in events if item.source_name == source.name]))
                if remaining <= 0:
                    continue
                try:
                    if source.page_type == "article":
                        event = await self._collect_article(client, event_date, source, source.url, len(events) + 1)
                        if event:
                            events.append(event)
                    else:
                        events.extend(await self._collect_list_page(client, event_date, source, len(events) + 1))
                except Exception:
                    continue
                if len(events) >= max_results + sum(item.max_items for item in self.sources):
                    break
        return events

    async def _collect_list_page(
        self,
        client: httpx.AsyncClient,
        event_date: str,
        source: FixedPageSource,
        start_index: int,
    ) -> list[CalendarEvent]:
        html = await self._fetch_html(client, source.url)
        if not html:
            return []
        extractor = self._parse_html(html, source.url)
        urls = self._same_site_article_links(source.url, extractor.links, source.max_items)
        events: list[CalendarEvent] = []
        for offset, url in enumerate(urls, start=0):
            event = await self._collect_article(client, event_date, source, url, start_index + offset)
            if event:
                events.append(event)
        if not events:
            fallback = self._event_from_page(event_date, source, source.url, extractor, start_index)
            if fallback:
                events.append(fallback)
        return events[: source.max_items]

    async def _collect_article(
        self,
        client: httpx.AsyncClient,
        event_date: str,
        source: FixedPageSource,
        url: str,
        index: int,
    ) -> CalendarEvent | None:
        html = await self._fetch_html(client, url)
        if not html:
            return None
        extractor = self._parse_html(html, url)
        return self._event_from_page(event_date, source, url, extractor, index)

    async def _fetch_html(self, client: httpx.AsyncClient, url: str) -> str:
        response = await client.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; ZhiyanFinanceBot/0.1; +https://local.example)",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )
        response.raise_for_status()
        content_type = response.headers.get("content-type", "").lower()
        if "text/html" not in content_type and "application/xhtml" not in content_type and content_type:
            return ""
        return response.text

    def _parse_html(self, html: str, url: str) -> _SimpleHTMLExtractor:
        extractor = _SimpleHTMLExtractor(url)
        extractor.feed(html)
        return extractor

    def _same_site_article_links(self, base_url: str, links: list[str], max_items: int) -> list[str]:
        base_host = urlsplit(base_url).netloc.lower()
        seen: set[str] = set()
        usable: list[str] = []
        for link in links:
            normalized = self._normalize_url(link)
            parsed = urlsplit(normalized)
            if parsed.netloc.lower() != base_host:
                continue
            if normalized in seen or not is_usable_content_url(normalized):
                continue
            if self._looks_like_non_article_url(normalized):
                continue
            seen.add(normalized)
            usable.append(normalized)
            if len(usable) >= max_items:
                break
        return usable

    def _event_from_page(
        self,
        event_date: str,
        source: FixedPageSource,
        url: str,
        extractor: _SimpleHTMLExtractor,
        index: int,
    ) -> CalendarEvent | None:
        title = self._clean_text((extractor.title_parts[0] if extractor.title_parts else "") or source.name)
        summary = self._summary_text(extractor)
        if not title and not summary:
            return None
        item_id = f"fixed-{event_date}-{source.id}-{index}"
        return CalendarEvent(
            id=item_id,
            date=event_date,
            time=self._fallback_time(index),
            category="news",
            title=title[:120] or source.name,
            summary=(summary or f"来源页面：{source.name}，待管理员核验正文。")[:260],
            impact="neutral",
            importance=4 if source.source_quality == "official" else 3,
            confidence="medium" if summary else "low",
            source_count=1,
            source_quality=source.source_quality,
            source_name=source.name,
            source_url=self._normalize_url(url),
            tags=["指定网页", "固定来源", "列表页" if source.page_type == "list" else "单篇页"],
        )

    def _summary_text(self, extractor: _SimpleHTMLExtractor) -> str:
        description = self._clean_text(extractor.description)
        paragraphs = [self._clean_text(item) for item in extractor.paragraphs if self._clean_text(item)]
        text = description or " ".join(paragraphs[:3])
        return text[:360]

    def _clean_text(self, value: str) -> str:
        text = unescape(value or "")
        text = re.sub(r"\s+", " ", text).strip()
        for separator in ["_新浪财经", "- 东方财富网", "_证券时报网", "- 中国证券网"]:
            text = text.replace(separator, "")
        return text

    def _normalize_url(self, value: str) -> str:
        parsed = urlsplit(value.strip())
        path = parsed.path.rstrip("/") or parsed.path
        return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, parsed.query, ""))

    def _looks_like_non_article_url(self, url: str) -> bool:
        parsed = urlsplit(url)
        path = parsed.path.lower()
        if path in {"", "/"}:
            return True
        blocked_ext = (".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".zip", ".rar", ".mp4", ".mp3")
        if path.endswith(blocked_ext):
            return True
        blocked_words = ("login", "register", "video", "photo", "about", "contact", "feedback")
        return any(word in path for word in blocked_words)

    def _fallback_time(self, index: int) -> str:
        fallback_hours = ["09:20", "10:20", "11:20", "13:20", "14:20", "15:20", "16:20", "18:20"]
        return fallback_hours[min(index - 1, len(fallback_hours) - 1)]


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
        self._task_config_provider = None
        self._agent_settings_provider = None
        self.last_diagnostic: dict[str, object] = {}

    def set_task_config_provider(self, provider) -> None:
        self._task_config_provider = provider

    def set_agent_settings_provider(self, provider) -> None:
        self._agent_settings_provider = provider

    async def collect(self, event_date: str, query_template: str, max_results: int) -> list[CalendarEvent]:
        self.last_diagnostic = {}
        agent_settings = self._agent_settings_provider() if self._agent_settings_provider else None
        agent_settings = agent_settings if agent_settings and agent_settings.enabled else SimpleNamespace(
            enabled=bool(settings.openclaw_endpoint), provider="http_task", protocol="json_http",
            endpoint=settings.openclaw_endpoint or "", api_key=settings.openclaw_api_key or "",
            command="", model="", timeout_seconds=settings.openclaw_timeout_seconds,
        )
        if not agent_settings.enabled or (agent_settings.provider not in {"mock", "hermes_local"} and not agent_settings.endpoint):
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
        client = create_agent_client(agent_settings, timeout_seconds=agent_settings.timeout_seconds)
        data = await client.run_task(
            task_name,
            input_payload={
                "date": event_date,
                "query": query,
                "market": "CN-A",
                "max_results": max_results,
                "allow_local_search_fallback": False,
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
        self.last_diagnostic = {
            "agent_status": str(data.get("agent_status") or data.get("_agent_meta", {}).get("agent_status") or "success"),
            "raw_output_length": int(data.get("raw_output_length") or 0),
            "recovery_mode": str(data.get("recovery_mode") or "strict_json"),
        }

        raw_items = data.get("items") or data.get("events") or []
        events: list[CalendarEvent] = []
        for index, item in enumerate(raw_items[:max_results], start=1):
            if not isinstance(item, dict):
                continue
            raw_source_url = item.get("source_url") or item.get("url")
            source_url = str(raw_source_url) if is_usable_content_url(raw_source_url) else None
            title = str(item.get("title") or "").strip()
            summary = str(item.get("summary") or item.get("content") or "").strip()
            if len(title) < 2 or len(summary) < 8:
                continue
            original_source = str(item.get("source_name") or item.get("source") or "").strip()
            tags = item.get("tags")
            if original_source:
                tags = [*(tags if isinstance(tags, list) else []), original_source]
            if not source_url:
                tags = [*(tags if isinstance(tags, list) else []), "来源待核验"]
            stable_key = str(source_url or title).strip().lower()
            stable_id = hashlib.sha256(stable_key.encode("utf-8")).hexdigest()[:16]
            events.append(
                CalendarEvent(
                    id=f"agent-{event_date}-{stable_id}",
                    date=event_date,
                    time=self._safe_time(item.get("time"), index),
                    category=str(item.get("category") or "news"),
                    title=title[:120],
                    summary=summary[:240],
                    impact=str(item.get("impact") or "neutral"),
                    importance=self._safe_importance(item.get("importance"), index),
                    source_name=f"智能体来源 ({provider_label(agent_settings.provider)})",
                    source_url=source_url,
                    collection_channel="agent",
                    evidence_source_name=original_source or None,
                    source_quality="aggregated" if source_url else "unverified",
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

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
import time
import uuid
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit

from app.agents.unified_client import create_agent_client
from app.core.config import settings
from app.models.schemas import (
    AdminCalendarActionResponse,
    AdminCalendarBulkAction,
    AdminCalendarCollectionSettings,
    AdminCalendarNewsItem,
    AdminCalendarNewsResponse,
    AdminCalendarNewsUpdate,
    CalendarEvent,
    CalendarEventsResponse,
    CalendarRangeItem,
    CalendarRangeResponse,
    CalendarSummary,
)
from app.services.calendar_sources import (
    AgentCalendarNewsSource,
    BaiduCalendarNewsSource,
    FixedPageCalendarNewsSource,
    TavilyCalendarNewsSource,
)
from app.services.calendar_sources import is_usable_content_url


@dataclass(frozen=True)
class CalendarDayBundle:
    summary: CalendarSummary
    events: list[CalendarEvent]


class CalendarService:
    _AGENT_SOURCE_LABEL = "智能体来源"
    _AGENT_INTERNAL_SOURCES = {
        "agent",
        "agent 智能体补充",
        "agent 输出池",
        "baidu-search",
        "duckduckgo-search",
        "news-search",
        "web-search",
        "calendar-search",
        "announcement-search",
        "exchange-search",
        "picoclaw",
        "picoclaw api bridge",
        "picoclaw-api-bridge",
        "openclaw",
    }
    _SOURCE_QUALITY_RANK = {
        "official": 4,
        "professional": 3,
        "aggregated": 2,
        "unverified": 1,
    }

    def __init__(self) -> None:
        self._bundles = self._build_mock_bundles()
        self._sources = [
            TavilyCalendarNewsSource(settings.tavily_api_key),
            BaiduCalendarNewsSource(settings.baidu_search_api_key, settings.baidu_search_endpoint),
            AgentCalendarNewsSource(),
        ]
        self._review_pool: dict[str, AdminCalendarNewsItem] = {}
        self._published_ids_by_date: dict[str, set[str]] = {}
        self._summaries_by_date: dict[str, CalendarSummary] = {}
        self._collection_settings = AdminCalendarCollectionSettings()
        self._last_collection_diagnostics: list[str] = []
        self._last_collection_run_id: str | None = None
        self._last_collection_channels: list[dict[str, object]] = []
        self._content_service = None
        self._store_path = Path(__file__).resolve().parents[2] / "data" / "calendar_review_store.json"
        self._load_store()

    def set_content_service(self, content_service) -> None:
        self._content_service = content_service
        agent_source = self._sources[2]
        if hasattr(agent_source, "set_task_config_provider"):
            agent_source.set_task_config_provider(content_service.get_agent_task_prompt)
        if hasattr(agent_source, "set_agent_settings_provider"):
            agent_source.set_agent_settings_provider(content_service.get_agent_settings)

    def _build_mock_bundles(self) -> dict[str, CalendarDayBundle]:
        return {
            "2026-06-10": CalendarDayBundle(
                summary=CalendarSummary(
                    date="2026-06-10",
                    session="收盘",
                    headline="政策预期与低估值主线延续，市场风险偏好仍偏谨慎。",
                    bullets=[
                        "通胀数据低位运行，权益市场继续交易政策空间。",
                        "交易所公告密集披露，分红与业绩预告关注度上升。",
                        "消费与红利方向相对占优，科技成长修复仍看量能配合。",
                    ],
                ),
                events=[
                    CalendarEvent(
                        id="evt-20260610-1",
                        date="2026-06-10",
                        time="09:15",
                        category="macro",
                        title="通胀数据低位运行，市场讨论政策空间",
                        summary="低通胀环境下，权益市场更关注需求修复节奏和后续政策组合。",
                        impact="neutral",
                        importance=4,
                        source_name="国家统计局",
                        source_url="https://www.stats.gov.cn/",
                        tags=["宏观", "CPI", "政策"],
                    ),
                    CalendarEvent(
                        id="evt-20260610-2",
                        date="2026-06-10",
                        time="11:30",
                        category="market",
                        title="消费板块午前分化，龙头估值消化仍是主线",
                        summary="白马消费与高分红资产表现更稳，短线资金偏向确定性。",
                        impact="neutral",
                        importance=3,
                        source_name="市场监测",
                        source_url=None,
                        tags=["消费", "红利", "风格"],
                    ),
                    CalendarEvent(
                        id="evt-20260610-3",
                        date="2026-06-10",
                        time="15:05",
                        category="market",
                        title="收盘分析：缩量整理，结构性机会仍集中在低估值方向",
                        summary="成交额未明显放大，主题轮动较快，AI 摘要更偏防守与结构性配置。",
                        impact="neutral",
                        importance=4,
                        source_name="AI 市场复盘",
                        source_url=None,
                        tags=["收盘", "大盘", "量能"],
                    ),
                ],
            ),
            "2026-06-11": CalendarDayBundle(
                summary=CalendarSummary(
                    date="2026-06-11",
                    session="收盘",
                    headline="指数震荡偏弱，资金回到红利与央国企，成长修复力度有限。",
                    bullets=[
                        "沪市权重托底但上攻力度有限，量能仍是关键变量。",
                        "交易所公告与产业订单变化成为个股分化的重要催化。",
                        "科技成长有修复，但更依赖业绩线索和风险偏好回暖。",
                    ],
                ),
                events=[
                    CalendarEvent(
                        id="evt-20260611-1",
                        date="2026-06-11",
                        time="09:40",
                        category="market",
                        title="A 股早盘震荡，红利与央国企方向相对抗跌",
                        summary="权重板块托底但上攻力度有限，市场仍在等待成交量放大和政策预期验证。",
                        impact="neutral",
                        importance=4,
                        source_name="市场监测",
                        source_url=None,
                        tags=["大盘", "红利", "央国企"],
                    ),
                    CalendarEvent(
                        id="evt-20260611-2",
                        date="2026-06-11",
                        time="10:30",
                        category="company",
                        title="交易所公告集中更新，业绩预告和分红事项受关注",
                        summary="AI 日历优先提升分红、回购、重大合同与业绩预告类公告权重。",
                        impact="neutral",
                        importance=4,
                        source_name="沪深交易所",
                        source_url="https://www.sse.com.cn/",
                        tags=["公告", "分红", "业绩预告"],
                    ),
                    CalendarEvent(
                        id="evt-20260611-3",
                        date="2026-06-11",
                        time="13:50",
                        category="industry",
                        title="科技成长局部修复，资金更偏好有业绩线索的方向",
                        summary="短线修复集中在景气可验证的细分行业，纯题材修复持续性一般。",
                        impact="positive",
                        importance=3,
                        source_name="AI 行业跟踪",
                        source_url=None,
                        tags=["科技", "成长", "业绩"],
                    ),
                    CalendarEvent(
                        id="evt-20260611-4",
                        date="2026-06-11",
                        time="15:20",
                        category="market",
                        title="收盘复盘：指数偏弱震荡，市场情绪中性偏谨慎",
                        summary="短线策略层面更偏向防守与结构性机会识别，等待量能与政策催化进一步确认。",
                        impact="neutral",
                        importance=4,
                        source_name="AI 市场复盘",
                        source_url=None,
                        tags=["收盘", "情绪", "风险"],
                    ),
                ],
            ),
            "2026-06-12": CalendarDayBundle(
                summary=CalendarSummary(
                    date="2026-06-12",
                    session="收盘",
                    headline="市场继续在政策预期与行业轮动之间寻找平衡，公告与海外变量影响上升。",
                    bullets=[
                        "盘前重点关注宏观数据与海外利率预期。",
                        "盘中科技成长与消费轮动加快，追高性价比下降。",
                        "收盘后需重点整理公司公告、回购分红和订单变化。",
                    ],
                ),
                events=[
                    CalendarEvent(
                        id="evt-20260612-1",
                        date="2026-06-12",
                        time="08:45",
                        category="macro",
                        title="盘前关注宏观数据窗口，市场等待需求修复信号",
                        summary="日历会把盘前宏观数据与政策窗口标注为当日高优先级事件。",
                        impact="neutral",
                        importance=4,
                        source_name="AI 盘前简报",
                        source_url=None,
                        tags=["盘前", "宏观", "数据"],
                    ),
                    CalendarEvent(
                        id="evt-20260612-2",
                        date="2026-06-12",
                        time="11:10",
                        category="industry",
                        title="先进制造与算力链局部活跃，但主题轮动速度加快",
                        summary="若量能不足，资金更偏向低位轮动而非趋势追涨。",
                        impact="neutral",
                        importance=3,
                        source_name="AI 行业跟踪",
                        source_url=None,
                        tags=["制造", "算力", "轮动"],
                    ),
                    CalendarEvent(
                        id="evt-20260612-3",
                        date="2026-06-12",
                        time="15:10",
                        category="market",
                        title="收盘观察：市场等待海外利率信号，成交保持谨慎",
                        summary="AI 摘要将汇率、外资流向和利率预期作为周末前重点观察变量。",
                        impact="neutral",
                        importance=4,
                        source_name="AI 收盘观察",
                        source_url=None,
                        tags=["收盘", "外资", "利率"],
                    ),
                ],
            ),
            "2026-06-17": CalendarDayBundle(
                summary=CalendarSummary(
                    date="2026-06-17",
                    session="盘前",
                    headline="宏观数据与海外利率信号可能成为市场切换风格的关键节点。",
                    bullets=[
                        "宏观数据若超预期，顺周期与消费方向更容易获得修复。",
                        "若海外利率扰动上行，高估值成长仍需控制波动。",
                        "交易所公告与行业订单变化仍是个股层面的主要催化。",
                    ],
                ),
                events=[
                    CalendarEvent(
                        id="evt-20260617-1",
                        date="2026-06-17",
                        time="08:50",
                        category="macro",
                        title="重点关注宏观数据公布窗口与政策表述变化",
                        summary="宏观数据与政策表述可能影响市场风格切换与行业轮动节奏。",
                        impact="neutral",
                        importance=5,
                        source_name="AI 宏观日历",
                        source_url=None,
                        tags=["宏观", "政策", "风格"],
                    ),
                    CalendarEvent(
                        id="evt-20260617-2",
                        date="2026-06-17",
                        time="14:00",
                        category="market",
                        title="海外利率与汇率变量仍是午后市场的重要观察线索",
                        summary="若外部变量平稳，成长方向更容易延续修复。",
                        impact="neutral",
                        importance=3,
                        source_name="AI 午盘观察",
                        source_url=None,
                        tags=["海外", "汇率", "成长"],
                    ),
                ],
            ),
        }

    async def get_events(self, event_date: str) -> CalendarEventsResponse:
        published = self._get_published_events(event_date)
        if published:
            return CalendarEventsResponse(date=event_date, count=len(published), events=published)

        if settings.calendar_news_provider != "mock":
            collected = await self._collect_from_sources(event_date)
            collected = self._dedupe_events(collected)
            if collected:
                return CalendarEventsResponse(date=event_date, count=len(collected), events=collected)

        bundle = self._bundles.get(event_date) or self._bundles["2026-06-11"]
        return CalendarEventsResponse(date=event_date, count=len(bundle.events), events=bundle.events)

    async def collect_for_review(self, event_date: str) -> AdminCalendarNewsResponse:
        run_id = uuid.uuid4().hex[:12]
        self._last_collection_run_id = run_id
        events = await self._collect_from_sources(event_date)
        now = datetime.now().isoformat(timespec="seconds")
        collected_items: list[AdminCalendarNewsItem] = []
        for event in self._dedupe_events(events):
            data = event.model_dump()
            data["collection_run_id"] = run_id
            data["source_name"] = self._normalize_review_source_name(data.get("source_name"))
            data["source_quality"] = (
                self._infer_source_quality(data.get("evidence_source_name") or data.get("source_name"), data.get("source_url"))
                if data.get("source_url") else "unverified"
            )
            if event.id in self._review_pool:
                existing_data = self._review_pool[event.id].model_dump()
                for key, value in data.items():
                    if value not in (None, "", [], {}):
                        existing_data[key] = value
                existing_data["tags"] = self._merge_tags(existing_data.get("tags"), data.get("tags") or [])
                existing_data["collected_at"] = now
                self._review_pool[event.id] = AdminCalendarNewsItem(**existing_data)
                collected_items.append(self._normalize_review_item_for_display(self._review_pool[event.id]))
                continue
            self._review_pool[event.id] = AdminCalendarNewsItem(
                **data,
                item_kind="news",
                status="draft",
                selected=False,
                review_note="待管理员审核",
                collected_at=now,
            )
            collected_items.append(self._normalize_review_item_for_display(self._review_pool[event.id]))
        self._save_store()
        return AdminCalendarNewsResponse(
            date=event_date,
            count=len(collected_items),
            items=collected_items,
            diagnostics=self._last_collection_diagnostics or ["本次未启用任何采集通道。"],
            collection_run_id=run_id,
            enabled_channels=[str(item.get("channel")) for item in self._last_collection_channels],
            channel_results=self._last_collection_channels,
        )

    async def extract_events_for_review(self, event_date: str) -> AdminCalendarNewsResponse:
        source_items = [
            item
            for item in self.list_review_items(event_date).items
            if item.item_kind == "news"
        ]
        if not source_items:
            await self.collect_for_review(event_date)
            source_items = [
                item
                for item in self.list_review_items(event_date).items
                if item.item_kind == "news"
            ]
        extracted_events = await self._extract_calendar_events_with_agent(event_date, source_items)
        now = datetime.now().isoformat(timespec="seconds")
        for event in self._dedupe_events(extracted_events):
            item_id = f"event-{event.date}-{self._normalize_title(event.title)[:28] or len(self._review_pool)}"
            if item_id in self._review_pool:
                continue
            self._review_pool[item_id] = AdminCalendarNewsItem(
                **event.model_dump(exclude={"id"}),
                id=item_id,
                item_kind="event",
                status="draft",
                selected=False,
                review_note="AI 从原始新闻池提炼，待管理员审核",
                collected_at=now,
            )
        self._save_store()
        return self.list_review_items(event_date)

    def get_collection_settings(self) -> AdminCalendarCollectionSettings:
        return self._collection_settings

    def update_collection_settings(
        self,
        payload: AdminCalendarCollectionSettings,
    ) -> AdminCalendarCollectionSettings:
        self._collection_settings = self._repair_collection_settings(payload)
        self._save_store()
        return self._collection_settings

    def list_review_items(
        self,
        event_date: str,
        status: str | None = None,
        source_name: str | None = None,
        query: str | None = None,
        item_kind: str | None = None,
    ) -> AdminCalendarNewsResponse:
        items = [
            item
            for item in self._review_pool.values()
            if item.date == event_date
            and self._is_review_item_visible(item)
        ]
        if item_kind:
            items = [item for item in items if item.item_kind == item_kind]
        if status:
            items = [item for item in items if item.status == status]
        if source_name:
            items = [
                item for item in items
                if self._normalize_review_item_for_display(item).source_name == source_name
            ]
        if query:
            lowered = query.lower()
            items = [
                item
                for item in items
                if lowered in item.title.lower() or lowered in item.summary.lower()
            ]
        items = [self._normalize_review_item_for_display(item) for item in items]
        items.sort(key=lambda item: (item.item_kind != "event", item.status != "published", item.time, item.source_name))
        return AdminCalendarNewsResponse(date=event_date, count=len(items), items=items)

    def update_review_item(self, item_id: str, payload: AdminCalendarNewsUpdate) -> AdminCalendarNewsItem:
        item = self._require_review_item(item_id)
        data = item.model_dump()
        for key, value in payload.model_dump(exclude_unset=True).items():
            if value is not None:
                data[key] = value
        data["review_note"] = "管理员已编辑"
        self._review_pool[item_id] = AdminCalendarNewsItem(**data)
        self._save_store()
        return self._review_pool[item_id]

    def publish_items(self, payload: AdminCalendarBulkAction) -> AdminCalendarActionResponse:
        affected = 0
        skipped_news = 0
        for item_id in payload.ids:
            item = self._review_pool.get(item_id)
            if not item:
                continue
            if item.item_kind != "event":
                skipped_news += 1
                continue
            data = item.model_dump()
            data["status"] = "published"
            data["selected"] = True
            data["review_note"] = "管理员上架"
            self._review_pool[item_id] = AdminCalendarNewsItem(**data)
            self._published_ids_by_date.setdefault(item.date, set()).add(item_id)
            affected += 1
        self._save_store()
        message = "已批量上架"
        if skipped_news:
            message = "原始新闻不能直接上架，请先生成日历事件"
        return AdminCalendarActionResponse(status="ok", affected=affected, message=message)

    def unpublish_items(self, payload: AdminCalendarBulkAction) -> AdminCalendarActionResponse:
        affected = 0
        for item_id in payload.ids:
            item = self._review_pool.get(item_id)
            if not item:
                continue
            data = item.model_dump()
            data["status"] = "offline"
            data["selected"] = False
            data["review_note"] = "管理员下架"
            self._review_pool[item_id] = AdminCalendarNewsItem(**data)
            self._published_ids_by_date.setdefault(item.date, set()).discard(item_id)
            affected += 1
        self._save_store()
        return AdminCalendarActionResponse(status="ok", affected=affected, message="已批量下架")

    def delete_items(self, payload: AdminCalendarBulkAction) -> AdminCalendarActionResponse:
        affected = 0
        for item_id in payload.ids:
            item = self._review_pool.pop(item_id, None)
            if not item:
                continue
            self._published_ids_by_date.setdefault(item.date, set()).discard(item_id)
            affected += 1
        self._save_store()
        return AdminCalendarActionResponse(status="ok", affected=affected, message="已删除")

    async def auto_review(self, event_date: str) -> AdminCalendarActionResponse:
        response = await self.collect_for_review(event_date)
        collection_settings = self._collection_settings
        pool = [item for item in response.items if item.item_kind == "event"]
        candidates = [
            item
            for item in pool
            if item.status in {"draft", "offline"}
            and (item.source_url or not collection_settings.require_source_url)
            and item.importance >= collection_settings.min_importance
            and item.confidence in {"medium", "high"}
            and self._source_quality_rank(item.source_quality) >= self._source_quality_rank(collection_settings.min_source_quality)
            and len(item.title.strip()) >= collection_settings.min_title_length
        ][: collection_settings.auto_review_limit]
        if not candidates:
            return AdminCalendarActionResponse(status="ok", affected=0, message="暂无符合自动审核条件的日历事件")
        return self.publish_items(AdminCalendarBulkAction(ids=[item.id for item in candidates]))

    async def generate_summary(self, event_date: str) -> CalendarSummary:
        events = self._get_published_events(event_date)
        if not events:
            events = [
                CalendarEvent(**item.model_dump(exclude={"item_kind", "status", "selected", "review_note", "collected_at"}))
                for item in self.list_review_items(event_date).items
                if item.status == "draft" and item.item_kind == "event"
            ][: self._collection_settings.auto_review_limit]
        if not events:
            bundle = self._bundles.get(event_date) or self._bundles["2026-06-11"]
            summary = bundle.summary
        else:
            summary = await self._generate_summary_from_events(event_date, events)
        self._summaries_by_date[event_date] = summary
        self._save_store()
        return summary

    def get_summary(self, event_date: str) -> CalendarSummary:
        if event_date in self._summaries_by_date:
            return self._summaries_by_date[event_date]
        published = self._get_published_events(event_date)
        if published:
            return self._generate_summary_locally(event_date, published)
        bundle = self._bundles.get(event_date) or self._bundles["2026-06-11"]
        return bundle.summary

    def get_range(self, start_date: str, end_date: str) -> CalendarRangeResponse:
        start_obj = date.fromisoformat(start_date)
        end_obj = date.fromisoformat(end_date)
        items: list[CalendarRangeItem] = []
        cursor = start_obj
        while cursor <= end_obj:
            key = cursor.isoformat()
            published = self._get_published_events(key)
            if published:
                summary = self._summaries_by_date.get(key) or self._generate_summary_locally(key, published)
                items.append(
                    CalendarRangeItem(date=key, count=len(published), headline=summary.headline)
                )
            elif key in self._bundles:
                bundle = self._bundles[key]
                items.append(
                    CalendarRangeItem(date=key, count=len(bundle.events), headline=bundle.summary.headline)
                )
            cursor += timedelta(days=1)
        return CalendarRangeResponse(start=start_date, end=end_date, dates=items)

    def get_today_summary(self) -> CalendarSummary:
        today = datetime.now().date().isoformat()
        return self.get_summary(today)

    def _dedupe_events(self, events: list[CalendarEvent]) -> list[CalendarEvent]:
        if not self._collection_settings.dedupe_enabled:
            return events[: self._max_collected_items()]
        seen: set[str] = set()
        deduped: list[CalendarEvent] = []
        for event in events:
            key = self._dedupe_key(event)
            if not key or key in seen:
                continue
            seen.add(key)
            deduped.append(event)
        return deduped[: self._max_collected_items()]

    def _dedupe_key(self, event: CalendarEvent) -> str:
        strategy = self._collection_settings.dedupe_strategy
        url_key = self._normalize_url(event.source_url)
        title_key = self._normalize_title(event.title)
        if strategy == "url":
            return url_key or title_key
        if strategy == "title":
            return title_key or url_key
        return url_key or title_key

    def _max_collected_items(self) -> int:
        enabled_source_count = (
            int(self._collection_settings.tavily_enabled)
            + int(self._collection_settings.baidu_enabled)
            + int(self._collection_settings.agent_enabled)
            + int(
                self._collection_settings.fixed_page_sources_enabled
                and any(source.enabled for source in self._collection_settings.fixed_page_sources)
            )
        )
        fixed_page_limit = (
            sum(source.max_items for source in self._collection_settings.fixed_page_sources if source.enabled)
            if self._collection_settings.fixed_page_sources_enabled
            else 0
        )
        return max(1, enabled_source_count) * self._collection_settings.max_results_per_source + fixed_page_limit

    async def _collect_from_sources(self, event_date: str) -> list[CalendarEvent]:
        collection_settings = self._collection_settings
        collected: list[CalendarEvent] = []
        diagnostics: list[str] = []
        channel_results: list[dict[str, object]] = []
        unified_query = collection_settings.collection_query_template
        source_jobs = [
            (
                collection_settings.tavily_enabled,
                self._sources[0],
                unified_query,
            ),
            (
                collection_settings.baidu_enabled,
                self._sources[1],
                f"搜索{unified_query}，返回重要新闻来源",
            ),
            (
                collection_settings.agent_enabled,
                self._sources[2],
                collection_settings.agent_query_template,
            ),
        ]
        source_labels = ["Tavily 搜索", "百度 AI 搜索", "智能体补充源"]
        for index, (enabled, source, query_template) in enumerate(source_jobs):
            if not enabled:
                continue
            started_at = time.monotonic()
            try:
                source_events = await source.collect(
                    event_date,
                    query_template,
                    collection_settings.max_results_per_source,
                )
                collected.extend(source_events)
                result = {
                    "channel": ("tavily", "baidu", "agent")[index],
                    "label": source_labels[index], "count": len(source_events),
                    "elapsed_ms": round((time.monotonic() - started_at) * 1000, 1),
                    "status": "ok" if source_events else "empty",
                }
                if index == 2 and getattr(source, "last_diagnostic", None):
                    result.update(source.last_diagnostic)
                channel_results.append(result)
                status_note = f"，智能体状态 {result['agent_status']}" if result.get("agent_status") else ""
                diagnostics.append(f"{source_labels[index]}：获取 {len(source_events)} 条，耗时 {result['elapsed_ms']}ms{status_note}")
            except Exception as exc:
                elapsed_ms = round((time.monotonic() - started_at) * 1000, 1)
                channel_results.append({"channel": ("tavily", "baidu", "agent")[index], "label": source_labels[index], "count": 0, "elapsed_ms": elapsed_ms, "status": "failed", "error": type(exc).__name__})
                diagnostics.append(f"{source_labels[index]}：调用失败（{type(exc).__name__}）")
        if collection_settings.fixed_page_sources_enabled:
            try:
                fixed_source = FixedPageCalendarNewsSource(collection_settings.fixed_page_sources)
                collected.extend(
                    await fixed_source.collect(
                        event_date,
                        "",
                        collection_settings.max_results_per_source,
                    )
                )
                diagnostics.append("指定网页来源：采集完成")
            except Exception as exc:
                diagnostics.append(f"指定网页来源：调用失败（{type(exc).__name__}）")
        self._last_collection_diagnostics = diagnostics
        self._last_collection_channels = channel_results
        return collected

    async def _generate_summary_from_events(self, event_date: str, events: list[CalendarEvent]) -> CalendarSummary:
        agent_settings = self._content_service.get_agent_settings() if self._content_service else None
        endpoint = agent_settings.endpoint if agent_settings and agent_settings.enabled else settings.openclaw_endpoint
        if agent_settings and agent_settings.enabled and (agent_settings.provider in {"mock", "hermes_local"} or endpoint):
            try:
                return await self._generate_summary_with_agent(event_date, events)
            except Exception:
                pass
        return self._generate_summary_locally(event_date, events)

    async def _extract_calendar_events_with_agent(
        self,
        event_date: str,
        source_items: list[AdminCalendarNewsItem],
    ) -> list[CalendarEvent]:
        agent_settings = self._content_service.get_agent_settings() if self._content_service else None
        task_config = self._content_service.get_agent_task_prompt("calendar_event_extract") if self._content_service else None
        endpoint = agent_settings.endpoint if agent_settings and agent_settings.enabled else settings.openclaw_endpoint
        if not agent_settings or not agent_settings.enabled or (agent_settings.provider not in {"mock", "hermes_local"} and not endpoint):
            return self._extract_calendar_events_locally(event_date, source_items)
        api_key = agent_settings.api_key if agent_settings and agent_settings.enabled else settings.openclaw_api_key
        timeout_seconds = agent_settings.timeout_seconds if agent_settings and agent_settings.enabled else settings.openclaw_timeout_seconds
        task_name = task_config.task_name if task_config and task_config.enabled else "calendar_event_extract"
        prompt = task_config.prompt if task_config and task_config.enabled else ""
        tools = task_config.tools if task_config and task_config.enabled else []
        instructions = [
            prompt,
            "Extract financial calendar events from the provided raw news pool.",
            "Output events, not news titles. Each event should represent a date/time node that matters to markets.",
            "Prefer macro releases, central bank policy, geopolitical turning points, company disclosure windows, IPO calendars, and exchange/regulator events.",
            "If exact time is unknown, use 待公布 or 全天.",
            "Do not invent unsupported events; every event needs source_ids or source_urls.",
        ]
        client = create_agent_client(agent_settings, timeout_seconds=timeout_seconds)
        try:
            data = await client.run_task(
                task_name,
                input_payload={
                    "date": event_date,
                    "raw_news": [item.model_dump() for item in source_items],
                    "requirements": [item for item in instructions if item],
                },
                output_schema={
                    "events": [
                        {
                            "date": "YYYY-MM-DD",
                            "time": "HH:MM|全天|待公布",
                            "category": "macro|policy|geopolitics|company|ipo|market|global",
                            "title": "string",
                            "summary": "string",
                            "impact": "positive|neutral|negative|uncertain",
                            "importance": "integer 1-5",
                            "confidence": "high|medium|low",
                            "source_count": "integer",
                            "source_quality": "official|professional|aggregated|unverified",
                            "source_name": "string",
                            "source_url": "string",
                            "tags": ["string"],
                        }
                    ]
                },
                tools=tools,
                instructions=[item for item in instructions if item],
            )
        except Exception:
            return self._extract_calendar_events_locally(event_date, source_items)
        raw_events = data.get("events") or data.get("items") or []
        events: list[CalendarEvent] = []
        for index, item in enumerate(raw_events, start=1):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            summary = str(item.get("summary") or "").strip()
            if not title or not summary:
                continue
            source_url = item.get("source_url") or item.get("url") or ""
            events.append(
                CalendarEvent(
                    id=f"event-{event_date}-{index}",
                    date=str(item.get("date") or event_date),
                    time=self._safe_event_time(item.get("time"), index),
                    category=str(item.get("category") or "market"),
                    title=title[:120],
                    summary=summary[:320],
                    impact=str(item.get("impact") or "neutral"),
                    importance=self._safe_importance(item.get("importance"), index),
                    confidence=self._safe_confidence(item.get("confidence") or item.get("confidence_level")),
                    source_count=self._safe_source_count(item.get("source_count") or item.get("source_urls")),
                    source_quality=self._safe_source_quality(
                        item.get("source_quality") or item.get("source_level"),
                        item.get("source_name"),
                        source_url,
                    ),
                    source_name=str(item.get("source_name") or "AI 事件提炼"),
                    source_url=str(source_url) if source_url else None,
                    tags=self._safe_tags(item.get("tags"), fallback=["日历事件", "AI提炼"]),
                )
            )
        return events or self._extract_calendar_events_locally(event_date, source_items)

    def _extract_calendar_events_locally(
        self,
        event_date: str,
        source_items: list[AdminCalendarNewsItem],
    ) -> list[CalendarEvent]:
        event_like_items = [
            item for item in source_items
            if self._looks_like_calendar_event(f"{item.title} {item.summary} {' '.join(item.tags)}")
            and not self._is_generic_news_page(item)
        ]
        ranked = sorted(event_like_items, key=lambda item: (-item.importance, item.time, item.title))
        events: list[CalendarEvent] = []
        for index, item in enumerate(ranked[: self._collection_settings.auto_review_limit], start=1):
            events.append(
                CalendarEvent(
                    id=f"event-{event_date}-local-{index}",
                    date=event_date,
                    time=item.time if item.time and item.time != "--:--" else "待公布",
                    category=item.category or "market",
                    title=self._event_title_from_news(item.title),
                    summary=f"{self._short_text(item.summary, 150)} 来源：{item.source_name}。该事件需管理员结合原文核验后上架。",
                    impact=item.impact or "neutral",
                    importance=item.importance,
                    confidence=item.confidence,
                    source_count=item.source_count,
                    source_quality=self._safe_source_quality(item.source_quality, item.source_name, item.source_url),
                    source_name=item.source_name,
                    source_url=item.source_url,
                    tags=[*item.tags[:4], "日历事件", "待核验"],
                )
            )
        return events

    def _looks_like_calendar_event(self, text: str) -> bool:
        keywords = [
            "央行", "LPR", "MLF", "降息", "加息", "利率", "货币政策", "美联储", "FOMC",
            "CPI", "PPI", "PMI", "非农", "社融", "M2", "GDP", "宏观数据",
            "停火", "战争", "制裁", "关税", "峰会", "会议",
            "财报", "业绩", "分红", "回购", "公告", "交易所", "监管",
            "IPO", "新股", "申购", "上市", "解禁", "除权", "除息",
        ]
        lowered = text.lower()
        return any(keyword.lower() in lowered for keyword in keywords)

    def _is_generic_news_page(self, item: AdminCalendarNewsItem) -> bool:
        text = f"{item.title} {item.source_url or ''}".lower()
        generic_words = ["财经首页", "首页", "投资必读", "策略研究报告", "pdf"]
        return any(word.lower() in text for word in generic_words)

    async def _generate_summary_with_agent(self, event_date: str, events: list[CalendarEvent]) -> CalendarSummary:
        agent_settings = self._content_service.get_agent_settings() if self._content_service else None
        task_config = self._content_service.get_agent_task_prompt("calendar_summary") if self._content_service else None
        endpoint = agent_settings.endpoint if agent_settings and agent_settings.enabled else settings.openclaw_endpoint
        api_key = agent_settings.api_key if agent_settings and agent_settings.enabled else settings.openclaw_api_key
        timeout_seconds = agent_settings.timeout_seconds if agent_settings and agent_settings.enabled else settings.openclaw_timeout_seconds
        task_name = (
            task_config.task_name
            if task_config and task_config.enabled
            else agent_settings.calendar_summary_task
            if agent_settings and agent_settings.enabled
            else settings.openclaw_calendar_summary_task
        )
        prompt = task_config.prompt if task_config and task_config.enabled else ""
        tools = task_config.tools if task_config and task_config.enabled else []
        instructions = [
            prompt,
            "Summarize only from the provided approved events.",
            "Do not invent facts, prices, policy details, or trading signals.",
            "Write in concise Chinese for a finance calendar homepage card.",
            "Return one headline and exactly three bullet points.",
            "Include uncertainty and avoid investment advice.",
        ]
        client = create_agent_client(agent_settings, timeout_seconds=timeout_seconds)
        data = await client.run_task(
            task_name,
            input_payload={
                "date": event_date,
                "events": [event.model_dump() for event in events],
                "requirements": [item for item in instructions if item],
            },
            output_schema={
                "session": "盘前|午盘|收盘|更新",
                "headline": "string",
                "bullets": ["string", "string", "string"],
            },
            tools=tools,
            instructions=[item for item in instructions if item],
        )
        return CalendarSummary(
            date=event_date,
            session=str(data.get("session") or self._current_session()),
            headline=str(data.get("headline") or "今日重要财经事项已更新。")[:120],
            bullets=self._clean_bullets(data.get("bullets")),
        )

    def _generate_summary_locally(self, event_date: str, events: list[CalendarEvent]) -> CalendarSummary:
        ranked = sorted(events, key=lambda event: (-event.importance, event.time, event.title))
        categories = {event.category for event in ranked}
        source_count = len({event.source_name for event in ranked if event.source_name})
        if {"macro", "policy"} & categories:
            headline = f"已基于 {len(ranked)} 条已审核要闻、{source_count} 个来源生成摘要，宏观政策与市场事件共同影响今日风险偏好。"
        elif "company" in categories:
            headline = f"已基于 {len(ranked)} 条已审核要闻生成摘要，公司公告与产业新闻成为今日重点。"
        elif "market" in categories:
            headline = f"已基于 {len(ranked)} 条已审核要闻生成摘要，市场关注指数表现、资金偏好与量能变化。"
        else:
            headline = f"已基于 {len(ranked)} 条已审核要闻生成摘要，重点关注高重要度事件与来源可靠性。"

        bullets = []
        for event in ranked[:3]:
            source = f"（{event.source_name}）" if event.source_name else ""
            bullets.append(f"{self._short_text(event.title, 42)}{source}。")
        while len(bullets) < 3:
            bullets.append("暂无更多已审核要闻，建议等待采集池补充并完成审核。")
        return CalendarSummary(
            date=event_date,
            session=self._current_session(),
            headline=headline,
            bullets=bullets[:3],
        )

    def _clean_bullets(self, value: object) -> list[str]:
        if isinstance(value, list):
            bullets = [str(item).strip()[:120] for item in value if str(item).strip()]
        else:
            bullets = []
        while len(bullets) < 3:
            bullets.append("已基于管理员审核通过的公开信息生成摘要，具体内容请查看财经日历明细。")
        return bullets[:3]

    def _current_session(self) -> str:
        hour = datetime.now().hour
        if hour < 11:
            return "盘前"
        if hour < 15:
            return "午盘"
        return "收盘"

    def _short_text(self, value: str, max_length: int) -> str:
        cleaned = re.sub(r"[\s#*_`|]+", " ", value).strip(" -_｜|")
        cleaned = re.sub(r"\s+", " ", cleaned)
        if len(cleaned) <= max_length:
            return cleaned
        return f"{cleaned[:max_length].rstrip()}..."

    def _normalize_url(self, value: str | None) -> str:
        if not value:
            return ""
        try:
            parsed = urlsplit(value.strip())
        except ValueError:
            return value.strip().lower()
        path = parsed.path.rstrip("/")
        return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, "", "")).lower()

    def _normalize_title(self, value: str) -> str:
        cleaned = re.sub(r"[\s\W_]+", "", value.lower(), flags=re.UNICODE)
        suffixes = ["新浪财经", "东方财富网", "证券时报", "百度", "搜狐", "腾讯新闻"]
        for suffix in suffixes:
            cleaned = cleaned.replace(suffix.lower(), "")
        return cleaned[:80]

    def _normalize_review_source_name(self, value: object) -> str:
        source = str(value or "").strip()
        if not source:
            return self._AGENT_SOURCE_LABEL
        normalized = source.lower().replace("_", "-").strip()
        if normalized in self._AGENT_INTERNAL_SOURCES:
            return self._AGENT_SOURCE_LABEL
        if "picoclaw" in normalized or normalized.startswith("agent "):
            return self._AGENT_SOURCE_LABEL
        if normalized.endswith("-search") and normalized not in {"tavily-search", "baidu-ai-search"}:
            return self._AGENT_SOURCE_LABEL
        return source

    def _normalize_review_item_for_display(self, item: AdminCalendarNewsItem) -> AdminCalendarNewsItem:
        source_name = self._AGENT_SOURCE_LABEL if item.id.startswith("agent-") else self._normalize_review_source_name(item.source_name)
        source_quality = self._safe_source_quality(item.source_quality, source_name, item.source_url)
        if item.source_name == source_name and item.source_quality == source_quality:
            return item
        data = item.model_dump()
        data["source_name"] = source_name
        data["source_quality"] = source_quality
        return AdminCalendarNewsItem(**data)

    def _merge_tags(self, current: object, additions: list[object]) -> list[str]:
        tags: list[str] = []
        if isinstance(current, list):
            tags.extend(str(item).strip() for item in current if str(item).strip())
        tags.extend(str(item).strip() for item in additions if str(item).strip())
        return list(dict.fromkeys(tags))[:8]

    def _get_published_events(self, event_date: str) -> list[CalendarEvent]:
        published_ids = self._published_ids_by_date.get(event_date, set())
        items: list[AdminCalendarNewsItem] = []
        for item_id in published_ids:
            item = self._review_pool.get(item_id)
            if item and item.status == "published" and self._is_review_item_visible(item):
                items.append(item)
        event_items = [item for item in items if item.item_kind == "event"]
        selected_items = event_items or items
        events: list[CalendarEvent] = []
        for item in selected_items:
            data = item.model_dump(exclude={"item_kind", "status", "selected", "review_note", "collected_at"})
            data["source_quality"] = self._safe_source_quality(data.get("source_quality"), data.get("source_name"), data.get("source_url"))
            events.append(CalendarEvent(**data))
        events.sort(key=lambda event: event.time)
        return events

    def _is_review_item_visible(self, item: AdminCalendarNewsItem) -> bool:
        if item.source_name == "OpenClaw 多引擎搜索":
            return False
        if item.source_url and not is_usable_content_url(item.source_url):
            return False
        return True

    def _safe_event_time(self, value: object, index: int) -> str:
        text = str(value or "").strip()
        if text in {"全天", "待公布"}:
            return text
        if len(text) == 5 and text[2] == ":":
            return text
        fallback = ["09:00", "10:00", "11:00", "14:00", "15:00", "全天"]
        return fallback[min(index - 1, len(fallback) - 1)]

    def _safe_importance(self, value: object, index: int) -> int:
        try:
            importance = int(value)
        except (TypeError, ValueError):
            importance = 5 if index == 1 else 4 if index <= 3 else 3
        return min(5, max(1, importance))

    def _safe_confidence(self, value: object) -> str:
        text = str(value or "").strip().lower()
        mapping = {
            "高": "high",
            "中": "medium",
            "低": "low",
            "high": "high",
            "medium": "medium",
            "mid": "medium",
            "low": "low",
        }
        return mapping.get(text, "medium")

    def _safe_source_count(self, value: object) -> int:
        if isinstance(value, list):
            return len([item for item in value if item])
        try:
            count = int(value)
        except (TypeError, ValueError):
            count = 1
        return max(0, count)

    def _safe_source_quality(
        self,
        value: object,
        source_name: object = "",
        source_url: object = "",
    ) -> str:
        text = str(value or "").strip().lower()
        mapping = {
            "官方": "official",
            "官方来源": "official",
            "official": "official",
            "专业": "professional",
            "专业媒体": "professional",
            "media": "professional",
            "professional": "professional",
            "聚合": "aggregated",
            "搜索聚合": "aggregated",
            "智能体": "aggregated",
            "aggregated": "aggregated",
            "agent": "aggregated",
            "unverified": "unverified",
            "low": "unverified",
            "待核验": "unverified",
        }
        if text in mapping:
            return mapping[text]
        return self._infer_source_quality(source_name, source_url)

    def _source_quality_rank(self, value: object) -> int:
        quality = self._safe_source_quality(value)
        return self._SOURCE_QUALITY_RANK.get(quality, 1)

    def _infer_source_quality(self, source_name: object, source_url: object = "") -> str:
        source = str(source_name or "").strip().lower()
        url = str(source_url or "").strip().lower()
        official_markers = [
            "央行", "人民银行", "pbc.gov.cn", "统计局", "stats.gov.cn", "证监会", "csrc.gov.cn",
            "交易所", "sse.com.cn", "szse.cn", "bse.cn", "巨潮", "cninfo.com.cn",
            "财政部", "mof.gov.cn", "发改委", "ndrc.gov.cn", "商务部", "mofcom.gov.cn",
            "国务院", "gov.cn", "国新办",
        ]
        professional_markers = [
            "新华社", "新华网", "xinhua", "财联社", "证券时报", "中国证券报", "上海证券报",
            "经济日报", "第一财经", "21世纪经济报道", "每日经济新闻", "中证网", "证券日报",
            "eastmoney", "东方财富", "新浪财经", "腾讯财经",
        ]
        agent_markers = ["picoclaw", "智能体", "agent", "tavily", "百度 ai", "百度AI", "搜索"]
        merged = f"{source} {url}"
        if any(marker.lower() in merged for marker in official_markers):
            return "official"
        if any(marker.lower() in merged for marker in professional_markers):
            return "professional"
        if any(marker.lower() in merged for marker in agent_markers):
            return "aggregated"
        return "aggregated" if url else "unverified"

    def _safe_tags(self, value: object, fallback: list[str]) -> list[str]:
        if isinstance(value, list):
            tags = [str(item).strip() for item in value if str(item).strip()]
            if tags:
                return tags[:6]
        return fallback

    def _event_title_from_news(self, title: str) -> str:
        cleaned = self._short_text(title, 48)
        for prefix in ["操盘必读：", "财经首页 - ", "投资必读："]:
            cleaned = cleaned.replace(prefix, "")
        return f"{cleaned}｜重要财经节点"

    def _require_review_item(self, item_id: str) -> AdminCalendarNewsItem:
        item = self._review_pool.get(item_id)
        if not item:
            raise KeyError(item_id)
        return item

    def _repair_collection_settings(
        self,
        settings_payload: AdminCalendarCollectionSettings,
    ) -> AdminCalendarCollectionSettings:
        defaults = AdminCalendarCollectionSettings()
        data = settings_payload.model_dump()
        for field in (
            "collection_query_template",
            "tavily_query_template",
            "baidu_query_template",
            "agent_query_template",
            "openclaw_query_template",
        ):
            value = str(data.get(field) or "")
            if self._looks_like_broken_text(value):
                data[field] = getattr(defaults, field)
        return AdminCalendarCollectionSettings(**data)

    def _looks_like_broken_text(self, value: str) -> bool:
        text = value.strip()
        if not text:
            return False
        question_count = text.count("?")
        return question_count >= 6 and question_count / max(1, len(text)) > 0.2

    def _load_store(self) -> None:
        if not self._store_path.exists():
            return
        try:
            data = json.loads(self._store_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        self._review_pool = {
            item["id"]: AdminCalendarNewsItem(**item)
            for item in data.get("review_pool", [])
            if item.get("id")
        }
        self._published_ids_by_date = {
            date_key: set(ids)
            for date_key, ids in data.get("published_ids_by_date", {}).items()
        }
        self._summaries_by_date = {
            date_key: CalendarSummary(**summary)
            for date_key, summary in data.get("summaries_by_date", {}).items()
        }
        if data.get("collection_settings"):
            settings_data = data["collection_settings"]
            if not settings_data.get("collection_query_template"):
                settings_data["collection_query_template"] = settings_data.get(
                    "openclaw_query_template",
                    settings_data.get("tavily_query_template", self._collection_settings.collection_query_template),
                )
            self._collection_settings = self._repair_collection_settings(
                AdminCalendarCollectionSettings(**settings_data)
            )

    def _save_store(self) -> None:
        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "review_pool": [item.model_dump() for item in self._review_pool.values()],
            "published_ids_by_date": {
                date_key: sorted(ids)
                for date_key, ids in self._published_ids_by_date.items()
            },
            "summaries_by_date": {
                date_key: summary.model_dump()
                for date_key, summary in self._summaries_by_date.items()
            },
            "collection_settings": self._collection_settings.model_dump(),
        }
        self._store_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

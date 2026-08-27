from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from app.agents.unified_client import create_agent_client
from app.models.schemas import AdminAIContentItem
from app.services.admin_content_service import AdminContentService


class MarketReportService:
    """Generate, validate and publish structured A-share market reports."""

    MARKETS = ["沪市", "深市", "创业板"]
    SESSIONS = {"早盘", "午间", "收盘"}

    SECTION_ORDER = ["市场全景", "三大市场解读", "成交与风格", "板块轮动", "资金偏好", "驱动因素", "后续观察", "风险提示"]

    def __init__(self, content_service: AdminContentService) -> None:
        self._content_service = content_service
        self._timezone = ZoneInfo("Asia/Shanghai")

    async def generate(self, report_date: str = "", session: str = "收盘", force: bool = False) -> AdminAIContentItem:
        date_text = report_date or datetime.now(self._timezone).date().isoformat()
        session = session if session in self.SESSIONS else "收盘"
        if not force:
            existing = self._find_report(date_text, session)
            # A failed/closed placeholder is useful for audit history but must
            # never block a later retry for the same session.
            if existing and not str(existing.payload.get("generation_error") or "").strip():
                return existing

        settings = self._content_service.get_agent_settings()
        prompt_config = self._content_service.get_agent_task_prompt("market")
        if not settings.enabled or (settings.provider not in {"mock", "hermes_local"} and not settings.endpoint):
            return self._save_failed_draft(date_text, session, "智能体服务未启用或未配置")
        if not prompt_config or not prompt_config.enabled:
            return self._save_failed_draft(date_text, session, "后台大盘分析 Prompt 路由未启用")

        input_payload = {
            "report_date": date_text,
            "date": date_text,
            "session": session,
            "timezone": "Asia/Shanghai",
            "markets": self.MARKETS,
            "requirements": {
                "must_use_verifiable_sources": True,
                "minimum_sources": 2,
                "include_index_snapshot": True,
                "include_risk_section": True,
            },
        }
        output_schema = self._output_schema()
        # The Bridge owns JSON, evidence and tool-budget requirements. This
        # layer intentionally forwards only the editable administrator brief.
        instructions = [prompt_config.prompt] if prompt_config.prompt else []
        client = create_agent_client(
            settings,
            # A Hermes research run has to start skills, collect evidence, and
            # then produce a structured report. Keep the website budget above
            # the Bridge budget so the Bridge, rather than the HTTP client,
            # can return a useful failure reason.
            # The Bridge reserves up to 600 seconds for the main Hermes run
            # and up to 90 seconds to recover a completed Dashboard result.
            timeout_seconds=max(settings.timeout_seconds, 750),
        )
        try:
            response = await client.run_task(
                prompt_config.task_name or settings.market_analysis_task,
                input_payload=input_payload,
                output_schema=output_schema,
                tools=prompt_config.tools,
                instructions=instructions,
            )
        except Exception as exc:
            detail = str(exc).strip() or exc.__class__.__name__
            return self._save_failed_draft(date_text, session, f"智能体调用失败：{detail[:240]}")

        payload, errors = self._normalize_payload(response, date_text, session)
        if not payload.get("market_open", True):
            # A closed market does not create a new report; the previous published item remains visible.
            return self._save_failed_draft(date_text, session, payload.get("closed_reason") or "A 股当前休市，未生成新报告")
        return self._save_report_draft(payload, errors)

    def latest_published(self) -> AdminAIContentItem | None:
        items = [item for item in self._content_service.list_ai_content(module="market", status="published").items if self._is_structured_report(item)]
        return sorted(items, key=self._sort_key, reverse=True)[0] if items else None

    def published_history(self, limit: int = 6) -> list[AdminAIContentItem]:
        items = [item for item in self._content_service.list_ai_content(module="market", status="published").items if self._is_structured_report(item)]
        closing = [item for item in items if item.payload.get("session") == "收盘"]
        return sorted(closing or items, key=self._sort_key, reverse=True)[:max(1, min(limit, 20))]

    def published_recent_days(self, days: int = 5) -> list[dict[str, Any]]:
        """Return every published session for the most recent report dates."""
        items = [
            item
            for item in self._content_service.list_ai_content(module="market", status="published").items
            if self._is_structured_report(item)
        ]
        ordered = sorted(items, key=self._sort_key, reverse=True)
        selected_dates: list[str] = []
        for item in ordered:
            report_date = str(item.payload.get("report_date") or item.created_at[:10])
            if report_date not in selected_dates:
                selected_dates.append(report_date)
            if len(selected_dates) >= max(1, min(days, 10)):
                break

        grouped: list[dict[str, Any]] = []
        for report_date in selected_dates:
            day_items = [
                item for item in ordered
                if str(item.payload.get("report_date") or item.created_at[:10]) == report_date
            ]
            grouped.append({"date": report_date, "items": day_items})
        return grouped

    def _find_report(self, report_date: str, session: str) -> AdminAIContentItem | None:
        items = self._content_service.list_ai_content(module="market").items
        failed_item = None
        for item in items:
            if item.payload.get("report_date") == report_date and item.payload.get("session") == session:
                if not str(item.payload.get("generation_error") or "").strip():
                    return item
                failed_item = failed_item or item
        return failed_item

    def _save_failed_draft(self, report_date: str, session: str, reason: str) -> AdminAIContentItem:
        payload = {
            "report_date": report_date,
            "session": session,
            "market_open": False,
            "generation_error": reason,
            "market_snapshots": [],
            "sources": [],
            "sections": [],
            "risk_factors": [],
        }
        return self._content_service.add_agent_output(
            module="market",
            title=f"{report_date} {session} A 股大盘分析（待处理）",
            summary=reason,
            body=f"生成失败或休市：{reason}",
            target_ref=f"{report_date} {session}",
            task_name=self._market_task_name(),
            risk_level="high",
            payload=payload,
        )

    def _save_report_draft(self, payload: dict[str, Any], errors: list[str]) -> AdminAIContentItem:
        body = self._build_body(payload)
        note = "待管理员审核。" if not errors else f"待管理员处理：{'；'.join(errors)}"
        return self._content_service.add_agent_output(
            module="market",
            title=payload["title"],
            summary=payload["summary"],
            body=body,
            target_ref=f"{payload['report_date']} {payload['session']}",
            task_name=self._market_task_name(),
            risk_level=payload["risk_level"],
            payload={**payload, "validation_errors": errors, "report_status": "needs_review" if errors else "ready"},
            compliance_note=note,
        )

    def _market_task_name(self) -> str:
        config = self._content_service.get_agent_task_prompt("market")
        return config.task_name if config else self._content_service.get_agent_settings().market_analysis_task

    def _normalize_payload(self, response: dict[str, Any], report_date: str, session: str) -> tuple[dict[str, Any], list[str]]:
        raw = response.get("result") if isinstance(response.get("result"), dict) else response
        if not isinstance(raw, dict):
            raw = {}
        snapshots = raw.get("market_snapshots") or raw.get("markets") or []
        normalized_snapshots = []
        for item in snapshots if isinstance(snapshots, list) else []:
            if not isinstance(item, dict):
                continue
            market = str(item.get("market") or item.get("name") or "").strip()
            normalized_snapshots.append({
                "market": market,
                "index_name": str(item.get("index_name") or item.get("index") or market),
                "index_value": str(item.get("index_value") or item.get("value") or ""),
                "change": str(item.get("change") or item.get("change_percent") or ""),
                "turnover": str(item.get("turnover") or item.get("volume") or ""),
                "brief": str(item.get("brief") or item.get("summary") or ""),
            })
        sections = raw.get("sections") if isinstance(raw.get("sections"), list) else []
        normalized_sections = [
            {"title": str(item.get("title") or "分析").strip(), "body": str(item.get("body") or item.get("content") or "").strip()[:1400]}
            for item in sections if isinstance(item, dict) and str(item.get("body") or item.get("content") or "").strip()
        ]
        section_order = {title: index for index, title in enumerate(self.SECTION_ORDER)}
        normalized_sections.sort(key=lambda item: section_order.get(item["title"], len(section_order)))
        sources = raw.get("sources") or raw.get("references") or raw.get("citations") or []
        normalized_sources = [
            {
                "title": str(item.get("title") or "公开来源"),
                "source_name": str(item.get("source_name") or item.get("source") or "公开来源"),
                "url": str(item.get("url") or item.get("source_url") or ""),
                "published_at": str(item.get("published_at") or item.get("time") or item.get("data_as_of") or ""),
            }
            for item in sources if isinstance(item, dict)
        ]
        payload = {
            "report_date": str(raw.get("report_date") or raw.get("date") or report_date),
            "session": str(raw.get("session") or session),
            "generated_at": str(raw.get("generated_at") or datetime.now(self._timezone).isoformat(timespec="seconds")),
            "market_open": bool(raw.get("market_open", True)),
            "closed_reason": str(raw.get("closed_reason") or ""),
            "title": str(raw.get("title") or f"{report_date} {session} A 股大盘 AI 分析"),
            "summary": str(raw.get("summary") or raw.get("home_summary") or ""),
            "mood": str(raw.get("mood") or ""),
            "style": str(raw.get("style") or ""),
            "risk": str(raw.get("risk") or ""),
            "market_snapshots": normalized_snapshots,
            "sections": normalized_sections,
            "sources": normalized_sources,
            "risk_factors": [str(item) for item in raw.get("risk_factors", []) if str(item).strip()],
            "compliance_note": str(raw.get("compliance_note") or "仅供参考，不构成投资建议。"),
            "risk_level": str(raw.get("risk_level") or "medium").lower(),
        }
        errors = self._validation_errors(payload)
        if errors:
            payload["risk_level"] = "high"
        return payload, errors

    def _validation_errors(self, payload: dict[str, Any]) -> list[str]:
        errors = []
        if len(payload["summary"].strip()) < 100:
            errors.append("缺少有效首页摘要")
        names = {item["market"] for item in payload["market_snapshots"]}
        if not all(name in names for name in self.MARKETS):
            errors.append("三大指数信息不完整")
        if len([item for item in payload["sources"] if self._is_direct_source_url(item["url"])]) < 2:
            errors.append("可核验来源不足 2 条")
        if len(payload["sections"]) < len(self.SECTION_ORDER):
            errors.append("研究章节不足 8 项")
        if not payload["risk_factors"] and not any("风险" in item["title"] for item in payload["sections"]):
            errors.append("缺少风险提示")
        return errors

    @staticmethod
    def _is_direct_source_url(value: str) -> bool:
        try:
            parsed = urlparse(str(value or "").strip())
        except ValueError:
            return False
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        target = f"{parsed.netloc.lower()}{parsed.path.lower()}"
        blocked = ("google.", "bing.", "baidu.com/s", "so.com/s", "sogou.com/web", "tavily.com/search")
        return not any(token in target for token in blocked)

    def _build_body(self, payload: dict[str, Any]) -> str:
        lines = [payload["summary"], "", "三大市场快照："]
        for item in payload["market_snapshots"]:
            lines.append(f"{item['market']}｜{item['index_name']} {item['index_value']} {item['change']}｜{item['brief']}")
        for item in payload["sections"]:
            lines.extend(["", item["title"], item["body"]])
        if payload["risk_factors"]:
            lines.extend(["", "风险提示", *payload["risk_factors"]])
        return "\n".join(lines)

    def _sort_key(self, item: AdminAIContentItem) -> tuple[str, int, str]:
        session_order = {"早盘": 1, "午间": 2, "收盘": 3}
        return (
            str(item.payload.get("report_date") or item.created_at[:10]),
            session_order.get(str(item.payload.get("session")), 0),
            item.updated_at,
        )

    @staticmethod
    def _is_structured_report(item: AdminAIContentItem) -> bool:
        payload = item.payload or {}
        return bool(payload.get("report_date") and isinstance(payload.get("market_snapshots"), list) and payload.get("market_open") is True)

    @staticmethod
    def _output_schema() -> dict[str, Any]:
        return {
            "report_date": "YYYY-MM-DD",
            "session": "早盘|午间|收盘",
            "generated_at": "ISO datetime",
            "market_open": "boolean",
            "closed_reason": "string when closed",
            "title": "string",
            "summary": "string for homepage",
            "mood": "string (optional)",
            "style": "string (optional)",
            "risk": "string (optional)",
            "market_snapshots": [{"market": "沪市|深市|创业板", "index_name": "string", "index_value": "string", "change": "string", "turnover": "string", "brief": "string"}],
            "sections": [{"title": "string", "body": "string"}],
            "sources": [{"title": "string", "source_name": "string", "url": "https://...", "published_at": "string"}],
            "risk_factors": ["string"],
            "risk_level": "low|medium|high",
            "compliance_note": "string",
        }

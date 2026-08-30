from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.agents.unified_client import create_agent_client
from app.compliance.guard import DISCLAIMER, review_text, soften_compliance_risk
from app.services.account_service import account_service
from app.services.market_chart_service import market_chart_service
from app.services.stock_data_service import stock_data_service
from app.services.stock_report_quality import publish_stock_report, sanitize_public_stock_report


class StockAnalysisService:
    WORKERS = 2
    CACHE_SECONDS = 600

    def __init__(self, content_service) -> None:
        self._content_service = content_service
        path = Path(__file__).resolve().parents[2] / "data" / "app.sqlite3"
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self._workers: list[asyncio.Task] = []
        self._stopping = asyncio.Event()
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS stock_bases (
                    id TEXT PRIMARY KEY, cache_key TEXT NOT NULL, stock_code TEXT NOT NULL,
                    stock_name TEXT NOT NULL, market TEXT NOT NULL, status TEXT NOT NULL,
                    payload TEXT, compliance_status TEXT, error TEXT, retry_count INTEGER NOT NULL DEFAULT 0,
                    created_ts REAL NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_stock_bases_cache ON stock_bases(cache_key, created_ts);
                CREATE TABLE IF NOT EXISTS stock_jobs (
                    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, base_id TEXT NOT NULL,
                    stock_code TEXT NOT NULL, stock_name TEXT NOT NULL, market TEXT NOT NULL,
                    position_percent INTEGER NOT NULL, profit_loss_percent INTEGER NOT NULL,
                    status TEXT NOT NULL, report_id TEXT, error TEXT, retry_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_stock_jobs_user ON stock_jobs(user_id, created_at);
                CREATE TABLE IF NOT EXISTS stock_reports (
                    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, job_id TEXT UNIQUE NOT NULL,
                    base_id TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS stock_masters (
                    master_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, skill_name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '', prompt_profile TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1, sort_order INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS stock_master_reviews (
                    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, job_id TEXT NOT NULL,
                    report_id TEXT NOT NULL, master_id TEXT NOT NULL, master_name_snapshot TEXT NOT NULL,
                    skill_name_snapshot TEXT NOT NULL, skill_status TEXT NOT NULL DEFAULT 'queued',
                    status TEXT NOT NULL DEFAULT 'queued', payload TEXT, raw_payload TEXT,
                    error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    progress_stage TEXT NOT NULL DEFAULT 'queued',
                    progress_percent INTEGER NOT NULL DEFAULT 5,
                    progress_message TEXT NOT NULL DEFAULT '等待点评任务',
                    started_at TEXT,
                    heartbeat_at TEXT,
                    UNIQUE(user_id, report_id, master_id)
                );
                CREATE TABLE IF NOT EXISTS stock_schema_meta (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                """
            )
            job_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(stock_jobs)").fetchall()}
            for name, definition in {
                "personalization_status": "TEXT NOT NULL DEFAULT 'not_requested'",
                "personalization_error": "TEXT",
                "personalization_retry_count": "INTEGER NOT NULL DEFAULT 0",
                "deleted_at": "TEXT",
                "progress_stage": "TEXT NOT NULL DEFAULT 'queued'",
                "progress_percent": "INTEGER NOT NULL DEFAULT 5",
                "progress_message": "TEXT NOT NULL DEFAULT '等待分析资源'",
                "started_at": "TEXT",
                "heartbeat_at": "TEXT",
            }.items():
                if name not in job_columns:
                    self._conn.execute(f"ALTER TABLE stock_jobs ADD COLUMN {name} {definition}")
            review_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(stock_master_reviews)").fetchall()}
            for name, definition in {
                "progress_stage": "TEXT NOT NULL DEFAULT 'queued'",
                "progress_percent": "INTEGER NOT NULL DEFAULT 5",
                "progress_message": "TEXT NOT NULL DEFAULT '等待点评任务'",
                "started_at": "TEXT",
                "heartbeat_at": "TEXT",
            }.items():
                if name not in review_columns:
                    self._conn.execute(f"ALTER TABLE stock_master_reviews ADD COLUMN {name} {definition}")
            now = self._now().isoformat()
            defaults = [
                ("buffett", "巴菲特", "buffett", "长期价值、企业质量、护城河与安全边际", "请从企业质量、长期竞争力、资本回报和估值安全边际点评。"),
                ("duan_yongping", "段永平", "duan-yongping", "商业模式、企业文化、能力圈与长期主义", "请从商业模式、企业文化、管理层诚信和能力圈边界点评。"),
            ]
            for master_id, name, skill, description, profile in defaults:
                self._conn.execute("INSERT OR IGNORE INTO stock_masters VALUES (?,?,?,?,?,1,?, ?, ?)", (master_id, name, skill, description, profile, 10 if master_id == "buffett" else 20, now, now))
            # V3 intentionally starts with a clean report history. Keep the
            # master registry and all account/admin settings intact.
            migrated = self._conn.execute("SELECT value FROM stock_schema_meta WHERE key='stock_report_v3_reset'").fetchone()
            if not migrated:
                self._conn.execute("DELETE FROM stock_master_reviews")
                self._conn.execute("DELETE FROM stock_reports")
                self._conn.execute("DELETE FROM stock_jobs")
                self._conn.execute("DELETE FROM stock_bases")
                self._conn.execute("INSERT INTO stock_schema_meta(key,value) VALUES('stock_report_v3_reset',?)", (now,))
            self._conn.commit()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)

    @staticmethod
    def _progress_dict(row: sqlite3.Row, fallback_status: str) -> dict[str, Any]:
        status = str(row["status"] or fallback_status)
        terminal = status in {"completed", "needs_review", "partial", "failed"}
        stage = str(row["progress_stage"] or ("completed" if terminal else "queued"))
        if terminal and stage in {"", "queued", "running"}:
            stage = status
        default_message = {
            "queued": "等待分析资源",
            "running": "正在处理任务",
            "completed": "任务已完成",
            "needs_review": "报告已生成，等待复核",
            "partial": "内容已部分生成",
            "failed": "任务未完成",
        }.get(status, "正在处理任务")
        return {
            "stage": stage,
            "percent": 100 if terminal else max(5, min(95, int(row["progress_percent"] or 5))),
            "message": default_message if terminal and str(row["progress_message"] or "") in {"", "等待分析资源", "等待点评任务"} else str(row["progress_message"] or default_message),
            "started_at": row["started_at"],
            "heartbeat_at": row["heartbeat_at"] or row["updated_at"],
        }

    def _update_base_progress(self, base_id: str, stage: str, percent: int, message: str, *, status: str | None = None) -> None:
        now = self._now().isoformat()
        with self._lock:
            if status:
                self._conn.execute(
                    "UPDATE stock_bases SET status=?, updated_at=? WHERE id=?",
                    (status, now, base_id),
                )
                self._conn.execute(
                    "UPDATE stock_jobs SET status=?, progress_stage=?, progress_percent=?, progress_message=?, started_at=COALESCE(started_at, ?), heartbeat_at=?, updated_at=? WHERE base_id=? AND status IN ('queued','running')",
                    (status, stage, percent, message, now, now, now, base_id),
                )
            else:
                self._conn.execute(
                    "UPDATE stock_jobs SET progress_stage=?, progress_percent=?, progress_message=?, started_at=COALESCE(started_at, ?), heartbeat_at=?, updated_at=? WHERE base_id=? AND status IN ('queued','running')",
                    (stage, percent, message, now, now, now, base_id),
                )
            self._conn.commit()

    def _update_review_progress(self, review_id: str, stage: str, percent: int, message: str, *, status: str | None = None) -> None:
        now = self._now().isoformat()
        with self._lock:
            columns = "progress_stage=?,progress_percent=?,progress_message=?,started_at=COALESCE(started_at, ?),heartbeat_at=?,updated_at=?"
            params: list[Any] = [stage, percent, message, now, now, now]
            if status:
                columns = "status=?," + columns
                params.insert(0, status)
            params.append(review_id)
            self._conn.execute(f"UPDATE stock_master_reviews SET {columns} WHERE id=?", params)
            self._conn.commit()

    @staticmethod
    def _normalize_mcp_snapshot(data: dict[str, Any], source: str) -> dict[str, Any]:
        """Map provider-specific MCP fields into the website research contract."""
        def assign_if_missing(target: dict[str, Any], key: str, value: Any) -> None:
            if target.get(key) in (None, "") and value not in (None, ""):
                target[key] = value

        def pick(*keys):
            for key in keys:
                value = data.get(key)
                if value is not None:
                    return value
            return None

        market = dict(data.get("market_snapshot") or {})
        assign_if_missing(market, "last_price", pick("current_price", "price", "last", "last_close", "last_price"))
        assign_if_missing(market, "change_percent", pick("change_pct", "change_percent"))
        if market.get("turnover_amount") is None and market.get("turnover_amount_yi") is not None:
            market["turnover_amount"] = float(market["turnover_amount_yi"]) * 100000000
        assign_if_missing(market, "turnover_rate", pick("turnover_rate_pct", "turnover_rate"))
        if market.get("market_cap") in (None, "") and data.get("total_mv_yi") is not None:
            market["market_cap"] = float(data["total_mv_yi"]) * 100000000
        assign_if_missing(market, "data_as_of", data.get("data_as_of"))
        assign_if_missing(market, "provider", source)
        market["available"] = bool(market.get("last_price") is not None)

        fundamentals = dict(
            data.get("fundamentals")
            or data.get("financial_metrics")
            or data.get("fundamental_metrics")
            or {}
        )
        profitability = fundamentals.get("profitability_ttm") or fundamentals.get("profitability") or {}
        growth = fundamentals.get("growth_ttm") or fundamentals.get("growth") or {}
        assign_if_missing(fundamentals, "revenue_yoy", pick("revenue_yoy") or growth.get("revenue_yoy"))
        assign_if_missing(fundamentals, "profit_yoy", pick("profit_yoy", "netprofit_yoy") or growth.get("profit_yoy"))
        assign_if_missing(fundamentals, "gross_margin", pick("gross_margin") or profitability.get("gross_margin_pct"))
        assign_if_missing(fundamentals, "operating_margin", pick("operating_margin") or profitability.get("operating_margin_pct"))
        assign_if_missing(fundamentals, "net_margin", pick("net_margin") or profitability.get("net_margin_pct"))
        assign_if_missing(fundamentals, "roe", pick("roe") or profitability.get("roe_pct"))
        assign_if_missing(fundamentals, "roa", pick("roa") or profitability.get("roa_pct"))
        assign_if_missing(fundamentals, "roic", pick("roic") or profitability.get("roic_pct"))
        assign_if_missing(fundamentals, "debt_to_assets", pick("debt_to_assets") or fundamentals.get("debt_to_assets_pct"))
        assign_if_missing(fundamentals, "operating_cashflow_yoy", pick("operating_cashflow_yoy") or growth.get("operating_cashflow_yoy"))
        assign_if_missing(fundamentals, "provider", source)
        assign_if_missing(fundamentals, "data_as_of", data.get("data_as_of"))
        valuation = dict(data.get("valuation") or data.get("valuation_metrics") or fundamentals.get("valuation") or {})
        if valuation.get("pb") in (None, "") and valuation.get("pb_ttm") is not None:
            valuation["pb"] = valuation["pb_ttm"]
        assign_if_missing(valuation, "provider", source)
        assign_if_missing(valuation, "data_as_of", data.get("data_as_of"))
        valuation["available"] = bool(valuation.get("pe_ttm") is not None or valuation.get("pb") is not None or valuation.get("ps_ttm") is not None)
        fundamentals["valuation"] = valuation
        # Valuation-only and score-only MCP responses are still valid
        # financial evidence. Compute availability only after the nested
        # valuation envelope has been normalized.
        fundamentals["available"] = bool(
            fundamentals.get("available")
            or profitability
            or growth
            or valuation.get("available")
            or fundamentals.get("score")
            or any(fundamentals.get(key) is not None for key in (
                "revenue_yoy", "profit_yoy", "gross_margin", "operating_margin",
                "net_margin", "roe", "roa", "roic", "debt_to_assets",
                "operating_cashflow_yoy",
            ))
        )

        events = data.get("event_timeline") or data.get("events") or []
        if isinstance(events, dict):
            events = [
                {"date": item.get("date"), "type": "disclosure", "title": item.get("title"), "summary": item.get("summary") or item.get("sentiment") or "", "source_url": item.get("url")}
                for item in (events.get("announcements") or [])
                if isinstance(item, dict)
            ] + [
                {"date": item.get("date"), "type": "watch", "title": item.get("title"), "summary": item.get("summary") or item.get("sentiment") or "", "source_url": item.get("url")}
                for item in (events.get("news") or [])
                if isinstance(item, dict)
            ]
        if not events:
            events = [
                {"date": item.get("date") or item.get("published_at"), "type": "disclosure", "title": item.get("title"), "summary": item.get("summary") or "", "source_url": item.get("url") or item.get("source_url")}
                for item in (data.get("announcements") or [])
                if isinstance(item, dict)
            ] + [
                {"date": item.get("date") or item.get("published_at"), "type": "watch", "title": item.get("title"), "summary": item.get("summary") or "", "source_url": item.get("url") or item.get("source_url")}
                for item in (data.get("news") or [])
                if isinstance(item, dict)
            ]
        sources = [item for item in (data.get("sources") or []) if isinstance(item, dict)]
        known_urls = {str(item.get("url") or item.get("source_url") or "") for item in sources}
        for event in events:
            if not isinstance(event, dict):
                continue
            url = str(event.get("source_url") or event.get("url") or "")
            if url.startswith(("http://", "https://")) and url not in known_urls:
                sources.append({"title": event.get("title") or "公司事件", "source_name": source, "url": url, "published_at": event.get("date") or data.get("data_as_of") or ""})
                known_urls.add(url)
        known = {"source", "data_as_of", "agent_status", "market_snapshot", "company_profile", "company", "company_overview", "profile", "fundamentals", "financial_metrics", "fundamental_metrics", "valuation", "valuation_metrics", "capital_flow", "fund_flow", "funds", "institutional_view", "institution_ratings", "ratings", "event_timeline", "events", "announcements", "news", "sources", "available", "error", "a_data_fallback_enabled"}
        # Preserve provider-specific fields. They remain facts with their
        # provenance, and the UI can display them without waiting for a new
        # website-wide field mapping.
        raw_fields = {key: value for key, value in data.items() if key not in known and value not in (None, "", [], {})}
        company_profile = data.get("company_profile") or data.get("company") or data.get("company_overview") or data.get("profile") or {}
        if isinstance(company_profile, dict):
            company_profile.setdefault("provider", source)
            company_profile.setdefault("data_as_of", data.get("data_as_of"))
            company_profile["available"] = bool(company_profile.get("available") or any(value not in (None, "", [], {}) for key, value in company_profile.items() if key not in {"available", "provider", "data_as_of", "reason"}))
        capital_flow = data.get("capital_flow") or data.get("fund_flow") or data.get("funds") or {"available": False, "reason": "当前 MCP 未返回标准化资金流字段。"}
        institutional_view = data.get("institutional_view") or data.get("institution_ratings") or data.get("ratings") or {"available": False, "reason": "当前 MCP 未返回标准化机构评级字段。"}
        return {"market_snapshot": market, "company_profile": company_profile, "fundamentals": fundamentals, "capital_flow": capital_flow, "institutional_view": institutional_view, "event_timeline": events[:20], "sources": sources, "mcp_research": {"enabled": True, "source": source, "status": "available", "data_as_of": data.get("data_as_of"), "agent_status": data.get("agent_status"), "raw_fields": raw_fields}}

    @staticmethod
    def _has_mcp_evidence(data: Any) -> bool:
        """Keep partial MCP envelopes instead of dropping the whole result."""
        if not isinstance(data, dict):
            return bool(data)
        module_keys = (
            "market_snapshot", "company_profile", "company", "profile",
            "fundamentals", "financial_metrics", "fundamental_metrics",
            "valuation", "valuation_metrics", "capital_flow", "fund_flow",
            "funds", "institutional_view", "institution_ratings", "ratings",
            "event_timeline", "events", "announcements", "news", "sources",
        )
        for key in module_keys:
            value = data.get(key)
            if value in (None, "", [], {}):
                continue
            if isinstance(value, dict):
                if value.get("available") is False:
                    meaningful = {name: item for name, item in value.items() if name not in {"available", "reason", "provider", "data_as_of"}}
                    if not any(item not in (None, "", [], {}) for item in meaningful.values()):
                        continue
            return True
        # Some MCPs return normalized scalar fields at the top level.
        return any(data.get(key) not in (None, "", [], {}) for key in ("current_price", "price", "revenue_yoy", "profit_yoy", "pe_ttm", "pb"))

    @staticmethod
    def _enrich_research_data(data: dict[str, Any], provider: str | None = None) -> dict[str, Any]:
        """Flatten common MCP shapes so every provider feeds the same report/UI contract."""
        def first(*values):
            return next((value for value in values if value is not None and value != ""), None)

        def as_number(value):
            try:
                return float(value) if value is not None and value != "" else None
            except (TypeError, ValueError):
                return None

        market = data.setdefault("market_snapshot", {})
        if not isinstance(market, dict):
            market = data["market_snapshot"] = {}
        quote = market.get("quote") if isinstance(market.get("quote"), dict) else {}
        market["last_price"] = first(market.get("last_price"), market.get("current_price"), market.get("last_close"), market.get("last"), market.get("price"), quote.get("last_price"), quote.get("last"), quote.get("close"))
        market["change_percent"] = first(market.get("change_percent"), market.get("change_pct"), quote.get("change_percent"), quote.get("change_pct"))
        market["turnover_amount"] = first(market.get("turnover_amount"), market.get("turnover_amount_yuan"), market.get("amount_yuan"), quote.get("turnover_amount"))
        if market.get("turnover_amount") is None and market.get("turnover_amount_yi") is not None:
            market["turnover_amount"] = as_number(market.get("turnover_amount_yi")) * 100000000
        market["turnover_rate"] = first(market.get("turnover_rate"), market.get("turnover_rate_pct"), quote.get("turnover_rate"))
        market["market_cap"] = first(market.get("market_cap"), market.get("total_mktcap_yuan"), market.get("total_mv"))
        if market.get("market_cap") is None and market.get("total_mv_yi") is not None:
            market["market_cap"] = as_number(market.get("total_mv_yi")) * 100000000
        # Older reports may have an empty quote envelope while their verified
        # OHLCV series still contains the latest close. Recover only facts
        # derivable from that series; never infer valuation fields here.
        candles = data.get("technical", {}).get("candles") if isinstance(data.get("technical"), dict) else None
        if isinstance(candles, list) and candles:
            latest = candles[-1] if isinstance(candles[-1], dict) else {}
            previous = candles[-2] if len(candles) > 1 and isinstance(candles[-2], dict) else {}
            market["last_price"] = first(market.get("last_price"), latest.get("close"), latest.get("last_price"))
            market["change_percent"] = first(market.get("change_percent"), latest.get("change_percent"), latest.get("pct_chg"))
            market["turnover_amount"] = first(market.get("turnover_amount"), latest.get("amount"))
            market["data_as_of"] = first(market.get("data_as_of"), latest.get("date"))
        market["available"] = bool(market.get("available") or market.get("last_price") is not None)

        fundamentals = data.setdefault("fundamentals", {})
        if not isinstance(fundamentals, dict):
            fundamentals = data["fundamentals"] = {}
        profitability = fundamentals.get("profitability") or fundamentals.get("profitability_ttm") or {}
        growth = fundamentals.get("growth") or fundamentals.get("growth_ttm") or {}
        strength = fundamentals.get("strength") or fundamentals.get("financial_strength") or {}
        for key, values in {
            "revenue_yoy": (fundamentals.get("revenue_yoy"), growth.get("revenue_yoy"), growth.get("revenue_growth_pct")),
            "profit_yoy": (fundamentals.get("profit_yoy"), fundamentals.get("netprofit_yoy"), growth.get("profit_yoy"), growth.get("net_profit_growth_pct")),
            "gross_margin": (fundamentals.get("gross_margin"), profitability.get("gross_margin_pct")),
            "operating_margin": (fundamentals.get("operating_margin"), profitability.get("operating_margin_pct")),
            "net_margin": (fundamentals.get("net_margin"), profitability.get("net_margin_pct")),
            "roe": (fundamentals.get("roe"), profitability.get("roe_pct")),
            "roa": (fundamentals.get("roa"), profitability.get("roa_pct")),
            "roic": (fundamentals.get("roic"), profitability.get("roic_pct")),
            "eps_growth": (fundamentals.get("eps_growth"), growth.get("eps_growth_3y_pct")),
            "equity_ratio": (fundamentals.get("equity_ratio"), strength.get("equity_ratio_pct")),
            "cash_to_debt": (fundamentals.get("cash_to_debt"), strength.get("cash_to_debt_pct")),
        }.items():
            fundamentals[key] = first(*values)
        valuation = fundamentals.setdefault("valuation", {})
        if not isinstance(valuation, dict):
            valuation = fundamentals["valuation"] = {}
        metrics = valuation.get("metrics") if isinstance(valuation.get("metrics"), dict) else {}
        for key, aliases in {"pe_ttm": ("pe_ttm", "pe"), "pe_forward": ("pe_forward",), "pb": ("pb", "pb_ttm"), "ps_ttm": ("ps_ttm", "ps"), "peg": ("peg",), "ev_ebitda": ("ev_ebitda",), "dividend_yield": ("dividend_yield", "dividend_yield_pct")}.items():
            valuation[key] = first(valuation.get(key), *(metrics.get(alias) for alias in aliases))
        valuation["available"] = bool(valuation.get("available") or any(valuation.get(key) is not None for key in ("pe_ttm", "pb", "ps_ttm", "ev_ebitda")))
        fundamentals["available"] = bool(
            fundamentals.get("available")
            or profitability
            or growth
            or strength
            or valuation.get("available")
            or fundamentals.get("score")
            or any(fundamentals.get(key) is not None for key in (
                "revenue_yoy", "profit_yoy", "gross_margin", "operating_margin",
                "net_margin", "roe", "roa", "roic", "eps_growth",
                "equity_ratio", "cash_to_debt",
            ))
        )
        warnings = data.setdefault("quality_warnings", [])
        if as_number(valuation.get("pe_ttm")) is not None and as_number(valuation.get("pe_ttm")) > 1000:
            warnings.append("PE(TTM) 极端高值，可能因盈利基数过低，暂不作为正常估值比较。")
        if as_number(valuation.get("ev_ebitda")) is not None and as_number(valuation.get("ev_ebitda")) < 0:
            warnings.append("EV/EBITDA 为负，估值口径需要结合现金流和盈利质量复核。")

        capital = data.setdefault("capital_flow", {})
        if not isinstance(capital, dict):
            capital = data["capital_flow"] = {}
        capital["main_net_inflow"] = first(capital.get("main_net_inflow"), capital.get("main_force_net_inflow_yi"))
        if not capital.get("block_trades") and capital.get("block_trade"):
            capital["block_trades"] = [capital["block_trade"]]
        margin = capital.get("margin") if isinstance(capital.get("margin"), dict) else {}
        capital["margin_balance"] = first(capital.get("margin_balance"), margin.get("financing_balance_yi"))
        capital["direct_data"] = bool(capital.get("main_net_inflow") is not None or capital.get("margin_balance") is not None)
        capital["available"] = bool(capital.get("available") or capital.get("direct_data") or capital.get("block_trades") or capital.get("shareholder_change") or capital.get("proxies_from_news"))
        if capital.get("available") and not capital.get("direct_data"):
            capital["note"] = capital.get("note") or "仅含大宗交易、股东变动或新闻间接证据，不等同于主力资金净流入。"

        institutional = data.setdefault("institutional_view", {})
        if not isinstance(institutional, dict):
            institutional = data["institutional_view"] = {}
        ratings = institutional.get("rating_summary") if isinstance(institutional.get("rating_summary"), dict) else {}
        institutional["coverage_count"] = first(institutional.get("coverage_count"), ratings.get("count"), ratings.get("total"))
        institutional["buy_count"] = first(institutional.get("buy_count"), ratings.get("买入"), ratings.get("买入/强推"))
        institutional["overweight_count"] = first(institutional.get("overweight_count"), ratings.get("增持"))
        institutional["neutral_count"] = first(institutional.get("neutral_count"), ratings.get("持有"), ratings.get("中性"))
        reports = [item for item in (institutional.get("latest_reports") or institutional.get("recent_ratings") or []) if isinstance(item, dict)]
        targets = [as_number(item.get("target_price")) for item in reports]
        targets = [value for value in targets if value is not None and value > 0]
        if targets:
            institutional["target_price_low"] = min(targets)
            institutional["target_price_high"] = max(targets)
            institutional["target_price_average"] = round(sum(targets) / len(targets), 2)
        institutional["available"] = bool(institutional.get("available") or ratings or reports or institutional.get("consensus"))

        modules = data.setdefault("data_modules", {})
        modules["fundamentals"] = "available" if fundamentals.get("available") else modules.get("fundamentals", "unavailable")
        modules["capital_flow"] = "available" if capital.get("available") else modules.get("capital_flow", "unavailable")
        modules["institutional"] = "available" if institutional.get("available") else modules.get("institutional", "unavailable")
        modules["events"] = "available" if data.get("event_timeline") else modules.get("events", "agent")
        available_count = sum(modules.get(key) == "available" for key in ("market", "technical", "fundamentals", "capital_flow", "institutional", "events"))
        scores = data.setdefault("scores", {})
        scores["coverage_percent"] = round(available_count / 6 * 100)
        scores["missing_modules"] = [key for key in ("market", "technical", "fundamentals", "capital_flow", "institutional", "events") if modules.get(key) != "available"]
        existing_dimensions = {item.get("key"): item for item in scores.get("dimensions", []) if isinstance(item, dict) and item.get("key")}
        dimensions: list[dict[str, Any]] = []
        if modules.get("technical") == "available":
            dimensions.append(existing_dimensions.get("technical", {"key": "technical", "label": "技术面", "score": 50}))
        if fundamentals.get("available"):
            finance_score = (fundamentals.get("composite_score") or {}).get("finance") if isinstance(fundamentals.get("composite_score"), dict) else None
            dimensions.append({"key": "fundamentals", "label": "基本面", "score": round(float(finance_score)) if as_number(finance_score) is not None else 50})
        if valuation.get("available"):
            value_score = valuation.get("master_value_score")
            dimensions.append({"key": "valuation", "label": "估值", "score": round(float(value_score)) if as_number(value_score) is not None else 50})
        if capital.get("available"):
            dimensions.append({"key": "capital_flow", "label": "资金筹码", "score": 55 if capital.get("direct_data") else 45})
        if institutional.get("available"):
            dimensions.append({"key": "institutional", "label": "机构预期", "score": 50})
        if modules.get("events") == "available":
            dimensions.append({"key": "events", "label": "事件研究", "score": 50})
        scores["dimensions"] = dimensions
        scores["available"] = len(dimensions) >= 3
        if dimensions:
            scores["score"] = round(sum(float(item["score"]) for item in dimensions) / len(dimensions))
        return data

    @staticmethod
    def _canonical_stock(value: str) -> tuple[str, str]:
        text = value.strip().upper()
        if not text or len(text) > 24:
            raise ValueError("请输入有效的股票代码或名称")
        aliases = {"贵州茅台": ("600519", "贵州茅台"), "平安银行": ("000001", "平安银行"), "宁德时代": ("300750", "宁德时代")}
        if text in aliases:
            return aliases[text]
        if text.isdigit() and len(text) == 6:
            return text, text
        return text, value.strip()

    def _recent_agent_evidence(self, stock_code: str, exclude_base_id: str) -> dict[str, Any]:
        """Reuse recent source-backed research only when a new agent run fails."""
        cutoff = (self._now() - timedelta(days=14)).isoformat()
        with self._lock:
            rows = self._conn.execute(
                """SELECT payload, updated_at FROM stock_bases
                   WHERE stock_code = ? AND id != ? AND status = 'completed'
                     AND updated_at >= ? AND payload IS NOT NULL
                   ORDER BY updated_at DESC LIMIT 4""",
                (stock_code, exclude_base_id, cutoff),
            ).fetchall()
        for row in rows:
            try:
                payload = json.loads(row["payload"])
            except (TypeError, json.JSONDecodeError):
                continue
            sources, source_titles = [], set()
            for item in payload.get("sources") or []:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or item.get("source_url") or "").strip()
                title = str(item.get("title") or "").strip()
                if not title or not url.startswith(("https://", "http://")):
                    continue
                sources.append({**item, "title": title[:180], "url": url})
                source_titles.add(title[:180])
            if not sources:
                continue
            blocks = []
            for item in payload.get("blocks") or payload.get("report_blocks") or []:
                if not isinstance(item, dict):
                    continue
                body = str(item.get("body") or item.get("content") or "").strip()
                title = str(item.get("title") or "研究要点").strip()
                if len(body) < 40 or "数据暂未接入" in body or "等待智能体 MCP" in body:
                    continue
                # Historical agent reports sometimes store MCP evidence IDs
                # rather than the display title in `sources`. Keep the
                # readable fact block, but expose only references that can be
                # matched to a direct saved URL instead of inventing a link.
                refs = [str(ref)[:180] for ref in (item.get("evidence_refs") or []) if str(ref)[:180] in source_titles]
                blocks.append({
                    "type": str(item.get("type") or "narrative")[:24],
                    "title": title[:80],
                    "body": body[:8000],
                    "content": item.get("content") if item.get("content") not in (None, "") else body[:8000],
                    "evidence_refs": refs[:6],
                    "confidence": "supported",
                })
            if blocks:
                return {"blocks": blocks[:24], "sources": sources[:12], "as_of": row["updated_at"]}
        return {}

    @staticmethod
    def _merge_cached_agent_evidence(raw: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
        """Attach prior source-backed blocks to a current factual fallback."""
        if not evidence.get("blocks"):
            return raw
        merged = dict(raw)
        source_by_url = {
            str(item.get("url") or item.get("source_url") or ""): item
            for item in (merged.get("sources") or []) if isinstance(item, dict)
        }
        for item in evidence.get("sources") or []:
            if isinstance(item, dict):
                source_by_url.setdefault(str(item.get("url") or ""), item)
        cached_blocks = list(evidence.get("blocks") or [])
        placeholder_markers = (
            "等待智能体 MCP", "公司概况将由智能体 MCP", "暂未返回可核验字段",
            "当前没有可直接展示的事件时间线", "机构评级、一致预期和目标价需要授权数据源",
        )
        current_blocks = [
            item for item in (merged.get("blocks") or [])
            if isinstance(item, dict) and not any(marker in str(item.get("body") or item.get("content") or "") for marker in placeholder_markers)
        ]
        merged["blocks"] = cached_blocks + current_blocks
        merged["sections"] = [
            {"title": item["title"], "body": item["body"], "evidence_refs": item.get("evidence_refs") or []}
            for item in cached_blocks
        ] + [
            item for item in (merged.get("sections") or [])
            if isinstance(item, dict) and not any(marker in str(item.get("body") or "") for marker in placeholder_markers)
        ]
        merged["sources"] = list(source_by_url.values())[:12]
        merged["status"] = "partial"
        merged["report_recovered"] = False
        merged["report_mode"] = "partial"
        merged["recovery_note"] = "本次智能体采集未在时限内完成；已展示该股票近 14 天内带直接来源的研究证据，实时行情与技术指标仍以本次数据为准。"
        return merged

    def start(self) -> None:
        if self._workers:
            return
        self._stopping.clear()
        stale_before = (self._now().timestamp() - 8 * 60)
        with self._lock:
            now = self._now().isoformat()
            # API startup means no worker from the previous process is alive.
            # Reset every running base, not only old ones, otherwise a recent
            # base can remain running while all its followers stay queued.
            stale_bases = self._conn.execute("SELECT id FROM stock_bases WHERE status = 'running'", ()).fetchall()
            stale_ids = [row["id"] for row in stale_bases]
            if stale_ids:
                placeholders = ",".join("?" for _ in stale_ids)
                self._conn.execute(f"UPDATE stock_bases SET status = 'queued', error = '任务超时后自动重试', updated_at = ? WHERE id IN ({placeholders})", [now, *stale_ids])
                self._conn.execute(f"UPDATE stock_jobs SET status = 'queued', error = '任务超时后自动重试', updated_at = ? WHERE base_id IN ({placeholders}) AND status = 'running'", [now, *stale_ids])
            self._conn.execute("UPDATE stock_jobs SET status = 'queued', updated_at = ? WHERE status = 'running'", (now,))
            self._conn.execute("UPDATE stock_bases SET status = 'queued', error = '服务重启后自动恢复', updated_at = ? WHERE status = 'running'", (now,))
            rows = self._conn.execute("SELECT DISTINCT base_id FROM stock_jobs WHERE status = 'queued' ORDER BY updated_at DESC").fetchall()
            personal_rows = self._conn.execute("SELECT id FROM stock_jobs WHERE personalization_status = 'queued'").fetchall()
            self._conn.execute("UPDATE stock_master_reviews SET status='queued',progress_stage='queued',progress_percent=5,progress_message='服务重启后已恢复排队',heartbeat_at=?,updated_at=? WHERE status='running'", (now, now))
            master_rows = self._conn.execute("SELECT id FROM stock_master_reviews WHERE status = 'queued' ORDER BY updated_at DESC").fetchall()
            self._conn.commit()
        for row in rows:
            self._queue.put_nowait(("base", row["base_id"]))
        for row in personal_rows:
            self._queue.put_nowait(("personal", row["id"]))
        for row in master_rows:
            self._queue.put_nowait(("master", row["id"]))
        self._workers = [asyncio.create_task(self._worker_loop()) for _ in range(self.WORKERS)]

    async def stop(self) -> None:
        self._stopping.set()
        for _ in self._workers:
            self._queue.put_nowait(("", ""))
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers = []

    async def _worker_loop(self) -> None:
        while not self._stopping.is_set():
            kind, item_id = await self._queue.get()
            try:
                try:
                    if kind == "base":
                        await self._process_base(item_id)
                    elif kind == "personal":
                        await self._process_personalization(item_id)
                    elif kind == "master":
                        await self._process_master_review(item_id)
                except Exception as exc:
                    # Keep one malformed task from terminating the worker.
                    if kind == "base":
                        error_message = str(exc).strip() or exc.__class__.__name__
                        with self._lock:
                            now = self._now().isoformat()
                            self._conn.execute("UPDATE stock_bases SET status='failed', error=?, updated_at=? WHERE id=?", (error_message[:300], now, item_id))
                            self._conn.execute("UPDATE stock_jobs SET status='failed',error=?,progress_stage='failed',progress_percent=100,progress_message='研究正文未完成，可重新分析',heartbeat_at=?,updated_at=? WHERE base_id=? AND status IN ('queued','running')", (error_message[:300], now, now, item_id))
                            self._conn.commit()
            finally:
                self._queue.task_done()

    async def create_job(self, user: dict[str, Any], stock_input: str, market: str, position_percent: int, profit_loss_percent: int, consume_quota: bool = True, personalized: bool | None = None) -> dict[str, Any]:
        stock_code, stock_name = await stock_data_service.resolve_stock(stock_input)
        if market != "CN":
            raise ValueError("第一版仅支持 A 股")
        if consume_quota and not account_service.consume_quota(user):
            raise PermissionError("注册赠送的个股分析次数已用完，请充值开通付费会员后继续使用")
        is_paid = bool(user.get("is_paid"))
        access = account_service.personalization_access(user)
        eligible_for_personalization = is_paid or bool(access["trial_available"])
        # Older callers did not send this flag and retain the prior behavior.
        # The website sends false unless the member explicitly opts in.
        use_personalization = eligible_for_personalization and personalized is not False
        position_percent = max(0, min(100, int(position_percent))) if use_personalization else 0
        profit_loss_percent = max(-100, min(300, int(profit_loss_percent))) if use_personalization else 0
        if not is_paid and use_personalization:
            account_service.consume_personalization_trial(user)
        if False:
            raise PermissionError("今日个股分析额度已用完")
        now = self._now()
        cache_key = f"{market}:{stock_code}"
        with self._lock:
            # V2 intentionally creates an independent research session for
            # every explicit submission. The market-data service keeps its
            # own short-lived quote/K-line cache, but AI conclusions and
            # sources are never inherited from an earlier or concurrent job.
            base_id = str(uuid4())
            self._conn.execute(
                "INSERT INTO stock_bases VALUES (?, ?, ?, ?, ?, 'queued', NULL, NULL, NULL, 0, ?, ?)",
                (base_id, cache_key, stock_code, stock_name, market, now.timestamp(), now.isoformat()),
            )
            should_queue = True
            base_status = "queued"
            job_id = str(uuid4())
            status = "completed" if base_status == "completed" else ("needs_review" if base_status == "needs_review" else "queued")
            inherited_error = base["error"] if status == "needs_review" else None
            personalization_status = "queued" if use_personalization else "not_requested"
            self._conn.execute(
                "INSERT INTO stock_jobs (id,user_id,base_id,stock_code,stock_name,market,position_percent,profit_loss_percent,status,report_id,error,retry_count,created_at,updated_at,personalization_status,personalization_error,personalization_retry_count) VALUES (?,?,?,?,?,?,?,?,?,NULL,?,0,?,?,?,?,?)",
                (job_id, user["id"], base_id, stock_code, stock_name, market, position_percent, profit_loss_percent, status, inherited_error, now.isoformat(), now.isoformat(), personalization_status, None, 0),
            )
            self._conn.commit()
        if status == "completed":
            self._create_private_report(job_id)
            if personalization_status == "queued":
                self._enqueue_personalization(job_id)
        elif should_queue:
            self._enqueue_base(base_id)
        return self.get_job(user["id"], job_id)

    def _enqueue_base(self, base_id: str) -> None:
        """Queue a base once; duplicate followers share one research run."""
        self._queue.put_nowait(("base", base_id))

    def _enqueue_personalization(self, job_id: str) -> None:
        self._queue.put_nowait(("personal", job_id))

    def list_masters(self, include_disabled: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM stock_masters" + ("" if include_disabled else " WHERE enabled=1") + " ORDER BY sort_order, master_id"
        with self._lock:
            rows = self._conn.execute(query).fetchall()
        return [{"master_id": row["master_id"], "display_name": row["display_name"], "skill_name": row["skill_name"], "description": row["description"], "prompt_profile": row["prompt_profile"], "enabled": bool(row["enabled"]), "sort_order": row["sort_order"]} for row in rows]

    def upsert_master(self, payload: dict[str, Any], master_id: str | None = None) -> dict[str, Any]:
        master_id = master_id or str(payload.get("master_id") or "").strip().lower()
        if not master_id or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for char in master_id):
            raise ValueError("master_id 格式无效")
        name = str(payload.get("display_name") or "").strip()
        skill = str(payload.get("skill_name") or "").strip()
        if not name or not skill:
            raise ValueError("大师名称和 skill 名称不能为空")
        now = self._now().isoformat()
        with self._lock:
            self._conn.execute("INSERT INTO stock_masters(master_id,display_name,skill_name,description,prompt_profile,enabled,sort_order,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(master_id) DO UPDATE SET display_name=excluded.display_name,skill_name=excluded.skill_name,description=excluded.description,prompt_profile=excluded.prompt_profile,enabled=excluded.enabled,sort_order=excluded.sort_order,updated_at=excluded.updated_at", (master_id, name, skill, str(payload.get("description") or ""), str(payload.get("prompt_profile") or ""), int(bool(payload.get("enabled", True))), int(payload.get("sort_order") or 0), now, now))
            self._conn.commit()
        return next(item for item in self.list_masters(True) if item["master_id"] == master_id)

    def delete_master(self, master_id: str) -> None:
        with self._lock:
            if not self._conn.execute("SELECT 1 FROM stock_masters WHERE master_id=?", (master_id,)).fetchone():
                raise KeyError(master_id)
            self._conn.execute("UPDATE stock_masters SET enabled=0,updated_at=? WHERE master_id=?", (self._now().isoformat(), master_id))
            self._conn.commit()

    def create_master_review(self, user: dict[str, Any], report_id: str, master_id: str) -> dict[str, Any]:
        if not user.get("is_paid") and not user.get("is_admin"):
            raise PermissionError("请开通付费会员使用大师点评")
        with self._lock:
            master = self._conn.execute("SELECT * FROM stock_masters WHERE master_id=? AND enabled=1", (master_id,)).fetchone()
            report = self._conn.execute("SELECT * FROM stock_reports WHERE id=? AND user_id=?", (report_id, user["id"])).fetchone()
            if not master or not report:
                raise KeyError(report_id)
            existing = self._conn.execute("SELECT * FROM stock_master_reviews WHERE user_id=? AND report_id=? AND master_id=?", (user["id"], report_id, master_id)).fetchone()
            if existing and existing["status"] in {"queued", "running"}:
                return self._review_dict(existing)
            if not account_service.consume(user, "master_review"):
                raise PermissionError("今日大师点评次数已用完")
            review_id = str(uuid4())
            now = self._now().isoformat()
            try:
                if existing:
                    review_id = existing["id"]
                    self._conn.execute("UPDATE stock_master_reviews SET master_name_snapshot=?,skill_name_snapshot=?,skill_status='queued',status='queued',payload=NULL,raw_payload=NULL,error=NULL,progress_stage='queued',progress_percent=5,progress_message='等待点评任务',started_at=NULL,heartbeat_at=?,updated_at=? WHERE id=?", (master["display_name"], master["skill_name"], now, now, review_id))
                else:
                    self._conn.execute("INSERT INTO stock_master_reviews (id,user_id,job_id,report_id,master_id,master_name_snapshot,skill_name_snapshot,skill_status,status,payload,raw_payload,error,created_at,updated_at,progress_stage,progress_percent,progress_message,started_at,heartbeat_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (review_id, user["id"], report["job_id"], report_id, master["master_id"], master["display_name"], master["skill_name"], "queued", "queued", None, None, None, now, now, "queued", 5, "等待点评任务", None, now))
                self._conn.commit()
            except Exception:
                account_service.refund(user["id"], "master_review")
                raise
        self._queue.put_nowait(("master", review_id))
        return self._review_dict_by_id(review_id)

    def _review_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        payload = json.loads(row["payload"]) if row["payload"] else None
        raw_payload = json.loads(row["raw_payload"]) if row["raw_payload"] else None
        status = str(row["status"])
        content = payload.get("content") if isinstance(payload, dict) else None
        # Older Bridge failures were incorrectly stored as `partial` despite
        # carrying no user-facing body. Expose them as retryable failures.
        if status == "partial" and content in (None, "", [], {}):
            status = "failed"
        error = row["error"] or ("智能体未形成可展示正文，请重新生成点评。" if status == "failed" and content in (None, "", [], {}) else None)
        return {"review_id": row["id"], "report_id": row["report_id"], "master_id": row["master_id"], "master_name": row["master_name_snapshot"], "skill_name": row["skill_name_snapshot"], "skill_status": row["skill_status"], "status": status, "payload": payload, "raw_payload": raw_payload, "error": error, "created_at": row["created_at"], "updated_at": row["updated_at"], "progress": self._progress_dict(row, status)}

    def _review_dict_by_id(self, review_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM stock_master_reviews WHERE id=?", (review_id,)).fetchone()
        if not row: raise KeyError(review_id)
        return self._review_dict(row)

    def list_master_reviews(self, user_id: str, report_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM stock_master_reviews WHERE user_id=? AND report_id=? ORDER BY created_at DESC", (user_id, report_id)).fetchall()
        return [self._review_dict(row) for row in rows]

    async def _process_master_review(self, review_id: str) -> None:
        with self._lock:
            row = self._conn.execute("SELECT r.*, s.payload AS report_payload, m.prompt_profile FROM stock_master_reviews r JOIN stock_reports s ON s.id=r.report_id JOIN stock_masters m ON m.master_id=r.master_id WHERE r.id=?", (review_id,)).fetchone()
            if not row or row["status"] not in {"queued", "running"}: return
            now = self._now().isoformat()
            self._conn.execute("UPDATE stock_master_reviews SET status='running',progress_stage='loading_evidence',progress_percent=20,progress_message='正在读取基础报告与已核验证据',started_at=COALESCE(started_at, ?),heartbeat_at=?,updated_at=? WHERE id=?", (now, now, now, review_id)); self._conn.commit()
        try:
            report = json.loads(row["report_payload"] or "{}")
            context = self._master_review_context(report)
            cfg = self._content_service.get_agent_settings()
            # The Bridge gives master-framework tasks up to five minutes to
            # load a skill and produce its final response. The API client must
            # outlive that request, otherwise a valid Hermes result is lost
            # just before it can be normalized and persisted.
            client = create_agent_client(cfg, timeout_seconds=max(float(cfg.timeout_seconds), 390))
            self._update_review_progress(review_id, "applying_framework", 45, f"正在应用{row['master_name_snapshot']}投资框架")
            self._update_review_progress(review_id, "generating_review", 70, "正在生成点评内容")
            data = await client.run_task("stock_master_review", {"master": {"name": row["master_name_snapshot"], "skill_name": row["skill_name_snapshot"], "prompt_profile": row["prompt_profile"]}, "report": context}, {"status": "success|partial|failed", "title": "string", "content": "string|object|array", "sources": [], "compliance_note": "string"}, tools=[row["skill_name_snapshot"]], instructions=["这是投资框架点评，不代表相关人物本人观点。保留完整有价值内容，不要为了固定字段压缩正文。禁止直接买卖指令、目标价、止损价、收益承诺和具体调仓比例。"])
            raw = data.get("result") if isinstance(data.get("result"), dict) else data
            self._update_review_progress(review_id, "normalizing_review", 90, "正在整理点评并进行合规处理")
            payload = self._normalize_master_output(raw, row["master_name_snapshot"])
            compliance, _ = review_text([json.dumps(payload, ensure_ascii=False)])
            if compliance != "approved": payload = self._soften_personalization(payload)
            with self._lock:
                raw_agent_status = raw.get("agent_status") if isinstance(raw, dict) else None
                agent_status = str(raw_agent_status or (data.get("_agent_meta") or {}).get("agent_status") or "used")
                failure_statuses = ("no_agent_command", "_timeout", "_error:", "_invalid_json", "_nonzero:")
                failed_by_agent = any(marker in agent_status for marker in failure_statuses) or str(payload.get("status") or "").lower() == "failed"
                final_status = "failed" if failed_by_agent and not payload.get("content") else ("completed" if payload.get("content") else "partial")
                error = None if final_status != "failed" else "智能体服务未形成有效点评内容，请检查 Bridge 与 Hermes 连接后重试。"
                now = self._now().isoformat()
                self._conn.execute("UPDATE stock_master_reviews SET status=?,skill_status=?,payload=?,raw_payload=?,error=?,progress_stage=?,progress_percent=100,progress_message=?,heartbeat_at=?,updated_at=? WHERE id=?", (final_status, agent_status, json.dumps(payload, ensure_ascii=False), json.dumps(raw, ensure_ascii=False)[:120000], error, final_status, "点评已生成" if final_status == "completed" else ("点评未完成，请稍后重试" if final_status == "failed" else "点评已部分生成"), now, now, review_id)); self._conn.commit()
        except Exception as exc:
            error_message = str(exc).strip() or exc.__class__.__name__
            with self._lock:
                now = self._now().isoformat()
                self._conn.execute("UPDATE stock_master_reviews SET status='failed',skill_status='unavailable',error=?,progress_stage='failed',progress_percent=100,progress_message='点评未完成，请稍后重试',heartbeat_at=?,updated_at=? WHERE id=?", (error_message[:500], now, now, review_id)); self._conn.commit()

    @staticmethod
    def _master_review_context(report: dict[str, Any]) -> dict[str, Any]:
        """Build the evidence package consumed by a master-review session."""
        # V3's research_report is the complete public base analysis. A master
        # framework must read that primary artifact, not reconstruct it from
        # legacy abbreviated sections.
        fields = (
            "stock", "title", "summary", "research_report", "research_digest",
            "sections", "blocks", "market_snapshot", "technical", "fundamentals",
            "valuation", "capital_flow", "institutional_view", "event_timeline",
            "catalysts", "risk_factors", "sources",
        )
        return {key: report.get(key) for key in fields}

    @staticmethod
    def _normalize_master_output(raw: Any, master_name: str) -> dict[str, Any]:
        def unpack(value: Any, depth: int = 0) -> Any:
            if depth >= 4 or not isinstance(value, str):
                return value
            text = value.strip()
            if not text or text[0:1] not in {"{", "["}:
                return value
            try:
                decoded = json.loads(text)
            except (TypeError, ValueError, json.JSONDecodeError):
                return value
            if isinstance(decoded, dict):
                return unpack(decoded, depth + 1)
            return decoded

        if isinstance(raw, str):
            raw = unpack(raw)
            if isinstance(raw, str):
                return {"status": "partial", "title": f"{master_name}投资框架点评", "content": raw, "sources": [], "compliance_note": DISCLAIMER}
        if not isinstance(raw, dict):
            return {"status": "failed", "title": f"{master_name}投资框架点评", "content": "", "sources": [], "compliance_note": DISCLAIMER}
        current = unpack(raw)
        if not isinstance(current, dict):
            return {"status": "partial", "title": f"{master_name}投资框架点评", "content": current, "sources": [], "compliance_note": DISCLAIMER}
        for _ in range(4):
            nested = next((unpack(current.get(key)) for key in ("result", "output", "report", "data", "response") if isinstance(unpack(current.get(key)), dict)), None)
            if not nested: break
            current = nested
        content = next((unpack(current.get(key)) for key in ("content", "body", "answer", "analysis", "markdown", "text", "sections", "blocks") if current.get(key) not in (None, "", [], {})), "")
        if isinstance(content, dict):
            nested_content = next((content.get(key) for key in ("content", "body", "answer", "analysis", "markdown", "text", "sections", "blocks") if content.get(key) not in (None, "", [], {})), None)
            if nested_content is not None:
                content = unpack(nested_content)
        return {"status": str(current.get("status") or ("success" if content else "partial")), "title": str(current.get("title") or f"{master_name}投资框架点评"), "content": content, "sources": current.get("sources") if isinstance(current.get("sources"), list) else [], "compliance_note": str(current.get("compliance_note") or DISCLAIMER), "extensions": {key: value for key, value in current.items() if key not in {"status", "title", "content", "body", "answer", "analysis", "markdown", "text", "sections", "blocks", "sources", "compliance_note"}}}

    async def create_admin_job(self, stock_input: str) -> dict[str, Any]:
        user = account_service.system_test_user()
        return await self.create_job(user, stock_input, "CN", 0, 0, consume_quota=False)

    async def _process_base(self, base_id: str) -> None:
        """Run one V3 agent task and publish only a usable research memo."""
        with self._lock:
            base = self._conn.execute("SELECT * FROM stock_bases WHERE id = ?", (base_id,)).fetchone()
            if not base or base["status"] in {"completed", "needs_review", "failed"}:
                return
            now = self._now().isoformat()
            self._conn.execute("UPDATE stock_bases SET status='running', updated_at=? WHERE id=?", (now, base_id))
            self._conn.execute("UPDATE stock_jobs SET status='running',progress_stage='loading_data',progress_percent=15,progress_message='正在整理真实行情与技术数据',started_at=COALESCE(started_at, ?),heartbeat_at=?,updated_at=? WHERE base_id=? AND status='queued'", (now, now, now, base_id))
            self._conn.commit()
        try:
            # Allow the Bridge to recover a completed Dashboard answer after
            # the Hermes execution phase instead of cancelling it early.
            payload = await asyncio.wait_for(self._run_agent(dict(base)), timeout=900)
            research = payload.get("research_report") if isinstance(payload.get("research_report"), dict) else {}
            if not str(research.get("content") or "").strip():
                raise ValueError("智能体未形成可展示的研究正文")
            self._update_base_progress(base_id, "validating_report", 88, "正在准备展示完整研究报告")
            payload["research_report"] = research
            payload["research_digest"] = research
            status = "completed"
            payload["report_readiness"] = "readable"
            payload["review_status"] = "completed"
            payload["publish_status"] = "eligible"
            payload["compliance_findings"] = []
            self._update_base_progress(base_id, "saving_report", 95, "正在保存完整研究报告")
            with self._lock:
                now = self._now().isoformat()
                self._conn.execute("UPDATE stock_bases SET status=?,payload=?,compliance_status=?,error=NULL,updated_at=? WHERE id=?", (status, json.dumps(payload, ensure_ascii=False), "approved", now, base_id))
                self._conn.execute("UPDATE stock_jobs SET status=?,error=NULL,progress_stage=?,progress_percent=100,progress_message=?,heartbeat_at=?,updated_at=? WHERE base_id=? AND status IN ('queued','running')", (status, status, "报告已生成", now, now, base_id))
                self._conn.commit()
            with self._lock:
                jobs = self._conn.execute("SELECT id,personalization_status FROM stock_jobs WHERE base_id=? AND status IN ('completed','needs_review')", (base_id,)).fetchall()
            for job in jobs:
                self._create_private_report(job["id"])
                if job["personalization_status"] == "queued":
                    self._enqueue_personalization(job["id"])
        except Exception as exc:
            error = str(exc).strip() or exc.__class__.__name__
            with self._lock:
                now = self._now().isoformat()
                self._conn.execute("UPDATE stock_bases SET status='failed',error=?,updated_at=? WHERE id=?", (error[:300], now, base_id))
                self._conn.execute("UPDATE stock_jobs SET status='failed',error=?,progress_stage='failed',progress_percent=100,progress_message='研究正文未完成，可重新分析',heartbeat_at=?,updated_at=? WHERE base_id=? AND status IN ('queued','running')", (error[:300], now, now, base_id))
                self._conn.commit()

    async def _process_base_v2_retired(self, base_id: str) -> None:
        with self._lock:
            base = self._conn.execute("SELECT * FROM stock_bases WHERE id = ?", (base_id,)).fetchone()
            if not base or base["status"] in {"completed", "needs_review", "failed"}:
                return
            now = self._now().isoformat()
            self._conn.execute("UPDATE stock_bases SET status = 'running', updated_at = ? WHERE id = ?", (now, base_id))
            self._conn.execute("UPDATE stock_jobs SET status = 'running', progress_stage='loading_data', progress_percent=15, progress_message='正在整理行情与已核验数据', started_at=COALESCE(started_at, ?), heartbeat_at=?, updated_at=? WHERE base_id = ? AND status = 'queued'", (now, now, now, base_id))
            self._conn.commit()
        try:
            # A provider may hang before its own HTTP timeout is reached. Keep
            # the application worker bounded so other users are not blocked.
            # V2 deliberately uses one bounded research session. Market data
            # is collected locally; an agent timeout must not trigger a second
            # legacy collection/report chain.
            # A bounded evidence pass may run before the single research
            # session when local data has no company detail or events.
            payload = await asyncio.wait_for(self._run_agent(dict(base)), timeout=300)
            self._update_base_progress(base_id, "validating_report", 85, "正在校验研究内容并补全可用数据")
            # Recover safe, readable language first. A single model phrase
            # must not reduce an otherwise factual report to an opaque error.
            payload["title"] = soften_compliance_risk(str(payload["title"]))
            payload["summary"] = soften_compliance_risk(str(payload["summary"]))
            payload["sections"] = [{**section, "body": soften_compliance_risk(str(section.get("body") or ""))} for section in payload["sections"]]
            payload["risk_factors"] = [soften_compliance_risk(str(item)) for item in payload["risk_factors"]]
            compliance, hits = review_text([payload["title"], payload["summary"], *(section["body"] for section in payload["sections"]), *payload["risk_factors"]])
            source_count = len(payload.get("sources") or [])
            source_coverage = "sufficient" if source_count >= 2 else "limited"
            if source_coverage == "limited":
                hits = [*hits, "来源覆盖有限：当前直接来源不足 2 条"]
            # Source quantity affects the confidence cue and administrator
            # review, but never replaces a readable compliant report.
            status = "completed" if compliance == "approved" else "needs_review"
            payload["report_readiness"] = "readable" if payload.get("sections") or payload.get("market_snapshot", {}).get("available") else "incomplete"
            payload["review_status"] = "source_coverage_limited" if status == "completed" and source_coverage == "limited" else status
            payload["source_coverage"] = source_coverage
            payload["publish_status"] = "eligible" if status == "completed" else "manual_review_required"
            payload["compliance_findings"] = hits[:8]
            self._update_base_progress(base_id, "saving_report", 95, "正在保存报告并准备展示")
            error = "；".join(hits) if compliance != "approved" and hits else None
            with self._lock:
                self._conn.execute("UPDATE stock_bases SET status = ?, payload = ?, compliance_status = ?, error = ?, updated_at = ? WHERE id = ?", (status, json.dumps(payload, ensure_ascii=False), compliance, error, self._now().isoformat(), base_id))
                now = self._now().isoformat()
                self._conn.execute("UPDATE stock_jobs SET status = ?, error = ?, progress_stage=?, progress_percent=100, progress_message=?, heartbeat_at=?, updated_at = ? WHERE base_id = ? AND status IN ('queued', 'running')", (status, error, status, "报告已生成" if status == "completed" else "报告已生成，等待复核", now, now, base_id))
                self._conn.commit()
            if status in {"completed", "needs_review"}:
                with self._lock:
                    jobs = self._conn.execute("SELECT id, personalization_status FROM stock_jobs WHERE base_id = ? AND status IN ('completed', 'needs_review')", (base_id,)).fetchall()
                for job in jobs:
                    self._create_private_report(job["id"])
                    if job["personalization_status"] == "queued":
                        self._queue.put_nowait(("personal", job["id"]))
        except ValueError as exc:
            # Treat parse/contract failures like provider failures so the
            # factual-data recovery path still creates a readable report.
            raise RuntimeError(str(exc)) from exc
        except Exception as exc:
            error_message = str(exc).strip() or exc.__class__.__name__
            with self._lock:
                current = self._conn.execute("SELECT retry_count FROM stock_bases WHERE id = ?", (base_id,)).fetchone()
                retries = int(current["retry_count"]) if current else 1
                if retries < 1:
                    self._conn.execute("UPDATE stock_bases SET status = 'queued', retry_count = retry_count + 1, error = ?, updated_at = ? WHERE id = ?", (error_message[:300], self._now().isoformat(), base_id))
                    self._conn.execute("UPDATE stock_jobs SET status = 'queued', retry_count = retry_count + 1, error = ?, updated_at = ? WHERE base_id = ?", (error_message[:300], self._now().isoformat(), base_id))
                    self._conn.commit()
                    self._enqueue_base(base_id)
                    return
                # Never discard usable market data merely because the agent or
                # a provider timed out. Build a factual report as the final
                # recovery path; it remains needs_review when evidence is thin.
                self._conn.execute("UPDATE stock_bases SET status = 'needs_review', error = ?, updated_at = ? WHERE id = ?", (f"报告待补充：{error_message[:240]}", self._now().isoformat(), base_id))
                users = self._conn.execute("SELECT DISTINCT user_id FROM stock_jobs WHERE base_id = ?", (base_id,)).fetchall()
                self._conn.execute("UPDATE stock_jobs SET status = 'needs_review', error = ?, updated_at = ? WHERE base_id = ?", (f"报告待补充：{error_message[:240]}", self._now().isoformat(), base_id))
                self._conn.commit()
            try:
                research_data = await asyncio.wait_for(stock_data_service.get_research_data(base["stock_code"], base["stock_name"]), timeout=45)
            except Exception as recovery_exc:
                research_data = {"market_snapshot": {"available": False, "reason": f"数据恢复失败：{recovery_exc.__class__.__name__}"}, "technical": {"available": False, "reason": "数据恢复失败"}, "sources": []}
            fallback = self._verified_data_fallback(dict(base), research_data, error_message)
            with self._lock:
                self._conn.execute("UPDATE stock_bases SET payload = ?, compliance_status = 'needs_review', updated_at = ? WHERE id = ?", (json.dumps(fallback, ensure_ascii=False), self._now().isoformat(), base_id))
                self._conn.commit()
            for user in users:
                with self._lock:
                    jobs = self._conn.execute("SELECT id FROM stock_jobs WHERE base_id = ? AND user_id = ?", (base_id, user["user_id"])).fetchall()
                for job_row in jobs:
                    self._create_private_report(job_row["id"])
            # The user receives a readable needs_review report, so the
            # analysis attempt remains consumed. Refunds are reserved for
            # validation failures before a job is created.

    @staticmethod
    def _report_object(data: Any) -> dict[str, Any]:
        """Unwrap common agent envelopes without requiring one provider shape."""
        if isinstance(data, str):
            text = data.strip()
            if text:
                # Agents occasionally return a JSON document as a string or
                # wrap it in a short prose prefix/code fence. Recover the
                # largest JSON object/array before treating it as narrative.
                candidates = [text]
                if "```" in text:
                    candidates.extend(part.strip() for part in text.split("```") if part.strip())
                starts = [index for index in (text.find("{"), text.find("[")) if index >= 0]
                if starts:
                    candidates.append(text[min(starts):])
                    decoder = json.JSONDecoder()
                    for index in starts:
                        try:
                            parsed, _ = decoder.raw_decode(text[index:])
                            if isinstance(parsed, dict):
                                data = parsed
                                break
                        except (TypeError, ValueError, json.JSONDecodeError):
                            continue
                    if isinstance(data, dict):
                        return StockAnalysisService._report_object(data)
                for candidate in candidates:
                    try:
                        parsed = json.loads(candidate.removeprefix("json").strip())
                        if isinstance(parsed, dict):
                            data = parsed
                            break
                    except (TypeError, ValueError, json.JSONDecodeError):
                        continue
                else:
                    return {"content": text, "agent_raw_content": text}
        if not isinstance(data, dict):
            return {}
        current = data
        for _ in range(4):
            candidates = [current.get(key) for key in ("result", "report", "output", "data", "response")]
            nested = next((item for item in candidates if isinstance(item, dict)), None)
            if not nested or nested is current:
                break
            current = nested
        return current

    @classmethod
    def _normalize_blocks(cls, data: Any) -> list[dict[str, Any]]:
        raw = cls._report_object(data)
        values = None
        for key in ("blocks", "report_blocks", "sections", "report_sections", "chapters", "parts", "items"):
            candidate = raw.get(key)
            if isinstance(candidate, (list, dict)) and candidate:
                values = candidate
                break
        if isinstance(values, dict):
            values = [{"title": key, "content": value} for key, value in values.items()]
        if not isinstance(values, list):
            values = []
        allowed = {"narrative", "metrics", "table", "timeline", "comparison", "risk", "watchlist"}
        blocks: list[dict[str, Any]] = []
        for item in values:
            if not isinstance(item, dict):
                continue
            content = item.get("content")
            body = item.get("body") or item.get("text") or item.get("summary") or item.get("analysis") or item.get("description")
            if content is None:
                content = body
            if content in (None, "", [], {}):
                continue
            if not body:
                body = json.dumps(content, ensure_ascii=False) if isinstance(content, (dict, list)) else str(content)
            blocks.append({
                "type": str(item.get("type") or "narrative").lower() if str(item.get("type") or "narrative").lower() in allowed else "narrative",
                "title": str(item.get("title") or "研究要点").strip()[:80],
                "content": content,
                "body": str(body).strip()[:12000],
                "evidence_refs": [str(value)[:180] for value in (item.get("evidence_refs") or []) if str(value).strip()][:6],
                "confidence": str(item.get("confidence") or "supported")[:24],
            })
        return blocks[:24]

    @classmethod
    def _normalize_sections(cls, data: Any) -> list[dict[str, str]]:
        raw = cls._report_object(data)
        blocks = cls._normalize_blocks(raw)
        if blocks:
            return [{"title": item["title"], "body": item["body"], "evidence_refs": item["evidence_refs"]} for item in blocks]
        values = raw.get("sections")
        if not isinstance(values, list):
            for key in ("report_sections", "chapters", "items", "parts"):
                if isinstance(raw.get(key), list):
                    values = raw[key]
                    break
        sections: list[dict[str, str]] = []
        if isinstance(values, dict):
            values = [{"title": key, "body": value} for key, value in values.items()]
        if isinstance(values, list):
            for item in values:
                if isinstance(item, str) and item.strip():
                    sections.append({"title": "分析要点", "body": item.strip()[:6000]})
                elif isinstance(item, dict):
                    body = str(item.get("body") or item.get("content") or item.get("text") or item.get("summary") or "").strip()
                    title = str(item.get("title") or item.get("name") or item.get("heading") or "分析要点").strip()
                    if body:
                        sections.append({"title": title[:80], "body": body[:6000], "evidence_refs": [str(value)[:180] for value in (item.get("evidence_refs") or []) if str(value).strip()][:6]})
        if sections:
            return sections[:12]
        text = str(raw.get("body") or raw.get("content") or raw.get("markdown") or raw.get("report_text") or raw.get("analysis_text") or raw.get("analysis") or raw.get("answer") or raw.get("report") or "").strip()
        if text:
            import re
            matches = list(re.finditer(r"(?:^|\n)\s{0,3}#{1,4}\s+([^\n]+)\n([\s\S]*?)(?=\n\s{0,3}#{1,4}\s+|$)", text))
            if matches:
                return [{"title": m.group(1).strip()[:80], "body": m.group(2).strip()[:6000]} for m in matches if m.group(2).strip()][:24]
            return [{"title": "研究报告", "body": text[:12000]}]
        summary = str(raw.get("summary") or "").strip()
        return [{"title": "核心结论", "body": summary[:1800]}] if summary else []

    @staticmethod
    def _clean_research_evidence(value: Any) -> list[dict[str, str]]:
        """Keep readable research clues and discard tool/search UI noise."""
        if not isinstance(value, list):
            return []
        noise = re.compile(
            r"hermes|untrusted_tool|sentimentscore|sentimentanalysis|\\\\\"|"
            r"其他用户也在关注|现在的股价是多少|股票论坛|股吧|相关搜索|资产负债表与现金流量",
            re.I,
        )
        results: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for item in value:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()[:180]
            summary = str(item.get("summary") or "").strip()[:600]
            url = str(item.get("url") or item.get("source_url") or "").strip()
            if len(title) < 6 or noise.search(f"{title} {summary}"):
                continue
            direct_url = url.startswith(("http://", "https://")) and not re.search(r"(?:baidu\.com/s|google\.|bing\.|tavily\.com/search)", url, re.I)
            key = (title, url)
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "date": str(item.get("date") or item.get("published_at") or "")[:32],
                "title": title,
                # Linked news is rendered as a title link. Do not surface a
                # noisy search-engine snippet as report prose.
                "summary": "" if direct_url else summary,
                "source_name": str(item.get("source_name") or item.get("provider") or "搜索来源")[:80],
                "url": url if direct_url else "",
                "evidence_level": "direct" if direct_url else "indirect_search",
                "query": str(item.get("query") or "")[:160],
            })
            if len(results) >= 20:
                break
        return results

    @staticmethod
    def _verified_data_fallback_rich(base: dict[str, Any], research_data: dict[str, Any], agent_error: str) -> dict[str, Any]:
        """Build readable factual sections from saved data when AI prose is absent."""
        data = StockAnalysisService._enrich_research_data(research_data)
        market = data.get("market_snapshot") or {}
        technical = data.get("technical") or {}
        fundamentals = data.get("fundamentals") or {}
        valuation = fundamentals.get("valuation") or {}
        capital = data.get("capital_flow") or {}
        institutional = data.get("institutional_view") or {}
        events = data.get("event_timeline") or []

        def value(item: Any, suffix: str = "") -> str:
            return f"{item}{suffix}" if item not in (None, "", []) else "数据暂未接入"

        def section(title: str, body: str) -> dict[str, str]:
            # The quality gate checks that a factual block belongs to the
            # requested security. Prefix locally generated blocks so compact
            # fields such as "所属行业" cannot be mistaken for page chrome.
            return {"title": title, "body": f"{base['stock_name']}：{body[:1750]}"}

        def indicator(label: str, item: Any, keys: tuple[tuple[str, str], ...] = ()) -> str:
            if not isinstance(item, dict):
                return f"{label} {value(item)}"
            parts = [f"{name} {item[key]}" for key, name in keys if item.get(key) not in (None, "")]
            return f"{label} {' / '.join(parts) if parts else '数据暂未接入'}"

        sections = [section("行情快照", "；".join([
            f"现价 {value(market.get('last_price'))}", f"涨跌幅 {value(market.get('change_percent'), '%')}",
            f"开/高/低 {value(market.get('open'))}/{value(market.get('high'))}/{value(market.get('low'))}",
            f"成交额 {value(market.get('turnover_amount'))}", f"换手率 {value(market.get('turnover_rate'), '%')}",
            f"总市值 {value(market.get('market_cap'))}", f"数据时点 {value(market.get('data_as_of'))}",
        ]))]
        if technical.get("available"):
            technical_text = [f"数据时点 {value(technical.get('data_as_of'))}"]
            ma = technical.get("ma") if isinstance(technical.get("ma"), dict) else {}
            if ma:
                technical_text.append(f"MA5/10/20 {value(ma.get('5'))}/{value(ma.get('10'))}/{value(ma.get('20'))}")
            technical_text.extend([
                indicator("MACD", technical.get("macd"), (("dif", "DIF"), ("dea", "DEA"), ("histogram", "柱值"), ("hist", "柱值"))),
                indicator("RSI", technical.get("rsi"), (("rsi6", "RSI6"), ("rsi12", "RSI12"))),
                indicator("KDJ", technical.get("kdj"), (("k", "K"), ("d", "D"), ("j", "J"))),
                indicator("BOLL", technical.get("boll"), (("upper", "上轨"), ("mid", "中轨"), ("middle", "中轨"), ("lower", "下轨"))),
            ])
            for key, label in (("support", "支撑"), ("resistance", "压力"), ("volume_ratio_5", "5日量比")):
                if technical.get(key) not in (None, "", []):
                    technical_text.append(f"{label} {technical[key]}")
            sections.append(section("技术与量价", "；".join(technical_text) + "。仅作趋势和风险观察，不构成交易指令。"))
        else:
            sections.append(section("技术与量价", f"数据暂未接入：{technical.get('reason') or '未返回可核验技术指标'}。"))
        profile = data.get("company_profile") if isinstance(data.get("company_profile"), dict) else {}
        profile_fields = (
            ("公司介绍", "公司介绍"), ("company_intro", "公司介绍"),
            ("主营业务", "主营业务"), ("major_business", "主营业务"),
            ("核心产品", "核心产品"), ("products", "核心产品"),
            ("industry", "所属行业"), ("所属行业", "所属行业"),
            ("market", "市场"), ("董事长", "董事长"), ("法定代表人", "法定代表人"),
        )
        profile_parts, profile_labels = [], set()
        for key, label in profile_fields:
            item = profile.get(key)
            if item not in (None, "", [], {}) and label not in profile_labels:
                profile_parts.append(f"{label} {str(item)[:900]}")
                profile_labels.add(label)
        if profile_parts:
            sections.append(section("公司概况", "；".join(profile_parts)))
        sections.append(section("财务与估值", "；".join([
            f"营收同比 {value(fundamentals.get('revenue_yoy'), '%')}", f"利润同比 {value(fundamentals.get('profit_yoy'), '%')}",
            f"毛利率 {value(fundamentals.get('gross_margin'), '%')}", f"营业利润率 {value(fundamentals.get('operating_margin'), '%')}",
            f"净利率 {value(fundamentals.get('net_margin'), '%')}", f"ROE {value(fundamentals.get('roe'), '%')}",
            f"PE(TTM) {value(valuation.get('pe_ttm'))}", f"PE(预测) {value(valuation.get('pe_forward'))}",
            f"PB {value(valuation.get('pb'))}", f"PS {value(valuation.get('ps_ttm'))}", f"估值说明 {value(valuation.get('note'))}",
        ])))
        block = capital.get("block_trade") or (capital.get("block_trades") or [None])[0]
        if isinstance(block, list):
            block = block[0] if block else {}
        margin = capital.get("margin") or {}
        sections.append(section("资金与筹码", "；".join([
            f"主力净流入 {value(capital.get('main_net_inflow'), '亿元')}",
            f"融资余额 {value(margin.get('financing_balance_yi'), '亿元')}",
            f"大宗交易 {value(block.get('date') if isinstance(block, dict) else None)} / {value(block.get('amount_yi') if isinstance(block, dict) else None, '亿元')}",
            f"机构买入 {value(block.get('institution_buy_yi') if isinstance(block, dict) else None, '亿元')}",
            f"说明 {value(capital.get('note') or (block.get('note') if isinstance(block, dict) else None))}",
        ])))
        reports = institutional.get("recent_ratings") or institutional.get("latest_reports") or []
        latest = reports[0] if reports and isinstance(reports[0], dict) else {}
        sections.append(section("机构预期", "；".join([
            f"评级/研报数量 {value(institutional.get('rating_changes_total') or institutional.get('coverage_count'))}",
            f"目标价区间 {value(institutional.get('target_price_low'))}-{value(institutional.get('target_price_high'))}",
            f"最新机构观点 {value(latest.get('inst'))} {value(latest.get('rating'))}：{value(latest.get('title'))}",
            f"共识说明 {value((institutional.get('consensus') or {}).get('note') if isinstance(institutional.get('consensus'), dict) else institutional.get('consensus_note'))}",
        ])))
        event_text = "；".join(f"{item.get('date') or '近期'} {item.get('title') or item.get('summary') or '事件线索'}" for item in events[:6] if isinstance(item, dict))
        if event_text:
            sections.append(section("消息与事件", f"已获取的公开事件线索：{event_text}。"))
        return {
            "title": f"{base['stock_name']}（{base['stock_code']}）个股研究报告",
            "summary": f"已整理 {base['stock_name']} 的行情、技术、财务估值、资金筹码和机构数据；智能体文字解读缺失部分已用真实字段展示，未返回的模块明确标注数据暂未接入。",
            "sections": sections,
            "risk_factors": ["部分字段未接入，不能据此形成完整投资判断。", "估值和机构观点仅作历史数据参考，不构成买卖建议。"],
            "sources": data.get("sources") or [], "event_timeline": events[:12], "catalysts": [],
            "status": "verified_data_fallback", "report_recovered": True, "agent_status": agent_error,
            "report_mode": "verified_data_fallback", "data_coverage": (data.get("scores") or {}).get("coverage_percent", 0),
            "missing_modules": (data.get("scores") or {}).get("missing_modules", []), "quality_warnings": data.get("quality_warnings", []),
            "recovery_note": "已展示可用研究数据与分析内容；部分智能体归纳或来源仍需核验。",
        }

    @staticmethod
    def _verified_data_fallback(base: dict[str, Any], research_data: dict[str, Any], agent_error: str) -> dict[str, Any]:
        """Keep a usable report when an agent response cannot be parsed."""
        return StockAnalysisService._verified_data_fallback_rich(base, research_data, agent_error)
        # Kept below for compatibility with older source snapshots.
        research_data = StockAnalysisService._enrich_research_data(research_data)
        sections: list[dict[str, str]] = []
        market = research_data.get("market_snapshot") or {}
        if market.get("available"):
            quote = market.get("quote") if isinstance(market.get("quote"), dict) else market
            price = quote.get("last") or quote.get("last_price") or quote.get("close")
            change = quote.get("change_pct") if quote.get("change_pct") is not None else quote.get("change_percent")
            sections.append({"title": "行情快照", "body": f"事实数据：最新价格 {price if price is not None else '待确认'}，涨跌幅 {change if change is not None else '待确认'}，数据时点 {market.get('data_as_of') or '待确认'}。"})
        technical = research_data.get("technical") or {}
        if technical.get("available"):
            sections.append({"title": "技术与量价", "body": f"事实数据：已接入 MA、MACD、RSI、KDJ、BOLL、量价和支撑/压力等指标，数据时点 {technical.get('data_as_of') or '待确认'}。指标仅用于趋势观察。"})
        for key, title in (("company_profile", "公司概况"), ("fundamentals", "财务与估值"), ("capital_flow", "资金与筹码"), ("institutional_view", "机构预期")):
            module = research_data.get(key) or {}
            if module.get("available"):
                sections.append({"title": title, "body": f"事实数据：该模块已接入 {module.get('provider') or '结构化数据服务'}，数据时点 {module.get('data_as_of') or '待确认'}；页面按实际字段展示。"})
            else:
                sections.append({"title": title, "body": f"待验证：{module.get('reason') or '该模块暂未接入可核验数据。'}"})
        # The generic module paragraphs above keep compatibility with older
        # reports. Add a dense factual layer for modern MCP payloads so a
        # failed AI response never hides metrics that the website already has.
        fundamentals = research_data.get("fundamentals") or {}
        valuation = fundamentals.get("valuation") or {}
        capital = research_data.get("capital_flow") or {}
        institutional = research_data.get("institutional_view") or {}
        def fact(value: Any, suffix: str = "") -> str:
            return f"{value}{suffix}" if value is not None and value != "" else "未返回"
        if fundamentals.get("available"):
            sections.append({"title": "财务与估值数据", "body": f"事实数据：毛利率 {fact(fundamentals.get('gross_margin'), '%')}，营业利润率 {fact(fundamentals.get('operating_margin'), '%')}，净利率 {fact(fundamentals.get('net_margin'), '%')}，ROE {fact(fundamentals.get('roe'), '%')}，ROA {fact(fundamentals.get('roa'), '%')}，EPS 三年增长 {fact(fundamentals.get('eps_growth'), '%')}。估值：PE(TTM) {fact(valuation.get('pe_ttm'))}，PB {fact(valuation.get('pb'))}，PS {fact(valuation.get('ps_ttm'))}，EV/EBITDA {fact(valuation.get('ev_ebitda'))}。待验证：未返回的营收、利润同比不作推断。"})
        if capital.get("available"):
            trades = capital.get("block_trades") or []
            trade = trades[0] if isinstance(trades, list) and trades and isinstance(trades[0], dict) else {}
            holder = capital.get("shareholder_change") or {}
            sections.append({"title": "资金与筹码数据", "body": f"事实数据：主力净流入 {fact(capital.get('main_net_inflow'))}；最近大宗交易日期 {fact(trade.get('date'))}，金额 {fact(trade.get('amount_yuan'))}，折价 {fact(trade.get('discount_pct'), '%')}。股东变动：{holder.get('action') or '未返回'}。待验证：{capital.get('note') or '资金口径需结合直接接口复核'}"})
        if institutional.get("available"):
            sections.append({"title": "机构预期数据", "body": f"事实数据：覆盖 {fact(institutional.get('coverage_count'))} 家；买入/强推 {fact(institutional.get('buy_count'))}，增持 {fact(institutional.get('overweight_count'))}，持有/中性 {fact(institutional.get('neutral_count'))}；机构目标价区间 {fact(institutional.get('target_price_low'))}-{fact(institutional.get('target_price_high'))}。{institutional.get('consensus_note') or ''}。提示：目标价来自机构历史观点，不是网站预测。"})
        events = research_data.get("event_timeline") or []
        sections.append({"title": "消息、风险与待验证", "body": f"事实数据：当前可用事件线索 {len(events)} 条。待验证：智能体研究文本未成功解析（{agent_error[:100]}），本版仅展示网站已验证数据，不形成确定性买卖结论。"})
        report_mode = "verified_data_fallback" if raw.get("report_recovered") else ("partial" if len(sections) < 8 else "ai_research")
        return {
            "title": f"{base['stock_name']}（{base['stock_code']}）事实数据报告",
            "summary": f"已生成 {base['stock_name']} 的行情、技术及可用研究数据摘要；智能体文字解读待补充，缺失模块已明确标注。",
            "sections": sections[:24],
            "risk_factors": ["智能体归纳内容暂未完成结构化解析。", "未接入或未核验字段不应用于确定性判断。"],
            "sources": research_data.get("sources") or [],
            "event_timeline": events[:12],
            "catalysts": [],
            "status": "verified_data_fallback",
            "report_recovered": True,
            "agent_status": agent_error,
            "report_mode": "verified_data_fallback",
            "data_coverage": (research_data.get("scores") or {}).get("coverage_percent", 0),
            "missing_modules": (research_data.get("scores") or {}).get("missing_modules", []),
            "quality_warnings": research_data.get("quality_warnings", []),
            "recovery_note": "事实数据报告，AI 文字解读待补充。",
        }

    async def _run_agent(self, base: dict[str, Any]) -> dict[str, Any]:
        """V3: local chart facts plus one complete agent research session."""
        cfg = self._content_service.get_agent_settings()
        prompt_config = self._content_service.get_agent_task_prompt("stock")
        if not cfg.enabled or (cfg.provider not in {"mock", "hermes_local"} and not cfg.endpoint):
            raise RuntimeError("智能体接口未配置")
        self._update_base_progress(base["id"], "loading_data", 15, "正在整理真实行情与技术数据")
        try:
            research_data = await asyncio.wait_for(stock_data_service.get_chart_data(base["stock_code"], base["stock_name"]), timeout=30)
        except Exception as exc:
            research_data = {"market_snapshot": {"available": False, "reason": exc.__class__.__name__}, "technical": {"available": False, "reason": exc.__class__.__name__}, "sources": []}
        self._update_base_progress(base["id"], "generating_report", 65, "智能体正在形成完整研究报告")
        # V3 reserves time after Hermes' execution budget to recover a
        # terminal Dashboard response from the same task.
        client = create_agent_client(cfg, timeout_seconds=max(float(cfg.timeout_seconds), 870))
        template = str(prompt_config.prompt if prompt_config else "")
        required_tokens = ("{{stock_name}}", "{{stock_code}}")
        if any(token not in template for token in required_tokens):
            raise RuntimeError("个股分析 Prompt 必须包含 {{stock_name}} 和 {{stock_code}} 占位符")
        prompt = template.replace("{{stock_name}}", str(base["stock_name"])).replace("{{stock_code}}", str(base["stock_code"]))
        tools = list(prompt_config.tools if prompt_config else [])
        data = await client.run_task(
            "stock_report_v3_generate",
            input_payload={"request_id": base["id"], "stock_code": base["stock_code"], "stock_name": base["stock_name"], "market": base["market"], "requested_at": self._now().isoformat()},
            instructions=[prompt],
            tools=tools,
            output_schema={},
        )
        raw = self._report_object(data)
        if not raw:
            raise ValueError("智能体未返回研究结果")
        research = raw.get("research_report") if isinstance(raw.get("research_report"), dict) else {}
        if not str(research.get("content") or "").strip():
            raise ValueError(str(raw.get("error") or raw.get("agent_status") or "智能体未形成最终回答"))
        return {
            **research_data,
            "stock": {"stock_code": base["stock_code"], "stock_name": base["stock_name"], "market": base["market"]},
            "title": str(raw.get("title") or f"{base['stock_name']}（{base['stock_code']}）个股研究报告"), "summary": "", "core_summary": {},
            "research_report": research, "research_digest": research,
            "sections": [], "blocks": [], "report_blocks": [], "risk_factors": [], "event_timeline": [], "catalysts": [], "sources": [],
            "chart_annotations": [], "quality": {"score": 100, "publishable": True, "rejected_blocks": [], "warnings": []}, "quality_warnings": [],
            "agent_request_id": str(raw.get("agent_request_id") or base["id"]), "agent_status": str(raw.get("agent_status") or "success"),
            "generated_at": str(raw.get("generated_at") or self._now().isoformat()), "compliance_note": DISCLAIMER,
            "report_mode": "v3_agent_final_raw", "data_coverage": (research_data.get("scores") or {}).get("coverage_percent", 0),
            "missing_modules": [], "diagnostics": {"skills_requested": tools, "skills_used": [], "providers_used": [], "stage_durations_ms": {}, "token_usage": {}, "fallback_path": "none"},
            "_audit_payload": {"agent_raw_content": str(raw.get("agent_raw_content") or "")[:80000]},
        }

    async def _run_agent_v2_retired(self, base: dict[str, Any]) -> dict[str, Any]:
        cfg = self._content_service.get_agent_settings()
        prompt_config = self._content_service.get_agent_task_prompt("stock")
        if not cfg.enabled or (cfg.provider not in {"mock", "hermes_local"} and not cfg.endpoint):
            raise RuntimeError("智能体接口未配置")
        # Stock research commonly requires several data and news lookups.
        # Keep its queue responsive, but do not apply the shorter global
        # health-check timeout to a legitimate long-running analysis.
        # The Bridge owns separate collection/report budgets. Give its HTTP
        # response enough headroom so a completed Hermes session is not cut
        # off by the website client first.
        client = create_agent_client(cfg, timeout_seconds=max(float(cfg.timeout_seconds), 190))
        stage_durations_ms: dict[str, float] = {}
        self._update_base_progress(base["id"], "loading_data", 15, "正在整理行情与已核验数据")
        data_started = time.monotonic()
        try:
            research_data = await stock_data_service.get_research_data(base["stock_code"], base["stock_name"])
        except Exception as exc:
            # A market-data provider outage must not prevent the agent from
            # using its own installed research skills. Mark unavailable data
            # explicitly instead of aborting the private analysis job.
            reason = f"{exc.__class__.__name__}: {str(exc).strip() or '行情数据读取失败'}"[:240]
            research_data = {
                "market_snapshot": {"available": False, "reason": reason},
                "technical": {"available": False, "reason": reason},
                "fundamentals": {"available": False, "reason": "数据源暂未接入"},
                "capital_flow": {"available": False, "reason": "数据源暂未接入"},
                "institutional_view": {"available": False, "reason": "数据源暂未接入"},
                "event_timeline": [],
                "scores": {"available": False, "coverage_percent": 0, "reason": reason, "dimensions": []},
                "data_modules": {"market": "unavailable", "technical": "unavailable", "fundamentals": "unavailable", "capital_flow": "unavailable", "institutional": "unavailable", "events": "agent"},
                "data_source_warning": reason,
            }
        stage_durations_ms["loading_data"] = round((time.monotonic() - data_started) * 1000, 1)
        # Numeric-only submissions are valid, but the initial resolver can be
        # offline while the licensed profile source still returns a verified
        # company name. Promote that name before building any agent prompt and
        # persist it for the job list/title as well.
        if str(base.get("stock_name") or "") == str(base.get("stock_code") or ""):
            profile = research_data.get("company_profile") if isinstance(research_data.get("company_profile"), dict) else {}
            resolved_name = str(profile.get("name") or profile.get("stock_name") or "").strip()
            if resolved_name and resolved_name != base["stock_code"] and "�" not in resolved_name:
                base["stock_name"] = resolved_name[:40]
                with self._lock:
                    now = self._now().isoformat()
                    self._conn.execute("UPDATE stock_bases SET stock_name=?, updated_at=? WHERE id=?", (base["stock_name"], now, base["id"]))
                    self._conn.execute("UPDATE stock_jobs SET stock_name=?, updated_at=? WHERE base_id=?", (base["stock_name"], now, base["id"]))
                    self._conn.commit()
        data_settings = market_chart_service.get_settings()
        suggested_tools = list(prompt_config.tools if prompt_config else [])
        if data_settings.get("stock_research_provider") == "agent_mcp":
            source = str(data_settings.get("mcp_source") or "investoday")
            suggested_tools.append(source)
            # The primary research session can use the selected MCP itself.
            # This avoids paying for a second, serial Hermes session before a
            # report has even started. Administrators may explicitly enable
            # precollection for providers that reliably return strict data.
            research_data["mcp_research"] = {
                "enabled": True,
                "source": source,
                "status": "delegated_to_primary_research",
                "a_data_fallback_enabled": bool(data_settings.get("stock_a_data_fallback_enabled", True)),
            }
        # V2 uses one bounded Hermes session. Local quote/K-line data is the
        # only price source and is never re-collected by the agent.
        missing_module_names = [
            key for key in ("company_profile", "fundamentals", "capital_flow", "institutional_view")
            if not bool((research_data.get(key) or {}).get("available"))
        ]
        profile = research_data.get("company_profile") if isinstance(research_data.get("company_profile"), dict) else {}
        needs_company_detail = not any(profile.get(key) for key in (
            "major_business", "主营业务", "公司介绍", "company_intro", "companyIntro", "mainBusiness",
        ))
        needs_events = not bool(research_data.get("event_timeline"))
        # The normal V2 path still has one research session. This short,
        # targeted evidence pass is only used for the recurring real-world
        # failure mode where the research model never calls F10/news itself.
        should_precollect = (
            data_settings.get("stock_research_provider") == "agent_mcp"
            and (needs_company_detail or needs_events)
        )
        if should_precollect:
            precollect_started = time.monotonic()
            self._update_base_progress(base["id"], "collecting_evidence", 35, "正在补充缺失的研究证据")
            source = str(data_settings.get("mcp_source") or "investoday")
            research_data["mcp_research"]["status"] = "precollect_pending"
            try:
                mcp_data = await asyncio.wait_for(
                    client.run_task(
                        "stock_data_collect",
                        input_payload={"stock_code": base["stock_code"], "stock_name": base["stock_name"], "mcp_source": source, "missing_modules": missing_module_names, "a_data_fallback_enabled": bool(data_settings.get("stock_a_data_fallback_enabled", True))},
                        instructions=[f"优先调用 MCP 数据服务 {source}；只补齐 {', '.join(missing_module_names)}，已有字段不得重复获取，缺失模块标记 unavailable。"],
                        # These are provider-neutral preferences, not a
                        # restrictive Hermes --skills whitelist.
                        tools=suggested_tools,
                        output_schema={"market_snapshot": {}, "company_profile": {}, "fundamentals": {}, "valuation": {}, "capital_flow": {}, "institutional_view": {}, "event_timeline": [], "sources": []},
                    ),
                    # The Bridge collector has a deliberately short tool
                    # budget. Let it finish its final evidence recovery
                    # instead of cancelling the HTTP request first.
                    timeout=110,
                )
                mcp_response = self._report_object(mcp_data)
                mcp_status = str(mcp_response.get("agent_status") or "")
                # A partial envelope is still valuable. Reject only an empty
                # response; do not discard valid modules because the agent
                # also marked one missing module or reported a late timeout.
                if not self._has_mcp_evidence(mcp_response):
                    raise RuntimeError(f"MCP 数据采集未返回有效字段：{mcp_status or 'empty response'}")
                mcp_data = self._normalize_mcp_snapshot(mcp_response, source)
                for key in ("market_snapshot", "company_profile", "fundamentals", "capital_flow", "institutional_view", "event_timeline", "sources"):
                    value = mcp_data.get(key) if isinstance(mcp_data, dict) else None
                    if value not in (None, [], {}):
                        # Do not let an MCP envelope with `available=false`
                        # and null fields erase valid website/Tushare data.
                        if isinstance(value, dict) and value.get("available") is False:
                            existing = research_data.get(key)
                            has_values = any(item not in (None, "", [], {}) for name, item in value.items() if name not in {"available", "reason", "provider", "data_as_of"})
                            if isinstance(existing, dict) and (existing.get("available") or any(item not in (None, "", [], {}) for name, item in existing.items() if name not in {"available", "reason", "provider", "data_as_of"})) and not has_values:
                                continue
                        research_data[key] = value
                if isinstance(mcp_data, dict) and isinstance(mcp_data.get("valuation"), dict):
                    research_data.setdefault("fundamentals", {})["valuation"] = mcp_data["valuation"]
                modules = research_data.setdefault("data_modules", {})
                for key, module in (("fundamentals", "fundamentals"), ("capital_flow", "capital_flow"), ("institutional_view", "institutional")):
                    if isinstance(research_data.get(key), dict) and research_data[key].get("available"):
                        modules[module] = "available"
                if research_data.get("event_timeline"):
                    modules["events"] = "available"
                research_data["mcp_research"]["status"] = "available"
            except Exception as exc:
                research_data["mcp_research"]["status"] = "unavailable"
                research_data["mcp_research"]["reason"] = str(exc)[:180]
            research_data.setdefault("mcp_research", {}).update({
                "enabled": True,
                "source": source,
                "note": "主研究任务优先使用该 MCP 获取可核验证据；它是建议来源，不限制其他可用能力。",
            })
            stage_durations_ms["collecting_evidence"] = round((time.monotonic() - precollect_started) * 1000, 1)
        research_data = self._enrich_research_data(research_data, str(data_settings.get("mcp_source") or "website"))
        report_started = time.monotonic()
        try:
            self._update_base_progress(base["id"], "collecting_evidence", 35, "正在核验关键事实与直接来源")
            data = await client.run_task(
            "stock_report_v2_generate",
            input_payload={
                "request_id": base["id"], "stock_code": base["stock_code"], "stock_name": base["stock_name"],
                "market": base["market"], "requested_at": self._now().isoformat(), "verified_data": research_data,
            },
            instructions=[item for item in [prompt_config.prompt if prompt_config and prompt_config.prompt else "", "网站行情、日K和技术指标为唯一价格依据。单一会话内补证并形成报告；不要返回工具原文、技能说明、接口字段或搜索页面内容。"] if item],
            # Pass the configured tools as provider-neutral suggestions. The
            # client keeps Hermes discovery open while HTTP bridges receive
            # them in their task payload.
            tools=suggested_tools,
            output_schema={
                "title": "string", "summary": "string", "overall_view": "偏积极|中性|偏谨慎|证据不足", "risk_level": "低|中|较高|证据不足",
                "core_summary": {"overall_view": "偏积极|中性|偏谨慎|证据不足", "conclusion": "string", "news_view": "string", "technical_view": "string", "fundamental_view": "string", "risk_level": "低|中|较高|证据不足", "conditional_guidance": ["string"], "evidence_refs": ["source title"]},
                "blocks": [{"type": "narrative|metrics|table|timeline|comparison|risk|watchlist", "title": "string", "content": "string|object|array", "fact_items": ["string"], "analysis_items": ["string"], "pending_items": ["string"], "evidence_refs": ["source title"], "confidence": "verified|supported|unverified"}],
                "risks": ["string"], "events": [{"date": "YYYY-MM-DD|待定", "type": "positive|negative|disclosure|watch", "title": "string", "summary": "string", "source_url": "https url"}],
                "catalysts": [{"direction": "positive|negative|watch", "title": "string", "date": "YYYY-MM-DD|待定", "confidence": "high|medium|low", "source_url": "https url"}],
                "sources": [{"title": "string", "source_name": "string", "url": "https url", "published_at": "string"}], "generated_at": "ISO datetime", "compliance_note": "string",
            },
            )
        except Exception as exc:
            data = self._verified_data_fallback(base, research_data, f"智能体调用异常：{exc.__class__.__name__}")
        stage_durations_ms["generating_report"] = round((time.monotonic() - report_started) * 1000, 1)
        raw = self._report_object(data)
        # Hermes may complete tool calls but miss its final JSON turn. The
        # Bridge then returns a normalized evidence snapshot alongside the
        # recovered blocks. Merge those verified fields back into the main
        # data packet so the member report renders valuation and score cards,
        # not only a transient prose paragraph.
        evidence_snapshot = raw.get("evidence_snapshot") if isinstance(raw.get("evidence_snapshot"), dict) else {}
        evidence_merge: dict[str, Any] = {"applied": [], "events_added": 0, "sources_added": 0}
        if evidence_snapshot.get("available"):
            recovered_data = self._normalize_mcp_snapshot(
                evidence_snapshot,
                str((research_data.get("mcp_research") or {}).get("source") or "agent_mcp"),
            )
            for key in ("market_snapshot", "company_profile", "fundamentals", "capital_flow", "institutional_view"):
                incoming = recovered_data.get(key)
                current = research_data.get(key)
                if not isinstance(incoming, dict) or not incoming:
                    continue
                if not isinstance(current, dict):
                    research_data[key] = incoming
                    continue
                merged = dict(current)
                for field, value in incoming.items():
                    if field == "available":
                        merged[field] = bool(current.get(field) or value)
                    elif isinstance(merged.get(field), dict) and isinstance(value, dict):
                        nested = dict(merged[field])
                        for nested_key, nested_value in value.items():
                            if nested_key == "available":
                                nested[nested_key] = bool(nested.get(nested_key) or nested_value)
                            elif nested.get(nested_key) in (None, "", [], {}):
                                nested[nested_key] = nested_value
                        merged[field] = nested
                    elif merged.get(field) in (None, "", [], {}):
                        merged[field] = value
                research_data[key] = merged
                evidence_merge["applied"].append(key)
            existing_events = research_data.get("event_timeline") if isinstance(research_data.get("event_timeline"), list) else []
            seen_events = {(str(item.get("date") or ""), str(item.get("title") or "")) for item in existing_events if isinstance(item, dict)}
            for item in recovered_data.get("event_timeline") or []:
                key = (str(item.get("date") or ""), str(item.get("title") or ""))
                if isinstance(item, dict) and key[1] and key not in seen_events:
                    existing_events.append(item)
                    seen_events.add(key)
                    evidence_merge["events_added"] += 1
            research_data["event_timeline"] = existing_events[:20]
            existing_sources = research_data.get("sources") if isinstance(research_data.get("sources"), list) else []
            source_urls = {str(item.get("url") or item.get("source_url") or "") for item in existing_sources if isinstance(item, dict)}
            for item in recovered_data.get("sources") or []:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or item.get("source_url") or "")
                if url and url not in source_urls:
                    existing_sources.append(item)
                    source_urls.add(url)
                    evidence_merge["sources_added"] += 1
            research_data["sources"] = existing_sources[:20]
            mcp_state = research_data.setdefault("mcp_research", {})
            mcp_state.update({"enabled": True, "status": "recovered_from_primary_agent", "recovered_modules": evidence_merge["applied"]})
            modules = research_data.setdefault("data_modules", {})
            for key, module in (("fundamentals", "fundamentals"), ("capital_flow", "capital_flow"), ("institutional_view", "institutional")):
                if isinstance(research_data.get(key), dict) and research_data[key].get("available"):
                    modules[module] = "available"
            if research_data["event_timeline"]:
                modules["events"] = "available"
            research_data = self._enrich_research_data(research_data, str((research_data.get("mcp_research") or {}).get("source") or "agent_mcp"))
        # The V2 envelope uses concise public names; retain read compatibility
        # with existing persistence/rendering fields.
        if not raw.get("event_timeline") and isinstance(raw.get("events"), list):
            raw["event_timeline"] = raw["events"]
        if not raw.get("risk_factors") and isinstance(raw.get("risks"), list):
            raw["risk_factors"] = raw["risks"]
        supplied_core = raw.get("core_summary") if isinstance(raw.get("core_summary"), dict) else {}
        raw["core_summary"] = {
            **supplied_core,
            "overall_view": supplied_core.get("overall_view") or raw.get("overall_view"),
            "risk_level": supplied_core.get("risk_level") or raw.get("risk_level"),
            "conclusion": supplied_core.get("conclusion") or raw.get("summary"),
        }
        agent_evidence = raw.get("evidence") if isinstance(raw.get("evidence"), list) else []
        if str(raw.get("status") or "").lower() in {"unavailable", "error", "failed"} and not raw.get("report_recovered"):
            raw = self._verified_data_fallback(base, research_data, str(raw.get("agent_status") or raw.get("status") or "agent unavailable"))
            data = raw
        blocks = self._normalize_blocks(data)
        sections = self._normalize_sections(data)
        # A valid but sparse agent response must not hide verified modules.
        # Preserve the agent's authored blocks and append missing factual
        # sections (行情、技术、财务、机构、事件) from the evidence pack.
        verified_fallback = self._verified_data_fallback(
            base, research_data, "智能体返回区块不完整"
        )
        existing_titles = {
            str(item.get("title") or "").strip()
            for item in [*blocks, *sections]
            if isinstance(item, dict)
        }
        for item in verified_fallback.get("sections") or []:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            body = str(item.get("body") or item.get("content") or "").strip()
            if title and body and title not in existing_titles:
                section = {"title": title, "body": body, "evidence_refs": []}
                sections.append(section)
                blocks.append({
                    "type": "narrative",
                    "title": title,
                    "content": body,
                    "body": body,
                    "evidence_refs": [],
                    "confidence": "verified",
                })
                existing_titles.add(title)
        sources = []
        source_values = raw.get("sources")
        if not isinstance(source_values, list):
            source_values = raw.get("references") if isinstance(raw.get("references"), list) else []
        source_values = [*source_values, *agent_evidence]
        for item in source_values or []:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or item.get("source_url") or item.get("link") or "")
            if not url.startswith(("http://", "https://")):
                continue
            sources.append({**item, "url": url, "title": str(item.get("title") or item.get("name") or "公开信息")[:180], "source_name": str(item.get("source_name") or item.get("source") or "公开来源")[:80]})
        source_urls = {item["url"] for item in sources}
        for item in research_data.get("sources") or []:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or item.get("source_url") or item.get("link") or "")
            if not url.startswith(("http://", "https://")) or url in source_urls:
                continue
            sources.append({**item, "url": url, "title": str(item.get("title") or item.get("name") or "公开信息")[:180], "source_name": str(item.get("source_name") or item.get("source") or (research_data.get("mcp_research") or {}).get("source") or "结构化数据服务")[:80]})
            source_urls.add(url)
        if not sections:
            # The agent may have returned a valid data envelope without prose
            # sections. Keep the verified modules visible instead of dropping
            # the whole task into an unreadable review-only state.
            fallback = self._verified_data_fallback(base, research_data, "智能体返回内容中未找到可展示的章节")
            raw = fallback
            sections = fallback["sections"]
            sources = [item for item in fallback.get("sources", []) if isinstance(item, dict)]
        events = [item for item in raw.get("event_timeline", []) if isinstance(item, dict)]
        for item in agent_evidence:
            if not isinstance(item, dict) or not item.get("title"):
                continue
            event = {
                "date": item.get("published_at") or item.get("date") or "待定",
                "type": item.get("type") or "watch",
                "title": item.get("title"),
                "summary": item.get("summary") or "",
                "source_url": item.get("url") or item.get("source_url") or "",
                "source_name": item.get("source_name") or item.get("source") or "公开来源",
                "confidence": item.get("confidence") or "medium",
            }
            if not any(str(current.get("title") or "") == str(event["title"]) for current in events):
                events.append(event)
        existing_event_keys = {(str(item.get("date") or ""), str(item.get("title") or "")) for item in events}
        for item in research_data.get("event_timeline") or []:
            if not isinstance(item, dict):
                continue
            key = (str(item.get("date") or ""), str(item.get("title") or ""))
            if key not in existing_event_keys:
                events.append(item)
                existing_event_keys.add(key)
        events = events[:12]
        report_mode = "verified_data_fallback" if raw.get("report_recovered") or raw.get("status") == "verified_data_fallback" else ("partial" if len(blocks) < 2 else "ai_research")
        known_report_keys = {
            "status", "title", "summary", "blocks", "report_blocks", "sections", "risk_factors", "evidence",
            "event_timeline", "events", "catalysts", "risks", "chart_annotations", "overall_view", "risk_level", "research_evidence", "sources", "generated_at", "compliance_note", "agent_status",
            "agent_request_id", "agent_raw_content", "report_recovered", "report_mode", "data_coverage",
            "missing_modules", "quality_warnings", "recovery_note", "content", "body", "markdown",
            "analysis_text", "analysis", "answer", "text", "research_report", "research_digest", "_agent_meta",
        }
        agent_extensions = {key: value for key, value in raw.items() if key not in known_report_keys and value not in (None, "", [], {})}
        raw_for_publication = dict(raw)
        raw_for_publication["blocks"] = blocks or [
            {"type": "narrative", "title": section["title"], "content": section["body"], "evidence_refs": section.get("evidence_refs", []), "confidence": "verified" if raw.get("report_recovered") else "supported"}
            for section in sections
        ]
        raw_for_publication["sources"] = sources
        raw_for_publication["event_timeline"] = events
        published = publish_stock_report(
            raw_for_publication,
            research_data,
            str(base["stock_name"]),
            str(base["stock_code"]),
            skills_requested=suggested_tools,
        )
        agent_meta = data.get("_agent_meta") if isinstance(data, dict) and isinstance(data.get("_agent_meta"), dict) else {}
        published["diagnostics"]["stage_durations_ms"] = stage_durations_ms
        if agent_meta.get("elapsed_ms") is not None:
            published["diagnostics"]["stage_durations_ms"]["agent_report"] = agent_meta["elapsed_ms"]
        published["diagnostics"]["token_usage"] = agent_meta.get("token_usage") or agent_meta.get("usage") or {}
        published["diagnostics"]["fallback_path"] = "verified_data" if report_mode == "verified_data_fallback" else published["diagnostics"]["fallback_path"]
        published["diagnostics"]["agent_status"] = str(raw.get("agent_status") or agent_meta.get("agent_status") or "success")
        audit_payload = {
            "agent_raw_content": str(raw.get("agent_raw_content") or "")[:80000],
            "agent_extensions": agent_extensions,
            "agent_meta": agent_meta,
            "evidence": agent_evidence[:30],
            "rejected_blocks": published["quality"]["rejected_blocks"],
            "rejected_digest": published["quality"].get("rejected_digest"),
            "evidence_merge": evidence_merge,
        }
        return {
            **research_data,
            "stock": {"stock_code": base["stock_code"], "stock_name": base["stock_name"], "market": base["market"]},
            "title": published["title"], "summary": published["summary"], "core_summary": published["core_summary"],
            "sections": published["sections"], "blocks": published["blocks"], "report_blocks": published["report_blocks"], "risk_factors": published["risk_factors"],
            "research_report": published["research_report"], "research_digest": published["research_digest"],
            "agent_request_id": str(raw.get("agent_request_id") or base["id"]),
            "sources": published["sources"], "event_timeline": published["event_timeline"], "catalysts": published["catalysts"],
            "chart_annotations": raw.get("chart_annotations") if isinstance(raw.get("chart_annotations"), list) else [],
            "generated_at": str(raw.get("generated_at") or self._now().isoformat()), "compliance_note": str(raw.get("compliance_note") or DISCLAIMER),
            "report_mode": report_mode,
            "agent_status": str(raw.get("agent_status") or ("success" if not raw.get("report_recovered") else "unavailable")),
            "data_coverage": (research_data.get("scores") or {}).get("coverage_percent", 0),
            "missing_modules": (research_data.get("scores") or {}).get("missing_modules", []),
            "quality_warnings": published["quality"]["warnings"], "quality": published["quality"], "diagnostics": published["diagnostics"],
            "data_provenance": {"mcp": research_data.get("mcp_research", {}), "modules": research_data.get("data_modules", {})},
            "evidence_pack": {"direct_sources": published["sources"], "structured_provider": (research_data.get("mcp_research") or {}).get("source"), "events": published["event_timeline"][:12]},
            "recovery_note": raw.get("recovery_note") or ("部分 AI 研究内容已恢复。" if report_mode == "partial" else ""),
            "_audit_payload": audit_payload,
        }

    def _create_private_report(self, job_id: str) -> None:
        with self._lock:
            job = self._conn.execute("SELECT * FROM stock_jobs WHERE id = ?", (job_id,)).fetchone()
            if not job or job["report_id"]:
                return
            base = self._conn.execute("SELECT * FROM stock_bases WHERE id = ?", (job["base_id"],)).fetchone()
            if not base or not base["payload"]:
                return
            # The shared base keeps the private audit payload for administrators.
            # User reports receive only content that passed the publication gate.
            payload = sanitize_public_stock_report(self._enrich_research_data(json.loads(base["payload"])))
            personal = f"当前持仓占比 {job['position_percent']}%，盈亏 {job['profit_loss_percent']}%。请结合单一标的集中度、波动承受能力和风险因素独立评估。"
            payload["personalized_analysis"] = personal
            personalization_status = job["personalization_status"] if "personalization_status" in job.keys() else "not_requested"
            if personalization_status == "queued":
                payload["personalization"] = {"status": "queued", "available": False, "position_percent": job["position_percent"], "profit_loss_percent": job["profit_loss_percent"], "message": "个性化复评排队中，将基于本次仓位、盈亏和研究数据生成技术区间参考。"}
                payload["personalized_analysis"] = "付费会员个性化复评排队中。"
            else:
                payload["personalization"] = {"status": "not_requested", "available": False}
            payload["disclaimer"] = DISCLAIMER
            payload["compliance_status"] = base["compliance_status"] or "approved"
            report_id = str(uuid4())
            now = self._now().isoformat()
            self._conn.execute("INSERT INTO stock_reports VALUES (?, ?, ?, ?, ?, ?)", (report_id, job["user_id"], job_id, job["base_id"], json.dumps(payload, ensure_ascii=False), now))
            self._conn.execute("UPDATE stock_jobs SET report_id = ?, updated_at = ? WHERE id = ?", (report_id, now, job_id))
            self._conn.commit()

    async def _process_personalization(self, job_id: str) -> None:
        with self._lock:
            row = self._conn.execute("SELECT j.*, b.payload FROM stock_jobs j JOIN stock_bases b ON b.id=j.base_id WHERE j.id = ?", (job_id,)).fetchone()
            if not row or row["personalization_status"] not in {"queued", "running"} or not row["report_id"] or not row["payload"]:
                return
            self._conn.execute("UPDATE stock_jobs SET personalization_status = 'running', personalization_error = NULL, updated_at = ? WHERE id = ?", (self._now().isoformat(), job_id))
            self._conn.commit()
        try:
            personalized = await self._run_personalization_agent(dict(row), json.loads(row["payload"]))
            compliance, _ = review_text([json.dumps(personalized, ensure_ascii=False)])
            if compliance != "approved":
                personalized = self._soften_personalization(personalized)
            with self._lock:
                report = self._conn.execute("SELECT payload FROM stock_reports WHERE id = ?", (row["report_id"],)).fetchone()
                if not report:
                    return
                payload = json.loads(report["payload"])
                payload["personalization"] = {"status": "completed", "available": True, "position_percent": row["position_percent"], "profit_loss_percent": row["profit_loss_percent"], **personalized}
                payload["personalized_analysis"] = personalized["overview"]
                self._conn.execute("UPDATE stock_reports SET payload = ? WHERE id = ?", (json.dumps(payload, ensure_ascii=False), row["report_id"]))
                self._conn.execute("UPDATE stock_jobs SET personalization_status = 'completed', personalization_error = NULL, updated_at = ? WHERE id = ?", (self._now().isoformat(), job_id))
                self._conn.commit()
        except Exception as exc:
            error = str(exc).strip() or exc.__class__.__name__
            with self._lock:
                current = self._conn.execute("SELECT personalization_retry_count, report_id FROM stock_jobs WHERE id = ?", (job_id,)).fetchone()
                if not current:
                    return
                if int(current["personalization_retry_count"] or 0) < 1:
                    self._conn.execute("UPDATE stock_jobs SET personalization_status = 'queued', personalization_retry_count = personalization_retry_count + 1, personalization_error = ?, updated_at = ? WHERE id = ?", (error[:240], self._now().isoformat(), job_id))
                    self._conn.commit()
                    self._queue.put_nowait(("personal", job_id))
                    return
                base_payload = json.loads(row["payload"]) if row["payload"] else {}
                recovered = self._personalization_fallback(
                    self._personalization_context(dict(row), base_payload),
                    f"agent_error:{error[:120]}",
                )
                report = self._conn.execute("SELECT payload FROM stock_reports WHERE id = ?", (current["report_id"],)).fetchone()
                if report:
                    payload = json.loads(report["payload"])
                    payload["personalization"] = {
                        "status": "completed", "available": True,
                        "position_percent": row["position_percent"], "profit_loss_percent": row["profit_loss_percent"],
                        **recovered,
                    }
                    payload["personalized_analysis"] = recovered["overview"]
                    self._conn.execute("UPDATE stock_reports SET payload = ? WHERE id = ?", (json.dumps(payload, ensure_ascii=False), current["report_id"]))
                self._conn.execute("UPDATE stock_jobs SET personalization_status = 'completed', personalization_error = ?, updated_at = ? WHERE id = ?", (f"AI 复评未完成，已生成事实风险观察：{error[:180]}", self._now().isoformat(), job_id))
                self._conn.commit()

    @classmethod
    def _soften_personalization(cls, value: Any) -> Any:
        if isinstance(value, str):
            return soften_compliance_risk(value)
        if isinstance(value, list):
            return [cls._soften_personalization(item) for item in value]
        if isinstance(value, dict):
            return {key: cls._soften_personalization(item) for key, item in value.items()}
        return value

    @staticmethod
    def _personalization_context(job: dict[str, Any], base_payload: dict[str, Any]) -> dict[str, Any]:
        position = int(job.get("position_percent") or 0)
        profit_loss = int(job.get("profit_loss_percent") or 0)
        position_band = "低集中度" if position <= 20 else "中等集中度" if position <= 50 else "较高集中度" if position <= 80 else "高度集中"
        profit_band = "深度亏损" if profit_loss <= -30 else "一般亏损" if profit_loss <= -5 else "成本附近" if profit_loss < 5 else "一般盈利" if profit_loss < 30 else "较高盈利"
        technical = dict(base_payload.get("technical") or {})
        technical.pop("candles", None)
        research_report = base_payload.get("research_report") or base_payload.get("research_digest") or {}
        if isinstance(research_report, dict):
            research_content = str(research_report.get("content") or "")
            research_title = str(research_report.get("title") or "智能体研究综述")
            research_source = str(research_report.get("source") or "")
        else:
            research_content = str(research_report or "")
            research_title = "智能体研究综述"
            research_source = ""
        sources = [{key: item.get(key) for key in ("title", "source_name", "url", "published_at") if item.get(key)} for item in (base_payload.get("sources") or []) if isinstance(item, dict)]
        sections = [{"title": str(item.get("title") or "")[:80], "body": str(item.get("body") or "")[:360], "evidence_refs": item.get("evidence_refs") or []} for item in (base_payload.get("sections") or []) if isinstance(item, dict)]
        return {
            "stock": base_payload.get("stock") or {}, "position_percent": position, "profit_loss_percent": profit_loss,
            "position_band": position_band, "profit_loss_band": profit_band,
            "market_snapshot": base_payload.get("market_snapshot") or {}, "technical": technical,
            "fundamentals": base_payload.get("fundamentals") or {}, "capital_flow": base_payload.get("capital_flow") or {},
            "institutional_view": base_payload.get("institutional_view") or {}, "event_timeline": (base_payload.get("event_timeline") or [])[:8],
            "catalysts": (base_payload.get("catalysts") or [])[:8], "risk_factors": (base_payload.get("risk_factors") or [])[:8],
            "summary": str(base_payload.get("summary") or "")[:600], "sections": sections[:8], "sources": sources[:6],
            # The V3 report is the user-visible research artifact. Preserve its
            # complete stored body for the private follow-up instead of asking
            # the personalization agent to infer it from abbreviated sections.
            "research_report": {
                "title": research_title,
                "content": research_content[:80000],
                "source": research_source,
            },
        }

    @staticmethod
    def _first_personalization_text(value: dict[str, Any]) -> str:
        """Accept common agent field names without making one key a failure point."""
        for key in ("overview", "summary", "conclusion", "analysis", "content", "body", "message"):
            text = str(value.get(key) or "").strip()
            if len(text) >= 12:
                return text
        sections = value.get("sections") or value.get("blocks") or []
        if isinstance(sections, list):
            for item in sections:
                if isinstance(item, dict):
                    text = str(item.get("body") or item.get("content") or item.get("summary") or "").strip()
                else:
                    text = str(item).strip()
                if len(text) >= 12:
                    return text
        return ""

    @staticmethod
    def _personalization_fallback(context: dict[str, Any], agent_status: str = "") -> dict[str, Any]:
        """Produce a transparent risk observation from already verified private inputs.

        This is deliberately not an investment recommendation. It prevents an
        incomplete agent envelope from hiding the user's valid base research.
        """
        technical = context.get("technical") or {}
        snapshot = context.get("market_snapshot") or {}
        risks = [str(item).strip() for item in (context.get("risk_factors") or []) if str(item).strip()][:4]
        events = [item for item in (context.get("event_timeline") or []) if isinstance(item, dict)][:4]
        catalysts = [item for item in (context.get("catalysts") or []) if isinstance(item, dict)][:4]
        source_titles = [str(item.get("title") or "").strip() for item in (context.get("sources") or []) if isinstance(item, dict) and str(item.get("title") or "").strip()][:4]

        price = snapshot.get("last_price") or snapshot.get("price")
        support = technical.get("support")
        resistance = technical.get("resistance") or technical.get("pressure")
        technical_bits = []
        if price not in (None, ""):
            technical_bits.append(f"现价 {price}")
        if support not in (None, "") or resistance not in (None, ""):
            technical_bits.append(f"支撑/压力参考 {support if support not in (None, '') else '未返回'}/{resistance if resistance not in (None, '') else '未返回'}")
        for key, label in (("ma5", "MA5"), ("ma10", "MA10"), ("macd", "MACD"), ("rsi", "RSI"), ("kdj", "KDJ"), ("boll", "BOLL")):
            value = technical.get(key)
            if value not in (None, "", {}, []):
                technical_bits.append(f"{label} {value}")
        market_context = "；".join(technical_bits[:6]) or "技术指标数据暂未接入，需结合后续可用行情观察。"

        positives = [str(item.get("title") or item.get("summary") or "").strip() for item in catalysts if str(item.get("direction") or "") == "positive"]
        negatives = [str(item.get("title") or item.get("summary") or "").strip() for item in catalysts if str(item.get("direction") or "") == "negative"]
        unverified = [str(item.get("title") or item.get("summary") or "").strip() for item in events if str(item.get("type") or "") in {"watch", "disclosure"}]
        fallback_note = "智能体文字复评待补充，本次内容仅基于已核验基础数据生成。"
        return {
            "overview": f"当前仓位为{context['position_band']}，盈亏处于{context['profit_loss_band']}。{fallback_note}",
            "position_band": context["position_band"],
            "profit_loss_band": context["profit_loss_band"],
            "position_assessment": f"持仓集中度为{context['position_band']}；需结合单一标的波动、流动性和个人风险承受能力，持续评估集中度风险。",
            "profit_loss_assessment": f"当前盈亏处于{context['profit_loss_band']}。盈亏状态不等同于后续走势，避免仅以成本位置替代对基本面、趋势和风险事件的复核。",
            "market_context": market_context,
            "evidence_balance": {
                "positive": positives[:4],
                "negative": negatives[:4] or risks[:3],
                "disputes": [],
                "unverified": unverified[:4] or ["消息、资金或机构数据存在缺失，需等待后续核验。"],
            },
            "scenario_guidance": {
                "strong": "若价格趋势、量价和已披露事件同步改善，可关注这些信号是否持续确认。",
                "range": "若价格在支撑与压力之间反复，宜优先观察成交、技术信号和事件催化是否形成一致方向。",
                "weak": "若趋势、量价或风险事件转弱，需要重新审视集中度风险和风险承受能力。",
            },
            "risk_actions": [
                "若关键技术信号或公司披露发生变化，则应优先评估其对持仓风险的影响。",
                "可关注后续公告、行业数据和成交变化是否验证当前判断。",
            ],
            "evidence_refs": source_titles,
            "compliance_note": DISCLAIMER,
            "report_mode": "verified_data_fallback",
            "agent_status": agent_status or "unavailable",
            "recovery_note": fallback_note,
            "position_risk": f"持仓集中度为{context['position_band']}，应结合自身风险承受能力独立评估。",
            "profit_loss_context": f"盈亏处于{context['profit_loss_band']}，不构成交易建议。",
            "technical_range": {},
            "conditions": [],
            "actions": [],
        }

    async def _run_personalization_agent(self, job: dict[str, Any], base_payload: dict[str, Any]) -> dict[str, Any]:
        cfg = self._content_service.get_agent_settings()
        route = self._content_service.get_agent_task_prompt("stock_personalization")
        if not route or not route.enabled:
            raise RuntimeError("持仓个性化分析任务未在后台智能体统一设置中启用")
        client = create_agent_client(cfg, timeout_seconds=max(float(cfg.timeout_seconds), 150))
        context = self._personalization_context(job, base_payload)
        data = await client.run_task(
            route.task_name or "stock_personalized_review",
            input_payload=context,
            instructions=[route.prompt] if route.prompt.strip() else [],
            tools=list(route.tools or []),
            output_schema={"overview": "string", "position_assessment": "string", "profit_loss_assessment": "string", "market_context": "string", "evidence_balance": {"positive": ["string"], "negative": ["string"], "disputes": ["string"], "unverified": ["string"]}, "scenario_guidance": {"strong": "string", "range": "string", "weak": "string"}, "risk_actions": ["string"], "evidence_refs": ["source title"], "compliance_note": "string"},
        )
        raw = data.get("result") if isinstance(data.get("result"), dict) else data
        if not isinstance(raw, dict):
            return self._personalization_fallback(context, "invalid_response")
        overview = self._first_personalization_text(raw)
        agent_status = str(raw.get("agent_status") or (raw.get("_agent_meta") or {}).get("agent_status") or "success")
        if len(overview) < 12:
            return self._personalization_fallback(context, agent_status)
        evidence_balance = raw.get("evidence_balance") if isinstance(raw.get("evidence_balance"), dict) else {}
        scenarios = raw.get("scenario_guidance") if isinstance(raw.get("scenario_guidance"), dict) else {}
        position_assessment = str(raw.get("position_assessment") or raw.get("position_risk") or "请结合单一标的集中度和自身风险承受能力独立评估。")[:500]
        profit_assessment = str(raw.get("profit_loss_assessment") or raw.get("profit_loss_context") or "当前盈亏仅用于风险管理观察，不构成交易建议。")[:500]
        risk_actions = [str(item)[:260] for item in (raw.get("risk_actions") or raw.get("actions") or []) if str(item).strip()][:6]
        return {"overview": overview[:700], "position_band": context["position_band"], "profit_loss_band": context["profit_loss_band"], "position_assessment": position_assessment, "profit_loss_assessment": profit_assessment, "market_context": str(raw.get("market_context") or "技术与价格位置需结合可用指标观察。")[:700], "evidence_balance": {key: [str(item)[:260] for item in evidence_balance.get(key, []) if str(item).strip()][:5] for key in ("positive", "negative", "disputes", "unverified")}, "scenario_guidance": {key: str(scenarios.get(key) or "")[:500] for key in ("strong", "range", "weak")}, "risk_actions": risk_actions, "evidence_refs": [str(item)[:180] for item in raw.get("evidence_refs", []) if str(item).strip()][:8], "compliance_note": str(raw.get("compliance_note") or DISCLAIMER)[:500], "report_mode": "ai_research", "agent_status": agent_status, "position_risk": position_assessment, "profit_loss_context": profit_assessment, "technical_range": raw.get("technical_range") if isinstance(raw.get("technical_range"), dict) else {}, "conditions": [str(value)[:500] for value in scenarios.values() if value], "actions": risk_actions}

    def get_job(self, user_id: str, job_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM stock_jobs WHERE id = ? AND user_id = ? AND deleted_at IS NULL", (job_id, user_id)).fetchone()
        if not row:
            raise KeyError(job_id)
        return {"job_id": row["id"], "status": row["status"], "stock_code": row["stock_code"], "stock_name": row["stock_name"], "report_id": row["report_id"], "error": row["error"], "personalization_status": row["personalization_status"], "personalization_error": row["personalization_error"], "created_at": row["created_at"], "updated_at": row["updated_at"], "progress": self._progress_dict(row, str(row["status"]))}

    def get_report(self, user_id: str, report_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT payload FROM stock_reports WHERE id = ? AND user_id = ?", (report_id, user_id)).fetchone()
        if not row:
            raise KeyError(report_id)
        # Apply the current publication gate on read so historical reports are
        # cleaned without rewriting their stored payloads.
        payload = sanitize_public_stock_report(self._enrich_research_data(json.loads(row["payload"])))
        payload.setdefault("data_coverage", (payload.get("scores") or {}).get("coverage_percent", 0))
        payload.setdefault("missing_modules", (payload.get("scores") or {}).get("missing_modules", []))
        payload.setdefault("quality_warnings", payload.get("quality_warnings", []))
        return {"report_id": report_id, **payload}

    def history(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM stock_jobs WHERE user_id = ? AND deleted_at IS NULL ORDER BY created_at DESC LIMIT 30", (user_id,)).fetchall()
        return [self.get_job(user_id, row["id"]) for row in rows]

    def admin_jobs(self, status: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT j.*, u.email FROM stock_jobs j JOIN users u ON u.id = j.user_id"
        params: tuple = ()
        if status:
            query += " WHERE j.status = ?"
            params = (status,)
        query += " ORDER BY j.updated_at DESC LIMIT 100"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        settings = market_chart_service.get_settings()
        source = settings.get("mcp_source") if settings.get("stock_research_provider") == "agent_mcp" else settings.get("stock_research_provider")
        return [{"job_id": row["id"], "user": row["email"], "stock_code": row["stock_code"], "stock_name": row["stock_name"], "status": row["status"], "progress": self._progress_dict(row, str(row["status"])), "personalization_status": row["personalization_status"], "personalization_error": row["personalization_error"], "data_source": source, "a_data_fallback_enabled": bool(settings.get("stock_a_data_fallback_enabled", True)), "error": row["error"], "created_at": row["created_at"], "updated_at": row["updated_at"]} for row in rows]

    def admin_job_detail(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT j.*, u.email, b.payload, b.compliance_status FROM stock_jobs j JOIN users u ON u.id = j.user_id JOIN stock_bases b ON b.id = j.base_id WHERE j.id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(job_id)
        payload = self._enrich_research_data(json.loads(row["payload"])) if row["payload"] else None
        return {"job_id": row["id"], "user": row["email"], "stock_code": row["stock_code"], "stock_name": row["stock_name"], "status": row["status"], "progress": self._progress_dict(row, str(row["status"])), "personalization_status": row["personalization_status"], "personalization_error": row["personalization_error"], "error": row["error"], "compliance_status": row["compliance_status"], "payload": payload}

    def admin_retry(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT base_id FROM stock_jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                raise KeyError(job_id)
            now = self._now().isoformat()
            self._conn.execute("UPDATE stock_bases SET status = 'queued', retry_count = 0, error = NULL, updated_at = ? WHERE id = ?", (now, row["base_id"]))
            self._conn.execute("UPDATE stock_jobs SET status = 'queued', retry_count = 0, error = NULL, progress_stage='queued', progress_percent=5, progress_message='等待分析资源', started_at=NULL, heartbeat_at=?, updated_at = ? WHERE id = ?", (now, now, job_id))
            self._conn.commit()
        self._queue.put_nowait(("base", row["base_id"]))
        return self.get_job_for_admin(job_id)

    def get_job_for_admin(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM stock_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(job_id)
        return {"job_id": row["id"], "status": row["status"], "error": row["error"], "updated_at": row["updated_at"], "progress": self._progress_dict(row, str(row["status"]))}

    def admin_delete(self, job_id: str) -> None:
        with self._lock:
            row = self._conn.execute("SELECT id FROM stock_jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                raise KeyError(job_id)
            self._conn.execute("DELETE FROM stock_reports WHERE job_id = ?", (job_id,))
            self._conn.execute("DELETE FROM stock_jobs WHERE id = ?", (job_id,))
            self._conn.commit()

    def delete_user_job(self, user_id: str, job_id: str) -> None:
        """Delete one terminal report owned by the current user."""
        with self._lock:
            row = self._conn.execute(
                "SELECT base_id, status FROM stock_jobs WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
                (job_id, user_id),
            ).fetchone()
            if not row:
                raise KeyError(job_id)
            if row["status"] not in {"completed", "needs_review", "failed"}:
                raise ValueError("报告仍在生成中，完成后才可删除")
            report_delete = self._conn.execute(
                "DELETE FROM stock_reports WHERE job_id = ? AND user_id = ?",
                (job_id, user_id),
            )
            self._conn.execute("DELETE FROM stock_master_reviews WHERE job_id = ? AND user_id = ?", (job_id, user_id))
            now = self._now().isoformat()
            job_delete = self._conn.execute(
                "UPDATE stock_jobs SET deleted_at = ?, report_id = NULL, updated_at = ? WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
                (now, now, job_id, user_id),
            )
            if job_delete.rowcount != 1:
                self._conn.rollback()
                raise KeyError(job_id)
            remaining = self._conn.execute(
                "SELECT COUNT(*) AS count FROM stock_jobs WHERE base_id = ? AND deleted_at IS NULL",
                (row["base_id"],),
            ).fetchone()["count"]
            if not remaining:
                self._conn.execute("DELETE FROM stock_bases WHERE id = ?", (row["base_id"],))
            self._conn.commit()
            if self._conn.execute("SELECT 1 FROM stock_jobs WHERE id = ? AND deleted_at IS NULL", (job_id,)).fetchone():
                self._conn.rollback()
                raise RuntimeError("报告删除未持久化")

    def delete_user_data(self, user_id: str) -> None:
        """Remove private task and report records when an account is erased."""
        with self._lock:
            self._conn.execute("DELETE FROM stock_reports WHERE user_id = ?", (user_id,))
            self._conn.execute("DELETE FROM stock_jobs WHERE user_id = ?", (user_id,))
            self._conn.execute("DELETE FROM stock_bases WHERE id NOT IN (SELECT DISTINCT base_id FROM stock_jobs)")
            self._conn.commit()

    def admin_update_payload(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT base_id, status FROM stock_jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                raise KeyError(job_id)
            if row["status"] not in {"needs_review", "failed"}:
                raise ValueError("只有需复核或失败任务可以编辑")
            base = self._conn.execute("SELECT payload FROM stock_bases WHERE id = ?", (row["base_id"],)).fetchone()
            current = json.loads(base["payload"]) if base and base["payload"] else {}
            merged = {**current, **payload}
            sections = merged.get("sections") if isinstance(merged.get("sections"), list) else []
            sources = merged.get("sources") if isinstance(merged.get("sources"), list) else []
            valid_sources = [item for item in sources if isinstance(item, dict) and str(item.get("url") or item.get("source_url") or "").startswith(("http://", "https://"))]
            compliance, hits = review_text([str(merged.get("title") or ""), str(merged.get("summary") or ""), *(str(item.get("body") or "") for item in sections if isinstance(item, dict))])
            next_status = "completed" if sections and len(valid_sources) >= 2 and compliance == "approved" else "needs_review"
            merged["sources"] = valid_sources
            now = self._now().isoformat()
            self._conn.execute("UPDATE stock_bases SET payload = ?, status = ?, compliance_status = ?, error = ?, updated_at = ? WHERE id = ?", (json.dumps(merged, ensure_ascii=False), next_status, compliance, "；".join(hits) if hits else None, now, row["base_id"]))
            self._conn.execute("UPDATE stock_jobs SET status = ?, error = ?, updated_at = ? WHERE id = ?", (next_status, "；".join(hits) if hits else None, now, job_id))
            self._conn.commit()
        if next_status == "completed":
            self._create_private_report(job_id)
        return self.get_job_for_admin(job_id)


stock_analysis_service: StockAnalysisService | None = None

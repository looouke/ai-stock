from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import httpx


def is_direct_evidence_url(value: str) -> bool:
    try:
        parsed = urlparse(str(value or "").strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    target = f"{parsed.netloc.lower()}{parsed.path.lower()}"
    blocked = ("google.", "bing.", "baidu.com/s", "so.com/s", "sogou.com/web", "tavily.com/search")
    return not any(token in target for token in blocked)

from app.agents.unified_client import create_agent_client, normalize_provider, provider_label
from app.core.config import settings
from app.models.schemas import (
    AdminAgentSettings,
    AdminAgentStatus,
    AdminAgentTaskPromptConfig,
    AdminAgentTaskPromptResponse,
    AdminAIContentGenerateRequest,
    AdminAIContentItem,
    AdminAIContentResponse,
    AdminAIContentUpdate,
    AdminCalendarActionResponse,
    AdminCalendarBulkAction,
)


class AdminContentService:
    def __init__(self) -> None:
        self._store_path = Path(__file__).resolve().parents[2] / "data" / "admin_content_store.json"
        self._agent_settings = AdminAgentSettings(
            enabled=bool(settings.openclaw_endpoint),
            provider="http_task",
            protocol="json_http",
            endpoint=settings.openclaw_endpoint or "",
            api_key=settings.openclaw_api_key or "",
            timeout_seconds=int(settings.openclaw_timeout_seconds),
            calendar_collect_task=settings.openclaw_calendar_task,
            calendar_summary_task=settings.openclaw_calendar_summary_task,
            stock_analysis_task=settings.openclaw_report_task,
            question_answer_task=settings.openclaw_question_task,
        )
        self._agent_task_prompts = self._default_agent_task_prompts()
        self._site_navigation: dict[str, str] = {"log_url": ""}
        self._content_pool: dict[str, AdminAIContentItem] = {}
        self._load_store()

    def get_site_navigation(self) -> dict[str, str]:
        return {"log_url": str(self._site_navigation.get("log_url") or "")}

    def update_site_navigation(self, log_url: str) -> dict[str, str]:
        self._site_navigation = {"log_url": log_url}
        self._save_store()
        return self.get_site_navigation()

    def get_agent_settings(self) -> AdminAgentSettings:
        return self._agent_settings

    def get_agent_settings_public(self) -> AdminAgentSettings:
        """Never expose a saved provider secret through the admin read API."""
        data = self._agent_settings.model_dump()
        data["api_key"] = ""
        return AdminAgentSettings(**data)

    def update_agent_settings(self, payload: AdminAgentSettings) -> AdminAgentSettings:
        data = payload.model_dump()
        if not data.get("api_key"):
            data["api_key"] = self._agent_settings.api_key
        data["provider"] = normalize_provider(data.get("provider"), data.get("protocol"))
        payload = AdminAgentSettings(**data)
        self._agent_settings = payload
        self._save_store()
        return self.get_agent_settings_public()

    def list_agent_task_prompts(self) -> AdminAgentTaskPromptResponse:
        self._ensure_agent_task_prompt_defaults()
        self._sort_agent_task_prompts()
        return AdminAgentTaskPromptResponse(
            count=len(self._agent_task_prompts),
            items=self._agent_task_prompts,
        )

    def update_agent_task_prompts(
        self,
        payload: AdminAgentTaskPromptResponse,
    ) -> AdminAgentTaskPromptResponse:
        items = []
        for item in payload.items:
            data = item.model_dump()
            data["tools"] = [str(tool).strip() for tool in item.tools if str(tool).strip()]
            if item.module == "stock" and item.enabled:
                missing = [token for token in ("{{stock_name}}", "{{stock_code}}") if token not in data["prompt"]]
                if missing:
                    raise ValueError("个股分析 Prompt 必须包含 {{stock_name}} 和 {{stock_code}} 占位符")
            items.append(AdminAgentTaskPromptConfig(**data))
        self._agent_task_prompts = items
        self._ensure_agent_task_prompt_defaults()
        self._save_store()
        return self.list_agent_task_prompts()

    def get_agent_task_prompt(self, module: str) -> AdminAgentTaskPromptConfig | None:
        self._ensure_agent_task_prompt_defaults()
        for item in self._agent_task_prompts:
            if item.module == module:
                return item
        return None

    async def check_agent_status(self) -> AdminAgentStatus:
        cfg = self._agent_settings
        provider = normalize_provider(cfg.provider, cfg.protocol)
        if not cfg.enabled:
            return AdminAgentStatus(configured=False, ok=False, message="\u667a\u80fd\u4f53\u670d\u52a1\u672a\u542f\u7528")
        if provider not in {"mock", "hermes_local"} and not cfg.endpoint:
            return AdminAgentStatus(configured=False, ok=False, message="\u672a\u914d\u7f6e\u667a\u80fd\u4f53\u63a5\u53e3\u5730\u5740")
        if provider == "hermes_local" and not (cfg.command or cfg.endpoint):
            return AdminAgentStatus(configured=False, ok=False, message="\u672a\u914d\u7f6e Hermes \u547d\u4ee4")
        try:
            await create_agent_client(cfg, timeout_seconds=min(cfg.timeout_seconds, 15)).run_task(
                "health_check",
                input_payload={"ping": "ok"},
                output_schema={"status": "string"},
                tools=[],
                instructions=["Return a JSON object with a status field."],
            )
        except Exception as exc:
            # Older HTTP bridges can execute production tasks but do not expose
            # the optional health_check task. Preserve compatibility while new
            # providers use the real-task path above.
            if provider == "http_task" and await self._http_health_fallback(cfg):
                return AdminAgentStatus(
                    configured=True,
                    ok=True,
                    message=f"\u667a\u80fd\u4f53\u8fde\u63a5\u6b63\u5e38 ({provider_label(provider)})",
                )
            return AdminAgentStatus(
                configured=True,
                ok=False,
                message=self._format_agent_error(str(exc) or exc.__class__.__name__, provider),
            )
        return AdminAgentStatus(
            configured=True,
            ok=True,
            message=f"\u667a\u80fd\u4f53\u8fde\u63a5\u6b63\u5e38 ({provider_label(provider)})",
        )

    async def _http_health_fallback(self, cfg: AdminAgentSettings) -> bool:
        endpoint = cfg.endpoint.rstrip("/")
        health_url = endpoint.rsplit("/", 1)[0] + "/health" if endpoint.endswith("/task") else endpoint + "/health"
        headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
        try:
            async with httpx.AsyncClient(timeout=min(cfg.timeout_seconds, 15), trust_env=False) as client:
                response = await client.get(health_url, headers=headers)
                response.raise_for_status()
                return isinstance(response.json(), dict)
        except Exception:
            return False

        # Kept below for migration reference; the unified return above owns runtime checks.
        if not cfg.enabled:
            return AdminAgentStatus(configured=False, ok=False, message="智能体总开关未启用")
        if not cfg.endpoint:
            return AdminAgentStatus(configured=False, ok=False, message="智能体接口地址未配置")
        if cfg.provider == "picoclaw_bridge":
            return await self._check_picoclaw_bridge_status(cfg)
        client_class = PicoClawAgentClient if cfg.provider == "picoclaw" else OpenClawAgentClient
        client = client_class(
            cfg.endpoint,
            api_key=cfg.api_key or None,
            timeout_seconds=min(cfg.timeout_seconds, 15),
        )
        try:
            await client.run_task(
                "health_check",
                input_payload={"ping": "hello"},
                output_schema={"status": "string"},
                tools=[],
            )
        except Exception as exc:
            return AdminAgentStatus(
                configured=True,
                ok=False,
                message=self._format_agent_error(str(exc) or exc.__class__.__name__, cfg.provider),
            )
        return AdminAgentStatus(configured=True, ok=True, message="智能体接口响应正常")

    async def _check_picoclaw_bridge_status(self, cfg: AdminAgentSettings) -> AdminAgentStatus:
        health_url = cfg.endpoint.rsplit("/", 1)[0] + "/health" if cfg.endpoint.endswith("/task") else cfg.endpoint.rstrip("/") + "/health"
        headers = {}
        if cfg.api_key:
            headers["Authorization"] = f"Bearer {cfg.api_key}"
        try:
            async with httpx.AsyncClient(timeout=min(cfg.timeout_seconds, 15), trust_env=False) as client:
                response = await client.get(health_url, headers=headers)
                response.raise_for_status()
                data = response.json()
        except Exception as exc:
            return AdminAgentStatus(
                configured=True,
                ok=False,
                message=self._format_agent_error(str(exc) or exc.__class__.__name__, cfg.provider),
            )
        tasks = data.get("tasks") or data.get("available_tasks") or data.get("registered_tasks") or []
        task_text = f"；可用任务：{', '.join(tasks)}" if isinstance(tasks, list) and tasks else ""
        return AdminAgentStatus(configured=True, ok=True, message=f"智能体连接正常{task_text}")

    def list_ai_content(self, module: str | None = None, status: str | None = None) -> AdminAIContentResponse:
        # Individual-stock reports are private user records. Their exception
        # review lives in StockAnalysisService, not in the public content pool.
        items = [item for item in self._content_pool.values() if item.module != "stock"]
        if module:
            items = [item for item in items if item.module == module]
        # Older builds could create a static market placeholder through the
        # generic sample endpoint. It is not an agent result and must never
        # be mistaken for a generated market report in the review workflow.
        if module == "market":
            items = [item for item in items if not self._is_legacy_market_sample(item)]
        if status:
            items = [item for item in items if item.status == status]
        items.sort(key=lambda item: item.updated_at, reverse=True)
        return AdminAIContentResponse(count=len(items), items=items)

    def list_public_notices(self) -> list[dict]:
        """Expose only administrator-published notice fields to public pages."""
        items = [
            item for item in self._content_pool.values()
            if item.module == "notice" and item.status == "published"
        ]
        items.sort(key=lambda item: item.updated_at, reverse=True)
        return [
            {
                "id": item.id,
                "title": item.title,
                "summary": item.summary,
                "body": item.body,
                "published_at": item.updated_at,
            }
            for item in items[:8]
        ]

    def update_ai_content(self, item_id: str, payload: AdminAIContentUpdate) -> AdminAIContentItem:
        item = self._require_content_item(item_id)
        data = item.model_dump()
        for key, value in payload.model_dump(exclude_unset=True).items():
            if value is not None:
                data[key] = value
        data["updated_at"] = self._now()
        data["compliance_note"] = data.get("compliance_note") or "管理员已编辑"
        self._content_pool[item_id] = AdminAIContentItem(**data)
        self._save_store()
        return self._content_pool[item_id]

    def publish_ai_content(self, payload: AdminCalendarBulkAction) -> AdminCalendarActionResponse:
        return self._set_status(payload.ids, "published", "管理员上架")

    def unpublish_ai_content(self, payload: AdminCalendarBulkAction) -> AdminCalendarActionResponse:
        return self._set_status(payload.ids, "offline", "管理员下架")

    def delete_ai_content(self, payload: AdminCalendarBulkAction) -> AdminCalendarActionResponse:
        affected = 0
        for item_id in payload.ids:
            if item_id in self._content_pool:
                del self._content_pool[item_id]
                affected += 1
        if affected:
            self._save_store()
        return AdminCalendarActionResponse(
            status="ok",
            affected=affected,
            message=f"已删除 {affected} 条 AI 内容",
        )

    def auto_review_ai_content(self, module: str | None = None) -> AdminCalendarActionResponse:
        candidates = [
            item
            for item in self.list_ai_content(module=module, status="draft").items
            if self._auto_review_passes(item)
        ]
        return self._set_status([item.id for item in candidates], "published", "自动审核通过")

    async def generate_sample_ai_content(self, payload: AdminAIContentGenerateRequest) -> AdminAIContentItem:
        now = self._now()
        module = payload.module or "market"
        if module == "market":
            raise ValueError("Market reports must be generated through /market/reports/generate")
        if module == "stock":
            raise ValueError("Stock reports are private user content; use /stock-jobs instead")
        target_ref = payload.target_ref.strip() or self._default_target_ref(module)
        title, summary, body, task_name = self._sample_content(module, target_ref)
        item = AdminAIContentItem(
            id=f"ai-{module}-{uuid4().hex[:10]}",
            module=module,
            title=title,
            summary=summary,
            body=body,
            status="draft",
            source="Agent 输出池",
            target_ref=target_ref,
            task_name=task_name,
            risk_level="low",
            compliance_note="待管理员审核，仅供参考，不构成投资建议。",
            created_at=now,
            updated_at=now,
        )
        self._content_pool[item.id] = item
        self._save_store()
        return item

    @staticmethod
    def _is_legacy_market_sample(item: AdminAIContentItem) -> bool:
        """Recognize the pre-Bridge demo record without hiding real failures."""
        return (
            item.module == "market"
            and item.task_name == "market_analysis"
            and not item.payload
            and item.source in {"Agent", "Agent output pool", "Agent 输出池"}
        )

    def add_agent_output(
        self,
        module: str,
        title: str,
        summary: str,
        body: str,
        target_ref: str = "",
        task_name: str = "",
        risk_level: str = "low",
        payload: dict | None = None,
        compliance_note: str = "待管理员审核",
    ) -> AdminAIContentItem:
        now = self._now()
        item = AdminAIContentItem(
            id=f"ai-{module}-{uuid4().hex[:10]}",
            module=module,
            title=title,
            summary=summary,
            body=body,
            status="draft",
            source="Agent",
            target_ref=target_ref,
            task_name=task_name,
            risk_level=risk_level,
            compliance_note=compliance_note,
            payload=payload or {},
            created_at=now,
            updated_at=now,
        )
        self._content_pool[item.id] = item
        self._save_store()
        return item

    def _set_status(self, ids: list[str], status: str, note: str) -> AdminCalendarActionResponse:
        affected = 0
        for item_id in ids:
            item = self._content_pool.get(item_id)
            if not item:
                continue
            data = item.model_dump()
            data["status"] = status
            data["compliance_note"] = note
            data["updated_at"] = self._now()
            self._content_pool[item_id] = AdminAIContentItem(**data)
            affected += 1
        self._save_store()
        return AdminCalendarActionResponse(
            status="ok",
            affected=affected,
            message=f"已处理 {affected} 条 AI 内容",
        )

    def _auto_review_passes(self, item: AdminAIContentItem) -> bool:
        blocked_words = ["稳赚", "必涨", "必赚", "无风险", "保证收益", "满仓买入"]
        text = f"{item.title}\n{item.summary}\n{item.body}"
        if item.risk_level not in {"low", "medium"}:
            return False
        if len(item.title.strip()) < 8 or len(item.summary.strip()) < 20:
            return False
        if item.module == "market":
            payload = item.payload or {}
            expected_markets = {"沪市", "深市", "创业板"}
            snapshots = payload.get("market_snapshots") if isinstance(payload.get("market_snapshots"), list) else []
            markets = {str(snapshot.get("market") or "") for snapshot in snapshots if isinstance(snapshot, dict)}
            sources = payload.get("sources") if isinstance(payload.get("sources"), list) else []
            valid_sources = [item for item in sources if isinstance(item, dict) and is_direct_evidence_url(item.get("url") or "")]
            has_risk = bool(payload.get("risk_factors")) or "风险" in item.body
            if payload.get("market_open") is not True or not expected_markets.issubset(markets) or len(valid_sources) < 2 or not has_risk:
                return False
        return not any(word in text for word in blocked_words)

    def _require_content_item(self, item_id: str) -> AdminAIContentItem:
        item = self._content_pool.get(item_id)
        if not item:
            raise KeyError(item_id)
        return item

    def _sample_content(self, module: str, target_ref: str) -> tuple[str, str, str, str]:
        task_map = {
            "market": self._agent_settings.market_analysis_task,
            "stock": self._agent_settings.stock_analysis_task,
            "calendar": self._agent_settings.calendar_summary_task,
            "question": self._agent_settings.question_answer_task,
            "screening": self._agent_settings.stock_screening_task,
        }
        task_name = task_map.get(module, "agent_content_review")
        title_map = {
            "market": f"{target_ref} 大盘 AI 分析",
            "stock": f"{target_ref} 个股 AI 分析报告",
            "calendar": f"{target_ref} 财经日历 AI 摘要",
            "question": f"{target_ref} 财经问答草稿",
            "screening": f"{target_ref} 量化选股结果",
        }
        summary = "该内容由智能体生成后进入后台审核池，管理员可编辑、自动审核、上架或下架。"
        body = (
            "这是 AI 内容审核池的示例草稿。正式接入后，大盘分析、个股分析、财经日历摘要、"
            "财经问答和量化选股结果都会先写入这里，经过合规校验和管理员确认后再进入前台展示。"
        )
        return title_map.get(module, f"{target_ref} AI 内容草稿"), summary, body, task_name

    def _default_target_ref(self, module: str) -> str:
        if module == "stock":
            return "600519"
        if module == "calendar":
            return datetime.now().date().isoformat()
        if module == "question":
            return "财经问题"
        if module == "screening":
            return "低估值高股息"
        return "沪深市场"

    def _default_agent_task_prompts(self) -> list[AdminAgentTaskPromptConfig]:
        return [
            AdminAgentTaskPromptConfig(
                module="calendar_collect",
                label="财经日历采集",
                task_name="calendar_news_collect",
                tools=["baidu-search", "duckduckgo-search", "announcement-search", "news-search"],
                output_usage="进入财经日历新闻池，管理员审核后上架。",
                prompt=(
                    "采集指定日期或月份的中国 A 股财经日历信息。优先使用可核验的第三方新闻页、"
                    "交易所公告、监管机构公告和上市公司公告。不要返回搜索引擎结果页。"
                    "每条结果必须包含 title、summary、source_name、source_url、time、category、importance、tags。"
                ),
            ),
            AdminAgentTaskPromptConfig(
                module="calendar_summary",
                label="财经日历摘要",
                task_name="calendar_summary_generate",
                tools=["baidu-search", "duckduckgo-search", "calendar-news", "announcement-search"],
                output_usage="生成首页缩略摘要和日历详情页摘要，先进 AI 内容审核池。",
                prompt=(
                    "基于已采集的财经日历新闻和公开来源，生成结构化摘要。"
                    "按宏观数据、央行政策、财报/公告、IPO、国际事件、市场风险分类。"
                    "输出需包含 summary、bullets、sections、sources、risk_factors 和 compliance_note。"
                ),
            ),
            AdminAgentTaskPromptConfig(
                module="calendar_event_extract",
                label="财经日历事件提炼",
                task_name="calendar_event_extract",
                tools=[],
                output_usage="从原始新闻池提炼为可审核上架的财经日历事件节点。",
                prompt=(
                    "你是财经日历编辑。请从输入的原始新闻池中提炼真正适合放入财经日历的事件节点，"
                    "不要简单复述新闻标题。优先识别未来几天和当天的重要时间节点，例如央行利率/LPR/MLF、"
                    "重要宏观数据公布、美联储议息、重大地缘政治转折、交易所/监管政策、财报披露窗口、IPO申购上市、"
                    "上市公司重大公告。每个事件必须有明确日期，能确定时间则写 HH:MM，不能确定则写“全天”或“待公布”。"
                    "输出 events[]，每项包含 date、time、category、title、summary、impact、importance、source_name、source_url、tags。"
                    "summary 要说明为什么这个节点重要以及可能影响哪些市场变量，禁止给出确定性投资建议。"
                ),
            ),
            AdminAgentTaskPromptConfig(
                module="market",
                label="大盘分析",
                task_name="market_report_generate",
                tools=["market-data", "baidu-search", "duckduckgo-search", "news-search"],
                output_usage="用于首页大盘卡片和大盘详情页，后台审核后展示。",
                prompt=(
                    "围绕指定交易日 A 股市场，说明市场方向与分化、成交和风格、板块轮动、"
                    "资金偏好、政策或外部变量，以及后续观察重点。结论应基于已取得的公开证据，"
                    "不提供确定性买卖建议。"
                ),
            ),
            AdminAgentTaskPromptConfig(
                module="stock",
                label="个股分析",
                task_name="stock_report_v3_generate",
                tools=[],
                output_usage="用于个股页 AI report，后台审核后展示。",
                prompt=(
                    "请对 {{stock_name}}（{{stock_code}}）进行全面、深入且可读性强的个股研究，"
                    "形成一份可直接给用户阅读的完整报告。"
                ),
            ),
            AdminAgentTaskPromptConfig(
                module="stock_personalization",
                label="持仓个性化分析",
                task_name="stock_personalized_review",
                tools=[],
                output_usage="基础报告完成后，结合用户私有持仓和盈亏生成仅该用户可读的个性化复评。",
                prompt=(
                    "基于输入的完整个股研究报告、真实行情摘要及用户仓位和盈亏信息，"
                    "生成持仓个性化风险观察。重点解释持仓集中度、盈亏状态、研究结论与"
                    "技术风险之间的关系，给出条件式观察，不重复完整基础报告。"
                    "不得给出买卖指令、仓位调整、目标价、止损价或收益承诺。"
                ),
            ),
            AdminAgentTaskPromptConfig(
                module="question",
                label="财经问答",
                task_name="financial_question_answer",
                tools=["baidu-search", "duckduckgo-search", "news-search"],
                output_usage="用于会员财经问答，必要时进入审核池。",
                prompt=(
                    "回答用户的财经和股票相关问题。回答必须基于公开信息和可核验来源，区分事实、推断和不确定性。"
                    "避免承诺收益、避免直接指令式买卖建议，结尾保留仅供参考的合规提示。"
                ),
            ),
            AdminAgentTaskPromptConfig(
                module="screening",
                label="量化选股",
                task_name="stock_screening",
                tools=["market-data", "financial-data", "announcement-search"],
                output_usage="用于会员量化选股，结果先进审核池或标注风险后展示。",
                prompt=(
                    "根据用户选择的量化指标生成候选股票草案。说明筛选条件、候选理由、数据缺口和风险。"
                    "结果仅作为研究线索，不得包装为确定性投资组合。"
                ),
            ),
        ]

    def _ensure_agent_task_prompt_defaults(self) -> None:
        existing = {item.module for item in self._agent_task_prompts}
        for item in self._default_agent_task_prompts():
            if item.module not in existing:
                self._agent_task_prompts.append(item)
        # V3 has a fixed base task contract. Existing installations may keep
        # their research direction and allowed tools, but cannot route member
        # reports through the retired collection/research handlers.
        default_stock = next((item for item in self._default_agent_task_prompts() if item.module == "stock"), None)
        for item in self._agent_task_prompts:
            if item.module == "stock":
                item.task_name = "stock_report_v3_generate"
                if default_stock and str(item.prompt).startswith("你是经验丰富的 A 股个股研究智能体编辑"):
                    item.prompt = default_stock.prompt

    def _sort_agent_task_prompts(self) -> None:
        order = {
            "calendar_collect": 10,
            "calendar_event_extract": 20,
            "calendar_summary": 30,
            "market": 40,
            "stock": 50,
            "stock_personalization": 55,
            "question": 60,
            "screening": 70,
        }
        self._agent_task_prompts.sort(key=lambda item: (order.get(item.module, 999), item.module))

    def _now(self) -> str:
        return datetime.now().isoformat(timespec="seconds")

    def _format_agent_error(self, message: str, provider: str) -> str:
        provider = normalize_provider(provider)
        lowered = message.lower()
        if "timeout" in lowered:
            return "\u667a\u80fd\u4f53\u8fde\u63a5\u8d85\u65f6\uff0c\u8bf7\u786e\u8ba4\u670d\u52a1\u5df2\u542f\u52a8\u4e14\u7f51\u7edc\u53ef\u8fbe\u3002"
        if "no such file" in lowered or "not found" in lowered:
            return "\u667a\u80fd\u4f53\u547d\u4ee4\u4e0d\u5b58\u5728\uff0c\u8bf7\u68c0\u67e5\u547d\u4ee4\u8def\u5f84\u6216\u63a5\u53e3\u5730\u5740\u3002"
        if "connection" in lowered or "connecterror" in lowered:
            return "\u65e0\u6cd5\u8fde\u63a5\u667a\u80fd\u4f53\u670d\u52a1\uff0c\u8bf7\u786e\u8ba4\u5730\u5740\u3001\u534f\u8bae\u548c\u670d\u52a1\u72b6\u6001\u3002"
        return f"\u667a\u80fd\u4f53\u8c03\u7528\u5931\u8d25 ({provider_label(provider)})\uff1a{message[:180]}"

        # Legacy provider-specific messages below are intentionally unreachable.
        if message in {"TimeoutError", "ReadTimeout", "ConnectTimeout"}:
            if provider == "picoclaw_bridge":
                return "智能体连接超时，请确认服务已启动、地址可达且接口路径正确。"
            return "连接智能体接口超时，请确认服务已启动且网络可达。"
        if provider == "picoclaw" and "HTTP 404" in message:
            return "智能体 WebSocket 路由不存在，请确认协议和接口地址正确。"
        if provider == "picoclaw_bridge" and "Connection" in message:
            return "无法连接智能体服务，请确认服务已启动并监听配置的接口地址。"
        return message

    def _load_store(self) -> None:
        if not self._store_path.exists():
            return
        try:
            data = json.loads(self._store_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if data.get("agent_settings"):
            agent_data = dict(data["agent_settings"])
            agent_data["provider"] = normalize_provider(agent_data.get("provider"), agent_data.get("protocol"))
            agent_data.setdefault("protocol", "json_http")
            agent_data.setdefault("command", "")
            agent_data.setdefault("model", "")
            if agent_data.get("stock_analysis_task") == "stock_report_v2_generate":
                agent_data["stock_analysis_task"] = "stock_report_v3_generate"
            self._agent_settings = AdminAgentSettings(**agent_data)
        if data.get("agent_task_prompts"):
            self._agent_task_prompts = [
                AdminAgentTaskPromptConfig(**item)
                for item in data.get("agent_task_prompts", [])
                if item.get("module")
            ]
            self._ensure_agent_task_prompt_defaults()
        if isinstance(data.get("site_navigation"), dict):
            self._site_navigation = {"log_url": str(data["site_navigation"].get("log_url") or "")}
        self._content_pool = {
            item["id"]: AdminAIContentItem(**item)
            for item in data.get("content_pool", [])
            if item.get("id")
        }

    def _save_store(self) -> None:
        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "agent_settings": self._agent_settings.model_dump(),
            "agent_task_prompts": [item.model_dump() for item in self._agent_task_prompts],
            "site_navigation": self.get_site_navigation(),
            "content_pool": [item.model_dump() for item in self._content_pool.values()],
        }
        self._store_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

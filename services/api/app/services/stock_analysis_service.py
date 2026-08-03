from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.agents.openclaw_client import OpenClawAgentClient
from app.compliance.guard import DISCLAIMER, review_text
from app.services.account_service import account_service
from app.services.stock_data_service import stock_data_service


class StockAnalysisService:
    WORKERS = 2
    CACHE_SECONDS = 600

    def __init__(self, content_service) -> None:
        self._content_service = content_service
        path = Path(__file__).resolve().parents[2] / "data" / "app.sqlite3"
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._queue: asyncio.Queue[str] = asyncio.Queue()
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
                """
            )
            self._conn.commit()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)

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

    def start(self) -> None:
        if self._workers:
            return
        self._stopping.clear()
        with self._lock:
            self._conn.execute("UPDATE stock_jobs SET status = 'queued', updated_at = ? WHERE status = 'running'", (self._now().isoformat(),))
            rows = self._conn.execute("SELECT DISTINCT base_id FROM stock_jobs WHERE status = 'queued'").fetchall()
            self._conn.commit()
        for row in rows:
            self._queue.put_nowait(row["base_id"])
        self._workers = [asyncio.create_task(self._worker_loop()) for _ in range(self.WORKERS)]

    async def stop(self) -> None:
        self._stopping.set()
        for _ in self._workers:
            self._queue.put_nowait("")
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers = []

    async def _worker_loop(self) -> None:
        while not self._stopping.is_set():
            base_id = await self._queue.get()
            try:
                if base_id:
                    await self._process_base(base_id)
            finally:
                self._queue.task_done()

    def create_job(self, user: dict[str, Any], stock_input: str, market: str, position_percent: int, profit_loss_percent: int, consume_quota: bool = True) -> dict[str, Any]:
        stock_code, stock_name = self._canonical_stock(stock_input)
        if market != "CN":
            raise ValueError("第一版仅支持 A 股")
        if consume_quota and not account_service.consume_quota(user):
            raise PermissionError("今日个股分析额度已用完")
        now = self._now()
        cache_key = f"{market}:{stock_code}"
        with self._lock:
            base = self._conn.execute(
                "SELECT * FROM stock_bases WHERE cache_key = ? AND created_ts >= ? ORDER BY created_ts DESC LIMIT 1",
                (cache_key, now.timestamp() - self.CACHE_SECONDS),
            ).fetchone()
            # A rejected or failed cached base has no reusable private report.
            # Create a fresh run so a corrected agent or transient outage does
            # not leave later users permanently attached to the old failure.
            if not base or base["status"] in {"failed", "needs_review"}:
                base_id = str(uuid4())
                self._conn.execute(
                    "INSERT INTO stock_bases VALUES (?, ?, ?, ?, ?, 'queued', NULL, NULL, NULL, 0, ?, ?)",
                    (base_id, cache_key, stock_code, stock_name, market, now.timestamp(), now.isoformat()),
                )
                should_queue = True
                base_status = "queued"
            else:
                base_id, base_status = base["id"], base["status"]
                should_queue = False
            job_id = str(uuid4())
            status = "completed" if base_status == "completed" else ("needs_review" if base_status == "needs_review" else "queued")
            inherited_error = base["error"] if status == "needs_review" else None
            self._conn.execute(
                "INSERT INTO stock_jobs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, 0, ?, ?)",
                (job_id, user["id"], base_id, stock_code, stock_name, market, position_percent, profit_loss_percent, status, inherited_error, now.isoformat(), now.isoformat()),
            )
            self._conn.commit()
        if status == "completed":
            self._create_private_report(job_id)
        elif should_queue:
            self._queue.put_nowait(base_id)
        return self.get_job(user["id"], job_id)

    def create_admin_job(self, stock_input: str) -> dict[str, Any]:
        user = account_service.system_test_user()
        return self.create_job(user, stock_input, "CN", 0, 0, consume_quota=False)

    async def _process_base(self, base_id: str) -> None:
        with self._lock:
            base = self._conn.execute("SELECT * FROM stock_bases WHERE id = ?", (base_id,)).fetchone()
            if not base or base["status"] in {"completed", "needs_review", "failed"}:
                return
            self._conn.execute("UPDATE stock_bases SET status = 'running', updated_at = ? WHERE id = ?", (self._now().isoformat(), base_id))
            self._conn.execute("UPDATE stock_jobs SET status = 'running', updated_at = ? WHERE base_id = ? AND status = 'queued'", (self._now().isoformat(), base_id))
            self._conn.commit()
        try:
            payload = await self._run_agent(dict(base))
            compliance, hits = review_text([payload["title"], payload["summary"], *(section["body"] for section in payload["sections"]), *payload["risk_factors"]])
            status = "completed" if compliance == "approved" else "needs_review"
            error = "；".join(hits) if hits else None
            with self._lock:
                self._conn.execute("UPDATE stock_bases SET status = ?, payload = ?, compliance_status = ?, error = ?, updated_at = ? WHERE id = ?", (status, json.dumps(payload, ensure_ascii=False), compliance, error, self._now().isoformat(), base_id))
                self._conn.execute("UPDATE stock_jobs SET status = ?, error = ?, updated_at = ? WHERE base_id = ? AND status IN ('queued', 'running')", (status, error, self._now().isoformat(), base_id))
                self._conn.commit()
            if status == "completed":
                with self._lock:
                    jobs = self._conn.execute("SELECT id FROM stock_jobs WHERE base_id = ? AND status = 'completed'", (base_id,)).fetchall()
                for job in jobs:
                    self._create_private_report(job["id"])
        except ValueError as exc:
            with self._lock:
                self._conn.execute("UPDATE stock_bases SET status = 'needs_review', error = ?, updated_at = ? WHERE id = ?", (str(exc)[:300], self._now().isoformat(), base_id))
                self._conn.execute("UPDATE stock_jobs SET status = 'needs_review', error = ?, updated_at = ? WHERE base_id = ?", (str(exc)[:300], self._now().isoformat(), base_id))
                self._conn.commit()
        except Exception as exc:
            error_message = str(exc).strip() or exc.__class__.__name__
            with self._lock:
                current = self._conn.execute("SELECT retry_count FROM stock_bases WHERE id = ?", (base_id,)).fetchone()
                retries = int(current["retry_count"]) if current else 1
                if retries < 1:
                    self._conn.execute("UPDATE stock_bases SET status = 'queued', retry_count = retry_count + 1, error = ?, updated_at = ? WHERE id = ?", (error_message[:300], self._now().isoformat(), base_id))
                    self._conn.execute("UPDATE stock_jobs SET status = 'queued', retry_count = retry_count + 1, error = ?, updated_at = ? WHERE base_id = ?", (error_message[:300], self._now().isoformat(), base_id))
                    self._conn.commit()
                    self._queue.put_nowait(base_id)
                    return
                self._conn.execute("UPDATE stock_bases SET status = 'failed', error = ?, updated_at = ? WHERE id = ?", (error_message[:300], self._now().isoformat(), base_id))
                users = self._conn.execute("SELECT DISTINCT user_id FROM stock_jobs WHERE base_id = ?", (base_id,)).fetchall()
                self._conn.execute("UPDATE stock_jobs SET status = 'failed', error = ?, updated_at = ? WHERE base_id = ?", (error_message[:300], self._now().isoformat(), base_id))
                self._conn.commit()
            for item in users:
                account_service.refund_quota(item["user_id"])

    async def _run_agent(self, base: dict[str, Any]) -> dict[str, Any]:
        cfg = self._content_service.get_agent_settings()
        prompt_config = self._content_service.get_agent_task_prompt("stock")
        if not cfg.enabled or not cfg.endpoint:
            raise RuntimeError("智能体接口未配置")
        # Stock research commonly requires several data and news lookups.
        # Keep its queue responsive, but do not apply the shorter global
        # health-check timeout to a legitimate long-running analysis.
        client = OpenClawAgentClient(cfg.endpoint, api_key=cfg.api_key or None, timeout_seconds=max(float(cfg.timeout_seconds), 210))
        research_data = await stock_data_service.get_research_data(base["stock_code"], base["stock_name"])
        data = await client.run_task(
            prompt_config.task_name if prompt_config else cfg.stock_analysis_task,
            input_payload={
                "request_id": base["id"], "stock_code": base["stock_code"], "stock_name": base["stock_name"],
                "market": base["market"], "requested_at": self._now().isoformat(), "verified_data": research_data,
            },
            instructions=[prompt_config.prompt] if prompt_config and prompt_config.prompt else [],
            tools=prompt_config.tools if prompt_config else [],
            output_schema={
                "title": "string", "summary": "string", "sections": [{"title": "string", "body": "string", "evidence_refs": ["source title"]}],
                "risk_factors": ["string"], "event_timeline": [{"date": "YYYY-MM-DD|待定", "type": "positive|negative|disclosure|watch", "title": "string", "summary": "string", "source_url": "https url"}],
                "catalysts": [{"direction": "positive|negative|watch", "title": "string", "date": "YYYY-MM-DD|待定", "confidence": "high|medium|low", "source_url": "https url"}],
                "sources": [{"title": "string", "source_name": "string", "url": "https url", "published_at": "string"}], "generated_at": "ISO datetime", "compliance_note": "string",
            },
        )
        raw = data.get("result") if isinstance(data.get("result"), dict) else data
        sections = [{"title": str(item.get("title") or "分析要点")[:80], "body": str(item.get("body") or "").strip()[:1800]} for item in raw.get("sections", []) if isinstance(item, dict) and str(item.get("body") or "").strip()]
        sources = []
        for item in raw.get("sources", []):
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or item.get("source_url") or item.get("link") or "")
            if not url.startswith(("http://", "https://")):
                continue
            sources.append({**item, "url": url, "title": str(item.get("title") or item.get("name") or "公开信息")[:180], "source_name": str(item.get("source_name") or item.get("source") or "公开来源")[:80]})
        if len(sources) < 2:
            raise ValueError(f"智能体仅返回 {len(sources)} 条可核验来源，至少需要 2 条。")
        if not sections:
            raise ValueError("智能体未返回有效的报告章节。")
        if len(str(raw.get("summary") or "").strip()) < 20:
            raise ValueError("智能体未返回足够长度的报告摘要。")
        events = [item for item in raw.get("event_timeline", []) if isinstance(item, dict)][:12]
        catalysts = [item for item in raw.get("catalysts", []) if isinstance(item, dict)][:10]
        return {
            "stock": {"stock_code": base["stock_code"], "stock_name": base["stock_name"], "market": base["market"]},
            "title": str(raw.get("title") or f"{base['stock_name']} 个股 AI 分析报告")[:160], "summary": str(raw.get("summary") or "")[:1200],
            "sections": sections, "risk_factors": [str(item)[:240] for item in raw.get("risk_factors", []) if str(item).strip()][:8],
            "sources": sources[:12], "event_timeline": events, "catalysts": catalysts,
            **research_data, "generated_at": str(raw.get("generated_at") or self._now().isoformat()), "compliance_note": str(raw.get("compliance_note") or DISCLAIMER),
        }

    def _create_private_report(self, job_id: str) -> None:
        with self._lock:
            job = self._conn.execute("SELECT * FROM stock_jobs WHERE id = ?", (job_id,)).fetchone()
            if not job or job["report_id"]:
                return
            base = self._conn.execute("SELECT * FROM stock_bases WHERE id = ?", (job["base_id"],)).fetchone()
            if not base or not base["payload"]:
                return
            payload = json.loads(base["payload"])
            personal = f"当前持仓占比 {job['position_percent']}%，盈亏 {job['profit_loss_percent']}%。请结合单一标的集中度、波动承受能力和风险因素独立评估。"
            payload["personalized_analysis"] = personal
            payload["disclaimer"] = DISCLAIMER
            payload["compliance_status"] = base["compliance_status"] or "approved"
            report_id = str(uuid4())
            now = self._now().isoformat()
            self._conn.execute("INSERT INTO stock_reports VALUES (?, ?, ?, ?, ?, ?)", (report_id, job["user_id"], job_id, job["base_id"], json.dumps(payload, ensure_ascii=False), now))
            self._conn.execute("UPDATE stock_jobs SET report_id = ?, updated_at = ? WHERE id = ?", (report_id, now, job_id))
            self._conn.commit()

    def get_job(self, user_id: str, job_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM stock_jobs WHERE id = ? AND user_id = ?", (job_id, user_id)).fetchone()
        if not row:
            raise KeyError(job_id)
        return {"job_id": row["id"], "status": row["status"], "stock_code": row["stock_code"], "stock_name": row["stock_name"], "report_id": row["report_id"], "error": row["error"], "created_at": row["created_at"], "updated_at": row["updated_at"]}

    def get_report(self, user_id: str, report_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT payload FROM stock_reports WHERE id = ? AND user_id = ?", (report_id, user_id)).fetchone()
        if not row:
            raise KeyError(report_id)
        return {"report_id": report_id, **json.loads(row["payload"])}

    def history(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM stock_jobs WHERE user_id = ? ORDER BY created_at DESC LIMIT 30", (user_id,)).fetchall()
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
        return [{"job_id": row["id"], "user": row["email"], "stock_code": row["stock_code"], "stock_name": row["stock_name"], "status": row["status"], "error": row["error"], "created_at": row["created_at"], "updated_at": row["updated_at"]} for row in rows]

    def admin_job_detail(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT j.*, u.email, b.payload, b.compliance_status FROM stock_jobs j JOIN users u ON u.id = j.user_id JOIN stock_bases b ON b.id = j.base_id WHERE j.id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(job_id)
        return {"job_id": row["id"], "user": row["email"], "stock_code": row["stock_code"], "stock_name": row["stock_name"], "status": row["status"], "error": row["error"], "compliance_status": row["compliance_status"], "payload": json.loads(row["payload"]) if row["payload"] else None}

    def admin_retry(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT base_id FROM stock_jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                raise KeyError(job_id)
            now = self._now().isoformat()
            self._conn.execute("UPDATE stock_bases SET status = 'queued', retry_count = 0, error = NULL, updated_at = ? WHERE id = ?", (now, row["base_id"]))
            self._conn.execute("UPDATE stock_jobs SET status = 'queued', retry_count = 0, error = NULL, updated_at = ? WHERE id = ?", (now, job_id))
            self._conn.commit()
        self._queue.put_nowait(row["base_id"])
        return self.get_job_for_admin(job_id)

    def get_job_for_admin(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT id, status, error, updated_at FROM stock_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(job_id)
        return {"job_id": row["id"], "status": row["status"], "error": row["error"], "updated_at": row["updated_at"]}

    def admin_delete(self, job_id: str) -> None:
        with self._lock:
            row = self._conn.execute("SELECT id FROM stock_jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                raise KeyError(job_id)
            self._conn.execute("DELETE FROM stock_reports WHERE job_id = ?", (job_id,))
            self._conn.execute("DELETE FROM stock_jobs WHERE id = ?", (job_id,))
            self._conn.commit()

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

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.services.market_service import MarketReportService


class MarketScheduler:
    """Runs the three daily A-share market-report windows without affecting calendar jobs."""

    def __init__(self, market_service: MarketReportService) -> None:
        self._market_service = market_service
        self._timezone = ZoneInfo("Asia/Shanghai")
        self._state_path = Path(__file__).resolve().parents[2] / "data" / "market_scheduler_state.json"
        self._task: asyncio.Task | None = None
        self._stop_event: asyncio.Event | None = None
        self._lock = asyncio.Lock()
        self._last_error = ""
        self._last_success = ""
        state = self._load_state()
        self._enabled = bool(state.get("enabled", settings.market_scheduler_enabled))

    def start(self) -> None:
        if not self._enabled or self._task:
            return
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        if self._stop_event:
            self._stop_event.set()
        if self._task:
            await self._task
        self._task = None
        self._stop_event = None

    async def set_enabled(self, enabled: bool) -> dict[str, object]:
        self._enabled = bool(enabled)
        state = self._load_state()
        state["enabled"] = self._enabled
        self._save_state(state)
        if self._enabled:
            self.start()
        else:
            await self.stop()
        return self.status()

    def status(self) -> dict[str, object]:
        state = self._load_state()
        return {
            "enabled": self._enabled,
            "configured_enabled": settings.market_scheduler_enabled,
            "running": self._task is not None and not self._task.done(),
            "timezone": "Asia/Shanghai",
            "schedule": {"morning": settings.market_scheduler_morning_time, "midday": settings.market_scheduler_midday_time, "close": settings.market_scheduler_close_time},
            "last_success": self._last_success or state.get("last_success", ""),
            "last_error": self._last_error or state.get("last_error", ""),
            "runs": state.get("runs", {}),
        }

    async def run_now(self, session: str = "收盘") -> dict[str, object]:
        await self._run_job(session, datetime.now(self._timezone).date().isoformat(), force=True)
        return self.status()

    async def _run_loop(self) -> None:
        while self._stop_event and not self._stop_event.is_set():
            try:
                await self._tick()
            except Exception as exc:
                self._last_error = str(exc)
                self._store_error(self._last_error)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=60)
            except asyncio.TimeoutError:
                continue

    async def _tick(self) -> None:
        now = datetime.now(self._timezone)
        if now.weekday() >= 5:
            return
        for session, due_time in (("早盘", settings.market_scheduler_morning_time), ("午间", settings.market_scheduler_midday_time), ("收盘", settings.market_scheduler_close_time)):
            if self._is_due(now, due_time):
                await self._run_job(session, now.date().isoformat())

    async def _run_job(self, session: str, report_date: str, force: bool = False) -> None:
        async with self._lock:
            state = self._load_state()
            run_key = f"{report_date}:{session}"
            if not force and state.get("runs", {}).get(run_key):
                return
            report = await self._market_service.generate(report_date, session, force=force)
            finished_at = datetime.now(self._timezone).isoformat(timespec="seconds")
            state.setdefault("runs", {})[run_key] = finished_at
            if report.payload.get("market_open") is False:
                state["last_error"] = report.summary
                self._last_error = report.summary
            else:
                state["last_success"] = f"{run_key} at {finished_at}"
                state["last_error"] = ""
                self._last_success = state["last_success"]
                self._last_error = ""
            self._save_state(state)

    @staticmethod
    def _is_due(now: datetime, due_time: str) -> bool:
        try:
            hour, minute = (int(value) for value in due_time.split(":", 1))
        except (ValueError, AttributeError):
            return False
        due = now.replace(hour=max(0, min(23, hour)), minute=max(0, min(59, minute)), second=0, microsecond=0)
        return due <= now < due + timedelta(minutes=30)

    def _load_state(self) -> dict[str, object]:
        if not self._state_path.exists():
            return {"runs": {}}
        try:
            return json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"runs": {}}

    def _save_state(self, state: dict[str, object]) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    def _store_error(self, error: str) -> None:
        state = self._load_state()
        state["last_error"] = error
        self._save_state(state)

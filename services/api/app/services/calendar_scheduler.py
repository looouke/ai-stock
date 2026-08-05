from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.services.calendar_service import CalendarService


class CalendarScheduler:
    def __init__(self, calendar_service: CalendarService) -> None:
        self._calendar_service = calendar_service
        self._timezone = ZoneInfo("Asia/Shanghai")
        self._state_path = Path(__file__).resolve().parents[2] / "data" / "calendar_scheduler_state.json"
        self._task: asyncio.Task | None = None
        self._stop_event: asyncio.Event | None = None
        self._lock = asyncio.Lock()
        self._last_error: str = ""
        self._last_success: str = ""
        state = self._load_state()
        self._enabled = bool(state.get("enabled", settings.calendar_scheduler_enabled))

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
            "configured_enabled": settings.calendar_scheduler_enabled,
            "running": self._task is not None and not self._task.done(),
            "timezone": "Asia/Shanghai",
            "schedule": {
                "morning_collect": settings.calendar_scheduler_morning_time,
                "midday_collect": settings.calendar_scheduler_midday_time,
                "evening_preview": settings.calendar_scheduler_evening_time,
            },
            "last_success": self._last_success or state.get("last_success", ""),
            "last_error": self._last_error or state.get("last_error", ""),
            "runs": state.get("runs", {}),
        }

    async def run_now(self, job: str = "morning_collect") -> dict[str, object]:
        today = datetime.now(self._timezone).date().isoformat()
        await self._run_job(job, today, force=True)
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
        today = now.date().isoformat()
        jobs: list[tuple[str, str]] = [
            ("morning_collect", settings.calendar_scheduler_morning_time),
            ("midday_collect", settings.calendar_scheduler_midday_time),
            ("evening_preview", settings.calendar_scheduler_evening_time),
        ]
        for job, due_time in jobs:
            if self._is_due(now, due_time):
                await self._run_job(job, today)

    def _is_due(self, now: datetime, due_time: str) -> bool:
        hour, minute = self._parse_time(due_time)
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return due <= now < due + timedelta(minutes=30)

    async def _run_job(self, job: str, run_date: str, force: bool = False) -> None:
        async with self._lock:
            state = self._load_state()
            run_key = f"{run_date}:{job}"
            if not force and state.get("runs", {}).get(run_key):
                return
            jobs: dict[str, Callable[[str], Awaitable[None]]] = {
                "morning_collect": self._run_today_collect,
                "midday_collect": self._run_today_collect,
                "evening_preview": self._run_tomorrow_preview,
            }
            handler = jobs.get(job)
            if not handler:
                raise ValueError(f"Unknown calendar scheduler job: {job}")
            await handler(run_date)
            finished_at = datetime.now(self._timezone).isoformat(timespec="seconds")
            state.setdefault("runs", {})[run_key] = finished_at
            state["last_success"] = f"{run_key} at {finished_at}"
            state["last_error"] = ""
            self._last_success = state["last_success"]
            self._last_error = ""
            self._save_state(state)

    async def _run_today_collect(self, run_date: str) -> None:
        await self._calendar_service.collect_for_review(run_date)
        await self._calendar_service.extract_events_for_review(run_date)
        await self._calendar_service.generate_summary(run_date)

    async def _run_tomorrow_preview(self, run_date: str) -> None:
        target_date = (datetime.fromisoformat(run_date).date() + timedelta(days=1)).isoformat()
        await self._calendar_service.collect_for_review(target_date)
        await self._calendar_service.extract_events_for_review(target_date)
        await self._calendar_service.generate_summary(target_date)

    def _parse_time(self, value: str) -> tuple[int, int]:
        try:
            hour_text, minute_text = value.split(":", 1)
            hour = int(hour_text)
            minute = int(minute_text)
        except (ValueError, AttributeError):
            return 8, 30
        return min(23, max(0, hour)), min(59, max(0, minute))

    def _load_state(self) -> dict[str, object]:
        if not self._state_path.exists():
            return {"runs": {}}
        try:
            return json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"runs": {}}

    def _save_state(self, state: dict[str, object]) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _store_error(self, error: str) -> None:
        state = self._load_state()
        state["last_error"] = error
        self._save_state(state)

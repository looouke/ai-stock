from __future__ import annotations

import asyncio
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.services.account_service import account_service
from app.services.market_chart_service import market_chart_service


class MarketGuessService:
    """Server-owned Shanghai Composite prediction rounds and settlement."""

    def __init__(self) -> None:
        path = Path(__file__).resolve().parents[2] / "data" / "app.sqlite3"
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._timezone = ZoneInfo("Asia/Shanghai")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript("""
                CREATE TABLE IF NOT EXISTS market_guess_rounds (
                    target_date TEXT PRIMARY KEY, lock_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
                    previous_close REAL, close_price REAL, outcome TEXT, provider TEXT, error TEXT,
                    settled_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS market_guess_entries (
                    id TEXT PRIMARY KEY, target_date TEXT NOT NULL, user_id TEXT NOT NULL, direction TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'submitted', result TEXT, point_delta INTEGER, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL, settled_at TEXT, UNIQUE(target_date, user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_market_guess_entries_round ON market_guess_entries(target_date, status);
            """)
            self._conn.commit()

    def _now(self) -> datetime:
        return datetime.now(self._timezone)

    @staticmethod
    def _next_weekday(start: datetime) -> datetime:
        value = start + timedelta(days=1)
        while value.weekday() >= 5:
            value += timedelta(days=1)
        return value

    def _ensure_round(self) -> sqlite3.Row:
        now = self._now()
        target = self._next_weekday(now).date().isoformat()
        lock_at = datetime.fromisoformat(f"{target}T09:25:00").replace(tzinfo=self._timezone).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO market_guess_rounds (target_date, lock_at, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                (target, lock_at, "open", now.isoformat(timespec="seconds"), now.isoformat(timespec="seconds")),
            )
            self._conn.commit()
            return self._conn.execute("SELECT * FROM market_guess_rounds WHERE target_date=?", (target,)).fetchone()

    def _round_payload(self, row: sqlite3.Row, user_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            counts = self._conn.execute(
                "SELECT direction, COUNT(*) AS count FROM market_guess_entries WHERE target_date=? GROUP BY direction",
                (row["target_date"],),
            ).fetchall()
            total = sum(int(item["count"]) for item in counts)
            by_direction = {item["direction"]: int(item["count"]) for item in counts}
            entry = self._conn.execute("SELECT direction, status, result, point_delta FROM market_guess_entries WHERE target_date=? AND user_id=?", (row["target_date"], user_id)).fetchone() if user_id else None
            previous = self._conn.execute("SELECT target_date, result, point_delta FROM market_guess_entries WHERE user_id=? AND status='settled' ORDER BY settled_at DESC LIMIT 1", (user_id,)).fetchone() if user_id else None
        now = self._now()
        status = row["status"]
        if status == "open" and now >= datetime.fromisoformat(row["lock_at"]):
            status = "locked"
        return {
            "target_date": row["target_date"],
            "lock_at": row["lock_at"],
            "status": status,
            "index": "上证指数",
            "index_code": "000001.SH",
            "participants": total,
            "bull_count": by_direction.get("bull", 0),
            "bear_count": by_direction.get("bear", 0),
            "bull_percent": round(by_direction.get("bull", 0) * 100 / total) if total else 50,
            "bear_percent": 100 - (round(by_direction.get("bull", 0) * 100 / total) if total else 50),
            "outcome": row["outcome"],
            "previous_close": row["previous_close"],
            "close_price": row["close_price"],
            "error": row["error"],
            "user_prediction": dict(entry) if entry else None,
            "previous_result": dict(previous) if previous else None,
        }

    def public_state(self) -> dict[str, Any]:
        return self._round_payload(self._ensure_round())

    def member_state(self, user_id: str) -> dict[str, Any]:
        return {"round": self._round_payload(self._ensure_round(), user_id), "checkin": account_service.checkin_status(user_id), "points": account_service.get_user(user_id)["points"]}

    def submit_prediction(self, user_id: str, direction: str) -> dict[str, Any]:
        if direction not in {"bull", "bear"}:
            raise ValueError("预测方向无效")
        row = self._ensure_round()
        now = self._now()
        lock_at = datetime.fromisoformat(row["lock_at"])
        if row["status"] != "open" or now >= lock_at:
            raise ValueError("本期预测已锁定")
        with self._lock:
            self._conn.execute(
                "INSERT INTO market_guess_entries (id,target_date,user_id,direction,status,created_at,updated_at) VALUES (lower(hex(randomblob(16))),?,?,?,?,?,?) "
                "ON CONFLICT(target_date,user_id) DO UPDATE SET direction=excluded.direction,updated_at=excluded.updated_at WHERE market_guess_entries.status='submitted'",
                (row["target_date"], user_id, direction, "submitted", now.isoformat(timespec="seconds"), now.isoformat(timespec="seconds")),
            )
            self._conn.commit()
        return self.member_state(user_id)

    async def run_settlement(self, force: bool = False) -> dict[str, int]:
        now = self._now()
        with self._lock:
            self._conn.execute("UPDATE market_guess_rounds SET status='locked', updated_at=? WHERE status='open' AND lock_at<=?", (now.isoformat(timespec="seconds"), now.isoformat()))
            rows = self._conn.execute("SELECT * FROM market_guess_rounds WHERE status IN ('locked','pending') AND target_date<=?", (now.date().isoformat(),)).fetchall()
            self._conn.commit()
        if not force and (now.hour, now.minute) < (15, 10):
            return {"checked": len(rows), "settled": 0, "pending": len(rows)}
        settled = 0
        for row in rows:
            if await self._settle_round(row):
                settled += 1
        return {"checked": len(rows), "settled": settled, "pending": len(rows) - settled}

    async def _settle_round(self, row: sqlite3.Row) -> bool:
        try:
            chart = await market_chart_service.get_chart("sh", limit=10, period="day")
            candles = list(chart.get("candles") or [])
            index = next((idx for idx, item in enumerate(candles) if item.get("date") == row["target_date"]), -1)
            if index <= 0:
                raise RuntimeError("目标交易日收盘数据尚未返回")
            previous_close = float(candles[index - 1]["close"])
            close_price = float(candles[index]["close"])
            outcome = "bull" if close_price > previous_close else "bear" if close_price < previous_close else "flat"
        except Exception as exc:
            with self._lock:
                self._conn.execute("UPDATE market_guess_rounds SET status='pending', error=?, updated_at=? WHERE target_date=?", (str(exc)[:180], self._now().isoformat(timespec="seconds"), row["target_date"]))
                self._conn.commit()
            return False

        with self._lock:
            entries = self._conn.execute("SELECT * FROM market_guess_entries WHERE target_date=? AND status='submitted'", (row["target_date"],)).fetchall()
        for entry in entries:
            delta = 0 if outcome == "flat" else 1 if entry["direction"] == outcome else -1
            result = "flat" if outcome == "flat" else "correct" if delta > 0 else "wrong"
            points_result = account_service.apply_activity_points(entry["user_id"], delta, "market_guess", f"上证指数 {row['target_date']} 猜涨跌{('猜对' if result == 'correct' else '猜错' if result == 'wrong' else '平盘不结算')}", event_key=f"market_guess:{row['target_date']}:{entry['user_id']}")
            with self._lock:
                self._conn.execute("UPDATE market_guess_entries SET status='settled', result=?, point_delta=?, settled_at=?, updated_at=? WHERE id=?", (result, points_result["delta"], self._now().isoformat(timespec="seconds"), self._now().isoformat(timespec="seconds"), entry["id"]))
                self._conn.commit()
        with self._lock:
            self._conn.execute("UPDATE market_guess_rounds SET status='settled', previous_close=?, close_price=?, outcome=?, provider=?, error='', settled_at=?, updated_at=? WHERE target_date=?", (previous_close, close_price, outcome, chart.get("provider") or "", self._now().isoformat(timespec="seconds"), self._now().isoformat(timespec="seconds"), row["target_date"]))
            self._conn.commit()
        return True

    def admin_history(self, limit: int = 12) -> dict[str, Any]:
        with self._lock:
            items = self._conn.execute("SELECT r.*, COUNT(e.id) AS participants FROM market_guess_rounds r LEFT JOIN market_guess_entries e ON e.target_date=r.target_date GROUP BY r.target_date ORDER BY r.target_date DESC LIMIT ?", (max(1, min(limit, 60)),)).fetchall()
        return {"items": [{key: row[key] for key in row.keys()} for row in items]}


market_guess_service = MarketGuessService()


class MarketGuessScheduler:
    def __init__(self, service: MarketGuessService) -> None:
        self._service = service
        self._task: asyncio.Task | None = None
        self._stop_event: asyncio.Event | None = None

    def start(self) -> None:
        if self._task:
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

    async def _run_loop(self) -> None:
        while self._stop_event and not self._stop_event.is_set():
            try:
                await self._service.run_settlement()
            except Exception:
                pass
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=60)
            except asyncio.TimeoutError:
                continue

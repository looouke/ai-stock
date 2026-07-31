from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import HTTPException

from app.core.config import settings


class AccountService:
    def __init__(self) -> None:
        path = Path(__file__).resolve().parents[2] / "data" / "app.sqlite3"
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL, is_paid INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL,
                    expires_at TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS quota_usage (
                    user_id TEXT NOT NULL, usage_date TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, usage_date)
                );
                """
            )
            self._conn.commit()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)

    @staticmethod
    def _hash_password(password: str, salt: bytes | None = None) -> str:
        salt = salt or os.urandom(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 210_000)
        return f"pbkdf2_sha256$210000${salt.hex()}${digest.hex()}"

    @staticmethod
    def _verify_password(password: str, stored: str) -> bool:
        try:
            algorithm, rounds, salt_hex, digest_hex = stored.split("$", 3)
            if algorithm != "pbkdf2_sha256":
                return False
            digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds))
            return hmac.compare_digest(digest.hex(), digest_hex)
        except (TypeError, ValueError):
            return False

    def register(self, email: str, password: str) -> tuple[dict[str, Any], str]:
        normalized = email.strip().lower()
        if "@" not in normalized or len(password) < 6:
            raise ValueError("邮箱格式或密码长度无效")
        user = {"id": str(uuid4()), "email": normalized, "is_paid": False, "created_at": self._now().isoformat()}
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO users (id, email, password_hash, is_paid, created_at) VALUES (?, ?, ?, ?, ?)",
                    (user["id"], normalized, self._hash_password(password), 0, user["created_at"]),
                )
                self._conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError("该邮箱已注册") from exc
        return user, self.create_session(user["id"])

    def login(self, email: str, password: str) -> tuple[dict[str, Any], str]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
        if not row or not self._verify_password(password, row["password_hash"]):
            raise ValueError("邮箱或密码错误")
        user = {"id": row["id"], "email": row["email"], "is_paid": bool(row["is_paid"]), "created_at": row["created_at"]}
        return user, self.create_session(user["id"])

    def create_session(self, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        now = self._now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions (id, user_id, token_hash, expires_at, created_at) VALUES (?, ?, ?, ?, ?)",
                (str(uuid4()), user_id, hashlib.sha256(token.encode()).hexdigest(), (now + timedelta(days=30)).isoformat(), now.isoformat()),
            )
            self._conn.commit()
        return token

    def logout(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hashlib.sha256(token.encode()).hexdigest(),))
            self._conn.commit()

    def current_user(self, token: str | None) -> dict[str, Any]:
        if not token:
            raise HTTPException(status_code=401, detail="请先登录")
        with self._lock:
            row = self._conn.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ? AND s.expires_at > ?",
                (hashlib.sha256(token.encode()).hexdigest(), self._now().isoformat()),
            ).fetchone()
        if not row:
            raise HTTPException(status_code=401, detail="登录已失效")
        return {"id": row["id"], "email": row["email"], "is_paid": bool(row["is_paid"]), "created_at": row["created_at"]}

    def quota(self, user: dict[str, Any]) -> dict[str, Any]:
        date_key = self._now().date().isoformat()
        with self._lock:
            row = self._conn.execute("SELECT used FROM quota_usage WHERE user_id = ? AND usage_date = ?", (user["id"], date_key)).fetchone()
        limit = settings.paid_daily_limit if user["is_paid"] else settings.free_daily_limit
        used = int(row["used"]) if row else 0
        return {"daily_limit": limit, "used_today": used, "remaining_today": max(0, limit - used), "is_paid_user": user["is_paid"]}

    def consume_quota(self, user: dict[str, Any]) -> bool:
        quota = self.quota(user)
        if quota["remaining_today"] <= 0:
            return False
        date_key = self._now().date().isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO quota_usage (user_id, usage_date, used) VALUES (?, ?, 1) ON CONFLICT(user_id, usage_date) DO UPDATE SET used = used + 1",
                (user["id"], date_key),
            )
            self._conn.commit()
        return True

    def refund_quota(self, user_id: str) -> None:
        date_key = self._now().date().isoformat()
        with self._lock:
            self._conn.execute("UPDATE quota_usage SET used = MAX(used - 1, 0) WHERE user_id = ? AND usage_date = ?", (user_id, date_key))
            self._conn.commit()

    def system_test_user(self) -> dict[str, Any]:
        email = "admin-stock-test@local"
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if not row:
                now = self._now().isoformat()
                user_id = str(uuid4())
                self._conn.execute(
                    "INSERT INTO users (id, email, password_hash, is_paid, created_at) VALUES (?, ?, ?, ?, ?)",
                    (user_id, email, self._hash_password(secrets.token_urlsafe(24)), 1, now),
                )
                self._conn.commit()
                return {"id": user_id, "email": email, "is_paid": True, "created_at": now}
        return {"id": row["id"], "email": row["email"], "is_paid": bool(row["is_paid"]), "created_at": row["created_at"]}


account_service = AccountService()

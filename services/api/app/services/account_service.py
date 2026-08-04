from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException


FEATURES = ("stock", "question", "screening")
FREE_LIMITS = {"stock": 3, "question": 1, "screening": 1}
PAID_LIMITS = {"stock": 10, "question": 5, "screening": 5}
DEFAULT_RULES = {
    "stock": {"enabled": True, "cost": 100, "units": 1},
    "question": {"enabled": True, "cost": 50, "units": 1},
    "screening": {"enabled": True, "cost": 80, "units": 1},
}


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
            self._conn.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
                    is_paid INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL,
                    expires_at TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS quota_usage (
                    user_id TEXT NOT NULL, usage_date TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, usage_date)
                );
                CREATE TABLE IF NOT EXISTS benefit_usage (
                    user_id TEXT NOT NULL, usage_date TEXT NOT NULL, feature TEXT NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0, bonus INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, usage_date, feature)
                );
                CREATE TABLE IF NOT EXISTS point_ledger (
                    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, delta INTEGER NOT NULL,
                    balance_after INTEGER NOT NULL, kind TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS member_audit (
                    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, action TEXT NOT NULL,
                    before_value TEXT NOT NULL DEFAULT '', after_value TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '', operator TEXT NOT NULL DEFAULT 'admin', created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS exchange_rules (
                    feature TEXT PRIMARY KEY, enabled INTEGER NOT NULL, cost INTEGER NOT NULL, units INTEGER NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS member_checkins (
                    user_id TEXT NOT NULL, checkin_date TEXT NOT NULL, streak_days INTEGER NOT NULL,
                    base_points INTEGER NOT NULL, bonus_points INTEGER NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, checkin_date)
                );
                CREATE TABLE IF NOT EXISTS activity_point_awards (
                    event_key TEXT PRIMARY KEY, user_id TEXT NOT NULL, delta INTEGER NOT NULL,
                    balance_after INTEGER NOT NULL, created_at TEXT NOT NULL
                );
            """)
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(users)").fetchall()}
            additions = {
                "member_status": "TEXT NOT NULL DEFAULT 'free'",
                "member_started_at": "TEXT",
                "member_expires_at": "TEXT",
                "admin_note": "TEXT NOT NULL DEFAULT ''",
                "points": "INTEGER NOT NULL DEFAULT 0",
                "last_login_at": "TEXT",
                "last_active_at": "TEXT",
            }
            for name, definition in additions.items():
                if name not in columns:
                    self._conn.execute(f"ALTER TABLE users ADD COLUMN {name} {definition}")
            now = self._now().isoformat()
            for feature, rule in DEFAULT_RULES.items():
                self._conn.execute(
                    "INSERT OR IGNORE INTO exchange_rules VALUES (?, ?, ?, ?, ?)",
                    (feature, int(rule["enabled"]), rule["cost"], rule["units"], now),
                )
            self._conn.commit()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)

    @staticmethod
    def _china_now() -> datetime:
        return datetime.now(ZoneInfo("Asia/Shanghai"))

    @staticmethod
    def _hash_password(password: str, salt: bytes | None = None) -> str:
        salt = salt or os.urandom(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 210_000)
        return f"pbkdf2_sha256$210000${salt.hex()}${digest.hex()}"

    @staticmethod
    def _verify_password(password: str, stored: str) -> bool:
        try:
            algorithm, rounds, salt_hex, digest_hex = stored.split("$", 3)
            digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds))
            return algorithm == "pbkdf2_sha256" and hmac.compare_digest(digest.hex(), digest_hex)
        except (TypeError, ValueError):
            return False

    def _user_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        expires = row["member_expires_at"]
        paid = bool(row["is_paid"]) and row["member_status"] == "paid" and (not expires or expires > self._now().isoformat())
        if bool(row["is_paid"]) and not paid and row["member_status"] != "suspended":
            self._conn.execute("UPDATE users SET is_paid = 0, member_status = 'free' WHERE id = ?", (row["id"],))
            self._conn.commit()
        return {"id": row["id"], "email": row["email"], "is_paid": paid, "member_status": "suspended" if row["member_status"] == "suspended" else ("paid" if paid else "free"), "member_started_at": row["member_started_at"], "member_expires_at": expires, "points": int(row["points"] or 0), "created_at": row["created_at"], "last_login_at": row["last_login_at"], "last_active_at": row["last_active_at"], "admin_note": row["admin_note"] or ""}

    def register(self, email: str, password: str) -> tuple[dict[str, Any], str]:
        normalized = email.strip().lower()
        if "@" not in normalized or len(password) < 6:
            raise ValueError("邮箱格式或密码长度无效")
        now = self._now().isoformat()
        with self._lock:
            user_id = str(uuid4())
            try:
                self._conn.execute("INSERT INTO users (id,email,password_hash,is_paid,created_at,member_status,points,last_login_at,last_active_at) VALUES (?,?,?,?,?,?,?,?,?)", (user_id, normalized, self._hash_password(password), 0, now, "free", 0, now, now))
                self._conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError("该邮箱已注册") from exc
        return self.get_user(user_id), self.create_session(user_id)

    def login(self, email: str, password: str) -> tuple[dict[str, Any], str]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
            if not row or not self._verify_password(password, row["password_hash"]):
                raise ValueError("邮箱或密码错误")
            user = self._user_dict(row)
            if user["member_status"] == "suspended":
                raise ValueError("账号已暂停服务，请联系管理员")
            now = self._now().isoformat()
            self._conn.execute("UPDATE users SET last_login_at = ?, last_active_at = ? WHERE id = ?", (now, now, user["id"]))
            self._conn.commit()
        return self.get_user(user["id"]), self.create_session(user["id"])

    def create_session(self, user_id: str) -> str:
        token, now = secrets.token_urlsafe(32), self._now()
        with self._lock:
            self._conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?)", (str(uuid4()), user_id, hashlib.sha256(token.encode()).hexdigest(), (now + timedelta(days=30)).isoformat(), now.isoformat()))
            self._conn.commit()
        return token

    def logout(self, token: str | None) -> None:
        if token:
            with self._lock:
                self._conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hashlib.sha256(token.encode()).hexdigest(),)); self._conn.commit()

    def get_user(self, user_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row: raise KeyError(user_id)
            return self._user_dict(row)

    def current_user(self, token: str | None) -> dict[str, Any]:
        if not token: raise HTTPException(status_code=401, detail="请先登录")
        with self._lock:
            row = self._conn.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?", (hashlib.sha256(token.encode()).hexdigest(), self._now().isoformat())).fetchone()
            if not row: raise HTTPException(status_code=401, detail="登录已失效")
            user = self._user_dict(row)
            if user["member_status"] == "suspended": raise HTTPException(status_code=403, detail="账号已暂停服务")
            self._conn.execute("UPDATE users SET last_active_at=? WHERE id=?", (self._now().isoformat(), user["id"])); self._conn.commit()
            return user

    def entitlements(self, user: dict[str, Any]) -> dict[str, Any]:
        today = self._now().date().isoformat(); result = {}
        with self._lock:
            for feature in FEATURES:
                row = self._conn.execute("SELECT used, bonus FROM benefit_usage WHERE user_id=? AND usage_date=? AND feature=?", (user["id"], today, feature)).fetchone()
                used, bonus = (int(row["used"]), int(row["bonus"])) if row else (0, 0)
                limit = (PAID_LIMITS if user["is_paid"] else FREE_LIMITS)[feature] + bonus
                result[feature] = {"daily_limit": limit, "used_today": used, "remaining_today": max(0, limit - used), "bonus_today": bonus}
        return result

    def quota(self, user: dict[str, Any]) -> dict[str, Any]:
        stock = self.entitlements(user)["stock"]
        return {**stock, "is_paid_user": user["is_paid"]}

    def consume(self, user: dict[str, Any], feature: str) -> bool:
        if feature not in FEATURES: raise ValueError("未知权益类型")
        if user["member_status"] == "suspended": raise PermissionError("账号已暂停服务")
        current = self.entitlements(user)[feature]
        if current["remaining_today"] <= 0: return False
        today = self._now().date().isoformat()
        with self._lock:
            self._conn.execute("INSERT INTO benefit_usage (user_id,usage_date,feature,used,bonus) VALUES (?,?,?,1,0) ON CONFLICT(user_id,usage_date,feature) DO UPDATE SET used=used+1", (user["id"], today, feature)); self._conn.commit()
        return True

    def refund(self, user_id: str, feature: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE benefit_usage SET used=MAX(used-1,0) WHERE user_id=? AND usage_date=? AND feature=?", (user_id, self._now().date().isoformat(), feature)); self._conn.commit()

    def consume_quota(self, user: dict[str, Any]) -> bool: return self.consume(user, "stock")
    def refund_quota(self, user_id: str) -> None: self.refund(user_id, "stock")

    def _audit(self, user_id: str, action: str, before: str = "", after: str = "", note: str = "", operator: str = "admin") -> None:
        self._conn.execute("INSERT INTO member_audit VALUES (?,?,?,?,?,?,?,?)", (str(uuid4()), user_id, action, before, after, note, operator, self._now().isoformat()))

    def admin_overview(self) -> dict[str, int]:
        now, today, soon = self._now().isoformat(), self._now().date().isoformat(), (self._now() + timedelta(days=7)).isoformat()
        with self._lock:
            return {"total_users": self._conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], "paid_users": self._conn.execute("SELECT COUNT(*) FROM users WHERE member_status='paid' AND is_paid=1 AND (member_expires_at IS NULL OR member_expires_at>?)", (now,)).fetchone()[0], "active_today": self._conn.execute("SELECT COUNT(*) FROM users WHERE substr(last_active_at,1,10)=?", (today,)).fetchone()[0], "expiring_soon": self._conn.execute("SELECT COUNT(*) FROM users WHERE member_status='paid' AND member_expires_at>? AND member_expires_at<=?", (now, soon)).fetchone()[0], "redeemed_today": abs(self._conn.execute("SELECT COALESCE(SUM(delta),0) FROM point_ledger WHERE kind='redeem' AND substr(created_at,1,10)=?", (today,)).fetchone()[0])}

    def admin_users(self, query: str = "", status: str = "", page: int = 1, page_size: int = 20) -> dict[str, Any]:
        clauses, params = [], []
        if query: clauses.append("email LIKE ?"); params.append(f"%{query.strip().lower()}%")
        if status: clauses.append("member_status=?"); params.append(status)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            total = self._conn.execute(f"SELECT COUNT(*) FROM users{where}", params).fetchone()[0]
            rows = self._conn.execute(f"SELECT * FROM users{where} ORDER BY created_at DESC LIMIT ? OFFSET ?", [*params, page_size, max(0, page-1)*page_size]).fetchall()
        return {"count": total, "page": page, "page_size": page_size, "items": [{**self._user_dict(row), "entitlements": self.entitlements(self._user_dict(row))} for row in rows]}

    def expiring_users(self, days: int = 7) -> dict[str, Any]:
        now = self._now().isoformat()
        until = (self._now() + timedelta(days=max(1, days))).isoformat()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM users WHERE member_status='paid' AND member_expires_at>? AND member_expires_at<=? ORDER BY member_expires_at ASC",
                (now, until),
            ).fetchall()
        return {"count": len(rows), "items": [{**self._user_dict(row), "entitlements": self.entitlements(self._user_dict(row))} for row in rows]}

    def admin_detail(self, user_id: str) -> dict[str, Any]:
        user = self.get_user(user_id)
        with self._lock:
            points = [dict(row) for row in self._conn.execute("SELECT delta,balance_after,kind,note,created_at FROM point_ledger WHERE user_id=? ORDER BY created_at DESC LIMIT 30", (user_id,)).fetchall()]
            audits = [dict(row) for row in self._conn.execute("SELECT action,before_value,after_value,note,operator,created_at FROM member_audit WHERE user_id=? ORDER BY created_at DESC LIMIT 30", (user_id,)).fetchall()]
        return {"user": user, "entitlements": self.entitlements(user), "points": points, "audits": audits}

    def admin_update_member(self, user_id: str, status: str, expires_at: str | None, note: str) -> dict[str, Any]:
        if status not in {"free", "paid", "suspended"}: raise ValueError("无效会员状态")
        before = self.get_user(user_id)
        now = self._now().isoformat(); paid = int(status == "paid")
        with self._lock:
            self._conn.execute("UPDATE users SET member_status=?, is_paid=?, member_started_at=?, member_expires_at=?, admin_note=? WHERE id=?", (status, paid, now if status == "paid" else None, expires_at if status == "paid" else None, note, user_id)); self._audit(user_id, "member_status", before["member_status"], status, note); self._conn.commit()
        return self.get_user(user_id)

    def admin_adjust_points(self, user_id: str, delta: int, note: str) -> dict[str, Any]:
        if not delta or not note.strip(): raise ValueError("积分调整必须填写非零数量和原因")
        with self._lock:
            row = self._conn.execute("SELECT points FROM users WHERE id=?", (user_id,)).fetchone()
            if not row: raise KeyError(user_id)
            balance = max(0, int(row["points"]) + delta); actual = balance - int(row["points"])
            self._conn.execute("UPDATE users SET points=? WHERE id=?", (balance, user_id)); self._conn.execute("INSERT INTO point_ledger VALUES (?,?,?,?,?,?,?)", (str(uuid4()), user_id, actual, balance, "admin_adjust", note.strip(), self._now().isoformat())); self._audit(user_id, "points", str(row["points"]), str(balance), note); self._conn.commit()
        return self.get_user(user_id)

    def admin_adjust_benefit(self, user_id: str, feature: str, units: int, note: str) -> None:
        if feature not in FEATURES or not units or not note.strip(): raise ValueError("权益调整参数无效")
        today = self._now().date().isoformat()
        with self._lock:
            self._conn.execute("INSERT INTO benefit_usage (user_id,usage_date,feature,used,bonus) VALUES (?,?,?,0,?) ON CONFLICT(user_id,usage_date,feature) DO UPDATE SET bonus=MAX(0,bonus+excluded.bonus)", (user_id, today, feature, units)); self._audit(user_id, f"benefit:{feature}", "", str(units), note); self._conn.commit()

    def admin_delete_user(self, user_id: str) -> None:
        with self._lock:
            if not self._conn.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
                raise KeyError(user_id)
            for table in ("sessions", "quota_usage", "benefit_usage", "point_ledger", "member_audit", "member_checkins", "activity_point_awards"):
                self._conn.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
            try:
                self._conn.execute("DELETE FROM market_guess_entries WHERE user_id=?", (user_id,))
            except sqlite3.OperationalError:
                pass
            self._conn.execute("DELETE FROM users WHERE id=?", (user_id,))
            self._conn.commit()

    def rules(self) -> list[dict[str, Any]]:
        with self._lock: return [dict(row) | {"enabled": bool(row["enabled"])} for row in self._conn.execute("SELECT * FROM exchange_rules ORDER BY feature").fetchall()]

    def update_rules(self, rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
        with self._lock:
            for rule in rules:
                feature = str(rule.get("feature") or "")
                if feature not in FEATURES: continue
                cost, units = int(rule.get("cost") or 0), int(rule.get("units") or 0)
                if cost < 1 or units < 1: raise ValueError("兑换积分和次数必须大于 0")
                self._conn.execute("UPDATE exchange_rules SET enabled=?,cost=?,units=?,updated_at=? WHERE feature=?", (int(bool(rule.get("enabled"))), cost, units, self._now().isoformat(), feature))
            self._conn.commit()
        return self.rules()

    def redeem(self, user: dict[str, Any], feature: str) -> dict[str, Any]:
        rule = next((item for item in self.rules() if item["feature"] == feature and item["enabled"]), None)
        if not rule: raise ValueError("该权益暂不支持积分兑换")
        with self._lock:
            row = self._conn.execute("SELECT points FROM users WHERE id=?", (user["id"],)).fetchone(); balance = int(row["points"])
            if balance < rule["cost"]: raise ValueError("积分余额不足")
            after = balance - rule["cost"]; today = self._now().date().isoformat()
            self._conn.execute("UPDATE users SET points=? WHERE id=?", (after, user["id"])); self._conn.execute("INSERT INTO benefit_usage (user_id,usage_date,feature,used,bonus) VALUES (?,?,?,0,?) ON CONFLICT(user_id,usage_date,feature) DO UPDATE SET bonus=bonus+excluded.bonus", (user["id"], today, feature, rule["units"])); self._conn.execute("INSERT INTO point_ledger VALUES (?,?,?,?,?,?,?)", (str(uuid4()), user["id"], -rule["cost"], after, "redeem", f"兑换 {feature} 权益 {rule['units']} 次", self._now().isoformat())); self._conn.commit()
        return {"user": self.get_user(user["id"]), "entitlements": self.entitlements(self.get_user(user["id"]))}

    def check_in(self, user: dict[str, Any]) -> dict[str, Any]:
        now = self._china_now()
        today = now.date()
        with self._lock:
            exists = self._conn.execute("SELECT 1 FROM member_checkins WHERE user_id=? AND checkin_date=?", (user["id"], today.isoformat())).fetchone()
            if exists:
                raise ValueError("今日已签到")
            previous = self._conn.execute("SELECT checkin_date, streak_days FROM member_checkins WHERE user_id=? ORDER BY checkin_date DESC LIMIT 1", (user["id"],)).fetchone()
            previous_date = date.fromisoformat(previous["checkin_date"]) if previous else None
            streak_days = int(previous["streak_days"]) + 1 if previous_date == today - timedelta(days=1) else 1
            base_points = 1
            bonus_points = 5 if streak_days % 7 == 0 else 0
            awarded = base_points + bonus_points
            current = int(self._conn.execute("SELECT points FROM users WHERE id=?", (user["id"],)).fetchone()["points"])
            after = current + awarded
            created_at = now.isoformat(timespec="seconds")
            self._conn.execute("UPDATE users SET points=? WHERE id=?", (after, user["id"]))
            self._conn.execute("INSERT INTO member_checkins VALUES (?,?,?,?,?,?)", (user["id"], today.isoformat(), streak_days, base_points, bonus_points, created_at))
            self._conn.execute("INSERT INTO point_ledger VALUES (?,?,?,?,?,?,?)", (str(uuid4()), user["id"], base_points, current + base_points, "check_in", "每日签到", created_at))
            if bonus_points:
                self._conn.execute("INSERT INTO point_ledger VALUES (?,?,?,?,?,?,?)", (str(uuid4()), user["id"], bonus_points, after, "check_in_streak", f"连续签到 {streak_days} 天奖励", created_at))
            self._conn.commit()
        return {"points": after, "awarded": awarded, "base_awarded": base_points, "streak_bonus": bonus_points, "streak_days": streak_days, "checked_in_today": True}

    def checkin_status(self, user_id: str) -> dict[str, Any]:
        today = self._china_now().date()
        with self._lock:
            row = self._conn.execute("SELECT streak_days, base_points, bonus_points FROM member_checkins WHERE user_id=? AND checkin_date=?", (user_id, today.isoformat())).fetchone()
            previous = self._conn.execute("SELECT checkin_date, streak_days FROM member_checkins WHERE user_id=? ORDER BY checkin_date DESC LIMIT 1", (user_id,)).fetchone()
        checked_in = bool(row)
        if checked_in:
            streak_days = int(row["streak_days"])
        elif previous and date.fromisoformat(previous["checkin_date"]) == today - timedelta(days=1):
            streak_days = int(previous["streak_days"])
        else:
            streak_days = 0
        return {"checked_in_today": checked_in, "streak_days": streak_days, "next_streak_bonus_days": 7 - (streak_days % 7)}

    def apply_activity_points(self, user_id: str, delta: int, kind: str, note: str, event_key: str = "") -> dict[str, Any]:
        with self._lock:
            if event_key:
                awarded = self._conn.execute("SELECT delta, balance_after FROM activity_point_awards WHERE event_key=?", (event_key,)).fetchone()
                if awarded:
                    return {"points": int(awarded["balance_after"]), "delta": int(awarded["delta"]), "already_applied": True}
            row = self._conn.execute("SELECT points FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise KeyError(user_id)
            current = int(row["points"])
            after = max(0, current + int(delta))
            actual = after - current
            self._conn.execute("UPDATE users SET points=? WHERE id=?", (after, user_id))
            self._conn.execute("INSERT INTO point_ledger VALUES (?,?,?,?,?,?,?)", (str(uuid4()), user_id, actual, after, kind, note, self._china_now().isoformat(timespec="seconds")))
            if event_key:
                self._conn.execute("INSERT INTO activity_point_awards VALUES (?,?,?,?,?)", (event_key, user_id, actual, after, self._china_now().isoformat(timespec="seconds")))
            self._conn.commit()
        return {"points": after, "delta": actual}

    def system_test_user(self) -> dict[str, Any]:
        try: return self.get_user_by_email("admin-stock-test@local")
        except KeyError:
            now = self._now().isoformat(); user_id = str(uuid4())
            with self._lock:
                self._conn.execute("INSERT INTO users (id,email,password_hash,is_paid,created_at,member_status,points) VALUES (?,?,?,?,?,?,?)", (user_id, "admin-stock-test@local", self._hash_password(secrets.token_urlsafe(24)), 1, now, "paid", 0)); self._conn.commit()
            return self.get_user(user_id)

    def get_user_by_email(self, email: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            if not row: raise KeyError(email)
            return self._user_dict(row)


account_service = AccountService()

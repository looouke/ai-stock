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


FEATURES = ("stock", "question", "screening", "master_review")
FREE_LIMITS = {"screening": 0}
FREE_REGISTRATION_GRANTS = {"stock": 3, "question": 3}
PAID_LIMITS = {"stock": 5, "question": 5, "screening": 5, "master_review": 3}
MEMBERSHIP_PLANS = {
    "monthly": {"name": "月卡", "price_fen": 6800, "duration_days": 30},
    "quarterly": {"name": "季卡", "price_fen": 18800, "duration_days": 90},
    "yearly": {"name": "年卡", "price_fen": 72800, "duration_days": 365},
}
DEFAULT_RULES = {
    "stock": {"enabled": True, "cost": 10, "units": 1},
    "question": {"enabled": True, "cost": 10, "units": 1},
    "screening": {"enabled": True, "cost": 80, "units": 1},
}
REFERRAL_REWARD_POINTS = 20


class AccountService:
    def __init__(self) -> None:
        path = Path(__file__).resolve().parents[2] / "data" / "app.sqlite3"
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._pending_card_exports: dict[str, tuple[datetime, list[str]]] = {}
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
                    is_paid INTEGER NOT NULL DEFAULT 0, is_admin INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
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
                CREATE TABLE IF NOT EXISTS stock_personalization_trials (
                    user_id TEXT PRIMARY KEY, used_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS registration_benefits (
                    user_id TEXT NOT NULL, feature TEXT NOT NULL, granted INTEGER NOT NULL,
                    used INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, feature)
                );
                CREATE TABLE IF NOT EXISTS referrals (
                    id TEXT PRIMARY KEY, referrer_user_id TEXT NOT NULL, referred_user_id TEXT NOT NULL UNIQUE,
                    referral_code TEXT NOT NULL, referrer_points INTEGER NOT NULL, referred_points INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'awarded', created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON referrals(referrer_user_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS registration_attempts (
                    actor_key TEXT PRIMARY KEY, failures INTEGER NOT NULL DEFAULT 0,
                    locked_until TEXT, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS app_migrations (key TEXT PRIMARY KEY, applied_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS membership_plans (
                    plan_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, price_fen INTEGER NOT NULL,
                    duration_days INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS card_code_batches (
                    id TEXT PRIMARY KEY, plan_id TEXT NOT NULL, quantity INTEGER NOT NULL, expires_at TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, exported_at TEXT
                );
                CREATE TABLE IF NOT EXISTS card_codes (
                    id TEXT PRIMARY KEY, code_hash TEXT UNIQUE NOT NULL, masked_code TEXT NOT NULL,
                    plan_id TEXT NOT NULL, batch_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
                    expires_at TEXT NOT NULL, redeemed_by TEXT, redeemed_at TEXT, redeemed_expires_at TEXT,
                    disabled_reason TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS card_redemption_attempts (
                    actor_key TEXT PRIMARY KEY, failures INTEGER NOT NULL DEFAULT 0,
                    locked_until TEXT, updated_at TEXT NOT NULL
                );
            """)
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(users)").fetchall()}
            additions = {
                "is_admin": "INTEGER NOT NULL DEFAULT 0",
                "member_status": "TEXT NOT NULL DEFAULT 'free'",
                "member_started_at": "TEXT",
                "member_expires_at": "TEXT",
                "admin_note": "TEXT NOT NULL DEFAULT ''",
                "points": "INTEGER NOT NULL DEFAULT 0",
                "last_login_at": "TEXT",
                "last_active_at": "TEXT",
                "referral_code": "TEXT",
            }
            for name, definition in additions.items():
                if name not in columns:
                    self._conn.execute(f"ALTER TABLE users ADD COLUMN {name} {definition}")
            self._conn.execute("UPDATE users SET is_admin = 1 WHERE lower(email) = ?", ("10759084@qq.com",))
            now = self._now().isoformat()
            self._conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_referral_code ON users(referral_code) WHERE referral_code IS NOT NULL")
            for feature, rule in DEFAULT_RULES.items():
                self._conn.execute(
                    "INSERT OR IGNORE INTO exchange_rules VALUES (?, ?, ?, ?, ?)",
                    (feature, int(rule["enabled"]), rule["cost"], rule["units"], now),
                )
            for plan_id, plan in MEMBERSHIP_PLANS.items():
                self._conn.execute(
                    "INSERT OR IGNORE INTO membership_plans VALUES (?, ?, ?, ?, 1, ?)",
                    (plan_id, plan["name"], plan["price_fen"], plan["duration_days"], now),
                )
            migrated = self._conn.execute("SELECT 1 FROM app_migrations WHERE key='referral_exchange_defaults_v1'").fetchone()
            if not migrated:
                for feature in ("stock", "question"):
                    self._conn.execute("UPDATE exchange_rules SET cost=10,units=1,updated_at=? WHERE feature=?", (now, feature))
                self._conn.execute("INSERT INTO app_migrations VALUES ('referral_exchange_defaults_v1', ?)", (now,))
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
        is_admin = bool(row["is_admin"])
        paid = bool(row["is_paid"]) and row["member_status"] == "paid" and (not expires or expires > self._now().isoformat())
        if bool(row["is_paid"]) and not paid and row["member_status"] != "suspended":
            self._conn.execute("UPDATE users SET is_paid = 0, member_status = 'free' WHERE id = ?", (row["id"],))
            self._conn.commit()
        referral_code = self._ensure_referral_code(row["id"], row["referral_code"])
        referral = self._conn.execute("SELECT COUNT(*) AS invite_count,COALESCE(SUM(referrer_points),0) AS reward_points FROM referrals WHERE referrer_user_id=? AND status='awarded'", (row["id"],)).fetchone()
        return {"id": row["id"], "email": row["email"], "is_paid": paid or is_admin, "is_admin": is_admin, "member_status": "suspended" if row["member_status"] == "suspended" else ("paid" if paid else "free"), "member_started_at": row["member_started_at"], "member_expires_at": expires, "points": int(row["points"] or 0), "created_at": row["created_at"], "last_login_at": row["last_login_at"], "last_active_at": row["last_active_at"], "admin_note": row["admin_note"] or "", "referral_code": referral_code, "referral_count": int(referral["invite_count"] or 0), "referral_reward_points": int(referral["reward_points"] or 0)}

    @staticmethod
    def _normalize_referral_code(value: str) -> str:
        return "".join(char for char in str(value).upper() if char.isalnum())

    def _new_referral_code(self) -> str:
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        payload = "".join(secrets.choice(alphabet) for _ in range(12))
        return "ZYINV" + payload

    def _ensure_referral_code(self, user_id: str, existing: str | None = None) -> str:
        if existing:
            return str(existing)
        while True:
            code = self._new_referral_code()
            try:
                self._conn.execute("UPDATE users SET referral_code=? WHERE id=? AND referral_code IS NULL", (code, user_id))
                return code
            except sqlite3.IntegrityError:
                continue

    def _registration_allowed(self, actor_keys: list[str]) -> bool:
        now = self._now().isoformat()
        for actor_key in actor_keys:
            row = self._conn.execute("SELECT locked_until FROM registration_attempts WHERE actor_key=?", (actor_key,)).fetchone()
            if row and row["locked_until"] and row["locked_until"] > now:
                return False
        return True

    def _record_registration_failure(self, actor_keys: list[str]) -> None:
        now = self._now()
        for actor_key in actor_keys:
            row = self._conn.execute("SELECT failures FROM registration_attempts WHERE actor_key=?", (actor_key,)).fetchone()
            failures = (int(row["failures"]) if row else 0) + 1
            locked_until = (now + timedelta(minutes=15)).isoformat() if failures >= 6 else None
            self._conn.execute("INSERT INTO registration_attempts VALUES (?,?,?,?) ON CONFLICT(actor_key) DO UPDATE SET failures=excluded.failures,locked_until=excluded.locked_until,updated_at=excluded.updated_at", (actor_key, 0 if locked_until else failures, locked_until, now.isoformat()))

    def _award_referral_points(self, user_id: str, delta: int, note: str, created_at: str) -> None:
        row = self._conn.execute("SELECT points FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            raise KeyError(user_id)
        balance = int(row["points"] or 0) + delta
        self._conn.execute("UPDATE users SET points=? WHERE id=?", (balance, user_id))
        self._conn.execute("INSERT INTO point_ledger VALUES (?,?,?,?,?,?,?)", (str(uuid4()), user_id, delta, balance, "referral_reward", note, created_at))

    def register(self, email: str, password: str, referral_code: str = "", source_ip: str = "") -> tuple[dict[str, Any], str]:
        normalized = email.strip().lower()
        if "@" not in normalized or len(password) < 6:
            raise ValueError("邮箱格式或密码长度无效")
        now = self._now().isoformat()
        referral = self._normalize_referral_code(referral_code)
        actor_keys = [f"email:{normalized}", f"ip:{source_ip or 'unknown'}"]
        with self._lock:
            if not self._registration_allowed(actor_keys):
                raise ValueError("注册尝试过于频繁，请稍后重试")
            referrer = None
            if referral:
                referrer = self._conn.execute("SELECT * FROM users WHERE referral_code=?", (referral,)).fetchone()
                if not referrer or referrer["member_status"] == "suspended" or referrer["email"] == normalized:
                    self._record_registration_failure(actor_keys); self._conn.commit()
                    raise ValueError("邀请码无效，请核对后重试")
            user_id = str(uuid4())
            try:
                self._conn.execute("INSERT INTO users (id,email,password_hash,is_paid,created_at,member_status,points,last_login_at,last_active_at) VALUES (?,?,?,?,?,?,?,?,?)", (user_id, normalized, self._hash_password(password), 0, now, "free", 0, now, now))
                self._ensure_referral_code(user_id)
                if referrer:
                    self._conn.execute("INSERT INTO referrals VALUES (?,?,?,?,?,?,?,?)", (str(uuid4()), referrer["id"], user_id, referral, REFERRAL_REWARD_POINTS, REFERRAL_REWARD_POINTS, "awarded", now))
                    self._award_referral_points(referrer["id"], REFERRAL_REWARD_POINTS, "邀请新会员注册奖励", now)
                    self._award_referral_points(user_id, REFERRAL_REWARD_POINTS, "受邀注册奖励", now)
                    self._audit(referrer["id"], "referral_reward", "", str(REFERRAL_REWARD_POINTS), f"邀请码 {referral}", "system")
                    self._audit(user_id, "referral_reward", "", str(REFERRAL_REWARD_POINTS), f"使用邀请码 {referral}", "system")
                for actor_key in actor_keys:
                    self._conn.execute("DELETE FROM registration_attempts WHERE actor_key=?", (actor_key,))
                self._conn.commit()
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                self._record_registration_failure(actor_keys); self._conn.commit()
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
            user = self._user_dict(row)
            self._conn.commit()
            return user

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
        if user.get("is_admin"):
            return {feature: {"daily_limit": None, "used_today": 0, "remaining_today": None, "bonus_today": 0, "quota_type": "unlimited", "unlimited": True, "is_admin": True} for feature in FEATURES}
        today = self._now().date().isoformat(); result = {}
        with self._lock:
            for feature in FEATURES:
                if not user["is_paid"] and feature in FREE_REGISTRATION_GRANTS:
                    granted = FREE_REGISTRATION_GRANTS[feature]
                    now = self._now().isoformat()
                    self._conn.execute(
                        "INSERT OR IGNORE INTO registration_benefits (user_id,feature,granted,used,created_at,updated_at) VALUES (?,?,?,0,?,?)",
                        (user["id"], feature, granted, now, now),
                    )
                    row = self._conn.execute("SELECT granted,used FROM registration_benefits WHERE user_id=? AND feature=?", (user["id"], feature)).fetchone()
                    used = int(row["used"])
                    result[feature] = {"daily_limit": None, "used_today": used, "remaining_today": max(0, int(row["granted"]) - used), "bonus_today": 0, "quota_type": "lifetime", "granted": int(row["granted"])}
                    continue
                row = self._conn.execute("SELECT used, bonus FROM benefit_usage WHERE user_id=? AND usage_date=? AND feature=?", (user["id"], today, feature)).fetchone()
                used, bonus = (int(row["used"]), int(row["bonus"])) if row else (0, 0)
                limit = (PAID_LIMITS if user["is_paid"] else FREE_LIMITS).get(feature, 0) + bonus
                result[feature] = {"daily_limit": limit, "used_today": used, "remaining_today": max(0, limit - used), "bonus_today": bonus, "quota_type": "daily"}
            self._conn.commit()
        return result

    def quota(self, user: dict[str, Any]) -> dict[str, Any]:
        entitlements = self.entitlements(user)
        stock = entitlements["stock"]
        trial = self.personalization_access(user)
        return {**stock, "master_review": entitlements["master_review"], "is_paid_user": user["is_paid"], "is_admin": bool(user.get("is_admin")), "unlimited": bool(user.get("is_admin")), **trial}

    def personalization_access(self, user: dict[str, Any]) -> dict[str, Any]:
        if user.get("is_admin"):
            return {"trial_available": False, "trial_used": False, "personalization_remaining": None, "personalization_access": "admin"}
        if user["is_paid"]:
            today = self._now().date().isoformat()
            with self._lock:
                row = self._conn.execute("SELECT used, bonus FROM benefit_usage WHERE user_id=? AND usage_date=? AND feature='stock'", (user["id"], today)).fetchone()
            used, bonus = (int(row["used"]), int(row["bonus"])) if row else (0, 0)
            return {"trial_available": False, "trial_used": False, "personalization_remaining": max(0, PAID_LIMITS["stock"] + bonus - used), "personalization_access": "paid"}
        with self._lock:
            used = self._conn.execute("SELECT 1 FROM stock_personalization_trials WHERE user_id = ?", (user["id"],)).fetchone() is not None
        return {"trial_available": not used, "trial_used": used, "personalization_remaining": 1 if not used else 0, "personalization_access": "trial" if not used else "upgrade_required"}

    def consume_personalization_trial(self, user: dict[str, Any]) -> bool:
        if user.get("is_admin"):
            return False
        if user["is_paid"]:
            return False
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO stock_personalization_trials (user_id, used_at) VALUES (?, ?)",
                    (user["id"], self._now().isoformat()),
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def consume(self, user: dict[str, Any], feature: str) -> bool:
        if user.get("is_admin"):
            return True
        if feature not in FEATURES: raise ValueError("未知权益类型")
        if user["member_status"] == "suspended": raise PermissionError("账号已暂停服务")
        today = self._now().date().isoformat()
        with self._lock:
            if not user["is_paid"] and feature in FREE_REGISTRATION_GRANTS:
                granted = FREE_REGISTRATION_GRANTS[feature]
                self._conn.execute(
                    "INSERT OR IGNORE INTO registration_benefits (user_id,feature,granted,used,created_at,updated_at) VALUES (?,?,?,0,?,?)",
                    (user["id"], feature, granted, today, today),
                )
                self._conn.execute(
                    "UPDATE registration_benefits SET used=used+1,updated_at=? WHERE user_id=? AND feature=? AND used<granted",
                    (today, user["id"], feature),
                )
                consumed = self._conn.execute("SELECT changes()").fetchone()[0] == 1
                self._conn.commit()
                return consumed
            current = self.entitlements(user)[feature]
            if current["remaining_today"] <= 0: return False
            self._conn.execute("INSERT INTO benefit_usage (user_id,usage_date,feature,used,bonus) VALUES (?,?,?,1,0) ON CONFLICT(user_id,usage_date,feature) DO UPDATE SET used=used+1", (user["id"], today, feature)); self._conn.commit()
        return True

    def refund(self, user_id: str, feature: str) -> None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if row and not self._user_dict(row)["is_paid"] and feature in FREE_REGISTRATION_GRANTS:
                self._conn.execute("UPDATE registration_benefits SET used=MAX(used-1,0),updated_at=? WHERE user_id=? AND feature=?", (self._now().isoformat(), user_id, feature)); self._conn.commit()
                return
            self._conn.execute("UPDATE benefit_usage SET used=MAX(used-1,0) WHERE user_id=? AND usage_date=? AND feature=?", (user_id, self._now().date().isoformat(), feature)); self._conn.commit()

    def consume_quota(self, user: dict[str, Any]) -> bool: return self.consume(user, "stock")
    def refund_quota(self, user_id: str) -> None: self.refund(user_id, "stock")

    @staticmethod
    def _normalize_card_code(code: str) -> str:
        return "".join(char for char in str(code).upper() if char.isalnum())

    @staticmethod
    def _card_hash(normalized_code: str) -> str:
        return hashlib.sha256(normalized_code.encode("ascii")).hexdigest()

    @staticmethod
    def _mask_card_code(code: str) -> str:
        groups = code.split("-")
        return "-".join([groups[0], *("****" for _ in groups[1:-1]), groups[-1]])

    @staticmethod
    def _new_card_code() -> str:
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        payload = "".join(secrets.choice(alphabet) for _ in range(16))
        return "ZYGP-" + "-".join(payload[index:index + 4] for index in range(0, 16, 4))

    def membership_plans(self, include_disabled: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM membership_plans" + ("" if include_disabled else " WHERE enabled=1") + " ORDER BY CASE plan_id WHEN 'monthly' THEN 1 WHEN 'quarterly' THEN 2 ELSE 3 END"
        with self._lock:
            rows = self._conn.execute(sql).fetchall()
        return [{**dict(row), "enabled": bool(row["enabled"]), "price_yuan": f"{int(row['price_fen']) / 100:.0f}"} for row in rows]

    def update_membership_plans(self, plans: list[dict[str, Any]]) -> list[dict[str, Any]]:
        now = self._now().isoformat()
        with self._lock:
            for plan in plans:
                plan_id = str(plan.get("plan_id") or "")
                if plan_id not in MEMBERSHIP_PLANS:
                    raise ValueError("Unknown membership plan")
                self._conn.execute("UPDATE membership_plans SET enabled=?, updated_at=? WHERE plan_id=?", (int(bool(plan.get("enabled"))), now, plan_id))
            self._conn.commit()
        return self.membership_plans(include_disabled=True)

    def create_card_code_batch(self, plan_id: str, quantity: int, note: str) -> dict[str, Any]:
        plans = {plan["plan_id"]: plan for plan in self.membership_plans(include_disabled=True)}
        plan = plans.get(plan_id)
        if not plan or not plan["enabled"]:
            raise ValueError("Membership plan is unavailable")
        now = self._now()
        batch_id = str(uuid4())
        expires_at = now + timedelta(days=365)
        codes: list[str] = []
        with self._lock:
            while len(codes) < quantity:
                code = self._new_card_code()
                try:
                    self._conn.execute(
                        "INSERT INTO card_codes (id,code_hash,masked_code,plan_id,batch_id,status,expires_at,created_at) VALUES (?,?,?,?,?,'active',?,?)",
                        (str(uuid4()), self._card_hash(self._normalize_card_code(code)), self._mask_card_code(code), plan_id, batch_id, expires_at.isoformat(), now.isoformat()),
                    )
                    codes.append(code)
                except sqlite3.IntegrityError:
                    continue
            self._conn.execute(
                "INSERT INTO card_code_batches (id,plan_id,quantity,expires_at,note,created_at) VALUES (?,?,?,?,?,?)",
                (batch_id, plan_id, quantity, expires_at.isoformat(), note.strip(), now.isoformat()),
            )
            self._conn.commit()
            self._pending_card_exports[batch_id] = (now + timedelta(minutes=15), codes)
        return {"id": batch_id, "plan_id": plan_id, "quantity": quantity, "expires_at": expires_at.isoformat(), "download_ready": True}

    def export_card_code_batch(self, batch_id: str) -> dict[str, Any]:
        now = self._now()
        with self._lock:
            batch = self._conn.execute("SELECT * FROM card_code_batches WHERE id=?", (batch_id,)).fetchone()
            if not batch:
                raise KeyError(batch_id)
            if batch["exported_at"]:
                raise ValueError("This batch has already been exported")
            pending = self._pending_card_exports.pop(batch_id, None)
            if not pending or pending[0] < now:
                raise ValueError("The one-time export window has expired; disable this batch and create a new batch")
            self._conn.execute("UPDATE card_code_batches SET exported_at=? WHERE id=?", (now.isoformat(), batch_id))
            self._conn.commit()
        return {"batch": dict(batch), "codes": pending[1]}

    def _redemption_allowed(self, actor_key: str) -> bool:
        row = self._conn.execute("SELECT locked_until FROM card_redemption_attempts WHERE actor_key=?", (actor_key,)).fetchone()
        return not row or not row["locked_until"] or row["locked_until"] <= self._now().isoformat()

    def _record_redemption_failure(self, actor_key: str) -> None:
        now = self._now()
        row = self._conn.execute("SELECT failures FROM card_redemption_attempts WHERE actor_key=?", (actor_key,)).fetchone()
        failures = (int(row["failures"]) if row else 0) + 1
        locked_until = (now + timedelta(minutes=10)).isoformat() if failures >= 5 else None
        self._conn.execute("INSERT INTO card_redemption_attempts VALUES (?,?,?,?) ON CONFLICT(actor_key) DO UPDATE SET failures=excluded.failures,locked_until=excluded.locked_until,updated_at=excluded.updated_at", (actor_key, failures if failures < 5 else 0, locked_until, now.isoformat()))

    def redeem_card_code(self, user: dict[str, Any], code: str, source_ip: str = "") -> dict[str, Any]:
        normalized = self._normalize_card_code(code)
        actor_key = f"{user['id']}:{source_ip or 'unknown'}"
        now = self._now()
        with self._lock:
            if not self._redemption_allowed(actor_key):
                raise ValueError("Too many unsuccessful attempts; please try again later")
            if len(normalized) != 20 or not normalized.startswith("ZYGP"):
                self._record_redemption_failure(actor_key); self._conn.commit()
                raise ValueError("Invalid or unavailable card code")
            row = self._conn.execute("SELECT * FROM card_codes WHERE code_hash=?", (self._card_hash(normalized),)).fetchone()
            if not row or row["status"] != "active" or row["expires_at"] <= now.isoformat():
                self._record_redemption_failure(actor_key); self._conn.commit()
                raise ValueError("Invalid or unavailable card code")
            plan = self._conn.execute("SELECT * FROM membership_plans WHERE plan_id=?", (row["plan_id"],)).fetchone()
            current = self._conn.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
            if not plan or not current:
                raise ValueError("Card code cannot be redeemed at this time")
            existing_expiry = current["member_expires_at"]
            start = now
            if existing_expiry:
                try:
                    parsed = datetime.fromisoformat(existing_expiry)
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=UTC)
                    if parsed > now:
                        start = parsed
                except (TypeError, ValueError):
                    pass
            expires = start + timedelta(days=int(plan["duration_days"]))
            self._conn.execute("UPDATE card_codes SET status='redeemed',redeemed_by=?,redeemed_at=?,redeemed_expires_at=? WHERE id=? AND status='active'", (user["id"], now.isoformat(), expires.isoformat(), row["id"]))
            if self._conn.execute("SELECT changes()").fetchone()[0] != 1:
                self._record_redemption_failure(actor_key); self._conn.commit()
                raise ValueError("Invalid or unavailable card code")
            started_at = current["member_started_at"] or now.isoformat()
            self._conn.execute("UPDATE users SET is_paid=1,member_status='paid',member_started_at=?,member_expires_at=? WHERE id=?", (started_at, expires.isoformat(), user["id"]))
            self._conn.execute("DELETE FROM card_redemption_attempts WHERE actor_key=?", (actor_key,))
            self._audit(user["id"], "card_code_redeem", existing_expiry or "free", expires.isoformat(), f"{plan['display_name']} {row['masked_code']}", "member")
            self._conn.commit()
        return {"plan": {"plan_id": plan["plan_id"], "display_name": plan["display_name"], "duration_days": int(plan["duration_days"])}, "masked_code": row["masked_code"], "expires_at": expires.isoformat(), "user": self.get_user(user["id"]), "entitlements": self.entitlements(self.get_user(user["id"]))}

    def card_code_history(self, user_id: str, limit: int = 12) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT c.masked_code,c.redeemed_at,c.redeemed_expires_at,p.display_name,p.duration_days FROM card_codes c JOIN membership_plans p ON p.plan_id=c.plan_id WHERE c.redeemed_by=? ORDER BY c.redeemed_at DESC LIMIT ?", (user_id, min(max(1, limit), 50))).fetchall()
        return [dict(row) for row in rows]

    def card_code_batches(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT b.*,p.display_name, SUM(c.status='active') AS active_count, SUM(c.status='redeemed') AS redeemed_count, SUM(c.status='disabled') AS disabled_count FROM card_code_batches b JOIN membership_plans p ON p.plan_id=b.plan_id LEFT JOIN card_codes c ON c.batch_id=b.id GROUP BY b.id ORDER BY b.created_at DESC LIMIT ?", (min(max(1, limit), 200),)).fetchall()
        return [dict(row) for row in rows]

    def card_code_redemptions(self, query: str = "", limit: int = 100) -> list[dict[str, Any]]:
        where, params = "WHERE c.status='redeemed'", []
        if query.strip():
            where += " AND (u.email LIKE ? OR c.masked_code LIKE ?)"; params.extend([f"%{query.strip().lower()}%", f"%{query.strip().upper()}%"])
        with self._lock:
            rows = self._conn.execute(f"SELECT c.id,c.masked_code,c.redeemed_at,c.redeemed_expires_at,p.display_name,u.email FROM card_codes c JOIN users u ON u.id=c.redeemed_by JOIN membership_plans p ON p.plan_id=c.plan_id {where} ORDER BY c.redeemed_at DESC LIMIT ?", [*params, min(max(1, limit), 200)]).fetchall()
        return [dict(row) for row in rows]

    def card_codes(self, batch_id: str = "", limit: int = 100) -> list[dict[str, Any]]:
        where, params = "", []
        if batch_id:
            where, params = " WHERE batch_id=?", [batch_id]
        with self._lock:
            rows = self._conn.execute(f"SELECT id,masked_code,plan_id,batch_id,status,expires_at,disabled_reason,created_at FROM card_codes{where} ORDER BY created_at DESC LIMIT ?", [*params, min(max(1, limit), 200)]).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _mask_referral_email(email: str) -> str:
        local, separator, domain = str(email).partition("@")
        if not separator:
            return "***"
        return f"{local[:2]}***@{domain}"

    def referral_detail(self, user_id: str, limit: int = 12) -> dict[str, Any]:
        user = self.get_user(user_id)
        with self._lock:
            rows = self._conn.execute(
                "SELECT u.email,r.created_at,r.referrer_points,r.status FROM referrals r JOIN users u ON u.id=r.referred_user_id WHERE r.referrer_user_id=? ORDER BY r.created_at DESC LIMIT ?",
                (user_id, min(max(1, limit), 50)),
            ).fetchall()
        items = [{"member": self._mask_referral_email(row["email"]), "created_at": row["created_at"], "points": int(row["referrer_points"]), "status": row["status"]} for row in rows]
        return {"referral_code": user["referral_code"], "invited_count": int(user["referral_count"]), "reward_points": int(user["referral_reward_points"]), "items": items}

    def record_referral_copy(self, user_id: str, kind: str) -> None:
        if kind not in {"code", "link"}:
            raise ValueError("Unknown referral copy type")
        with self._lock:
            self._audit(user_id, "referral_copy", "", kind, "会员主动复制邀请码或邀请链接", "member")
            self._conn.commit()

    def admin_referrals(self, query: str = "", limit: int = 100) -> dict[str, Any]:
        where, params = "", []
        if query.strip():
            term = f"%{query.strip().lower()}%"
            where = " WHERE lower(referrer.email) LIKE ? OR lower(referred.email) LIKE ? OR lower(r.referral_code) LIKE ?"
            params = [term, term, term]
        with self._lock:
            rows = self._conn.execute(
                f"SELECT r.referral_code,r.created_at,r.referrer_points,r.referred_points,r.status,referrer.email AS referrer_email,referred.email AS referred_email FROM referrals r JOIN users referrer ON referrer.id=r.referrer_user_id JOIN users referred ON referred.id=r.referred_user_id{where} ORDER BY r.created_at DESC LIMIT ?",
                [*params, min(max(1, limit), 200)],
            ).fetchall()
        return {"items": [dict(row) for row in rows]}

    def disable_card_code(self, code_id: str, reason: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM card_codes WHERE id=?", (code_id,)).fetchone()
            if not row: raise KeyError(code_id)
            if row["status"] != "active": raise ValueError("Only unused active card codes can be disabled")
            self._conn.execute("UPDATE card_codes SET status='disabled',disabled_reason=? WHERE id=?", (reason.strip(), code_id)); self._conn.commit()
        return {"id": code_id, "status": "disabled"}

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
            for table in ("sessions", "quota_usage", "benefit_usage", "registration_benefits", "point_ledger", "member_audit", "member_checkins", "activity_point_awards"):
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
                self._conn.execute("INSERT INTO users (id,email,password_hash,is_paid,is_admin,created_at,member_status,points) VALUES (?,?,?,?,?,?,?,?)", (user_id, "admin-stock-test@local", self._hash_password(secrets.token_urlsafe(24)), 1, 1, now, "paid", 0)); self._conn.commit()
            return self.get_user(user_id)

    def get_user_by_email(self, email: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            if not row: raise KeyError(email)
            return self._user_dict(row)


account_service = AccountService()

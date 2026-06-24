import sqlite3
import json
import os
import threading
import base64
import hashlib
import logging
from datetime import datetime
from typing import Optional, List, Dict, Any

from .models import Account, Proxy, Session

log = logging.getLogger("farm.db")

# ---------------------------------------------------------------------------
# Fernet encryption helpers (uses FARM_ENCRYPTION_KEY env var)
# ---------------------------------------------------------------------------
try:
    from cryptography.fernet import Fernet
except ImportError:
    Fernet = None


def _get_fernet():
    """Return a Fernet instance keyed from the ``FARM_ENCRYPTION_KEY`` env var.

    The env var can be any length; we SHA-256 it to produce exactly 32 bytes
    and then base64-url-encode it for Fernet.
    """
    raw = os.environ.get("FARM_ENCRYPTION_KEY")
    if not raw:
        return None
    key = base64.urlsafe_b64encode(hashlib.sha256(raw.encode()).digest())
    return Fernet(key)


def _encrypt(plaintext: Optional[str]) -> Optional[str]:
    """Encrypt *plaintext* with Fernet, or return as-is if no key is set."""
    if plaintext is None:
        return None
    f = _get_fernet()
    if f is None:
        return plaintext
    return f.encrypt(plaintext.encode()).decode()


def _decrypt(ciphertext: Optional[str]) -> Optional[str]:
    """Decrypt *ciphertext* with Fernet, or return as-is if no key is set."""
    if ciphertext is None:
        return None
    f = _get_fernet()
    if f is None:
        return ciphertext
    try:
        return f.decrypt(ciphertext.encode()).decode()
    except Exception:
        log.warning("Failed to decrypt value — returning raw")
        return ciphertext


# ---------------------------------------------------------------------------
# Manager
# ---------------------------------------------------------------------------

class DatabaseManager:
    """Thread-safe SQLite database manager for account farm operations.

    All cookie and session data is transparently encrypted via Fernet when
    the ``FARM_ENCRYPTION_KEY`` environment variable is set.
    """

    def __init__(self, db_path: str = "farm.db"):
        if Fernet is None:
            log.warning("cryptography package not installed — cookies stored in plaintext")
        elif not os.environ.get("FARM_ENCRYPTION_KEY"):
            log.warning(
                "FARM_ENCRYPTION_KEY not set — cookies stored in plaintext. "
                "Set it in your .env or environment for encrypted storage."
            )
        self.db_path = db_path
        self._local = threading.local()
        self._init_schema()

    @property
    def _conn(self) -> sqlite3.Connection:
        """Get thread-local connection."""
        if not hasattr(self._local, "conn") or self._local.conn is None:
            self._local.conn = sqlite3.connect(self.db_path)
            self._local.conn.row_factory = sqlite3.Row
            self._local.conn.execute("PRAGMA journal_mode=WAL")
            self._local.conn.execute("PRAGMA foreign_keys=ON")
        return self._local.conn

    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        cursor = self._conn.execute(sql, params)
        self._conn.commit()
        return cursor

    def _fetchone(self, sql: str, params: tuple = ()) -> Optional[sqlite3.Row]:
        return self._conn.execute(sql, params).fetchone()

    def _fetchall(self, sql: str, params: tuple = ()) -> List[sqlite3.Row]:
        return self._conn.execute(sql, params).fetchall()

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------
    def _init_schema(self) -> None:
        schema = """
        CREATE TABLE IF NOT EXISTS accounts (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            username    TEXT NOT NULL,
            password    TEXT NOT NULL,
            email       TEXT NOT NULL DEFAULT '',
            platform    TEXT NOT NULL DEFAULT '',
            status      TEXT NOT NULL DEFAULT 'Warm-up'
                        CHECK(status IN ('Active', 'Suspended', 'Warm-up', 'Checkpoint', '2FA_Failed', 'Cookie_Expired')),
            proxy_id    INTEGER REFERENCES proxies(id),
            cookies     TEXT,
            two_factor_secret TEXT,
            notes       TEXT,
            created_at  TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS proxies (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            ip                  TEXT NOT NULL,
            port                INTEGER NOT NULL,
            username            TEXT,
            password            TEXT,
            proxy_type          TEXT NOT NULL DEFAULT 'Residential'
                                CHECK(proxy_type IN ('Residential', 'Mobile', 'Datacenter')),
            assigned_account_id INTEGER REFERENCES accounts(id),
            is_active           INTEGER NOT NULL DEFAULT 1,
            created_at          TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS sessions (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id   INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            cookies      TEXT,
            local_storage TEXT,
            session_data TEXT,
            user_agent   TEXT,
            created_at   TEXT NOT NULL DEFAULT (datetime('now')),
            expires_at   TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_accounts_status   ON accounts(status);
        CREATE INDEX IF NOT EXISTS idx_accounts_platform ON accounts(platform);
        CREATE INDEX IF NOT EXISTS idx_proxies_assigned  ON proxies(assigned_account_id);
        CREATE INDEX IF NOT EXISTS idx_sessions_account  ON sessions(account_id);

        CREATE TABLE IF NOT EXISTS farm_stats (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp         TEXT NOT NULL DEFAULT (datetime('now')),
            account_username  TEXT NOT NULL,
            video_url         TEXT NOT NULL DEFAULT '',
            watch_time_achieved INTEGER NOT NULL DEFAULT 0,
            status            TEXT NOT NULL CHECK(status IN ('SUCCESS', 'FAILED')),
            error_message     TEXT NOT NULL DEFAULT ''
        );

        CREATE INDEX IF NOT EXISTS idx_farm_stats_ts ON farm_stats(timestamp);
        """
        self._conn.executescript(schema)
        self._conn.commit()

    # ------------------------------------------------------------------
    # Account CRUD
    # ------------------------------------------------------------------
    def add_account(
        self,
        username: str,
        password: str,
        email: str = "",
        platform: str = "",
        status: str = "Warm-up",
        proxy_id: Optional[int] = None,
        cookies: Optional[str] = None,
        two_factor_secret: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> int:
        sql = """
            INSERT INTO accounts (username, password, email, platform, status, proxy_id, cookies, two_factor_secret, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        cursor = self._execute(sql, (
            username, password, email, platform, status, proxy_id,
            _encrypt(cookies), _encrypt(two_factor_secret), notes,
        ))
        return cursor.lastrowid

    def update_account(self, account_id: int, **kwargs) -> bool:
        allowed = {"username", "password", "email", "platform",
                   "status", "proxy_id", "cookies", "two_factor_secret", "notes"}
        updates = {k: v for k, v in kwargs.items() if k in allowed}
        if not updates:
            return False
        if "cookies" in updates:
            updates["cookies"] = _encrypt(updates["cookies"])
        if "two_factor_secret" in updates:
            updates["two_factor_secret"] = _encrypt(updates["two_factor_secret"])
        updates["updated_at"] = datetime.utcnow().isoformat()
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values()) + [account_id]
        self._execute(f"UPDATE accounts SET {set_clause} WHERE id = ?", tuple(values))
        return True

    def get_account(self, account_id: int) -> Optional[Account]:
        row = self._fetchone("SELECT * FROM accounts WHERE id = ?", (account_id,))
        if not row:
            return None
        return self._decrypt_account(Account(**row))

    @staticmethod
    def _decrypt_account(acc: Account) -> Account:
        if acc.cookies:
            acc.cookies = _decrypt(acc.cookies)
        if acc.two_factor_secret:
            acc.two_factor_secret = _decrypt(acc.two_factor_secret)
        return acc

    def get_account_by_username(self, username: str, platform: str = "") -> Optional[Account]:
        if platform:
            row = self._fetchone(
                "SELECT * FROM accounts WHERE username = ? AND platform = ?",
                (username, platform),
            )
        else:
            row = self._fetchone("SELECT * FROM accounts WHERE username = ?", (username,))
        if not row:
            return None
        return self._decrypt_account(Account(**row))

    def list_accounts(
        self,
        status: Optional[str] = None,
        platform: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Account]:
        conditions = []
        params = []
        if status:
            conditions.append("status = ?")
            params.append(status)
        if platform:
            conditions.append("platform = ?")
            params.append(platform)
        where = " AND ".join(conditions) if conditions else "1=1"
        rows = self._fetchall(
            f"SELECT * FROM accounts WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            tuple(params + [limit, offset]),
        )
        return [self._decrypt_account(Account(**r)) for r in rows]

    def fetch_next_available(self, platform: str = "") -> Optional[Account]:
        sql = """
            SELECT a.*
            FROM accounts a
            LEFT JOIN proxies p ON a.proxy_id = p.id
            WHERE a.status IN ('Active', 'Warm-up')
              AND (p.is_active IS NULL OR p.is_active = 1)
              AND (? = '' OR a.platform = ?)
            ORDER BY
                CASE a.status WHEN 'Active' THEN 1 WHEN 'Warm-up' THEN 2 END,
                a.updated_at ASC
            LIMIT 1
        """
        row = self._fetchone(sql, (platform, platform))
        if not row:
            return None
        return self._decrypt_account(Account(**row))

    def count_accounts(self, status: Optional[str] = None, platform: Optional[str] = None) -> int:
        conditions = []
        params = []
        if status:
            conditions.append("status = ?")
            params.append(status)
        if platform:
            conditions.append("platform = ?")
            params.append(platform)
        where = " AND ".join(conditions) if conditions else "1=1"
        row = self._fetchone(
            f"SELECT COUNT(*) as cnt FROM accounts WHERE {where}", tuple(params)
        )
        return row["cnt"] if row else 0

    def delete_account(self, account_id: int) -> bool:
        self._execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
        self._execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        return True

    # ------------------------------------------------------------------
    # Proxy CRUD
    # ------------------------------------------------------------------
    def add_proxy(
        self,
        ip: str,
        port: int,
        username: Optional[str] = None,
        password: Optional[str] = None,
        proxy_type: str = "Residential",
        assigned_account_id: Optional[int] = None,
    ) -> int:
        sql = """
            INSERT INTO proxies (ip, port, username, password, proxy_type, assigned_account_id)
            VALUES (?, ?, ?, ?, ?, ?)
        """
        cursor = self._execute(sql, (ip, port, username, password, proxy_type, assigned_account_id))
        return cursor.lastrowid

    def assign_proxy_to_account(self, proxy_id: int, account_id: int) -> bool:
        self.update_proxy(proxy_id, assigned_account_id=account_id)
        self.update_account(account_id, proxy_id=proxy_id)
        return True

    def update_proxy(self, proxy_id: int, **kwargs) -> bool:
        allowed = {"ip", "port", "username", "password", "proxy_type",
                   "assigned_account_id", "is_active"}
        updates = {k: v for k, v in kwargs.items() if k in allowed}
        if not updates:
            return False
        updates["updated_at"] = datetime.utcnow().isoformat()
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        values = list(updates.values()) + [proxy_id]
        self._execute(f"UPDATE proxies SET {set_clause} WHERE id = ?", tuple(values))
        return True

    def get_proxy(self, proxy_id: int) -> Optional[Proxy]:
        row = self._fetchone("SELECT * FROM proxies WHERE id = ?", (proxy_id,))
        return Proxy(**row) if row else None

    def get_unassigned_proxy(self, proxy_type: str = "Residential") -> Optional[Proxy]:
        row = self._fetchone(
            "SELECT * FROM proxies WHERE assigned_account_id IS NULL AND is_active = 1 AND proxy_type = ? LIMIT 1",
            (proxy_type,),
        )
        return Proxy(**row) if row else None

    def list_proxies(self, is_active: Optional[bool] = None) -> List[Proxy]:
        if is_active is not None:
            rows = self._fetchall("SELECT * FROM proxies WHERE is_active = ? ORDER BY created_at DESC", (int(is_active),))
        else:
            rows = self._fetchall("SELECT * FROM proxies ORDER BY created_at DESC")
        return [Proxy(**r) for r in rows]

    def delete_proxy(self, proxy_id: int) -> bool:
        self._execute("UPDATE accounts SET proxy_id = NULL WHERE proxy_id = ?", (proxy_id,))
        self._execute("DELETE FROM proxies WHERE id = ?", (proxy_id,))
        return True

    # ------------------------------------------------------------------
    # Session CRUD (encrypted)
    # ------------------------------------------------------------------
    def save_session(
        self,
        account_id: int,
        cookies: Optional[str] = None,
        local_storage: Optional[str] = None,
        session_data: Optional[str] = None,
        user_agent: Optional[str] = None,
        expires_at: Optional[str] = None,
    ) -> int:
        existing = self._fetchone("SELECT id FROM sessions WHERE account_id = ?", (account_id,))
        kwargs = {
            "cookies": _encrypt(cookies),
            "local_storage": _encrypt(local_storage),
            "session_data": _encrypt(session_data),
            "user_agent": user_agent,
            "expires_at": expires_at,
        }
        if existing:
            set_clause = ", ".join(f"{k} = ?" for k in kwargs if k != "user_agent")
            set_clause += ", user_agent = ?"
            vals = [v for k, v in kwargs.items()] + [account_id]
            self._execute(
                f"UPDATE sessions SET {set_clause} WHERE account_id = ?", tuple(vals)
            )
            return existing["id"]
        sql = """
            INSERT INTO sessions (account_id, cookies, local_storage, session_data, user_agent, expires_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """
        cursor = self._execute(sql, (
            account_id, kwargs["cookies"], kwargs["local_storage"],
            kwargs["session_data"], user_agent, expires_at,
        ))
        return cursor.lastrowid

    def get_session(self, account_id: int) -> Optional[Session]:
        row = self._fetchone("SELECT * FROM sessions WHERE account_id = ?", (account_id,))
        if not row:
            return None
        sess = Session(**row)
        if sess.cookies:
            sess.cookies = _decrypt(sess.cookies)
        if sess.local_storage:
            sess.local_storage = _decrypt(sess.local_storage)
        if sess.session_data:
            sess.session_data = _decrypt(sess.session_data)
        return sess

    def delete_session(self, account_id: int) -> bool:
        self._execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
        return True

    # ------------------------------------------------------------------
    # Bulk & Utility
    # ------------------------------------------------------------------
    def bulk_add_accounts(self, accounts: List[Dict[str, Any]]) -> List[int]:
        ids = []
        for acc in accounts:
            acc_id = self.add_account(
                username=acc["username"],
                password=acc["password"],
                email=acc.get("email", ""),
                platform=acc.get("platform", ""),
                status=acc.get("status", "Warm-up"),
                proxy_id=acc.get("proxy_id"),
                cookies=acc.get("cookies"),
                two_factor_secret=acc.get("two_factor_secret"),
                notes=acc.get("notes"),
            )
            ids.append(acc_id)
        return ids

    def bulk_add_proxies(self, proxies: List[Dict[str, Any]]) -> List[int]:
        ids = []
        for pr in proxies:
            pr_id = self.add_proxy(
                ip=pr["ip"],
                port=pr["port"],
                username=pr.get("username"),
                password=pr.get("password"),
                proxy_type=pr.get("proxy_type", "Residential"),
                assigned_account_id=pr.get("assigned_account_id"),
            )
            ids.append(pr_id)
        return ids

    def get_stats(self) -> Dict[str, int]:
        total = self.count_accounts()
        active = self.count_accounts(status="Active")
        warmup = self.count_accounts(status="Warm-up")
        suspended = self.count_accounts(status="Suspended")
        proxies_total = len(self.list_proxies())
        proxies_free = len(self.list_proxies(is_active=True))
        return {
            "total_accounts": total,
            "active": active,
            "warm_up": warmup,
            "suspended": suspended,
            "total_proxies": proxies_total,
            "available_proxies": proxies_free,
        }

    # ------------------------------------------------------------------
    # Telemetry (farm_stats)
    # ------------------------------------------------------------------
    def log_farm_action(
        self,
        account_username: str,
        video_url: str = "",
        watch_time_achieved: int = 0,
        status: str = "SUCCESS",
        error_message: str = "",
    ) -> int:
        """Write a telemetry row to ``farm_stats``."""
        sql = """
            INSERT INTO farm_stats (account_username, video_url, watch_time_achieved, status, error_message)
            VALUES (?, ?, ?, ?, ?)
        """
        cursor = self._execute(sql, (account_username, video_url, watch_time_achieved, status, error_message))
        return cursor.lastrowid

    def get_total_successful_views(self) -> int:
        """Return the total number of successful view completions."""
        row = self._fetchone("SELECT COUNT(*) as cnt FROM farm_stats WHERE status = 'SUCCESS'")
        return row["cnt"] if row else 0

    def get_total_failed_actions(self) -> int:
        """Return the total number of failed actions."""
        row = self._fetchone("SELECT COUNT(*) as cnt FROM farm_stats WHERE status = 'FAILED'")
        return row["cnt"] if row else 0

    def get_total_watch_time_seconds(self) -> int:
        """Return the sum of all successfully completed watch time."""
        row = self._fetchone("SELECT COALESCE(SUM(watch_time_achieved), 0) as total FROM farm_stats WHERE status = 'SUCCESS'")
        return row["total"] if row else 0

    def get_live_farm_history(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Fetch the most recent *limit* telemetry rows."""
        rows = self._fetchall(
            "SELECT * FROM farm_stats ORDER BY timestamp DESC LIMIT ?", (limit,)
        )
        return [dict(r) for r in rows]

    def close(self) -> None:
        if hasattr(self._local, "conn") and self._local.conn:
            self._local.conn.close()
            self._local.conn = None

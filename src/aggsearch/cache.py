"""SQLite 两级缓存：查询级（短 TTL）与页面级（长 TTL）。"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


class Cache:
    def __init__(
        self,
        path: Path,
        *,
        query_ttl: int = 3600,
        page_ttl: int = 604800,
        enabled: bool = True,
    ) -> None:
        self.path = Path(path)
        self.query_ttl = query_ttl
        self.page_ttl = page_ttl
        self.enabled = enabled
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        if self.enabled:
            self._init_db()

    def _init_db(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS kv ("
            " key TEXT PRIMARY KEY,"
            " value TEXT NOT NULL,"
            " expires REAL NOT NULL)"
        )
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_expires ON kv(expires)")
        self._conn.commit()

    # --- 基础读写 ---
    def get(self, key: str) -> str | None:
        if not self.enabled or self._conn is None:
            return None
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT value, expires FROM kv WHERE key = ?", (key,)
            ).fetchone()
            if row is None:
                return None
            value, expires = row
            if expires < now:
                self._conn.execute("DELETE FROM kv WHERE key = ?", (key,))
                self._conn.commit()
                return None
            return value

    def set(self, key: str, value: str, ttl: int) -> None:
        if not self.enabled or self._conn is None:
            return
        expires = time.time() + ttl
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv(key, value, expires) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, expires=excluded.expires",
                (key, value, expires),
            )
            self._conn.commit()

    def get_json(self, key: str) -> Any | None:
        raw = self.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    def set_json(self, key: str, value: Any, ttl: int) -> None:
        self.set(key, json.dumps(value, ensure_ascii=False), ttl)

    def purge_expired(self) -> int:
        if not self.enabled or self._conn is None:
            return 0
        with self._lock:
            cur = self._conn.execute("DELETE FROM kv WHERE expires < ?", (time.time(),))
            self._conn.commit()
            return cur.rowcount

    def close(self) -> None:
        if self._conn is not None:
            with self._lock:
                self._conn.close()
                self._conn = None

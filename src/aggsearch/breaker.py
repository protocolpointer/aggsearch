"""熔断状态持久化。

进程内的熔断器在 CLI 场景下毫无意义——每次调用都是新进程。
把状态落到 SQLite，跨进程、跨重启都能保留，5 分钟冷却后会自愈。
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS breaker (
    name       TEXT PRIMARY KEY,
    fails      REAL NOT NULL DEFAULT 0,
    open_until REAL NOT NULL DEFAULT 0,
    updated    REAL NOT NULL DEFAULT 0
)
"""


class BreakerStore:
    """熔断状态存储；path 为 None 时退化为纯内存（不持久化）。"""

    def __init__(self, path: Path | str | None) -> None:
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        if self.path is not None:
            self._init_db()

    def _init_db(self) -> None:
        path = self.path
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(_SCHEMA)
        self._conn.commit()

    def load(self) -> dict[str, dict[str, float]]:
        if self._conn is None:
            return {}
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, fails, open_until FROM breaker"
            ).fetchall()
        return {
            name: {"fails": float(fails), "open_until": float(open_until)}
            for name, fails, open_until in rows
        }

    def save(self, state: dict[str, dict[str, float]]) -> None:
        if self._conn is None or not state:
            return
        now = time.time()
        rows = [
            (
                name,
                float(value.get("fails", 0.0)),
                float(value.get("open_until", 0.0)),
                now,
            )
            for name, value in state.items()
        ]
        with self._lock:
            self._conn.executemany(
                "INSERT INTO breaker(name, fails, open_until, updated) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET "
                "fails = excluded.fails, "
                "open_until = excluded.open_until, "
                "updated = excluded.updated",
                rows,
            )
            self._conn.commit()

    def close(self) -> None:
        if self._conn is not None:
            with self._lock:
                self._conn.close()
                self._conn = None

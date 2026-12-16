"""Database connection, pragmas and migration runner.

``sqlite3`` is synchronous. Rather than fight it, :class:`Database` is a
thread-safe synchronous wrapper and the async facade
(:class:`~arc.memory.store.AsyncMemory`) runs calls on the blocking pool.
All access is serialised through a re-entrant lock, so WAL contention between our
own threads cannot turn into ``database is locked`` errors.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from arc.errors import MemoryStoreError, SchemaVersionMismatch
from arc.logging_setup import get_logger
from arc.memory.schema import MIGRATIONS, SCHEMA_VERSION

log = get_logger(__name__)


class Database:
    """A single connection, serialised, with migrations applied on open."""

    def __init__(self, path: Path | str, *, timeout: float = 10.0, read_only: bool = False) -> None:
        self.path = Path(path)
        self.timeout = timeout
        self.read_only = read_only
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()

    # -- lifecycle ---------------------------------------------------------

    def connect(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is not None:
                return self._conn
            if not self.read_only:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                if self.read_only:
                    uri = f"file:{self.path.as_posix()}?mode=ro"
                    conn = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=self.timeout)
                else:
                    conn = sqlite3.connect(
                        str(self.path), check_same_thread=False, timeout=self.timeout, isolation_level=None
                    )
            except sqlite3.Error as exc:
                raise MemoryStoreError(f"cannot open database {self.path}: {exc}") from exc

            conn.row_factory = sqlite3.Row
            self._conn = conn
            self._apply_pragmas(conn)
            if not self.read_only:
                self._migrate(conn)
            return conn

    def _apply_pragmas(self, conn: sqlite3.Connection) -> None:
        pragmas = [
            "PRAGMA foreign_keys = ON",
            "PRAGMA busy_timeout = 10000",
            "PRAGMA temp_store = MEMORY",
            "PRAGMA trusted_schema = OFF",
        ]
        if not self.read_only:
            pragmas += [
                "PRAGMA journal_mode = WAL",
                "PRAGMA synchronous = NORMAL",
                "PRAGMA wal_autocheckpoint = 512",
            ]
        for statement in pragmas:
            try:
                conn.execute(statement)
            except sqlite3.Error as exc:  # pragma: no cover - unusual environments
                log.debug("pragma failed (%s): %s", statement, exc)

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            return self.connect()
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.execute("PRAGMA optimize")
            except sqlite3.Error:
                pass
            try:
                self._conn.close()
            finally:
                self._conn = None

    def __enter__(self) -> Database:
        self.connect()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- migrations --------------------------------------------------------

    def _migrate(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        current = self._read_version(conn)
        if current > SCHEMA_VERSION:
            raise SchemaVersionMismatch(current, SCHEMA_VERSION)
        if current == SCHEMA_VERSION and current > 0:
            return
        for version, ddl in MIGRATIONS:
            if version <= current:
                continue
            log.info("applying memory migration v%s", version)
            try:
                conn.executescript(ddl)
            except sqlite3.Error as exc:
                raise MemoryStoreError(f"migration v{version} failed: {exc}") from exc
            self._write_version(conn, version)
        if current == 0:
            self._write_version(conn, SCHEMA_VERSION)

    @staticmethod
    def _read_version(conn: sqlite3.Connection) -> int:
        try:
            row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        except sqlite3.Error:
            return 0
        if row is None:
            return 0
        try:
            return int(row[0])
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _write_version(conn: sqlite3.Connection, version: int) -> None:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(version),),
        )

    @property
    def schema_version(self) -> int:
        return self._read_version(self.conn)

    # -- query primitives --------------------------------------------------

    def execute(self, sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            try:
                return self.conn.execute(sql, params)
            except sqlite3.Error as exc:
                raise MemoryStoreError(f"{exc} | sql={_oneline(sql)}") from exc

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]) -> sqlite3.Cursor:
        with self._lock:
            try:
                return self.conn.executemany(sql, seq)
            except sqlite3.Error as exc:
                raise MemoryStoreError(f"{exc} | sql={_oneline(sql)}") from exc

    def query(self, sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            try:
                return list(self.conn.execute(sql, params).fetchall())
            except sqlite3.Error as exc:
                raise MemoryStoreError(f"{exc} | sql={_oneline(sql)}") from exc

    def query_one(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = ()
    ) -> sqlite3.Row | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def scalar(self, sql: str, params: Sequence[Any] | dict[str, Any] = (), default: Any = None) -> Any:
        row = self.query_one(sql, params)
        if row is None:
            return default
        value = row[0]
        return default if value is None else value

    def insert_many(self, sql: str, seq: Iterable[Sequence[Any]]) -> int:
        with self._lock:
            try:
                cursor = self.conn.executemany(sql, seq)
                return cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
            except sqlite3.Error as exc:
                raise MemoryStoreError(f"{exc} | sql={_oneline(sql)}") from exc

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Explicit transaction. Nested use joins the outer one."""
        conn = self.conn
        with self._lock:
            outermost = not conn.in_transaction
            if outermost:
                conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                if outermost and conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            else:
                if outermost and conn.in_transaction:
                    conn.execute("COMMIT")

    # -- maintenance -------------------------------------------------------

    def vacuum(self) -> None:
        with self._lock:
            self.conn.execute("VACUUM")

    def checkpoint(self) -> None:
        with self._lock:
            try:
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error as exc:
                log.debug("wal checkpoint failed: %s", exc)

    def optimize(self) -> None:
        with self._lock:
            try:
                self.conn.execute("PRAGMA optimize")
            except sqlite3.Error:
                pass
            try:
                self.conn.execute("ANALYZE")
            except sqlite3.Error:
                pass

    def stats(self) -> dict[str, Any]:
        tables = [
            "sessions", "messages", "missions", "tasks", "notes", "note_embeddings",
            "preferences", "experiences", "error_patterns", "tool_calls", "approvals",
            "projects", "artifacts", "observations",
        ]
        counts: dict[str, int] = {}
        for table in tables:
            try:
                counts[table] = int(self.scalar(f"SELECT COUNT(*) FROM {table}", default=0) or 0)
            except MemoryStoreError:
                counts[table] = -1
        size = 0
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(self.path) + suffix)
            if candidate.exists():
                size += candidate.stat().st_size
        return {
            "path": str(self.path),
            "schema_version": self.schema_version,
            "size_bytes": size,
            "tables": counts,
        }


def _oneline(sql: str) -> str:
    return " ".join(sql.split())[:200]

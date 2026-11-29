from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


def _is_uri(path) -> bool:
    return isinstance(path, str) and path.startswith("file:")


def _tune(conn: sqlite3.Connection, *, memory: bool = False) -> None:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if not memory:
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")


def connect(path=None) -> sqlite3.Connection:
    """Read connection: implicit deferred transactions (reads only)."""
    target = path or DB_PATH
    uri = _is_uri(target)
    conn = sqlite3.connect(target, uri=uri, check_same_thread=False, timeout=30)
    _tune(conn, memory="mode=memory" in str(target))
    return conn


def connect_rw(path=None) -> sqlite3.Connection:
    """Write connection: autocommit mode, explicit BEGIN IMMEDIATE transactions."""
    target = path or DB_PATH
    uri = _is_uri(target)
    conn = sqlite3.connect(
        target, uri=uri, check_same_thread=False, timeout=30, isolation_level=None
    )
    _tune(conn, memory="mode=memory" in str(target))
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def txn(path=None):
    """Serialized write transaction.

    BEGIN IMMEDIATE takes the write lock up front, so the read-check-write
    sequences inside a handler cannot interleave with another writer. This is
    what makes "喂狗" and "扳闩" a single adjudication unit instead of a
    read-then-write race.
    """
    conn = connect_rw(path)
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        if conn.in_transaction:
            conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.OperationalError:
                pass
        raise
    finally:
        conn.close()


def ensure_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS boards (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          timeout_sec INTEGER NOT NULL DEFAULT 8,
          latch_state TEXT NOT NULL DEFAULT '开闩',
          feed_generation INTEGER NOT NULL DEFAULT 1,
          last_feed_at TEXT,
          note TEXT
        );
        CREATE TABLE IF NOT EXISTS feed_ticks (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          generation INTEGER NOT NULL,
          at TEXT NOT NULL,
          source TEXT NOT NULL DEFAULT '人工',
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS latch_events (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          action TEXT NOT NULL,
          generation INTEGER NOT NULL,
          at TEXT NOT NULL,
          detail TEXT,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS reset_windows (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          status TEXT NOT NULL,
          opened_at TEXT NOT NULL,
          closes_at TEXT,
          forbid_write INTEGER NOT NULL DEFAULT 1,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS write_attempts (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          payload TEXT NOT NULL,
          result TEXT NOT NULL,
          at TEXT NOT NULL,
          note TEXT,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS miss_ledgers (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          status TEXT NOT NULL,
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          detail TEXT NOT NULL,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS feed_verdicts (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          generation INTEGER NOT NULL,
          tick_id INTEGER,
          verdict TEXT NOT NULL,
          reason TEXT,
          mode TEXT NOT NULL,
          latch_state TEXT NOT NULL,
          red_ledger_id INTEGER,
          at TEXT NOT NULL,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref TEXT,
          detail TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_feed_verdicts_board
          ON feed_verdicts(board_id, generation);
        CREATE INDEX IF NOT EXISTS idx_latch_events_board
          ON latch_events(board_id, generation);
        CREATE INDEX IF NOT EXISTS idx_miss_board
          ON miss_ledgers(board_id, status);
        """
    )
    # additive migrations for databases created by older builds
    ensure_column(conn, "miss_ledgers", "red_feed", "INTEGER NOT NULL DEFAULT 0")
    ensure_column(conn, "miss_ledgers", "feed_verdict_id", "INTEGER")

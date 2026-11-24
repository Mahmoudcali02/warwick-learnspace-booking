"""Opens the SQLite database, creates the tables and runs queries."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import REASONS, RESOURCE_TYPES, ROLES, STATUS_CONFIRMED, STATUSES

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class Database:
    """Wraps one SQLite connection. Tests pass ':memory:' and the app passes a file path."""

    def __init__(self, path: str = ":memory:"):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row          # rows can be read by column name
        self.conn.execute("PRAGMA foreign_keys = ON")

    def close(self) -> None:
        self.conn.close()

    def execute(self, sql: str, params=()):
        return self.conn.execute(sql, params)

    def query(self, sql: str, params=()) -> list:
        return self.conn.execute(sql, params).fetchall()

    def one(self, sql: str, params=()):
        return self.conn.execute(sql, params).fetchone()

    @contextmanager
    def transaction(self):
        """Commit if the block succeeds, roll back if anything inside it fails."""
        try:
            yield self
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def init_schema(self) -> None:
        """Create the tables and fill the lookup tables. Safe to run more than once."""
        self.conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        with self.transaction():
            self.conn.executemany("INSERT OR IGNORE INTO roles(name) VALUES (?)",
                                  [(r,) for r in ROLES])
            self.conn.executemany("INSERT OR IGNORE INTO resource_types(name) VALUES (?)",
                                  [(t,) for t in RESOURCE_TYPES])
            self.conn.executemany("INSERT OR IGNORE INTO booking_reasons(name) VALUES (?)",
                                  [(r,) for r in REASONS])
            self.conn.executemany(
                "INSERT OR IGNORE INTO booking_statuses(name, holds_slot) VALUES (?, ?)",
                [(s, 1 if s == STATUS_CONFIRMED else 0) for s in STATUSES])

    def lookup_id(self, table: str, name: str) -> int:
        """Return the id for a name in a lookup table, for example a status name."""
        allowed = {"roles": "role_id", "resource_types": "type_id",
                   "booking_statuses": "status_id", "booking_reasons": "reason_id"}
        if table not in allowed:
            raise ValueError(f"Unknown lookup table {table}")
        row = self.one(f"SELECT {allowed[table]} FROM {table} WHERE name = ?", (name,))
        if row is None:
            raise KeyError(f"{name!r} not found in {table}")
        return row[0]

    def set_meta(self, key: str, value: str) -> None:
            with self.transaction():
                self.execute("INSERT OR REPLACE INTO app_meta(key, value) VALUES (?, ?)", (key, value))

    def get_meta(self, key: str, default=None):
        row = self.one("SELECT value FROM app_meta WHERE key = ?", (key,))
        return row[0] if row else default
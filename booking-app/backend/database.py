"""Opens the SQLite database, creates the tables and runs queries."""
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from .config import REASONS, RESOURCE_TYPES, ROLES, STATUS_CONFIRMED, STATUSES

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class Database:
    """Wraps one SQLite connection. Tests pass ':memory:' and the app passes a file path."""

    def __init__(self, path: str = ":memory:"):
        # timeout: a request that finds the database busy waits up to 10 seconds for its turn
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.conn.row_factory = sqlite3.Row          # rows can be read by column name
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._lock = threading.RLock()               # one thread at a time inside a transaction
        self._depth = 0                              # how many transaction blocks are open

    def close(self) -> None:
        self.conn.close()

    def execute(self, sql: str, params=()):
        return self.conn.execute(sql, params)

    def query(self, sql: str, params=()) -> list:
        return self.conn.execute(sql, params).fetchall()

    def one(self, sql: str, params=()):
        return self.conn.execute(sql, params).fetchone()

    @contextmanager
    def transaction(self, immediate: bool = False):
        """Commit if the block succeeds, roll back if anything inside it fails.

        Blocks can sit inside each other. Only the outermost one commits or rolls back, so a
        check and the save that follows it land together or not at all.

        immediate=True takes the database's write lock at the start (BEGIN IMMEDIATE). A second
        connection that asks for the same lock waits until the first has committed, so its clash
        check sees the booking that was just saved."""
        with self._lock:
            outermost = self._depth == 0
            if outermost and immediate and not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self
            except Exception:
                self._depth -= 1
                if outermost:
                    self.conn.rollback()
                raise
            self._depth -= 1
            if outermost:
                self.conn.commit()

    def init_schema(self) -> None:
        """Create the tables and fill the lookup tables. Safe to run more than once."""
        self.conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        self._add_missing_columns()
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

    # columns added after the first release. CREATE TABLE IF NOT EXISTS skips a table that already
    # exists, so an older database gets these added here instead of losing its bookings.
    NEW_COLUMNS = {"waitlist": [("notified_at", "TEXT"), ("offer_expires_at", "TEXT")]}

    def _add_missing_columns(self) -> None:
        self._rebuild_old_waitlist()
        for table, columns in self.NEW_COLUMNS.items():
            have = {row[1] for row in self.query(f"PRAGMA table_info({table})")}
            for name, kind in columns:
                if name not in have:
                    self.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
        self.conn.commit()

    def _rebuild_old_waitlist(self) -> None:
        """The first waitlist only allowed three states. SQLite cannot change a CHECK rule in place,
        so an older table is copied into the new one, keeping every row."""
        row = self.one("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'waitlist'")
        if row is None or "'offered'" in row[0]:
            return
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        start = schema.index("CREATE TABLE IF NOT EXISTS waitlist")
        create = schema[start:schema.index(");", start) + 2]
        old = [r[1] for r in self.query("PRAGMA table_info(waitlist)")]
        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = OFF")     # SQLite's own advice for rebuilding a table
        self.conn.execute("ALTER TABLE waitlist RENAME TO waitlist_old")
        self.conn.execute(create)
        new = {r[1] for r in self.query("PRAGMA table_info(waitlist)")}
        keep = ", ".join(c for c in old if c in new)
        self.conn.execute(f"INSERT INTO waitlist ({keep}) SELECT {keep} FROM waitlist_old")
        self.conn.execute("DROP TABLE waitlist_old")
        self.conn.commit()
        self.conn.executescript(schema)              # puts the index back and switches foreign keys on
        self.conn.commit()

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
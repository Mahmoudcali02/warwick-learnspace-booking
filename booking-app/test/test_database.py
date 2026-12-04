"""Tests for the database layer. Written before the code (TDD)."""
import sqlite3

import pytest

from backend.database import Database


@pytest.fixture
def db():
    """A fresh in-memory database for every test, so tests never affect each other."""
    database = Database(":memory:")
    database.init_schema()
    yield database
    database.close()


def test_all_tables_are_created(db):
    names = {row[0] for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
    expected = {"departments", "courses", "roles", "users", "resource_types",
                "resources", "resource_access", "booking_statuses", "booking_reasons", "bookings",
                "audit_log"}
    assert expected <= names


def test_resource_audience_must_be_known(db):
    library = db.execute("INSERT INTO departments(name) VALUES ('Library')").lastrowid
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO resources(name, type_id, department_id, location, capacity, audience) "
                   "VALUES ('Room', 1, ?, 'Here', 4, 'everyone')", (library,))


def test_lookup_tables_are_filled(db):
    statuses = [row[0] for row in db.query("SELECT name FROM booking_statuses ORDER BY status_id")]
    assert statuses == ["Confirmed", "Completed", "Cancelled", "No show"]


def test_only_confirmed_blocks_a_slot(db):
    blocking = [row[0] for row in db.query("SELECT name FROM booking_statuses WHERE holds_slot = 1")]
    assert blocking == ["Confirmed"]


def test_init_schema_can_run_twice(db):
    db.init_schema()
    assert [r[0] for r in db.query("SELECT name FROM roles ORDER BY role_id")] == ["student", "staff", "admin"]


def test_foreign_keys_are_enforced(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO courses(name, department_id) VALUES ('Ghost', 999)")


def test_booking_end_must_be_after_start(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO bookings(user_id, resource_id, status_id, reason_id, start_at, end_at, "
                   "created_at, updated_at) VALUES (1, 1, 1, 1, '2026-12-02 12:00', "
                   "'2026-12-02 10:00', 'x', 'x')")


def test_failed_transaction_rolls_back(db):
    with pytest.raises(RuntimeError):
        with db.transaction():
            db.execute("INSERT INTO departments(name) VALUES ('Temp')")
            raise RuntimeError("something went wrong")
    assert db.one("SELECT COUNT(*) FROM departments")[0] == 0

def test_older_waitlist_table_gets_the_new_column():
    """A database made before the good news notice existed is upgraded when the app starts."""
    db = Database(":memory:")
    db.conn.execute("CREATE TABLE waitlist (waitlist_id INTEGER PRIMARY KEY, user_id INTEGER, resource_id INTEGER, "
                    "reason_id INTEGER, start_at TEXT, end_at TEXT, joined_at TEXT, state TEXT, booking_id INTEGER)")
    db.init_schema()
    columns = [row[1] for row in db.query("PRAGMA table_info(waitlist)")]
    assert "notified_at" in columns
    db.init_schema()                                   # safe to run again
    db.close()


def test_first_waitlist_table_is_rebuilt_for_offers_and_keeps_its_rows():
    """The first waitlist only allowed waiting, booked and left. Offers need more states."""
    db = Database(":memory:")
    db.conn.execute("PRAGMA foreign_keys = OFF")      # the old row points at people this test does not add
    db.conn.execute("CREATE TABLE waitlist (waitlist_id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, "
                    "resource_id INTEGER NOT NULL, reason_id INTEGER NOT NULL, start_at TEXT NOT NULL, "
                    "end_at TEXT NOT NULL, joined_at TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'waiting' "
                    "CHECK (state IN ('waiting', 'booked', 'left')), booking_id INTEGER, notified_at TEXT)")
    db.conn.execute("INSERT INTO waitlist VALUES (7, 1, 1, 1, '2026-12-09 10:00', '2026-12-09 11:00', "
                    "'2026-12-04 09:00', 'waiting', NULL, NULL)")
    db.init_schema()
    assert db.one("SELECT waitlist_id, state FROM waitlist")[:] == (7, "waiting")
    db.execute("UPDATE waitlist SET state = 'offered', offer_expires_at = '2026-12-04 09:30'")
    assert db.one("SELECT state FROM waitlist")[0] == "offered"
    db.close()

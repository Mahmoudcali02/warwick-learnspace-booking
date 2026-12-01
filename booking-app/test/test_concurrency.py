"""Two people booking the same room at the same moment.

Each web request opens its own connection to the same database file, so these tests do the same:
two connections to one file in a temporary folder, one per thread.
"""
import threading

import pytest

from backend.database import Database
from backend.repositories import (AuditRepository, BookingRepository, ReferenceRepository,
                                  ResourceRepository, UserRepository)
from backend.services import BookingError, BookingService

from .conftest import HASH, NOW, at
from backend.models import Booking


def build_file_world(path):
    """Create the tables, one room and two students in a database file."""
    db = Database(str(path))
    db.init_schema()
    refs, users, resources = ReferenceRepository(db), UserRepository(db), ResourceRepository(db)
    library = refs.add_department("Library")
    wmg = refs.add_department("WMG")
    course = refs.add_course("MSc Applied AI", wmg, 100)
    ids = {
        "a": users.add("u2100001", "Student One", "s1@example.ac.uk", "student",
                       password_hash=HASH, course_id=course),
        "b": users.add("u2100002", "Student Two", "s2@example.ac.uk", "student",
                       password_hash=HASH, course_id=course),
        "room": resources.add("Study Room 2.04", "Study room", library, "Library", 6),
    }
    db.close()
    return ids


class PausingBookings(BookingRepository):
    """Stops for a moment straight after the clash check, the gap where a second request
    could slip in. Both threads wait for each other here, so without a lock both pass the check."""

    def __init__(self, db, checked: threading.Barrier):
        super().__init__(db)
        self.checked = checked

    def holding_overlaps(self, *args, **kwargs):
        found = super().holding_overlaps(*args, **kwargs)
        try:
            self.checked.wait(timeout=1)
        except threading.BrokenBarrierError:
            pass                  # the other request is waiting for the lock, which is the point
        return found


def service_for(path, checked):
    db = Database(str(path))
    return BookingService(PausingBookings(db, checked), ResourceRepository(db), UserRepository(db),
                          AuditRepository(db), clock=lambda: NOW), db


def test_two_people_booking_the_same_slot_at_once_only_one_succeeds(tmp_path):
    path = tmp_path / "race.db"
    ids = build_file_world(path)
    checked = threading.Barrier(2)
    results = {}

    def book(who):
        service, db = service_for(path, checked)
        try:
            user = service.users.get(ids[who])
            booking = Booking(None, ids[who], ids["room"], "Confirmed", "Individual study",
                              at("10:00"), at("11:00"))
            service.create(user, booking)
            results[who] = "booked"
        except BookingError as err:
            results[who] = err.messages
        finally:
            db.close()

    threads = [threading.Thread(target=book, args=(who,)) for who in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    assert sorted(r == "booked" for r in results.values()) == [False, True]
    refused = next(r for r in results.values() if r != "booked")
    assert any(m.startswith("Booking clash: Study Room 2.04") for m in refused)

    db = Database(str(path))
    held = BookingRepository(db).holding_overlaps(ids["room"], at("10:00"), at("11:00"))
    db.close()
    assert len(held) == 1


def test_nested_transactions_commit_once_and_roll_back_together(tmp_path):
    db = Database(str(tmp_path / "nested.db"))
    db.init_schema()
    with pytest.raises(RuntimeError):
        with db.transaction(immediate=True):
            with db.transaction():
                db.execute("INSERT INTO app_meta(key, value) VALUES ('inner', '1')")
            raise RuntimeError("the outer step failed after the inner one finished")
    assert db.get_meta("inner") is None
    db.close()

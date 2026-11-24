"""Shared test setup. Every test gets a fresh in-memory database."""
from datetime import datetime

import pytest
from werkzeug.security import generate_password_hash

from backend.database import Database
from backend.models import Booking
from backend.repositories import (AuditRepository, BookingRepository, ReferenceRepository,
                                  ResourceRepository, UserRepository)
from backend.services import BookingService

NOW = datetime(2026, 11, 23, 9, 0)       # a fixed Monday morning, so tests never depend on today
DAY = "2026-11-25"                       # the Wednesday of that week
HASH = generate_password_hash("pw")      # hashed once so tests stay fast


def at(clock: str, day: str = DAY) -> datetime:
    """at("10:00") gives 10:00 on the test day."""
    return datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M")


@pytest.fixture
def db():
    database = Database(":memory:")
    database.init_schema()
    yield database
    database.close()


@pytest.fixture
def world(db):
    refs, users, resources = ReferenceRepository(db), UserRepository(db), ResourceRepository(db)
    library = refs.add_department("Library")
    wmg = refs.add_department("WMG")
    ai = refs.add_course("MSc Applied AI", wmg, 100)
    cs = refs.add_course("BSc Computer Science", wmg, 100)
    ids = {
        "student": users.add("u2100001", "Student One", "s1@example.ac.uk", "student",
                             password_hash=HASH, course_id=ai),
        "student2": users.add("u2100002", "Student Two", "s2@example.ac.uk", "student",
                              password_hash=HASH, course_id=cs),
        "staff": users.add("staff01", "Staff One", "st@example.ac.uk", "staff", password_hash=HASH),
        "room": resources.add("Study Room 2.04", "Study room", library, "Library", 6),
        "room2": resources.add("Study Room 2.06", "Study room", library, "Library", 4),
        "laptops": resources.add("Laptop loan", "Equipment", library, "Help desk", 1, units=2),
    }
    return {"db": db, "ids": ids, "users": users}


def make(world, who="student", what="room", start="10:00", end="12:00", day=DAY,
         reason="Individual study", status="Confirmed") -> Booking:
    """Build a Booking object quickly for a test."""
    return Booking(None, world["ids"][who], world["ids"][what], status, reason,
                   at(start, day), at(end, day))


@pytest.fixture
def world(db):
    refs, users, resources = ReferenceRepository(db), UserRepository(db), ResourceRepository(db)
    library = refs.add_department("Library")
    wmg = refs.add_department("WMG")
    ai = refs.add_course("MSc Applied AI", wmg, 100)
    cs = refs.add_course("BSc Computer Science", wmg, 100)
    ids = {
        "student": users.add("u2100001", "Student One", "s1@example.ac.uk", "student",
                             password_hash=HASH, course_id=ai),
        "student2": users.add("u2100002", "Student Two", "s2@example.ac.uk", "student",
                              password_hash=HASH, course_id=cs),
        "staff": users.add("staff01", "Staff One", "st@example.ac.uk", "staff", password_hash=HASH),
        "manager": users.add("manager01", "Manager One", "m@example.ac.uk", "manager", password_hash=HASH),
        "admin": users.add("admin01", "Admin One", "a@example.ac.uk", "admin", password_hash=HASH),
        "room": resources.add("Study Room 2.04", "Study room", library, "Library", 6),
        "room2": resources.add("Study Room 2.06", "Study room", library, "Library", 4),
        "laptops": resources.add("Laptop loan", "Equipment", library, "Help desk", 1, units=2),
    }
    service = BookingService(BookingRepository(db), resources, users, AuditRepository(db),
                             clock=lambda: NOW)        # fixed clock, so tests never depend on today
    return {"db": db, "ids": ids, "users": users, "service": service,
            "get": lambda key: users.get(ids[key])}
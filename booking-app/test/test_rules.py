"""Pure rule functions. Written before the code (TDD)."""
from datetime import datetime

import pytest

from backend.config import Rules
from backend.models import Booking
from backend.services import check_times, check_window, is_clash, week_bounds

from .conftest import NOW, at

RULES = Rules()


@pytest.mark.parametrize("start,end,kind,expected", [
    ("10:00", "12:00", "Study room", []),
    ("10:00", "10:30", "Study room", ["A booking must last at least 1 hour."]),
    ("10:00", "13:00", "Study room", ["A booking for this resource can last at most 2 hours."]),
    ("10:00", "14:00", "Equipment", []),                    # laptops can be borrowed for longer
    ("10:00", "12:00", "Computer lab", ["A booking for this resource can last at most 1.5 hours."]),
    ("08:00", "09:00", "Support session", ["Bookings for this resource must be between 09:00 and 17:00."]),
    ("10:15", "11:00", "Study room", ["Times must be on the 30 minute mark.",
                                      "A booking must last at least 1 hour."]),
    ("12:00", "10:00", "Study room", ["The end time must be after the start time."]),
    ("12:00", "12:00", "Study room", ["The end time must be after the start time."]),
])
def test_check_times(start, end, kind, expected):
    assert check_times(at(start), at(end), RULES, kind) == expected


def test_study_rooms_are_open_all_night_in_term_time():
    assert check_times(at("22:00"), at("00:00", "2026-11-26"), RULES, "Study room", in_term=True) == []


def test_opening_hours_are_shorter_outside_term():
    assert check_times(at("17:00"), at("19:00"), RULES, "Study room", in_term=False) == \
        ["Bookings for this resource must be between 08:00 and 18:00."]


def test_booking_must_be_on_one_day():
    errors = check_times(at("17:00"), at("09:00", "2026-11-26"), RULES)
    assert "A booking must start and end on the same day." in errors


def test_past_booking_is_refused():
    assert check_window(datetime(2026, 11, 20, 10), NOW, "student", RULES) == \
        ["Bookings cannot be made in the past."]


def test_one_month_ahead_for_everyone_except_admin():
    far = datetime(2027, 1, 20, 10)
    for role in ("student", "staff"):
        assert check_window(far, NOW, role, RULES) == ["Bookings can be made up to 30 days ahead."]
    assert check_window(far, NOW, "admin", RULES) == []


@pytest.mark.parametrize("taken,units,clash", [(0, 1, False), (1, 1, True), (1, 2, False), (2, 2, True)])
def test_is_clash_respects_units(taken, units, clash):
    assert is_clash(["booking"] * taken, units) is clash


@pytest.mark.parametrize("a,b,overlap", [
    (("10:00", "12:00"), ("11:00", "13:00"), True),    # partial overlap
    (("10:00", "12:00"), ("10:30", "11:00"), True),    # inside
    (("10:00", "12:00"), ("09:00", "13:00"), True),    # covers it
    (("10:00", "12:00"), ("12:00", "13:00"), False),   # touching end
    (("10:00", "12:00"), ("08:00", "10:00"), False),   # touching start
])
def test_overlap_rule(a, b, overlap):
    booking = Booking(None, 1, 1, "Confirmed", "Other", at(a[0]), at(a[1]))
    assert booking.overlaps(at(b[0]), at(b[1])) is overlap


def test_week_starts_on_monday():
    start, end = week_bounds(at("15:00"))      # a Wednesday
    assert start == datetime(2026, 11, 23, 0, 0) and end == datetime(2026, 11, 30, 0, 0)


def test_booking_hours():
    assert Booking(None, 1, 1, "Confirmed", "Other", at("10:00"), at("11:30")).hours == 1.5
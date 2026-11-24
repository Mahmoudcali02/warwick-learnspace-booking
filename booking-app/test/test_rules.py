"""Pure rule functions. Written before the code (TDD)."""
from datetime import datetime

import pytest

from backend.config import Rules
from backend.models import Booking
from backend.services import check_times, check_window, is_clash, week_bounds

from .conftest import NOW, at

RULES = Rules()


@pytest.mark.parametrize("start,end,expected", [
    ("10:00", "12:00", []),
    ("08:00", "18:00", ["A single booking can last at most 4 hours."]),
    ("07:30", "09:00", ["Bookings must be between 08:00 and 18:00."]),
    ("17:00", "18:30", ["Bookings must be between 08:00 and 18:00."]),
    ("10:15", "11:00", ["Times must be on the 30 minute mark."]),
    ("12:00", "10:00", ["The end time must be after the start time."]),
    ("12:00", "12:00", ["The end time must be after the start time."]),
])
def test_check_times(start, end, expected):
    assert check_times(at(start), at(end), RULES) == expected


def test_booking_must_be_on_one_day():
    errors = check_times(at("17:00"), at("09:00", "2026-11-26"), RULES)
    assert "A booking must start and end on the same day." in errors


def test_past_booking_is_refused():
    assert check_window(datetime(2026, 11, 20, 10), NOW, "student", RULES) == \
        ["Bookings cannot be made in the past."]


def test_students_limited_to_28_days_ahead_but_staff_are_not():
    far = datetime(2027, 1, 20, 10)
    assert check_window(far, NOW, "student", RULES) == ["Students can book up to 28 days ahead."]
    assert check_window(far, NOW, "staff", RULES) == []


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
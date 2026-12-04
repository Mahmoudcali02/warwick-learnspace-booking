"""Profile: each person sees their own details, their booking record and the data held about them."""
from datetime import date

from .conftest import at, make


def book(world, who="student", **kw):
    return world["service"].create(world["get"](who), make(world, who=who, **kw))


def test_summary_counts_only_this_persons_bookings(world):
    first = book(world, start="10:00", end="11:00")
    book(world, what="room2", start="13:00", end="15:00")
    book(world, who="student2", start="13:00", end="14:00")
    world["service"].cancel(world["get"]("student"), first)
    summary = world["service"].profile_summary(world["get"]("student"))
    assert summary["total"] == 2 and summary["counts"]["Cancelled"] == 1 and summary["counts"]["Confirmed"] == 1
    assert summary["upcoming_hours"] == 2 and summary["attendance"] is None


def test_removal_date_is_one_year_after_graduation(world):
    world["users"].set_graduated(world["ids"]["student"], date(2027, 7, 15))
    summary = world["service"].profile_summary(world["get"]("student"))
    assert summary["graduated_on"] == date(2027, 7, 15) and summary["removal_on"] == date(2028, 7, 14)


def test_no_graduation_date_means_no_removal_date(world):
    summary = world["service"].profile_summary(world["get"]("student"))
    assert summary["graduated_on"] is None and summary["removal_on"] is None

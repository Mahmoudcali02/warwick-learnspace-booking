"""Study summary, streaks and the friends board.

Hours only count from bookings the person checked in to (by QR code or card tap), so booking a room
and not turning up never adds hours. Friends see each other only after both have added each other."""
from datetime import datetime, timedelta

import pytest

from backend.services import InvalidInput

from .conftest import NOW, make


def studied(world, who, day, start, end, what="room", check_in=True):
    """Book a slot from a week before, check in at the start (or not), then let it finish."""
    service = world["service"]
    when = lambda clock: datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M")
    service.clock = lambda: when(start) - timedelta(days=7)
    booking_id = service.create(world["get"](who), make(world, who=who, what=what, start=start, end=end, day=day))
    if check_in:
        service.clock = lambda: when(start)
        service.check_in(world["get"](who), booking_id)
    service.clock = lambda: when(end)
    service.close_past_bookings()
    service.clock = lambda: NOW
    return booking_id


def summary(world, who="student"):
    return world["service"].study_summary(world["get"](who))


def test_only_checked_in_hours_count(world):
    studied(world, "student", "2026-11-17", "10:00", "12:00")
    studied(world, "student", "2026-11-18", "10:00", "11:00", check_in=False)       # a no show
    assert summary(world)["hours_month"] == 2


def test_the_summary_says_when_you_usually_study(world):
    studied(world, "student", "2026-11-17", "09:00", "11:00")                       # Tuesday morning
    studied(world, "student", "2026-11-10", "10:00", "12:00", what="room2")         # Tuesday morning
    studied(world, "student", "2026-11-19", "14:00", "15:00")                       # Thursday afternoon
    s = summary(world)
    assert s["hours_month"] == 5 and s["sessions_month"] == 3
    assert s["usually"] == "Tuesday mornings" and s["favourite_room"] == "Study Room 2.04"


def test_a_streak_counts_weeks_in_a_row(world):
    studied(world, "student", "2026-11-03", "10:00", "11:00")
    studied(world, "student", "2026-11-10", "10:00", "11:00")
    studied(world, "student", "2026-11-17", "10:00", "11:00")
    s = summary(world)
    assert s["streak_weeks"] == 3 and s["best_streak"] == 3            # this week is not over yet


def test_a_missed_week_ends_the_streak(world):
    studied(world, "student", "2026-11-03", "10:00", "11:00")
    studied(world, "student", "2026-11-17", "10:00", "11:00")
    s = summary(world)
    assert s["streak_weeks"] == 1 and s["best_streak"] == 1


def test_no_study_yet(world):
    s = summary(world)
    assert s["hours_month"] == 0 and s["streak_weeks"] == 0 and s["usually"] is None


# friends board
def board(world, who="student"):
    return [(row["name"], row["hours_month"]) for row in world["service"].friends_board(world["get"](who))["board"]]


def test_a_friend_shows_only_once_both_have_added_each_other(world):
    studied(world, "student2", "2026-11-17", "10:00", "12:00", what="room2")
    studied(world, "student2", "2026-11-18", "10:00", "11:00", what="room2")
    service = world["service"]
    service.add_friend(world["get"]("student"), "u2100002")
    assert board(world) == [("Student One", 0)]
    assert service.friends_board(world["get"]("student"))["waiting"] == ["u2100002"]
    service.add_friend(world["get"]("student2"), "u2100001")
    assert board(world) == [("Student Two", 3), ("Student One", 0)]                    # most hours first


def test_adding_an_unknown_id_does_not_reveal_who_exists(world):
    message = world["service"].add_friend(world["get"]("student"), "u9999999")
    assert message == world["service"].add_friend(world["get"]("student"), "u2100002")


def test_you_cannot_add_yourself(world):
    with pytest.raises(InvalidInput):
        world["service"].add_friend(world["get"]("student"), "u2100001")


def test_removing_a_friend_hides_you_both(world):
    service = world["service"]
    service.add_friend(world["get"]("student"), "u2100002")
    service.add_friend(world["get"]("student2"), "u2100001")
    service.remove_friend(world["get"]("student"), "u2100002")
    assert board(world) == [("Student One", 0)] and board(world, "student2") == [("Student Two", 0)]


def test_booked_hours_this_month_are_shown_beside_studied_hours(world):
    """Upcoming and missed bookings are booked hours. Only checked in ones are studied hours."""
    studied(world, "student", "2026-11-17", "10:00", "12:00")                       # studied 2
    studied(world, "student", "2026-11-18", "10:00", "11:00", check_in=False)       # missed 1
    world["service"].create(world["get"]("student"), make(world, day="2026-11-27", start="14:00", end="16:00"))
    s = summary(world)
    assert s["hours_month"] == 2 and s["booked_hours_month"] == 5


# friend requests: the other student sees them and decides
def requests(world, who):
    return [(r["university_id"], r["name"]) for r in world["service"].friend_requests(world["get"](who))]


def test_the_other_student_sees_the_request(world):
    world["service"].add_friend(world["get"]("student"), "u2100002")
    assert requests(world, "student2") == [("u2100001", "Student One")]
    assert requests(world, "student") == []


def test_accepting_puts_you_both_on_each_others_board(world):
    world["service"].add_friend(world["get"]("student"), "u2100002")
    world["service"].accept_friend(world["get"]("student2"), "u2100001")
    assert board(world) == [("Student One", 0), ("Student Two", 0)] and requests(world, "student2") == []


def test_declining_hides_the_request_quietly(world):
    world["service"].add_friend(world["get"]("student"), "u2100002")
    world["service"].decline_friend(world["get"]("student2"), "u2100001")
    assert requests(world, "student2") == []
    assert world["service"].friends_board(world["get"]("student"))["waiting"] == ["u2100002"]   # not told
    assert board(world) == [("Student One", 0)]


def test_only_real_requests_can_be_accepted(world):
    world["service"].accept_friend(world["get"]("student2"), "u2100001")              # nobody asked
    assert board(world, "student2") == [("Student Two", 0)]

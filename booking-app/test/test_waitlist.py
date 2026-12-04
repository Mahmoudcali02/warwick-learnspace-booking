"""Waitlist: when a slot is taken, a student can wait for it. If the booking is cancelled or moved,
the slot goes to the first person waiting, as long as every booking rule still allows it."""
from datetime import timedelta

import pytest

from backend.services import BookingError, PermissionDenied

from .conftest import NOW, at, make


def book(world, who="student", **kw):
    return world["service"].create(world["get"](who), make(world, who=who, **kw))


def wait(world, who="student2", what="room", start="10:00", end="11:00", reason="Individual study"):
    return world["service"].join_waitlist(world["get"](who), world["ids"][what], at(start), at(end), reason)


def waiting(world, who):
    return world["service"].my_waitlist(world["get"](who))


# joining
def test_student_joins_the_waitlist_when_the_slot_is_taken(world):
    book(world, start="10:00", end="11:00")
    entry_id = wait(world)
    entries = waiting(world, "student2")
    assert [e["waitlist_id"] for e in entries] == [entry_id]
    assert entries[0]["resource_name"] == "Study Room 2.04" and entries[0]["position"] == 1


def test_a_free_slot_cannot_be_waited_for(world):
    with pytest.raises(BookingError) as err:
        wait(world)
    assert "This time is free, so you can book it straight away." in err.value.messages


def test_other_rules_still_apply_to_the_waitlist(world):
    book(world, who="staff", what="lecture", start="10:00", end="11:00")
    with pytest.raises(BookingError) as err:
        wait(world, what="lecture")
    assert err.value.messages == ["This resource is for staff only."]


def test_the_same_slot_cannot_be_waited_for_twice(world):
    book(world, start="10:00", end="11:00")
    wait(world)
    with pytest.raises(BookingError) as err:
        wait(world)
    assert "You are already on the waitlist for this time." in err.value.messages


def test_the_person_holding_the_booking_cannot_wait_for_it(world):
    book(world, start="10:00", end="11:00")
    with pytest.raises(BookingError) as err:
        wait(world, who="student")
    assert "This person already has another booking at that time." in err.value.messages


def test_queue_position_follows_the_order_people_joined(world):
    book(world, start="10:00", end="11:00")
    wait(world, who="student2")
    wait(world, who="admin")
    assert waiting(world, "admin")[0]["position"] == 2


# handing the slot over
def test_cancelling_gives_the_slot_to_the_first_person_waiting(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    world["service"].cancel(world["get"]("student"), first)
    mine = world["service"].list_for(world["get"]("student2"))
    assert len(mine) == 1
    given = mine[0]
    assert (given.status, given.resource_name, given.start_at, given.end_at) == \
           ("Confirmed", "Study Room 2.04", at("10:00"), at("11:00"))
    assert given.notes == "Given to you from the waitlist."
    assert waiting(world, "student2") == []


def test_only_the_first_in_line_gets_it_and_the_next_stays_waiting(world):
    first = book(world, start="10:00", end="11:00")
    wait(world, who="student2")
    wait(world, who="admin")
    world["service"].cancel(world["get"]("student"), first)
    assert len(world["service"].list_for(world["get"]("student2"))) == 1
    assert waiting(world, "admin")[0]["position"] == 1


def test_someone_who_is_now_busy_is_skipped(world):
    first = book(world, start="10:00", end="11:00")
    wait(world, who="student2")
    wait(world, who="admin")
    book(world, who="student2", what="room2", start="10:00", end="11:00")   # student2 booked elsewhere
    world["service"].cancel(world["get"]("student"), first)
    admin_bookings = [b for b in world["service"].list_for(world["get"]("admin"))
                      if b.user_id == world["ids"]["admin"]]
    assert [b.resource_name for b in admin_bookings] == ["Study Room 2.04"]
    assert waiting(world, "student2")[0]["position"] == 1


def test_moving_a_booking_frees_its_old_slot_for_the_waitlist(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    world["service"].update(world["get"]("student"), first, {"start_at": at("14:00"), "end_at": at("15:00")})
    assert [b.start_at for b in world["service"].list_for(world["get"]("student2"))] == [at("10:00")]


def test_the_handover_is_recorded_in_the_audit_log(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    world["service"].cancel(world["get"]("student"), first)
    given = world["service"].list_for(world["get"]("student2"))[0]
    log = world["service"].audit.for_booking(given.booking_id)
    assert log[0]["action"] == "create" and log[0]["actor"] == "System"


# leaving and expiry
def test_student_leaves_the_waitlist(world):
    book(world, start="10:00", end="11:00")
    entry_id = wait(world)
    world["service"].leave_waitlist(world["get"]("student2"), entry_id)
    assert waiting(world, "student2") == []


def test_nobody_can_remove_someone_else_from_the_waitlist(world):
    book(world, start="10:00", end="11:00")
    entry_id = wait(world)
    with pytest.raises(PermissionDenied):
        world["service"].leave_waitlist(world["get"]("student3"), entry_id)


def test_waits_for_times_that_have_passed_are_not_shown(world):
    book(world, start="10:00", end="11:00")
    wait(world)
    world["service"].clock = lambda: at("10:30")
    assert waiting(world, "student2") == []


# telling the new holder
def test_the_new_holder_is_told_once(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    world["service"].cancel(world["get"]("student"), first)
    news = world["service"].collect_good_news(world["get"]("student2"))
    assert [(n["resource_name"], n["start_at"]) for n in news] == [("Study Room 2.04", at("10:00"))]
    assert world["service"].collect_good_news(world["get"]("student2")) == []


def test_nobody_else_is_told(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    world["service"].cancel(world["get"]("student"), first)
    assert world["service"].collect_good_news(world["get"]("student")) == []

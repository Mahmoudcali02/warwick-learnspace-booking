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


# offering the freed slot
def offers(world, who):
    return world["service"].my_offers(world["get"](who))


def cancel_first(world, first, who="student"):
    world["service"].cancel(world["get"](who), first)


def test_cancelling_offers_the_slot_to_the_first_person_waiting(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    cancel_first(world, first)
    assert world["service"].list_for(world["get"]("student2")) == []          # not booked without asking
    offer = offers(world, "student2")[0]
    assert (offer["resource_name"], offer["start_at"]) == ("Study Room 2.04", at("10:00"))
    assert offer["offer_expires_at"] == NOW + timedelta(minutes=30)


def test_the_offer_is_never_longer_than_the_time_left_before_the_start(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    world["service"].clock = lambda: at("09:50")
    cancel_first(world, first)
    assert offers(world, "student2")[0]["offer_expires_at"] == at("10:00")


def test_the_slot_is_held_while_the_offer_is_open(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    cancel_first(world, first)
    with pytest.raises(BookingError) as err:
        book(world, who="student3", start="10:00", end="11:00")
    assert any("offered to someone on the waitlist" in m for m in err.value.messages)


def test_accepting_the_offer_books_it(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    cancel_first(world, first)
    booking = world["service"].accept_offer(world["get"]("student2"), offers(world, "student2")[0]["waitlist_id"])
    assert (booking.status, booking.start_at, booking.notes) == ("Confirmed", at("10:00"), "Given to you from the waitlist.")
    assert offers(world, "student2") == [] and waiting(world, "student2") == []
    log = world["service"].audit.for_booking(booking.booking_id)
    assert log[0]["action"] == "create" and log[0]["details"] == "accepted from the waitlist"


def test_declining_passes_the_offer_to_the_next_person(world):
    first = book(world, start="10:00", end="11:00")
    wait(world, who="student2")
    wait(world, who="admin")
    cancel_first(world, first)
    assert offers(world, "admin") == []                                      # only one offer at a time
    world["service"].decline_offer(world["get"]("student2"), offers(world, "student2")[0]["waitlist_id"])
    assert offers(world, "student2") == [] and len(offers(world, "admin")) == 1


def test_an_unanswered_offer_ends_and_moves_on(world):
    first = book(world, start="10:00", end="11:00")
    wait(world, who="student2")
    wait(world, who="admin")
    cancel_first(world, first)
    world["service"].clock = lambda: NOW + timedelta(minutes=31)
    world["service"].end_old_offers()
    assert offers(world, "student2") == [] and waiting(world, "student2") == []
    assert len(offers(world, "admin")) == 1


def test_an_ended_offer_cannot_be_accepted(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    cancel_first(world, first)
    entry_id = offers(world, "student2")[0]["waitlist_id"]
    world["service"].clock = lambda: NOW + timedelta(minutes=31)
    with pytest.raises(BookingError) as err:
        world["service"].accept_offer(world["get"]("student2"), entry_id)
    assert err.value.messages == ["This offer has ended."]


def test_only_the_person_offered_can_answer(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    cancel_first(world, first)
    entry_id = offers(world, "student2")[0]["waitlist_id"]
    with pytest.raises(PermissionDenied):
        world["service"].accept_offer(world["get"]("student3"), entry_id)


def test_the_offer_is_emailed(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    cancel_first(world, first)
    entry_id = offers(world, "student2")[0]["waitlist_id"]
    email = world["service"].outbox.recent()[0]
    assert email["to_address"] == "s2@example.ac.uk"
    assert "Study Room 2.04" in email["subject"]
    assert f"/waitlist/{entry_id}/offer" in email["body"] and "09:30" in email["body"]


def test_someone_who_is_now_busy_is_skipped(world):
    first = book(world, start="10:00", end="11:00")
    wait(world, who="student2")
    wait(world, who="admin")
    book(world, who="student2", what="room2", start="10:00", end="11:00")   # student2 booked elsewhere
    cancel_first(world, first)
    assert offers(world, "student2") == [] and len(offers(world, "admin")) == 1
    assert waiting(world, "student2")[0]["position"] == 1


def test_moving_a_booking_frees_its_old_slot_for_the_waitlist(world):
    first = book(world, start="10:00", end="11:00")
    wait(world)
    world["service"].update(world["get"]("student"), first, {"start_at": at("14:00"), "end_at": at("15:00")})
    assert offers(world, "student2")[0]["start_at"] == at("10:00")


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

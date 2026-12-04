"""QR check in and the live Free now list.

Each room has a QR code on the door. Scanning it checks the person in to their booking for that room.
A booking nobody checks in to within the grace period becomes a no show, and the room goes straight
back on the Free now list for anyone to book."""
import pytest

from backend.services import BookingError

from .conftest import at, make


def book(world, who="student", **kw):
    return world["service"].create(world["get"](who), make(world, who=who, **kw))


def scan(world, what="room", who="student"):
    return world["service"].check_in_by_room(world["get"](who), world["ids"][what])


def set_clock(world, clock):
    world["service"].clock = lambda: at(clock)


# scanning the room's QR code
def test_scanning_the_room_code_checks_you_in(world):
    booking_id = book(world, start="10:00", end="12:00")
    set_clock(world, "09:50")
    booking = scan(world)
    assert booking.booking_id == booking_id and booking.checked_in_at == at("09:50")


def test_scanning_too_early_says_when_check_in_opens(world):
    book(world, start="10:00", end="12:00")
    set_clock(world, "09:00")
    with pytest.raises(BookingError) as err:
        scan(world)
    assert err.value.messages == ["Check in for your 10:00 booking opens at 09:45."]


def test_scanning_without_a_booking_says_so(world):
    set_clock(world, "09:50")
    with pytest.raises(BookingError) as err:
        scan(world)
    assert err.value.messages == ["You have no booking for Study Room 2.04 at the moment."]


def test_scanning_a_different_room_does_not_check_you_in(world):
    book(world, start="10:00", end="12:00")
    set_clock(world, "09:50")
    with pytest.raises(BookingError):
        scan(world, what="room2")


def test_scanning_twice_says_you_are_already_in(world):
    book(world, start="10:00", end="12:00")
    set_clock(world, "09:50")
    scan(world)
    with pytest.raises(BookingError) as err:
        scan(world)
    assert err.value.messages == ["Already checked in at 09:50."]


# free now
def free(world, who="student"):
    return {f["resource"].name: f for f in world["service"].free_now(world["get"](who))}


def test_free_now_shows_how_long_each_room_is_free(world):
    book(world, start="10:00", end="12:00")
    set_clock(world, "09:10")
    rooms = free(world)
    assert rooms["Study Room 2.04"]["free_until"] == at("10:00")
    assert rooms["Study Room 2.06"]["free_until"] == at("00:00", "2026-11-26")      # free for the rest of the day
    assert rooms["Study Room 2.04"]["book_start"] == at("09:30")


def test_a_room_in_use_is_not_free(world):
    book(world, start="10:00", end="12:00")
    set_clock(world, "09:50")
    scan(world)
    set_clock(world, "10:30")
    world["service"].close_past_bookings()
    assert "Study Room 2.04" not in free(world)


def test_a_no_show_puts_the_room_back_on_the_list(world):
    book(world, start="10:00", end="12:00")
    set_clock(world, "10:20")                         # nobody scanned by 10:15
    world["service"].close_past_bookings()
    room = free(world)["Study Room 2.04"]
    assert room["released"] is True and room["book_start"] == at("10:30")


def test_free_now_only_lists_what_this_person_may_book(world):
    set_clock(world, "09:10")
    assert "Lecture Theatre L1" not in free(world)              # staff only
    assert "Lecture Theatre L1" in free(world, who="staff")

"""Service layer: clash detection, booking limit, permissions and the audit trail."""
from datetime import date

import pytest

from backend.repositories import AuditRepository
from backend.services import BookingError, PermissionDenied

from .conftest import at, make


def create(world, actor="student", **kw):
    """The person called actor creates a booking."""
    return world["service"].create(world["get"](actor), make(world, **kw))


# create and clash detection
def test_student_creates_own_booking(world):
    new_id = create(world)
    assert world["service"].bookings.get(new_id).status == "Confirmed"


def test_clash_on_same_resource_is_refused(world):
    create(world, start="10:00", end="11:00")
    with pytest.raises(BookingError) as err:
        create(world, who="student2", actor="student2", start="10:30", end="12:00")
    assert "Booking clash: Study Room 2.04 is already booked from 10:00 to 11:00." in err.value.messages


def test_back_to_back_bookings_are_allowed(world):
    create(world, start="10:00", end="11:00")
    assert create(world, who="student2", actor="student2", start="11:00", end="12:00")


def test_cancelled_booking_frees_the_slot(world):
    first = create(world)
    world["service"].cancel(world["get"]("student"), first)
    assert create(world, who="student2", actor="student2")


def test_shared_equipment_clashes_only_when_all_units_taken(world):
    create(world, what="laptops")
    create(world, who="student2", actor="student2", what="laptops")
    with pytest.raises(BookingError):
        create(world, actor="staff", who="staff", what="laptops")


def test_same_person_cannot_hold_two_bookings_at_once(world):
    create(world, what="room")
    with pytest.raises(BookingError) as err:
        create(world, what="room2", start="11:00", end="13:00")
    assert "This person already has another booking at that time." in err.value.messages


def test_booking_limit_is_two_upcoming_per_resource(world):
    create(world, start="10:00", end="11:00")
    create(world, start="13:00", end="14:00")
    with pytest.raises(BookingError) as err:
        create(world, start="15:00", end="16:00")
    assert any("Booking limit" in m for m in err.value.messages)
    assert create(world, what="room2", start="15:00", end="16:00")     # another resource is fine


def test_cancelled_bookings_do_not_count_towards_the_limit(world):
    first = create(world, start="10:00", end="11:00")
    create(world, start="13:00", end="14:00")
    world["service"].cancel(world["get"]("student"), first)
    assert create(world, start="15:00", end="16:00")


def test_moving_a_booking_does_not_count_itself(world):
    create(world, start="10:00", end="11:00")
    second = create(world, start="13:00", end="14:00")
    moved = world["service"].update(world["get"]("student"), second,
                                    {"start_at": at("14:00"), "end_at": at("15:00")})
    assert moved.start_at == at("14:00")


def test_admin_is_not_limited(world):
    for day in ("2026-11-25", "2026-11-26", "2026-11-27"):
        assert create(world, actor="admin", who="admin", day=day)


def test_all_errors_are_reported_together(world):
    create(world, start="10:00", end="11:00")
    with pytest.raises(BookingError) as err:
        create(world, start="10:00", end="11:00")
    assert len(err.value.messages) == 2      # resource clash and personal clash


# opening hours depend on term dates
def test_study_rooms_open_late_in_term_time(world):
    world["service"].term = (date(2026, 9, 28), date(2026, 12, 11))
    assert create(world, start="20:00", end="22:00")


def test_shorter_hours_outside_term(world):
    world["service"].term = (date(2026, 9, 28), date(2026, 11, 20))     # term ended last week
    with pytest.raises(BookingError) as err:
        create(world, start="17:00", end="19:00")
    assert "Bookings for this resource must be between 08:00 and 18:00." in err.value.messages


# search
def test_find_available_hides_booked_rooms(world):
    create(world)
    free = [r.name for r, _ in world["service"].find_available(at("10:00"), at("12:00"), "Study room")]
    assert free == ["Study Room 2.06"]


# permissions
def test_student_cannot_book_for_someone_else(world):
    with pytest.raises(PermissionDenied):
        create(world, actor="student", who="student2")


def test_staff_cannot_book_for_a_student(world):
    with pytest.raises(PermissionDenied):
        create(world, actor="staff", who="student")


def test_manager_cannot_create(world):
    with pytest.raises(PermissionDenied):
        create(world, actor="manager", who="manager")


def test_student_sees_only_own_bookings(world):
    create(world)
    create(world, who="student2", actor="student2", what="room2")
    assert len(world["service"].list_for(world["get"]("student"))) == 1
    assert len(world["service"].list_for(world["get"]("staff"))) == 2


def test_student_cannot_edit_another_students_booking(world):
    other = create(world, who="student2", actor="student2")
    with pytest.raises(PermissionDenied):
        world["service"].update(world["get"]("student"), other, {"notes": "x"})


def test_student_cannot_mark_attendance(world):
    mine = create(world)
    with pytest.raises(PermissionDenied):
        world["service"].update(world["get"]("student"), mine, {"status": "Completed"})


def test_staff_can_mark_no_show(world):
    booking = create(world)
    assert world["service"].update(world["get"]("staff"), booking, {"status": "No show"}).status == "No show"


def test_only_staff_and_admin_delete(world):
    booking = create(world)
    for role in ("student", "manager"):
        with pytest.raises(PermissionDenied):
            world["service"].delete(world["get"](role), booking)
    world["service"].delete(world["get"]("admin"), booking)
    assert world["service"].bookings.get(booking) is None


# update
def test_moving_a_booking_into_a_clash_is_refused(world):
    create(world, start="10:00", end="11:00")
    other = create(world, who="student2", actor="student2", start="13:00", end="14:00")
    with pytest.raises(BookingError):
        world["service"].update(world["get"]("student2"), other,
                                {"start_at": at("10:00"), "end_at": at("11:00")})


def test_update_does_not_clash_with_itself(world):
    booking = create(world, start="10:00", end="11:00")
    updated = world["service"].update(world["get"]("student"), booking, {"end_at": at("11:30")})
    assert updated.end_at == at("11:30")


# audit trail
def test_every_change_is_logged(world):
    booking = create(world)
    world["service"].update(world["get"]("staff"), booking, {"notes": "check"})
    world["service"].cancel(world["get"]("student"), booking)
    world["service"].delete(world["get"]("staff"), booking)
    actions = [h["action"] for h in AuditRepository(world["db"]).for_booking(booking)]
    assert actions == ["create", "update", "cancel", "delete"]
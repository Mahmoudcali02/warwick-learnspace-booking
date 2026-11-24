"""Service layer: clash detection, fair use, permissions, alternatives and the audit trail."""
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


def test_fair_use_limit_for_students(world):
    create(world, start="08:00", end="12:00")                          # 4 hours
    with pytest.raises(BookingError) as err:
        create(world, start="13:00", end="16:00", day="2026-11-26")    # 3 more is too many
    assert any("Fair use limit" in m for m in err.value.messages)
    assert create(world, start="13:00", end="15:00", day="2026-11-26")  # 2 more makes 6, allowed


def test_fair_use_resets_next_week(world):
    create(world, start="08:00", end="12:00")
    create(world, start="13:00", end="15:00", day="2026-11-26")
    assert create(world, start="10:00", end="12:00", day="2026-12-01")


def test_staff_are_not_limited_by_fair_use(world):
    create(world, actor="staff", who="staff", start="08:00", end="12:00")
    assert create(world, actor="staff", who="staff", what="room2", start="13:00", end="17:00")


def test_all_errors_are_reported_together(world):
    create(world, start="10:00", end="11:00")
    with pytest.raises(BookingError) as err:
        create(world, start="10:00", end="11:00")
    assert len(err.value.messages) == 2      # resource clash and personal clash


# alternatives
def test_clash_suggests_nearest_free_slots_and_other_rooms(world):
    create(world, start="10:00", end="11:00")
    with pytest.raises(BookingError) as err:
        create(world, who="student2", actor="student2", start="10:00", end="12:00")
    alts = err.value.alternatives
    assert alts.same_resource[0] == (at("11:00"), at("13:00"))
    assert [r.name for r in alts.other_resources] == ["Study Room 2.06"]


def test_find_available_hides_booked_rooms(world):
    create(world)
    free = [r.name for r, _ in world["service"].find_available(at("10:00"), at("12:00"), "Study room")]
    assert free == ["Study Room 2.06"]


# permissions
def test_student_cannot_book_for_someone_else(world):
    with pytest.raises(PermissionDenied):
        create(world, actor="student", who="student2")


def test_staff_can_book_for_a_student(world):
    assert create(world, actor="staff", who="student")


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
    booking = create(world, start="10:00", end="12:00")
    updated = world["service"].update(world["get"]("student"), booking, {"end_at": at("12:30")})
    assert updated.end_at == at("12:30")


# audit trail
def test_every_change_is_logged(world):
    booking = create(world)
    world["service"].update(world["get"]("staff"), booking, {"notes": "check"})
    world["service"].cancel(world["get"]("student"), booking)
    world["service"].delete(world["get"]("staff"), booking)
    actions = [h["action"] for h in AuditRepository(world["db"]).for_booking(booking)]
    assert actions == ["create", "update", "cancel", "delete"]
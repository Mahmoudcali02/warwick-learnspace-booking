"""Service layer: clash detection, booking limit, permissions and the audit trail."""
from datetime import date, datetime, time

import pytest

from backend.repositories import AuditRepository, UserRepository
from backend.services import BookingError, PermissionDenied, RetentionService

from .conftest import NOW, at, make

NOW_LAMBDA = lambda: NOW      # noqa: E731  the fixed test clock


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


# who may book which resource
def test_staff_only_resource_refuses_students(world):
    with pytest.raises(BookingError) as err:
        create(world, what="lecture")
    assert err.value.messages == ["This resource is for staff only."]
    assert create(world, actor="staff", who="staff", what="lecture")


def test_student_only_resource_refuses_staff(world):
    with pytest.raises(BookingError) as err:
        create(world, actor="staff", who="staff", what="pod")
    assert err.value.messages == ["This resource is for students only."]
    assert create(world, what="pod")


def test_department_restriction(world):
    assert create(world, what="lab", start="10:00", end="11:00")          # MSc Applied AI is in WMG
    with pytest.raises(BookingError) as err:
        create(world, actor="student3", who="student3", what="lab", start="12:00", end="13:00")
    assert err.value.messages == ["This resource is only for students in WMG."]


def test_admin_can_book_any_resource(world):
    for what, start, end in (("lecture", "08:00", "09:00"), ("pod", "10:00", "11:00"), ("lab", "12:00", "13:00")):
        assert create(world, actor="admin", who="admin", what=what, start=start, end=end)


# search
def test_search_only_lists_resources_the_person_may_book(world):
    def names(who):
        return {r.name for r, _ in world["service"].find_available(at("10:00"), at("11:00"),
                                                                   user=world["get"](who))}
    assert "Lecture Theatre L1" not in names("student") and "Lecture Theatre L1" in names("staff")
    assert "Quiet Pod Q1" in names("student") and "Quiet Pod Q1" not in names("staff")
    assert "WMG Lab" in names("student") and "WMG Lab" not in names("student3")


def test_find_available_hides_booked_rooms(world):
    create(world)
    free = [r.name for r, _ in world["service"].find_available(at("10:00"), at("12:00"), "Study room")]
    assert free == ["Quiet Pod Q1", "Study Room 2.06"]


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


def test_only_admin_sees_other_peoples_bookings(world):
    create(world)
    create(world, who="student2", actor="student2", what="room2")
    create(world, who="staff", actor="staff", what="laptops")
    assert len(world["service"].list_for(world["get"]("student"))) == 1
    assert len(world["service"].list_for(world["get"]("staff"))) == 1       # only their own
    assert len(world["service"].list_for(world["get"]("manager"))) == 0     # reports only
    assert len(world["service"].list_for(world["get"]("admin"))) == 3


def test_staff_cannot_open_a_students_booking(world):
    booking = create(world)
    with pytest.raises(PermissionDenied):
        world["service"].get_for(world["get"]("staff"), booking)


def test_student_can_edit_and_cancel_own_booking(world):
    booking = create(world, start="10:00", end="11:00")
    moved = world["service"].update(world["get"]("student"), booking,
                                    {"start_at": at("14:00"), "end_at": at("15:00"), "notes": "moved"})
    assert moved.start_at == at("14:00") and moved.notes == "moved"
    assert world["service"].cancel(world["get"]("student"), booking).status == "Cancelled"


def test_student_cannot_edit_another_students_booking(world):
    other = create(world, who="student2", actor="student2")
    with pytest.raises(PermissionDenied):
        world["service"].update(world["get"]("student"), other, {"notes": "x"})


def test_student_cannot_mark_attendance(world):
    mine = create(world)
    with pytest.raises(PermissionDenied):
        world["service"].update(world["get"]("student"), mine, {"status": "Completed"})


def test_only_admin_records_attendance(world):
    booking = create(world)
    with pytest.raises(PermissionDenied):
        world["service"].update(world["get"]("staff"), booking, {"status": "No show"})
    assert world["service"].update(world["get"]("admin"), booking, {"status": "No show"}).status == "No show"


def test_only_admin_deletes(world):
    booking = create(world)
    for role in ("student", "staff", "manager"):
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


# check in by card tap, automatic no shows and flags
def test_check_in_opens_15_minutes_before_the_start(world):
    booking = create(world, start="10:00", end="11:00")
    service = world["service"]
    service.clock = lambda: at("09:40")
    with pytest.raises(BookingError) as err:
        service.check_in(world["get"]("student"), booking)
    assert err.value.messages == ["Check in opens at 09:45."]
    service.clock = lambda: at("09:50")
    assert service.check_in(world["get"]("student"), booking).checked_in_at == at("09:50")


def test_check_in_closes_15_minutes_after_the_start(world):
    booking = create(world, start="10:00", end="11:00")
    world["service"].clock = lambda: at("10:20")
    with pytest.raises(BookingError) as err:
        world["service"].check_in(world["get"]("student"), booking)
    assert err.value.messages == ["Check in closed at 10:15."]


def test_only_the_person_who_booked_can_check_in(world):
    booking = create(world, start="10:00", end="11:00")
    world["service"].clock = lambda: at("10:00")
    with pytest.raises(PermissionDenied):
        world["service"].check_in(world["get"]("student2"), booking)


def test_cancelled_booking_cannot_be_checked_in(world):
    booking = create(world, start="10:00", end="11:00")
    world["service"].cancel(world["get"]("student"), booking)
    world["service"].clock = lambda: at("10:00")
    with pytest.raises(BookingError) as err:
        world["service"].check_in(world["get"]("student"), booking)
    assert err.value.messages == ["Only a confirmed booking can be checked in."]


def test_missed_check_in_becomes_a_no_show_and_attended_becomes_completed(world):
    service = world["service"]
    missed = create(world, start="10:00", end="11:00")
    attended = create(world, who="student2", actor="student2", what="room2", start="10:00", end="11:00")
    service.clock = lambda: at("10:05")
    service.check_in(world["get"]("student2"), attended)
    service.clock = lambda: at("10:20")
    assert service.close_past_bookings() == {"no_show": 1, "completed": 0}
    assert service.bookings.get(missed).status == "No show"
    assert service.bookings.get(attended).status == "Confirmed"      # still in progress
    service.clock = lambda: at("11:30")
    assert service.close_past_bookings() == {"no_show": 0, "completed": 1}
    assert service.bookings.get(attended).status == "Completed"


def test_automatic_changes_are_logged_as_the_system(world):
    booking = create(world, start="10:00", end="11:00")
    world["service"].clock = lambda: at("10:30")
    world["service"].close_past_bookings()
    last = AuditRepository(world["db"]).for_booking(booking)[-1]
    assert last["action"] == "no_show" and last["actor"] == "System"


def test_more_than_two_no_shows_flags_the_person(world):
    service = world["service"]
    for what, start, end in (("room", "10:00", "11:00"), ("room2", "12:00", "13:00")):
        create(world, what=what, start=start, end=end)
    service.clock = lambda: at("16:00")
    service.close_past_bookings()
    assert service.flagged_users() == []                              # two is the limit, not a flag
    service.clock = NOW_LAMBDA
    create(world, what="laptops", start="14:00", end="15:00", day="2026-11-26")
    service.clock = lambda: at("16:00", "2026-11-26")
    service.close_past_bookings()
    assert [(u["university_id"], u["no_shows"]) for u in service.flagged_users()] == [("u2100001", 3)]
    assert service.no_show_count(world["ids"]["student"]) == 3


# data retention: personal data is removed one year after graduation
def retention(world, today):
    return RetentionService(UserRepository(world["db"]), clock=lambda: datetime.combine(today, time(2, 0)))


def test_graduates_are_anonymised_one_year_after_graduation(world):
    users = UserRepository(world["db"])
    booking = create(world)
    users.set_graduated(world["ids"]["student"], date(2025, 11, 20))       # just over a year before NOW
    users.set_graduated(world["ids"]["student2"], date(2026, 7, 1))        # graduated this summer
    assert retention(world, date(2026, 11, 23)).run() == [world["ids"]["student"]]
    assert users.get(world["ids"]["student"]) is None                      # no longer an active account
    assert users.get(world["ids"]["student2"]).full_name == "Student Two"  # kept until next July
    kept = world["service"].bookings.get(booking)
    assert kept.user_university_id.startswith("removed") and kept.course == "MSc Applied AI"


def test_anonymised_person_cannot_sign_in_and_retention_runs_once(world):
    users = UserRepository(world["db"])
    users.set_graduated(world["ids"]["student"], date(2025, 1, 1))
    assert retention(world, date(2026, 11, 23)).run() == [world["ids"]["student"]]
    assert users.password_hash("u2100001") is None
    assert retention(world, date(2026, 11, 24)).run() == []


def test_people_who_have_not_graduated_are_never_removed(world):
    assert retention(world, date(2030, 1, 1)).run() == []


# audit trail
def test_every_change_is_logged(world):
    booking = create(world)
    world["service"].update(world["get"]("admin"), booking, {"notes": "check"})
    world["service"].cancel(world["get"]("student"), booking)
    world["service"].delete(world["get"]("admin"), booking)
    actions = [h["action"] for h in AuditRepository(world["db"]).for_booking(booking)]
    assert actions == ["create", "update", "cancel", "delete"]
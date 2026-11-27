"""Admin management of resources and graduation dates. Written before the code (TDD)."""
from datetime import date

import pytest

from backend.repositories import ReferenceRepository, ResourceRepository, UserRepository
from backend.services import InvalidInput, PermissionDenied, ResourceService, access_problem

from .conftest import at


@pytest.fixture
def admin_tools(world):
    return ResourceService(ResourceRepository(world["db"]), ReferenceRepository(world["db"]),
                           world["service"].bookings, clock=world["service"].clock)


def form(world, **changes):
    """A valid resource form, as the admin page would send it."""
    data = {"name": "Seminar Room 3.01", "type_name": "Study room", "department": "Library",
            "location": "Library, Floor 3", "capacity": "12", "units": "1", "accessible": True,
            "audience": "all", "departments": []}
    data.update(changes)
    return data


# resources
def test_admin_adds_a_resource_and_people_can_book_it(world, admin_tools):
    new_id = admin_tools.save(world["get"]("admin"), form(world))
    room = ResourceRepository(world["db"]).get(new_id)
    assert room.name == "Seminar Room 3.01" and room.capacity == 12 and room.is_active
    free = [r.name for r, _ in world["service"].find_available(at("10:00"), at("11:00"), user=world["get"]("student"))]
    assert "Seminar Room 3.01" in free


@pytest.mark.parametrize("changes,message", [
    ({"name": "  "}, "Please enter a name."),
    ({"name": "Study Room 2.04"}, "Another resource is already called Study Room 2.04."),
    ({"capacity": "0"}, "Capacity must be a whole number of 1 or more."),
    ({"capacity": "lots"}, "Capacity must be a whole number of 1 or more."),
    ({"units": "0"}, "Units must be a whole number from 1 to 50."),
    ({"type_name": "Swimming pool"}, "Please choose a resource type from the list."),
    ({"audience": "everyone"}, "Please choose who the resource is for."),
    ({"department": "Nowhere"}, "Please choose a department from the list."),
    ({"departments": ["Nowhere"]}, "Please choose departments from the list."),
])
def test_resource_form_rules(world, admin_tools, changes, message):
    with pytest.raises(InvalidInput) as err:
        admin_tools.save(world["get"]("admin"), form(world, **changes))
    assert message in err.value.messages


def test_only_admin_manages_resources(world, admin_tools):
    for role in ("student", "staff"):
        with pytest.raises(PermissionDenied):
            admin_tools.save(world["get"](role), form(world))


def test_editing_access_rules_takes_effect_straight_away(world, admin_tools):
    room_id = world["ids"]["room"]
    admin_tools.save(world["get"]("admin"), form(world, name="Study Room 2.04", audience="staff"), room_id)
    room = ResourceRepository(world["db"]).get(room_id)
    assert access_problem(world["get"]("student"), room) == "This resource is for staff only."
    admin_tools.save(world["get"]("admin"), form(world, name="Study Room 2.04", departments=["WMG"]), room_id)
    room = ResourceRepository(world["db"]).get(room_id)
    assert room.audience == "all" and room.departments == ("WMG",)
    assert access_problem(world["get"]("student3"), room) == "This resource is only for students in WMG."


def test_deactivating_stops_new_bookings_and_counts_those_still_booked(world, admin_tools):
    world["service"].create(world["get"]("student"), make_booking(world))
    upcoming = admin_tools.set_active(world["get"]("admin"), world["ids"]["room"], False)
    assert upcoming == 1                                  # the admin is told one booking still needs moving
    assert not ResourceRepository(world["db"]).get(world["ids"]["room"]).is_active
    assert "Study Room 2.04" not in [r.name for r in ResourceRepository(world["db"]).active()]
    admin_tools.set_active(world["get"]("admin"), world["ids"]["room"], True)
    assert ResourceRepository(world["db"]).get(world["ids"]["room"]).is_active


def test_list_for_admin_includes_inactive_resources(world, admin_tools):
    admin_tools.set_active(world["get"]("admin"), world["ids"]["room2"], False)
    names = [r.name for r in ResourceRepository(world["db"]).all()]
    assert "Study Room 2.06" in names


def make_booking(world):
    from .conftest import make
    return make(world)


# graduation dates
def test_admin_sets_and_clears_a_graduation_date(world):
    users = UserRepository(world["db"])
    users.set_graduated(world["ids"]["student"], date(2026, 7, 15))
    assert users.students(text="u2100001")[0]["graduated_on"] == "2026-07-15"
    users.set_graduated(world["ids"]["student"], None)
    assert users.students(text="u2100001")[0]["graduated_on"] is None


def test_students_list_searches_by_id_or_name(world):
    users = UserRepository(world["db"])
    assert [s["university_id"] for s in users.students(text="Two")] == ["u2100002"]
    assert len(users.students()) == 3                      # staff and admin are not listed
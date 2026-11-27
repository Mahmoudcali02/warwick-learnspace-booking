"""Create, read, update and delete tests for the data access layer."""
from dataclasses import replace

import pytest
from werkzeug.security import check_password_hash

from backend.repositories import BookingRepository, ResourceRepository, UserRepository

from .conftest import NOW, at, make


@pytest.fixture
def repo(world):
    return BookingRepository(world["db"])


# create and read
def test_create_then_read_booking(world, repo):
    new_id = repo.add(make(world), NOW)
    got = repo.get(new_id)
    assert got.resource_name == "Study Room 2.04"
    assert got.start_at == at("10:00") and got.end_at == at("12:00")
    assert got.status == "Confirmed" and got.course == "MSc Applied AI"


def test_get_missing_booking_returns_none(repo):
    assert repo.get(999) is None


def test_search_by_status_text_and_user(world, repo):
    repo.add(make(world), NOW)
    repo.add(make(world, who="student2", what="room2", status="Cancelled"), NOW)
    assert len(repo.search()) == 2
    assert [b.status for b in repo.search(status="Cancelled")] == ["Cancelled"]
    assert [b.resource_name for b in repo.search(text="2.06")] == ["Study Room 2.06"]
    assert len(repo.search(user_id=world["ids"]["student2"])) == 1


def test_search_text_cannot_inject_sql(world, repo):
    repo.add(make(world), NOW)
    assert repo.search(text="' OR 1=1 --") == []


# update
def test_update_changes_fields(world, repo):
    booking = repo.get(repo.add(make(world), NOW))
    repo.update(replace(booking, status="Cancelled", notes="moved"), NOW)
    got = repo.get(booking.booking_id)
    assert (got.status, got.notes) == ("Cancelled", "moved")


def test_update_missing_booking_raises(world, repo):
    with pytest.raises(KeyError):
        repo.update(replace(make(world), booking_id=999), NOW)


# delete
def test_delete_removes_booking(world, repo):
    new_id = repo.add(make(world), NOW)
    repo.delete(new_id)
    assert repo.get(new_id) is None


def test_delete_missing_raises(repo):
    with pytest.raises(KeyError):
        repo.delete(999)


# query used later by the clash check
def test_overlap_query_ignores_cancelled_and_touching(world, repo):
    repo.add(make(world, start="10:00", end="11:00"), NOW)
    repo.add(make(world, start="11:00", end="12:00", status="Cancelled"), NOW)
    room = world["ids"]["room"]
    assert len(repo.holding_overlaps(room, at("10:30"), at("11:30"))) == 1
    assert repo.holding_overlaps(room, at("11:00"), at("12:00")) == []


def test_overlap_query_can_exclude_itself(world, repo):
    new_id = repo.add(make(world), NOW)
    assert repo.holding_overlaps(world["ids"]["room"], at("10:00"), at("12:00"),
                                 exclude_id=new_id) == []


# users
def test_password_is_stored_as_hash(db):
    users = UserRepository(db)
    users.add("u9", "Test", "t@example.ac.uk", "student", password="secret")
    stored = users.password_hash("u9")
    assert stored != "secret" and check_password_hash(stored, "secret")


def test_masked_id(world):
    assert world["users"].get(world["ids"]["student"]).masked_id == "u21••••1"


# who may book a resource
def test_resource_audience_and_departments_are_read_back(world):
    resources = ResourceRepository(world["db"])
    lab, lecture, room = (resources.get(world["ids"][k]) for k in ("lab", "lecture", "room"))
    assert lab.departments == ("WMG",) and lab.audience == "all"
    assert lecture.audience == "staff" and lecture.departments == ()
    assert room.departments == ()


def test_user_department_comes_from_their_course(world):
    assert world["get"]("student").department == "WMG"
    assert world["get"]("student3").department == "Business School"
    assert world["get"]("staff").department is None


# check in
def test_check_in_time_is_stored(world, repo):
    new_id = repo.add(make(world), NOW)
    assert repo.get(new_id).checked_in_at is None
    repo.check_in(new_id, at("09:55"))
    assert repo.get(new_id).checked_in_at == at("09:55")


# data retention
def test_anonymise_removes_personal_details_but_keeps_counts(world, repo):
    users = UserRepository(world["db"])
    booking = make(world)
    new_id = repo.add(booking.__class__(**{**booking.__dict__, "notes": "my phone is 0770"}), NOW)
    users.anonymise(world["ids"]["student"], NOW)
    row = world["db"].one("SELECT university_id, full_name, email, password_hash, is_active, anonymised_at "
                          "FROM users WHERE user_id = ?", (world["ids"]["student"],))
    assert row["full_name"] == "Removed user" and "student" not in row["email"]
    assert row["university_id"].startswith("removed") and row["is_active"] == 0 and row["anonymised_at"]
    assert repo.get(new_id).notes == ""                     # free text could hold personal details
    assert repo.get(new_id).course == "MSc Applied AI"      # course kept for the anonymous reports


# speed
def test_count_by_status(world, repo):
    repo.add(make(world), NOW)
    repo.add(make(world, start="13:00", end="14:00", status="Cancelled"), NOW)
    repo.add(make(world, who="student2", what="room2"), NOW)
    assert repo.count_by_status() == {"Confirmed": 2, "Cancelled": 1}
    assert repo.count_by_status(user_id=world["ids"]["student"]) == {"Confirmed": 1, "Cancelled": 1}


def test_fingerprint_changes_when_bookings_change(world, repo):
    before = repo.fingerprint()
    new_id = repo.add(make(world), NOW)
    after_add = repo.fingerprint()
    repo.update(replace(repo.get(new_id), status="Cancelled"), at("09:30"))
    assert len({before, after_add, repo.fingerprint()}) == 3
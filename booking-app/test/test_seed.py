"""The sample data must obey the booking rules, or the demo would show impossible data."""
from datetime import date

from backend.config import Rules
from backend.database import Database
from backend.models import to_dt
from backend.repositories import ResourceRepository, UserRepository
from backend.seed import demo_day_for, rename_sample_people, seed, term_start_for
from backend.services import access_problem


def seeded():
    db = Database(":memory:")
    db.init_schema()
    info = seed(db, today=date(2026, 11, 23), students=80)
    return db, info


def test_seed_is_repeatable():
    (a, _), (b, _) = seeded(), seeded()
    sql = "SELECT resource_id, start_at, status_id FROM bookings ORDER BY booking_id"
    assert [tuple(r) for r in a.query(sql)] == [tuple(r) for r in b.query(sql)]


def test_seed_has_no_clashes():
    db, _ = seeded()
    clashes = db.one("""
        SELECT COUNT(*) FROM bookings b1
        JOIN bookings b2 ON b1.resource_id = b2.resource_id AND b1.booking_id < b2.booking_id
         AND b1.start_at < b2.end_at AND b1.end_at > b2.start_at
        JOIN booking_statuses s1 ON s1.status_id = b1.status_id AND s1.holds_slot = 1
        JOIN booking_statuses s2 ON s2.status_id = b2.status_id AND s2.holds_slot = 1
        JOIN resources r ON r.resource_id = b1.resource_id AND r.units = 1""")[0]
    assert clashes == 0


def test_past_bookings_are_not_confirmed_and_future_ones_are_not_completed():
    db, _ = seeded()
    rows = db.query("SELECT s.name, b.start_at FROM bookings b JOIN booking_statuses s USING (status_id)")
    assert all(not (status == "Confirmed" and start < "2026-11-23 09:00") for status, start in rows)
    assert all(not (status in ("Completed", "No show") and start >= "2026-11-23 09:00")
               for status, start in rows)


def test_term_and_demo_dates():
    assert term_start_for(date(2026, 11, 23)) == date(2026, 10, 12)
    assert demo_day_for(date(2026, 11, 23)) == date(2026, 11, 25)
    assert demo_day_for(date(2026, 11, 25)) == date(2026, 12, 2)     # never today


def test_demo_clash_slot_is_set_up():
    db, info = seeded()
    day = info["demo_day"].isoformat()
    rows = db.query("SELECT b.start_at, b.end_at FROM bookings b JOIN resources r USING (resource_id) "
                    "JOIN booking_statuses s USING (status_id) "
                    "WHERE r.name = 'Library Study Room 2.04' AND b.start_at LIKE ? AND s.holds_slot = 1",
                    (day + "%",))
    spans = [tuple(r) for r in rows]
    assert (f"{day} 10:00", f"{day} 11:00") in spans
    # 11:00 to 14:00 stays free so the suggested alternative always works in the live demo
    assert not [s for s in spans if s[0] < f"{day} 14:00" and s[1] > f"{day} 11:00"]


def test_term_dates_are_stored():
    db, info = seeded()
    assert db.get_meta("term_start") == info["term_start"].isoformat()


def test_sample_bookings_obey_who_may_book_what():
    db, _ = seeded()
    users, resources = UserRepository(db), ResourceRepository(db)
    pairs = db.query("SELECT DISTINCT user_id, resource_id FROM bookings")
    assert all(access_problem(users.get(u), resources.get(r)) is None for u, r in pairs)


def test_sample_bookings_respect_the_length_limits():
    db, _ = seeded()
    rules = Rules()
    rows = db.query("SELECT t.name, b.start_at, b.end_at FROM bookings b "
                    "JOIN resources r USING (resource_id) JOIN resource_types t USING (type_id)")
    for kind, start, end in rows:
        hours = (to_dt(end) - to_dt(start)).total_seconds() / 3600
        assert rules.min_hours <= hours <= rules.longest(kind)


def test_completed_bookings_were_checked_in_and_no_shows_were_not():
    db, _ = seeded()
    rows = db.query("SELECT s.name, b.checked_in_at FROM bookings b JOIN booking_statuses s USING (status_id) "
                    "WHERE s.name IN ('Completed', 'No show')")
    assert all((name == "Completed") == (tapped is not None) for name, tapped in rows)


def test_sample_data_has_graduates_for_the_retention_demo():
    db, info = seeded()
    old = db.one("SELECT COUNT(*) FROM users WHERE graduated_on <= date(?, '-365 days')",
                 (info["term_start"].isoformat(),))[0]
    recent = db.one("SELECT COUNT(*) FROM users WHERE graduated_on > date(?, '-365 days')",
                    (info["term_start"].isoformat(),))[0]
    assert old > 0 and recent > 0

def test_sample_people_have_ordinary_names():
    db, _ = seeded()
    names = [UserRepository(db).by_university_id(uid).full_name for uid in ("u2100001", "staff01", "admin01")]
    assert names == ["Aisha Khan", "Daniel Brooks", "Sarah Mitchell"]


def test_an_older_database_gets_the_new_names_and_keeps_its_bookings():
    db, _ = seeded()
    db.execute("UPDATE users SET full_name = 'Demo Student', email = 'demo.student@example.ac.uk' "
               "WHERE university_id = 'u2100001'")
    before = db.one("SELECT COUNT(*) FROM bookings")[0]
    rename_sample_people(db)
    user = UserRepository(db).by_university_id("u2100001")
    assert (user.full_name, user.email) == ("Aisha Khan", "aisha.khan@example.ac.uk")
    assert db.one("SELECT COUNT(*) FROM bookings")[0] == before

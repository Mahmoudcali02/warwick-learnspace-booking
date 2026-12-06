"""Synthetic sample data for the demo. No real student data is used anywhere.

The random generator has a fixed seed, so every run gives the same data. Term dates are set
relative to today, so the demo always has past bookings to analyse and future slots to book.
"""
import random
from datetime import date, datetime, time, timedelta

from werkzeug.security import generate_password_hash

from .config import (REASONS, STATUS_CANCELLED, STATUS_COMPLETED, STATUS_CONFIRMED,
                     STATUS_NO_SHOW, Rules)
from .database import Database
from .models import to_text
from .repositories import ReferenceRepository, ResourceRepository, UserRepository

DEMO_PASSWORD = "demo123"

# the three sign in accounts used to show the system. Invented names, no real people.
SAMPLE_PEOPLE = {
    "u2100001": ("Aisha Khan", "aisha.khan@example.ac.uk"),
    "staff01": ("Daniel Brooks", "daniel.brooks@example.ac.uk"),
    "admin01": ("Sarah Mitchell", "sarah.mitchell@example.ac.uk"),
}


def rename_sample_people(db) -> None:
    """Databases made before the sample accounts had ordinary names get them now. Bookings are kept."""
    with db.transaction():
        for university_id, (name, email) in SAMPLE_PEOPLE.items():
            db.execute("UPDATE users SET full_name = ?, email = ? WHERE university_id = ? AND full_name LIKE 'Demo %'",
                       (name, email, university_id))
TERM_WEEKS = 11
DEADLINE_WEEKS = (6, 10)

DEPARTMENTS = ["Library", "WMG", "Computer Science", "Engineering", "Academic Support"]

# name, department, enrolled students
COURSES = [
    ("MSc Applied AI", "WMG", 120), ("BSc Computer Science", "Computer Science", 230),
    ("MSc Cyber Security", "WMG", 95), ("BSc Engineering", "Engineering", 135),
    ("MSc Data Analytics", "WMG", 95), ("MSc Quantum Engineering", "Engineering", 12),
]
# share of bookers from each course. Engineering is under served on purpose, so the fairness chart shows it.
COURSE_WEIGHTS = [0.24, 0.31, 0.15, 0.11, 0.18, 0.01]

# name, type, department, location, capacity, units, step free access, popularity
RESOURCES = [
    ("Library Study Room 2.04", "Study room", "Library", "Main Library, Floor 2", 6, 1, True, 1.0),
    ("Library Study Room 2.06", "Study room", "Library", "Main Library, Floor 2", 4, 1, True, 0.8),
    ("Quiet Pod Q.03", "Study room", "Library", "Main Library, Floor 1", 1, 1, True, 0.75),
    ("Seminar Room S0.21", "Study room", "Engineering", "Engineering Building, Ground", 20, 1, False, 0.12),
    ("Computer Lab IMC 1.10", "Computer lab", "WMG", "International Manufacturing Centre", 30, 1, True, 0.95),
    ("Computer Lab CS 0.03", "Computer lab", "Computer Science", "Computer Science Building", 40, 1, True, 0.6),
    ("Group Space G.12", "Group space", "Library", "Learning Grid", 8, 1, True, 0.85),
    ("Group Space G.05", "Group space", "Library", "Learning Grid", 8, 1, True, 0.45),
    ("Laptop loan", "Equipment", "Library", "Library Help Desk", 1, 6, True, 0.55),
    ("VR headset kit", "Equipment", "WMG", "WMG Makerspace", 1, 2, True, 0.12),
    ("Python support session", "Support session", "Academic Support", "Library 1.01", 1, 1, True, 0.55),
    ("Statistics drop in session", "Support session", "Academic Support", "Library 1.01", 1, 1, True, 0.15),
    ("Lecture Theatre L0.01", "Lecture room", "Engineering", "Engineering Building, Ground", 120, 1, True, 0.35),
    ("Lecture Room MS.02", "Lecture room", "WMG", "International Digital Laboratory", 60, 1, True, 0.25),
]

# who each resource is for (stakeholder interview). Anything not listed is open to everyone.
AUDIENCE = {"Lecture Theatre L0.01": "staff", "Lecture Room MS.02": "staff", "Quiet Pod Q.03": "students"}
# resources only students from these departments may book, so a business student cannot book a chemistry lab
DEPARTMENT_ONLY = {"Computer Lab IMC 1.10": ["WMG"], "Computer Lab CS 0.03": ["Computer Science"],
                   "VR headset kit": ["WMG"]}
STAFF_MEMBERS = 12

HOUR_WEIGHTS = {8: 0.3, 9: 0.6, 10: 1.0, 11: 1.4, 12: 1.3, 13: 1.4, 14: 1.3, 15: 1.0, 16: 0.6, 17: 0.3}
DAY_WEIGHTS = [0.8, 1.15, 1.25, 1.1, 0.5]          # Monday to Friday


def term_start_for(today: date) -> date:
    """Monday six weeks before today, so the demo sits in week 7 of an 11 week term."""
    monday = today - timedelta(days=today.weekday())
    return monday - timedelta(weeks=6)


def demo_day_for(today: date) -> date:
    """The next Wednesday after today. The live clash demo uses this day."""
    days = (2 - today.weekday()) % 7 or 7
    return today + timedelta(days=days)


def seed(db: Database, today: date | None = None, students: int = 160, rng_seed: int = 42) -> dict:
    today = today or date.today()
    rng, rules = random.Random(rng_seed), Rules()
    refs, users, resources = ReferenceRepository(db), UserRepository(db), ResourceRepository(db)
    term_start = term_start_for(today)
    term_end = term_start + timedelta(weeks=TERM_WEEKS) - timedelta(days=3)    # Friday of last week
    db.set_meta("term_start", term_start.isoformat())
    db.set_meta("term_end", term_end.isoformat())

    dept_ids = {name: refs.add_department(name) for name in DEPARTMENTS}
    course_ids = {name: refs.add_course(name, dept_ids[dept], enrolled) for name, dept, enrolled in COURSES}

    shared_hash = generate_password_hash(DEMO_PASSWORD)      # hashed once, used for every demo user
    demo_ids = {
        "student": users.add("u2100001", *SAMPLE_PEOPLE["u2100001"], "student",
                             course_id=course_ids["MSc Applied AI"], password_hash=shared_hash),
        "staff": users.add("staff01", *SAMPLE_PEOPLE["staff01"], "staff",
                           password_hash=shared_hash),
        "admin": users.add("admin01", *SAMPLE_PEOPLE["admin01"], "admin",
                           password_hash=shared_hash),
    }
    course_names = [c[0] for c in COURSES]
    course_dept = {name: dept for name, dept, _ in COURSES}
    student_ids, student_dept = [], {}
    for i in range(students):
        course = rng.choices(course_names, COURSE_WEIGHTS)[0]
        year = rng.randint(19, 23)
        rng.randint(0, 99999)                      # keeps the random stream, so the rest of the sample data is unchanged
        uid = f"u{year}{i:05d}"                    # a lowercase u and 7 digits, like a real ID
        student_ids.append(users.add(uid, f"Sample Student {i + 1}", f"student{i + 1}@example.ac.uk",
                                     "student", course_id=course_ids[course], password_hash=shared_hash))
        student_dept[student_ids[-1]] = course_dept[course]
    # graduates for the data retention demo. Four left over a year ago, so they are due for removal.
    alumni = []
    for i, days_ago in enumerate([420, 400, 390, 380, 60, 45]):
        uid = users.add(f"u17{i:05d}0", f"Graduate {i + 1}", f"graduate{i + 1}@example.ac.uk", "student",
                        course_id=course_ids[course_names[i % len(course_names)]], password_hash=shared_hash)
        users.set_graduated(uid, today - timedelta(days=days_ago))
        alumni.append((uid, days_ago))
    staff_ids = [users.add(f"staff{i + 2:02d}", f"Sample Staff {i + 1}", f"staff{i + 2}@example.ac.uk",
                           "staff", password_hash=shared_hash) for i in range(STAFF_MEMBERS)]

    res_rows = []
    for name, rtype, dept, loc, cap, units, accessible, popularity in RESOURCES:
        rid = resources.add(name, rtype, dept_ids[dept], loc, cap, units, accessible,
                            AUDIENCE.get(name, "all"))
        if name in DEPARTMENT_ONLY:
            resources.restrict(rid, [dept_ids[d] for d in DEPARTMENT_ONLY[name]])
        # the people who may book this resource, so the sample data obeys the access rules
        if AUDIENCE.get(name) == "staff":
            pool = staff_ids
        elif name in DEPARTMENT_ONLY:
            pool = [s for s in student_ids if student_dept[s] in DEPARTMENT_ONLY[name]]
        else:
            pool = student_ids
        res_rows.append((rid, units, popularity, name, pool, rules.longest(rtype)))

    status_ids = {s: db.lookup_id("booking_statuses", s) for s in
                  (STATUS_CONFIRMED, STATUS_CANCELLED, STATUS_COMPLETED, STATUS_NO_SHOW)}
    reason_ids = [db.lookup_id("booking_reasons", r) for r in REASONS]
    now = datetime.combine(today, time(9, 0))
    demo_day = demo_day_for(today)
    protected = {"Library Study Room 2.04", "Group Space G.12"}

    occupancy = {}        # (resource, day, half hour) -> units taken
    user_busy = {}        # (user, day, half hour) -> True
    user_upcoming = {}    # (user, resource) -> upcoming confirmed bookings
    rows = []

    def free(rid, units, uid, day, a, b):
        return all(occupancy.get((rid, day, s), 0) < units and not user_busy.get((uid, day, s))
                   for s in range(a, b))

    def take(rid, uid, day, a, b, holds):
        if holds:
            for s in range(a, b):
                occupancy[(rid, day, s)] = occupancy.get((rid, day, s), 0) + 1
                user_busy[(uid, day, s)] = True

    def add_row(uid, rid, status, day, a, b):
        # a and b count half hours from 08:00, so a = 4 means 10:00
        start = datetime.combine(day, time(8)) + timedelta(minutes=30 * a)
        end = datetime.combine(day, time(8)) + timedelta(minutes=30 * b)
        created = start - timedelta(days=rng.randint(1, 10), hours=rng.randint(0, 8))
        # people who came tapped their card somewhere between 10 minutes early and 10 minutes late
        tapped = to_text(start + timedelta(minutes=rng.randint(-10, 10))) if status == STATUS_COMPLETED else None
        rows.append((uid, rid, status_ids[status], rng.choice(reason_ids), to_text(start), to_text(end),
                     "", to_text(created), to_text(created), tapped))

    # fixed booking for the live clash demo: Study Room 2.04, 10:00 to 11:00 on the demo day
    rid_of = {r[3]: r[0] for r in res_rows}
    add_row(student_ids[0], rid_of["Library Study Room 2.04"], STATUS_CONFIRMED, demo_day, 4, 6)
    take(rid_of["Library Study Room 2.04"], student_ids[0], demo_day, 4, 6, True)
    user_upcoming[(student_ids[0], rid_of["Library Study Room 2.04"])] = 1

    # an old completed booking for each graduate, from before they left
    for n, (uid, days_ago) in enumerate(alumni):
        add_row(uid, rid_of["Library Study Room 2.06"], STATUS_COMPLETED, today - timedelta(days=days_ago + 30),
                2 + n % 3 * 2, 4 + n % 3 * 2)

    # a few bookings for the demo student so My bookings is not empty
    me = demo_ids["student"]
    for name, status, day_, a, b in [
        ("Group Space G.12", STATUS_CONFIRMED, demo_day + timedelta(days=1), 12, 16),
        ("Laptop loan", STATUS_CONFIRMED, demo_day + timedelta(days=5), 2, 10),
        ("Quiet Pod Q.03", STATUS_COMPLETED, demo_day - timedelta(days=8), 6, 10),
        ("Python support session", STATUS_COMPLETED, demo_day - timedelta(days=14), 4, 6),
        ("Library Study Room 2.06", STATUS_CANCELLED, demo_day - timedelta(days=9), 10, 14),
        ("Library Study Room 2.06", STATUS_NO_SHOW, demo_day - timedelta(days=6), 12, 14),   # one missed tap
    ]:
        add_row(me, rid_of[name], status, day_, a, b)
        take(rid_of[name], me, day_, a, b, status != STATUS_CANCELLED)

    day = term_start
    while day <= term_end:
        if day.weekday() < 5:
            week = (day - term_start).days // 7 + 1
            pressure = 1.6 if week in DEADLINE_WEEKS else (1.25 if week + 1 in DEADLINE_WEEKS else 1.0)
            pressure *= 0.55 if day > today + timedelta(days=21) else 1.0    # fewer bookings far ahead
            for rid, units, popularity, name, pool, longest in res_rows:
                wanted = int(rng.gauss(7.5 * popularity * DAY_WEIGHTS[day.weekday()] * pressure * units ** 0.5, 1.2))
                for _ in range(max(wanted, 0)):
                    hour = rng.choices(list(HOUR_WEIGHTS), list(HOUR_WEIGHTS.values()))[0]
                    a = (hour - 8) * 2
                    b = min(a + rng.choice([2, 2, 2, 3, 4, 4]), a + int(longest * 2), 20)
                    if day == demo_day and name in protected and b > 4 and a < 12:
                        continue      # keep 10:00 to 14:00 free for the demo alternatives
                    uid = rng.choice(pool)
                    if not free(rid, units, uid, day, a, b):
                        continue      # respect the clash rules
                    start_dt = datetime.combine(day, time(8)) + timedelta(minutes=30 * a)
                    if start_dt < now:
                        status = rng.choices([STATUS_COMPLETED, STATUS_NO_SHOW, STATUS_CANCELLED],
                                             [0.84, 0.062, 0.098])[0]
                    else:
                        if user_upcoming.get((uid, rid), 0) >= rules.max_bookings_per_resource:
                            continue      # respect the booking limit
                        status = rng.choices([STATUS_CONFIRMED, STATUS_CANCELLED], [0.91, 0.09])[0]
                    holds = status != STATUS_CANCELLED
                    take(rid, uid, day, a, b, holds)
                    if status == STATUS_CONFIRMED:
                        user_upcoming[(uid, rid)] = user_upcoming.get((uid, rid), 0) + 1
                    add_row(uid, rid, status, day, a, b)
        day += timedelta(days=1)

    with db.transaction():      # one insert for every row is far faster than one at a time
        db.conn.executemany(
            "INSERT INTO bookings(user_id, resource_id, status_id, reason_id, start_at, end_at, notes, "
            "created_at, updated_at, checked_in_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    return {"bookings": len(rows), "students": students, "term_start": term_start,
            "term_end": term_end, "demo_day": demo_day, "demo_users": demo_ids}
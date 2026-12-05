"""Data access layer. Every SQL statement in the app lives here, always with ? placeholders."""
from datetime import date, datetime

from werkzeug.security import generate_password_hash

from .database import Database
from .models import Booking, Resource, User, to_dt, to_text

_BOOKING_SELECT = """
    SELECT b.booking_id, b.user_id, b.resource_id, s.name AS status, r.name AS reason,
           b.start_at, b.end_at, b.notes, res.name AS resource_name,
           u.university_id, COALESCE(c.name, 'Staff') AS course, b.checked_in_at
    FROM bookings b
    JOIN booking_statuses s ON s.status_id = b.status_id
    JOIN booking_reasons r  ON r.reason_id = b.reason_id
    JOIN resources res      ON res.resource_id = b.resource_id
    JOIN users u            ON u.user_id = b.user_id
    LEFT JOIN courses c     ON c.course_id = u.course_id
"""


def _row_to_booking(row) -> Booking:
    return Booking(row["booking_id"], row["user_id"], row["resource_id"], row["status"],
                   row["reason"], to_dt(row["start_at"]), to_dt(row["end_at"]), row["notes"],
                   row["resource_name"], row["university_id"], row["course"],
                   to_dt(row["checked_in_at"]) if row["checked_in_at"] else None)


class ReferenceRepository:
    """Departments and courses."""

    def __init__(self, db: Database):
        self.db = db

    def add_department(self, name: str) -> int:
        with self.db.transaction():
            return self.db.execute("INSERT INTO departments(name) VALUES (?)", (name,)).lastrowid

    def add_course(self, name: str, department_id: int, enrolled: int = 0) -> int:
        with self.db.transaction():
            return self.db.execute(
                "INSERT INTO courses(name, department_id, enrolled) VALUES (?, ?, ?)",
                (name, department_id, enrolled)).lastrowid

    def courses(self) -> list:
        return [dict(r) for r in self.db.query("SELECT name, enrolled FROM courses ORDER BY name")]

    def departments(self) -> dict:
        """Department name to id, in name order. Used by the admin resource form."""
        return {name: i for i, name in self.db.query("SELECT department_id, name FROM departments ORDER BY name")}


class UserRepository:
    def __init__(self, db: Database):
        self.db = db

    def add(self, university_id, full_name, email, role, password=None,
            course_id=None, password_hash=None) -> int:
        """Store only a salted hash of the password, never the password itself."""
        if password_hash is None:
            if not password:
                raise ValueError("A password or a password hash is required")
            password_hash = generate_password_hash(password)
        with self.db.transaction():
            return self.db.execute(
                "INSERT INTO users(university_id, full_name, email, role_id, course_id, password_hash) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (university_id, full_name, email, self.db.lookup_id("roles", role),
                 course_id, password_hash)).lastrowid

    def _select(self, where: str, params) -> User | None:
        row = self.db.one(
            "SELECT u.user_id, u.university_id, u.full_name, u.email, ro.name AS role, "
            "c.name AS course, d.name AS department FROM users u JOIN roles ro ON ro.role_id = u.role_id "
            "LEFT JOIN courses c ON c.course_id = u.course_id "
            f"LEFT JOIN departments d ON d.department_id = c.department_id WHERE {where} AND u.is_active = 1",
            params)
        return User(**dict(row)) if row else None

    def get(self, user_id: int) -> User | None:
        return self._select("u.user_id = ?", (user_id,))

    def by_university_id(self, university_id: str) -> User | None:
        return self._select("u.university_id = ?", (university_id,))

    def graduated_on(self, user_id: int):
        """The graduation date as a date, or None when it has not been set."""
        row = self.db.one("SELECT graduated_on FROM users WHERE user_id = ?", (user_id,))
        return date.fromisoformat(row[0]) if row and row[0] else None

    def set_graduated(self, user_id: int, on) -> None:
        """Set the graduation date, or clear it with None."""
        with self.db.transaction():
            self.db.execute("UPDATE users SET graduated_on = ? WHERE user_id = ?",
                            (on.isoformat() if on else None, user_id))

    def students(self, text: str = "", limit: int = 50) -> list:
        """Students for the admin people page, searched by university ID or name."""
        like = f"%{text.strip()}%"
        return [dict(r) for r in self.db.query(
            "SELECT u.user_id, u.university_id, u.full_name, COALESCE(c.name, '') AS course, u.graduated_on, "
            "u.is_active, u.anonymised_at FROM users u JOIN roles ro ON ro.role_id = u.role_id "
            "LEFT JOIN courses c ON c.course_id = u.course_id "
            "WHERE ro.name = 'student' AND (u.university_id LIKE ? OR u.full_name LIKE ?) "
            "ORDER BY u.university_id LIMIT ?", (like, like, limit))]

    def due_for_anonymising(self, graduated_by) -> list:
        """People who graduated on or before this date and still hold personal details."""
        return [r[0] for r in self.db.query(
            "SELECT user_id FROM users WHERE graduated_on IS NOT NULL AND graduated_on <= ? "
            "AND anonymised_at IS NULL ORDER BY user_id", (graduated_by.isoformat(),))]

    def anonymise(self, user_id: int, now: datetime) -> None:
        """Remove everything that identifies the person. Their bookings stay, linked to an anonymous
        account with their course, so the usage and fairness reports keep their totals."""
        with self.db.transaction():
            self.db.execute(
                "UPDATE users SET university_id = 'removed' || user_id, full_name = 'Removed user', "
                "email = 'removed' || user_id || '@example.invalid', password_hash = '!', is_active = 0, "
                "anonymised_at = ? WHERE user_id = ?", (to_text(now), user_id))
            self.db.execute("UPDATE bookings SET notes = '' WHERE user_id = ?", (user_id,))

    def password_hash(self, university_id: str) -> str | None:
        row = self.db.one("SELECT password_hash FROM users WHERE university_id = ? AND is_active = 1",
                          (university_id,))
        return row[0] if row else None


class ResourceRepository:
    def __init__(self, db: Database):
        self.db = db

    def add(self, name, type_name, department_id, location, capacity,
            units=1, accessible=True, audience="all") -> int:
        with self.db.transaction():
            new_id = self.db.execute(
                "INSERT INTO resources(name, type_id, department_id, location, capacity, units, accessible, "
                "audience) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (name, self.db.lookup_id("resource_types", type_name), department_id,
                 location, capacity, units, int(accessible), audience)).lastrowid
        self._changed()
        return new_id

    def restrict(self, resource_id: int, department_ids: list) -> None:
        """Only students on courses in these departments may book this resource."""
        with self.db.transaction():
            self.db.conn.executemany("INSERT OR IGNORE INTO resource_access(resource_id, department_id) "
                                     "VALUES (?, ?)", [(resource_id, d) for d in department_ids])
        self._changed()

    def update(self, resource_id, name, type_name, department_id, location, capacity, units,
               accessible, audience) -> None:
        with self.db.transaction():
            self.db.execute(
                "UPDATE resources SET name = ?, type_id = ?, department_id = ?, location = ?, capacity = ?, "
                "units = ?, accessible = ?, audience = ? WHERE resource_id = ?",
                (name, self.db.lookup_id("resource_types", type_name), department_id, location, capacity,
                 units, int(accessible), audience, resource_id))
        self._changed()

    def set_access(self, resource_id: int, department_ids: list) -> None:
        """Replace the list of departments whose students may book. An empty list opens it to all."""
        with self.db.transaction():
            self.db.execute("DELETE FROM resource_access WHERE resource_id = ?", (resource_id,))
            self.db.conn.executemany("INSERT INTO resource_access(resource_id, department_id) VALUES (?, ?)",
                                     [(resource_id, d) for d in department_ids])
        self._changed()

    def set_active(self, resource_id: int, active: bool) -> None:
        """Take a resource out of use, or bring it back. Resources are never deleted, so the booking
        history and the reports stay complete."""
        with self.db.transaction():
            self.db.execute("UPDATE resources SET is_active = ? WHERE resource_id = ?", (int(active), resource_id))
        self._changed()

    def _changed(self) -> None:
        """Count every change, so cached reports know when the list of resources is out of date."""
        self.db.set_meta("resources_version", str(int(self.db.get_meta("resources_version", "0")) + 1))

    def version(self) -> str:
        return self.db.get_meta("resources_version", "0")

    def all(self) -> list:
        """Every resource, including ones taken out of use. For the admin page."""
        return self._rows()

    def by_name(self, name: str):
        found = self._rows("r.name = ?", (name,))
        return found[0] if found else None

    def _rows(self, where: str = "1 = 1", params=()) -> list:
        rows = self.db.query(
            "SELECT r.resource_id, r.name, t.name AS type_name, d.name AS department, r.location, "
            "r.capacity, r.units, r.accessible, r.is_active, r.audience, "
            "(SELECT GROUP_CONCAT(ad.name, '|') FROM resource_access ra "
            " JOIN departments ad ON ad.department_id = ra.department_id "
            " WHERE ra.resource_id = r.resource_id) AS departments "
            "FROM resources r JOIN resource_types t ON t.type_id = r.type_id "
            "JOIN departments d ON d.department_id = r.department_id "
            f"WHERE {where} ORDER BY r.name", params)
        return [Resource(**{**dict(r), "accessible": bool(r["accessible"]),
                            "is_active": bool(r["is_active"]),
                            "departments": tuple(sorted(r["departments"].split("|"))) if r["departments"] else ()})
                for r in rows]

    def get(self, resource_id: int) -> Resource | None:
        found = self._rows("r.resource_id = ?", (resource_id,))
        return found[0] if found else None

    def active(self, type_name=None, min_capacity=0, accessible_only=False) -> list:
        """Active resources, optionally filtered. Used by the search page."""
        where, params = ["r.is_active = 1", "r.capacity >= ?"], [min_capacity]
        if type_name:
            where.append("t.name = ?")
            params.append(type_name)
        if accessible_only:
            where.append("r.accessible = 1")
        return self._rows(" AND ".join(where), tuple(params))


class BookingRepository:
    """Create, read, update and delete bookings."""

    def __init__(self, db: Database):
        self.db = db

    def add(self, booking: Booking, now: datetime) -> int:
        with self.db.transaction():
            return self.db.execute(
                "INSERT INTO bookings(user_id, resource_id, status_id, reason_id, start_at, end_at, "
                "notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (booking.user_id, booking.resource_id,
                 self.db.lookup_id("booking_statuses", booking.status),
                 self.db.lookup_id("booking_reasons", booking.reason),
                 to_text(booking.start_at), to_text(booking.end_at), booking.notes,
                 to_text(now), to_text(now))).lastrowid

    def get(self, booking_id: int) -> Booking | None:
        row = self.db.one(_BOOKING_SELECT + " WHERE b.booking_id = ?", (booking_id,))
        return _row_to_booking(row) if row else None

    def search(self, status=None, text="", user_id=None, start=None, end=None, oldest_first=False) -> list:
        """Build the WHERE clause from fixed pieces. User input only ever goes in as a ? value."""
        where, params = [], []
        if status:
            where.append("s.name = ?")
            params.append(status)
        if user_id is not None:
            where.append("b.user_id = ?")
            params.append(user_id)
        if text:
            like = f"%{text.strip()}%"
            where.append("(res.name LIKE ? OR c.name LIKE ? OR u.university_id LIKE ?)")
            params += [like, like, like]
        if start:
            where.append("b.end_at > ?")
            params.append(to_text(start))
        if end:
            where.append("b.start_at < ?")
            params.append(to_text(end))
        sql = _BOOKING_SELECT + (" WHERE " + " AND ".join(where) if where else "")
        order = " ORDER BY b.start_at" + ("" if oldest_first else " DESC")      # fixed text, never user input
        return [_row_to_booking(r) for r in self.db.query(sql + order, params)]

    def update(self, booking: Booking, now: datetime) -> None:
        with self.db.transaction():
            cur = self.db.execute(
                "UPDATE bookings SET resource_id = ?, status_id = ?, reason_id = ?, start_at = ?, "
                "end_at = ?, notes = ?, updated_at = ? WHERE booking_id = ?",
                (booking.resource_id, self.db.lookup_id("booking_statuses", booking.status),
                 self.db.lookup_id("booking_reasons", booking.reason), to_text(booking.start_at),
                 to_text(booking.end_at), booking.notes, to_text(now), booking.booking_id))
            if cur.rowcount == 0:
                raise KeyError(f"Booking {booking.booking_id} not found")

    def delete(self, booking_id: int) -> None:
        with self.db.transaction():
            if self.db.execute("DELETE FROM bookings WHERE booking_id = ?", (booking_id,)).rowcount == 0:
                raise KeyError(f"Booking {booking_id} not found")

    def check_in(self, booking_id: int, at: datetime) -> None:
        with self.db.transaction():
            self.db.execute("UPDATE bookings SET checked_in_at = ?, updated_at = ? WHERE booking_id = ?",
                            (to_text(at), to_text(at), booking_id))

    def confirmed_needing_close(self, no_show_cutoff: datetime, now: datetime) -> tuple:
        """Confirmed bookings with no check in that started before the cutoff (no shows),
        and checked in bookings that have ended (completed)."""
        base = _BOOKING_SELECT + " WHERE s.name = 'Confirmed' AND "
        missed = self.db.query(base + "b.checked_in_at IS NULL AND b.start_at <= ?", (to_text(no_show_cutoff),))
        done = self.db.query(base + "b.checked_in_at IS NOT NULL AND b.end_at <= ?", (to_text(now),))
        return [_row_to_booking(r) for r in missed], [_row_to_booking(r) for r in done]

    def set_status(self, booking_ids: list, status: str, now: datetime) -> None:
        with self.db.transaction():
            self.db.conn.executemany(
                "UPDATE bookings SET status_id = ?, updated_at = ? WHERE booking_id = ?",
                [(self.db.lookup_id("booking_statuses", status), to_text(now), i) for i in booking_ids])

    def no_show_counts(self, more_than: int) -> list:
        """People with more than this many no shows, worst first."""
        return [dict(r) for r in self.db.query(
            "SELECT u.user_id, u.university_id, u.full_name, COUNT(*) AS no_shows FROM bookings b "
            "JOIN booking_statuses s ON s.status_id = b.status_id JOIN users u ON u.user_id = b.user_id "
            "WHERE s.name = 'No show' AND u.is_active = 1 GROUP BY u.user_id HAVING COUNT(*) > ? "
            "ORDER BY no_shows DESC, u.university_id", (more_than,))]

    def no_show_count(self, user_id: int) -> int:
        return self.db.one("SELECT COUNT(*) FROM bookings b JOIN booking_statuses s USING (status_id) "
                           "WHERE s.name = 'No show' AND b.user_id = ?", (user_id,))[0]

    def no_shows_at(self, moment) -> set:
        """Resources whose booking for this moment was missed, so the room stands empty."""
        return {r[0] for r in self.db.query(
            "SELECT b.resource_id FROM bookings b JOIN booking_statuses s ON s.status_id = b.status_id "
            "WHERE s.name = 'No show' AND b.start_at <= ? AND b.end_at > ?", (to_text(moment), to_text(moment)))}

    def holding_overlaps(self, resource_id, start, end, exclude_id=None) -> list:
        """Confirmed bookings on this resource that overlap the time range."""
        sql = (_BOOKING_SELECT + " WHERE b.resource_id = ? AND s.holds_slot = 1 "
               "AND b.start_at < ? AND b.end_at > ? AND b.booking_id IS NOT ?")
        return [_row_to_booking(r) for r in self.db.query(
            sql, (resource_id, to_text(end), to_text(start), exclude_id))]

    def user_overlaps(self, user_id, start, end, exclude_id=None) -> list:
        """Confirmed bookings this person already holds in the time range."""
        sql = (_BOOKING_SELECT + " WHERE b.user_id = ? AND s.holds_slot = 1 "
               "AND b.start_at < ? AND b.end_at > ? AND b.booking_id IS NOT ?")
        return [_row_to_booking(r) for r in self.db.query(
            sql, (user_id, to_text(end), to_text(start), exclude_id))]

    def holding_on_day(self, resource_ids: list, day_start, day_end) -> list:
        """Confirmed bookings on several resources in one day. Used for the availability strips."""
        if not resource_ids:
            return []
        marks = ",".join("?" * len(resource_ids))
        sql = (_BOOKING_SELECT + f" WHERE b.resource_id IN ({marks}) AND s.holds_slot = 1 "
               "AND b.start_at < ? AND b.end_at > ?")
        return [_row_to_booking(r) for r in self.db.query(
            sql, tuple(resource_ids) + (to_text(day_end), to_text(day_start)))]


    def count_by_status(self, user_id=None) -> dict:
        """How many bookings have each status, counted by the database instead of in Python."""
        sql = ("SELECT s.name, COUNT(*) FROM bookings b JOIN booking_statuses s ON s.status_id = b.status_id"
               + (" WHERE b.user_id = ?" if user_id is not None else "") + " GROUP BY s.name")
        return {name: n for name, n in self.db.query(sql, (user_id,) if user_id is not None else ())}

    def fingerprint(self) -> tuple:
        """Changes whenever a booking is added, changed or deleted. Used to know when a cached
        report is out of date."""
        return tuple(self.db.one("SELECT COUNT(*), MAX(booking_id), MAX(updated_at) FROM bookings"))

    def all_for_analytics(self) -> list:
        """Rows for the analytics layer. Names, emails and university IDs are left out on purpose.
        user_id is only used to count how many different people booked, and is never shown."""
        return [dict(r) for r in self.db.query(
            "SELECT b.booking_id, res.name AS resource, t.name AS resource_type, d.name AS department, "
            "res.units, s.name AS status, COALESCE(c.name, 'Staff') AS course, b.user_id, "
            "b.start_at, b.end_at FROM bookings b "
            "JOIN resources res ON res.resource_id = b.resource_id "
            "JOIN resource_types t ON t.type_id = res.type_id "
            "JOIN departments d ON d.department_id = res.department_id "
            "JOIN booking_statuses s ON s.status_id = b.status_id "
            "JOIN users u ON u.user_id = b.user_id LEFT JOIN courses c ON c.course_id = u.course_id")]


class AuditRepository:
    """Records who did what to which booking, and when."""

    def __init__(self, db: Database):
        self.db = db

    def record(self, actor_id: int | None, action: str, booking_id: int, details: str, now: datetime) -> None:
        """actor_id None means the system made the change, for example an automatic no show."""
        with self.db.transaction():
            self.db.execute("INSERT INTO audit_log(actor_id, action, booking_id, details, at) "
                            "VALUES (?, ?, ?, ?, ?)", (actor_id, action, booking_id, details, to_text(now)))

    def for_booking(self, booking_id: int) -> list:
        return [dict(r) for r in self.db.query(
            "SELECT a.action, a.details, a.at, COALESCE(u.full_name, 'System') AS actor FROM audit_log a "
            "LEFT JOIN users u ON u.user_id = a.actor_id WHERE a.booking_id = ? ORDER BY a.audit_id",
            (booking_id,))]

class WaitlistRepository:
    """People waiting for a taken slot, in the order they joined."""

    _SELECT = """
        SELECT w.waitlist_id, w.user_id, w.resource_id, r.name AS reason, w.start_at, w.end_at,
               w.joined_at, w.state, w.booking_id, w.offer_expires_at, res.name AS resource_name
        FROM waitlist w
        JOIN booking_reasons r ON r.reason_id = w.reason_id
        JOIN resources res     ON res.resource_id = w.resource_id
    """

    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _entry(row) -> dict:
        entry = dict(row)
        entry["start_at"], entry["end_at"] = to_dt(row["start_at"]), to_dt(row["end_at"])
        entry["joined_at"] = to_dt(row["joined_at"])
        entry["offer_expires_at"] = to_dt(row["offer_expires_at"]) if row["offer_expires_at"] else None
        return entry

    def add(self, user_id, resource_id, reason, start, end, now) -> int:
        with self.db.transaction():
            return self.db.execute(
                "INSERT INTO waitlist(user_id, resource_id, reason_id, start_at, end_at, joined_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, resource_id, self.db.lookup_id("booking_reasons", reason), to_text(start),
                 to_text(end), to_text(now))).lastrowid

    def get(self, waitlist_id: int) -> dict | None:
        row = self.db.one(self._SELECT + " WHERE w.waitlist_id = ?", (waitlist_id,))
        return self._entry(row) if row else None

    def is_waiting(self, user_id, resource_id, start, end) -> bool:
        return self.db.one(
            "SELECT 1 FROM waitlist WHERE state = 'waiting' AND user_id = ? AND resource_id = ? "
            "AND start_at = ? AND end_at = ?", (user_id, resource_id, to_text(start), to_text(end))) is not None

    def waiting_for(self, resource_id, start, end) -> list:
        """Everyone waiting for a time that overlaps this one, first joined first."""
        return [self._entry(r) for r in self.db.query(
            self._SELECT + " WHERE w.state = 'waiting' AND w.resource_id = ? AND w.start_at < ? "
            "AND w.end_at > ? ORDER BY w.joined_at, w.waitlist_id",
            (resource_id, to_text(end), to_text(start)))]

    def waiting_by_user(self, user_id, after) -> list:
        """This person's waits for times that have not started yet, soonest first."""
        return [self._entry(r) for r in self.db.query(
            self._SELECT + " WHERE w.state = 'waiting' AND w.user_id = ? AND w.start_at > ? "
            "ORDER BY w.start_at", (user_id, to_text(after)))]

    def position(self, entry: dict) -> int:
        """Place in the queue: 1 plus everyone still waiting on the same slot who joined earlier."""
        row = self.db.one(
            "SELECT COUNT(*) FROM waitlist WHERE state = 'waiting' AND resource_id = ? AND start_at < ? "
            "AND end_at > ? AND (joined_at < ? OR (joined_at = ? AND waitlist_id < ?))",
            (entry["resource_id"], to_text(entry["end_at"]), to_text(entry["start_at"]),
             to_text(entry["joined_at"]), to_text(entry["joined_at"]), entry["waitlist_id"]))
        return row[0] + 1

    def make_offer(self, waitlist_id: int, expires, now) -> None:
        """Hold the slot for this person until expires. notified_at records when they were emailed."""
        with self.db.transaction():
            self.db.execute("UPDATE waitlist SET state = 'offered', offer_expires_at = ?, notified_at = ? "
                            "WHERE waitlist_id = ?", (to_text(expires), to_text(now), waitlist_id))

    def open_offers(self, now, user_id=None, resource_id=None, start=None, end=None) -> list:
        """Offers still waiting for an answer, optionally for one person or one slot."""
        sql, params = self._SELECT + " WHERE w.state = 'offered' AND w.offer_expires_at > ?", [to_text(now)]
        if user_id is not None:
            sql += " AND w.user_id = ?"
            params.append(user_id)
        if resource_id is not None:
            sql += " AND w.resource_id = ? AND w.start_at < ? AND w.end_at > ?"
            params += [resource_id, to_text(end), to_text(start)]
        return [self._entry(r) for r in self.db.query(sql + " ORDER BY w.offer_expires_at", tuple(params))]

    def ended_offers(self, now) -> list:
        """Offers nobody answered in time."""
        return [self._entry(r) for r in self.db.query(
            self._SELECT + " WHERE w.state = 'offered' AND w.offer_expires_at <= ?", (to_text(now),))]

    def set_state(self, waitlist_id: int, state: str, booking_id: int | None = None) -> None:
        with self.db.transaction():
            self.db.execute("UPDATE waitlist SET state = ?, booking_id = ? WHERE waitlist_id = ?",
                            (state, booking_id, waitlist_id))


class OutboxRepository:
    """Emails the system has written, newest first. Sent ones carry sent_at."""

    def __init__(self, db: Database):
        self.db = db

    def add(self, to_address: str, subject: str, body: str, now) -> int:
        with self.db.transaction():
            return self.db.execute(
                "INSERT INTO email_outbox(to_address, subject, body, created_at) VALUES (?, ?, ?, ?)",
                (to_address, subject, body, to_text(now))).lastrowid

    def mark(self, email_id: int, now, error: str | None = None) -> None:
        with self.db.transaction():
            self.db.execute("UPDATE email_outbox SET sent_at = ?, error = ? WHERE email_id = ?",
                            (None if error else to_text(now), error, email_id))

    def recent(self, limit: int = 50) -> list:
        return [dict(r) for r in self.db.query(
            "SELECT * FROM email_outbox ORDER BY created_at DESC, email_id DESC LIMIT ?", (limit,))]


class FriendRepository:
    """Who each person has added to their friends board."""

    def __init__(self, db: Database):
        self.db = db

    def add(self, user_id: int, friend_uid: str, now) -> None:
        with self.db.transaction():
            self.db.execute("INSERT OR IGNORE INTO study_friends(user_id, friend_uid, added_at) VALUES (?, ?, ?)",
                            (user_id, friend_uid, to_text(now)))

    def remove(self, user_id: int, friend_uid: str) -> None:
        with self.db.transaction():
            self.db.execute("DELETE FROM study_friends WHERE user_id = ? AND friend_uid = ?", (user_id, friend_uid))

    def added_by(self, user_id: int) -> list:
        return [r[0] for r in self.db.query(
            "SELECT friend_uid FROM study_friends WHERE user_id = ? ORDER BY added_at", (user_id,))]

    def requests_for(self, user_id: int) -> list:
        """People who added this person, that this person has not added back or declined."""
        return [(r[0], r[1]) for r in self.db.query(
            "SELECT u.university_id, u.full_name FROM study_friends theirs "
            "JOIN users me ON me.user_id = ? AND theirs.friend_uid = me.university_id "
            "JOIN users u ON u.user_id = theirs.user_id "
            "WHERE NOT EXISTS (SELECT 1 FROM study_friends mine WHERE mine.user_id = me.user_id "
            "                  AND mine.friend_uid = u.university_id) "
            "AND NOT EXISTS (SELECT 1 FROM friend_declines d WHERE d.user_id = me.user_id "
            "                AND d.requester_uid = u.university_id) "
            "ORDER BY theirs.added_at", (user_id,))]

    def decline(self, user_id: int, requester_uid: str, now) -> None:
        with self.db.transaction():
            self.db.execute("INSERT OR IGNORE INTO friend_declines(user_id, requester_uid, declined_at) VALUES (?, ?, ?)",
                            (user_id, requester_uid, to_text(now)))

    def mutual(self, user_id: int) -> list:
        """User ids of people this person added who also added them back."""
        return [r[0] for r in self.db.query(
            "SELECT u.user_id FROM study_friends mine "
            "JOIN users u ON u.university_id = mine.friend_uid "
            "JOIN users me ON me.user_id = mine.user_id "
            "JOIN study_friends theirs ON theirs.user_id = u.user_id AND theirs.friend_uid = me.university_id "
            "WHERE mine.user_id = ?", (user_id,))]


class ChatExampleRepository:
    """Sentences from real chats that ended in a booking, for the Ask Washington Space model to learn from."""

    def __init__(self, db: Database):
        self.db = db

    def add(self, text: str, resource_id: int, now) -> None:
        with self.db.transaction():
            self.db.execute("INSERT INTO chat_examples(text, resource_id, created_at) VALUES (?, ?, ?)",
                            (text[:300], resource_id, to_text(now)))

    def all(self) -> list:
        """(sentence, type of space, resource id) for every learned chat."""
        return [(r[0], r[1], r[2]) for r in self.db.query(
            "SELECT e.text, t.name, e.resource_id FROM chat_examples e "
            "JOIN resources r ON r.resource_id = e.resource_id JOIN resource_types t ON t.type_id = r.type_id "
            "ORDER BY e.example_id")]


def booking_counts(db: Database, user_id: int) -> tuple:
    """How often this person, and others on their course, booked each resource (cancelled ones left out)."""
    mine = dict(db.query(
        "SELECT b.resource_id, COUNT(*) FROM bookings b JOIN booking_statuses s ON s.status_id = b.status_id "
        "WHERE b.user_id = ? AND s.name != 'Cancelled' GROUP BY b.resource_id", (user_id,)))
    course = dict(db.query(
        "SELECT b.resource_id, COUNT(*) FROM bookings b JOIN booking_statuses s ON s.status_id = b.status_id "
        "JOIN users u ON u.user_id = b.user_id JOIN users me ON me.user_id = ? "
        "WHERE u.course_id = me.course_id AND u.user_id != me.user_id AND s.name != 'Cancelled' "
        "GROUP BY b.resource_id", (user_id,)))
    return mine, course

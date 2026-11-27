"""Data access layer. Every SQL statement in the app lives here, always with ? placeholders."""
from datetime import datetime

from werkzeug.security import generate_password_hash

from .database import Database
from .models import Booking, Resource, User, to_dt, to_text

_BOOKING_SELECT = """
    SELECT b.booking_id, b.user_id, b.resource_id, s.name AS status, r.name AS reason,
           b.start_at, b.end_at, b.notes, res.name AS resource_name,
           u.university_id, COALESCE(c.name, 'Staff') AS course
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
                   row["resource_name"], row["university_id"], row["course"])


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
            return self.db.execute(
                "INSERT INTO resources(name, type_id, department_id, location, capacity, units, accessible, "
                "audience) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (name, self.db.lookup_id("resource_types", type_name), department_id,
                 location, capacity, units, int(accessible), audience)).lastrowid

    def restrict(self, resource_id: int, department_ids: list) -> None:
        """Only students on courses in these departments may book this resource."""
        with self.db.transaction():
            self.db.conn.executemany("INSERT OR IGNORE INTO resource_access(resource_id, department_id) "
                                     "VALUES (?, ?)", [(resource_id, d) for d in department_ids])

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

    def search(self, status=None, text="", user_id=None, start=None, end=None) -> list:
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
        return [_row_to_booking(r) for r in self.db.query(sql + " ORDER BY b.start_at DESC", params)]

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


class AuditRepository:
    """Records who did what to which booking, and when."""

    def __init__(self, db: Database):
        self.db = db

    def record(self, actor_id: int, action: str, booking_id: int, details: str, now: datetime) -> None:
        with self.db.transaction():
            self.db.execute("INSERT INTO audit_log(actor_id, action, booking_id, details, at) "
                            "VALUES (?, ?, ?, ?, ?)", (actor_id, action, booking_id, details, to_text(now)))

    def for_booking(self, booking_id: int) -> list:
        return [dict(r) for r in self.db.query(
            "SELECT a.action, a.details, a.at, u.full_name AS actor FROM audit_log a "
            "JOIN users u ON u.user_id = a.actor_id WHERE a.booking_id = ? ORDER BY a.audit_id",
            (booking_id,))]
"""Plain data classes passed between layers."""
from dataclasses import dataclass
from datetime import datetime

DT_FORMAT = "%Y-%m-%d %H:%M"


def to_text(value: datetime) -> str:
    return value.strftime(DT_FORMAT)


def to_dt(value: str) -> datetime:
    return datetime.strptime(value, DT_FORMAT)


@dataclass
class User:
    user_id: int
    university_id: str
    full_name: str
    email: str
    role: str
    course: str | None = None
    department: str | None = None     # the department of the student's course. None for staff.

    @property
    def masked_id(self) -> str:
        """Show the first three characters and the last one, for example u21••••7."""
        uid = self.university_id
        return uid[:3] + "••••" + uid[-1] if len(uid) > 4 else "••••"


@dataclass
class Resource:
    resource_id: int
    name: str
    type_name: str
    department: str
    location: str
    capacity: int
    units: int = 1
    accessible: bool = True
    is_active: bool = True
    audience: str = "all"             # all, students or staff
    departments: tuple = ()           # departments whose students may book it. Empty means everyone.


@dataclass
class Booking:
    booking_id: int | None
    user_id: int
    resource_id: int
    status: str
    reason: str
    start_at: datetime
    end_at: datetime
    notes: str = ""
    resource_name: str = ""          # filled in when read from the database
    user_university_id: str = ""
    course: str = ""
    checked_in_at: datetime | None = None

    @property
    def hours(self) -> float:
        return (self.end_at - self.start_at).total_seconds() / 3600

    def overlaps(self, start: datetime, end: datetime) -> bool:
        """Two time ranges clash when each one starts before the other one ends."""
        return self.start_at < end and self.end_at > start
"""Values shared across the app, kept in one place so they are easy to change."""
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Rules:
    """Booking rules agreed with the stakeholders in the mock interviews."""
    slot_minutes: int = 30              # bookings start and end on the half hour
    min_hours: float = 1                # every booking lasts at least one hour
    max_hours: float = 2                # most resources allow two hours at most
    max_hours_by_type: dict = field(default_factory=lambda: {"Equipment": 4, "Computer lab": 1.5})
    # opening hours as (open, close) on the 24 hour clock. "default" covers every other type.
    term_hours: dict = field(default_factory=lambda: {
        "default": (0, 24), "Support session": (9, 17), "Lecture room": (8, 21)})
    vacation_hours: dict = field(default_factory=lambda: {
        "default": (8, 18), "Support session": (10, 16), "Lecture room": (9, 17)})
    max_bookings_per_resource: int = 2  # upcoming bookings one person may hold on one resource
    max_days_ahead: int = 30            # everyone except admin can book up to one month ahead
    check_in_opens_minutes: int = 15    # the card reader accepts a tap from 15 minutes before the start
    check_in_grace_minutes: int = 15    # no tap by 15 minutes after the start means a no show
    no_show_flag_limit: int = 2         # more than two no shows flags the person for the administrator
    retention_days: int = 365           # personal details are removed this long after graduation
    report_hours: tuple = (8, 18)       # analytics measures use within the working day
    underused_threshold: float = 0.30   # below 30% use counts as underused (analytics)
    min_group_size: int = 5             # smaller groups are merged in reports (privacy)

    def longest(self, type_name) -> float:
        """The longest booking allowed for this type of resource."""
        return self.max_hours_by_type.get(type_name, self.max_hours)

    def opening(self, type_name, in_term=True) -> tuple:
        """Opening hours for this type of resource, in term time or outside it."""
        table = self.term_hours if in_term else self.vacation_hours
        return table.get(type_name, table["default"])


def _rules_from_environment() -> Rules:
    """BOOKING_TEST_MODE=1 allows 15 minute bookings on the 5 minute mark, so check in can be tried quickly.
    It is off unless the environment asks for it, so everyone else keeps the agreed rules."""
    if os.environ.get("BOOKING_TEST_MODE") == "1":
        return Rules(slot_minutes=5, min_hours=0.25)
    return Rules()


@dataclass
class Settings:
    """Where the database lives and the secret key for sessions. Both can be set by environment variables."""
    database: str = field(default_factory=lambda: os.environ.get(
        "BOOKING_DB", str(Path(__file__).resolve().parent.parent / "instance" / "booking.db")))
    secret_key: str = field(default_factory=lambda: os.environ.get("BOOKING_SECRET", "dev-only-change-me"))
    # demo (ID and password) now, university (Warwick single sign on) once IT connect it
    login_mode: str = field(default_factory=lambda: os.environ.get("BOOKING_LOGIN", "demo"))
    rules: Rules = field(default_factory=_rules_from_environment)


STATUS_CONFIRMED = "Confirmed"
STATUS_COMPLETED = "Completed"
STATUS_CANCELLED = "Cancelled"
STATUS_NO_SHOW = "No show"
STATUSES = [STATUS_CONFIRMED, STATUS_COMPLETED, STATUS_CANCELLED, STATUS_NO_SHOW]

ROLES = ["student", "staff", "admin"]
AUDIENCES = ["all", "students", "staff"]       # who a resource is meant for
RESOURCE_TYPES = ["Study room", "Computer lab", "Lecture room", "Equipment", "Support session", "Group space"]
REASONS = ["Group project work", "Individual study", "Revision session", "Teaching or tutorial", "Other"]
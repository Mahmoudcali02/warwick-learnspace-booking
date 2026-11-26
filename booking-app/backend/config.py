"""Values shared across the app, kept in one place so they are easy to change."""
import os
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path

STATUS_CONFIRMED = "Confirmed"
STATUS_COMPLETED = "Completed"
STATUS_CANCELLED = "Cancelled"
STATUS_NO_SHOW = "No show"
STATUSES = [STATUS_CONFIRMED, STATUS_COMPLETED, STATUS_CANCELLED, STATUS_NO_SHOW]

ROLES = ["student", "staff", "manager", "admin"]
RESOURCE_TYPES = ["Study room", "Computer lab", "Equipment", "Support session", "Group space"]
REASONS = ["Group project work", "Individual study", "Revision session", "Teaching or tutorial", "Other"]

@dataclass(frozen=True)
class Rules:
    """Booking rules agreed with the stakeholders in the mock interviews."""
    open_time: time = time(8, 0)
    close_time: time = time(18, 0)
    slot_minutes: int = 30              # bookings start and end on the half hour
    max_duration_hours: int = 4         # one booking cannot exceed four hours
    max_bookings_per_resource: int = 2  # upcoming bookings one person may hold on one resource
    max_days_ahead: int = 28            # students can book up to four weeks ahead
    underused_threshold: float = 0.30   # below 30% use counts as underused (analytics)
    min_group_size: int = 5             # smaller groups are merged in reports (privacy)


@dataclass
class Settings:
    """Where the database lives and the secret key for sessions. Both can be set by environment variables."""
    database: str = field(default_factory=lambda: os.environ.get(
        "BOOKING_DB", str(Path(__file__).resolve().parent.parent / "instance" / "booking.db")))
    secret_key: str = field(default_factory=lambda: os.environ.get("BOOKING_SECRET", "dev-only-change-me"))
    rules: Rules = field(default_factory=Rules)
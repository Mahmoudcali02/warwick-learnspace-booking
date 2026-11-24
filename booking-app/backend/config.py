"""Values shared across the app, kept in one place so they are easy to change."""
from dataclasses import dataclass
from datetime import time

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
    weekly_hours_limit: int = 6         # fair use limit for students
    max_days_ahead: int = 28            # students can book up to four weeks ahead
    underused_threshold: float = 0.30   # below 30% use counts as underused (analytics)
    min_group_size: int = 5             # smaller groups are merged in reports (privacy)
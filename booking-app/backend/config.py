"""Values shared across the app, kept in one place so they are easy to change."""

STATUS_CONFIRMED = "Confirmed"
STATUS_COMPLETED = "Completed"
STATUS_CANCELLED = "Cancelled"
STATUS_NO_SHOW = "No show"
STATUSES = [STATUS_CONFIRMED, STATUS_COMPLETED, STATUS_CANCELLED, STATUS_NO_SHOW]

ROLES = ["student", "staff", "manager", "admin"]
RESOURCE_TYPES = ["Study room", "Computer lab", "Equipment", "Support session", "Group space"]
REASONS = ["Group project work", "Individual study", "Revision session", "Teaching or tutorial", "Other"]
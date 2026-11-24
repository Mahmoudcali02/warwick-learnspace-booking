"""Business layer. Step 4: pure rule functions. Step 5 adds the BookingService class."""
from datetime import datetime, timedelta

from .config import Rules


def check_times(start: datetime, end: datetime, rules: Rules) -> list:
    """Return every time rule the booking breaks. An empty list means it is fine."""
    if end <= start:
        return ["The end time must be after the start time."]
    errors = []
    if start.date() != end.date():
        errors.append("A booking must start and end on the same day.")
    if start.time() < rules.open_time or end.time() > rules.close_time:
        errors.append(f"Bookings must be between {rules.open_time:%H:%M} and {rules.close_time:%H:%M}.")
    if start.minute % rules.slot_minutes or end.minute % rules.slot_minutes:
        errors.append(f"Times must be on the {rules.slot_minutes} minute mark.")
    if end - start > timedelta(hours=rules.max_duration_hours):
        errors.append(f"A single booking can last at most {rules.max_duration_hours} hours.")
    return errors


def check_window(start: datetime, now: datetime, role: str, rules: Rules) -> list:
    """Nobody books in the past. Students can only book a limited number of days ahead."""
    if start < now:
        return ["Bookings cannot be made in the past."]
    if role == "student" and start > now + timedelta(days=rules.max_days_ahead):
        return [f"Students can book up to {rules.max_days_ahead} days ahead."]
    return []


def is_clash(overlapping: list, units: int) -> bool:
    """A resource with several units, such as a laptop pool, clashes only when every unit is taken."""
    return len(overlapping) >= units


def week_bounds(moment: datetime) -> tuple:
    """Monday 00:00 of that week, and the Monday after. Used for the weekly fair use limit."""
    monday = (moment - timedelta(days=moment.weekday())).replace(hour=0, minute=0)
    return monday, monday + timedelta(days=7)
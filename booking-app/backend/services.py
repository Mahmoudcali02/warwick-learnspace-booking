"""Business layer: permissions, validation, clash detection and fair use.

Routes call this layer and never touch SQL. Each rule is a small function so it can be tested alone.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Callable

from .config import STATUSES, Rules
from .models import Booking, Resource, User
from .repositories import AuditRepository, BookingRepository, ResourceRepository, UserRepository

CONFIRMED, CANCELLED = "Confirmed", "Cancelled"
STAFF_ROLES = {"staff", "admin"}
REPORT_ROLES = {"staff", "manager", "admin"}


class BookingError(Exception):
    """A booking broke one or more rules. Holds every message, not just the first."""

    def __init__(self, messages: list, alternatives=None):
        super().__init__("; ".join(messages))
        self.messages = messages
        self.alternatives = alternatives


class PermissionDenied(Exception):
    pass


@dataclass
class Alternatives:
    same_resource: list = field(default_factory=list)     # (start, end) pairs
    other_resources: list = field(default_factory=list)   # Resource objects


# Step 4: pure rule functions
def check_times(start: datetime, end: datetime, rules: Rules) -> list:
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
    if start < now:
        return ["Bookings cannot be made in the past."]
    if role == "student" and start > now + timedelta(days=rules.max_days_ahead):
        return [f"Students can book up to {rules.max_days_ahead} days ahead."]
    return []


def is_clash(overlapping: list, units: int) -> bool:
    return len(overlapping) >= units


def week_bounds(moment: datetime) -> tuple:
    monday = (moment - timedelta(days=moment.weekday())).replace(hour=0, minute=0)
    return monday, monday + timedelta(days=7)


# Step 5: permissions
def can_view_all(user: User) -> bool:
    return user.role in REPORT_ROLES


def can_delete(user: User) -> bool:
    return user.role in STAFF_ROLES


def can_view_analytics(user: User) -> bool:
    return user.role in REPORT_ROLES


def can_see_full_ids(user: User) -> bool:
    return user.role == "admin"


def can_change(user: User, booking: Booking) -> bool:
    """Staff and admins change any booking. Students change only their own."""
    return user.role in STAFF_ROLES or (user.role == "student" and booking.user_id == user.user_id)


def allowed_statuses(user: User) -> list:
    """Students may only confirm or cancel. Staff also record attendance."""
    return STATUSES if user.role in STAFF_ROLES else [CONFIRMED, CANCELLED]


# Step 5: the service class
class BookingService:
    """Receives its repositories and clock from outside (dependency injection), so tests can pass
    an in-memory database and a fixed time."""

    def __init__(self, bookings: BookingRepository, resources: ResourceRepository,
                 users: UserRepository, audit: AuditRepository, rules: Rules | None = None,
                 clock: Callable[[], datetime] = datetime.now):
        self.bookings, self.resources, self.users, self.audit = bookings, resources, users, audit
        self.rules = rules or Rules()
        self.clock = clock

    # reading
    def list_for(self, actor: User, status=None, text="") -> list:
        owner = None if can_view_all(actor) else actor.user_id
        return self.bookings.search(status=status, text=text, user_id=owner)

    def get_for(self, actor: User, booking_id: int) -> Booking:
        booking = self.bookings.get(booking_id)
        if booking is None:
            raise KeyError(booking_id)
        if not (can_view_all(actor) or booking.user_id == actor.user_id):
            raise PermissionDenied("You can only view your own bookings.")
        return booking

    # validation
    def weekly_hours(self, user_id: int, moment: datetime, exclude_id=None) -> float:
        start, end = week_bounds(moment)
        return sum(b.hours for b in self.bookings.user_overlaps(user_id, start, end, exclude_id))

    def validate(self, booking: Booking, owner: User, exclude_id=None, check_window_rule=True) -> None:
        """Run every rule and raise one BookingError holding all the problems found."""
        resource = self.resources.get(booking.resource_id)
        if resource is None or not resource.is_active:
            raise BookingError(["This resource is not available for booking."])
        errors = check_times(booking.start_at, booking.end_at, self.rules)
        if errors:
            raise BookingError(errors)
        if check_window_rule:
            errors += check_window(booking.start_at, self.clock(), owner.role, self.rules)
        if booking.status != CONFIRMED:          # cancelled or finished bookings block nothing
            if errors:
                raise BookingError(errors)
            return
        alternatives = None
        taken = self.bookings.holding_overlaps(resource.resource_id, booking.start_at, booking.end_at,
                                               exclude_id)
        if is_clash(taken, resource.units):
            spans = ", ".join(f"{b.start_at:%H:%M} to {b.end_at:%H:%M}" for b in taken)
            errors.append(f"Booking clash: {resource.name} is already booked from {spans}.")
            alternatives = self.suggest(resource, booking.start_at, booking.end_at)
        if self.bookings.user_overlaps(owner.user_id, booking.start_at, booking.end_at, exclude_id):
            errors.append("This person already has another booking at that time.")
        if owner.role == "student":
            used = self.weekly_hours(owner.user_id, booking.start_at, exclude_id)
            if used + booking.hours > self.rules.weekly_hours_limit:
                errors.append(f"Fair use limit: {used:g} of {self.rules.weekly_hours_limit} hours "
                              f"already booked this week.")
        if errors:
            raise BookingError(errors, alternatives)

    # create, update, cancel, delete
    def create(self, actor: User, booking: Booking) -> int:
        if actor.role not in STAFF_ROLES and actor.role != "student":
            raise PermissionDenied("Your role cannot create bookings.")
        if actor.role == "student" and booking.user_id != actor.user_id:
            raise PermissionDenied("Students can only book for themselves.")
        owner = self.users.get(booking.user_id)
        if owner is None:
            raise BookingError(["The person for this booking was not found."])
        booking = replace(booking, status=CONFIRMED, booking_id=None)
        self.validate(booking, owner)
        now = self.clock()
        new_id = self.bookings.add(booking, now)
        self.audit.record(actor.user_id, "create", new_id, f"{booking.start_at:%d %b %H:%M}", now)
        return new_id

    def update(self, actor: User, booking_id: int, changes: dict) -> Booking:
        current = self.get_for(actor, booking_id)
        if not can_change(actor, current):
            raise PermissionDenied("You cannot change this booking.")
        if "status" in changes and changes["status"] not in allowed_statuses(actor):
            raise PermissionDenied("Your role cannot set that status.")
        updated = replace(current, **changes)
        moved = (updated.start_at, updated.end_at, updated.resource_id) != \
                (current.start_at, current.end_at, current.resource_id)
        self.validate(updated, self.users.get(updated.user_id), exclude_id=booking_id,
                      check_window_rule=moved)
        now = self.clock()
        self.bookings.update(updated, now)
        action = "cancel" if updated.status == CANCELLED and current.status != CANCELLED else "update"
        self.audit.record(actor.user_id, action, booking_id, ", ".join(sorted(changes)), now)
        return self.bookings.get(booking_id)

    def cancel(self, actor: User, booking_id: int) -> Booking:
        return self.update(actor, booking_id, {"status": CANCELLED})

    def delete(self, actor: User, booking_id: int) -> None:
        if not can_delete(actor):
            raise PermissionDenied("Only staff and administrators can delete bookings.")
        self.get_for(actor, booking_id)
        self.bookings.delete(booking_id)
        self.audit.record(actor.user_id, "delete", booking_id, "", self.clock())

    # search and suggestions
    def held_by_resource(self, resources: list, day: datetime) -> dict:
        day_start = day.replace(hour=0, minute=0)
        held = self.bookings.holding_on_day([r.resource_id for r in resources], day_start,
                                            day_start + timedelta(days=1))
        taken = {r.resource_id: [] for r in resources}
        for b in held:
            taken[b.resource_id].append(b)
        return taken

    def is_free(self, resource: Resource, held: list, start: datetime, end: datetime) -> bool:
        return not is_clash([b for b in held if b.overlaps(start, end)], resource.units)

    def find_available(self, start, end, type_name=None, min_capacity=0, accessible_only=False) -> list:
        """Resources free for the whole period, each with an hourly availability strip."""
        candidates = self.resources.active(type_name, min_capacity, accessible_only)
        taken = self.held_by_resource(candidates, start)
        return [(r, self.hourly_strip(r, taken[r.resource_id], start))
                for r in candidates if self.is_free(r, taken[r.resource_id], start, end)]

    def hourly_strip(self, resource: Resource, held: list, day: datetime) -> list:
        strip, hour = [], day.replace(hour=self.rules.open_time.hour, minute=0)
        while hour.time() < self.rules.close_time:
            nxt = hour + timedelta(hours=1)
            strip.append({"hour": f"{hour:%H:%M}", "free": self.is_free(resource, held, hour, nxt)})
            hour = nxt
        return strip

    def suggest(self, resource: Resource, start: datetime, end: datetime, limit: int = 3) -> Alternatives:
        """Nearest free times on the same resource, plus other free resources of the same type."""
        length, step = end - start, timedelta(minutes=self.rules.slot_minutes)
        day_open = start.replace(hour=self.rules.open_time.hour, minute=self.rules.open_time.minute)
        day_close = start.replace(hour=self.rules.close_time.hour, minute=self.rules.close_time.minute)
        held = self.held_by_resource([resource], start)[resource.resource_id]
        now, slots, cursor = self.clock(), [], day_open
        while cursor + length <= day_close:
            if cursor >= now and cursor != start and self.is_free(resource, held, cursor, cursor + length):
                slots.append((cursor, cursor + length))
            cursor += step
        slots.sort(key=lambda s: abs(s[0] - start))
        others = [r for r, _ in self.find_available(start, end, resource.type_name)
                  if r.resource_id != resource.resource_id][:limit]
        return Alternatives(same_resource=slots[:limit], other_resources=others)
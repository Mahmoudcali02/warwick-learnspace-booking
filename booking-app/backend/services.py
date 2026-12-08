"""Business layer: permissions, validation, clash detection and fair use.

Routes call this layer and never touch SQL. Each rule is a small function so it can be tested alone.
"""
import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Callable

from .config import AUDIENCES, RESOURCE_TYPES, STATUSES, Rules
from .models import Booking, Resource, User
from .repositories import (AuditRepository, BookingRepository, ReferenceRepository, ResourceRepository,
                           ChatExampleRepository, FriendRepository, OutboxRepository, UserRepository,
                           WaitlistRepository, booking_counts)

CONFIRMED, CANCELLED = "Confirmed", "Cancelled"
ADMIN = "admin"
BOOKER_ROLES = {"student", "staff", "admin"}    # everyone can book for themselves
REPORT_ROLES = {"admin"}                        # the administrator also manages resources and reads reports
CLASH = "Booking clash:"                        # every clash message starts with this
WAITLIST_NOTE = "Given to you from the waitlist."
OFFER_MINUTES = 30                              # how long a freed slot is held for the person offered it


class BookingError(Exception):
    """A booking broke one or more rules. Holds every message, not just the first."""

    def __init__(self, messages: list):
        super().__init__("; ".join(messages))
        self.messages = messages


class PermissionDenied(Exception):
    pass


class InvalidInput(Exception):
    """A form had one or more problems. Holds every message, so the page can show them all."""

    def __init__(self, messages: list):
        super().__init__("; ".join(messages))
        self.messages = messages


# Step 4: pure rule functions
def check_times(start: datetime, end: datetime, rules: Rules, type_name=None, in_term=True) -> list:
    if end <= start:
        return ["The end time must be after the start time."]
    errors = []
    midnight = start.replace(hour=0, minute=0)
    opens, closes = rules.opening(type_name, in_term)
    if end > midnight + timedelta(days=1):           # ending at midnight still counts as the same day
        errors.append("A booking must start and end on the same day.")
    elif start < midnight + timedelta(hours=opens) or end > midnight + timedelta(hours=closes):
        errors.append(f"Bookings for this resource must be between {opens:02d}:00 and {closes:02d}:00.")
    if start.minute % rules.slot_minutes or end.minute % rules.slot_minutes:
        errors.append(f"Times must be on the {rules.slot_minutes} minute mark.")
    if end - start < timedelta(hours=rules.min_hours):
        errors.append(f"A booking must last at least {rules.min_hours:g} hour.")
    elif end - start > timedelta(hours=rules.longest(type_name)):
        errors.append(f"A booking for this resource can last at most {rules.longest(type_name):g} hours.")
    return errors


def check_window(start: datetime, now: datetime, role: str, rules: Rules) -> list:
    if start < now:
        return ["Bookings cannot be made in the past."]
    if role != "admin" and start > now + timedelta(days=rules.max_days_ahead):
        return [f"Bookings can be made up to {rules.max_days_ahead} days ahead."]
    return []


def is_clash(overlapping: list, units: int) -> bool:
    return len(overlapping) >= units


def only_a_clash(messages: list) -> bool:
    """True when the slot being taken is the only problem, so the person may join the waitlist."""
    return bool(messages) and all(m.startswith(CLASH) for m in messages)


def week_bounds(moment: datetime) -> tuple:
    monday = (moment - timedelta(days=moment.weekday())).replace(hour=0, minute=0)
    return monday, monday + timedelta(days=7)


# Step 5: permissions (updated after the stakeholder interview)
def can_view_all(user: User) -> bool:
    """Only the administrator sees individual records belonging to other people."""
    return user.role == ADMIN


def can_delete(user: User) -> bool:
    return user.role == ADMIN


def can_view_analytics(user: User) -> bool:
    return user.role in REPORT_ROLES


def can_see_full_ids(user: User) -> bool:
    return user.role == ADMIN


def access_problem(user: User, resource: Resource) -> str | None:
    """Why this person may not book this resource, or None when they may.
    The administrator may book anything."""
    if user.role == ADMIN:
        return None
    if resource.audience == "staff" and user.role != "staff":
        return "This resource is for staff only."
    if resource.audience == "students" and user.role != "student":
        return "This resource is for students only."
    if user.role == "student" and resource.departments and user.department not in resource.departments:
        return f"This resource is only for students in {', '.join(resource.departments)}."
    return None


def can_change(user: User, booking: Booking) -> bool:
    """The administrator changes any booking. Everyone else changes only their own."""
    return user.role == ADMIN or booking.user_id == user.user_id


def allowed_statuses(user: User) -> list:
    """Only the administrator records attendance. Everyone else may only confirm or cancel."""
    return STATUSES if user.role == ADMIN else [CONFIRMED, CANCELLED]


# admin: resources
class ResourceService:
    """Lets the administrator add, change and take resources out of use without touching code."""

    def __init__(self, resources: ResourceRepository, refs: ReferenceRepository, bookings: BookingRepository,
                 clock: Callable[[], datetime] = datetime.now):
        self.resources, self.refs, self.bookings, self.clock = resources, refs, bookings, clock

    @staticmethod
    def _admin_only(actor: User) -> None:
        if actor.role != ADMIN:
            raise PermissionDenied("Only the administrator manages resources.")

    def clean(self, data: dict, resource_id=None) -> dict:
        """Check every field of the form and return tidy values, or raise InvalidInput with all problems."""
        errors, departments = [], self.refs.departments()
        name = str(data.get("name", "")).strip()
        if not name:
            errors.append("Please enter a name.")
        else:
            same = self.resources.by_name(name)
            if same and same.resource_id != resource_id:
                errors.append(f"Another resource is already called {name}.")
        location = str(data.get("location", "")).strip()
        if not location:
            errors.append("Please enter a location.")
        capacity, units = str(data.get("capacity", "")).strip(), str(data.get("units", "1")).strip()
        if not capacity.isdigit() or int(capacity) < 1:
            errors.append("Capacity must be a whole number of 1 or more.")
        if not units.isdigit() or not 1 <= int(units) <= 50:
            errors.append("Units must be a whole number from 1 to 50.")
        if data.get("type_name") not in RESOURCE_TYPES:
            errors.append("Please choose a resource type from the list.")
        if data.get("audience") not in AUDIENCES:
            errors.append("Please choose who the resource is for.")
        if data.get("department") not in departments:
            errors.append("Please choose a department from the list.")
        chosen = list(data.get("departments") or [])
        if any(d not in departments for d in chosen):
            errors.append("Please choose departments from the list.")
        if errors:
            raise InvalidInput(errors)
        return {"name": name, "type_name": data["type_name"], "department_id": departments[data["department"]],
                "location": location, "capacity": int(capacity), "units": int(units),
                "accessible": bool(data.get("accessible")), "audience": data["audience"],
                "access": [departments[d] for d in chosen]}

    def save(self, actor: User, data: dict, resource_id=None) -> int:
        """Add a new resource, or change one when resource_id is given. Returns its id."""
        self._admin_only(actor)
        v = self.clean(data, resource_id)
        fields = (v["name"], v["type_name"], v["department_id"], v["location"], v["capacity"], v["units"],
                  v["accessible"], v["audience"])
        if resource_id is None:
            resource_id = self.resources.add(*fields)
        else:
            self.resources.update(resource_id, *fields)
        self.resources.set_access(resource_id, v["access"])
        return resource_id

    def set_active(self, actor: User, resource_id: int, active: bool) -> int:
        """Take a resource out of use or bring it back. Returns how many upcoming bookings still use it,
        so the administrator knows who to contact."""
        self._admin_only(actor)
        self.resources.set_active(resource_id, active)
        upcoming = self.bookings.search(status=CONFIRMED, start=self.clock())
        return len([b for b in upcoming if b.resource_id == resource_id])


# data retention
class RetentionService:
    """Removes personal details one year after graduation (stakeholder interview, UK GDPR storage
    limitation). The admin can run it from the bookings page, and on a server a daily scheduled
    job would run the command: flask --app run retention"""

    def __init__(self, users: UserRepository, rules: Rules | None = None,
                 clock: Callable[[], datetime] = datetime.now):
        self.users, self.rules, self.clock = users, rules or Rules(), clock

    def due(self) -> list:
        graduated_by = self.clock().date() - timedelta(days=self.rules.retention_days)
        return self.users.due_for_anonymising(graduated_by)

    def run(self) -> list:
        """Anonymise everyone who is due. Returns their user ids."""
        due, now = self.due(), self.clock()
        for user_id in due:
            self.users.anonymise(user_id, now)
        return due


# Step 5: the service class
class BookingService:
    """Receives its repositories and clock from outside (dependency injection), so tests can pass
    an in-memory database and a fixed time."""

    def __init__(self, bookings: BookingRepository, resources: ResourceRepository,
                 users: UserRepository, audit: AuditRepository, rules: Rules | None = None,
                 clock: Callable[[], datetime] = datetime.now, term: tuple | None = None):
        self.bookings, self.resources, self.users, self.audit = bookings, resources, users, audit
        self.rules = rules or Rules()
        self.clock = clock
        self.term = term                     # (first day, last day) of term. None means always term time.
        self.waitlist = WaitlistRepository(bookings.db)
        self.outbox = OutboxRepository(bookings.db)
        self.friends = FriendRepository(bookings.db)
        self.examples = ChatExampleRepository(bookings.db)
        self.handed_over = []                # waitlist offers the last change made
        self.site_url = ""                   # start of the links in emails, set from the request
        self.mailer = None                   # sends an email when a mail server is set up (mail.py)

    def in_term(self, moment: datetime) -> bool:
        return self.term is None or self.term[0] <= moment.date() <= self.term[1]

    # reading
    def list_for(self, actor: User, status=None, text="", oldest_first=False) -> list:
        owner = None if can_view_all(actor) else actor.user_id
        return self.bookings.search(status=status, text=text, user_id=owner, oldest_first=oldest_first)

    def get_for(self, actor: User, booking_id: int) -> Booking:
        booking = self.bookings.get(booking_id)
        if booking is None:
            raise KeyError(booking_id)
        if not (can_view_all(actor) or booking.user_id == actor.user_id):
            raise PermissionDenied("You can only view your own bookings.")
        return booking

    # validation
    def upcoming_on_resource(self, user_id: int, resource_id: int, exclude_id=None) -> int:
        """How many confirmed future bookings this person holds on this resource."""
        upcoming = self.bookings.search(status=CONFIRMED, user_id=user_id, start=self.clock())
        return len([b for b in upcoming if b.resource_id == resource_id and b.booking_id != exclude_id])

    def validate(self, booking: Booking, owner: User, exclude_id=None, check_window_rule=True) -> None:
        """Run every rule and raise one BookingError holding all the problems found."""
        resource = self.resources.get(booking.resource_id)
        if resource is None or not resource.is_active:
            raise BookingError(["This resource is not available for booking."])
        problem = access_problem(owner, resource)
        if problem:
            raise BookingError([problem])
        errors = check_times(booking.start_at, booking.end_at, self.rules, resource.type_name,
                             self.in_term(booking.start_at))
        if errors:
            raise BookingError(errors)
        if check_window_rule:
            errors += check_window(booking.start_at, self.clock(), owner.role, self.rules)
        if booking.status != CONFIRMED:          # cancelled or finished bookings block nothing
            if errors:
                raise BookingError(errors)
            return
        taken = self.bookings.holding_overlaps(resource.resource_id, booking.start_at, booking.end_at,
                                               exclude_id)
        offered = self.waitlist.open_offers(self.clock(), resource_id=resource.resource_id,
                                            start=booking.start_at, end=booking.end_at)
        offered = [o for o in offered if o["user_id"] != owner.user_id]     # your own offer never blocks you
        if is_clash(taken, resource.units):
            spans = ", ".join(f"{b.start_at:%H:%M} to {b.end_at:%H:%M}" for b in taken)
            errors.append(f"{CLASH} {resource.name} is already booked from {spans}.")
        elif is_clash(taken + offered, resource.units):
            until = min(o["offer_expires_at"] for o in offered)
            errors.append(f"{CLASH} {resource.name} is being offered to someone on the waitlist until "
                          f"{until:%H:%M}. If they do not take it, you can book it then.")
        if self.bookings.user_overlaps(owner.user_id, booking.start_at, booking.end_at, exclude_id):
            errors.append("This person already has another booking at that time.")
        if owner.role != "admin":
            held = self.upcoming_on_resource(owner.user_id, resource.resource_id, exclude_id)
            if held >= self.rules.max_bookings_per_resource:
                errors.append(f"Booking limit: you already hold {held} upcoming bookings for {resource.name}. "
                              f"The limit is {self.rules.max_bookings_per_resource} per resource.")
        if errors:
            raise BookingError(errors)

    # create, update, cancel, delete
    def create(self, actor: User, booking: Booking) -> int:
        if actor.role not in BOOKER_ROLES:
            raise PermissionDenied("Your role cannot create bookings.")
        if booking.user_id != actor.user_id:
            raise PermissionDenied("You can only make bookings for yourself.")
        owner = self.users.get(booking.user_id)
        if owner is None:
            raise BookingError(["The person for this booking was not found."])
        booking = replace(booking, status=CONFIRMED, booking_id=None)
        # the clash check and the save run under one write lock, so two people pressing Book
        # at the same moment are handled one after the other and the second one sees the clash
        with self.bookings.db.transaction(immediate=True):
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
        with self.bookings.db.transaction(immediate=True):     # same lock as create
            self.validate(updated, self.users.get(updated.user_id), exclude_id=booking_id,
                          check_window_rule=moved)
            now = self.clock()
            self.bookings.update(updated, now)
            action = "cancel" if updated.status == CANCELLED and current.status != CANCELLED else "update"
            self.audit.record(actor.user_id, action, booking_id, ", ".join(sorted(changes)), now)
            released = current.status == CONFIRMED and (updated.status != CONFIRMED or moved)
            self.handed_over = self.hand_over(current, now) if released else []
        return self.bookings.get(booking_id)

    def cancel(self, actor: User, booking_id: int) -> Booking:
        return self.update(actor, booking_id, {"status": CANCELLED})

    def delete(self, actor: User, booking_id: int) -> None:
        if not can_delete(actor):
            raise PermissionDenied("Only the administrator can delete bookings.")
        current = self.get_for(actor, booking_id)
        with self.bookings.db.transaction(immediate=True):
            now = self.clock()
            self.bookings.delete(booking_id)
            self.audit.record(actor.user_id, "delete", booking_id, "", now)
            self.handed_over = self.hand_over(current, now) if current.status == CONFIRMED else []

    # profile
    def profile_summary(self, user: User) -> dict:
        """The person's own booking record and when their personal details will be removed."""
        mine, now = self.bookings.search(user_id=user.user_id), self.clock()
        counts = {s: sum(1 for b in mine if b.status == s) for s in STATUSES}
        finished = counts["Completed"] + counts["No show"]
        graduated_on = self.users.graduated_on(user.user_id)
        return {
            "total": len(mine), "counts": counts,
            "upcoming_hours": sum(b.hours for b in mine if b.status == CONFIRMED and b.start_at >= now),
            "attendance": round(counts["Completed"] / finished * 100) if finished else None,
            "no_shows": counts["No show"], "flag_limit": self.rules.no_show_flag_limit,
            "graduated_on": graduated_on,
            "removal_on": graduated_on + timedelta(days=self.rules.retention_days) if graduated_on else None,
        }

    # study summary and friends board
    def study_summary(self, user: User) -> dict:
        """Hours studied, when, where and the weekly streak. Only bookings the person checked in to
        count (they end as Completed), so booking a room and not turning up adds nothing."""
        done = self.bookings.search(status="Completed", user_id=user.user_id)
        now = self.clock()
        this_month = [b for b in done if (b.start_at.year, b.start_at.month) == (now.year, now.month)]
        last = (now.replace(day=1) - timedelta(days=1))
        last_month = [b for b in done if (b.start_at.year, b.start_at.month) == (last.year, last.month)]
        when, where = {}, {}
        for b in done:
            part = "morning" if b.start_at.hour < 12 else "afternoon" if b.start_at.hour < 17 else "evening"
            key = f"{b.start_at:%A} {part}s"
            when[key] = when.get(key, 0) + b.hours
            where[b.resource_name] = where.get(b.resource_name, 0) + b.hours
        monday = lambda moment: (moment - timedelta(days=moment.weekday())).date()
        weeks = {monday(b.start_at) for b in done}
        week = monday(now) if monday(now) in weeks else monday(now) - timedelta(days=7)
        streak = 0
        while week in weeks:
            streak, week = streak + 1, week - timedelta(days=7)
        best = run = 0
        for w in sorted(weeks):
            run = run + 1 if w - timedelta(days=7) in weeks else 1
            best = max(best, run)
        booked = [b for b in self.bookings.search(user_id=user.user_id)
                  if b.status != CANCELLED and (b.start_at.year, b.start_at.month) == (now.year, now.month)]
        return {
            "booked_hours_month": sum(b.hours for b in booked),
            "hours_month": sum(b.hours for b in this_month), "sessions_month": len(this_month),
            "hours_last_month": sum(b.hours for b in last_month), "hours_total": sum(b.hours for b in done),
            "usually": max(when, key=when.get) if when else None,
            "favourite_room": max(where, key=where.get) if where else None,
            "streak_weeks": streak, "best_streak": best, "month_name": f"{now:%B}",
        }

    def add_friend(self, user: User, university_id: str) -> str:
        """Saves the ID as typed. The same answer is given whether or not the ID exists."""
        friend = (university_id or "").strip().lower()[:20]
        if not friend:
            raise InvalidInput(["Please enter a university ID."])
        if friend == user.university_id.lower():
            raise InvalidInput(["That is your own ID."])
        self.friends.add(user.user_id, friend, self.clock())
        return "Saved. They will appear on your board once they add you back."

    def friend_requests(self, user: User) -> list:
        """Students who added this person and are waiting for an answer."""
        return [{"university_id": uid, "name": name} for uid, name in self.friends.requests_for(user.user_id)]

    def accept_friend(self, user: User, university_id: str) -> None:
        """Yes: add them back, so both appear on each other's board. Only real requests count."""
        uid = (university_id or "").strip().lower()
        if any(r["university_id"].lower() == uid for r in self.friend_requests(user)):
            self.friends.add(user.user_id, uid, self.clock())

    def decline_friend(self, user: User, university_id: str) -> None:
        """No: hide the request. The sender is not told, so it never becomes awkward."""
        self.friends.decline(user.user_id, (university_id or "").strip().lower(), self.clock())

    def remove_friend(self, user: User, university_id: str) -> None:
        self.friends.remove(user.user_id, (university_id or "").strip().lower())

    def friends_board(self, user: User) -> dict:
        """You and the friends who added you back, most hours this month first."""
        people = [user] + [self.users.get(uid) for uid in self.friends.mutual(user.user_id)]
        board = []
        for person in people:
            s = self.study_summary(person)
            board.append({"name": person.full_name, "university_id": person.university_id, "is_me": person is user,
                          "hours_month": s["hours_month"], "streak_weeks": s["streak_weeks"]})
        board.sort(key=lambda row: (-row["hours_month"], -row["streak_weeks"], row["name"]))
        friends = {p.university_id.lower() for p in people[1:]}
        return {"board": board, "waiting": [uid for uid in self.friends.added_by(user.user_id) if uid not in friends],
                "friends": sorted(friends)}

    def my_bookings(self, user: User) -> list:
        """Only this person's own bookings, even for the administrator. Used for Download my data."""
        return self.bookings.search(user_id=user.user_id)

    # waitlist
    def join_waitlist(self, actor: User, resource_id: int, start: datetime, end: datetime, reason: str) -> int:
        """Wait for a slot that is taken. Every other booking rule must already pass, so the slot
        can be handed over without surprises when it frees up."""
        if actor.role not in BOOKER_ROLES:
            raise PermissionDenied("Your role cannot create bookings.")
        wanted = Booking(None, actor.user_id, resource_id, CONFIRMED, reason, start, end)
        with self.bookings.db.transaction(immediate=True):
            try:
                self.validate(wanted, actor)
            except BookingError as err:
                if not only_a_clash(err.messages):
                    raise BookingError([m for m in err.messages if not m.startswith(CLASH)]) from None
            else:
                raise BookingError(["This time is free, so you can book it straight away."])
            if self.waitlist.is_waiting(actor.user_id, resource_id, start, end):
                raise BookingError(["You are already on the waitlist for this time."])
            return self.waitlist.add(actor.user_id, resource_id, reason, start, end, self.clock())

    def my_waitlist(self, user: User) -> list:
        """This person's waits that have not started yet, each with its place in the queue."""
        entries = self.waitlist.waiting_by_user(user.user_id, self.clock())
        for entry in entries:
            entry["position"] = self.waitlist.position(entry)
        return entries

    def waitlist_position(self, waitlist_id: int) -> int:
        return self.waitlist.position(self.waitlist.get(waitlist_id))

    def leave_waitlist(self, actor: User, waitlist_id: int) -> None:
        entry = self.waitlist.get(waitlist_id)
        if entry is None or entry["state"] != "waiting":
            raise KeyError(waitlist_id)
        if entry["user_id"] != actor.user_id and actor.role != ADMIN:
            raise PermissionDenied("You can only leave your own place on the waitlist.")
        self.waitlist.set_state(waitlist_id, "left")

    def hand_over(self, freed: Booking, now: datetime) -> list:
        """Offer a freed slot to the first person waiting who the rules still allow (anyone who has
        since booked something else at that time is skipped and keeps their place). The slot is held
        for them for 30 minutes, or until the start if that is sooner, and they are emailed.
        Runs inside the caller's write lock. Returns the waitlist ids offered."""
        for entry in self.waitlist.waiting_for(freed.resource_id, freed.start_at, freed.end_at):
            if entry["start_at"] <= now:
                continue
            booking = Booking(None, entry["user_id"], entry["resource_id"], CONFIRMED, entry["reason"],
                              entry["start_at"], entry["end_at"], WAITLIST_NOTE)
            try:
                self.validate(booking, self.users.get(entry["user_id"]))
            except BookingError:
                continue
            expires = min(now + timedelta(minutes=OFFER_MINUTES), entry["start_at"])
            self.waitlist.make_offer(entry["waitlist_id"], expires, now)
            self._email_offer(entry, expires, now)
            return [entry["waitlist_id"]]
        return []

    def my_offers(self, user: User) -> list:
        """Slots being held for this person right now, waiting for their answer."""
        return self.waitlist.open_offers(self.clock(), user_id=user.user_id)

    def _open_offer(self, actor: User, waitlist_id: int) -> dict:
        entry = self.waitlist.get(waitlist_id)
        if entry is None:
            raise KeyError(waitlist_id)
        if entry["user_id"] != actor.user_id:
            raise PermissionDenied("This offer was made to someone else.")
        if entry["state"] != "offered" or entry["offer_expires_at"] <= self.clock():
            raise BookingError(["This offer has ended."])
        return entry

    def accept_offer(self, actor: User, waitlist_id: int) -> Booking:
        """Yes please: the held slot becomes a confirmed booking."""
        with self.bookings.db.transaction(immediate=True):
            entry, now = self._open_offer(actor, waitlist_id), self.clock()
            booking = Booking(None, actor.user_id, entry["resource_id"], CONFIRMED, entry["reason"],
                              entry["start_at"], entry["end_at"], WAITLIST_NOTE)
            self.validate(booking, actor)
            new_id = self.bookings.add(booking, now)
            self.waitlist.set_state(waitlist_id, "booked", new_id)
            self.audit.record(actor.user_id, "create", new_id, "accepted from the waitlist", now)
        return self.bookings.get(new_id)

    def decline_offer(self, actor: User, waitlist_id: int) -> None:
        """No thanks: the slot goes to the next person waiting."""
        with self.bookings.db.transaction(immediate=True):
            entry = self._open_offer(actor, waitlist_id)
            self.waitlist.set_state(waitlist_id, "declined")
            self.hand_over(self._slot_of(entry), self.clock())

    def end_old_offers(self) -> int:
        """Offers nobody answered in time pass to the next person. Runs before each page."""
        ended = self.waitlist.ended_offers(self.clock())
        if ended:
            with self.bookings.db.transaction(immediate=True):
                for entry in ended:
                    self.waitlist.set_state(entry["waitlist_id"], "expired")
                    self.hand_over(self._slot_of(entry), self.clock())
        return len(ended)

    @staticmethod
    def _slot_of(entry: dict) -> Booking:
        return Booking(None, entry["user_id"], entry["resource_id"], CANCELLED, entry["reason"],
                       entry["start_at"], entry["end_at"])

    def _email_offer(self, entry: dict, expires: datetime, now: datetime) -> None:
        person = self.users.get(entry["user_id"])
        link = f"{self.site_url}/waitlist/{entry['waitlist_id']}/offer"
        when = f"{entry['start_at']:%a %d %b %H:%M} to {entry['end_at']:%H:%M}"
        subject = f"{entry['resource_name']} is free for you: {when}"
        body = (f"Hello {person.full_name},\n\n"
                f"Good news. {entry['resource_name']}, {when}, came free and is free for you.\n"
                f"We are holding it for you until {expires:%H:%M}. After that it goes to the next person waiting.\n\n"
                f"Do you still want it? Accept or say no thanks here:\n{link}\n\n"
                "You will also see this offer at the top of the page next time you open Washington Space.\n\nWashington Space")
        email_id = self.outbox.add(person.email, subject, body, now)
        if self.mailer:
            try:
                self.mailer(person.email, subject, body)
                self.outbox.mark(email_id, now)
            except Exception as err:               # a mail problem must never stop a booking change
                self.outbox.mark(email_id, now, error=str(err)[:200])

    # check in by card tap, automatic no shows and flags
    def check_in_window(self, booking: Booking) -> tuple:
        return (booking.start_at - timedelta(minutes=self.rules.check_in_opens_minutes),
                booking.start_at + timedelta(minutes=self.rules.check_in_grace_minutes))

    def can_check_in_now(self, user: User, booking: Booking) -> bool:
        """Used by the page to decide whether to show the Tap card button."""
        opens, closes = self.check_in_window(booking)
        return (booking.user_id == user.user_id and booking.status == CONFIRMED
                and booking.checked_in_at is None and opens <= self.clock() <= closes)

    def check_in(self, actor: User, booking_id: int) -> Booking:
        """Record a card tap. In the prototype the Tap card button stands in for the card reader,
        which would call this same method with the card holder's account."""
        booking = self.bookings.get(booking_id)
        if booking is None:
            raise KeyError(booking_id)
        if booking.user_id != actor.user_id:
            raise PermissionDenied("Only the person who made the booking can check in.")
        if booking.status != CONFIRMED:
            raise BookingError(["Only a confirmed booking can be checked in."])
        if booking.checked_in_at:
            raise BookingError([f"Already checked in at {booking.checked_in_at:%H:%M}."])
        now, (opens, closes) = self.clock(), self.check_in_window(booking)
        if now < opens:
            raise BookingError([f"Check in opens at {opens:%H:%M}."])
        if now > closes:
            raise BookingError([f"Check in closed at {closes:%H:%M}."])
        self.bookings.check_in(booking_id, now)
        self.audit.record(actor.user_id, "check_in", booking_id, f"{now:%H:%M}", now)
        return self.bookings.get(booking_id)

    def check_in_by_room(self, actor: User, resource_id: int) -> Booking:
        """The QR code on the door. Finds this person's booking for this room that is open for
        check in right now and checks it in. Clear messages for every other case."""
        resource = self.resources.get(resource_id)
        if resource is None:
            raise KeyError(resource_id)
        now = self.clock()
        mine = [b for b in self.bookings.search(status=CONFIRMED, user_id=actor.user_id)
                if b.resource_id == resource_id and b.end_at > now]
        for booking in sorted(mine, key=lambda b: b.start_at):
            opens, closes = self.check_in_window(booking)
            if booking.checked_in_at:
                raise BookingError([f"Already checked in at {booking.checked_in_at:%H:%M}."])
            if opens <= now <= closes:
                return self.check_in(actor, booking.booking_id)
            if now < opens and booking.start_at.date() == now.date():
                raise BookingError([f"Check in for your {booking.start_at:%H:%M} booking opens at {opens:%H:%M}."])
        raise BookingError([f"You have no booking for {resource.name} at the moment."])

    def close_past_bookings(self) -> dict:
        """No tap by the end of the grace period makes a no show. A checked in booking that has
        ended is completed. Runs before each page, so statuses are always up to date."""
        now = self.clock()
        cutoff = now - timedelta(minutes=self.rules.check_in_grace_minutes)
        missed, done = self.bookings.confirmed_needing_close(cutoff, now)
        for ids, status, action in (([b.booking_id for b in missed], "No show", "no_show"),
                                    ([b.booking_id for b in done], "Completed", "complete")):
            if ids:
                self.bookings.set_status(ids, status, now)
                for booking_id in ids:
                    self.audit.record(None, action, booking_id, "automatic", now)
        return {"no_show": len(missed), "completed": len(done)}

    def no_show_count(self, user_id: int) -> int:
        return self.bookings.no_show_count(user_id)

    def flagged_users(self) -> list:
        """People with more than the allowed number of no shows. Shown to the administrator only."""
        return self.bookings.no_show_counts(self.rules.no_show_flag_limit)

    # search
    def held_by_resource(self, resources: list, day: datetime) -> dict:
        day_start = day.replace(hour=0, minute=0)
        held = self.bookings.holding_on_day([r.resource_id for r in resources], day_start,
                                            day_start + timedelta(days=1))
        taken = {r.resource_id: [] for r in resources}
        for b in held:
            taken[b.resource_id].append(b)
        return taken

    # Ask Washington Space
    def assistant_model(self):
        """The model trained on this Washington Space's rooms, rules and learned chats. Retrains when they change."""
        from .nlu import get_model
        return get_model(self.resources.all(), self.rules, self.examples.all())

    def learn_from_chat(self, user: User, text: str, resource_id: int) -> None:
        """A chat that ended in a booking becomes a training sentence. Who typed it is not kept."""
        if text and self.resources.get(resource_id):
            self.examples.add(text, resource_id, self.clock())

    THANKS = ("Thanks. I can help you book a space or answer questions about the booking rules. "
              "For example: quiet room for 4 tomorrow 2 to 4.")
    GREETING = re.compile(r"^\W*(hi+|hello|hey+|hiya|good (morning|afternoon|evening)|who are you|what can you do|help)\b", re.I)

    HELLO = ("Hi! Tell me what you need, for example: quiet room for 4 tomorrow 2 to 4. You can also ask me "
             "about the rules, like how long you can book for or what happens if you do not turn up.")

    # "analyse the admin data", "give me insights on bookings": a words check, then a totals only summary
    ANALYSE = re.compile(r"\b(analy[sz]e|analysis|insights?|statistics|stats|trends?|report)\b", re.I)
    ABOUT_DATA = re.compile(r"\b(admin|data|bookings?|usage|no[ -]?shows?|utili[sz]ation|analytics|demand)\b", re.I)

    # a university ID, or words asking about a person or an account. The chat never answers these.
    PERSON_LOOKUP = re.compile(
        r"\bu\d{7}\b|\b(username|user ?name|user id|(student|university|uni|warwick) (id|number)s?|"
        r"(analy[sz]e|check|show|find|get|tell me about|who is) (a |the |this |that |my )?(student|person|user|account)s?\b|look ?up (a |the )?(student|user|person|account)|"
        r"find (a |the )?(student|user|person|account)|(email|account) of|bookings? of)\b|@", re.I)
    # asking for a booking for someone else. A booking is only ever made for the signed in person.
    FOR_SOMEONE = re.compile(
        r"\bon behalf of\b|"
        r"\b(book|reserve|get)\b[^.?!]*\bfor (my |a |the )?(friends?|colleagues?|lecturers?|tutors?|teachers?|managers?|boss|"
        r"students?|someone|somebody|him|her|another (person|student|user))\b|"
        r"\b(book|reserve|get)\s+(my |a |the )?(friends?|colleagues?|lecturers?|tutors?|teachers?|managers?|boss|students?|"
        r"someone|somebody|him|her|them)\s+(a|an|the|some)\b|"
        r"\b(book|reserve|get)\b[^.?!]*\bu\d{7}\b", re.I)
    NAMED_PERSON = re.compile(r"\b(?:book|reserve|get)\b[^.?!]*\bfor ([A-Z][a-z]{2,})\b|"
                              r"\b(?:book|reserve|get)\s+([A-Z][a-z]{2,})\s+(?:a|an|the)\b")
    NOT_NAMES = {"Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "Today", "Tomorrow",
                 "Tonight", "January", "February", "March", "April", "May", "June", "July", "August", "September",
                 "October", "November", "December"}
    NOT_FOR_YOU = ("I can only book a space for you, the person signed in. Nobody can book for someone else, and that "
                   "includes staff and administrators, so the person who will use the space needs to book it themselves. "
                   "Tell me what you need for yourself.")
    NO_PEOPLE = ("I cannot look up, confirm or describe any person or account, including whether an ID exists. "
                 "I only share totals. Ask me about bookings, no shows or demand, or tell me what space you need.")

    ANALYSE_HELP = ("I can analyse booking totals only, never a person. Administrators can ask, for example, "
                    "analyse the admin data, or which spaces have the most no shows. Students can ask about rules or "
                    "tell me what space they need.")

    def _admin_summary(self, user: User, answer: dict) -> dict:
        """Totals only: counts, rates, trends and groups. Never a named person. Administrators only."""
        from . import analytics as an
        answer.update(kind="answer", source="Admin analytics, totals only")
        if user.role != "admin":
            answer["reply"] = "Booking analytics are for administrators only."
            return answer
        db, today = self.bookings.db, self.clock().date()
        term_start = date.fromisoformat(db.get_meta("term_start", (today - timedelta(weeks=6)).isoformat()))
        term_end = date.fromisoformat(db.get_meta("term_end", (today + timedelta(weeks=4)).isoformat()))
        start, end = term_start, term_end                       # the whole term, so bookings still to come count too
        frame = an.in_period(an.to_frame(self.bookings.all_for_analytics()), start, end)
        k = an.kpis(frame)
        if not k["total"]:
            answer["reply"] = f"There are no bookings from {start:%d %b} to {end:%d %b} yet, so there is nothing to analyse."
            return answer
        parts = [f"From {start:%d %b} to {end:%d %b} there were {k['total']} bookings. {k['cancellation_rate']:.0%} were "
                 f"cancelled and {k['no_show_rate']:.0%} of finished bookings were no shows, with {k['upcoming']} still to come."]
        top = an.most_booked(frame, 3)
        parts.append("Most booked: " + ", ".join(f"{r.resource} ({r.bookings})" for r in top.itertuples()) + ".")
        shows = an.no_shows_by_type(frame)
        if not shows.empty:
            worst = shows.iloc[0]
            parts.append(f"{worst['resource_type']} has the highest no show rate at {worst['no_show_rate']:.0%}.")
        weeks = an.weekly_trend(frame, term_start)
        if not weeks.empty:
            peak = weeks.loc[weeks["bookings"].idxmax()]
            parts.append(f"Week {int(peak['week'])} was the busiest week with {int(peak['bookings'])} bookings.")
        util = an.utilisation(frame, self.resources.active(), start, end, self.rules)
        low = list(util[util["band"] == "Underused"]["resource"].head(3)) if not util.empty else []
        if low:
            parts.append("Least used spaces: " + ", ".join(low) + ".")
        fair = an.course_fairness(frame, ReferenceRepository(db).courses(), self.rules.min_group_size)
        high, under = list(fair[fair["flag"] == "High demand"]["course"]), list(fair[fair["flag"] == "Under served"]["course"])
        if high or under:
            parts.append("Course groups booking more than their share: " + (", ".join(high) or "none")
                         + ". Booking less than their share: " + (", ".join(under) or "none") + ".")
        parts.append("This uses totals only and never shows any named person.")
        answer["reply"] = " ".join(parts)
        return answer

    SHARED_ROOM = re.compile(r"\b(me|myself|i)\b[^.?!]*\b(friends?|colleagues?|classmates?)\b|"
                             r"\b(friends?|colleagues?|classmates?)\b[^.?!]*\b(me|myself)\b", re.I)
    SHARED_NOTE = "This will be booked under your name only, so your friend does not get a booking of their own. "

    def ask(self, user: User, text: str, previous: dict | None = None, ai=None) -> dict:
        """Answers a typed message. When the person says a friend will share the space, the reply says the
        booking is in their name only."""
        answer = self._ask(user, text, previous, ai)
        if text and self.SHARED_ROOM.search(text) and answer.get("reply") and answer.get("kind") != "answer":
            answer["reply"] = self.SHARED_NOTE + answer["reply"]
        return answer

    def _ask(self, user: User, text: str, previous: dict | None = None, ai=None) -> dict:
        """Answers a typed message. Requests for a space get rooms that are really free for this person
        (availability, access and clashes come from the same checks as everything else). Questions get
        the matching rule or room details. Greetings get a short hello."""
        from .assistant import merge, understand
        from .nlu import room_facts
        now = self.clock()
        found = understand(text, now.date(), ai) if text else {}
        answer = {"criteria": dict(previous or {}), "results": [], "alternatives": [], "start": None, "end": None,
                  "kind": "rooms", "source": None}
        found_name = self.NAMED_PERSON.search(text or "")
        name = (found_name.group(1) or found_name.group(2)) if found_name else None
        if text and (self.FOR_SOMEONE.search(text) or (name and name not in self.NOT_NAMES)):
            answer.update(kind="answer", source="Booking rules", reply=self.NOT_FOR_YOU)
            return answer
        if text and self.PERSON_LOOKUP.search(text):
            answer.update(kind="answer", source="Privacy", reply=self.NO_PEOPLE)
            return answer
        if text and self.ANALYSE.search(text) and self.ABOUT_DATA.search(text):
            return self._admin_summary(user, answer)
        if text and self.ANALYSE.search(text) and not found:
            answer.update(kind="answer", source="Admin analytics, totals only", reply=self.ANALYSE_HELP)
            return answer
        reading = self.assistant_model().read(text) if text else None
        has_slots = any(k in found for k in ("start", "day", "people"))
        if found.get("room_ref") and not self._room_exists(found, reading):
            answer.update(kind="unknown", reply=f"I could not find a space called {found['room_ref']}. Try its full "
                          "name, like Study Room 2.04, or tell me what you need, like a quiet room for 4.")
            return answer
        asking = bool(reading) and reading["intent"][0] == "question" and reading["intent"][1] >= 0.55
        if text and re.search(r"\b(book|reserve|grab|take)\b", text.lower()) and not has_slots and not asking:
            if not (previous or {}).get("start"):
                answer["reply"] = ("What would you like to book, and when? For example: "
                                   "quiet room for 4 tomorrow 2 to 4.")
                return answer
            return self._pick(user, text, found, reading, previous, answer)
        if reading and not has_slots:
            intent, sure = reading["intent"]
            if intent == "chat" and sure >= 0.6 and "type_name" not in found:
                answer.update(kind="chat", reply=self.HELLO if self.GREETING.match(text) else self.THANKS)
                return answer
            if intent == "question" and sure >= 0.55:
                resource_id, room_sure = reading["resource"]
                room = self.resources.get(resource_id) if resource_id != "none" and room_sure >= 0.5 else None
                if found.get("room_code"):
                    room = next((r for r in self.resources.all() if found["room_code"] in r.name), room)
                if room:
                    answer.update(kind="answer", reply=room_facts(room), source=room.name)
                    return answer
                (title, reply, _), score = self.assistant_model().answer(text)
                if score < 0.12:
                    reply, title = ("I am not sure about that. Ask me about booking length, checking in, no shows, "
                                    "the waitlist, opening hours or your data. Or tell me what space you need."), None
                answer.update(kind="answer", reply=reply, source=title)
                return answer
        if reading:
            type_name, sure = reading["type"]
            if type_name != "none" and sure >= 0.6:
                found["type_name"] = type_name                       # the trained model knows the wording
            resource_id, sure = reading["resource"]
            if resource_id != "none" and sure >= 0.6 and not found.get("room_code"):
                found["resource_id"] = resource_id
                found["type_name"] = self.resources.get(resource_id).type_name
        wanted = merge(previous, found)
        answer["criteria"] = wanted
        if not wanted.get("start"):
            answer["reply"] = "What time would you like? For example: tomorrow 2 to 4pm."
            return answer
        day = wanted.get("day") or (now.date() if datetime.combine(now.date(), wanted["start"]) > now
                                    else now.date() + timedelta(days=1))
        start, end = datetime.combine(day, wanted["start"]), datetime.combine(day, wanted["end"])
        answer.update(start=start, end=end)
        if start <= now:
            answer["reply"] = "That time has already passed. Try a later time or another day."
            return answer
        longest = self.rules.max_hours_by_type.get(wanted.get("type_name"), self.rules.max_hours)
        note = ""
        if end - start > timedelta(hours=longest):           # fix it now, not when they press Confirm
            end = start + timedelta(hours=longest)
            wanted["end"] = end.time()
            answer.update(end=end)
            note = f"A booking can last at most {longest:g} hours, so I looked at {start:%H:%M} to {end:%H:%M}. "
        elif end - start < timedelta(hours=self.rules.min_hours):
            end = start + timedelta(hours=self.rules.min_hours)
            wanted["end"] = end.time()
            answer.update(end=end)
            note = f"A booking lasts at least {self.rules.min_hours:g} hour, so I looked at {start:%H:%M} to {end:%H:%M}. "
        when = f"{start:%a %d %b}, {start:%H:%M} to {end:%H:%M}"
        who = f" for {wanted['people']}" if wanted.get("people") else ""
        answer["results"] = self._matching(user, wanted, start, end)
        if answer["results"]:
            n = len(answer["results"])
            answer["reply"] = note + f"{n} space{'s are' if n > 1 else ' is'} free{who} on {when}."
            return answer
        for hours in (1, -1, 2, -2, 3, -3):
            s2, e2 = start + timedelta(hours=hours), end + timedelta(hours=hours)
            if s2 > now and s2.date() == start.date() and e2.date() == start.date():
                more = self._matching(user, wanted, s2, e2)
                if more:
                    answer["alternatives"].append({"start": s2, "end": e2, "results": more})
                    if len(answer["alternatives"]) == 2:
                        break
        answer["reply"] = note + f"Nothing that matches is free{who} on {when}."
        if answer["alternatives"]:
            first = answer["alternatives"][0]
            answer["reply"] += f" The nearest free time is {first['start']:%H:%M} to {first['end']:%H:%M}."
        else:
            answer["reply"] += " Try another day, or fewer details."
        return answer

    def _room_exists(self, found: dict, reading) -> bool:
        number = found["room_ref"].split()[-1]
        if any(re.search(rf"(?<![\w.]){re.escape(number)}(?![\w.])", r.name.lower()) for r in self.resources.active()):
            return True
        return bool(reading and reading["resource"][0] != "none" and reading["resource"][1] >= 0.6)

    ORDINALS = {"first": 0, "1st": 0, "top": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3,
                "4th": 3, "fifth": 4, "5th": 4, "last": -1}

    def _pick(self, user: User, text: str, found: dict, reading, previous: dict, answer: dict) -> dict:
        """"Book the first one", "book 2.04", "yes book it": choose from the rooms just shown and ask to confirm.
        Nothing is booked until the person presses Confirm booking."""
        wanted = dict(previous)
        start = datetime.combine(wanted.get("day") or self.clock().date(), wanted["start"])
        end = datetime.combine(start.date(), wanted["end"])
        shown = self._matching(user, wanted, start, end)
        answer.update(start=start, end=end, results=shown)
        lowered, choice = text.lower(), None
        for word, index in self.ORDINALS.items():
            if re.search(rf"\b{word}\b", lowered) and shown:
                choice = shown[index] if -len(shown) <= index < len(shown) else None
                break
        if choice is None and found.get("room_code"):
            choice = next((f for f in shown if found["room_code"] in f["resource"].name), None)
        if choice is None and reading and reading["resource"][0] != "none" and reading["resource"][1] >= 0.5:
            choice = next((f for f in shown if f["resource"].resource_id == reading["resource"][0]), None)
        if choice is None and len(shown) == 1:
            choice = shown[0]
        if choice is None:
            answer["reply"] = ("Which one? Say for example: book the first one, or book " +
                               (shown[0]["resource"].name if shown else "Study Room 2.04") + ".") if shown else \
                "Nothing is free for that search any more. Try another time."
            return answer
        room = choice["resource"]
        reason = "Group project work" if (wanted.get("people") or 1) > 1 else "Individual study"
        try:                                    # every booking rule is checked before asking to confirm
            self.validate(Booking(None, user.user_id, room.resource_id, CONFIRMED, reason, start, end), user)
        except BookingError as err:
            answer.update(results=[], reply="I cannot book that. " + " ".join(err.messages))
            return answer
        answer.update(kind="confirm", results=[], pending={"resource_id": room.resource_id, "start": start, "end": end,
                                                          "reason": reason},
                      reply=f"Book {room.name}, {start:%a %d %b}, {start:%H:%M} to {end:%H:%M}, for {reason.lower()}?")
        return answer

    def book_from_chat(self, user: User, pending: dict, asked: str) -> Booking:
        """Confirm booking pressed in the chat. The same rules and clash check as the booking form."""
        booking = Booking(None, user.user_id, pending["resource_id"], CONFIRMED, pending["reason"],
                          pending["start"], pending["end"], "Booked with Ask Washington Space.")
        new_id = self.create(user, booking)
        self.learn_from_chat(user, asked, pending["resource_id"])
        return self.bookings.get(new_id)

    def _matching(self, user: User, wanted: dict, start: datetime, end: datetime) -> list:
        """Free rooms for the whole time that fit the request. The room asked for by name comes first,
        then rooms this person often books, then ones popular with their course, then the smallest."""
        mine, course = booking_counts(self.bookings.db, user.user_id)
        course_total = sum(course.values()) or 1
        found = []
        for resource, strip in self.find_available(start, end, wanted.get("type_name"), wanted.get("people") or 0,
                                                   wanted.get("accessible", False), user=user):
            text = f"{resource.name} {resource.location} {resource.department}".lower()
            if wanted.get("place") and wanted["place"] not in text:
                continue
            if wanted.get("room_code") and wanted["room_code"] not in resource.name:
                continue
            rid = resource.resource_id
            named = rid == wanted.get("resource_id")
            share = course.get(rid, 0) / course_total
            why = "The one you asked for" if named else "You often book this" if mine.get(rid, 0) >= 2 \
                else "Popular with your course" if share >= 0.25 and course.get(rid, 0) >= 3 else None
            score = (100 if named else 0) + 3 * mine.get(rid, 0) + 5 * share
            found.append({"resource": resource, "strip": strip, "why": why, "score": score})
        return sorted(found, key=lambda f: (-f["score"], f["resource"].capacity, f["resource"].name))[:6]

    def free_now(self, user: User) -> list:
        """Rooms this person may book that are empty right now, with how long they stay free.
        A room whose booker did not turn up is marked as released."""
        now = self.clock()
        step = timedelta(minutes=self.rules.slot_minutes)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        book_start = midnight + step * -(-(now - midnight) // step)           # next half hour, rounding up
        candidates = self.bookable_by(user, self.resources.active())
        taken, released = self.held_by_resource(candidates, now), self.bookings.no_shows_at(now)
        free = []
        for r in candidates:
            opens, closes = self.rules.opening(r.type_name, self.in_term(now))
            closing = midnight + timedelta(hours=closes)
            held = taken[r.resource_id]
            if not (midnight + timedelta(hours=opens) <= now < closing) or \
                    not self.is_free(r, held, now, max(book_start, now + timedelta(minutes=1))):
                continue
            until = book_start
            while until < closing and self.is_free(r, held, until, until + step):
                until += step
            free.append({"resource": r, "free_until": until, "book_start": book_start,
                         "released": r.resource_id in released,
                         "can_book": (until - book_start) >= timedelta(hours=self.rules.min_hours)})
        return sorted(free, key=lambda f: (not f["released"], -(f["free_until"] - now).total_seconds(),
                                           f["resource"].name))

    def is_free(self, resource: Resource, held: list, start: datetime, end: datetime) -> bool:
        return not is_clash([b for b in held if b.overlaps(start, end)], resource.units)

    def bookable_by(self, user: User | None, resources: list) -> list:
        """Keep only the resources this person is allowed to book."""
        return [r for r in resources if user is None or access_problem(user, r) is None]

    def find_available(self, start, end, type_name=None, min_capacity=0, accessible_only=False,
                       user=None) -> list:
        """Resources free for the whole period that this person may book, each with an hourly strip."""
        candidates = self.bookable_by(user, self.resources.active(type_name, min_capacity, accessible_only))
        taken = self.held_by_resource(candidates, start)
        return [(r, self.hourly_strip(r, taken[r.resource_id], start))
                for r in candidates if self.is_free(r, taken[r.resource_id], start, end)]

    def hourly_strip(self, resource: Resource, held: list, day: datetime) -> list:
        """One entry per opening hour of this resource on that day."""
        opens, closes = self.rules.opening(resource.type_name, self.in_term(day))
        midnight, strip = day.replace(hour=0, minute=0), []
        for h in range(opens, closes):
            hour = midnight + timedelta(hours=h)
            strip.append({"hour": f"{hour:%H:%M}",
                          "free": self.is_free(resource, held, hour, hour + timedelta(hours=1))})
        return strip
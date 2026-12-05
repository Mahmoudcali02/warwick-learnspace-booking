"""Page routes. Each view reads the request, calls the service layer and renders a template."""
import calendar
import csv
import hashlib
import hmac
import io
from datetime import date, datetime, timedelta, timezone

from flask import (Blueprint, Response, abort, current_app, flash, redirect, render_template, request, session,
                   url_for)

from . import analytics as an
from . import charts
from . import viz
from .config import REASONS, RESOURCE_TYPES, STATUSES
from .models import Booking
from .repositories import AuditRepository, BookingRepository, ReferenceRepository, ResourceRepository
from .config import AUDIENCES
from .repositories import UserRepository
from .assistant import load_criteria, save_criteria
from .services import (ADMIN, BOOKER_ROLES, REPORT_ROLES, BookingError, InvalidInput, PermissionDenied,
                       ResourceService, allowed_statuses,
                       can_change, can_see_full_ids, can_view_all, only_a_clash)
from .web import current_user, get_db, get_retention, get_service, login_required, roles_required

bp = Blueprint("main", __name__)


def now() -> datetime:
    return current_app.config["BOOKING_CLOCK"]()


HANDED_OVER = " The slot was offered to the first person on the waitlist."


def handover_note() -> str:
    """Added to a message when the change gave the old slot to someone on the waitlist."""
    return HANDED_OVER if get_service().handed_over else ""


def parse_dt(day: str, clock: str):
    try:
        return datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return None


@bp.app_template_filter("show_id")
def show_id(university_id: str) -> str:
    """Admins see full IDs. Everyone else sees a masked ID (data minimisation)."""
    if can_see_full_ids(current_user()) or university_id.startswith(("staff", "admin")):
        return university_id
    return university_id[:3] + "••••" + university_id[-1]


@bp.route("/")
@login_required
def home():
    user = current_user()
    if user.role == ADMIN:
        return redirect(url_for("main.bookings"))
    return render_template("student_home.html", **_student_dashboard(user))


def _month_grid(first: date, booked: set, today: date) -> dict:
    """One month as weeks of seven cells, Monday first. Days outside the month are None."""
    weeks = []
    for week in calendar.Calendar(0).monthdatescalendar(first.year, first.month):
        weeks.append([{"day": d, "booked": d in booked, "today": d == today} if d.month == first.month
                      else None for d in week])
    weeks += [[None] * 7] * (6 - len(weeks))         # always six rows, so the months line up
    days = sorted(d.day for d in booked if (d.year, d.month) == (first.year, first.month))
    return {"name": first.strftime("%b"), "full": first.strftime("%B"), "weeks": weeks, "days": days}


def _student_dashboard(user) -> dict:
    """Everything the home page shows a student or staff member, from their own bookings only."""
    service, moment = get_service(), now()
    today = moment.date()
    mine = service.list_for(user)
    held = [b for b in mine if b.status != "Cancelled"]
    booked_days = {b.start_at.date() for b in held}

    this_month = today.replace(day=1)
    last_month = (this_month - timedelta(days=1)).replace(day=1)
    next_month = (this_month + timedelta(days=32)).replace(day=1)
    months = [_month_grid(m, booked_days, today) for m in (last_month, this_month, next_month)]

    def hours_in(first):
        return sum(b.hours for b in held if (b.start_at.year, b.start_at.month) == (first.year, first.month))
    hours_now, hours_before = hours_in(this_month), hours_in(last_month)
    change = round((hours_now - hours_before) / hours_before * 100) if hours_before else None

    upcoming = sorted((b for b in mine if b.status == "Confirmed" and b.end_at >= moment),
                      key=lambda b: b.start_at)
    recent = sorted((b for b in mine if b.start_at < moment), key=lambda b: b.start_at, reverse=True)
    counts = {s: sum(1 for b in mine if b.status == s) for s in STATUSES}
    finished = counts["Completed"] + counts["No show"]
    attendance = round(counts["Completed"] / finished * 100) if finished else None

    weekday_hours = [0.0] * 7
    for b in held:
        weekday_hours[b.start_at.weekday()] += b.hours
    top = max(weekday_hours)

    resources = ResourceRepository(get_db())
    bookable = {r.type_name for r in service.bookable_by(user, resources.active())}
    next_booking = upcoming[0] if upcoming else None
    return dict(
        months=months, hours_now=hours_now, hours_before=hours_before, change=change,
        upcoming=upcoming[:4], upcoming_total=len(upcoming), recent=recent[:max(0, 4 - len(upcoming))],
        days_this_month=len(months[1]['days']), counts=counts, attendance=attendance,
        weekday_hours=weekday_hours, weekday_top=top,
        types=[t for t in RESOURCE_TYPES if t in bookable],
        next_booking=next_booking,
        next_resource=resources.get(next_booking.resource_id) if next_booking else None,
        check_in_opens=service.check_in_window(next_booking)[0] if next_booking else None,
        can_tap={b.booking_id for b in upcoming if service.can_check_in_now(user, b)},
        no_shows=counts["No show"], flag_limit=service.rules.no_show_flag_limit, today=today)


ROLE_NAMES = {"student": "Student", "staff": "Staff", "admin": "Administrator"}


@bp.route("/profile")
@login_required
def profile():
    user = current_user()
    service = get_service()
    return render_template("profile.html", summary=service.profile_summary(user),
                           role_name=ROLE_NAMES.get(user.role, user.role), waitlist=service.my_waitlist(user),
                           study=service.study_summary(user) if user.role == "student" else None,
                           friends=service.friends_board(user) if user.role == "student" else None,
                           requests=service.friend_requests(user) if user.role == "student" else [])


@bp.route("/profile/friends", methods=["POST"])
@roles_required("student")
def add_friend():
    try:
        flash(get_service().add_friend(current_user(), request.form.get("university_id", "")), "success")
    except InvalidInput as err:
        flash(" ".join(err.messages), "error")
    return redirect(url_for("main.profile") + "#friends")


@bp.route("/profile/friends/accept", methods=["POST"])
@roles_required("student")
def accept_friend():
    get_service().accept_friend(current_user(), request.form.get("university_id", ""))
    flash("You are now study friends. You both appear on each other's board.", "success")
    return redirect(url_for("main.profile") + "#friends")


@bp.route("/profile/friends/decline", methods=["POST"])
@roles_required("student")
def decline_friend():
    get_service().decline_friend(current_user(), request.form.get("university_id", ""))
    flash("Request declined.", "success")
    return redirect(url_for("main.profile") + "#friends")


@bp.route("/profile/friends/remove", methods=["POST"])
@roles_required("student")
def remove_friend():
    get_service().remove_friend(current_user(), request.form.get("university_id", ""))
    flash("Removed from your friends board.", "success")
    return redirect(url_for("main.profile") + "#friends")


# Ask Washington Space: a chat that floats on every page. The conversation lives in the signed session
# cookie, never in the database. After each message the person goes back to the page they were on.
def _back(target: str | None) -> str:
    """Only a page on this site, never another website."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("main.home")


@bp.route("/ask", methods=["GET", "POST"])
@roles_required(*BOOKER_ROLES)
def ask():
    if request.method == "GET":                     # the old chat page: open the floating chat instead
        return redirect(url_for("main.search") + "#ask-chat")
    chat = session.get("ask", {"turns": [], "criteria": {}})
    message = request.form.get("message", "").strip()[:300]
    if message:
        answer = get_service().ask(current_user(), message, load_criteria(chat["criteria"]))
        chat["turns"] = (chat["turns"] + [["you", message], ["bot", answer["reply"]]])[-12:]
        chat["criteria"] = save_criteria(answer["criteria"])
        chat["pending"] = save_criteria(answer["pending"]) if answer["kind"] == "confirm" else None
        chat["show_rooms"] = answer["kind"] == "rooms"          # a question's answer is not followed by rooms
        if answer["kind"] == "rooms" and answer["results"]:
            chat["asked"] = message                  # the request that found the rooms, for the model to learn
        session["ask"] = chat
    return redirect(_back(request.form.get("back")) + "#ask-chat")


@bp.route("/ask/confirm", methods=["POST"])
@roles_required(*BOOKER_ROLES)
def confirm_chat_booking():
    """Confirm booking pressed in the chat. Goes through the same rules and clash check as the form."""
    chat = session.get("ask") or {"turns": [], "criteria": {}}
    if chat.get("pending"):
        pending = load_criteria(chat["pending"])
        try:
            b = get_service().book_from_chat(current_user(), pending, chat.get("asked", ""))
            reply = (f"Booked #{b.booking_id}: {b.resource_name}, {b.start_at:%a %d %b}, {b.start_at:%H:%M} to "
                     f"{b.end_at:%H:%M}. It is in My bookings, where you can add it to your calendar.")
        except (BookingError, PermissionDenied) as err:
            reply = "I could not book that. " + " ".join(getattr(err, "messages", [str(err)]))
        chat["turns"] = (chat["turns"] + [["bot", reply]])[-12:]
        chat["pending"], chat["show_rooms"] = None, False
        session["ask"] = chat
    return redirect(_back(request.form.get("back")) + "#ask-chat")


@bp.route("/ask/cancel", methods=["POST"])
@roles_required(*BOOKER_ROLES)
def cancel_chat_booking():
    chat = session.get("ask") or {"turns": [], "criteria": {}}
    if chat.get("pending"):
        chat["turns"] = (chat["turns"] + [["bot", "Not booked. Tell me what else you need."]])[-12:]
        chat["pending"], chat["show_rooms"] = None, True
        session["ask"] = chat
    return redirect(_back(request.form.get("back")) + "#ask-chat")


@bp.route("/ask/clear", methods=["POST"])
@roles_required(*BOOKER_ROLES)
def clear_ask():
    session.pop("ask", None)
    return redirect(_back(request.form.get("back")) + "#ask-chat")


# calendar file for one booking (works with Google, Outlook and Apple calendars)
def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


@bp.route("/bookings/<int:booking_id>/calendar.ics")
@login_required
def booking_calendar(booking_id):
    try:
        b = get_service().get_for(current_user(), booking_id)
    except KeyError:
        abort(404)
    except PermissionDenied:
        abort(403)
    resource = ResourceRepository(get_db()).get(b.resource_id)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Washington Space//Booking//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        "BEGIN:VTIMEZONE", "TZID:Europe/London",
        "BEGIN:DAYLIGHT", "TZOFFSETFROM:+0000", "TZOFFSETTO:+0100", "TZNAME:BST", "DTSTART:19700329T010000",
        "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU", "END:DAYLIGHT",
        "BEGIN:STANDARD", "TZOFFSETFROM:+0100", "TZOFFSETTO:+0000", "TZNAME:GMT", "DTSTART:19701025T020000",
        "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU", "END:STANDARD", "END:VTIMEZONE",
        "BEGIN:VEVENT", f"UID:washingtonspace-booking-{b.booking_id}@{request.host.split(':')[0]}", f"DTSTAMP:{stamp}",
        f"DTSTART;TZID=Europe/London:{b.start_at:%Y%m%dT%H%M%S}", f"DTEND;TZID=Europe/London:{b.end_at:%Y%m%dT%H%M%S}",
        f"SUMMARY:{_ics_text(b.resource_name + ' (Washington Space)')}",
        f"LOCATION:{_ics_text(resource.location if resource else b.resource_name)}",
        f"DESCRIPTION:{_ics_text(f'Booking #{b.booking_id}: {b.reason}. Scan the QR code on the door within 15 minutes of the start to check in.')}",
        "BEGIN:VALARM", "TRIGGER:-PT30M", "ACTION:DISPLAY", "DESCRIPTION:Washington Space booking in 30 minutes", "END:VALARM",
        "END:VEVENT", "END:VCALENDAR"]
    return Response("\r\n".join(lines) + "\r\n", mimetype="text/calendar", headers={
        "Content-Disposition": f"attachment; filename=washingtonspace_booking_{b.booking_id}.ics"})


@bp.route("/profile/my-data.csv")
@login_required
def my_data():
    """Everything the system holds about the signed in person (UK GDPR right of access)."""
    user, service = current_user(), get_service()
    summary = service.profile_summary(user)
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    for field, value in (("University ID", user.university_id), ("Name", user.full_name), ("Email", user.email),
                         ("Role", ROLE_NAMES.get(user.role, user.role)), ("Course", user.course or ""),
                         ("Department", user.department or ""),
                         ("Graduation date", summary["graduated_on"] or "Not set"),
                         ("Personal details removed on", summary["removal_on"] or "One year after graduation")):
        w.writerow([field, value])
    w.writerow([])
    w.writerow(["Waiting for", "Start", "End", "Place in queue"])
    for e in service.my_waitlist(user):
        w.writerow([e["resource_name"], f"{e['start_at']:%Y-%m-%d %H:%M}", f"{e['end_at']:%Y-%m-%d %H:%M}",
                    e["position"]])
    w.writerow([])
    w.writerow(["Booking", "Resource", "Start", "End", "Reason", "Status", "Notes"])
    for b in service.my_bookings(user):
        w.writerow([b.booking_id, b.resource_name, f"{b.start_at:%Y-%m-%d %H:%M}", f"{b.end_at:%Y-%m-%d %H:%M}",
                    b.reason, b.status, b.notes])
    return Response(out.getvalue(), mimetype="text/csv", headers={
        "Content-Disposition": f"attachment; filename=my_washingtonspace_data_{now():%Y%m%d}.csv",
        "Cache-Control": "no-store"})


@bp.route("/search")
@login_required
def search():
    form = {
        "type": request.args.get("type", "Study room"),
        "date": request.args.get("date", (now().date() + timedelta(days=1)).isoformat()),
        "start": request.args.get("start", "10:00"),
        "end": request.args.get("end", "12:00"),
        "capacity": request.args.get("capacity", "0"),
        "accessible": request.args.get("accessible") == "1",
    }
    start, end = parse_dt(form["date"], form["start"]), parse_dt(form["date"], form["end"])
    results, error = [], None
    if start is None or end is None or end <= start:
        error = "Please choose a valid date and a start time before the end time."
    else:
        capacity = int(form["capacity"]) if form["capacity"].isdigit() else 0
        results = get_service().find_available(start, end, form["type"] or None, capacity, form["accessible"],
                                               user=current_user())
    upcoming = BookingRepository(get_db()).search(status="Confirmed", user_id=current_user().user_id,
                                                  start=now())[::-1][:4]
    return render_template("search.html", form=form, results=results, error=error, types=RESOURCE_TYPES,
                           upcoming=upcoming, start=start, end=end)


PER_PAGE = 50


@bp.route("/bookings")
@login_required
def bookings():
    user = current_user()
    status = request.args.get("status") if request.args.get("status") in STATUSES else None
    text = request.args.get("q", "")[:60]
    sort = "asc" if request.args.get("sort") == "asc" else "desc"      # anything else means latest first
    service = get_service()
    everything = service.list_for(user, status=status, text=text, oldest_first=sort == "asc")
    pages = max(1, -(-len(everything) // PER_PAGE))                     # round up
    page = min(max(request.args.get("page", 1, type=int), 1), pages)
    rows = everything[(page - 1) * PER_PAGE: page * PER_PAGE]           # the browser only draws 50 rows
    owner = None if can_view_all(user) else user.user_id
    counts = service.bookings.count_by_status(user_id=owner)
    can_tap = {b.booking_id for b in rows if service.can_check_in_now(user, b)}
    flagged = service.flagged_users() if user.role == ADMIN else []
    retention_due = len(get_retention().due()) if user.role == ADMIN else 0
    return render_template("bookings.html", rows=rows, status=status, q=text, sort=sort, counts=counts, statuses=STATUSES,
                           waitlist=service.my_waitlist(user),
                           can_tap=can_tap, flagged=flagged, my_no_shows=service.no_show_count(user.user_id),
                           flag_limit=service.rules.no_show_flag_limit, retention_due=retention_due,
                           page_no=page, pages=pages, total=len(everything), first=(page - 1) * PER_PAGE + 1)


def _form_context(resource_id, day, start, end, reason, notes, errors=None,
                  booking=None, status=None, history=None):
    """Everything the booking form page needs, including the day timeline for the chosen room."""
    service = get_service()
    resource = ResourceRepository(get_db()).get(resource_id) if resource_id else None
    timeline, start_dt, end_dt = [], parse_dt(day, start), parse_dt(day, end)
    if resource and start_dt:
        held = service.held_by_resource([resource], start_dt)[resource.resource_id]
        for slot in service.hourly_strip(resource, held, start_dt):
            hour = parse_dt(day, slot["hour"])
            slot["mine"] = bool(end_dt and hour < end_dt and hour + timedelta(hours=1) > start_dt)
            timeline.append(slot)
    resources = service.bookable_by(current_user(), ResourceRepository(get_db()).active())
    return dict(resource=resource, resources=resources, day=day, start=start,
                end=end, reason=reason, notes=notes, errors=errors or [], booking=booking, reasons=REASONS, timeline=timeline,
                can_wait=booking is None and only_a_clash(errors or []),
                from_chat=request.values.get("from_chat") == "1",
                day_label=start_dt.strftime("%a %d %b") if start_dt else day,
                status=status, statuses=allowed_statuses(current_user()), history=history or [])


@bp.route("/bookings/new", methods=["GET", "POST"])
@roles_required(*BOOKER_ROLES)
def new_booking():
    user, src = current_user(), (request.form if request.method == "POST" else request.args)
    resource_id = src.get("resource_id", type=int)
    day = src.get("date", (now().date() + timedelta(days=1)).isoformat())
    start, end = src.get("start", "10:00"), src.get("end", "12:00")
    reason, notes = src.get("reason", REASONS[0]), src.get("notes", "")[:300]
    errors = []
    if request.method == "POST" and request.form.get("action") != "check":     # check only redraws the timeline
        start_dt, end_dt = parse_dt(day, start), parse_dt(day, end)
        if not resource_id:
            errors.append("Please choose a resource.")
        if start_dt is None or end_dt is None:
            errors.append("Please enter a valid date and times.")
        if reason not in REASONS:
            errors.append("Please choose a reason from the list.")
        if not errors:
            try:
                new_id = get_service().create(user, Booking(None, user.user_id, resource_id, "Confirmed",
                                                            reason, start_dt, end_dt, notes))
                if request.form.get("from_chat") == "1":          # the chat led here: teach the model
                    said = [text for who, text in session.get("ask", {}).get("turns", []) if who == "you"]
                    if said:
                        get_service().learn_from_chat(user, said[-1], resource_id)
                flash(f"Booking #{new_id} confirmed.", "success")
                return redirect(url_for("main.bookings"))
            except BookingError as err:
                errors = err.messages
            except PermissionDenied as err:
                errors.append(str(err))
    return render_template("booking_form.html", **_form_context(
        resource_id, day, start, end, reason, notes, errors))


def _history(booking_id):
    if current_user().role == ADMIN:
        return AuditRepository(get_db()).for_booking(booking_id)
    return []


@bp.route("/bookings/<int:booking_id>/edit", methods=["GET", "POST"])
@login_required
def edit_booking(booking_id):
    user, service = current_user(), get_service()
    try:
        booking = service.get_for(user, booking_id)
    except KeyError:
        abort(404)
    except PermissionDenied:
        abort(403)
    if not can_change(user, booking):
        abort(403)
    if request.method == "GET":
        return render_template("booking_form.html", **_form_context(
            booking.resource_id, booking.start_at.date().isoformat(), f"{booking.start_at:%H:%M}",
            f"{booking.end_at:%H:%M}", booking.reason, booking.notes, booking=booking,
            status=booking.status, history=_history(booking_id)))
    f = request.form
    resource_id, day, start, end = f.get("resource_id", type=int), f.get("date", ""), f.get("start", ""), f.get("end", "")
    reason, notes, status = f.get("reason", ""), f.get("notes", "")[:300], f.get("status", booking.status)
    start_dt, end_dt = parse_dt(day, start), parse_dt(day, end)
    errors = []
    if f.get("action") == "check":                  # only redraw the timeline for the chosen day
        return render_template("booking_form.html", **_form_context(
            resource_id, day, start, end, reason, notes, booking=booking, status=status,
            history=_history(booking_id)))
    if start_dt is None or end_dt is None:
        errors.append("Please enter a valid date and times.")
    if reason not in REASONS:
        errors.append("Please choose a reason from the list.")
    if not errors:
        try:
            service.update(user, booking_id, {"resource_id": resource_id, "start_at": start_dt,
                                              "end_at": end_dt, "reason": reason, "notes": notes,
                                              "status": status})
            flash(f"Booking #{booking_id} updated.{handover_note()}", "success")
            return redirect(url_for("main.bookings"))
        except BookingError as err:
            errors = err.messages
        except PermissionDenied as err:
            errors.append(str(err))
    return render_template("booking_form.html", **_form_context(
        resource_id, day, start, end, reason, notes, errors=errors,
        booking=booking, status=status, history=_history(booking_id)))


@bp.route("/bookings/<int:booking_id>/cancel", methods=["POST"])
@login_required
def cancel_booking(booking_id):
    try:
        get_service().cancel(current_user(), booking_id)
        flash(f"Booking #{booking_id} cancelled.{handover_note()}", "success")
    except KeyError:
        abort(404)
    except PermissionDenied:
        abort(403)
    except BookingError as err:
        flash(" ".join(err.messages), "error")
    return redirect(url_for("main.bookings"))


@bp.route("/waitlist", methods=["POST"])
@roles_required(*BOOKER_ROLES)
def join_waitlist():
    """Shown on the booking form when the only problem is a clash. The person waits for that slot."""
    user, f = current_user(), request.form
    resource_id = f.get("resource_id", type=int)
    day, start, end = f.get("date", ""), f.get("start", ""), f.get("end", "")
    reason, notes = f.get("reason", ""), f.get("notes", "")[:300]
    start_dt, end_dt = parse_dt(day, start), parse_dt(day, end)
    errors = []
    if not resource_id or start_dt is None or end_dt is None or reason not in REASONS:
        errors.append("Please choose a resource, a reason, a valid date and times.")
    else:
        try:
            entry_id = get_service().join_waitlist(user, resource_id, start_dt, end_dt, reason)
            name = ResourceRepository(get_db()).get(resource_id).name
            flash(f"You are number {get_service().waitlist_position(entry_id)} on the waitlist for {name}, "
                  f"{start_dt:%a %d %b %H:%M} to {end_dt:%H:%M}. If it is cancelled, it becomes yours "
                  "automatically.", "success")
            return redirect(url_for("main.bookings"))
        except BookingError as err:
            errors = err.messages
        except PermissionDenied as err:
            errors.append(str(err))
    return render_template("booking_form.html", **_form_context(
        resource_id, day, start, end, reason, notes, errors))


@bp.route("/waitlist/<int:waitlist_id>/leave", methods=["POST"])
@login_required
def leave_waitlist(waitlist_id):
    try:
        get_service().leave_waitlist(current_user(), waitlist_id)
        flash("You left the waitlist.", "success")
    except KeyError:
        abort(404)
    except PermissionDenied:
        abort(403)
    return redirect(url_for("main.bookings"))


@bp.route("/waitlist/<int:waitlist_id>/offer")
@login_required
def waitlist_offer(waitlist_id):
    """Where the offer email links to. Shows the held slot with Accept and No thanks."""
    entry = get_service().waitlist.get(waitlist_id)
    if entry is None or entry["user_id"] != current_user().user_id:
        abort(404)
    still_open = entry["state"] == "offered" and entry["offer_expires_at"] > now()
    return render_template("offer.html", entry=entry, still_open=still_open)


@bp.route("/waitlist/<int:waitlist_id>/accept", methods=["POST"])
@login_required
def accept_offer(waitlist_id):
    try:
        booking = get_service().accept_offer(current_user(), waitlist_id)
        flash(f"{booking.resource_name}, {booking.start_at:%a %d %b %H:%M} to {booking.end_at:%H:%M} is now "
              "booked for you.", "success")
    except KeyError:
        abort(404)
    except PermissionDenied:
        abort(403)
    except BookingError as err:
        flash(" ".join(err.messages), "error")
    return redirect(url_for("main.bookings"))


@bp.route("/waitlist/<int:waitlist_id>/decline", methods=["POST"])
@login_required
def decline_offer(waitlist_id):
    try:
        get_service().decline_offer(current_user(), waitlist_id)
        flash("No problem. The space has been offered to the next person waiting.", "success")
    except KeyError:
        abort(404)
    except PermissionDenied:
        abort(403)
    except BookingError as err:
        flash(" ".join(err.messages), "error")
    return redirect(url_for("main.bookings"))


@bp.route("/admin/outbox")
@roles_required(ADMIN)
def outbox():
    """Every email the system has written. In the prototype no mail server is set up, so they wait here."""
    return render_template("outbox.html", emails=get_service().outbox.recent())


# QR check in: a printed code on each room's door
def room_key(resource_id: int) -> str:
    """Signs the room number with the app's secret key, so a scan link cannot be guessed or made up."""
    secret = current_app.config["SECRET_KEY"].encode()
    return hmac.new(secret, f"room-{resource_id}".encode(), hashlib.sha256).hexdigest()[:16]


@bp.route("/admin/resources/<int:resource_id>/qr")
@roles_required(ADMIN)
def room_qr(resource_id):
    """A poster to print and stick on the door. Scanning it opens the check in page for this room."""
    import segno                                  # only needed here, so the rest runs without it
    resource = ResourceRepository(get_db()).get(resource_id)
    if resource is None:
        abort(404)
    link = url_for("main.scan", resource_id=resource_id, k=room_key(resource_id), _external=True)
    svg = segno.make(link, error="m").svg_inline(omitsize=True, dark="#16161D", title=f"Check in code for {resource.name}")
    return render_template("qr.html", resource=resource, svg=svg, link=link,
                           grace=current_app.config["BOOKING_SETTINGS"].rules.check_in_grace_minutes)


@bp.route("/scan/<int:resource_id>")
@login_required
def scan(resource_id):
    """Opened by the phone camera from the code on the door. Checks in the person's booking."""
    if not hmac.compare_digest(request.args.get("k", ""), room_key(resource_id)):
        abort(404)
    resource = ResourceRepository(get_db()).get(resource_id)
    if resource is None:
        abort(404)
    booking, problem = None, None
    try:
        booking = get_service().check_in_by_room(current_user(), resource_id)
    except BookingError as err:
        problem = " ".join(err.messages)
    return render_template("scan.html", resource=resource, booking=booking, problem=problem)


@bp.route("/free-now")
@roles_required(*BOOKER_ROLES)
def free_now():
    """Live list of rooms empty right now, including ones released by a no show."""
    return render_template("free_now.html", rooms=get_service().free_now(current_user()), moment=now(),
                           grace=current_app.config["BOOKING_SETTINGS"].rules.check_in_grace_minutes,
                           timedelta_hour=timedelta(hours=1))


@bp.route("/bookings/<int:booking_id>/check-in", methods=["POST"])
@login_required
def check_in(booking_id):
    """The Tap card button. A card reader at the door would call the same service method."""
    try:
        booking = get_service().check_in(current_user(), booking_id)
        flash(f"Checked in to {booking.resource_name}.", "success")
    except KeyError:
        abort(404)
    except PermissionDenied:
        abort(403)
    except BookingError as err:
        flash(" ".join(err.messages), "error")
    return redirect(url_for("main.bookings"))


@bp.route("/admin/retention", methods=["POST"])
@roles_required(ADMIN)
def run_retention():
    removed = get_retention().run()
    flash(f"Removed personal details of {len(removed)} people who graduated over a year ago. "
          "Their bookings stay as anonymous records for the reports.", "success")
    return redirect(url_for("main.bookings"))


@bp.route("/bookings/<int:booking_id>/delete", methods=["GET", "POST"])
@roles_required(ADMIN)
def delete_booking(booking_id):
    service = get_service()
    try:
        booking = service.get_for(current_user(), booking_id)
    except KeyError:
        abort(404)
    if request.method == "POST":
        service.delete(current_user(), booking_id)
        flash(f"Booking #{booking_id} deleted. The action was recorded in the activity log.{handover_note()}",
              "success")
        return redirect(url_for("main.bookings"))
    return render_template("confirm_delete.html", booking=booking)


# Step 8: analytics for the administrator. Totals only, never individual people.
PERIODS = {"to_date": "Term to date", "term": "Whole term", "30": "Last 30 days"}


def _period():
    db, today = get_db(), now().date()
    term_start = date.fromisoformat(db.get_meta("term_start", (today - timedelta(weeks=6)).isoformat()))
    term_end = date.fromisoformat(db.get_meta("term_end", (today + timedelta(weeks=4)).isoformat()))
    key = request.args.get("period", "to_date")
    if key not in PERIODS:
        key = "to_date"
    if key == "term":
        start, end = term_start, term_end
    elif key == "30":
        start, end = today - timedelta(days=30), today
    else:
        start, end = term_start, min(today, term_end)
    return key, start, end, term_start


def _report_key():
    key, start, end, _term_start = _period()
    return (current_app.config["BOOKING_SETTINGS"].database, key, start, end,
            BookingRepository(get_db()).fingerprint(), ResourceRepository(get_db()).version())


def _build_report():
    """Every table and the heatmap for the chosen period. Built once, then reused from the cache."""
    key, start, end, term_start = _period()
    rules = get_service().rules
    frame = an.in_period(an.to_frame(BookingRepository(get_db()).all_for_analytics()), start, end)
    resources = ResourceRepository(get_db()).active()
    tables = an.summary_tables(frame, resources, ReferenceRepository(get_db()).courses(), start, end,
                               term_start, rules)
    grid = an.heatmap(frame, sum(r.units for r in resources), start, end, rules)
    return {"key": key, "start": start, "end": end, "frame": frame, "tables": tables, "grid": grid,
            "term_start": term_start}


def _report():
    return current_app.extensions["report_cache"].get(_report_key(), _build_report)


@bp.route("/analytics")
@roles_required(*REPORT_ROLES)
def analytics():
    report = _report()
    tables, util = report["tables"], report["tables"]["Utilisation"]
    k = an.kpis(report["frame"])
    avg_util = float(util["utilisation"].mean()) if len(util) else 0.0
    busiest = an.busiest_slots(report["grid"])
    return render_template("analytics.html", period=report["key"], periods=PERIODS,
                           label=an.period_label(report["start"], report["end"]), k=k, avg_util=avg_util,
                           under=util[util["band"] == "Underused"].to_dict("records"),
                           high=util[util["band"] == "High demand"].to_dict("records"),
                           flagged=len(get_service().flagged_users()), busiest=busiest,
                           viz=viz.build(report, get_service().rules, k, avg_util, busiest),
                           model=get_service().assistant_model().report)


@bp.route("/analytics/chart/<name>.png")
@roles_required(*REPORT_ROLES)
def chart(name):
    report, rules = _report(), get_service().rules
    tables = report["tables"]
    makers = {
        "most_booked": lambda: charts.most_booked_chart(tables["Most booked"].head(6)),
        "heatmap": lambda: charts.heatmap_chart(report["grid"]),
        "weekly": lambda: charts.weekly_trend_chart(tables["Weekly trend"]),
        "fairness": lambda: charts.fairness_chart(tables["Course fairness"]),
        "utilisation": lambda: charts.utilisation_chart(tables["Utilisation"], rules.underused_threshold),
    }
    if name not in makers:
        abort(404)
    png = current_app.extensions["report_cache"].get(_report_key() + (name,), makers[name])   # drawn once
    return Response(png, mimetype="image/png", headers={"Cache-Control": "no-store"})


@bp.route("/analytics/export.<fmt>")
@roles_required(*REPORT_ROLES)
def export(fmt):
    report = _report()
    start, end, tables = report["start"], report["end"], report["tables"]
    stamp = f"{start:%Y%m%d}_{end:%Y%m%d}"
    if fmt == "csv":
        return Response(an.to_csv(tables), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=washingtonspace_report_{stamp}.csv"})
    if fmt == "xlsx":
        return Response(an.to_excel(tables),
                        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f"attachment; filename=washingtonspace_report_{stamp}.xlsx"})
    abort(404)


# admin: resources and people
def _resource_tools() -> ResourceService:
    db = get_db()
    return ResourceService(ResourceRepository(db), ReferenceRepository(db), BookingRepository(db),
                           clock=current_app.config["BOOKING_CLOCK"])


@bp.route("/admin/resources")
@roles_required(ADMIN)
def admin_resources():
    return render_template("admin_resources.html", resources=ResourceRepository(get_db()).all())


@bp.route("/admin/resources/new", methods=["GET", "POST"])
@bp.route("/admin/resources/<int:resource_id>/edit", methods=["GET", "POST"])
@roles_required(ADMIN)
def resource_form(resource_id=None):
    resource = ResourceRepository(get_db()).get(resource_id) if resource_id else None
    if resource_id and resource is None:
        abort(404)
    errors = []
    if request.method == "POST":
        data = {**request.form.to_dict(), "accessible": "accessible" in request.form,
                "departments": request.form.getlist("departments")}
        try:
            _resource_tools().save(current_user(), data, resource_id)
            flash(f"{data['name'].strip()} {'saved' if resource_id else 'added'}.", "success")
            return redirect(url_for("main.admin_resources"))
        except InvalidInput as err:
            errors = err.messages
    elif resource:
        data = {"name": resource.name, "type_name": resource.type_name, "department": resource.department,
                "location": resource.location, "capacity": resource.capacity, "units": resource.units,
                "accessible": resource.accessible, "audience": resource.audience,
                "departments": list(resource.departments)}
    else:
        data = {"name": "", "type_name": RESOURCE_TYPES[0], "department": "", "location": "", "capacity": "",
                "units": 1, "accessible": True, "audience": "all", "departments": []}
    return render_template("resource_form.html", data=data, errors=errors, resource=resource,
                           types=RESOURCE_TYPES, audiences=AUDIENCES,
                           departments=list(ReferenceRepository(get_db()).departments()))


@bp.route("/admin/resources/<int:resource_id>/active", methods=["POST"])
@roles_required(ADMIN)
def resource_active(resource_id):
    resource = ResourceRepository(get_db()).get(resource_id)
    if resource is None:
        abort(404)
    active = request.form.get("active") == "1"
    upcoming = _resource_tools().set_active(current_user(), resource_id, active)
    message = f"{resource.name} is bookable again." if active else f"{resource.name} is no longer bookable."
    if not active and upcoming:
        message += f" {upcoming} upcoming booking{'s' if upcoming > 1 else ''} still use it. Please contact those people."
    flash(message, "success")
    return redirect(url_for("main.admin_resources"))


@bp.route("/admin/people")
@roles_required(ADMIN)
def admin_people():
    text = request.args.get("q", "")[:60]
    return render_template("admin_people.html", people=UserRepository(get_db()).students(text), q=text)


@bp.route("/admin/people/<int:user_id>/graduation", methods=["POST"])
@roles_required(ADMIN)
def set_graduation(user_id):
    users = UserRepository(get_db())
    person = users.get(user_id)
    if person is None or person.role != "student":
        abort(404)
    value = request.form.get("graduated_on", "").strip()
    try:
        users.set_graduated(user_id, date.fromisoformat(value) if value else None)
        flash(f"Graduation date saved for {person.full_name}.", "success")
    except ValueError:
        flash("Please enter the date as day, month and year.", "error")
    return redirect(url_for("main.admin_people", q=request.form.get("q") or person.university_id))
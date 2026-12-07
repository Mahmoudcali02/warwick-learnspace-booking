"""Glue between Flask and the service layer: one database per request, login, roles and CSRF."""
import secrets
from datetime import date
from functools import wraps

from flask import abort, current_app, g, redirect, render_template, request, session, url_for

from .assistant import load_criteria
from .database import Database
from .mail import smtp_mailer
from .repositories import (AuditRepository, BookingRepository, ResourceRepository, UserRepository)
from .services import BOOKER_ROLES, BookingService, RetentionService


def get_db() -> Database:
    if "db" not in g:
        g.db = Database(current_app.config["BOOKING_SETTINGS"].database)
    return g.db


def get_service() -> BookingService:
    if "service" not in g:
        db = get_db()
        settings = current_app.config["BOOKING_SETTINGS"]
        first, last = db.get_meta("term_start"), db.get_meta("term_end")
        term = (date.fromisoformat(first), date.fromisoformat(last)) if first and last else None
        g.service = BookingService(BookingRepository(db), ResourceRepository(db), UserRepository(db),
                                   AuditRepository(db), settings.rules, current_app.config["BOOKING_CLOCK"],
                                   term)
        g.service.site_url = request.url_root.rstrip("/") if request else ""
        g.service.mailer = smtp_mailer()
    return g.service


def get_retention() -> RetentionService:
    return RetentionService(UserRepository(get_db()), current_app.config["BOOKING_SETTINGS"].rules,
                            current_app.config["BOOKING_CLOCK"])


def current_user():
    if "user" not in g:
        uid = session.get("user_id")
        g.user = UserRepository(get_db()).get(uid) if uid else None
    return g.user


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if current_user() is None:
            back = request.full_path if request.query_string else request.path      # keeps ?k= on a QR scan
            return redirect(url_for("auth.login", next=back))
        return view(*args, **kwargs)
    return wrapped


def roles_required(*roles):
    """Only the listed roles may open the page. Everyone else gets a 403 page."""
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user().role not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def csrf_token() -> str:
    """A random token kept in the session. Every form that changes data must send it back."""
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def init_app(app) -> None:
    @app.teardown_appcontext
    def close_db(_exc):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.before_request
    def close_past_bookings():
        """Turn missed check ins into no shows before any page is shown."""
        if request.endpoint and request.endpoint != "static":
            get_service().close_past_bookings()
            get_service().end_old_offers()          # unanswered waitlist offers pass to the next person

    @app.context_processor
    def waitlist_offers():
        """Any slot held for the signed in person shows at the top of every page until they answer."""
        user = current_user() if request.endpoint and request.endpoint != "static" else None
        return {"open_offers": get_service().my_offers(user) if user else []}

    @app.context_processor
    def time_step():
        """The time boxes step in slot sized jumps, 30 minutes normally and 5 in test mode."""
        return {"time_step_seconds": get_service().rules.slot_minutes * 60}

    @app.context_processor
    def friend_request_dot():
        """A dot on the avatar on every page while a friend request is waiting."""
        user = current_user() if request.endpoint and request.endpoint != "static" else None
        waiting = bool(user and user.role == "student" and get_service().friend_requests(user))
        return {"has_friend_request": waiting}

    @app.context_processor
    def floating_chat():
        """Ask Washington Space on every page: the conversation so far and the rooms for the latest request.
        The rooms are worked out again on each page, so they are never out of date."""
        user = current_user() if request.endpoint and request.endpoint != "static" else None
        if not user or user.role not in BOOKER_ROLES:
            return {"chat_on": False}
        chat = session.get("ask") or {"turns": [], "criteria": {}}
        answer = None
        if chat["turns"] and chat["criteria"].get("start") and chat.get("show_rooms", True):
            answer = get_service().ask(user, "", load_criteria(chat["criteria"]))
        here = request.full_path if request.query_string else request.path
        pending = load_criteria(chat["pending"]) if chat.get("pending") else None
        if pending:
            pending["room"] = get_service().resources.get(pending["resource_id"])
            answer = None                                   # the confirm card replaces the list of rooms
        return {"chat_on": True, "chat_turns": chat["turns"], "chat_answer": answer, "chat_back": here,
                "chat_pending": pending}

    @app.before_request
    def check_csrf():
        if request.method == "POST":
            sent = request.form.get("csrf_token", "")
            if not sent or not secrets.compare_digest(sent, session.get("csrf", "")):
                abort(400, "The form expired. Please go back and try again.")

    @app.context_processor
    def inject():
        from . import services
        return {"user": current_user(), "csrf_token": csrf_token, "perm": services,
                "rules": app.config["BOOKING_SETTINGS"].rules}

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("error.html", code=403,
                               message="Your role does not have access to this page."), 403

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("error.html", code=404, message="That page or booking was not found."), 404

    @app.errorhandler(400)
    def bad_request(e):
        return render_template("error.html", code=400, message=e.description), 400
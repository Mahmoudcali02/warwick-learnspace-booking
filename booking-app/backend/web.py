"""Glue between Flask and the service layer: one database per request, login, roles and CSRF."""
import secrets
from datetime import date
from functools import wraps

from flask import abort, current_app, flash, g, redirect, render_template, request, session, url_for

from .database import Database
from .repositories import (AuditRepository, BookingRepository, ResourceRepository, UserRepository)
from .services import BookingService, RetentionService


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
            return redirect(url_for("auth.login", next=request.path))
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

    @app.before_request
    def tell_about_waitlist():
        """Someone on the waitlist was given a slot: tell them on the next page they open."""
        user = current_user() if request.endpoint and request.endpoint != "static" else None
        if user and request.method == "GET":
            for n in get_service().collect_good_news(user):
                flash(f"{n['resource_name']}, {n['start_at']:%a %d %b %H:%M} to {n['end_at']:%H:%M} came free "
                      "and is now yours. It is in your bookings.", "waitlist")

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
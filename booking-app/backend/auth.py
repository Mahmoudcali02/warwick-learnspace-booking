"""Sign in and sign out. How a person proves who they are is decided by the login strategy (login.py)."""
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for

from .login import valid_university_id
from .repositories import UserRepository
from .web import get_db

bp = Blueprint("auth", __name__)


def _start_session(user):
    csrf = session.get("csrf")
    session.clear()                       # a fresh session on login stops session fixation
    session["user_id"] = user.user_id
    if csrf:
        session["csrf"] = csrf
    target = request.args.get("next", "")
    if not target.startswith("/") or target.startswith("//"):   # never redirect to another site
        target = url_for("main.home")
    return redirect(target)


@bp.route("/login", methods=["GET", "POST"])
def login():
    strategy = current_app.config["LOGIN"]
    users = UserRepository(get_db())
    if strategy.uses_form:
        if request.method == "POST":
            user = strategy.authenticate(request, users)
            if user:
                return _start_session(user)
            wanted = request.form.get("university_id", "").strip()
            if not valid_university_id(wanted) and not users.by_university_id(wanted):
                flash("Your university ID must be a lowercase u followed by 7 digits, for example u1234567.", "error")
            else:
                flash("The ID or password is not correct.", "error")   # same message for both, on purpose
    else:
        user = strategy.authenticate(request, users)                 # identity from the sign on server
        if user:
            return _start_session(user)
    return render_template("login.html", strategy=strategy)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


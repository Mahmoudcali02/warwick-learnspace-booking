"""Sign in and sign out. Passwords are checked against salted hashes."""
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from .repositories import UserRepository
from .web import get_db

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        university_id = request.form.get("university_id", "").strip()
        users = UserRepository(get_db())
        stored = users.password_hash(university_id)
        if stored and check_password_hash(stored, request.form.get("password", "")):
            user = users.by_university_id(university_id)
            csrf = session.get("csrf")
            session.clear()                       # a fresh session on login stops session fixation
            session["user_id"] = user.user_id
            if csrf:
                session["csrf"] = csrf
            target = request.args.get("next", "")
            if not target.startswith("/") or target.startswith("//"):   # never redirect to another site
                target = url_for("main.home")
            return redirect(target)
        flash("The ID or password is not correct.", "error")   # same message for both, on purpose
    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
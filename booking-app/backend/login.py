"""How people prove who they are, kept behind one small interface (the strategy pattern).

The prototype uses DemoLogin: a university ID and a password checked against a salted hash.
When Warwick IT connect the system to single sign on (ticket INC1590275), set BOOKING_LOGIN=university
and nothing else in the app has to change, because every page only asks the strategy for a user.
"""
import re
import secrets

from werkzeug.security import check_password_hash, generate_password_hash

UNIVERSITY_ID = re.compile(r"u\d{7}")


def valid_university_id(value) -> bool:
    """A university ID is a lowercase u followed by exactly 7 digits, for example u1234567."""
    return isinstance(value, str) and UNIVERSITY_ID.fullmatch(value) is not None


class DemoLogin:
    """Students sign in with only their university ID, which must be a lowercase u and 7 digits.
    The first sign in creates their student account. Staff and admin accounts are never created
    this way and always need their password."""
    name = "demo"
    uses_form = True

    def authenticate(self, request, users):
        university_id = request.form.get("university_id", "").strip()
        existing = users.by_university_id(university_id)
        if existing and existing.role != "student":
            stored = users.password_hash(university_id)
            ok = stored and check_password_hash(stored, request.form.get("password", ""))
            return existing if ok else None
        if not valid_university_id(university_id):
            return None
        if existing:
            return existing if users.password_hash(university_id) else None      # None when switched off
        users.add(university_id, university_id, f"{university_id}@example.ac.uk", "student",
                  password_hash=generate_password_hash(secrets.token_hex(16)))     # nobody knows this password
        return users.by_university_id(university_id)


class UniversityLogin:
    """Warwick single sign on (Shibboleth, using SAML). The Shibboleth service provider in front of the
    app sends the person to websignon.warwick.ac.uk, checks the answer, then passes their ID to the app
    in REMOTE_USER. A browser cannot set REMOTE_USER, unlike a normal header, so it can be trusted.
    The app never sees or stores the university password."""
    name = "university"
    uses_form = False
    sign_on_url = "/Shibboleth.sso/Login?target=/login"

    def authenticate(self, request, users):
        identity = request.environ.get("REMOTE_USER", "").strip()
        return users.by_university_id(identity) if identity else None


STRATEGIES = {"demo": DemoLogin, "university": UniversityLogin}


def make_login(mode: str):
    if mode not in STRATEGIES:
        raise ValueError(f"Unknown login mode {mode!r}. Use demo or university.")
    return STRATEGIES[mode]()
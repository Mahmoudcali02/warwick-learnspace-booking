"""Login strategies: the demo login used now, and the university single sign on used later."""
import pytest
from flask import Flask

from backend.login import DemoLogin, UniversityLogin, make_login
from backend.repositories import UserRepository

app = Flask(__name__)          # only used to build fake requests


def form_request(university_id, password):
    return app.test_request_context("/login", method="POST",
                                    data={"university_id": university_id, "password": password})


def test_demo_login_checks_the_password_hash(world):
    users = UserRepository(world["db"])
    with form_request("u2100001", "pw") as ctx:
        assert DemoLogin().authenticate(ctx.request, users).university_id == "u2100001"
    with form_request("u2100001", "wrong") as ctx:
        assert DemoLogin().authenticate(ctx.request, users) is None
    with form_request("nobody", "pw") as ctx:
        assert DemoLogin().authenticate(ctx.request, users) is None


def test_university_login_trusts_only_the_identity_set_by_the_sign_on_server(world):
    users = UserRepository(world["db"])
    with app.test_request_context("/login", environ_base={"REMOTE_USER": "u2100001"}) as ctx:
        assert UniversityLogin().authenticate(ctx.request, users).university_id == "u2100001"
    with app.test_request_context("/login", headers={"Remote-User": "u2100001"}) as ctx:
        assert UniversityLogin().authenticate(ctx.request, users) is None      # a header a browser can fake
    with app.test_request_context("/login") as ctx:
        assert UniversityLogin().authenticate(ctx.request, users) is None


def test_university_login_never_uses_a_password_form():
    assert DemoLogin().uses_form and not UniversityLogin().uses_form


def test_unknown_login_mode_is_refused():
    assert isinstance(make_login("demo"), DemoLogin)
    assert isinstance(make_login("university"), UniversityLogin)
    with pytest.raises(ValueError):
        make_login("facebook")